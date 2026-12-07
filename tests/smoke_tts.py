# -*- coding: utf-8 -*-
"""冒烟测试：TTS 文本处理与长文本切分（不依赖 GPT-SoVITS 服务）。

覆盖：
  - `_preprocess_ja_text`：顿号/换行/空格归一、拉丁字母清理、连读句号、专名替换；
  - `_split_ja_for_sovits`：短文本原样、长文本按句拆行、每行 ≤ 上限、切分无损、无标点长串硬切；
  - `synthesize()` 集成：用假 urlopen 断言「长日语被切成多行后一次请求下发」，
    且每行都不超过单行上限（即不会再触发服务端 54s 静默截断）；
  - `role_ref()` **三级回落**（安装根 → 包内 `refs/` → 历史固定位置）+ 优先级负对照（2026-09-29）；
  - 口癖「邦邦卡邦」的**写法归一**（`normalize_bang`）与**预录音频替换**是否真的生效（2026-09-30 晚，第四批）；
  - 合成结果「**明显偏短**」检测（`_wav_too_short`）—— 防 GPT-SoVITS 偶发「只念出开头一部分」（同批）。

跑法（在项目根目录）：
    .venv\\Scripts\\python.exe tests\\smoke_tts.py
"""
import math
import shutil
import sys
import tempfile
import wave
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:  # 控制台重定向时保证中文输出可读
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

fails = []
total = [0]


def check(name, ok, detail=""):
    total[0] += 1
    print(("OK   " if ok else "FAIL ") + name + (f"   [{detail}]" if detail and not ok else ""))
    if not ok:
        fails.append(name)


from app import tts  # noqa: E402

# ========== 1. 日语预处理 ==========
print("== 1. _preprocess_ja_text 预处理 ==")
check("顿号 → 句号", tts._preprocess_ja_text("あ、い") == "あ。い", tts._preprocess_ja_text("あ、い"))
check("换行 → 句号", tts._preprocess_ja_text("あ\nい") == "あ。い", tts._preprocess_ja_text("あ\nい"))
check("空格 → 句号", tts._preprocess_ja_text("あ い") == "あ。い", tts._preprocess_ja_text("あ い"))
check("连续句号合并", tts._preprocess_ja_text("あ。。い") == "あ。い", tts._preprocess_ja_text("あ。。い"))
check("拉丁字母被删除",
      tts._preprocess_ja_text("abcこんにちはxyz") == "こんにちは",
      tts._preprocess_ja_text("abcこんにちはxyz"))
check("专名 B站 → ビリビリ",
      tts._preprocess_ja_text("B站") == "ビリビリ", tts._preprocess_ja_text("B站"))
# ★2026-09-30 新增：角色名 / 称呼的兜底（用户报「中文的『爱丽丝』并没有正常合成语音」）。
#   模型偶尔把名字写成简体中文塞进**日语段**（devlog/2026-09-16 记过「愛丽丝がそばに…」），
#   GPT-SoVITS 日语前端读不了简体 ⇒ 合成失败 / 怪音。这里钉住「必须换成日文写法」。
check("角色名 爱丽丝 → アリス",
      tts._preprocess_ja_text("爱丽丝") == "アリス", tts._preprocess_ja_text("爱丽丝"))
check("★只换半边的混排（devlog 里那个真例）整体变 アリス",
      tts._preprocess_ja_text("愛丽丝がそばにいますよ") == "アリスがそばにいますよ",
      tts._preprocess_ja_text("愛丽丝がそばにいますよ"))
check("角色名 艾莲 → エレン",
      tts._preprocess_ja_text("艾莲") == "エレン", tts._preprocess_ja_text("艾莲"))
check("称呼 老师 → 先生",
      tts._preprocess_ja_text("老师") == "先生", tts._preprocess_ja_text("老师"))
check("★正经日文汉字不被误伤（只替换表里的词，不删中日共有汉字）",
      tts._preprocess_ja_text("先生。愛。天気") == "先生。愛。天気",
      tts._preprocess_ja_text("先生。愛。天気"))
check("★长名先于碎片替换（否则「爱丽丝」只剩半截）",
      tts._preprocess_ja_text("爱丽丝和丽丝") == "アリス和リス",
      tts._preprocess_ja_text("爱丽丝和丽丝"))
check("★口癖（中文写法）在预处理里被归一成假名",
      tts._preprocess_ja_text("邦邦カバン！任務です。") == "ばんばかばん！任務です。",
      tts._preprocess_ja_text("邦邦カバン！任務です。"))


# ========== 2. 长文本按句切分 ==========
print("== 2. _split_ja_for_sovits 切分 ==")
check("上限常量为 50", tts._JA_LINE_MAX_CHARS == 50, str(tts._JA_LINE_MAX_CHARS))

SHORT = "こんにちは。"
check("短文本原样返回（无换行）",
      tts._split_ja_for_sovits(SHORT) == SHORT, repr(tts._split_ja_for_sovits(SHORT)))
check("空文本安全", tts._split_ja_for_sovits("") == "", repr(tts._split_ja_for_sovits("")))

LONG = ("先生おはようございます。今日はとてもいい天気ですね。"
        "私は昨日図書館で面白い本を読みました。それは宇宙の話でした。"
        "星の光は何万年も旅をしてやっと私たちのところへ届くそうです。"
        "だから夜空を見上げると昔の時間が見えるんですね。")
assert len(LONG) > tts._JA_LINE_MAX_CHARS, len(LONG)
split = tts._split_ja_for_sovits(LONG)
lines = split.split("\n")
check("长文本被拆成多行", len(lines) > 1, str(len(lines)))
check("每行都不超过单行上限（规避 54s 截断）",
      all(len(ln) <= tts._JA_LINE_MAX_CHARS for ln in lines),
      str([len(ln) for ln in lines]))
check("切分无损（去换行后与原文一致）",
      split.replace("\n", "") == LONG, repr(split.replace("\n", "")[:60]))
check("换行落在句子边界（每行以句号结尾，末行除外）",
      all(ln.endswith("。") for ln in lines[:-1]) and lines[-1].endswith("。"),
      str(lines))

# 无标点长串 → 硬切
NOPUNC = "あ" * 130
np_lines = tts._split_ja_for_sovits(NOPUNC).split("\n")
check("无标点长串被硬切且每行 ≤ 上限",
      len(np_lines) > 1 and all(len(ln) <= tts._JA_LINE_MAX_CHARS for ln in np_lines),
      str([len(ln) for ln in np_lines]))
check("硬切后内容无损", "".join(np_lines) == NOPUNC, str(len("".join(np_lines))))


# ========== 3. synthesize 集成：长日语切成多行后一次请求下发 ==========
print("== 3. synthesize 集成（假 urlopen）==")


def _tone_wav(sr=32000, sec=0.5, freq=440.0):
    """造一段非静音的正弦波 wav 字节。"""
    n = int(sr * sec)
    buf = BytesIO()
    with wave.open(buf, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sr)
        t = np.arange(n, dtype=np.float32) / sr
        samples = (0.6 * 32767 * np.sin(2 * np.pi * freq * t)).astype(np.int16)
        f.writeframes(samples.tobytes())
    return buf.getvalue()


_WAV = _tone_wav()
check("测试用 wav 非静音", not tts._wav_is_silent(_WAV))

captured = {}


class _Resp:
    def __init__(self, data):
        self._d = data

    def read(self):
        return self._d

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake_urlopen(req, timeout=None):
    captured["url"] = req.full_url if hasattr(req, "full_url") else str(req)
    return _Resp(_WAV)


_orig_alive = tts._service_alive
_orig_urlopen = tts.urllib.request.urlopen
_orig_sleep = tts.time.sleep
tts._service_alive = lambda: True          # 视为服务在线，避免真的拉起/等待
tts.urllib.request.urlopen = _fake_urlopen
tts.time.sleep = lambda _s: None           # ★省掉重试之间的 1s 等待（被测逻辑一字不改）
try:
    out = Path(__file__).resolve().parent / "_tts_smoke_out.wav"
    ok = tts.synthesize("alice", LONG, out)
finally:
    tts._service_alive = _orig_alive
    tts.urllib.request.urlopen = _orig_urlopen
    tts.time.sleep = _orig_sleep

check("synthesize 返回成功", ok is True, str(ok))
q = parse_qs(urlparse(captured.get("url", "")).query)
sent = q.get("text", [""])[0]
check("请求参数 text 含换行（长文本已按句切分后下发）", "\n" in sent, repr(sent[:80]))
check("下发文本每行 ≤ 上限（服务端不会再截断单行）",
      bool(sent) and all(len(ln) <= tts._JA_LINE_MAX_CHARS for ln in sent.split("\n")),
      str([len(ln) for ln in sent.split("\n")]))
check("下发文本与切分结果一致",
      sent == tts._split_ja_for_sovits(tts._preprocess_ja_text(LONG)), repr(sent[:80]))
check("text_language 仍为 ja", q.get("text_language", [""])[0] == "ja",
      str(q.get("text_language")))
check("输出 wav 已写入", out.exists() and out.stat().st_size > 44,
      str(out.stat().st_size if out.exists() else "missing"))
try:
    out.unlink()
except OSError:
    pass


# ========== 4. role_ref 参考音频的**三级回落**（★2026-09-29 新增中间一级）==========
# 背景：GPT-SoVITS 是**零样本克隆** ⇒ 每次合成都必须现场读一段参考音频。
# 真值在 `refs/`，而 `refs/` **不在项目里、也不在流水线里**（见 `docs/02` §22.10.1）。
# 本轮为了「别人从 Release 解压就自带参考音频」，把 `*_ref.wav` 打进成品包，
# 并让 `role_ref()` 多认一级 `<exe 同级>/refs/`。
# ★这节钉的就是：**新增那一级真被读到**，且**优先级没把既有语义搞乱**（安装根仍优先）。
print("== 4. role_ref 参考音频解析（安装根 → 包内 refs/ → 历史固定位置）==")

_ref_tmp = Path(tempfile.mkdtemp(prefix="_tts_ref_"))
_root_dir = _ref_tmp / "sovits"      # 模拟 GPT-SoVITS 安装根
_base_dir = _ref_tmp / "appdir"      # 模拟 BASE_DIR（打包后 = exe 所在目录）
_legacy_dir = _ref_tmp / "legacy"    # 模拟 D:/GPT-SoVITS/refs


def _mk_ref(d, name="alice_ref.wav"):
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_bytes(b"RIFF....WAVEfmt ")
    return p


_o_install, _o_base, _o_legacy = tts.install_dir, tts.BASE_DIR, tts.LEGACY_REFS_DIR
tts.install_dir = lambda: str(_root_dir)
tts.BASE_DIR = _base_dir
tts.LEGACY_REFS_DIR = str(_legacy_dir)
try:
    check("未知角色 ⇒ None（不是「随便给个路径」）",
          tts.role_ref("nobody") is None, str(tts.role_ref("nobody")))

    # ① 三处都没有 ⇒ 回落到历史默认路径，**不返回 None**
    _legacy_expected = (_legacy_dir / "alice_ref.wav").as_posix()
    _r1 = tts.role_ref("alice")
    check("★三处都没有 ⇒ 仍返回配置（回落到历史路径，**不返回 None** —— 上层照旧走「合成失败」，"
          "而不是被误导成「角色不存在」）",
          isinstance(_r1, dict) and _r1.get("ref_wav") == _legacy_expected, str(_r1))
    check("★回落出来的配置带齐 prompt_text / prompt_lang（上层能直接发请求）",
          _r1.get("prompt_lang") == "ja" and bool(_r1.get("prompt_text")), str(_r1))

    # ② 只有「历史固定位置」有
    _mk_ref(_legacy_dir)
    check("只有历史固定位置有 ⇒ 用它的",
          tts.role_ref("alice")["ref_wav"] == _legacy_expected, tts.role_ref("alice")["ref_wav"])

    # ③ ★只有「包内 refs/」（exe 同级）有 ⇒ 必须用包内的（本轮新增的那一级）
    _mk_ref(_base_dir / "refs")
    _base_expected = (_base_dir / "refs" / "alice_ref.wav").as_posix()
    check("★★只有包内 `refs/` 有 ⇒ 用包内的 —— 新增的中间一级**真被读到**"
          "（「解压即用、不用手动往 GPT-SoVITS 里拷」全靠它）",
          tts.role_ref("alice")["ref_wav"] == _base_expected, tts.role_ref("alice")["ref_wav"])

    # ④ ★★负对照：安装根也有 ⇒ 必须用**安装根**的（优先级没被新增那一级搞乱）
    _mk_ref(_root_dir / "refs")
    _root_expected = (_root_dir / "refs" / "alice_ref.wav").as_posix()
    check("★★三处都有时 ⇒ **安装根优先**（既有语义不变：你自己在 GPT-SoVITS 里换过样本，"
          "仍然以你那份为准；全新装的没有 refs/ 才用包里的）",
          tts.role_ref("alice")["ref_wav"] == _root_expected, tts.role_ref("alice")["ref_wav"])

    # ⑤ 角色之间互不串 / 路径格式 / prompt_* 与配置一致
    _mk_ref(_root_dir / "refs", "ellen_ref.wav")
    check("两个角色各取各的文件（不会串）",
          tts.role_ref("ellen")["ref_wav"].endswith("ellen_ref.wav")
          and tts.role_ref("alice")["ref_wav"].endswith("alice_ref.wav"),
          str((tts.role_ref("ellen")["ref_wav"], tts.role_ref("alice")["ref_wav"])))
    _rp = tts.role_ref("alice")["ref_wav"]
    check("返回的 ref_wav 用**正斜杠**（原样进 URL / 命令行都安全）",
          "/" in _rp and "\\" not in _rp, _rp)
    check("★prompt_lang / prompt_text 与 ROLE_REF 表一致（ellen=zh、alice=ja）",
          tts.role_ref("ellen")["prompt_lang"] == "zh"
          and tts.role_ref("alice")["prompt_lang"] == "ja"
          and tts.role_ref("alice")["prompt_text"] == tts.ROLE_REF["alice"]["prompt_text"],
          str(tts.role_ref("alice")))
finally:
    tts.install_dir, tts.BASE_DIR, tts.LEGACY_REFS_DIR = _o_install, _o_base, _o_legacy
    shutil.rmtree(_ref_tmp, ignore_errors=True)


# ========== 5. 口癖「邦邦卡邦」的**写法归一** + 预录音频替换 ==========
# 背景（devlog/2026-09-30 §33/§34）：人设里的模板是**简体中文**「邦邦卡邦」，
# 模型在**日语段**里并不照抄括号里的假名，实测会写「邦邦カバン」「邦邦カボン」
# 「バンバカバン」等 —— ① 与 BANG 串不匹配 ⇒ 预录音频替换整条失效；
# ② 「邦邦」是简体中文，GPT-SoVITS 日语前端读不了 ⇒ 合成时长剧烈波动。
print("== 5. 口癖写法归一 + 预录音频替换 ==")

_BANG_FORMS = ["ばんばかばん", "ばんばんかばん", "バンバカバン", "バンバンカバン",
               "バンバカボン", "邦邦カバン", "邦邦カボン", "邦邦卡邦", "邦邦カ邦"]
for _f in _BANG_FORMS:
    check(f"归一 {_f} → ばんばかばん",
          tts.normalize_bang(_f + "！任務です。") == "ばんばかばん！任務です。",
          tts.normalize_bang(_f + "！任務です。"))
check("★归一幂等", tts.normalize_bang(tts.normalize_bang("邦邦カバン！"))
      == tts.normalize_bang("邦邦カバン！"))
check("★不误伤普通日语", tts.normalize_bang("これは普通の文です。") == "これは普通の文です。")
check("★不误伤「ばんばんと鳴った。」（无后接かばん）",
      tts.normalize_bang("ばんばんと鳴った。") == "ばんばんと鳴った。")
check("★不误伤「かばんを買った。」", tts.normalize_bang("かばんを買った。") == "かばんを買った。")

# 替换生效的**直接证据**：下发文本里**不该再有口癖**（那一段由预录音频承担）
_bang_calls = []


def _bang_urlopen(req, timeout=None):
    _q = parse_qs(urlparse(req.full_url).query)
    _bang_calls.append(_q.get("text", [""])[0])
    return _Resp(_WAV)


_o_alive5 = tts._service_alive
_o_urlopen5 = tts.urllib.request.urlopen
tts._service_alive = lambda: True
tts.urllib.request.urlopen = _bang_urlopen
try:
    for _f in ("ばんばかばん", "バンバカバン", "邦邦カバン", "邦邦卡邦"):
        _bang_calls.clear()
        _bout = tts.synthesize_with_bang("alice", f"{_f}！新しい任務を獲得しました。",
                                         text_language="ja")
        _sent = " ".join(_bang_calls)
        check(f"★替换生效：{_f} 写法被切掉、不进合成",
              bool(_bang_calls) and all(("邦邦" not in s and "ばんば" not in s
                                         and "バンバ" not in s) for s in _bang_calls),
              repr(_sent))
        if _bout:
            try:
                Path(_bout).unlink()
            except OSError:
                pass
finally:
    tts._service_alive = _o_alive5
    tts.urllib.request.urlopen = _o_urlopen5


# ========== 6. 合成结果「明显偏短」检测（防「只念出开头一部分」）==========
# 背景：GPT-SoVITS 偶尔「只合成一小段就收尾」，而那段音频**不是静音**
# ⟹ `_wav_is_silent` 抓不到 ⟹ 用户听到「输出内容转化成的语音不完整」。
print("== 6. 合成结果「明显偏短」检测 ==")


def _tone(sec):
    return _tone_wav(sr=32000, sec=sec)


_T30 = "あ" * 30                      # 预期 0.167*30 = 5.01s；下限 55% = 2.76s
check("_wav_seconds 与真实时长一致",
      abs(tts._wav_seconds(_tone(2.0)) - 2.0) < 0.05, str(tts._wav_seconds(_tone(2.0))))
check("坏数据 → _wav_seconds = 0.0", tts._wav_seconds(b"not a wav") == 0.0)
check("坏数据不判偏短（读不出时保守放行）", tts._wav_too_short(b"not a wav", _T30) is False)
check("★明显偏短 → True（1.7s，实测那个离群值）",
      tts._wav_too_short(_tone(1.7), _T30) is True, str(tts._wav_seconds(_tone(1.7))))
check("正常长度 → False（5.0s）", tts._wav_too_short(_tone(5.0), _T30) is False)
check("略短但未越线 → False（3.5s）", tts._wav_too_short(_tone(3.5), _T30) is False)
check("刚好越线 → True（2.5s < 2.76s）", tts._wav_too_short(_tone(2.5), _T30) is True)
check("★短句不参与判定（< 8 字：即便音频短到 0.12s 也不判，免得误伤）",
      tts._wav_too_short(_tone(0.12), "はい。") is False,
      str(tts._wav_too_short(_tone(0.12), "はい。")))
check("★拆行文本的换行不计入字数",
      tts._wav_too_short(_tone(5.0), "\n".join(["あ" * 10] * 3)) is False)

# 「偏短」时的**退路**：重试用尽 → 交出最长的一份（而不是变成「完全没声音」）
_short_calls = []


def _short_urlopen(req, timeout=None):
    _short_calls.append(1)
    return _Resp(_tone(1.0))          # 每次都只给 1.0s（远短于 30 字应有的 ≈5s）


_o_alive6 = tts._service_alive
_o_urlopen6 = tts.urllib.request.urlopen
_o_sleep6 = tts.time.sleep
tts._service_alive = lambda: True
tts.urllib.request.urlopen = _short_urlopen
tts.time.sleep = lambda _s: None
try:
    _sout = Path(__file__).resolve().parent / "_tts_short_out.wav"
    _sok = tts.synthesize("alice", _T30, _sout)
finally:
    tts._service_alive = _o_alive6
    tts.urllib.request.urlopen = _o_urlopen6
    tts.time.sleep = _o_sleep6
check("★一直偏短 ⇒ 真的重试了 3 次（不是直接放过）", len(_short_calls) == 3, str(len(_short_calls)))
check("★一直偏短 ⇒ 仍返回 True（交出最长的一份，**绝不变成「没声音」**）", _sok is True, str(_sok))
check("★偏短时写出的仍是有内容的音频",
      _sout.exists() and _sout.stat().st_size > 44,
      str(_sout.stat().st_size if _sout.exists() else "missing"))
try:
    _sout.unlink()
except OSError:
    pass

# ========== 7. 分次输出：纯标点跳过 / 音频切片 / 播放签名（2026-10-08 第十七批 `rev61`）==========
# 落地口径见 `docs/02` §37；纯函数在 `app/split_reply.py`（那边由 `smoke_pipeline` 钉）。
import inspect  # noqa: E402

print()
print("== 7. 分次输出：纯标点跳过 / 音频切片 / 播放签名 ==")

# ---- 7.1 纯标点片段：切口癖之后常只剩「——！」，送去合成 = 白跑一次 HTTP + 一段怪音频 ----
check("`——！` / `。` / `…` / 空白都是纯标点（⇒ 跳过合成）",
      all(tts._is_punct_only(x) for x in ("——！", "。", "…", "  ！？")))
check("★空串**不算**纯标点（空片段另有一条判据，别混在一起）",
      tts._is_punct_only("") is False)
check("有实字的片段不算纯标点（`邦邦卡邦——！` 里有汉字）",
      tts._is_punct_only("邦邦卡邦——！") is False)

_o_synth7 = tts.synthesize_to_file
_calls7 = []


def _rec_synth(*a, **k):
    _calls7.append(a[1] if len(a) > 1 else k.get("text"))
    return None


tts.synthesize_to_file = _rec_synth
try:
    _bang_only = tts.synthesize_with_bang("alice", "ばんばかばん——！")
    _after_only = list(_calls7)
    _calls7.clear()
    tts.synthesize_with_bang("alice", "ばんばかばん！新しい任務です。")
    _after_content = list(_calls7)
finally:
    tts.synthesize_to_file = _o_synth7
check("★口癖后面只剩标点 ⇒ **一次合成都不发**（`ばんばかばん——！`）",
      _after_only == [], str(_after_only))
check("★正对照：口癖后面有实字 ⇒ 照常送合成（否则上面那条是空转）",
      _after_content == ["！新しい任務です。"], str(_after_content))

# ---- 7.2 `_split_audio`：切点就近吸波谷 + 在切点插静音 ----
_SR7 = 1000
_gap = np.ones(2000, dtype=np.float32)
_gap[1000:1100] = 0.0          # 估算切点 1000 附近造一段 100ms 静音（= 自然停顿）
_out7, _marks7 = tts._split_audio(_gap, _SR7, (0.5,), (0.3,))
check("★切点**就近吸到振幅波谷**（估算 1000、静音段 1000~1100 ⇒ 落进去）",
      len(_marks7) == 1 and 1000 <= _marks7[0] <= 1100, str(_marks7))
check("★段起点 = **静音开始处**（第 i 段文字在停顿里出现，随后才开口）；长度 = 原长 + 0.3s",
      len(_out7) == 2300 and _marks7 == [1005], str((len(_out7), _marks7)))
check("★`cuts` 为空（整段 / 回退路径）⇒ 原样返回、一个样本都不动",
      tts._split_audio(_gap, _SR7, (), ())[0] is _gap
      and tts._split_audio(_gap, _SR7, (), ())[1] == [])
check("★相邻切点不许重合（逆序 / 重合会插出 0 长段）：两个 cut 都落在 1/3、1/3 时",
      len(tts._split_audio(np.ones(3000, dtype=np.float32), _SR7,
                           (0.33, 0.33), (0.3, 0.3))[1]) == 2)

# ---- 7.3 `play_wav` 的新签名：全都有默认值（老调用 `play_wav(tmp)` 一个字不用改）----
_pw7 = inspect.signature(tts.play_wav)
check("★`play_wav` 的签名加了 cuts / pauses / on_segment（顺序与文档一致）",
      list(_pw7.parameters) == ["path", "on_started", "cuts", "pauses", "on_segment"],
      str(list(_pw7.parameters)))
check("★新增参数**全都有默认值**（既有调用点不受影响）",
      all(_pw7.parameters[k].default is None
          for k in ("on_started", "cuts", "pauses", "on_segment")))
check("★winsound 回退路也会**按估算时间补报**段边界（少报一个 = 调用方永久禁听）",
      "on_segment" in inspect.getsource(tts.play_wav)
      and "_split_audio" in inspect.getsource(tts.play_wav))

# ---- 7.4 ★rev64：诊断日志（**每次合成恰好一行**）----
# 真机 bug「每次打开软件后的**初次唤醒**，合成的语音不完整」有两个候选根因，靠这一行分开：
# ①送进来的日语本身就少了半句（由 `ai._lang_boundary` 的流式判据修掉）；
# ②TTS 冷启动的首个请求返回半截 wav、重试用尽后仍把最长的那份交出去。
_src_synth7 = inspect.getsource(tts.synthesize)
check("★rev64：`synthesize` 的三条出口都调 `_log_synth`（成功 / 交出偏短那份 / 彻底失败）",
      _src_synth7.count("_log_synth(") == 3, str(_src_synth7.count("_log_synth(")))
check("★rev64：`_log_synth` 带 LOG.info + 字数 / 尝试次数 / 实际秒数 / 期望秒数",
      all(_k in inspect.getsource(tts._log_synth)
          for _k in ("LOG.info", "字数=%d", "尝试=%d", "wav=%.2fs", "期望≈%.2fs")))
check("★rev64：`tts` 的 logger 挂在自己的子名上（`ignotus.tts`）",
      tts.LOG.name == "ignotus.tts", tts.LOG.name)


print()
# ========== 8. ★rev65：日语 TTS 的**语言白名单**（最后一道防线，见 docs/02 §41.3） ==========
# 真机 bug「合成出的语音没有实际意义（不是日语）」：中文被写进「日语：」那一槽。
# 上游闸门（`ai.ja_usable`）已拦；这里再拦一次 ⇒ **怪音永远到不了用户耳朵**。
print("== 8. ★rev65：日语 TTS 语言白名单 ==")
check("★rev65：`_reject_ja` 与 `ai.ja_usable` 同源 —— 整句中文 ⇒ 拒",
      tts._reject_ja("爱丽丝喜欢和老师一起玩的游戏哦。今天也很开心呢。") is True,
      "长中文没被拒")
check("★rev65：合规日语不受影响（有平假名 ⇒ 放行）",
      tts._reject_ja("おはよう。") is False and tts._reject_ja("はい！") is False,
      "合规日语被误拒")

import types as _types  # noqa: E402

_o_aimod8 = sys.modules.get("app.ai")
sys.modules["app.ai"] = _types.ModuleType("app.ai")      # 故意**没有** ja_usable
try:
    _allow8 = tts._reject_ja("爱丽丝喜欢和老师一起玩的游戏哦。今天也很开心呢。")
finally:
    if _o_aimod8 is not None:
        sys.modules["app.ai"] = _o_aimod8
    else:
        sys.modules.pop("app.ai", None)
check("★rev65：拿不到判据（`app.ai` 不可用）⇒ **放行** —— 守卫绝不把「本来能出声」变成「一声不吭」",
      _allow8 is False, str(_allow8))

# 集成：非日语文本**一次 HTTP 都不发**就返回 False（正对照：合规日语照常下发）
_guard8 = []


def _guard_urlopen8(req, timeout=None):
    _guard8.append(1)
    return _Resp(_WAV)


_o_alive8 = tts._service_alive
_o_urlopen8 = tts.urllib.request.urlopen
tts._service_alive = lambda: True
tts.urllib.request.urlopen = _guard_urlopen8
_u8 = Path(__file__).resolve().parent / "_tts_guard_out.wav"
try:
    _bad8 = tts.synthesize("alice", "爱丽丝喜欢和老师一起玩的游戏哦。今天也很开心呢。",
                           _u8, text_language="ja")
    _bad_calls8 = len(_guard8)
    _guard8.clear()
    _good8 = tts.synthesize("alice", "おはよう。", _u8, text_language="ja")
    _good_calls8 = len(_guard8)
finally:
    tts._service_alive = _o_alive8
    tts.urllib.request.urlopen = _o_urlopen8
    try:
        _u8.unlink()
    except OSError:
        pass
check("★rev65：非日语文本进日语合成 ⇒ 返回 False 且**一次 HTTP 都不发**",
      _bad8 is False and _bad_calls8 == 0, str((_bad8, _bad_calls8)))
check("★rev65：正对照 —— 合规日语照常下发请求（否则上面那条是空转）",
      _good8 is True and _good_calls8 == 1, str((_good8, _good_calls8)))


# ========== 9. ★rev66：参考音频 ↔ prompt_text 是不是**同一段话**（防「唤醒第一句没语音」） ==========
# 根因**不在代码而在数据**：`alice_ref.wav` 长 10.00s，而 `prompt_text` 只写到第 8.1s
# （末尾还有约 1.2s「アリスは先生を…」没人认领）。GPT-SoVITS 把 `prompt_text` 当**对齐锚点**，
# 锚点与音频错位时会**吞掉目标文本的开头** —— 真机表现就是「每次唤醒的第一句没有语音」，
# 而且这种坏样本**总长反而更长** ⇒ `_wav_too_short` 那条判据一次都不报（见 docs/02 §42）。
# 这里只钉**纯函数 + 门槛**（不跑服务、不读音频）：
#   `extra` / `coverage` 算得对不对 ⇒ 拿**真机 ASR 转写的原字符串**对拍；
#   门槛是**绝对字面量** ⇒ 钉死 0.10 / 0.80，以后改窄改宽都得在这里同步。
from tools import check_ref  # noqa: E402

check("★rev66：门槛是绝对字面量 —— OK_EXTRA == 0.10",
      check_ref.OK_EXTRA == 0.10, str(check_ref.OK_EXTRA))
check("★rev66：门槛是绝对字面量 —— OK_COVERAGE == 0.80",
      check_ref.OK_COVERAGE == 0.80, str(check_ref.OK_COVERAGE))

check("rev66：normalize 只留「字」（去标点 / 空白 / 拉丁）",
      check_ref.normalize("あ、い！ jp.") == "あいjp", check_ref.normalize("あ、い！ jp."))

_P_ALICE = tts.ROLE_REF["alice"]["prompt_text"]
_P_ELLEN = tts.ROLE_REF["ellen"]["prompt_text"]
# ★真机实测原字符串（SenseVoice 转写），别改成「理想字符串」—— 对拍的意义就在这里
_ASR_ALICE_OLD = ("ブルーアーカイブ 勇者よ 光 があなたと 共 にあらん こと を ようこそ先生、"
                  "アリス は先生を。")
_ASR_ALICE_NEW = "ブルーアーカイブ 勇者よ 光 があたと 共 にあらん こと は ようこそ先生。"
_ASR_ELLEN = "走吧，好累，我出门了，嗯，我尾巴该护理。"

_ex_old, _cv_old = check_ref.compare(_P_ALICE, _ASR_ALICE_OLD)
check("★rev66：**修前**（10.0s 参考）⇒ 判「不一致」，extra ≈ 0.184 / coverage == 1.000",
      abs(_ex_old - 0.184) < 0.01 and _cv_old == 1.0 and check_ref.judge(_ex_old, _cv_old) is False,
      str((round(_ex_old, 3), round(_cv_old, 3))))
_ex_new, _cv_new = check_ref.compare(_P_ALICE, _ASR_ALICE_NEW)
check("★rev66：**修后**（8.2s 参考）⇒ 判「一致」，extra ≈ 0.033 / coverage ≈ 0.935",
      abs(_ex_new - 0.033) < 0.01 and abs(_cv_new - 0.935) < 0.01
      and check_ref.judge(_ex_new, _cv_new) is True,
      str((round(_ex_new, 3), round(_cv_new, 3))))
_ex_el, _cv_el = check_ref.compare(_P_ELLEN, _ASR_ELLEN)
check("rev66：ellen 那一对（中文参考）本来就一致 —— 负对照，门槛别改到连它也拦",
      check_ref.judge(_ex_el, _cv_el) is True,
      str((round(_ex_el, 3), round(_cv_el, 3))))

# 门槛边界：**恰好等于**门槛要过（判据是 `<=` / `>=`），越界一点点就不过
check("rev66：边界 extra == OK_EXTRA ⇒ 一致（判据是 ≤）",
      check_ref.judge(0.10, 1.0) is True, str(check_ref.judge(0.10, 1.0)))
check("rev66：边界 extra 略超（0.101）⇒ 不一致",
      check_ref.judge(0.101, 1.0) is False, str(check_ref.judge(0.101, 1.0)))
check("rev66：边界 coverage == OK_COVERAGE ⇒ 一致（判据是 ≥）",
      check_ref.judge(0.0, 0.80) is True, str(check_ref.judge(0.0, 0.80)))
check("rev66：边界 coverage 略低（0.79）⇒ 不一致",
      check_ref.judge(0.0, 0.79) is False, str(check_ref.judge(0.0, 0.79)))

check("rev66：任一侧为空 ⇒ (1.0, 0.0) 且判「不一致」（空缺省成危险值，不省略成安全值）",
      check_ref.compare("", "あ") == (1.0, 0.0) and check_ref.compare("あ", "") == (1.0, 0.0)
      and check_ref.compare("", "") == (1.0, 0.0)
      and check_ref.judge(*check_ref.compare("", "あ")) is False,
      str((check_ref.compare("", "あ"), check_ref.compare("あ", ""))))
check("rev66：wav_seconds 读不出文件 ⇒ 0.0（不抛异常）",
      check_ref.wav_seconds(str(Path(__file__).resolve().parent / "_no_such_ref.wav")) == 0.0,
      str(check_ref.wav_seconds("_no_such_ref.wav")))


# ========== 10. ★2026-11-16：TTS 冷启动预热 / 服务不可用不白等 ==========
print("== 10. ★TTS 冷启动预热 / 服务不可用不白等 ==")
check("★服务就绪上限固定为 180.0s（真机冷启动口径）",
      tts._SERVICE_READY_TIMEOUT == 180.0, str(tts._SERVICE_READY_TIMEOUT))
check("★start_in_background 接受 role_key + on_ready（预热当前角色 / 就绪回调）",
      {"role_key", "on_ready"} <= set(inspect.signature(tts.start_in_background).parameters),
      str(inspect.signature(tts.start_in_background)))

_warm_calls = []
_o_warm_synth = tts.synthesize_to_file
with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as _warm_f:
    _warm_tmp = Path(_warm_f.name)


def _fake_warm_synth(role_key, text, text_language=None, **kw):
    _warm_calls.append((role_key, text, text_language))
    return str(_warm_tmp)


tts.synthesize_to_file = _fake_warm_synth
try:
    tts._warmup_tts("alice")
finally:
    tts.synthesize_to_file = _o_warm_synth
check("★预热送的是极短日语「はい。」，且文字语言为 ja",
      _warm_calls == [("alice", "はい。", "ja")], str(_warm_calls))
check("★预热产生的临时 wav 用完即删", not _warm_tmp.exists(), str(_warm_tmp))

_svc_calls = {"wait": 0}
_o_alive10 = tts._service_alive
_o_ensure10 = tts.ensure_running
_o_wait10 = tts._wait_service_ready
tts._service_alive = lambda: False
tts.ensure_running = lambda: False
tts._wait_service_ready = lambda *a, **k: _svc_calls.__setitem__("wait", _svc_calls["wait"] + 1) or True
with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as _svc_f:
    _svc_out = Path(_svc_f.name)
try:
    _no_svc = tts.synthesize("alice", "おはよう。", _svc_out)
finally:
    tts._service_alive = _o_alive10
    tts.ensure_running = _o_ensure10
    tts._wait_service_ready = _o_wait10
    try:
        _svc_out.unlink()
    except OSError:
        pass
check("★服务根本没装 / venv 不可用 ⇒ 立刻返回 False，不再白等 180s",
      _no_svc is False and _svc_calls["wait"] == 0, str((_no_svc, _svc_calls)))

import threading as _threading  # noqa: E402

_started = _threading.Event()
_ready = _threading.Event()
_started_roles = []
_o_ensure_start = tts.ensure_running
_o_wait_start = tts._wait_service_ready
_o_warm_start = tts._warmup_tts
tts.ensure_running = lambda: True
tts._wait_service_ready = lambda *a, **k: True
tts._warmup_tts = lambda role: (_started_roles.append(role), _started.set())
try:
    tts.start_in_background("alice", on_ready=_ready.set)
    _started.wait(2.0)
finally:
    tts.ensure_running = _o_ensure_start
    tts._wait_service_ready = _o_wait_start
    tts._warmup_tts = _o_warm_start
check("★start_in_background：服务就绪后确实用当前角色做一次预热",
      _started.is_set() and _started_roles == ["alice"], str(_started_roles))
check("★start_in_background：服务就绪时先触发 on_ready（供「语音模型已就绪」）",
      _ready.is_set())

print(f"共 {total[0]} 项断言，失败 {len(fails)} 项")
print("FAILED: " + ", ".join(fails) if fails else "ALL_OK")
sys.exit(1 if fails else 0)
