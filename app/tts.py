"""TTS 语音合成（说）：调用 GPT-SoVITS 本地 API，合成当前角色的日语语音并播放。

GPT-SoVITS 服务由 ensure_running() 自动拉起（端口 9880）。★安装目录**不写死**：
取自设置页的「安装位置」（`voice_model.install_root()`），见 `docs/02` §22.10。
"""
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import wave
from pathlib import Path

import numpy as np
import sounddevice as sd

# 「分次输出」的**间隔下限**（分次的音频切点处要插多少静音）—— 直接取纯函数模块里的
# 那个绝对值，别在 tts 里再写一份 0.30（两份常量必然漂移，见 docs/04 §4 防假绿清单）。
from .logging_setup import get_logger  # noqa: E402
from .split_reply import PAUSE_MIN as _SPLIT_PAUSE_MIN  # noqa: E402

# 本模块的 logger（★2026-10-08 第二十批 `rev64`）：每次合成留**一行**诊断 —— 真机报
# 「每次打开软件后的初次唤醒，合成的语音不完整（只合成了一句）」，靠这一行分清是
# 「送进来的日语本身就短」还是「TTS 冷启动的首个请求交回半截 wav、重试用尽仍交出它」。
LOG = get_logger("tts")

# 全局音量（0.0~1.0，1.0 为原始音量）。主程序通过 set_volume 设置，play_wav 播放时应用增益。
_volume = 0.5
# 全局静音开关：静音时播放增益为 0（音量值本身不变，便于点击喇叭图标恢复原音量）。
_muted = False

# ★「回复语言」的唯一真值（2026-09-30，管理 → 设定卡 页要显示它）。
#   含义：**聊天界面显示的语言恒为中文；这一项指的是合成语音说的语言**（用户口径）。
#   当前固定日语 —— 整条双语管线都建在它上面（`ai.py` 要求「日语在前 + `|||` 分界」、
#   流式分句按日语切、`tts` 按日语预处理），所以页面上它是**只读**的；
#   将来真做「改成中 / 英」时要动的是上面那一整套，届时这里就是唯一要改的取值入口。
DEFAULT_TEXT_LANGUAGE = "ja"
# 语言码 → 中文显示名（设定卡页与将来的设置项共用同一份，避免两处各写一张表）
TEXT_LANGUAGE_NAMES = {"zh": "中文", "en": "英语", "ja": "日语"}


def set_volume(v: float):
    """设置全局音量（0.0~1.0）。非法值回退到 0.5。"""
    global _volume
    try:
        _volume = max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        _volume = 0.5


def set_muted(m: bool):
    """设置全局静音开关（不影响音量值本身）。"""
    global _muted
    _muted = bool(m)


def is_muted() -> bool:
    """返回是否静音。"""
    return _muted


def _effective_volume() -> float:
    """播放时实际应用的音量：静音时返回 0，否则返回当前音量。"""
    return 0.0 if _muted else _volume


# GPT-SoVITS 服务地址
SOVITS_URL = "http://127.0.0.1:9880"

# 项目根目录（用于定位 voices 目录下的预录制音频）
BASE_DIR = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------- 安装位置（唯一真值）
#
# ★2026-09-27：`SOVITS_DIR` / `SOVITS_PY` 由**常量改成函数** —— 设置页那行「安装位置」是
#   唯一真值，**下载 / 卸载 / 运行时三方必须同源**（`docs/02` §22.10）。改之前这里是硬编码
#   `D:/GPT-SoVITS`，于是「把安装位置改到别处 → 下载/卸载都作用在那边 → 运行时却还去老地方找」
#   ⇒ 表象是「刚下完模型，AI 还是一声不吭」。
#
# ★能安全改成函数的前提是一件**已核实**的事实：`SOVITS_DIR` / `SOVITS_PY` / `ROLE_REF`
#   在**本模块之外没有任何引用**（外部只 `from .tts import synthesize*` / `play_wav` /
#   `set_volume` / `set_muted` / `ensure_running` / `start_in_background`）。
#   ★**动这里之前请重新核一遍** —— 一旦有人 `from .tts import SOVITS_DIR`，改成函数就是 ImportError。

LEGACY_SOVITS_DIR = "D:/GPT-SoVITS"       # 历史固定位置：本机那套环境装在这儿
LEGACY_REFS_DIR = "D:/GPT-SoVITS/refs"    # 参考音频的历史固定位置


def install_dir() -> str:
    """**安装根**（代码体 / `.venv` / 模型所在的那一层）。

    真值来自 `voice_model.install_root(load_config())` —— 用户显式指定的 → 本机已有安装
    （项目内 → `D:\\GPT-SoVITS`）→ 全新装到项目内。

    ★每次现读配置（不缓存）：这样在设置页改完「安装位置」，**下一次合成就会用新位置**。
      读配置文件只有几 KB，相对「合成一次要几秒」可以忽略。
    ★任何异常都**退回历史路径**而不是抛：「TTS 整个不可用」比「路径可能不准」糟得多。
    """
    try:
        from . import voice_model
        from .config import load_config
        return str(voice_model.install_root(load_config()))
    except Exception:  # noqa: BLE001
        return LEGACY_SOVITS_DIR


def sovits_py() -> str:
    """安装根里的 venv 解释器路径。"""
    try:
        from . import voice_model
        return str(voice_model.venv_python(install_dir()))
    except Exception:  # noqa: BLE001
        return LEGACY_SOVITS_DIR + "/.venv/Scripts/python.exe"


# 启动命令。★三条 `-s/-g` 里的是**相对 cwd（= 安装根）**的路径 ⇒ 安装位置怎么变都不用改它。
SOVITS_ARGS = [
    "api.py",
    "-s", "GPT_SoVITS/pretrained_models/gsv-v2final-pretrained/s2G2333k.pth",
    "-g", "GPT_SoVITS/pretrained_models/gsv-v2final-pretrained/s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt",
    "-d", "cpu",
    "-fp",
]

# 各角色参考音频配置（零样本克隆）。
# ★这里只存**文件名**，绝对路径由 `role_ref()` 现算（`refs/` 不跟着安装位置走，见下）。
# ★★`rev66`（2026-10-16 第二十二批）：`prompt_text` 必须与 `ref_name` **指向的这段音频逐字对应**。
#   真机 bug「**每次唤醒的第一句没有语音**」的根因**不在代码**，就在这两行数据：
#     `alice_ref.wav` 那时长 10.00s，而 `prompt_text` 只写到第 8.1s（末尾约 1.2s
#     「アリスは先生を…」没人认领）⇒ GPT-SoVITS 把 prompt 当**对齐锚点**，
#     锚点与音频一错位，生成端就**吞掉目标文本的开头**（实测：整段第一句「あっ、先生！」
#     4/4 次整句消失）；更坑的是这种坏样本**总长反而更长** ⇒ `_wav_too_short` 一次都不报。
#   ⇒ ①②换参考音频、③改 `prompt_text` 之后，**都必须**跑一遍 `tools/check_ref.py`
#      （转写参考音频 ↔ 逐字对拍 `prompt_text`，判据见该文件开头）；细则见 `docs/02 §42`。
ROLE_REF = {
    "alice": {
        "ref_name": "alice_ref.wav",
        "prompt_text": "ブルーアーカイブ。勇者よ、光があなたと共にあらんことを。ようこそ、先生。",
        "prompt_lang": "ja",
    },
    "ellen": {
        "ref_name": "ellen_ref.wav",
        "prompt_text": "走吧，好累。我出门了。嗯，我尾巴该护理。",
        "prompt_lang": "zh",
    },
}


def role_ref(role_key: str):
    """某个角色的参考音频配置（`ref_wav` **现算**）；角色不认识返回 `None`。

    `ref_wav` 解析顺序（`docs/02` §22.10.1）：
    `<安装根>/refs/<名字>` → **`<exe 同级>/refs/<名字>`** → `D:/GPT-SoVITS/refs/<名字>`。

    ★`refs/` **不是下载流水线的产物**（它是用户录好的音色样本，流水线不下它），
      所以它**不能简单跟着安装位置走** —— 逐处试：装到项目内的机器
      照样能用 `D:\\GPT-SoVITS\\refs` 里那份样本，安装根里恰好有 `refs/` 时也不会舍近求远。
    ★★2026-09-29 新增**中间那一级**：打包时把两个 `*_ref.wav` 放进成品包的 `refs/`
      （`IA_build/pack_stage.py` 的 `REFS_SHIP`）⇒ 别人从 Release 解压就自带参考音频，
      **不用手动往 GPT-SoVITS 目录里拷**。
      放**中间**（而非最前）是为了**不动既有语义**：你自己在 GPT-SoVITS 安装根
      换过样本 ⇒ 仍然以你那份为准；安装根没有（全新装的 GPT-SoVITS）⇒ 才用包里的。
    ★三处都没有时**返回默认那个路径**（不返回 `None`）：让上层照旧走「合成失败」，
      而不是在这里表现成「角色不存在」—— 两者的排查方向完全不同。
    """
    spec = ROLE_REF.get(role_key)
    if not spec:
        return None
    name = spec["ref_name"]
    for cand in (Path(install_dir()) / "refs" / name,
                 Path(BASE_DIR) / "refs" / name,    # ★随包带的那份（exe 同级）
                 Path(LEGACY_REFS_DIR) / name):
        if cand.is_file():
            return {"ref_wav": cand.as_posix(),
                    "prompt_text": spec["prompt_text"], "prompt_lang": spec["prompt_lang"]}
    return {"ref_wav": (Path(LEGACY_REFS_DIR) / name).as_posix(),
            "prompt_text": spec["prompt_text"], "prompt_lang": spec["prompt_lang"]}


def _service_alive() -> bool:
    """检测 GPT-SoVITS 服务是否已在运行（根路径会返回 400 但服务在线，需视 HTTPError 为在线）。"""
    try:
        urllib.request.urlopen(SOVITS_URL + "/", timeout=1.5)
        return True
    except urllib.error.HTTPError:
        return True  # 服务响应了（400 仅表示缺参数）
    except Exception:
        return False


_SERVICE_READY_TIMEOUT = 180.0


def _wait_service_ready(timeout: float | None = None) -> bool:
    """等待服务就绪（首次启动需加载模型约 1-2 分钟），超时返回 False。"""
    if timeout is None:
        timeout = _SERVICE_READY_TIMEOUT
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _service_alive():
            return True
        time.sleep(2)
    return _service_alive()


# 记录服务上次拉起时间，避免加载模型期间被重复 Popen；超时未就绪则允许重新拉起
_sovits_launched = {"ts": 0.0}


def ensure_running() -> bool:
    """检测 GPT-SoVITS 服务，未运行则后台拉起（隐藏窗口）。返回是否已就绪/已拉起。"""
    if _service_alive():
        _sovits_launched["ts"] = time.time()
        return True
    now = time.time()
    # 已在启动中（5 分钟内拉起过且仍在加载模型）则不重复拉起
    if _sovits_launched["ts"] and now - _sovits_launched["ts"] < 300:
        return True
    py = sovits_py()
    if not Path(py).exists():
        return False
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(
            [py] + SOVITS_ARGS,
            cwd=install_dir(),
            creationflags=flags,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _sovits_launched["ts"] = now
        return True
    except Exception:
        return False


def _warmup_tts(role_key: str) -> None:
    """服务就绪后用一句极短日语完成**首次推理**，让用户的首句不必承担冷启动。"""
    tmp = None
    try:
        LOG.info("TTS 预热开始（role=%s）", role_key)
        tmp = synthesize_to_file(role_key, "はい。", text_language=DEFAULT_TEXT_LANGUAGE)
        if tmp:
            LOG.info("TTS 预热完成（role=%s）", role_key)
        else:
            LOG.warning("TTS 预热失败（role=%s）⇒ 首句仍可能较慢", role_key)
    except Exception:  # noqa: BLE001
        LOG.warning("TTS 预热异常（role=%s）⇒ 不影响主流程", role_key, exc_info=True)
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass


def start_in_background(role_key: str | None = None, on_ready=None):
    """后台拉起服务；服务就绪且给了角色时顺手预热一次（不阻塞主程序启动）。

    `on_ready` 在**服务就绪、预热之前**调用（工作线程，调用方需自行转回主线程）。
    """
    def worker():
        if not ensure_running():
            LOG.warning("TTS 服务未拉起（安装目录 / venv 不可用）：%s", install_dir())
            return
        if not _wait_service_ready():
            LOG.warning("TTS 服务 %.0fs 内未就绪：%s", _SERVICE_READY_TIMEOUT, install_dir())
            return
        LOG.info("TTS 服务已就绪（冷启动完成）")
        if on_ready is not None:
            try:
                on_ready()
            except Exception:  # noqa: BLE001
                LOG.warning("TTS 就绪回调失败（不影响预热 / 合成）", exc_info=True)
        if role_key:
            _warmup_tts(role_key)

    threading.Thread(target=worker, daemon=True, name="tts-startup").start()


# 常见中英混排专有名词 → 日文（GPT-SoVITS 日语模式无法处理中文/英文，会导致合成失败）。
#
# ★★2026-09-30：**新增「角色名 / 称呼」一类**（用户报「中文的『爱丽丝』并没有正常合成语音」）。
#   模型偶尔会在**日语段**里把名字写成简体中文 —— 人设的「专有名词用日文写法」只举了
#   **网站名**的例子，没给角色名 / 称呼的例子（`persona/alice*.md` 的「回复语言」一节）。
#   最早记录于 devlog/2026-09-16：「愛**丽丝**がそばにいますよ」。GPT-SoVITS 的日语前端
#   读不了简体的「丽 / 丝 / 师」，表现是**合成失败（静音）或怪音**。
#   ⇒ 合成前统一换成日文写法（devlog 当时给的建议就是"合成前做一次替换"）。
# ★★**顺序要紧**：`replace` 按**插入顺序**执行，长的全名必须写在短的碎片前面
#   —— 否则「丽丝」先被替换掉，「爱丽丝」就永远匹配不上，只剩半截（「ア」+「リス」）。
# ★**不做**「删掉所有中日共有的汉字」：那会把「先生 / 愛 / 天気」这些正经日文汉字一起删掉。
#   没进表的简体字仍会漏 —— 遇到新的漏网字，往这里加一条即可（判据：日语里不这么写）。
_CN_EN_TO_JA = {
    # --- 角色名 / 称呼（模型偶尔写简体中文时的兜底；长的在前面）---
    "爱丽丝": "アリス", "愛丽丝": "アリス", "愛麗絲": "アリス", "爱麗丝": "アリス",
    "丽丝": "リス",                       # 兜底：只剩碎片时（如被拆开的「愛丽丝」）
    "艾莲": "エレン", "艾蓮": "エレン",
    "老师": "先生", "老師": "先生",
    # --- 网站 / 应用 ---
    "哔哩哔哩": "ビリビリ", "bilibili": "ビリビリ", "Bilibili": "ビリビリ",
    "B站": "ビリビリ", "b站": "ビリビリ",
    "pixiv": "ピクシブ", "Pixiv": "ピクシブ", "P站": "ピクシブ", "p站": "ピクシブ",
    "抖音": "ティックトック", "douyin": "ティックトック", "Douyin": "ティックトック",
    "力扣": "リートコード", "leetcode": "リートコード", "LeetCode": "リートコード",
    "MC百科": "エムシー百科", "mcmod": "エムシーモッド", "Mcmod": "エムシーモッド",
    "咕咕番": "ググ番", "gugu": "ググ", "Gugu": "ググ",
    "AGE动漫": "エージーアニメ", "agedm": "エージーディーエム", "Agedm": "エージーディーエム",
    "DeepSeek": "ディープシーク", "deepseek": "ディープシーク",
}


# ========== 口癖「邦邦卡邦」的写法归一（★2026-09-30 晚，第四批）==========
#
# ★★为什么需要：人设里给的模板是**简体中文**「邦邦卡邦」（`persona/alice*.md` 只把
#   规范读音「ばんばかばん」放在括号里），所以模型在**日语段**里并不照抄假名，
#   实测会写成（都抓到了实证）：
#       「邦邦カボン！」「邦邦カバン！」「バンバカバン！」「邦邦卡邦！」
#   （见 devlog/2026-09-30 §33 / §34 的实测输出）
#   这两种写法各有后果、都很糟：
#     ① 与 `synthesize_with_bang` 里的 BANG 串（`ばんばかばん`）**匹配不上**
#        ⇒ **不替换成预录音频** ⇒ 用户报的「邦邦卡邦语音没有用指定的音频替换」；
#     ② 「**邦邦**」是简体中文，GPT-SoVITS 日语前端读不了（同「爱丽丝」那种坑）
#        ⇒ 同一句话的合成时长**剧烈波动**：实测「…！新しい任務を獲得しました…」
#        一句在不同写法下分别是 1.70s / 5.70s / 6.74s / 9.34s
#        （正解应 ≈ 7s）⇒ 表现成「输出内容转化成的语音不完整 / 念成怪音」。
#   ⇒ 合上前统一归一成规范假名：替换认得它、TTS 也念得对。
#
# ★口径：**只归一「邦邦 × かばん/卡邦」这一族**（口癖是专有名词，且有「句首」用法约束），
#   不写「删掉所有简体中文」那种大扫除 —— 那会把正经内容也一并改掉。
#   模式放宽到「ばんば/バンバ/邦邦 + かばん族」，是为了吃下模型可能写出的**新变体**；
#   单独出现「ばんばん」（无后接かばん）不会被匹配。
_BANG_CANON = "ばんばかばん"
_BANG_PAT = re.compile(
    r"(?:ばんばん?|バンバン?|邦邦)"                    # 起手：ばんば(ん) / バンバ(ん) / 邦邦
    r"(?:かばん|カバン|カボン|かボン|カ邦|卡邦|卡バン)"   # 后接「卡邦」的各种写法
)


def normalize_bang(text: str) -> str:
    """把口癖「邦邦卡邦」的各种写法统一成规范假名 `ばんばかばん`（幂等、纯函数）。

    两处调用缺一不可：`_preprocess_ja_text`（给 TTS 一个能念的文本）与
    `synthesize_with_bang`（让「预录音频替换」认得出来）。
    """
    return _BANG_PAT.sub(_BANG_CANON, text or "")


# 「纯标点 / 纯空白」片段（切口癖之后常会剩下「——！」这种）。送去合成是白跑一次 HTTP，
# 拿回来的还是一段怪音频（GPT-SoVITS 对只有标点的输入行为不确定）⇒ `synthesize_with_bang`
# 里直接跳过（2026-10-08，第十七批 `rev61`；落点见方案 §11 的「纯标点片段跳过」）。
_PUNCT_ONLY_CHARS = "！!?？。．.,，、；;：:…—－–~～\"'“”‘’「」『』（）()【】[] \t\n\r"


def _is_punct_only(text: str) -> bool:
    """整段只有标点 / 空白（⇒ 不值得送合成）？空串返回 False。"""
    s = text or ""
    return bool(s) and all(ch in _PUNCT_ONLY_CHARS for ch in s)


def _preprocess_ja_text(text: str) -> str:
    """预处理日语文本：
    - 口癖「邦邦卡邦」的**各种写法**先归一成假名（★2026-09-30 晚；见 `normalize_bang`）；
    - 顿号"、"和空格会导致 GPT-SoVITS 合成静音，替换成句号；
    - 中英混排专有名词（B站/pixiv 等）换成日文，避免合成失败；
    - 删除残留的拉丁字母（GPT-SoVITS 日语模式无法处理英文）。
    """
    text = normalize_bang(text)
    text = text.replace("、", "。")
    text = text.replace("\n", "。")  # 换行归一为句末，便于后续按句切分
    text = re.sub(r"[ \t]+", "。", text)
    for cn, ja in _CN_EN_TO_JA.items():
        text = text.replace(cn, ja)
    text = re.sub(r"[A-Za-z]+", "", text)  # 删除残留拉丁字母
    text = re.sub(r"。+", "。", text)
    return text


# GPT-SoVITS 对「单行」文本有硬上限：early_stop_num = hz * max_sec = 50 × 54 ≈ 2700
# 语义 token（约 54 秒），超长单行会被服务端**静默截断**（只合成前半段，不报错）。
# 而服务端 api.py 里 `texts = text.split("\n")` 会逐行合成、拼接成同一段音频，
# 因此把长文本按句拆成多行（每行 ≤ _JA_LINE_MAX_CHARS）即可拿到完整语音。
_JA_LINE_MAX_CHARS = 50


def _split_ja_for_sovits(text: str, max_chars: int = _JA_LINE_MAX_CHARS) -> str:
    """把长日语文本按句末标点拆成多行（每行 ≤ max_chars 字），用换行连接。

    目的：规避 GPT-SoVITS 单行 54s（约 2700 语义 token）的静默截断，保证整段日语
    都被合成；多行会由服务端逐行合成并拼接为同一段音频（api.py: text.split("\\n")）。
    短文本（≤ max_chars）原样返回，不引入换行，保持原有行为。
    """
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text
    # 按句末标点分句（保留标点），尽量让换行落在句子边界，听感更自然
    sentences = [s for s in re.split(r"(?<=[。！？!?])", text) if s]
    lines: list[str] = []
    cur = ""
    for s in sentences:
        # 单句本身超长（整段无标点的长串）→ 按 max_chars 硬切
        while len(s) > max_chars:
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(s[:max_chars])
            s = s[max_chars:]
        if not s:
            continue
        if len(cur) + len(s) <= max_chars:
            cur += s
        else:
            if cur:
                lines.append(cur)
            cur = s
    if cur:
        lines.append(cur)
    return "\n".join(lines)


def _wav_is_silent(data: bytes, threshold: float = 0.005) -> bool:
    """检测 wav 字节数据是否静音（RMS < 阈值），静音视为合成失败。"""
    try:
        import io
        with wave.open(io.BytesIO(data)) as f:
            n = f.getnframes()
            if n == 0:
                return True
            samples = np.frombuffer(f.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
        return float(np.sqrt(np.mean(samples ** 2))) < threshold
    except Exception:
        return True


# 「合成结果明显偏短」的判据（★2026-09-30 晚，第四批）。
# 参照：devlog/2026-09-15 实测日语 `r ≈ 0.167 s/字`。阈值取 55% —— 宽到不吃正常语速/停顿的
# 天然起伏（实测稳定时极差 ≈ ±10%），窄到能抓住实测那个离群值（1.70s vs 应有 ≈ 5.5s）。
_EXPECT_SEC_PER_CHAR = 0.167
_TOO_SHORT_RATIO = 0.55
_TOO_SHORT_MIN_CHARS = 8      # 太短的句子本身不足 1.5s，估算噪声大 ⇒ 不判


def _wav_seconds(data: bytes) -> float:
    """wav 字节数据的时长（秒）；读不出来返回 0.0。"""
    try:
        import io
        with wave.open(io.BytesIO(data)) as f:
            sr = f.getframerate()
            return (f.getnframes() / sr) if sr else 0.0
    except Exception:
        return 0.0


def _wav_too_short(data: bytes, text: str, ratio: float = _TOO_SHORT_RATIO) -> bool:
    """合成结果是否**明显短于**按字数估的时长（= 只念出了开头一部分）。

    ★为什么需要：GPT-SoVITS 偶尔会「只合成一小段就收尾」，而那段音频**并不是静音**
      （`_wav_is_silent` 抓不到）⇒ 以前被当成成功直接播出去，用户听到的就是
      「输出内容转化成的语音不完整」。实测：同一句 24 字日语两次下发分别得
      1.70s / 5.02s（后者才对）；见 devlog/2026-09-30 §34。
    ★只判「长到值得判」的句子（≥ `_TOO_SHORT_MIN_CHARS` 字），避免短句误伤。
    """
    n = len((text or "").replace("\n", "").strip())
    if n < _TOO_SHORT_MIN_CHARS:
        return False
    sec = _wav_seconds(data)
    if sec <= 0:
        return False          # 读不出时长 ⇒ 不判（保守放行，交给静音判据兜）
    return sec < _EXPECT_SEC_PER_CHAR * n * ratio


def _log_synth(role_key: str, lang: str, text: str, attempts: int, sec: float,
               too_short: bool) -> None:
    """★诊断（2026-10-08 第二十批 `rev64`）：**每次合成恰好留一行**。

    真机 bug「每次打开软件后的**初次唤醒**，合成的语音不完整（只合成了一句）」有两个候选：
    ①送进来的日语本身少了半句（已由 `ai._lang_boundary` 的流式判据修掉）；
    ②TTS **冷启动的首个请求**返回半截 wav，而重试用尽后仍把最长的那份交出去
      （`_wav_too_short` 那条路径 —— 有声音但是残的，看日志才知道）。
    ⇒ 这一行同时给出「字数 / 实际秒数 / 期望秒数 / 重试了几次 / 是否偏短」，一眼分清。
    """
    n = len((text or "").replace("\n", "").strip())
    LOG.info("TTS 合成 role=%s lang=%s 字数=%d 尝试=%d wav=%.2fs 期望≈%.2fs%s",
             role_key, lang, n, attempts, sec, _EXPECT_SEC_PER_CHAR * n,
             "（★偏短，重试已用尽）" if too_short else "")


def _reject_ja(text: str) -> bool:
    """`text_language == "ja"` 的**语言白名单**：这份文本看起来像日语吗？

    ★唯一判据在 `ai.ja_usable`（有平假名 ⇒ 日语；否则 ≤4 字豁免）—— 这里只**延迟导入**它：
      ① `tts` 顶层不该为了一个判据去背 `openai`；② 判据只有一份，别在两处各写一遍。
    ★导入失败（探针把 `app.ai` 换掉等）⇒ **放行**：绝不能让一道守卫把「本来能出声」
      变成「一声不吭」。
    """
    try:
        from .ai import ja_usable
    except Exception:  # noqa: BLE001
        return False
    return not ja_usable(text)


def synthesize(role_key: str, text: str, out_path, retries: int = 3, text_language: str = DEFAULT_TEXT_LANGUAGE) -> bool:
    """调用 GPT-SoVITS 合成 text，保存 wav 到 out_path。返回是否成功。

    首次启动服务需加载模型（约 1-2 分钟），合成前会等待服务就绪（最多 180s）。
    合成结果会做**两项**体检，不过关就重试（都重试失败则交出最长的一份，保证有声音）：
      - 静音（GPT-SoVITS 偶发静音）；
      - **明显偏短**（偶发「只念出开头一部分」，见 `_wav_too_short`）。
    """
    ref = role_ref(role_key)
    if not ref or not ref["ref_wav"]:
        return False
    # 空文本不合成
    if not text or not text.strip():
        return False
    # ★★`rev65`：**语言白名单**（最后一道防线，见 docs/02 §41.3）。模型把中文写进「日语：」
    #   那一槽时（真机 bug「合成出的语音没有实际意义、不是日语」），上游那道闸门
    #   （`ai.ja_usable`：流式放行 + 收尾 + 非流式）会先拦；这里再拦一次 ⇒
    #   **怪音永远到不了用户耳朵**。判据只有一份，这里不重写。
    #   ★本出口**不走 `_log_synth`**：它自己打一条 ERROR，比那行体检信息更直接
    #     （`smoke_tts` 钉的是「三条出口恰好三行」，别在这里再加一行）。
    if text_language == "ja" and _reject_ja(text):
        LOG.error("拒绝把非日语文本送进日语 TTS（没有假名、且不短）：%r", text[:40])
        return False
    # 日语文本预处理：顿号/空格 → 句号（避免 GPT-SoVITS 合成静音）
    if text_language == "ja":
        text = _preprocess_ja_text(text)
        # 长文本按句拆行，规避服务端单行 54s 静默截断（否则只念出一部分）
        text = _split_ja_for_sovits(text)
    # 确保服务已启动并等待就绪
    if not _service_alive():
        if not ensure_running():
            LOG.warning("TTS 服务未拉起（安装目录 / venv 不可用）：%s", install_dir())
            return False
        if not _wait_service_ready():
            LOG.warning("TTS 服务 %.0fs 内未就绪：%s", _SERVICE_READY_TIMEOUT, install_dir())
            return False
        LOG.info("TTS 服务已就绪（冷启动完成）")
    params = {
        "refer_wav_path": ref["ref_wav"],
        "prompt_text": ref["prompt_text"],
        "prompt_language": ref["prompt_lang"],
        "text": text,
        "text_language": text_language,
        "top_k": 15,
        "top_p": 1.0,
        "temperature": 1.0,
        "speed": 1.0,
    }
    url = SOVITS_URL + "/?" + urllib.parse.urlencode(params)
    best = None            # 重试期间**最长**的一份：都偏短时至少还给得出声音
    best_sec = 0.0
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=300) as resp:
                data = resp.read()
            # 有效 wav 且非静音才算候选
            if len(data) > 44 and not _wav_is_silent(data):
                sec = _wav_seconds(data)
                if best is None or sec > best_sec:
                    best, best_sec = data, sec
                # ★三项都要过：非静音、而且**长度对得上**（防「只念出开头一部分」）
                if not _wav_too_short(data, text):
                    Path(out_path).write_bytes(data)
                    _log_synth(role_key, text_language, text, attempt + 1, sec, False)
                    return True
        except Exception:
            LOG.debug("单次 TTS 合成尝试失败，继续重试/回退", exc_info=True)
        if attempt < retries - 1:
            time.sleep(1)
    # 重试用尽：偏短的一份也比没有强 —— 交出最长的，保持「有声音」这一既有语义
    # （★别在这里改成 return False：那会让「偶发偏短」直接变成「完全没声音」，更糟）
    if best is not None:
        Path(out_path).write_bytes(best)
        # ★诊断：这一次交出去的正是**偏短**的那份（= 用户听到「语音不完整」）⇒ 必须留痕
        _log_synth(role_key, text_language, text, retries, best_sec, True)
        return True
    _log_synth(role_key, text_language, text, retries, 0.0, True)
    return False


def _trim_leading_silence(audio: np.ndarray, sr: int, threshold: float = 0.01, keep_before: float = 0.02) -> np.ndarray:
    """去除开头静音段（GPT-SoVITS 合成结果开头有约 0.5-0.6s 静音）。"""
    frame = max(1, int(sr * 0.01))  # 10ms 帧
    for i in range(0, len(audio) - frame, frame):
        if float(np.sqrt(np.mean(audio[i:i + frame] ** 2))) > threshold:
            start = max(0, i - int(sr * keep_before))
            return audio[start:]
    return audio  # 全静音，保持原样


def _fire_started(on_started):
    """触发「声音真正开始」回调；回调里出错不能连带把播放搞崩。"""
    if on_started is not None:
        try:
            on_started()
        except Exception:  # noqa: BLE001
            LOG.debug("播放开始回调异常已忽略", exc_info=True)


def _fire_segment(on_segment, index):
    """触发「第 index 段（0 基）要开口了」回调（分次输出用）。

    与 `_fire_started` 同一套：回调里出错不能把播放带崩。★`index` 只传 int ——
    实现方要把它 emit 到 Qt 信号里跨线程回主界面，跨线程只许传 str/int。
    """
    if on_segment is not None:
        try:
            on_segment(int(index))
        except Exception:  # noqa: BLE001
            LOG.debug("分段播放回调异常已忽略", exc_info=True)


def _nearest_valley(audio, pos: int, sr: int, window: float = 0.15,
                    frame: float = 0.01) -> int:
    """在 `pos` 附近（±`window` 秒）找一个**振幅波谷**，返回它的样本下标。

    分次的切点先按「字数占比」估算，直接照估算点切会**切在字中间**（爆音 / 半个音）。
    这里在估算点附近逐个 10ms 帧量 RMS，取最安静的那一帧当切点 ——
    句子之间的自然停顿处本来就是低振幅区，所以这一步基本都能吸对。
    """
    n = len(audio)
    if n <= 0 or sr <= 0:
        return 0
    pos = min(max(int(pos), 0), n - 1)
    f = max(1, int(sr * frame))
    lo = max(0, pos - int(sr * window))
    hi = min(n, pos + int(sr * window) + f)
    best, best_rms = pos, None
    i = lo
    while i + f <= hi:
        rms = float(np.sqrt(np.mean(audio[i:i + f] ** 2)))
        if best_rms is None or rms < best_rms:
            best_rms, best = rms, i + f // 2
        i += f
    return min(max(best, 0), n)


def _split_audio(audio, sr: int, cuts, pauses):
    """按**字数占比**把整段音频切开、在切点插静音；返回 `(新音频, 段起点下标)`。

    - `cuts`：累计占比（N 段 ⇒ N-1 个值，`split_reply.segment_ratios` 的产物）；
    - `pauses`：每个切点处要插的静音秒数（`split_reply.split_schedule` 的产物）；
    - 返回的「段起点」取**静音开始处** —— 第 i 段的文字应当在第 i 段声音**之前那个停顿里**
      出现（用户在看的那一刻正好是停顿，然后下一段话说出来）。
    `cuts` 为空（整段输出 / 回退路径）时原样返回、不做任何事。
    """
    n = len(audio)
    cut_list = tuple(cuts or ())
    if not cut_list or n <= 0 or sr <= 0:
        return audio, []
    pause_list = tuple(pauses or ())
    points: list[int] = []
    for r in cut_list:
        p = int(round(min(max(float(r), 0.0), 1.0) * n))
        p = _nearest_valley(audio, p, sr)
        if points and p <= points[-1]:
            # 相邻切点不能重合 / 逆序：否则会插出一个 0 长的段、两个段边界挤在一起
            p = points[-1] + max(1, int(sr * 0.05))
        if p >= n:
            break
        points.append(p)
    if not points:
        return audio, []
    pieces: list[np.ndarray] = []
    marks: list[int] = []
    prev = 0
    for i, p in enumerate(points):
        pieces.append(audio[prev:p])
        marks.append(sum(len(x) for x in pieces))
        pause = float(pause_list[i]) if i < len(pause_list) else _SPLIT_PAUSE_MIN
        pieces.append(np.zeros(max(0, int(sr * pause)), dtype=np.float32))
        prev = p
    pieces.append(audio[prev:])
    return np.concatenate(pieces), marks


def play_wav(path, on_started=None, cuts=None, pauses=None, on_segment=None) -> float:
    """播放 wav（去开头静音后），返回时长（秒）。

    优先用 sounddevice 流式分块播放：每块写入前应用最新音量，实现播放中拖动滑块实时调音量；
    sounddevice 不可用（设备异常等）时回退 winsound 一次性播放。

    `on_started`：**声音真正开始**的那一刻回调（可选）。调用方靠它把「界面显示文字」
    与「听到声音」对齐 —— 打开设备（`sd.OutputStream`）、读文件等耗时都发生在那之前，
    若在调用本函数**之前**就显示文字，真机上会「先看见字、后听见声」（实测差 0.5s 以上）。
    所以界面文字必须挂在这个回调上，而不是 play 之前。

    ★**分次输出**（2026-10-08，第十七批 `rev61`）的可选三件套 —— 落地口径见
    `new-proj/角色分次输出方案.md` §13（做法 B2：字和声都分）：

    - `cuts`：各段边界的**累计字数占比**（N 段 ⇒ N-1 个值，见 `split_reply.segment_ratios`）；
    - `pauses`：每个边界处要插的静音秒数（见 `split_reply.split_schedule`）；
    - `on_segment(i)`：第 i 段（0 基，`i ≥ 1`）**要开口**的那一刻回调 ⇒ 调用方据此把
      那一段文字冒出来。于是「文字与声音同刻」这条不变式对**每一段**都成立。

    切点先按占比估算、再**就近吸到振幅波谷**（见 `_nearest_valley`），免得切在字中间。
    ★winsound 回退路径**不插静音、也不切音频**（方案 §13.3）：声音是连续的，但
      `on_segment` **仍按估算时间补齐** —— 少报一个，调用方的「分次中」状态就永远走不完
      （表现为**永久禁听**，见方案 §9.3 的「持续否决」）。
    """
    with wave.open(str(path), "rb") as f:
        sr = f.getframerate()
        n = f.getnframes()
        data = f.readframes(n)
    audio = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
    # 去掉合成结果开头的静音，避免"开头丢字"（用原始振幅判断，避免音量小影响裁剪）
    audio = _trim_leading_silence(audio, sr)
    # 回退路径（winsound）用**未切**的那份：它不插静音（方案 §13.3）
    plain = audio
    # 分次：按占比切 + 插静音（`marks` = 各段起点在**切过之后的音频**里的样本下标）
    audio, marks = _split_audio(audio, sr, cuts, pauses)
    # 开头补 80ms 静音，兜底设备启动延迟（先于 on_started 送进缓冲 = 设备暖机，
    # 于是 on_started 之后紧接着就是人声，不会把这段静音算成额外的「文字先行」）
    lead = np.zeros(int(sr * 0.08), dtype=np.float32)
    duration = (len(lead) + len(audio)) / sr if sr else 0.0  # 实际播放时长（trim + lead 后）

    # 流式分块播放：每块实时应用当前音量（音量 > 0 时始终有声，只是轻重不同）
    CHUNK_SEC = 0.1  # 每 100ms 一块，音量变化约 100ms 内生效
    chunk = max(1, int(sr * CHUNK_SEC))
    try:
        import sounddevice as sd
        stream = sd.OutputStream(samplerate=sr, channels=1, dtype="float32", blocksize=chunk)
        stream.start()
        try:
            # 前导静音先入缓冲（此时设备已在跑），随后立刻回调「声音开始」——
            # 这一刻之后紧接着就是人声，界面文字此刻出现才叫「同刻」。
            stream.write((lead * _effective_volume()).astype(np.float32))
            _fire_started(on_started)
            seg_next = 0        # 下一个要报的段号（段 0 已由 on_started 报过：它就是「文字与声音同刻」）
            for start in range(0, len(audio), chunk):
                # 走到某个「段起点」→ 报一次：那一段文字此刻出现，与它自己的声音同刻
                while seg_next < len(marks) and len(lead) + start >= marks[seg_next]:
                    _fire_segment(on_segment, seg_next + 1)
                    seg_next += 1
                seg = audio[start:start + chunk]
                # 实时读取最新音量/静音状态（拖动滑块或点击喇叭时下一块立即生效）
                seg = (seg * _effective_volume()).astype(np.float32)
                stream.write(seg)
        finally:
            stream.stop()
            stream.close()
        return duration
    except Exception:
        LOG.debug("sounddevice 播放失败，回退 winsound", exc_info=True)

    # 回退：winsound 一次性播放（异步 + 按时长等待，避免同步播放被拖动打断）
    import winsound
    fd, tmp = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        _write_wav_mono(tmp, np.concatenate([lead, plain]) * _effective_volume(), sr)
        winsound.PlaySound(tmp, winsound.SND_FILENAME | winsound.SND_ASYNC)
        _fire_started(on_started)  # 异步播放已下发 → 声音从这里开始
        duration = (len(lead) + len(plain)) / sr if sr else 0.0
        # ★不插静音 / 不切音频，但**段边界回调照报**（按占比估算的时间点）——
        #   见 docstring：少报一个，调用方就永久卡在「分次中」。
        elapsed = 0.0
        for i, r in enumerate(cuts or ()):
            t = (len(lead) + min(max(float(r), 0.0), 1.0) * len(plain)) / sr if sr else 0.0
            time.sleep(max(0.0, t - elapsed))
            elapsed = max(elapsed, t)
            _fire_segment(on_segment, i + 1)
        time.sleep(max(0.0, duration + 0.15 - elapsed))  # 略加余量，覆盖异步启动延迟
    finally:
        try:
            winsound.PlaySound(None, 0)
        except Exception:
            LOG.debug("停止 winsound 播放异常已忽略", exc_info=True)
        try:
            os.remove(tmp)
        except OSError:
            pass
    return duration


def synthesize_to_file(role_key: str, text: str, text_language: str = DEFAULT_TEXT_LANGUAGE, target_rms=None):
    """合成到临时文件，返回路径；失败返回 None。调用方负责删除文件。

    target_rms 非空时，把合成音频响度（RMS）对齐到该值，用于与预录制音频（邦邦卡邦）响度统一。
    """
    fd, tmp = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    if synthesize(role_key, text, tmp, text_language=text_language):
        if target_rms and target_rms > 0:
            try:
                samples, sr = _read_wav_mono(tmp)
                samples = _normalize_to_rms(samples, target_rms)
                _write_wav_mono(tmp, samples, sr)
            except Exception:
                LOG.debug("临时音频归一化失败，保留原始版本", exc_info=True)
        return tmp
    try:
        os.remove(tmp)
    except OSError:
        pass
    return None


def _read_wav_mono(path):
    """读 wav，返回 (float32 单声道 samples, 采样率)。"""
    with wave.open(str(path), "rb") as f:
        sr = f.getframerate()
        ch = f.getnchannels()
        data = f.readframes(f.getnframes())
    samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        samples = samples.reshape(-1, ch).mean(axis=1)
    return samples, sr


def _normalize_to_rms(audio: np.ndarray, target_rms: float) -> np.ndarray:
    """把音频响度（RMS）按比例缩放到 target_rms，用于让合成音频与预录制音频响度一致。"""
    if not target_rms or target_rms <= 0:
        return audio
    cur = float(np.sqrt(np.mean(audio ** 2)))
    if cur <= 0:
        return audio
    gain = target_rms / cur
    return (audio * gain).astype(np.float32)


# 邦邦卡邦预录制音频响度（RMS）缓存：{role_key: float | None}
_bang_rms_cache = {}


def _bang_loudness_rms(role_key: str):
    """计算 voices/{role_key}/邦邦卡邦/ 下预录制音频的平均 RMS，作为响度对齐基准。

    无预录制音频（如艾莲）返回 None，表示不做响度归一化。结果缓存，避免每次播放都读文件。
    """
    if role_key in _bang_rms_cache:
        return _bang_rms_cache[role_key]
    import glob
    files = glob.glob(str(BASE_DIR / "voices" / role_key / "邦邦卡邦" / "*.wav"))
    rms_list = []
    for f in files:
        try:
            samples, _sr = _read_wav_mono(f)
            rms = float(np.sqrt(np.mean(samples ** 2)))
            if rms > 0:
                rms_list.append(rms)
        except Exception:
            continue
    target = float(np.mean(rms_list)) if rms_list else None
    _bang_rms_cache[role_key] = target
    return target


def _resample(samples: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """线性插值重采样到目标采样率。"""
    if src_sr == dst_sr:
        return samples
    n_out = max(1, int(len(samples) * dst_sr / src_sr))
    x_old = np.linspace(0.0, 1.0, len(samples), endpoint=False)
    x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
    return np.interp(x_new, x_old, samples).astype(np.float32)


def _write_wav_mono(path, samples: np.ndarray, sr: int):
    """写 float32 单声道 samples 到 wav。"""
    audio16 = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes(audio16.tobytes())


def synthesize_with_bang(role_key: str, text: str, text_language: str = DEFAULT_TEXT_LANGUAGE):
    """合成日语语音；若含口癖「邦邦卡邦」，该部分用 voices/{role}/邦邦卡邦/ 下随机预录制音频替换。

    ★口癖的**各种写法**（`ばんばかばん` / `バンバカバン` / `邦邦カバン` / `邦邦卡邦` …）会先
      归一成规范假名再判（`normalize_bang`）—— 模型实测并不照抄人设括号里的假名，
      不归一就永远匹配不上 ⇒ 预录音频替换整条失效（见 `normalize_bang` 的注释）。

    返回临时文件路径或 None（调用方负责删除）。
    """
    BANG = _BANG_CANON
    text = normalize_bang(text)
    # 响度对齐基准：合成音频对齐到邦邦卡邦预录制音频的 RMS（无则 None，不归一化）
    target_rms = _bang_loudness_rms(role_key)
    if BANG not in text:
        return synthesize_to_file(role_key, text, text_language, target_rms=target_rms)
    import glob
    import random
    bang_files = glob.glob(str(BASE_DIR / "voices" / role_key / "邦邦卡邦" / "*.wav"))
    bang_path = random.choice(bang_files) if bang_files else None
    TARGET_SR = 32000
    audio_segments = []
    parts = text.split(BANG)
    for i, part in enumerate(parts):
        # ★纯标点片段**不送合成**（切口癖后留下的「——！」这类）：
        #   白跑一次 HTTP，拿回来的还会是一段怪音频。
        if part.strip() and not _is_punct_only(part):
            tmp = synthesize_to_file(role_key, part, text_language, target_rms=target_rms)
            if tmp:
                seg, sr = _read_wav_mono(tmp)
                audio_segments.append(_resample(seg, sr, TARGET_SR))
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        if i < len(parts) - 1 and bang_path:
            # 邦邦卡邦段保持原响度（它本身就是基准，不再归一化）
            seg, sr = _read_wav_mono(bang_path)
            audio_segments.append(_resample(seg, sr, TARGET_SR))
    if not audio_segments:
        return None
    audio = np.concatenate(audio_segments)
    fd, out = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    _write_wav_mono(out, audio, TARGET_SR)
    return out


def speak(role_key: str, text: str, on_done=None):
    """后台线程：合成日语语音并播放。on_done(ok, duration_seconds)。"""
    def worker():
        fd, tmp = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            ok = synthesize(role_key, text, tmp)
            if not ok:
                if on_done:
                    on_done(False, 0.0)
                return
            duration = play_wav(tmp)
            if on_done:
                on_done(True, duration)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass

    threading.Thread(target=worker, daemon=True).start()
