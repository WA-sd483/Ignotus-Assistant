# -*- coding: utf-8 -*-
"""真机 ASR 评测：比较 SenseVoice / 热词引擎 / 自动路由。

用法（项目根目录）：
    .venv\\Scripts\\python.exe tools\\asr_eval.py --fixtures tests\\asr_fixtures --engine auto

`labels.json` 格式（两种都支持）：
    [{"wav": "001.wav", "text": "打开绝区零", "entity": "绝区零"}, ...]
或 {"cases": [...]}。

本脚本只读音频、打印指标；不会上传录音，也不会修改配置。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from app.asr import (  # noqa: E402
    SAMPLE_RATE,
    Qwen3Engine,
    Recognizer,
    TransducerHotwordEngine,
    build_qwen3_hotwords,
    build_hotwords_string,
    read_wav,
)
from app.command_registry import normalize  # noqa: E402
from app.tools import asr_hotword_terms  # noqa: E402


def _resample(samples: np.ndarray, src_rate: int, dst_rate: int = SAMPLE_RATE) -> np.ndarray:
    if src_rate == dst_rate or len(samples) == 0:
        return samples.astype(np.float32)
    n = max(1, int(round(len(samples) * dst_rate / src_rate)))
    src_x = np.linspace(0.0, 1.0, len(samples), dtype=np.float64)
    dst_x = np.linspace(0.0, 1.0, n, dtype=np.float64)
    return np.interp(dst_x, src_x, samples).astype(np.float32)


def _edit_distance(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(
                current[-1] + 1,
                previous[j] + 1,
                previous[j - 1] + (ca != cb),
            ))
        previous = current
    return previous[-1]


def _cer(expected: str, actual: str) -> float:
    expected_norm = normalize(expected)
    actual_norm = normalize(actual)
    if not expected_norm:
        return 0.0 if not actual_norm else 1.0
    return _edit_distance(expected_norm, actual_norm) / len(expected_norm)


def _load_cases(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("cases") or []
    if not isinstance(data, list):
        raise ValueError(f"labels.json 格式不对：{path}")
    return [x for x in data if isinstance(x, dict) and x.get("wav")]


def _make_engine(args):
    terms = list(asr_hotword_terms())
    terms.extend(x.strip() for x in (args.extra_hotwords or "").split(",") if x.strip())

    if args.engine == "qwen3":
        engine = Qwen3Engine(
            model_dir=args.qwen3_model_dir,
            hotwords=build_qwen3_hotwords(terms),
            max_new_tokens=args.qwen3_max_new_tokens,
        )
        return lambda samples, sr: engine.recognize(samples, sr).text

    if args.engine == "hotword":
        engine = TransducerHotwordEngine(
            model_dir=args.hotword_model_dir,
            hotwords_score=args.hotword_score,
            modeling_unit=args.hotword_modeling_unit,
        )

        def run(samples, sr):
            hotwords = build_hotwords_string(terms, args.hotword_modeling_unit)
            return engine.recognize(samples, sr, hotwords=hotwords).text

        return run

    recognizer = Recognizer(
        model_dir=args.model_dir,
        language=args.language,
        use_itn=not args.no_itn,
        hotword_enabled=args.engine == "auto",
        hotword_model_dir=args.hotword_model_dir,
        hotword_score=args.hotword_score,
        hotword_modeling_unit=args.hotword_modeling_unit,
        hotword_terms=None if args.engine == "auto" else (),
        qwen3_enabled=args.engine == "auto",
        qwen3_model_dir=args.qwen3_model_dir,
        qwen3_max_new_tokens=args.qwen3_max_new_tokens,
    )
    if args.engine == "auto":
        recognizer._hotword_terms = lambda: terms
    return lambda samples, sr: recognizer.transcribe_samples(samples, sr)


def main() -> int:
    parser = argparse.ArgumentParser(description="真机 ASR 评测（本地音频，不上传）")
    parser.add_argument("--fixtures", default=str(BASE / "tests" / "asr_fixtures"))
    parser.add_argument("--labels", default="labels.json")
    parser.add_argument("--engine", choices=("sensevoice", "auto", "hotword", "qwen3"), default="auto")
    parser.add_argument("--model-dir", default=None, help="SenseVoice 模型目录")
    parser.add_argument("--hotword-model-dir", default=None, help="热词模型目录")
    parser.add_argument("--qwen3-model-dir", default=None, help="Qwen3-ASR 模型目录")
    parser.add_argument("--qwen3-max-new-tokens", type=int, default=64)
    parser.add_argument("--extra-hotwords", default="", help="额外实体，逗号分隔")
    parser.add_argument("--hotword-score", type=float, default=2.0)
    parser.add_argument("--hotword-modeling-unit", default="cjkchar")
    parser.add_argument("--language", default="zh")
    parser.add_argument("--no-itn", action="store_true")
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args()

    fixtures = Path(args.fixtures)
    labels = Path(args.labels)
    if not labels.is_absolute():
        labels = fixtures / labels
    if not labels.exists():
        print(f"缺少标注文件：{labels}")
        print("请按 tools/asr_eval.py 顶部注释的格式准备 labels.json。")
        return 2
    cases = _load_cases(labels)
    if not cases:
        print(f"没有可评测样本：{labels}")
        return 2

    run = _make_engine(args)
    results = []
    print(f"engine={args.engine}  cases={len(cases)}  fixtures={fixtures}")
    for case in cases:
        wav = Path(case["wav"])
        if not wav.is_absolute():
            wav = fixtures / wav
        if not wav.exists():
            print(f"SKIP  找不到音频：{wav}")
            continue
        samples, sr = read_wav(wav)
        samples = _resample(samples, sr)
        t0 = time.perf_counter()
        actual = run(samples, SAMPLE_RATE)
        elapsed = time.perf_counter() - t0
        expected = str(case.get("text") or "")
        entity = str(case.get("entity") or "")
        entity_ok = bool(entity) and normalize(entity) in normalize(actual)
        row = {
            "wav": wav.name,
            "expected": expected,
            "actual": actual,
            "cer": round(_cer(expected, actual), 4),
            "entity": entity,
            "entity_ok": entity_ok,
            "seconds": round(elapsed, 3),
        }
        results.append(row)
        mark = "OK  " if row["cer"] == 0 else "ERR "
        print(f"{mark} {wav.name}  cer={row['cer']:.3f}  {actual!r}")

    if not results:
        return 2
    exact = sum(1 for r in results if r["cer"] == 0) / len(results)
    entity_rows = [r for r in results if r["entity"]]
    entity_rate = (sum(1 for r in entity_rows if r["entity_ok"]) / len(entity_rows)
                   if entity_rows else 1.0)
    avg_cer = sum(r["cer"] for r in results) / len(results)
    p95 = sorted(r["seconds"] for r in results)[max(0, int(len(results) * 0.95) - 1)]
    summary = {
        "engine": args.engine,
        "cases": len(results),
        "exact_rate": round(exact, 4),
        "entity_hit_rate": round(entity_rate, 4),
        "avg_cer": round(avg_cer, 4),
        "p95_seconds": p95,
        "rows": results,
    }
    print()
    print(f"exact={exact:.1%}  entity_hit={entity_rate:.1%}  avg_CER={avg_cer:.3f}  p95={p95:.3f}s")
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
        print(f"已写出：{args.json_out}")
    return 0 if entity_rate >= 0.95 and avg_cer <= 0.15 else 1


if __name__ == "__main__":
    raise SystemExit(main())
