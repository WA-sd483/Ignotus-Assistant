# -*- coding: utf-8 -*-
"""冒烟测试：ASR 双引擎路由、热词字符串、结果融合与配置回退（`rev77`）。

不加载真实模型、不碰麦克风；只验纯逻辑和接线结构。

跑法：.venv\\Scripts\\python.exe tests\\smoke_asr_router.py
"""
import ast
import sys
import tempfile
from collections import deque
from pathlib import Path

import numpy as np

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

from app import command_registry as cr  # noqa: E402
from app import config as cfgmod  # noqa: E402
from app import tools  # noqa: E402
from app.asr import (  # noqa: E402
    MicListener,
    QWEN3_HOTWORD_CHAR_BUDGET,
    QWEN3_HOTWORD_MAX_TERMS,
    build_qwen3_hotwords,
    build_hotwords_string,
    canonicalize_command_text,
    find_hotword_model_dir,
    find_qwen3_model_dir,
    find_sense_voice_model,
    fuse_command_text,
)

fails = []
total = [0]


def check(name, cond, extra=""):
    total[0] += 1
    print(("  OK   " if cond else "  FAIL ") + name + (f"  <{extra}>" if extra else ""))
    if not cond:
        fails.append(name)


print("== 1. 模型目录探测 ==")
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    hot = root / "asr_hotword"
    hot.mkdir()
    for name in ("encoder.onnx", "decoder.onnx", "joiner.onnx", "tokens.txt"):
        (hot / name).write_bytes(b"")
    check("热词模型四件套齐全时能定位", find_hotword_model_dir(root) == hot)
    check("空目录不会误报热词模型", find_hotword_model_dir(root / "missing") is None)

    sv = root / "sv"
    sv.mkdir()
    (sv / "tokens.txt").write_text("x 0\n", encoding="utf-8")
    (sv / "model.int8.onnx").write_bytes(b"")
    (sv / "model.onnx").write_bytes(b"")
    model, directory = find_sense_voice_model(root)
    check("同目录有 fp32 时优先 model.onnx", model.name == "model.onnx" and directory == sv)
    (sv / "model.onnx").unlink()
    model, _ = find_sense_voice_model(root)
    check("没有 fp32 时回退 model.int8.onnx", model.name == "model.int8.onnx")

    qw = root / "asr_qwen3"
    qw.mkdir(); (qw / "tokenizer").mkdir()
    for name in ("conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx"):
        (qw / name).write_bytes(b"")
    check("Qwen3 模型目录能定位", find_qwen3_model_dir(root) == qw)


print("== 2. 动态热词字符串 ==")
hotwords = build_hotwords_string(["绝区零", "微信", "绝区零", "b站", "bilibili", ""])
check("中文词按字切 token", "绝 区 零" in hotwords, hotwords)
check("中文别名也进入热词", "微 信" in hotwords, hotwords)
check("重复词只保留一次", hotwords.count("绝 区 零") == 1, hotwords)
check("混排词保留中文字符", "b 站" in hotwords, hotwords)
check("纯英文整词不塞进 cjkchar 热词", "b i l i b i l i" not in hotwords, hotwords)
check("空词被忽略", "//" not in hotwords, hotwords)
qwen_hotwords = build_qwen3_hotwords(["绝区零", "微信", "绝区零", "原神"])
check("Qwen3 热词用逗号分隔且去重", qwen_hotwords == "绝区零,微信,原神", qwen_hotwords)
_many_terms = [f"软件名称{i:02d}" for i in range(40)] + ["绝区零"]
_budgeted = build_qwen3_hotwords(_many_terms)
check("Qwen3 热词受总字符预算限制", len(_budgeted) <= QWEN3_HOTWORD_CHAR_BUDGET,
      f"{len(_budgeted)} / {QWEN3_HOTWORD_CHAR_BUDGET}")
check("Qwen3 热词受条数限制", _budgeted.count(",") + 1 <= QWEN3_HOTWORD_MAX_TERMS,
      str(_budgeted.count(",") + 1))
check("Qwen3 超长词不会挤爆提示词", len(build_qwen3_hotwords(["超" * 20, "绝区零"])) <= 5)


print("== 3. 槽位提取 ==")
check("「打开觉区铃」槽位", cr.action_slot("打开觉区铃") == "觉区铃",
      cr.action_slot("打开觉区铃"))
check("「帮我搜索绝区零攻略」槽位", cr.action_slot("帮我搜索绝区零攻略") == "绝区零攻略",
      cr.action_slot("帮我搜索绝区零攻略"))
check("「看看桌面」槽位", cr.action_slot("看看桌面") == "桌面", cr.action_slot("看看桌面"))
check("聊天句没有动作槽位", cr.action_slot("今天天气不错") == "")


print("== 4. 热词结果融合 ==")
TERMS = ("绝区零", "微信")
check("同音误识别被热词结果修正",
      fuse_command_text("打开觉区铃", "打开绝区零", TERMS) == "打开绝区零")
check("第一遍已精确命中微信时不覆盖",
      fuse_command_text("打开微信", "打开绝区零", TERMS) == "打开微信")
check("两个不同软件不互相覆盖",
      fuse_command_text("打开绝地求生", "打开绝区零", TERMS) == "打开绝地求生")
check("带疑问尾巴的聊天句不覆盖",
      fuse_command_text("打开绝区零好玩吗", "打开绝区零", TERMS) == "打开绝区零好玩吗")
check("不是动作句时不用热词结果",
      fuse_command_text("今天天气不错", "打开绝区零", TERMS) == "今天天气不错")
check("热词结果只有实体、没有动作时不覆盖",
      fuse_command_text("打开觉区铃", "绝区零", TERMS) == "打开觉区铃")
check("搜索结果同样可被修正",
      fuse_command_text("搜索觉区铃攻略", "搜索绝区零攻略", TERMS) == "搜索绝区零攻略")
check("没有热词表时保持原结果",
      fuse_command_text("打开觉区铃", "打开绝区零", ()) == "打开觉区铃")


print("== 5. 动作文本实体规范化 ==")
TERMS2 = ("绝区零", "鸣潮", "原神", "记事本", "记事板")
check("同音 App 名规范化", canonicalize_command_text("打开明朝", TERMS2) == "打开鸣潮")
check("搜索尾巴保留并规范化", canonicalize_command_text("搜索绝取零攻略", TERMS2) == "搜索绝区零攻略")
check("已精确的词不改写", canonicalize_command_text("打开原神", TERMS2) == "打开原神")
check("合法短名不互相改写", canonicalize_command_text("打开记事板", TERMS2) == "打开记事板")
check("聊天句不规范化", canonicalize_command_text("今天天气不错", TERMS2) == "今天天气不错")
check("不相关实体不误改", canonicalize_command_text("打开绝地求生", TERMS2) == "打开绝地求生")
check("单字热词不会让后续实体错位",
      canonicalize_command_text("打开明朝", ("睡", "鸣潮")) == "打开鸣潮")


print("== 6. 动态词表与配置 ==")
terms = tools.asr_hotword_terms(("爱丽丝",))
check("内置软件进入热词表", "记事本" in terms, str(terms[:10]))
check("用户别名进入热词表", "绝区零" in terms and "觉区铃" in terms)
check("目录进入热词表", "桌面" in terms)
check("唤醒词进入热词表", "爱丽丝" in terms)
_orig_custom = dict(tools._perms.get("custom_apps") or {})
try:
    tools._perms["custom_apps"] = {"星穹铁道": "D:/Games/StarRail.exe"}
    _custom_terms = tools.asr_hotword_terms(("爱丽丝",))
    check("用户自定义软件排在 Qwen3 词表最前",
          _custom_terms[0] == "星穹铁道", str(_custom_terms[:3]))
finally:
    tools._perms["custom_apps"] = _orig_custom
_actual_hw = build_qwen3_hotwords(terms)
check("Qwen3 实际词表保留「绝区零」", "绝区零" in _actual_hw, _actual_hw)
check("Qwen3 实际词表不超过预算", len(_actual_hw) <= QWEN3_HOTWORD_CHAR_BUDGET, _actual_hw)
check("DEFAULT_CONFIG 默认开启热词增强",
      cfgmod.DEFAULT_CONFIG["general"]["asr_hotword_enabled"] is True)
check("DEFAULT_CONFIG 热词分数默认 2.0",
      cfgmod.DEFAULT_CONFIG["general"]["asr_hotword_score"] == 2.0)
loaded = cfgmod.load_config()
check("load_config 保留热词开关", loaded["general"]["asr_hotword_enabled"] is True)
check("load_config 保留热词分数", loaded["general"]["asr_hotword_score"] == 2.0)
check("DEFAULT_CONFIG 默认开启 Qwen3 指令引擎",
      cfgmod.DEFAULT_CONFIG["general"]["asr_qwen3_enabled"] is True)
check("load_config 保留 Qwen3 开关", loaded["general"]["asr_qwen3_enabled"] is True)


print("== 7. 接线结构 ==")
src_asr = (BASE / "app" / "asr.py").read_text(encoding="utf-8")
tree_asr = ast.parse(src_asr)
check("存在 SenseVoiceEngine", "class SenseVoiceEngine" in src_asr)
check("存在 TransducerHotwordEngine", "class TransducerHotwordEngine" in src_asr)
check("存在 Qwen3Engine", "class Qwen3Engine" in src_asr)
check("Recognizer 暴露 hotword_available", "hotword_available" in src_asr)
check("Recognizer 暴露 qwen3_available", "qwen3_available" in src_asr)
check("热词识别失败会回退 SenseVoice", "热词识别失败，回退 SenseVoice" in src_asr)

src_main = (BASE / "app" / "main.py").read_text(encoding="utf-8")
tree_main = ast.parse(src_main)
init_asr = next(n for n in ast.walk(tree_main)
                if isinstance(n, ast.FunctionDef) and n.name == "init_asr")
init_src = ast.get_source_segment(src_main, init_asr) or ""
check("main 注入热词开关", "asr_hotword_enabled" in init_src)
check("main 注入动态热词表", "asr_hotword_terms" in init_src)
check("main 注入 Qwen3 开关", "asr_qwen3_enabled" in init_src)
check("★启动期先开麦克风：Recognizer 使用 defer_primary=True",
      "defer_primary=True" in init_src)


def _call_line(func_name, *, attr=None):
    """在 `main()` 里找某个函数 / 方法调用的最小行号（AST，不信字符串位置）。"""
    main_fn = next(
        n for n in ast.walk(tree_main)
        if isinstance(n, ast.FunctionDef) and n.name == "main"
    )
    lines = []
    for node in ast.walk(main_fn):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if isinstance(fn, ast.Name) and fn.id == func_name:
            lines.append(node.lineno)
        elif attr and isinstance(fn, ast.Attribute) and fn.attr == attr:
            lines.append(node.lineno)
    return min(lines) if lines else 10**9


_asr_thread_line = min(
    n.lineno for n in ast.walk(next(
        f for f in ast.walk(tree_main)
        if isinstance(f, ast.FunctionDef) and f.name == "main"
    ))
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    and n.func.attr == "Thread"
    and any(isinstance(k.value, ast.Name) and k.value.id == "init_asr"
            for k in n.keywords if k.arg == "target")
)
_main_window_line = _call_line("MainWindow")
check("★★ASR 线程早于 MainWindow 构造（否则启动提示 5s 内麦克风可能还没开）",
      _asr_thread_line < _main_window_line,
      f"asr_thread={_asr_thread_line} main_window={_main_window_line}")


def _method_line(name):
    for node in ast.walk(init_asr):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == name:
            return node.lineno
        if name == "load_primary" and isinstance(node, ast.Call) \
                and isinstance(node.func, ast.Name) and node.func.id == "getattr" \
                and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) \
                and node.args[1].value == "load_primary":
            return node.lineno
    return 10**9


check("★★MicListener.start() 早于 Recognizer.load_primary()（先开麦、后台载模型）",
      _method_line("start") < _method_line("load_primary"),
      f"start={_method_line('start')} load_primary={_method_line('load_primary')}")

_single_shots = [
    n for n in ast.walk(init_asr)
    if isinstance(n, ast.Call)
    and isinstance(n.func, ast.Attribute) and n.func.attr == "singleShot"
    and isinstance(n.func.value, ast.Name) and n.func.value.id == "QTimer"
]
check("★★init_asr 不用 QTimer.singleShot 跨线程调度（工作线程没有事件循环，回调不会触发）",
      not _single_shots, str([n.lineno for n in _single_shots]))
check("★ASR 就绪 / 失败都经 _AsrStateBridge 信号回主线程",
      "asr_state_bridge.changed.emit(True)" in init_src
      and "asr_state_bridge.changed.emit(False)" in init_src)


class _PendingRecognizer:
    def __init__(self):
        self.ready = False
        self.seen = []

    def is_ready(self):
        return self.ready

    def transcribe_samples(self, samples, sample_rate):
        self.seen.append(int(samples[0]))
        return f"第{int(samples[0])}段"


_pending_recognizer = _PendingRecognizer()
_pending_out = []
_pending_listener = object.__new__(MicListener)
_pending_listener.recognizer = _pending_recognizer
_pending_listener.on_text = _pending_out.append
_pending_listener._pending_segments = deque([
    np.array([1.0], dtype="float32"),
    np.array([2.0], dtype="float32"),
])
_pending_listener._pending_samples = 2
_pending_listener._flush_pending()
check("未就绪时 `_flush_pending()` 不动缓存、不提前识别",
      _pending_recognizer.seen == [] and _pending_out == [])
_pending_recognizer.ready = True
_pending_listener._flush_pending()
check("就绪后按录制顺序补识别并派发",
      _pending_recognizer.seen == [1, 2] and _pending_out == ["第1段", "第2段"],
      f"seen={_pending_recognizer.seen} out={_pending_out}")

src_tools = (BASE / "app" / "tools.py").read_text(encoding="utf-8")
check("tools 暴露 asr_hotword_terms", "def asr_hotword_terms" in src_tools)


print()
print(f"共 {total[0]} 项断言，失败 {len(fails)} 项")
print("FAILED: " + ", ".join(fails) if fails else "ALL_OK")
sys.exit(1 if fails else 0)
