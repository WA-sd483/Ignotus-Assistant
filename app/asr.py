"""本地语音识别：SenseVoice + 可选热词引擎 + silero VAD + 麦克风监听。

★2026-10-18（`rev77`）：语音识别不再只有一条 SenseVoice 通路。
  - `SenseVoiceEngine`：通用识别，负责聊天 / 长句；
  - `TransducerHotwordEngine`：可选热词模型，只给短指令做第二遍识别；
  - `Recognizer`：对外保持旧接口（`transcribe_samples()` 返回 str），内部负责路由与融合。

热词模型不是启动必需项：`models/asr_hotword/` 不存在时自动退回 SenseVoice，
不会让软件启动失败。热词模型目录格式见 `find_hotword_model_dir()`。
"""
from __future__ import annotations

import logging
import threading
import wave
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence

import numpy as np
import sherpa_onnx
import sounddevice as sd

BASE_DIR = Path(__file__).resolve().parent.parent
MODEL_DIR = BASE_DIR / "models"
HOTWORD_MODEL_DIR = MODEL_DIR / "asr_hotword"
QWEN3_MODEL_DIR = MODEL_DIR / "asr_qwen3"
SAMPLE_RATE = 16000

LOG = logging.getLogger(__name__)

# 热词引擎只对短指令做第二遍识别；长聊天段不重复解码，避免无谓延迟。
MAX_HOTWORD_SAMPLES = 8 * SAMPLE_RATE
MAX_QWEN3_SAMPLES = 10 * SAMPLE_RATE
# Qwen3 的 hotwords 是提示词的一部分；全量塞入会挤压 512 token 的上下文预算。
QWEN3_HOTWORD_MAX_TERMS = 12
QWEN3_HOTWORD_CHAR_BUDGET = 96
# 只有拼音/字符相似度达到这个值，才允许热词结果覆盖第一遍结果。
# 0.75 能接住「觉区铃 / 绝曲零 / 绝区林」，但不会把「绝地求生」改成「绝区零」。
FUSION_THRESHOLD = 0.75


def _candidate_dirs(base: Path) -> list[Path]:
    if not base.is_dir():
        return []
    out = [base]
    out.extend(sorted(d for d in base.glob("*") if d.is_dir()))
    return out


def _pick_model_file(directory: Path, pattern: str, prefer_int8: bool = False) -> Path | None:
    """同目录有多个权重时优先非 int8（精度优先），没有就用 int8。"""
    candidates = sorted(directory.glob(pattern))
    if not candidates:
        return None
    if prefer_int8:
        int8 = [p for p in candidates if "int8" in p.name.lower()]
        return (int8 or candidates)[0]
    non_int8 = [p for p in candidates if "int8" not in p.name.lower()]
    return (non_int8 or candidates)[0]


def find_model_dir(base: Path = MODEL_DIR) -> Path:
    """兼容旧接口：定位 SenseVoice 的 `model.int8.onnx` + `tokens.txt`。"""
    for directory in _candidate_dirs(Path(base)):
        if (directory / "model.int8.onnx").exists() and (directory / "tokens.txt").exists():
            return directory
    raise FileNotFoundError(f"未找到识别模型（model.int8.onnx / tokens.txt）于 {base}")


def find_sense_voice_model(base: Path = MODEL_DIR) -> tuple[Path, Path]:
    """返回 `(模型文件, 模型目录)`；有 fp32 `model.onnx` 时优先用它。"""
    for directory in _candidate_dirs(Path(base)):
        tokens = directory / "tokens.txt"
        if not tokens.exists():
            continue
        for name in ("model.onnx", "model.int8.onnx"):
            model = directory / name
            if model.exists():
                return model, directory
    raise FileNotFoundError(f"未找到识别模型（model.onnx / model.int8.onnx + tokens.txt）于 {base}")


def find_hotword_model_dir(base: Path = HOTWORD_MODEL_DIR) -> Path | None:
    """定位热词 transducer 模型目录。

    目录里至少有 `encoder*.onnx`、`decoder*.onnx`、`joiner*.onnx`、`tokens.txt`。
    支持直接把文件放在 `models/asr_hotword/`，也支持放一层子目录。
    """
    for directory in _candidate_dirs(Path(base)):
        if _pick_model_file(directory, "encoder*.onnx") is None:
            continue
        if _pick_model_file(directory, "decoder*.onnx") is None:
            continue
        if _pick_model_file(directory, "joiner*.onnx") is None:
            continue
        if (directory / "tokens.txt").exists():
            return directory
    return None


def find_qwen3_model_dir(base: Path = QWEN3_MODEL_DIR) -> Path | None:
    """定位 Qwen3-ASR 模型目录（conv_frontend + encoder + decoder + tokenizer）。"""
    for directory in _candidate_dirs(Path(base)):
        if _pick_model_file(directory, "conv_frontend*.onnx") is None:
            continue
        if _pick_model_file(directory, "encoder*.onnx", prefer_int8=True) is None:
            continue
        if _pick_model_file(directory, "decoder*.onnx", prefer_int8=True) is None:
            continue
        if (directory / "tokenizer").is_dir():
            return directory
    return None


def read_wav(wav_path) -> tuple[np.ndarray, int]:
    """读取 wav，返回 (float32 样本, 采样率)。"""
    with wave.open(str(wav_path), "rb") as f:
        sr = f.getframerate()
        channels = f.getnchannels()
        data = f.readframes(f.getnframes())
    samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return samples, sr


def _confidence_from_log_probs(log_probs) -> float:
    """把 token 级 log prob 压成 0~1 的粗略置信度；没有概率时返回 1。"""
    values = []
    for item in log_probs or ():
        try:
            values.append(float(item))
        except (TypeError, ValueError):
            continue
    if not values:
        return 1.0
    return float(np.mean(np.exp(np.clip(values, -20.0, 0.0))))


@dataclass(frozen=True)
class AsrResult:
    text: str
    engine: str = "sensevoice"
    confidence: float = 1.0
    tokens: tuple[str, ...] = field(default_factory=tuple)
    log_probs: tuple[float, ...] = field(default_factory=tuple)


class SenseVoiceEngine:
    """SenseVoice 通用识别引擎。"""

    def __init__(
        self,
        model_dir: Path | None = None,
        language: str = "zh",
        use_itn: bool = True,
        num_threads: int = 4,
        hr_lexicon: Path | None = None,
        hr_rule_fsts: Path | None = None,
    ):
        model, directory = find_sense_voice_model(Path(model_dir) if model_dir else MODEL_DIR)
        kwargs = dict(
            model=str(model),
            tokens=str(directory / "tokens.txt"),
            num_threads=num_threads,
            use_itn=use_itn,
            language=language,
        )
        if hr_lexicon and Path(hr_lexicon).exists():
            kwargs["hr_lexicon"] = str(hr_lexicon)
        if hr_rule_fsts and Path(hr_rule_fsts).exists():
            kwargs["hr_rule_fsts"] = str(hr_rule_fsts)
        self._rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(**kwargs)

    def recognize(self, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> AsrResult:
        stream = self._rec.create_stream()
        stream.accept_waveform(sample_rate, samples)
        self._rec.decode_stream(stream)
        result = stream.result
        log_probs = tuple(getattr(result, "ys_log_probs", ()) or ())
        return AsrResult(
            text=(result.text or "").strip(),
            engine="sensevoice",
            confidence=_confidence_from_log_probs(log_probs),
            tokens=tuple(getattr(result, "tokens", ()) or ()),
            log_probs=log_probs,
        )

    def transcribe_samples(self, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> str:
        return self.recognize(samples, sample_rate).text


class TransducerHotwordEngine:
    """可选热词 transducer 引擎：只给短指令做第二遍识别。"""

    def __init__(
        self,
        model_dir: Path | None = None,
        num_threads: int = 4,
        hotwords_score: float = 2.0,
        modeling_unit: str = "cjkchar",
    ):
        directory = find_hotword_model_dir(Path(model_dir) if model_dir else HOTWORD_MODEL_DIR)
        if directory is None:
            raise FileNotFoundError(f"未找到热词识别模型于 {model_dir or HOTWORD_MODEL_DIR}")
        encoder = _pick_model_file(directory, "encoder*.onnx", prefer_int8=True)
        decoder = _pick_model_file(directory, "decoder*.onnx", prefer_int8=True)
        joiner = _pick_model_file(directory, "joiner*.onnx", prefer_int8=True)
        if encoder is None or decoder is None or joiner is None:
            raise FileNotFoundError("热词模型缺少 encoder / decoder / joiner")
        kwargs = dict(
            encoder=str(encoder),
            decoder=str(decoder),
            joiner=str(joiner),
            tokens=str(directory / "tokens.txt"),
            num_threads=num_threads,
            hotwords_score=float(hotwords_score),
            modeling_unit=modeling_unit,
            max_active_paths=4,
        )
        try:
            self._rec = sherpa_onnx.OfflineRecognizer.from_transducer(
                decoding_method="modified_beam_search", **kwargs
            )
        except Exception:  # noqa: BLE001
            # 某些旧模型只支持 greedy_search；热词仍可通过 per-stream hotwords 生效。
            self._rec = sherpa_onnx.OfflineRecognizer.from_transducer(
                decoding_method="greedy_search", **kwargs
            )

    def recognize(
        self,
        samples: np.ndarray,
        sample_rate: int = SAMPLE_RATE,
        hotwords: str = "",
    ) -> AsrResult:
        stream = self._rec.create_stream(hotwords=hotwords or None)
        stream.accept_waveform(sample_rate, samples)
        self._rec.decode_stream(stream)
        result = stream.result
        log_probs = tuple(getattr(result, "ys_log_probs", ()) or ())
        return AsrResult(
            text=(result.text or "").strip(),
            engine="hotword",
            confidence=_confidence_from_log_probs(log_probs),
            tokens=tuple(getattr(result, "tokens", ()) or ()),
            log_probs=log_probs,
        )

    def transcribe_samples(self, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> str:
        return self.recognize(samples, sample_rate).text


class Qwen3Engine:
    """Qwen3-ASR 0.6B：短指令专用高精度引擎，原生 hotwords 参与解码提示。"""

    def __init__(
        self,
        model_dir: Path | None = None,
        num_threads: int = 4,
        hotwords: str = "",
        max_new_tokens: int = 64,
    ):
        directory = find_qwen3_model_dir(Path(model_dir) if model_dir else QWEN3_MODEL_DIR)
        if directory is None:
            raise FileNotFoundError(f"未找到 Qwen3-ASR 模型于 {model_dir or QWEN3_MODEL_DIR}")
        conv = _pick_model_file(directory, "conv_frontend*.onnx")
        encoder = _pick_model_file(directory, "encoder*.onnx", prefer_int8=True)
        decoder = _pick_model_file(directory, "decoder*.onnx", prefer_int8=True)
        if conv is None or encoder is None or decoder is None:
            raise FileNotFoundError("Qwen3 模型缺少 conv_frontend / encoder / decoder")
        self._rec = sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
            conv_frontend=str(conv),
            encoder=str(encoder),
            decoder=str(decoder),
            tokenizer=str(directory / "tokenizer"),
            num_threads=num_threads,
            max_total_len=512,
            max_new_tokens=max_new_tokens,
            hotwords=hotwords or "",
        )

    def recognize(self, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> AsrResult:
        stream = self._rec.create_stream()
        stream.accept_waveform(sample_rate, samples)
        self._rec.decode_stream(stream)
        result = stream.result
        log_probs = tuple(getattr(result, "ys_log_probs", ()) or ())
        return AsrResult(
            text=(result.text or "").strip(),
            engine="qwen3",
            confidence=_confidence_from_log_probs(log_probs),
            tokens=tuple(getattr(result, "tokens", ()) or ()),
            log_probs=log_probs,
        )

    def transcribe_samples(self, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> str:
        return self.recognize(samples, sample_rate).text


def build_hotwords_string(
    terms: Iterable[str],
    modeling_unit: str = "cjkchar",
    max_terms: int = 80,
    max_chars: int = 24,
) -> str:
    """把实体词表变成 sherpa-onnx 的 per-stream hotwords 字符串。"""
    parts: list[str] = []
    seen: set[str] = set()
    for raw in terms or ():
        term = str(raw or "").strip()
        if len(term) < 2 or term in seen:
            continue
        if len(term) > max_chars:
            continue
        if modeling_unit == "cjkchar":
            # cjkchar 模型按字切 token；纯英文别名跳过，避免把英文字母硬拆成中文 token。
            if all(ch.isascii() for ch in term):
                continue
            tokens = [ch for ch in term if not ch.isspace()]
        else:
            tokens = [term]
        if not tokens:
            continue
        seen.add(term)
        parts.append(" ".join(tokens))
        if len(parts) >= max_terms:
            break
    return "/".join(parts)


def fuse_command_text(primary: str, alternative: str, terms: Iterable[str]) -> str:
    """用热词结果修正第一遍识别；只在高相似度时替换，避免把两个不同 App 搞混。"""
    primary = (primary or "").strip()
    alternative = (alternative or "").strip()
    if not primary or not alternative or primary == alternative:
        return primary
    try:
        from .command_registry import action_slot, normalize, similarity
    except Exception:  # noqa: BLE001
        return primary
    primary_slot = action_slot(primary)
    alternative_slot = action_slot(alternative)
    if not primary_slot or not alternative_slot:
        return primary
    term_norms = [normalize(t) for t in (terms or ()) if normalize(t)]
    if not term_norms:
        return primary
    primary_norm = normalize(primary_slot)
    # 第一遍已经精确命中了某个实体（或实体是槽位的一部分）⇒ 不覆盖。
    if any(t == primary_norm or (len(t) >= 2 and t in primary_norm) for t in term_norms):
        return primary
    alternative_norm = normalize(alternative)
    hits = [t for t in term_norms if t and t in alternative_norm]
    if not hits:
        return primary
    best = max(hits, key=len)
    # 搜索类命令常带尾巴（「觉区铃攻略」），整体相似度会被尾缀拉低；
    # 同时比较“槽位中与实体等长的前缀”，避免因此漏掉真正的同音修正。
    prefix_score = similarity(primary_norm[:len(best)], best)
    if max(similarity(primary_slot, best), prefix_score) < FUSION_THRESHOLD:
        return primary
    return alternative


def build_qwen3_hotwords(
    terms: Iterable[str],
    max_terms: int = QWEN3_HOTWORD_MAX_TERMS,
    max_chars: int = 12,
    max_chars_total: int = QWEN3_HOTWORD_CHAR_BUDGET,
) -> str:
    """Qwen3-ASR 的 hotwords 是 prompt 词条；按条数和总字符预算截断。"""
    out: list[str] = []
    seen: set[str] = set()
    used_chars = 0
    for raw in terms or ():
        term = str(raw or "").strip()
        if len(term) < 2 or len(term) > max_chars or term in seen:
            continue
        cost = len(term) + (1 if out else 0)
        if used_chars + cost > max_chars_total:
            continue
        seen.add(term)
        out.append(term)
        used_chars += cost
        if len(out) >= max_terms:
            break
    return ",".join(out)


def canonicalize_command_text(text: str, terms: Iterable[str]) -> str:
    """把动作槽位里的同音误识别替换成实体标准名；只处理动作句。"""
    try:
        from .command_registry import action_slot, normalize, similarity
    except Exception:  # noqa: BLE001
        return text
    slot = action_slot(text)
    if not slot:
        return text
    slot_norm = normalize(slot)
    pairs = [(str(t), normalize(t)) for t in (terms or ()) if len(normalize(t)) >= 2]
    term_norms = [term for _raw, term in pairs]
    if not slot_norm or not term_norms:
        return text
    # 精确的词（含合法短名）不替换，避免把「记事板」改成「记事本」。
    if slot_norm in term_norms:
        return text
    best_term = ""
    best_score = 0.0
    for raw, term in pairs:
        prefix = slot_norm[:len(term)]
        if len(prefix) < len(term):
            continue
        score = similarity(prefix, term)
        if score > best_score + 1e-9:
            best_term, best_score = raw, score
    if best_score < 0.9 or not best_term:
        return text
    norm = normalize(text)
    idx = norm.rfind(slot_norm)
    if idx < 0:
        return text
    replace_len = min(len(best_term), len(slot_norm))
    return norm[:idx] + best_term + norm[idx + replace_len:]


class Recognizer:
    """对外识别入口：保持旧接口，同时支持可选热词第二遍识别。"""

    def __init__(
        self,
        model_dir: Path | None = None,
        language: str = "zh",
        use_itn: bool = True,
        num_threads: int = 4,
        hotword_enabled: bool = True,
        hotword_model_dir: Path | None = None,
        hotword_score: float = 2.0,
        hotword_modeling_unit: str = "cjkchar",
        hotword_terms: Callable[[], Iterable[str] | None] | Iterable[str] | None = None,
        qwen3_enabled: bool = True,
        qwen3_model_dir: Path | None = None,
        qwen3_max_new_tokens: int = 64,
        defer_optional: bool = False,
        defer_primary: bool = False,
    ):
        # ★★2026-11-16：基础引擎也可以延后加载。主程序先用 `defer_primary=True`
        #   建好 `MicListener` 并立刻开麦，再在后台载 SenseVoice —— 否则冷启动时
        #   窗口已经出现、麦克风却还没打开，用户在这几秒里喊唤醒词会直接丢掉。
        #   默认仍是同步加载，`tools/asr_eval.py` 等旧调用方行为不变。
        self._primary_kwargs = {
            "model_dir": model_dir,
            "language": language,
            "use_itn": use_itn,
            "num_threads": num_threads,
        }
        self._primary_lock = threading.Lock()
        self._primary_ready = threading.Event()
        self.primary: SenseVoiceEngine | None = None
        if not defer_primary:
            self.load_primary()
        self.hotword_engine: TransducerHotwordEngine | None = None
        self.hotword_available = False
        self.hotword_modeling_unit = hotword_modeling_unit
        self._hotword_terms = hotword_terms
        self.qwen3_engine: Qwen3Engine | None = None
        self.qwen3_available = False
        # ★★2026-11-16 第三批：先把**启动必需**的 SenseVoice 载好，让 MicListener
        #   立即开始监听；Qwen3 / 热词这类「短指令增强」模型由调用方在另一个后台线程
        #   补载。否则主唤醒词要等 Qwen3（约 1GB）加载完才听得到 —— 表现就是
        #   「启动后 5 秒内喊不醒」，与启动提示区的 5s 倒计时只是恰好同时发生。
        self._qwen3_enabled = bool(qwen3_enabled)
        self._qwen3_model_dir = qwen3_model_dir
        self._qwen3_max_new_tokens = qwen3_max_new_tokens
        self._num_threads = int(num_threads)
        self._hotword_enabled = bool(hotword_enabled)
        self._hotword_model_dir = hotword_model_dir
        self._hotword_score = hotword_score
        self._optional_lock = threading.Lock()
        self._optional_loaded = False
        self._optional_loading = False
        if not defer_optional:
            self.load_optional_engines()

    def load_primary(self) -> bool:
        """加载 SenseVoice 基础引擎（可重复调用）。

        `MicListener` 可以在本方法返回前就开始收音频：识别线程只会在
        `is_ready()` 为真后才调用 `recognize()`，其余语音段先进 pending 队列。
        """
        with self._primary_lock:
            if self._primary_ready.is_set():
                return True
            engine = SenseVoiceEngine(**self._primary_kwargs)
            self.primary = engine
            self._primary_ready.set()
            return True

    def is_ready(self) -> bool:
        """基础识别引擎是否已可用（增强引擎不影响这个结论）。"""
        return bool(self._primary_ready.is_set())

    def load_optional_engines(self) -> bool:
        """加载 Qwen3 / 热词增强引擎；可重复调用，第二次及以后直接返回。

        ★不阻塞麦克风：`Recognizer.recognize()` 在增强引擎还没就绪时只走
          SenseVoice，因此调用方可以先把 `MicListener` 拉起来，再在后台线程里调本方法。
          属性赋值是原子的；识别线程最多看到 `None` 并回退，不会读到半成品。
        """
        with self._optional_lock:
            if self._optional_loaded:
                return True
            if self._optional_loading:
                return False
            self._optional_loading = True
        try:
            if self._qwen3_enabled:
                try:
                    self.qwen3_engine = Qwen3Engine(
                        model_dir=self._qwen3_model_dir,
                        num_threads=self._num_threads,
                        hotwords=build_qwen3_hotwords(self._terms()),
                        max_new_tokens=self._qwen3_max_new_tokens,
                    )
                    self.qwen3_available = True
                    LOG.info("Qwen3-ASR 指令引擎已启用：%s",
                             self._qwen3_model_dir or QWEN3_MODEL_DIR)
                except FileNotFoundError:
                    LOG.info("未找到 Qwen3-ASR 模型：%s",
                             self._qwen3_model_dir or QWEN3_MODEL_DIR)
                except Exception:  # noqa: BLE001
                    LOG.exception("Qwen3-ASR 初始化失败，回退 SenseVoice")
            if self._hotword_enabled and not self.qwen3_available:
                try:
                    self.hotword_engine = TransducerHotwordEngine(
                        model_dir=self._hotword_model_dir,
                        num_threads=self._num_threads,
                        hotwords_score=self._hotword_score,
                        modeling_unit=self.hotword_modeling_unit,
                    )
                    self.hotword_available = True
                    LOG.info("热词识别引擎已启用：%s",
                             self._hotword_model_dir or HOTWORD_MODEL_DIR)
                except FileNotFoundError:
                    LOG.info("未找到热词识别模型，使用 SenseVoice：%s",
                             self._hotword_model_dir or HOTWORD_MODEL_DIR)
                except Exception:  # noqa: BLE001
                    LOG.exception("热词识别引擎初始化失败，回退 SenseVoice")
            self._optional_loaded = True
            return True
        finally:
            with self._optional_lock:
                self._optional_loading = False

    def optional_ready(self) -> bool:
        """增强引擎是否已经加载结束（成功或按预期回退都算结束）。"""
        return bool(self._optional_loaded)

    def _terms(self) -> list[str]:
        value = self._hotword_terms
        if value is None:
            return []
        if callable(value):
            value = value()
        if isinstance(value, dict):
            out: list[str] = []
            for key, extras in value.items():
                out.append(str(key))
                out.extend(str(x) for x in (extras or ()))
            return out
        return [str(x) for x in (value or ()) if str(x).strip()]

    def recognize(self, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> AsrResult:
        engine = self.primary
        if engine is None:
            # 启动期 `MicListener` 会把语音段先缓存起来；走到这里说明调用方
            # 没先看 `is_ready()`，返回空结果即可，不能拿 None 去解引用。
            return AsrResult("", "pending", 0.0)
        primary = engine.recognize(samples, sample_rate)
        try:
            from .command_registry import action_slot
        except Exception:  # noqa: BLE001
            return primary
        if not action_slot(primary.text):
            return primary
        terms = self._terms()
        if self.qwen3_engine is not None and len(samples) <= MAX_QWEN3_SAMPLES:
            try:
                precise = self.qwen3_engine.recognize(samples, sample_rate)
                if precise.text and action_slot(precise.text):
                    text = canonicalize_command_text(precise.text, terms)
                    return AsrResult(
                        text=text,
                        engine="qwen3",
                        confidence=max(primary.confidence, precise.confidence),
                        tokens=precise.tokens,
                        log_probs=precise.log_probs,
                    )
            except Exception:  # noqa: BLE001
                LOG.exception("Qwen3-ASR 识别失败，回退 SenseVoice")
        if self.hotword_engine is None or len(samples) > MAX_HOTWORD_SAMPLES:
            text = canonicalize_command_text(primary.text, terms)
            return primary if text == primary.text else AsrResult(
                text=text, engine=primary.engine, confidence=primary.confidence,
                tokens=primary.tokens, log_probs=primary.log_probs,
            )
        hotwords = build_hotwords_string(terms, self.hotword_modeling_unit)
        if not hotwords:
            text = canonicalize_command_text(primary.text, terms)
            return primary if text == primary.text else AsrResult(
                text=text, engine=primary.engine, confidence=primary.confidence,
                tokens=primary.tokens, log_probs=primary.log_probs,
            )
        try:
            alternative = self.hotword_engine.recognize(samples, sample_rate, hotwords=hotwords)
        except Exception:  # noqa: BLE001
            LOG.exception("热词识别失败，回退 SenseVoice")
            return primary
        fused = fuse_command_text(primary.text, alternative.text, terms)
        fused = canonicalize_command_text(fused, terms)
        if fused == primary.text:
            return primary
        return AsrResult(
            text=fused,
            engine="hotword",
            confidence=max(primary.confidence, alternative.confidence),
            tokens=alternative.tokens,
            log_probs=alternative.log_probs,
        )

    def transcribe_samples(self, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> str:
        return self.recognize(samples, sample_rate).text

    def transcribe_file(self, wav_path) -> str:
        samples, sr = read_wav(wav_path)
        return self.transcribe_samples(samples, sr)


class MicListener:
    """麦克风监听：VAD 分段 + 识别，识别结果经 on_text 回调（后台线程）。"""

    # 启动期最多缓存 30 秒语音：足够覆盖 SenseVoice 冷启动 / 杀软扫描的最坏情况，
    # 又不会让长期异常时内存无限增长。
    MAX_PENDING_SECONDS = 30

    def __init__(self, recognizer: Recognizer, on_text, vad_model: Path | None = None):
        self.recognizer = recognizer
        self.on_text = on_text
        self._vad_model = Path(vad_model) if vad_model else (MODEL_DIR / "silero_vad.onnx")
        self._running = False
        self._thread: threading.Thread | None = None
        self._stream = None
        self._pending_segments = deque()
        self._pending_samples = 0
        self._vad = self._create_vad()

    def _queue_pending(self, samples: np.ndarray) -> None:
        """基础引擎未就绪时先收下这一段；按总采样数裁掉最旧的段。"""
        samples = np.asarray(samples, dtype=np.float32)
        self._pending_segments.append(samples)
        self._pending_samples += int(samples.size)
        limit = int(self.MAX_PENDING_SECONDS * SAMPLE_RATE)
        while self._pending_samples > limit and self._pending_segments:
            dropped = self._pending_segments.popleft()
            self._pending_samples -= int(dropped.size)

    def _flush_pending(self) -> None:
        """引擎就绪后按时间顺序补识别启动期缓存下来的语音段。"""
        if not self.recognizer.is_ready():
            return
        while self._pending_segments:
            samples = self._pending_segments.popleft()
            self._pending_samples -= int(samples.size)
            text = self.recognizer.transcribe_samples(samples, SAMPLE_RATE)
            if text:
                self.on_text(text)

    def _create_vad(self):
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = str(self._vad_model)
        config.silero_vad.threshold = 0.5
        config.silero_vad.min_silence_duration = 0.35  # 静音判定缩短，更快识别"说完了"
        config.silero_vad.min_speech_duration = 0.25
        config.sample_rate = SAMPLE_RATE
        return sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=30)

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        # 主动中断阻塞中的 stream.read，让线程尽快退出
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # noqa: BLE001
                LOG.debug("停止麦克风流时异常已忽略", exc_info=True)
            self._stream = None

    def _run(self):
        samples_per_read = int(0.1 * SAMPLE_RATE)  # 每次读 100ms
        try:
            self._stream = sd.InputStream(
                samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                blocksize=samples_per_read,
            )
            self._stream.start()
            while self._running:
                samples, _ = self._stream.read(samples_per_read)
                samples = samples.reshape(-1).astype(np.float32)
                self._vad.accept_waveform(samples)
                # 引擎刚就绪时即使这一段没人说话，也要把启动期缓存补识别掉。
                if self._pending_segments and self.recognizer.is_ready():
                    self._flush_pending()
                while not self._vad.empty():
                    seg = self._vad.front
                    samples_seg = np.asarray(seg.samples, dtype=np.float32).copy()
                    self._vad.pop()
                    if not self.recognizer.is_ready():
                        self._queue_pending(samples_seg)
                        continue
                    self._flush_pending()
                    text = self.recognizer.transcribe_samples(samples_seg, SAMPLE_RATE)
                    if text:
                        self.on_text(text)
        except Exception as e:  # noqa: BLE001
            # 主动退出导致的异常不打印，避免"关闭软件后显示麦克风出错"
            if self._running:
                print("麦克风监听出错：", e)
        finally:
            if self._stream is not None:
                try:
                    self._stream.stop()
                    self._stream.close()
                except Exception:  # noqa: BLE001
                    LOG.debug("收尾关闭麦克风流异常已忽略", exc_info=True)
                self._stream = None
