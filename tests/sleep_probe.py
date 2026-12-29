"""静音模式「睡下」/「回复中不接新指令」探针：真实跑一次 `app.main.main()`，按脚本注入识别结果。

由 `tests/smoke_sleep.py` 以子进程调用（QApplication 一个进程只能建一个，而
「流式主路径」与「非流式回退路径」必须各跑一个进程才能分别验证）。

环境变量：
    SLEEP_PROBE_OUT   结果 JSON 的写出路径（必填）
    SLEEP_PROBE_MODE  "stream"   = 走流式主路径（`chat_stream`）；休眠指令 → 角色回一句 → 睡下
                      "fallback" = 走非流式回退路径（`chat_stream` 报 truncated → `chat_once`）
                      "rewake"   = ★醒着时再喊唤醒词：回复进行中忽略、回复收完后再喊走正常交流
                      "rewake_early" = ★首唤招呼还没可见时，再喊一次唤醒词（必须被忽略）
                      "midreply" = ★回复进行中（思考 / 说话 / 气泡显示）再说话必须被忽略；
                                   等这一轮彻底收完再说话要能正常接下一轮

几条路径要分别验的原因（很关键）：
  - 流式路径：旧版 `go_idle` 能把在途流水线 `cancel()` 掉；新版休眠不再立刻 `go_idle`，
    而是先回一轮、回复完整显示（气泡淡出结束）后才 `go_idle`；
  - 回退路径：`on_tts_ready` 挂的是**裸 `QTimer.singleShot`**，`cancel()` 管不着它 →
    这条迟到的 `tts_done` 只能靠 `back_to_listening` 里的 `asleep` / 休眠收尾守卫挡住。
  - `rewake` / `midreply` 路径：要验的是 **回复进行中不接收新话**（2026-12-26 v0.12.2
    用户报的 bug：回复途中再说话会直接开下一轮）—— 所以给 AI 加一段**人为延迟**
    （`AI_DELAY`）把「思考 / 说话 / 气泡还在显示」的窗口撑开，真机这几秒靠模型与合成耗时。

探针**不联网、不写真 config、不碰注册表**：`load_config` / `save_config` / `autostart`
全部替换为假实现，`app.asr` / `app.tts` / `app.ai.chat_stream` / `app.ai.chat_once` 用替身。
"""
import json
import os
import sys
import time
import types
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

OUT = Path(os.environ["SLEEP_PROBE_OUT"])
MODE = os.environ.get("SLEEP_PROBE_MODE", "stream")

# ★`rewake` / `rewake_early` / `midreply` 给 AI 加延迟：真机上「想」这一步要好几秒，
#   那段窗口里 `listening["active"]` 是 False；不模拟它，回复进行中的几个窗口走不到。
#   ★`stream` / `fallback` 两条路径**必须保持 0**：它们的脚本是按毫秒卡着写的。
AI_DELAY = 1.0 if MODE in ("rewake", "rewake_early", "midreply") else 0.0


def _stub(name, **attrs):
    mod = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod
    return mod


FEED = {}          # {"cb": 语音识别回调}
CALLS = {"stream": 0, "once": 0}
MSGS = []          # 系统消息


class _FakeMic:
    """ASR 替身：只把 on_text 回调留出来，由脚本按时间注入「识别到的文本」。"""

    def __init__(self, recognizer=None, on_text=None, **k):
        FEED["cb"] = on_text

    def start(self):
        pass

    def stop(self):
        pass


_stub("app.asr", MicListener=_FakeMic, Recognizer=lambda *a, **k: object())
# 语音合成替身：`synthesize_with_bang` 返回空串 = 没有音频（静音模式走的就是这条）
_stub(
    "app.tts",
    # ★替身必须与 `app/tts.py` 的**公开名**对齐（理由见 boot_probe.py 同一处注释）：
    #   少了 `DEFAULT_TEXT_LANGUAGE`，`main.py` 的 worker 线程会静默死于 ImportError。
    DEFAULT_TEXT_LANGUAGE="ja",
    TEXT_LANGUAGE_NAMES={"zh": "中文", "en": "英语", "ja": "日语"},
    start_in_background=lambda *a, **k: None,
    set_volume=lambda *a, **k: None,
    set_muted=lambda *a, **k: None,
    is_muted=lambda: False,
    synthesize_with_bang=lambda *a, **k: "",
    play_wav=lambda *a, **k: None,
)

from app import ai as aimod  # noqa: E402
from app import autostart  # noqa: E402

# 回复文本刻意开短且**保持一句话**：2026-12-04 起分段回复固定开启，两句会被拆成两个气泡；
# 本探针只验睡眠 / 回复中收尾，故用单句（12 字：静音停留 1.2s、气泡停留 2.64s）。
REPLY_ZH = "老师好呀，爱丽丝在的哦。"
REPLY_JA = "はい！"


def _fake_chat_stream(api, persona, history, user_text, action_result=None,
                      on_event=None, zh_only=False, split_reply=False,
                      should_stop=None, ja_retry_limit=None, memory_block=None,
                      images=None, look_enabled=False, vision_followup=False,
                      hands_hint=False, hands_active=False, hands_context=None,
                      learn_active=False, trigger_active=False):
    CALLS["stream"] += 1
    # ★`rewake` / `rewake_early` / `midreply` 模式：先把「想」这一步拖住 —— 这 1 秒里
    #   `listening["active"]` 是 False，正是「醒着但不在聆听 / 还在思考」的窗口。
    if AI_DELAY:
        time.sleep(AI_DELAY)
    if MODE == "fallback":
        # 模拟「被截断」→ worker 回退到 chat_once（且此刻还没开场，允许回退）
        return {"zh": REPLY_ZH, "ja": REPLY_JA, "truncated": True}
    if on_event:
        on_event("ja", REPLY_JA)          # 日语整段先到 → 提交合成（静音模式下 synth 返回 None）
        on_event("done", {"zh": REPLY_ZH, "ja": REPLY_JA})
    return {"zh": REPLY_ZH, "ja": REPLY_JA, "truncated": False}


def _fake_chat_once(api, persona, history, user_text, action_result=None, zh_only=False,
                    split_reply=False, memory_block=None, images=None,
                    look_enabled=False, vision_followup=False,
                    hands_hint=False, hands_active=False, hands_context=None,
                    learn_active=False, trigger_active=False):
    CALLS["once"] += 1
    return {"zh": REPLY_ZH, "ja": REPLY_JA}


aimod.chat_stream = _fake_chat_stream
aimod.chat_once = _fake_chat_once
# 记忆抽取的辅助调用桩：探针里不联网，返回空数组（不产生任何条目）。
aimod.aux_complete = lambda *a, **k: "[]"

# 注册表只读化
autostart.current_command = lambda: ""
autostart.is_enabled = lambda: False
autostart.enable = lambda: (True, "ok")
autostart.disable = lambda: (True, "ok")

from PySide6.QtCore import QEventLoop, QObject, QTimer, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import app.main as m  # noqa: E402

# 受控配置：静音模式**开**、带一个假 API（`_ask_ai` 不配 key 会直接短路）
CFG = {
    # ★2026-10-02 起 API 是**每个角色一份独立列表**（`{角色key: [条目,…]}`）。
    #   本探针把 CFG 直接塞给 `m.load_config` 的替身（**不走真的 `load_config`**），
    #   所以「旧扁平结构自动迁移到 alice」那条兜底**不会**生效 ⇒ 这里必须自己写成新结构，
    #   否则 `apis_for()` 拿到的是个 list、直接回 `[]` ⇒ `_ask_ai` 直接短路成「没配 API」。
    "apis": {"alice": [{"name": "T", "api_key": "sk-test", "base_url": "https://api.deepseek.com",
                        "model": "deepseek-flash"}]},
    "current_api": {"alice": "T"},
    "current_role": "alice",
    "volume": 0.5,
    "general": {"auto_start": False, "close_action": "tray", "mute_mode": True},
    "permissions": {"allowed_dirs": [], "allowed_apps": [], "allowed_actions": [],
                    "blocked_keywords": [], "danger_delay": 5,
                    "custom_apps": {}, "no_uac": []},
    "roles": {
        "alice": {"name": "爱丽丝", "wake_words": ["爱丽丝"],
                  "persona": "persona/alice.md", "pet_dir": "pet/alice"},
        "ellen": {"name": "艾莲", "wake_words": ["艾莲"],
                  "persona": "persona/ellen.md", "pet_dir": "pet/ellen"},
    },
}
m.load_config = lambda: CFG
m.save_config = lambda cfg: None
m.is_autostart_launch = lambda *a, **k: False
m.refresh_command = lambda *a, **k: (False, "")

captured = {}
STATE = {"user": 0, "assistant": 0, "steps": {}}


class _SpyWindow(m.MainWindow):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        captured["win"] = self

    def add_system_message(self, text, *a, **k):
        MSGS.append(str(text))
        return super().add_system_message(text, *a, **k)

    def add_user_message(self, *a, **k):
        STATE["user"] += 1
        return super().add_user_message(*a, **k)

    def begin_assistant_message(self, *a, **k):
        STATE["assistant"] += 1
        return super().begin_assistant_message(*a, **k)

    def add_assistant_message(self, *a, **k):
        STATE["assistant"] += 1
        return super().add_assistant_message(*a, **k)


class _SpyPet(m.PetWindow):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        captured["pet"] = self


class _FakeTray(QObject):
    activated = Signal(object)
    Trigger = "trigger"
    DoubleClick = "double"

    def __init__(self, *a, **k):
        super().__init__()

    def setToolTip(self, *a, **k):
        pass

    def setContextMenu(self, *a, **k):
        pass

    def show(self):
        pass

    def hide(self):
        pass

    def showMessage(self, *a, **k):
        pass


def _snap(tag):
    STATE["steps"][tag] = {
        "pet": captured["pet"]._state,
        "assistant": STATE["assistant"],
        "user": STATE["user"],
        "wake_msgs": sum(1 for x in MSGS if "已唤醒" in x),
        "stream_calls": CALLS["stream"],
        "once_calls": CALLS["once"],
        "msgs": len(MSGS),
    }


def _feed(text):
    cb = FEED.get("cb")
    assert cb is not None, "语音识别替身还没把回调交出来"
    cb(text)


class _ScriptedApp(QApplication):
    """接管 exec()：按脚本注入识别文本，跑完就返回，让 main() 正常收尾。"""

    def exec(self):
        loop = QEventLoop()
        if MODE == "rewake_early":
            # ★首次招呼尚未可见：重复纯唤醒词必须被吞掉（不写用户消息、不再开一轮）。
            QTimer.singleShot(150, lambda: _feed("爱丽丝"))
            QTimer.singleShot(500, lambda: _snap("after_first_wake"))
            QTimer.singleShot(600, lambda: _feed("爱丽丝"))
            QTimer.singleShot(900, lambda: _snap("after_second_wake"))
            QTimer.singleShot(2600, lambda: _snap("settled"))
            QTimer.singleShot(2900, loop.quit)
            loop.exec()
            return 0
        if MODE == "rewake":
            # ★醒着时再喊唤醒词（v0.12.2 口径）：
            #   · 回复正在进行 / 气泡还在显示 ⇒ 一律忽略（既不再唤醒，也不开新轮）；
            #   · 这一轮彻底收完之后再喊 ⇒ 当普通说话走正常交流（不再重复唤醒）。
            #   第一次招呼：AI 1.0s（+首次导入）+ 静音停留 1.2s + 气泡停留 2.64s + 淡出 0.2s；
            #   脚本按 1.6s（回复中）/ 5.6s（应已收完）卡点。
            QTimer.singleShot(150, lambda: _feed("爱丽丝"))        # 第一次唤醒（只有名字）
            QTimer.singleShot(500, lambda: _snap("after_first_wake"))
            QTimer.singleShot(1600, lambda: _feed("爱丽丝"))       # 回复显示中 → 必须忽略
            QTimer.singleShot(2500, lambda: _snap("during_reply"))
            QTimer.singleShot(5600, lambda: _feed("爱丽丝"))       # 这一轮收完 → 正常交流
            QTimer.singleShot(7400, lambda: _snap("after_second_send"))
            QTimer.singleShot(9900, lambda: _snap("settled"))
            QTimer.singleShot(10200, loop.quit)
            loop.exec()
            return 0
        if MODE == "midreply":
            # ★回复进行中（思考 / 说话 / 气泡还在显示）再说话：一律忽略、不打断、不开新轮。
            #   时间线（AI 1.0s + 首次导入）：回复 ≈1.5s 上屏 → 静音停留到 ≈2.7s
            #   → 气泡停留到 ≈4.2s → 淡出结束 ≈4.4s（这之后才算彻底收完）。
            QTimer.singleShot(150, lambda: _feed("爱丽丝你好"))
            # ① 思考中（带唤醒词）：旧行为会直接开新一轮并打断上一轮
            QTimer.singleShot(700, lambda: _feed("爱丽丝，今天天气不错"))
            # ② 说话态 / 静音时长内（不带唤醒词）：旧行为 listening 已被提前接回
            QTimer.singleShot(1600, lambda: _feed("今天天气不错"))
            # ③ 语音已收尾、气泡还在显示（listen_ui_pending）：旧行为照收
            QTimer.singleShot(2800, lambda: _feed("今天天气不错"))
            QTimer.singleShot(3300, lambda: _snap("during"))
            QTimer.singleShot(5800, lambda: _feed("今天天气不错"))  # 彻底收完 → 正常接下一轮
            QTimer.singleShot(7600, lambda: _snap("after_complete"))
            QTimer.singleShot(7900, loop.quit)
            loop.exec()
            return 0
        # ---- stream / fallback：休眠指令 → 角色按人设回一轮 → 完整显示后睡下 ----
        # 唤醒词 + 休眠指令同一句：只产生这一轮休眠回复（结果可确定），之后任何输入都必须被忽略。
        QTimer.singleShot(150, lambda: _feed("爱丽丝，休息吧"))
        QTimer.singleShot(700, lambda: _feed("现在几点了"))       # 休眠回复进行中 → 必须忽略
        QTimer.singleShot(1200, lambda: _feed("爱丽丝"))          # 休眠回复进行中喊名字 → 同样忽略
        QTimer.singleShot(1800, lambda: _snap("during_sleep_reply"))
        QTimer.singleShot(5000, lambda: _snap("after_sleep"))     # 气泡淡出结束 → 已睡下
        QTimer.singleShot(5300, lambda: _feed("现在几点了"))      # 睡下后 → 必须被忽略
        QTimer.singleShot(5700, lambda: _snap("after_sleep_2"))
        if MODE == "stream":
            QTimer.singleShot(6000, lambda: _feed("爱丽丝"))      # 唤醒 → 应当解除「睡下」
            QTimer.singleShot(7600, lambda: _snap("after_wake"))
            QTimer.singleShot(8000, loop.quit)
        else:
            QTimer.singleShot(6100, loop.quit)
        loop.exec()
        return 0


m.MainWindow = _SpyWindow
m.PetWindow = _SpyPet
m.QSystemTrayIcon = _FakeTray
m.QApplication = _ScriptedApp

sys.argv = ["run.py"]
rc = m.main()

data = {
    "rc": rc,
    "mode": MODE,
    "steps": STATE["steps"],
    "messages": list(MSGS),
    "feed_ready": FEED.get("cb") is not None,
    "calls": dict(CALLS),
}
OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
print("probe done")
