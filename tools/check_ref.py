# -*- coding: utf-8 -*-
"""核验「参考音频 ↔ prompt_text」是不是同一段话（2026-10-16 第二十二批 `rev66`）。

为什么会有这个工具：
    真机 bug「每次唤醒的**第一句**没有语音」的根因**不在代码**，而在这对数据上 ——
    `D:\\GPT-SoVITS\\refs\\alice_ref.wav` 长 10.00s，而 `tts.ROLE_REF["alice"]["prompt_text"]`
    只写到第 8.1s（「…ようこそ、先生。」），音频末尾还有约 1.2s 的「アリスは先生を…」没人认领。
    GPT-SoVITS 把 prompt 的音素 / 语义当**对齐锚点**：锚点与音频错位时，生成端会**吞掉目标文本的
    开头**（实测：整段 47 字日语里，第一句「あっ、先生！」4/4 次整句消失），而这种坏样本的音频
    **总长反而更长** ⇒ `tts._wav_too_short` 那条「偏短」判据一次都不报，用户听到的就是
    「第一段文字没有语音 + 文字与语音不同刻」。
    （本次修法：把参考音频裁到与 prompt_text 对应的 **8.2s**，原件留在同目录的
      `alice_ref_10s.bak.wav`；细则见 `docs/02 §42`。）

判据（**只看数据，不看代码**）：
    用本地 SenseVoice（唤醒词那套离线模型）转写参考音频，与 `prompt_text` 逐字比：
      `extra`    = 转写里有、`prompt_text` 没覆盖的比例 ⇒ > `OK_EXTRA` 就说明「音频里有话没写进
                   prompt_text」（本次 bug 的形状：0.184）
      `coverage` = `prompt_text` 被转写覆盖的比例 ⇒ < `OK_COVERAGE` 就说明「prompt_text 写了
                   音频里根本没有的话」（把音频裁太短的形状）
    两个都过 ⇒ 判「一致」。★实测标定：alice 修好后 extra 0.000 / coverage 0.968；
    修前 extra 0.184 / coverage 1.000；ellen 那对（中文参考）extra 0.000 / coverage 0.933。

跑法（项目根目录；**只读、不联网**）：
    .venv\\Scripts\\python.exe tools\\check_ref.py

退出码：全部一致 = 0；有角色不一致 / 参考音频缺失 = 1（★转写跑不起来只跳过，不算不一致）。
★换参考音频 / 新增角色 / 改 `prompt_text` 之后，跑一次这个。
"""
import difflib
import re
import sys
import wave
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
try:  # 控制台重定向时保证中文输出可读
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

# 判「不一致」的两道门槛（**绝对字面量**：`tests/smoke_tts.py` 钉着这两个数）
OK_EXTRA = 0.10       # 音频里有、prompt_text 没覆盖的比例上限
OK_COVERAGE = 0.80    # prompt_text 被音频覆盖的比例下限

# 去标点 / 空白 / 换行，只留「字」—— 转写与 prompt_text 的差异几乎全在标点（`\W` 在
# Unicode 下会把汉字 / 假名算成「字」，所以这一条对中英日都成立）。
_PUNCT_RE = re.compile(r"[\W_]+", re.UNICODE)


def normalize(text: str) -> str:
    """去掉标点 / 空白，只留「字」（转写侧与 prompt_text 侧用同一把尺）。"""
    return _PUNCT_RE.sub("", text or "")


def compare(prompt_text: str, asr_text: str) -> tuple[float, float]:
    """返回 `(extra, coverage)` 两个比例；任一侧为空 ⇒ `(1.0, 0.0)`（判不一致）。"""
    p, a = normalize(prompt_text), normalize(asr_text)
    if not p or not a:
        return (1.0, 0.0)
    matched = sum(bl.size for bl in difflib.SequenceMatcher(None, a, p).get_matching_blocks())
    return (1.0 - matched / len(a), matched / len(p))


def judge(extra: float, coverage: float) -> bool:
    """两个比例都在门槛内 ⇒ 「参考音频与 prompt_text 是同一段话」。"""
    return extra <= OK_EXTRA and coverage >= OK_COVERAGE


def wav_seconds(path) -> float:
    """wav 时长（秒）；读不出来返回 0.0。"""
    try:
        with wave.open(str(path), "rb") as f:
            sr = f.getframerate()
            return (f.getnframes() / sr) if sr else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


# `prompt_lang` → SenseVoice 的 language 提示（没列到的一律交给它自己判）
_LANG_HINT = {"ja": "ja", "zh": "zh", "en": "en", "yue": "yue", "ko": "ko"}


def main() -> int:
    from app import tts                      # 延迟导入：本工具只在命令行跑
    from app.asr import Recognizer

    roles = sorted(tts.ROLE_REF)
    print("核验 %d 个角色的「参考音频 ↔ prompt_text」：%s" % (len(roles), ", ".join(roles)))
    bad: list[str] = []
    skipped: list[str] = []
    for role in roles:
        ref = tts.role_ref(role)
        wav = str(ref["ref_wav"])
        print("\n== %s\n   %s（%.2fs）" % (role, wav, wav_seconds(wav)))
        if not Path(wav).is_file():
            print("   ✗ 参考音频不存在 ⇒ 无法核验")
            bad.append(role)
            continue
        lang = _LANG_HINT.get(str(ref["prompt_lang"]).lower(), "auto")
        try:
            asr = Recognizer(language=lang).transcribe_file(wav)
        except Exception as exc:  # noqa: BLE001
            print("   ! 转写跑不起来（%r）⇒ 跳过（本工具要 `app/asr.py` 那套 SenseVoice 模型）" % (exc,))
            skipped.append(role)
            continue
        extra, coverage = compare(ref["prompt_text"], asr)
        ok = judge(extra, coverage)
        print("   prompt_text = %s" % ref["prompt_text"])
        print("   ASR 转写    = %s" % asr)
        print("   extra=%.3f（音频里没写进 prompt_text 的比例，门槛 ≤ %.2f）" % (extra, OK_EXTRA))
        print("   coverage=%.3f（prompt_text 被音频覆盖的比例，门槛 ≥ %.2f）" % (coverage, OK_COVERAGE))
        if ok:
            print("   ⇒ 一致 ✔")
        else:
            print("   ⇒ ★不一致 —— 参考音频与 prompt_text 不是同一段话。")
            print("      · extra 偏大 ⇒ 音频里有话没写进 prompt_text（会吞掉合成的开头，"
                  "本次真机 bug 就是这种）")
            print("      · coverage 偏小 ⇒ prompt_text 写了音频里没有的话")
            bad.append(role)

    print("\n---- 汇总：一致 %d / 不一致 %d / 跳过 %d" %
          (len(roles) - len(bad) - len(skipped), len(bad), len(skipped)))
    if bad:
        print("不一致：%s" % ", ".join(bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())