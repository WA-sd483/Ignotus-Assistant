"""入口：组装主窗口、桌宠、系统托盘，并联动状态。"""
from .ui.theme import (COLOR_BLACK, COLOR_BLUE_DARK, COLOR_BLUE_LIGHT, COLOR_BORDER, COLOR_TEXT, COLOR_TEXT_SUBTLE, COLOR_WHITE)

import datetime
import json
import random
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal, Slot
from PySide6.QtGui import QFont, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from .autostart import is_autostart_launch, refresh_command
from .config import (SWITCHABLE_ROLES, INPUT_MODES, current_api_name, get_current_api, is_first_launch,
                     config_load_warning, default_input_mode, is_role_switchable, load_config,
                     pet_default_side, resolve_persona_text, save_config, vision_api)   # ★可切换性真值（docs/02 §24）
# ★current_api_name：API 自 2026-10-02 起是**每个角色一份独立列表**，问「当前用的是哪个」
#   必须带上角色（`current_api_name(cfg, key)`）—— 直接读 `cfg["current_api"]` 拿到的是个 dict，
#   与 `api_name` 比较会**永远不等** ⇒ 每条回复都被当成「API 被切走了」丢掉（界面：她一声不吭）。
from .gui import MainWindow
from .pet import PetWindow, bubble_page_dwell_ms
from .squircle import SquircleMenu
from .state import State
from . import stats
from . import health          # ★P2（2026-10-02）：诊断内核（提示区 / 自检 共用同一份判据）
from . import danger_commands  # ★2026-10-18（`rev75`）：倒计时窗口的语音意图分类（纯函数）
from . import command_registry  # ★2026-10-18（`rev76`）：声明式指令注册表（纯逻辑）
from . import settings_registry  # ★2026-10-20：通用设置的声明式语音注册表
from . import voice_model        # ★2026-10-20：没有音色克隆模型时，语音关静音要先拦下
from . import diagnostics        # ★2026-12-07：脱敏诊断导出（托盘入口）
from . import vision             # ★2026-12-17：视觉共用底座（截图 / 变化分 / token 估算 / 文案）
from . import url_memory         # ★2026-12-19 五改：记住网址（称呼 → 网址 的确定账本）
from . import learned_commands     # ★2026-12-20：学习到的本地口令（老师教的说法 → 已有本地控制）
from . import learned_features     # ★2026-12-21：角色自建功能 L1 宏（已有原语组合，纯数据）
from .hands import protocol as hands_protocol   # ★2026-12-18：手部操作的标记 / 文案 / 操作记录
from .hands import safety as hands_safety       # ★2026-12-18：两级风险 / 受保护窗口 / 统一起点判断
from .hands import mouse as hands_mouse         # ★2026-12-18（二）：屏幕矩形 + 画布坐标 → 物理像素（纯函数）
from .hands.actor import HandsActor             # ★2026-12-18：读清单 / 执行动作（只在工作线程里调）
from .hands.task import HandsTask               # ★2026-12-18：任务进度（步数 / 连续失败 / 编号失效）
from .utterance import UtteranceAssembler  # ★`rev76`：VAD 碎片合并 / 去重（纯状态机）
from . import logging_setup
from . import __version__ as APP_VERSION
from .lifecycle import stop_in_background
from . import winapp          # ★进程身份（AppUserModelID / 应用名）：系统 / 管家类软件认应用的前提
from .logging_setup import get_logger
# 「分次输出」的纯函数（触发判据 / 拆显示 / 间隔；2026-10-08 第十七批 `rev61`）。
# ★本模块只 import 纯函数（不碰 Qt / tts / 文件），所以放模块级是安全的 ——
#   而**主线程与 `_ask_ai` 的工作线程都要用它**，必须两边算出**同一份**分段
#   （否则音频切点与界面气泡就对不上）。
from .split_reply import (display_segments as split_display_segments,
                          segment_ratios as split_segment_ratios,
                          split_schedule as split_pause_schedule,
                          strip_end_period as split_strip_end_period)
# 长期记忆与遗忘（2026-12-16，按《IgnotusAssistant「记忆与遗忘」方案》v0.3）。
# 纯标准库模块（不 import openai / Qt）；后台线程里的失败只记日志，绝不向主流程抛出。
from .memory.manager import IDLE_CONSOLIDATE_MS, MemoryManager
from .memory import store as memory_store
# ai（openai）与 asr（sherpa_onnx）加载较慢，均改为延迟导入：
# ai 在 _ask_ai 内导入，asr 在后台线程 init_asr 内导入。

# 本模块的 logger。★**在 `logging_setup.setup()` 之前取是安全的**：
# handler 是在 emit 那一刻沿 logger 层级往上找的，不是取 logger 时绑定的。
LOG = get_logger("main")

BASE_DIR = Path(__file__).resolve().parent.parent
ICON_PATH = BASE_DIR / "assets" / "icon" / "app_icon.png"
PERSONA_REPLIES_PATH = BASE_DIR / "app" / "data" / "persona_replies.json"

# 桌宠默认位置：右下角，右侧留出菜单空间、底部稍上移（可调）
MARGIN_RIGHT = 180
# ★2026-10-06（第十四批 `rev57`）：「角色默认位置」可切到**屏幕左下角** —— 左 180 是**镜像**，
#   给的是同一块地方：右键菜单宽 155px，`menu_rect()` 贴左边时从贴图**左边**翻开。
MARGIN_LEFT = 180
MARGIN_BOTTOM = 40

# 唤醒后等待指令的超时时间（毫秒）：1 分钟内没收到指令则回到待机
WAKE_TIMEOUT_MS = 60_000
# 休眠指令后「按角色设定回一句」的兜底超时（毫秒）：模型 / 网络异常一直不回来时，
# 也不能把她永远卡在「不接收指令、又没睡下」的状态（v0.12.2）。
SLEEP_REPLY_TIMEOUT_MS = 30_000

# ---- 本地控制词表（休眠 / 静音 / 防遮挡）----
# ★2026-10-18（`rev76`）：唯一真值已搬到 `app/data/commands.json`（用户可用仓库根的
#   `command_aliases.json` 覆盖）。下面几个只读元组是给既有测试 / 展示用的**派生快照**；
#   真正的判定请走 `command_registry.match_control()`，不要再用 `w in text` 的子串匹配 ——
#   子串匹配会把「不要休息吗」这类疑问句误当成指令。
SLEEP_WORDS = command_registry.control_phrases("sleep")

# 权限被拒时**喂给模型**的那句话（2026-10-02 用户点三）。
# ★它**不是**给用户看的文案，而是一条「这次发生了什么」的结果说明：要让角色按自己的设定
#   说一句「我不太清楚…可以去权限管理里添加」，而**不是**把
#   `[权限拦截] 路径「D:\…」不在允许操作的目录范围内，已拒绝执行。` 这种技术原文复述出来
#   —— 用户看到的技术词就是这么漏出去的（角色转述 = 二次传话，没人能保证她不照念）。
# ★口径与角色设定一致：爱丽丝**不自知是机器人**，所以不写"我没有权限/我是程序"这类说法。
PERMISSION_DENIED_HINT = (
    "操作结果：因为本机的安全设置，这件事没有做成。"
    "请用你自己的语气告诉老师：你不太清楚该怎么做，"
    "建议老师到「权限管理」里添加一下。"
    "（「权限拦截」「白名单」「路径」这些是内部说法，不要说出来。）"
)

# ★2026-10-18（`rev75`）：倒计时窗口的语音词表已搬到 `app/danger_commands.py`
#   （槽位语法 + 数据表）；这里不再保留整句白名单，避免两套判据漂移。

# 危险级操作排程后的**固定回复**（中文, 日语）：这一轮**不经过 AI**。
# ① 「任务执行中…」是状态通报，不是闲聊，让模型自由发挥只会把语义改掉（甚至和倒计时对不上）；
# ② 短句合成快 —— 静音模式关着时，用户不必等一长句语音念完才能开口说「取消」。
DANGER_REPLY = ("任务执行中...", "ミッション実行中...")

# 没有音色克隆模型时，语音请求「关闭静音模式」要**由角色本人解释**，不能回「没听清」。
# 这句只喂给模型当结果说明；对外措辞由人设决定（爱丽丝 / 艾莲各说各的）。
MUTE_LOCKED_HINT = (
    "操作结果：老师想关闭静音模式，但本机还没有音色克隆模型，"
    "关掉以后就一点声音也发不出来，所以现在没有关闭。"
    "请用你自己的语气告诉老师：要先到「设置 → 通用设置 → 语音模型」下载音色克隆模型，"
    "下载好以后再来关静音。"
    "（不要说自己没听清，也不要提程序、系统、权限这类内部说法。）"
)

# ★2026-12-26（v0.12.2）：休眠指令后的**一轮角色回复**（按人设道晚安 / 说去休息了），
#   回复完整显示（含气泡收完）之后才真正进入休眠。只喂给模型当本轮说明，不写进历史。
SLEEP_REPLY_HINT = (
    "老师刚才是在让你休息 / 睡觉。请用你自己的语气、按你现在的设定，简短地回老师一句"
    "（例如道晚安、说要去休息了），然后这一轮就结束；不要提问、不要开新话题、"
    "不要再说还要继续做事，也不要提「系统」「休眠」这类内部说法。"
    "这句回复完整显示之后，你会直接进入休眠待机，之后不再回应，除非老师再叫醒你。"
)

# 「没听清」的角色台词池（中文, 日语）。
# ★2026-12-07（用户口径）：这里只作为**没有 API / 模型不可用**时的兜底；
#   有 API 时统一交给模型按当前人设组织回答（见 `_reply_not_heard`），
#   不再让每次都用同一句话。池里放多条，即使离线也尽量不重复。
# ★爱丽丝不使用「邦邦卡邦」：人设限定它只用于接到任务或获得物品，听不清不是新任务。
NOT_HEARD_REPLY = {
    "command": {
        "alice": (
            (
                "那个……爱丽丝没听清，老师能再说一遍吗？",
                "あの……アリスはよく聞こえなかったの。先生、もう一度言ってくれる？",
            ),
            (
                "唔……爱丽丝好像听漏了，老师再说一次好不好？",
                "うーん……アリス、聞き逃しちゃったみたい。先生、もう一回言ってくれる？",
            ),
            (
                "老师，爱丽丝刚才没抓住重点……可以再说一遍吗？",
                "先生、アリスさっき大事なところを聞き取れなかったの……もう一度お願いしてもいい？",
            ),
        ),
        "ellen": (
            (
                "哈啊……没听清，再说一遍。",
                "ふぁ……よく聞こえなかった。もう一回言って。",
            ),
            (
                "哈啊……刚才那句没听明白，再说清楚点。",
                "ふぁ……今の、よく分からなかった。もう少しはっきり言って。",
            ),
            (
                "……没听清。再说一次。",
                "……聞こえなかった。もう一回。",
            ),
        ),
    },
    "action": {
        "alice": (
            (
                "那个……爱丽丝没听清老师要打开什么，能再说一遍吗？",
                "あの……先生が何を開きたいのか、アリスはよく聞こえなかったの。もう一度言ってくれる？",
            ),
            (
                "老师想打开什么？爱丽丝刚才没听清，再说一遍好不好？",
                "先生、何を開きたいの？アリス、今の聞こえなかったの。もう一回言ってくれる？",
            ),
        ),
        "ellen": (
            (
                "哈啊……要开什么？再说一遍。",
                "ふぁ……何を開くの？もう一回言って。",
            ),
            (
                "……没听清要打开什么。再说清楚点。",
                "……何を開くのか聞こえなかった。もう少しはっきり言って。",
            ),
        ),
    },
}


# 同名 / 近似候选：有 API 时交给模型按人设反问（见 `_reply_ambiguous`）；
# 无 API 时才用这里的台词池兜底。**任何情况下都不执行、不让 AI 自己挑一个。**
AMBIGUOUS_REPLY = {
    "alice": (
        (
            "老师，是要打开{labels}吗？请说清楚是哪一个。",
            "先生、{labels}のどれを開くの？もう少しはっきり言って。",
        ),
        (
            "唔……{labels}，爱丽丝不知道老师指的是哪一个，再说具体一点好吗？",
            "うーん……{labels}、先生がどれを指してるのか分からないの。もう少し具体的に言ってくれる？",
        ),
    ),
    "ellen": (
        (
            "哈啊……{labels}，到底要开哪个？说清楚一点。",
            "ふぁ……{labels}、どれを開くの？はっきり言って。",
        ),
        (
            "……{labels}，你要开哪一个？说具体点。",
            "……{labels}、どれを開くの？具体的に言って。",
        ),
    ),
}


# 有 API 时交给模型的「结果说明」（只描述事实，措辞由人设决定）。
_NOT_HEARD_HINT = {
    "command": (
        "[系统提示] 老师刚才说的是「{text}」，但你没能确定老师具体想让你做什么"
        "（可能是没说完，也可能听起来像指令却不够明确）。系统没有执行任何操作。"
        "请用你自己的语气请老师再说一遍，或说得更具体一点；"
        "**不要承诺「这就去打开 / 马上帮你做」，也不要说已经做了或已经记住了**；"
        "不要每次都套用同一句「没听清」，也不要提程序、识别、语音、系统、权限这类内部说法。"
    ),
    "action": (
        "[系统提示] 老师说的是「{text}」，听起来像是想打开什么东西，"
        "但你无法确定要打开的是哪一个。系统没有执行任何操作。"
        "请用你自己的语气问老师想打开什么，或请老师说得更具体一点；"
        "不要每次都套用同一句「没听清」，也不要提程序、识别、语音、系统、权限这类内部说法。"
    ),
}
_AMBIGUOUS_HINT = (
    "[系统提示] 老师说的是「{text}」，本机找到了多个可能的对象：{labels}。"
    "系统不会擅自挑一个打开，也没有执行任何操作。"
    "请用你自己的语气问老师指的是哪一个，请老师说得更具体；"
    "不要提程序、识别、系统、权限这类内部说法。"
)


def _reply_variants(candidates) -> tuple[str, str]:
    """从「单句 / 多句池」里随机取一条，避免同一句反复出现。

    池里的元素统一是 `(中文, 日语)`；单句也按同一形状处理，调用方无需分支。
    """
    if not candidates:
        return ("", "")
    if (isinstance(candidates, (list, tuple)) and candidates
            and isinstance(candidates[0], (list, tuple))):
        candidates = random.choice(candidates)
    try:
        zh, ja = candidates[0], candidates[1]
    except (TypeError, IndexError, KeyError):
        return ("", "")
    return str(zh or "").strip(), str(ja or "").strip()


PERSONA_FALLBACKS = {
    "mute_locked": (
        "现在还没有音色克隆模型，静音模式暂时关不掉。"
        "请先到「设置 → 通用设置 → 语音模型」里下载模型。",
        "まだ音声クローンのモデルがないので、サイレントモードは今はオフにできません。"
        "「設定 → 一般設定 → 音声モデル」からモデルをダウンロードしてください。",
    ),
    "setting_changed": (
        "老师，{feedback}。",
        "先生、設定を変更したよ。",
    ),
}


def _persona_reply(kind: str, role_key: str) -> tuple[str, str]:
    """读取按角色分流的固定台词（无 API 时用），返回 `(中文, 日语)`。

    文件缺失 / 角色没配置时回落到爱丽丝；再不行才用一句中性的兜底。
    数据放在 `app/data/persona_replies.json`，新增角色只要加一个角色键，不用改控制链。
    """
    fallback = PERSONA_FALLBACKS.get(kind) or ("设置已经改好了。", "設定を変更したよ。")
    try:
        data = json.loads(PERSONA_REPLIES_PATH.read_text(encoding="utf-8"))
        table = (data or {}).get(kind) or {}
        item = table.get(role_key) or table.get("alice") or {}
        zh = str(item.get("zh") or "").strip()
        ja = str(item.get("ja") or "").strip()
        if zh and ja:
            return zh, ja
    except Exception:  # noqa: BLE001 —— 文案文件坏了也不能让桌宠崩
        LOG.debug("读取角色台词回退池失败，使用内置兜底", exc_info=True)
    return fallback


def _setting_reply(role_key: str, feedback: str) -> tuple[str, str]:
    """把通用设置的命令回执包成角色台词（中文带具体结果，日语按角色口吻）。"""
    zh, ja = _persona_reply("setting_changed", role_key)
    return zh.replace("{feedback}", str(feedback or "").strip()), ja

# 这些动作已经带明确目标，不能再被「疑似控制指令」截走。
STRONG_ACTION_TYPES = frozenset({
    "open_app", "open_url", "open_path", "list_dir", "query_info", "run_command",
})


def _is_strong_action(action) -> bool:
    return bool(action) and str(action.get("type") or "") in STRONG_ACTION_TYPES

# 静音模式的语音开关（本地识别，**不经过 AI、也不合成语音**）。
# 必须在 `detect_action` 之前拦下：「打开静音模式」会被当成"打开某样东西"，
# 走本地搜索 → Bing 搜索兜底，闹出把「静音模式」当软件名去搜的笑话。
# 只认这些完整说法（不认光秃秃的「静音」二字），避免闲聊里误切。
MUTE_ON_WORDS = command_registry.control_phrases("mute_on")
MUTE_OFF_WORDS = command_registry.control_phrases("mute_off")

# 防遮挡形态（桌宠压扁成扁平待机形态，免得挡住别的软件）的语音开关。
# 同样**必须早于 `detect_action`**：否则「进入防遮挡模式」会被当成「打开某样东西」去搜索兜底。
# 与静音模式不同的一点：真正的切换只在她**确实处于相反状态**时发生；同状态重复命令本地吞掉，
# 不再落到搜索兜底。「恢复正常」这类泛词由注册表的疑问句闸门挡住（「你恢复正常了吗」不会被切）。
POWER_SAVE_ON_WORDS = command_registry.control_phrases("power_save_on")
POWER_SAVE_OFF_WORDS = command_registry.control_phrases("power_save_off")

# ---- 「打开类」动作：交给 AI 的系统提示（2026-09-30，用户报「说『不清楚』却照样执行」）----
# 背景：`open_path` / `open_url` / `open_app` / `search` 这四类**不在生成回复前执行** ——
# 它们要等语音开场那一刻才执行（`_run_pending_action`，为了让窗口与回复同刻弹出）。
# 于是以前 `action_result` 是 None：模型手里只有老师那句话，就自己发挥了，常答成
# 「爱丽丝不太清楚呢…」，而动作**其实照做** ⇒ 用户看到的正是「说不清楚、却执行了」。
# ⇒ 现在把「这一步会做什么」如实交给模型（前缀 `[将执行]`，含义写在 `ai._ACTION_RESULT_HINT`）。
#    ★权限**没有**放宽：能不能执行仍由 `check_permission` 先判；这里是"已经过了权限"之后
#      的事，只是让她的**嘴上说的**与**手上做的**对得上。
_PENDING_ACTION_HINT = {
    "open_path": "系统马上会帮老师打开「{label}」，与你这句话同时进行。",
    "open_app": "系统马上会帮老师启动软件「{label}」，与你这句话同时进行。",
    "open_url": "系统马上会在浏览器里打开老师收藏的「{label}」，与你这句话同时进行。",
}


def _pending_action_hint(action) -> str:
    """把「打开类」动作翻译成交给 AI 的系统提示（空串 = 不告诉 AI）。

    ★`search` 是**兜底分支**（`tools._resolve_open`：本地、收藏夹里都没找到这个软件 /
      文件夹 / 网址）—— 这时候要的正是用户那句「说不清楚、并说帮老师在浏览器搜索」，
      所以单独写一条、把话**说死**（模型很容易自由发挥成"我不认识这个"）。
    ★其余三类是"确实能打开"，提示模型**别再说做不到 / 不清楚**。
    """
    atype = str((action or {}).get("type") or "")
    if atype == "search":
        kw = str((action or {}).get("keyword") or "").strip()
        if action.get("file_requested"):
            status = str(action.get("status") or "")
            if status == "ambiguous":
                return (f"[将执行] 本机找到多个与「{kw}」有关的本地文件，系统不会擅自打开其中一个。"
                        "请如实告诉老师找到多个，让老师说得更具体；"
                        "换一种自然说法，别重复最近几轮的开头和句式。")
            return (f"[将执行] 本机没有找到与「{kw}」匹配的本地文件，系统不会改去浏览器搜索。"
                    "请如实告诉老师没有找到这个文件；"
                    "换一种自然说法，别重复最近几轮的开头和句式。")
        return (f"[将执行] 系统在本地和收藏夹里都没有找到「{kw}」这个软件 / 文件夹 / 网址，"
                f"马上会在浏览器里搜索「{kw}」，与你这句话同时进行。"
                "请如实告诉老师你没有找到，并说你会帮老师在浏览器里搜索；"
                "换一种自然说法，别重复最近几轮的开头和句式。")
    tpl = _PENDING_ACTION_HINT.get(atype)
    if not tpl:
        return ""
    label = str((action or {}).get("label") or "")
    return ("[将执行] " + tpl.format(label=label)
            + "请用你的语气确认你这就去做，换一种自然说法，"
              "别重复最近几轮的开头和句式。")


# ---- 唤醒后的「主动打招呼」提示词（2026-09-30 起：轮转换角度 + 回带上次那句，防「每次都同一句」）----
# ★为什么要**轮流换角度 + 把上次那句回带**：这条 `_ask_ai` 走 `add_user_to_history=False`
#   （招呼不进历史），所以模型看不见自己上次说了什么 —— 上下文**完全相同**时它会稳定地
#   给出同一句，于是每次唤醒都听见一样的开场。两个保险叠加：
#   ① 角度按**轮转**取（不是随机）：相邻两次唤醒**必然**换一个角度；
#   ② 把上次实际说过的那句回带给它，明确要求换一种说法。
#   （随机也想过，但随机**允许**连着两次撞同一个角度 —— 用户要的正是"别再重复"。）
#
# ★★2026-10-16 第二十五批 `rev69`（用户口径）：这一轮拆成**两档**，差别**只在开场有没有问候语**——
#   · **问候档**（`greet=True`）：用**当前时段**的问好词开场（早上好 / 上午好 / 中午好 / 下午好 /
#     晚上好 / 还没睡呀 / 夜深了），并把**真实时间**当事实喂进去。修的是真机现象
#     「明明不是早上，开口却永远"早上好"」—— 根因是**以前这一轮的提示词里没有任何时间信息**，
#     模型只能按先验猜。
#   · **普通档**（`greet=False`）：**禁止**任何问候语（中文 / 日语写法都点名禁掉），
#     直接用一句自然的话开局。
#   ★★**两档都要回应**（用户口径：「不要每次都问好」≠「不回话」）：照样走 `_ask_ai`，
#     双语 / `|||` / 分次输出这些**一个字不改**，差别只在提示词。
#   ★这一整套**只挂在「只喊了唤醒词」那条唤醒路**（`on_text` 里那个 `else` 分支）——
#     普通对话（含用户自己说「老师早上好」）完全不受影响。
#
# 什么时候走问候档（`wake_flavor`，用户口径 2026-10-17 第二次修订）：
#   ★**完全 1 : 1 随机** —— 每次唤醒独立抛一次硬币（`_GREET_PROB = 0.5`），
#     **不再看整点、不再有整点必问候、也没有最小间隔 / 每小时一次**（上一版的 5 分钟窗口与 2 : 7
#     已按用户要求整体撤掉）。判档与时间无关 ⇒ 同一时刻连喊两次，也可能一次问候、一次普通。
#
# 时段表（用户口径 2026-10-16：「用词和时间区间按表内设定的来」）——**这张表是唯一真值**，
# 文档（docs/01 §4 / docs/02 §44）抄的就是它；改时段只改这里。
_PERIODS = (
    # (时段名, 起始小时（含）, 该时段的问候词)
    ("凌晨", 0, "还没睡呀"),
    ("早上", 5, "早上好"),
    ("上午", 9, "上午好"),
    ("中午", 11, "中午好"),
    ("下午", 13, "下午好"),
    ("晚上", 18, "晚上好"),
    ("深夜", 23, "夜深了"),
)

_WEEKDAY_CN = "一二三四五六日"


def period_of(now):
    """本地时间 `now` 落在哪个时段 ⇒ `(时段名, 该时段的问候词)`（按 `_PERIODS` 的起始小时比）。"""
    cur = _PERIODS[0]
    for item in _PERIODS:
        if now.hour >= item[1]:
            cur = item
        else:
            break
    return (cur[0], cur[2])


def time_fact_line(now) -> str:
    """给模型看的**时间事实**一行（只进问候档的提示词）。

    ★把「现在该说的是『X』」写进**事实本身**：模型手上唯一的时间依据就是这一行，
    比另写一句"要问候"更稳（同一类教训见 docs/02 §26.4）。
    """
    name, greet = period_of(now)
    return ("[当前时间] %04d-%02d-%02d 星期%s %02d:%02d（%s，现在该说的是「%s」）"
            % (now.year, now.month, now.day, _WEEKDAY_CN[now.weekday()],
               now.hour, now.minute, name, greet))


# 角度池：元素 = `(允许的时段元组, 角度文本)`；时段元组为空 = 所有时段都能用。
# ★分两池（`rev69`）：问候档只从 `_WAKE_GREET_ANGLES` 取、普通档只从 `_WAKE_PLAIN_ANGLES` 取 ——
#   「装作刚睡醒」那种角度放进普通档会在半夜显得莫名其妙，所以它留在问候档、且**只准早上 / 上午**用。
_WAKE_GREET_ANGLES = (
    ((), "这次请先用当前时段的问候语问一声好，再顺口说一句你此刻想对老师说的话。"),
    ((), "这次请用游戏「接通语音」那样的精神头，先用问候语报告你已待命。"),
    ((), "这次请先问一声好，再问问老师今天有什么安排、说一句你愿意陪着一起做。"),
    (("早上", "上午"), "这次请装作刚睡醒、伸个懒腰的样子问一声好（**只准早上 / 上午这样开场**）。"),
)
_WAKE_PLAIN_ANGLES = (
    ((), "这次**不要问好**：直接应一声，问问老师想让你做什么。"),
    ((), "这次**不要问好**：顺口提一件你最近在玩 / 在做的事，再说你随时能开工。"),
    ((), "这次**不要问好**：先喊一声老师，问问他刚才在忙什么。"),
    ((), "这次**不要问好**：带点撒娇的味道，说你一直想对老师说的一句话。"),
)

# 判档的**唯一**参数（`rev70` 的用户口径：完全 1 : 1 随机）
_GREET_PROB = 0.5           # 每次唤醒独立抽签：问候档 : 普通档 = 1 : 1


def _angles_of(pool, period: str) -> list:
    """按当前时段筛出可用角度文本；万一全被筛掉就退回整池（**绝不返回空表** —— 空表会让 `% 0` 炸）。"""
    texts = [text for periods, text in pool if not periods or period in periods]
    return texts or [text for _periods, text in pool]


def wake_flavor(*, rng=random.random, p_greet: float = _GREET_PROB) -> bool:
    """这一轮唤醒走**问候档**（True）还是**普通档**（False）—— **完全 1 : 1 随机**。

    纯函数 + `rng` 可注入 ⇒ 「概率」这件事也能离线断言（生产用 `random.random`，测试传固定值）。
    ★**判档与时间 / 历史无关**：每次唤醒独立抛一次硬币（`rng() < 0.5`）⇒
    不因「是不是整点」而必问候、也不记「这小时问过没有」（用户 2026-10-17 口径）。
    """
    return rng() < p_greet


def wake_greeting_prompt(last: str = "", index: int = 0, now=None, *, greet: bool = True) -> str:
    """组装「老师把你唤醒了」这一轮的提示词（两档见本段顶部的说明）。

    `last` = 上一次**实际说过**的开场（空串 = 第一次唤醒）；`index` = 轮转号（调用方递增）；
    `now` = 这一轮的时间（默认取当前本地时间；**测试必须传固定时刻**）；`greet` = 问候档 / 普通档。
    """
    now = now or datetime.datetime.now()
    period, greet_word = period_of(now)
    texts = _angles_of(_WAKE_GREET_ANGLES if greet else _WAKE_PLAIN_ANGLES, period)
    angle = texts[index % len(texts)]
    if greet:
        parts = ["（老师刚刚叫了你的名字把你唤醒，请用你的人设和语气**主动问一声好**。",
                 "★问候语必须与下面这一行的时段一致 —— 现在是「%s」，就用「%s」这一档的说法，"
                 "**不要用别的时段的问候语**。\n" % (period, greet_word),
                 time_fact_line(now) + "\n",
                 angle]
    else:
        parts = ["（老师刚刚叫了你的名字把你唤醒，请用你的人设和语气**回应**一声。",
                 "★这一轮**不要问好**：开头不要出现「早上好」「上午好」「中午好」「下午好」「晚上好」"
                 "「晚安」「おはよう」这类问候语（换一种语言写也不行），直接说一句自然的话。",
                 angle]
    # ★★2026-11-16：招呼轮也必须显式带双语格式。只靠人设时，模型偶尔会只回中文；
    #   `chat_stream` 随后会为了补日语串行追加请求（最坏 1 + 2×3 次），首唤醒就会长时间无字。
    parts.append("\n★回复必须严格按人设规定的双语格式输出：`日语：<日语回复>|||中文：<中文回复>`；"
                 "日语在前、中文在后，**不要只写中文**。")
    if last:
        parts.append(f"\n★上一次你是这样开场的：「{last[:80]}」—— 这次**换一种完全不同的说法**，"
                     "不要重复上次那句、也不要只改几个字。")
    parts.append("）")
    return "".join(parts)


class _TextBridge(QObject):
    text_ready = Signal(str)


class _AsrStateBridge(QObject):
    """ASR 初始化结果回主线程：True = 基础引擎就绪，False = 初始化失败。"""

    changed = Signal(bool)


class _AsrInbox(QObject):
    """ASR 文本的「主线程收件箱」。

    ★启动时语音识别线程会比 UI 处理器先跑起来：`on_asr_chunk` 还没定义前识别到的
    唤醒词不能丢。`push` 是 QObject 槽（跨线程自动排到主线程），处理器未就绪时先
    攒在 `_pending`；`set_handler()` 后按原顺序补投。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._handler = None
        self._pending: list[str] = []
        self._lock = threading.Lock()

    @Slot(str)
    def push(self, text: str) -> None:
        text = str(text)
        with self._lock:
            handler = self._handler
            if handler is None:
                self._pending.append(text)
                return
        handler(text)

    def set_handler(self, handler) -> None:
        with self._lock:
            self._handler = handler
            pending, self._pending = self._pending, []
        for text in pending:
            handler(text)


class _ReplyBridge(QObject):
    """AI 回复回传（线程安全）。

    `seq` = 发起请求时的轮次号；主线程用它丢弃迟到回复（取消 / 立即执行 / 新指令）。
    """
    reply_ready = Signal(int, str, str, str, str)  # (seq, role_key, 中文, 日语, API 名称)


class _TtsDoneBridge(QObject):
    """TTS 播放完成回传（线程安全），用于切回主线程回到聆听状态。"""
    done = Signal(int)  # (seq)


class _TtsReadyBridge(QObject):
    """TTS 合成完成回传（线程安全），携带音频路径，用于「文字显示 + 声音播放」同步。"""
    ready = Signal(int, str, str, str, str)  # (seq, role_key, 中文, 日语, 音频临时路径)


class _TtsStartupBridge(QObject):
    """TTS 后台服务**冷启动完成**的无参回传（线程安全）。

    ★2026-12-22（`v0.11.0`）：`tts.start_in_background(..., on_ready=...)` 的回调是**无参**的
    `on_ready()`；以前从 main 传的是 5 参 `tts_ready_bridge.ready.emit` ⇒ 每次拉起服务都抛
    `TypeError: ready(int, QString, ...) needs 5 argument(s), 0 given`（被 `tts.py` 捕获成警告，
    「语音模型已就绪」的启动提示从未显示过）。
    """
    ready = Signal()


class _SpeakStartBridge(QObject):
    """整段语音即将出声（线程安全）：文字与声音**同刻**出现的那一刻。"""
    started = Signal(int, str, str)  # (seq, role_key, 完整中文)


class _TtsRevealBridge(QObject):
    """**非流式回退**路径的「文字与声音同刻」回传（线程安全）：来自 `play_wav` 的开场回调。

    ★为什么不复用 `_SpeakStartBridge`：两条开场路径的**后续推进方式不一样** ——
    流水线路径有音频段边界回调（`_SplitSegBridge`，`timed=False`），这条路径**没有**
    （`play_wav(tmp)` 整段播）⇒ 第 2 段起必须交给计时器链（`timed=True`，方案 §13.1 #3）。
    这个区别要在**开场那一刻**由「哪条路径」决定，所以路径本身必须带得过来。
    ★`seq` 由**主线程按值**传入（跨线程绝不读共享状态，同 `_SplitSegBridge` 的口径）。
    """
    reveal = Signal(int, str, str)  # (请求序号, role_key, 完整中文)


class _ReplyDoneBridge(QObject):
    """整段回复已完整（线程安全）：写聊天记录，并放行播放（中文吐完是开场的条件之一）。"""
    done = Signal(int, str, str, str, str)  # (seq, role_key, 中文, 日语, API 名称)


class _SplitSegBridge(QObject):
    """分次输出：音频播到「第 i 段」的边界时，从**流水线工作线程**回主线程报一次。

    `(请求序号, 段下标)` —— **两个都必须是 int**（跨线程只许传基本类型）。
    主线程拿「请求序号」比对当前 `stream_ui["seq"]`：过期的（上一轮 / 已作废）一律丢弃，
    这就是方案 §9.3 那条「**持续否决**」的判据 —— 光靠一个瞬时布尔会被迟到回调改回来。
    """
    seg = Signal(int, int)  # (请求序号, 段下标；段 0 由 on_started 报，这里从 1 起)


class _MemoryNoticeBridge(QObject):
    """记忆相关的界面提示（跨线程只传字符串）：人设要求 / 出界检测 / 熔断。

    记忆抽取在后台线程里跑；它只通过这个桥把**纯字符串**发回主线程，绝不在工作线程
    碰界面控件（项目铁律「跨线程只传 str / int」）。
    """
    notice = Signal(str)


class _LookRequestBridge(QObject):
    """模型要求看屏幕（【看屏幕】）时从工作线程回主线程截图（2026-12-17 视觉方案 §4.3）。

    跨线程只传基本类型：`(seq, role_key)` = int + str。主线程用 seq 比对
    `stream_ui["seq"]` 丢弃过期请求，然后才在主线程调用 QScreen 截图。
    """
    look = Signal(int, str)


class _HandsRequestBridge(QObject):
    """手（2026-12-18）：模型输出「【看窗口】…」/「【操作】…」→ 从工作线程回主线程。

    跨线程只传基本类型：seq(int) / key(str) / kind(str) / arg(str)。
    主线程用 seq 比对 `stream_ui["seq"]` 丢弃过期请求，再派给工作线程读清单 / 执行动作。
    """
    request = Signal(int, str, str, str)


class _HandsBridge(QObject):
    """手部操作工作线程 → 主线程的结果桥。

    ★跨线程只传**文字和数字**：这里只发一段 JSON 文字（里面全是 int / str / 扁平 dict），
    真正的控件对象 / COM 接口都留在工作线程里，主线程只拿到文字清单与数量。
    """
    done = Signal(str)


# 语音迟迟就绪不了（合成服务异常 / 卡住）时的**最后兜底**：中文吐完后超过这个时间还没开场，
# 就先把文字显示出来（并关掉「思考中」提示），不让界面一直停在「正在思考...」。
#
# ★这个窗口必须**晚于正常合成耗时** —— 它一触发就等于**放弃同步**（文字先出、声音后到）。
#   若窗口比正常合成还短，那么「正常但慢」的长回复也会被误判成「卡住」，反而制造出
#   「先出字、后出声」。原先固定 20s，而日语已改为不限长：**70 字就实测到 22.6s**，
#   于是长回复必然踩中 → 必须按字数自适应。
#   本机实测 `t_gsv(N) = 2.70 + 0.2748·N` 秒（N = 日语字数，±20% 抖动，9 个样本点，
#   见 `devlog/2026-09-16.md` §一），所以取 **0.45 s/字（≈ 斜率的 1.6 倍）+ 5s 常量**。
#   ★2026-10-17 第二十八批（`rev72`）真机复现：TTS **冷启动后的第一次**合成 25 字要
#     **22.0s（0.88 s/字，`app.log` 19:27:46 送 → 19:28:08 完成）**，旧窗口 16.25s 先到
#     ⇒ 每轮都「先出字、几秒后才出声」。改成两层估法：
#     ① 没测过速时按 **0.9 s/字**（覆盖冷启动最坏值）；
#     ② 每次**成功**合成把「秒/字」记进 EMA（`note_synth_seconds`），之后按实测 × 1.6
#        （`REPLY_TEXT_FALLBACK_SLOWDOWN`）估 —— 给负载抖动留余量。
#     ★只有真的卡住（窗口到点仍无音频）时才走兜底、放弃同步。
REPLY_TEXT_FALLBACK_BASE_MS = 5000
REPLY_TEXT_FALLBACK_PER_CHAR_MS = 900
REPLY_TEXT_FALLBACK_SLOWDOWN = 1.6
# 上限：极端长的回复也不至于让用户干等太久（按默认 0.9 s/字，约 128 字触顶）
REPLY_TEXT_FALLBACK_MAX_MS = 120000


_SYNTH_SPEED = {"sec_per_char": 0.0, "samples": 0}


def note_synth_seconds(text, seconds) -> None:
    """记一次**成功**合成耗时（秒），供 `reply_text_fallback_ms` 估下一代窗口。

    只记成功且字数 > 0 的样本；EMA 系数 0.4（新样本）。
    ★跨线程：由 `_ask_ai` 的工作线程写、主线程读；只整赋值单个 float，GIL 足够。
    """
    n = len(str(text or "").strip())
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        return
    if n <= 0 or seconds <= 0:
        return
    per = seconds / n
    if _SYNTH_SPEED["samples"] <= 0:
        _SYNTH_SPEED["sec_per_char"] = per
    else:
        _SYNTH_SPEED["sec_per_char"] = (0.6 * _SYNTH_SPEED["sec_per_char"]
                                        + 0.4 * per)
    _SYNTH_SPEED["samples"] += 1


def reply_text_fallback_ms(ja_text: str, *, sec_per_char=None) -> int:
    """兜底窗口（毫秒）：**按字数 × 实测合成速度**自适应（理由见上面的注释）。

    `sec_per_char`：测试 / 探针可显式注入；不给则用最近成功合成的 EMA。
    """
    n = len((ja_text or "").strip())
    if n <= 0:
        return REPLY_TEXT_FALLBACK_BASE_MS
    per = (_SYNTH_SPEED["sec_per_char"] if sec_per_char is None
           else float(sec_per_char or 0.0))
    if per > 0:
        ms = REPLY_TEXT_FALLBACK_BASE_MS + int(round(
            per * REPLY_TEXT_FALLBACK_SLOWDOWN * 1000 * n))
    else:
        ms = REPLY_TEXT_FALLBACK_BASE_MS + REPLY_TEXT_FALLBACK_PER_CHAR_MS * n
    return min(ms, REPLY_TEXT_FALLBACK_MAX_MS)


# 文字兜底已经出现、但语音仍未开口时，再给它多久。到点就放弃这一轮语音并恢复待机：
# 否则 TTS 服务冷启动 / 卡住时，桌宠会一直停在「说话中」（2026-10-21 真机事故）。
REPLY_AUDIO_ABANDON_MS = 12000


def should_abandon_late_audio(seq: int, current_seq: int, asleep: bool,
                              audio_started: bool) -> bool:
    """这一轮文字已经先出、语音迟迟未开口时，是否该放弃语音并回收说话态。

    只认**当前轮**、**还没睡下**、且**流水线确实还没开口**。任一条不满足都不许动，
    免得把正常播放中的声音掐掉、或把新一轮误伤。
    """
    return bool(seq == current_seq and not asleep and not audio_started)


def should_ignore_wake_repeat(awake: bool, greeting_awaiting_visible: bool,
                              reply_visible: bool) -> bool:
    """首次唤醒的招呼还没变成可见回复时，重复的**纯唤醒词**是否该忽略。

    这不是推翻 2026-09-27 的「醒着再喊名字 = 普通交流」：那条只在**第一句已经可见**
    （或招呼已结束）之后成立。等待期内再喊一次名字只是在催同一个回复，不能再开一轮 AI。
    """
    return bool(awake and greeting_awaiting_visible and not reply_visible)


# 「显示聊天气泡」（检验用；★2026-09-28 右键菜单那一行已下架，API 仍可用）的预览文本：
# 故意写**长**（够切三段以上）—— 开一下就能看清
# 圆角 / 2px 深蓝边 / 尾巴 a·b / 「高度随文字量变化」，以及**四改的分段换字**（看完全程要十几秒，
# 不想等就把开关关了再开）。正式回复走的仍然是那一轮的中文全文（`show_pet_bubble`），这句只管检验。
BUBBLE_PREVIEW_TEXT = (
    "气泡预览：把桌宠拖到屏幕左边或上边试试～"
    "回复太长的时候，气泡会一段一段地显示，不会一直往上长："
    "前面这一段看完了就淡出，再把后面的一段淡进来，一直到最后一段为止。"
)


def pet_default_pos(pet, side="right") -> tuple:
    """桌宠的默认位置：**主屏**可用区的右下角（`side="right"`，默认）或左下角（`"left"`）。

    - `"right"`：右侧留 `MARGIN_RIGHT`（右键菜单展开要的空间）、底部留 `MARGIN_BOTTOM`。
    - `"left"`：左侧留**对称的** `MARGIN_LEFT`（镜像；菜单这时从贴图左边翻开）。
    ★`side` 的**真值** = `cfg["general"]["pet_default_side"]`，读它的唯一入口是
      `config.pet_default_side(cfg)`（自带脏值兜底）—— 调用方别自己翻 cfg（docs/02 §35.2）。
    启动落位与「设置 → 通用设置 → 重置角色位置」**共用这一处计算**：两边各写一份迟早会漂移，
    而用户点「重置」时期待的就是「回到刚启动时那个位置」。
    """
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return (pet.x(), pet.y())
    geo = screen.availableGeometry()
    x = (geo.x() + MARGIN_LEFT if side == "left"
         else geo.x() + geo.width() - pet.width() - MARGIN_RIGHT)
    return (x, geo.y() + geo.height() - pet.height() - MARGIN_BOTTOM)


def _refresh_pet_bubble_state(active, allowed, shown, preview, hide, show):
    """一次「重判」对桌宠气泡做什么；返回刷新后的 `bubble_ui["shown"]`。

    ★2026-11-16 用户口径：**聊天区可见时不新建气泡，但已经显示的这一次输出不收回**。
    否则「先冒气泡 → 打开聊天界面」会让同一句话在聊天区和桌宠两边重复、又突然消失；
    它应当留在桌上，等本轮自然收尾（`hide_bubble_when_done`）再淡出。

    `hide` / `show` 是动作回调（生产里是 `pet.hide_bubble()` / `pet.show_bubble(...)`），
    拆成纯判据是为了让冒烟能直接断言三条分支，而不必真起 `main()` 的麦克风与 AI。
    """
    if not active:
        if preview or shown:
            # 预览开关把气泡钉住；`shown` 为真 = 本轮刚结束、气泡还在停最后一页
            # （`hide_bubble_when_done` 会按自己的停留收尾）⇒ 重判不许把它提前掐掉。
            return shown
        hide()
        return False
    if not allowed:
        return shown              # 聊天区现在可见：只禁止新弹，不收起已显示的
    if not shown:
        show()
        return True
    return shown


def main() -> int:
    # ★第一件事（2026-10-01 第五批）：把日志与「未捕获异常」钩子装上。
    #   放在 QApplication 之前 —— 之后任何一步崩了都留痕；幂等，重复调用是空操作。
    #   ★★必须挂在 main() 里，不能只挂 run.py：exe 走的是 `make_stage.py` 生成的
    #   `entry.py`，它**不经过 run.py** ⇒ 只挂 run.py 会让打包形态完全没有日志。
    logging_setup.setup()

    # ★★进程身份必须排在 `QApplication(...)` **之前**（2026-10-06）：AUMID 是进程级的，
    #   但**窗口在创建那一刻**把当时的身份记进窗口属性（QApplication 自己也会建隐藏窗）。
    #   少了这一步 ⇒ 桌宠窗顶着解释器名（真机量到 literally `python`）、进程匿名
    #   ⇒ 被华为电脑管家的「弹窗拦截」当成广告弹窗。见 `app/winapp.py` 与 docs/02 §34。
    winapp.ensure_app_id()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    # ★应用名 = **所有没显式设标题的顶层窗**的标题兜底（桌宠 / 聊天气泡 / 状态提示 /
    #   思考气泡 / 手图原本都顶着解释器名 `python`，真机实测）。同上。
    app.setApplicationName(winapp.APP_TITLE)
    # ★2026-10-17 第三十批（`rev74`）：**任务栏图标 = 托盘同一个文件**
    #   （`assets/icon/app_icon.png`）。主窗口 / 桌宠等顶层窗都没有自己的 `setWindowIcon`，
    #   这一条是唯一来源；★必须排在窗口创建之前 —— QWidget 构造时把当时的应用图标记下来。
    app.setWindowIcon(QIcon(str(ICON_PATH)))
    app.setFont(QFont("Microsoft YaHei UI", 10))  # 统一字体，消除 QFont 点大小告警
    # 全局 tooltip 样式：黑色文字 + 白底 + 灰边框（避免默认黑背景闪烁）
    app.setStyleSheet(
        ('QToolTip { color:' + COLOR_BLACK + '; background:' + COLOR_WHITE + '; border:1px solid ' + COLOR_BORDER + '; border-radius:6px; padding:4px 8px; }')
    )

    # ★★「初次启动」的判据 = **config.json 还不存在**（用户点六）。
    #   必须在**任何 `save_config` 之前**取：退出时存过一次盘之后再问就永远是 False。
    #   它与「有没有配过 API」是两件事 —— 后者走聊天区那条灰字提示。
    first_launch = is_first_launch()

    cfg = load_config()
    # 记忆默认位置（2026-12-18）：`general.memory_dir` 决定记忆文件根目录；
    # 必须在任何记忆读写（MemoryManager / 面板）之前生效。IGNOTUS_MEMORY_DIR 仍优先。
    memory_store.configure_from_config(cfg)
    config_warning = config_load_warning()
    if config_warning:
        LOG.warning("配置恢复：%s", config_warning)
    role_key = cfg.get("current_role", "alice")
    # ★角色不可切换时兜底（2026-09-28；docs/02 §24）：历史 config 可能把 `current_role`
    #   留在艾莲（用户此前切过去过）⇒ 否则会「开局就停在一个不可切换的角色上」（虽然还能靠
    #   下拉逃回爱丽丝，但状态本身就是错的）。就地回落到第一个可切换的角色。
    if not is_role_switchable(role_key):
        role_key = SWITCHABLE_ROLES[0]
        cfg["current_role"] = role_key

    # 本次启动是否来自「开机自启」（命令行带 --autostart）：
    # 自启拉起时不显示主界面，直接待在托盘，桌宠照常在桌面待机。
    silent_boot = is_autostart_launch()

    # 启动项自愈：注册表里存的是绝对路径，项目目录被移动 / 改名 / 重建虚拟环境后
    # 旧命令行会静默失效（开机时什么都不会发生）。这里比对一次，过时就地改写。
    healed, healed_cmd = refresh_command()

    # 安全边界：把 config 中的 permissions 段生效（白名单 + 危险级延迟秒数）
    from .tools import apply_permissions
    apply_permissions(cfg.get("permissions"))

    def mute_mode_on() -> bool:
        """静音模式：AI 只输出中文、不做语音合成与播放（通用设置里可切换）。

        **每轮现读现用、不做缓存** —— 设置面板写的就是同一个 cfg 字典，
        开关一拨，下一轮回复立即生效，不需要重启。
        """
        return bool((cfg.get("general") or {}).get("mute_mode", False))

    # ★P2：语音识别是在**后台线程**里初始化的（见上方 init_asr），而「一键自检」
    #   随时可能来问「起来了没」。用一个普通 dict 当跨线程信箱 —— 只存 True / False / None
    #   （初始 None = 还不知道，自检那时会说「正在后台初始化」而不是诬赖它坏了）。
    asr_state = {"ok": None}

    # ★★2026-11-16：语音识别线程**必须早于主窗口构造**启动。用户看到窗口上方的
    #   启动提示（5s 倒计时）时，如果麦克风还没打开，这几秒里喊唤醒词会直接丢掉。
    #   现在顺序是：先建好 MicListener 打开麦克风 → 后台载 SenseVoice → 再建主窗口。
    #   识别引擎没就绪时，VAD 切出来的语音段先进 pending 队列，就绪后按序补识别。
    listener = None
    danger_wake_words = tuple(
        str(w) for role in cfg["roles"].values()
        for w in role.get("wake_words", []) if str(w).strip()
    )
    bridge = _TextBridge()
    asr_inbox = _AsrInbox()
    bridge.text_ready.connect(asr_inbox.push)
    asr_state_bridge = _AsrStateBridge()

    def _report_asr_state(ok: bool):
        """ASR 初始化结果落到界面（由主线程信号触发，确保 QWidget 调用在主线程）。"""
        if ok:
            win.add_startup_status("语音识别已就绪")
        else:
            LOG.warning("语音识别初始化失败（聊天区不再显示灰色系统提示）")
        win.refresh_health()

    asr_state_bridge.changed.connect(_report_asr_state)

    def init_asr():
        from .asr import MicListener, Recognizer  # 延迟导入 sherpa_onnx
        from .tools import asr_hotword_terms
        nonlocal listener
        try:
            t_asr = time.monotonic()
            general = cfg.get("general") or {}
            recognizer = Recognizer(
                hotword_enabled=bool(general.get("asr_hotword_enabled", True)),
                hotword_score=float(general.get("asr_hotword_score", 2.0) or 2.0),
                hotword_terms=lambda: asr_hotword_terms(danger_wake_words),
                qwen3_enabled=bool(general.get("asr_qwen3_enabled", True)),
                # 基础 SenseVoice 与增强引擎都延后：先把麦克风开起来，再在后台加载。
                defer_primary=True,
                defer_optional=True,
            )
            mic = MicListener(recognizer, on_text=bridge.text_ready.emit)
            mic.start()
            listener = mic
            LOG.info("麦克风已开始监听（基础识别引擎加载中）")

            load_primary = getattr(recognizer, "load_primary", None)
            if callable(load_primary):
                load_primary()
            asr_state["ok"] = True
            LOG.info("语音识别基础引擎已就绪（%.2fs），麦克风持续监听",
                     time.monotonic() - t_asr)
            # ★工作线程没有 Qt 事件循环：`QTimer.singleShot(0, ...)` 在这里**不会触发**。
            #   `_AsrStateBridge` 在主线程创建，跨线程 emit 会排进主线程队列。
            asr_state_bridge.changed.emit(True)

            def _load_optional_asr():
                t_opt = time.monotonic()
                try:
                    loader = getattr(recognizer, "load_optional_engines", None)
                    if callable(loader):
                        loader()
                    LOG.info("语音识别增强引擎加载完成（%.2fs）",
                             time.monotonic() - t_opt)
                except Exception:  # noqa: BLE001
                    LOG.exception("语音识别增强引擎加载失败（基础识别不受影响）")

            threading.Thread(target=_load_optional_asr, daemon=True,
                             name="asr-optional").start()
        except Exception:  # noqa: BLE001
            LOG.exception("语音识别初始化失败")
            if listener is not None:
                try:
                    listener.stop()
                except Exception:  # noqa: BLE001
                    LOG.debug("初始化失败时停止旧监听器异常已忽略", exc_info=True)
            listener = None
            asr_state["ok"] = False
            asr_state_bridge.changed.emit(False)

    threading.Thread(target=init_asr, daemon=True).start()

    win = MainWindow(cfg)
    # ★P2（2026-10-02）：把「外部事实」的取值回调交给主窗口。
    #   **只有这里知道麦克风 / 语音识别到底起没起来**（它在后台线程里初始化，见上方 init_asr），
    #   所以「一键自检」得从这里拿 —— 别让它自己去猜。
    #   `asr_state` 是个普通 dict：跨线程只传 bool/None（本项目铁律）。
    win.set_health_facts_provider(lambda: health.collect_facts(cfg, asr_ok=asr_state["ok"]))
    win.refresh_health()
    pet = PetWindow(BASE_DIR / cfg["roles"][role_key]["pet_dir"])

    # TTS 冷启动完成 → 主线程显示启动状态（只在非静音时提示「语音模型已就绪」）。
    # ★2026-12-22（`v0.11.0`）：改用**无参**的 `_TtsStartupBridge`（`tts.on_ready()` 无参调用）。
    tts_startup_bridge = _TtsStartupBridge()

    def _report_tts_ready():
        if not mute_mode_on():
            win.add_startup_status("语音模型已就绪")

    tts_startup_bridge.ready.connect(_report_tts_ready)

    # 把主窗口带到最前面（托盘点击 / 桌宠右键菜单时调用）
    def show_main_window():
        # 主界面一露头就**重判**桌宠气泡（**必须排在 bring_to_front() 之后**：isVisible() 是那一刻
        # 才变 True 的，顺序反了会把「开到聊天页」判成「还关着 → 允许补弹」）：落到聊天页只
        # **不再新建**气泡（已经显示的这一轮保留），停在管理 / 设置页则照旧按条件补弹。
        win.bring_to_front()
        refresh_pet_bubble()

    # 系统托盘
    tray = QSystemTrayIcon(QIcon(str(ICON_PATH)), app)
    tray.setToolTip("Ignotus Assistant")
    tray_menu = SquircleMenu()
    # ★2026-10-17 第二十九批（`rev73`）：托盘菜单**始终浅色**。Windows 深色模式下系统会把
    #   原生菜单画成深底，而软件其余界面都是固定浅色 —— 这里用与「铅笔菜单」同一套浅色 QSS
    #   钉死（★别改用 `setPalette()`：`gui.py` 里那条实测写明会被样式表吃掉）。
    tray_menu.setStyleSheet(
        ('QMenu{background:' + COLOR_WHITE + '; color:' + COLOR_TEXT + '; border:1px solid ' + COLOR_BLUE_LIGHT + '; padding:4px;}QMenu::item{padding:8px 20px; color:' + COLOR_TEXT + ';}QMenu::item:selected{background:' + COLOR_BLUE_LIGHT + '; color:' + COLOR_BLUE_DARK + ';}QMenu::item:disabled{color:' + COLOR_TEXT_SUBTLE + ';}QMenu::separator{height:1px; background:' + COLOR_BLUE_LIGHT + '; margin:4px 8px;}')
    )
    # 「打开主界面」= **聊天界面**（与桌宠右键菜单的「主界面」同一条路：切页 + 前置 + 重判气泡）
    tray_menu.addAction("打开主界面", lambda: open_pet_nav(0))
    # ★P2（2026-10-02）：托盘里也能拿到「使用引导 / 一键自检 / 检查更新」——
    #   这三件正是「感觉它不太对劲」时最先想找的东西，只藏在设置页里没人想得到。
    tray_menu.addSeparator()
    tray_menu.addAction("使用引导", lambda: win.show_first_run())
    tray_menu.addAction("一键自检", lambda: win.self_check())
    tray_menu.addAction("检查更新", lambda: win.check_update())

    def export_diagnostics():
        """把当前状态写成脱敏文本，方便用户直接反馈问题。"""
        try:
            facts = health.collect_facts(cfg, asr_ok=asr_state["ok"])
            checks = health.check_all(cfg, tts_installed=facts.get("tts_installed"),
                                      asr_ok=asr_state["ok"])
            path = diagnostics.write_report(
                cfg,
                checks=checks,
                version=APP_VERSION,
                asr_ok=asr_state["ok"],
                tts_installed=facts.get("tts_installed"),
                log_path=logging_setup.log_dir() / "app.log",
            )
            LOG.info("诊断报告已导出：%s", path)
            tray.showMessage("Ignotus Assistant", f"诊断报告已导出到：{path}")
        except Exception:  # noqa: BLE001
            LOG.exception("导出诊断报告失败")
            tray.showMessage("Ignotus Assistant", "诊断报告导出失败，详情见日志。")

    tray_menu.addAction("导出诊断", export_diagnostics)
    tray_menu.addSeparator()

    # 彻底退出：停麦克风、放行关闭拦截、收起桌宠与托盘、重置当前角色、退出
    def quit_app():
        # 视觉：关闭软件立即停止采集（方案 §6「随时可停」）
        try:
            live["timer"].stop()
            live["active"] = False
            live["collector"].reset()
            live["pending"] = None
        except Exception:  # noqa: BLE001
            LOG.debug("退出时停止实时视觉异常已忽略", exc_info=True)
        # 记忆：退出前把当前角色剩余对话尽量处理掉（最多等 1.5s；超时就让后台线程
        # 自生自灭 —— 退出的第一要求仍是「关得掉」）。必须在 current_role 被重置为
        # alice 之前做，否则艾莲的剩余对话会被记到爱丽丝头上。
        try:
            memory_manager.flush_on_exit(timeout=1.5)
        except Exception:  # noqa: BLE001
            LOG.debug("退出前的记忆收尾失败已忽略", exc_info=True)
        # 先标记「正在退出」：此后 closeEvent 一律放行，避免 app.quit() 关闭窗口时
        # 再次走到「关闭软件」分支造成死循环（详见 MainWindow.closeEvent 注释）。
        win.mark_quitting()
        win.set_hide_to_tray(None)
        try:
            pet.close()
        except Exception:
            LOG.debug("退出时关闭桌宠异常已忽略", exc_info=True)
        tray.hide()
        cfg["current_role"] = "alice"
        try:
            save_config(cfg)
        except Exception:  # noqa: BLE001
            LOG.exception("退出前保存配置失败（继续退出）")
        # PortAudio 的 stop/close 没有超时参数：先隐藏界面、保存配置，再把停止动作
        # 放到 daemon 线程里；主线程最多等 150ms，绝不把「关不掉」留给用户。
        stop_in_background(listener, name="microphone", wait=0.15)
        try:
            danger_timer.stop()
        except Exception:  # noqa: BLE001
            LOG.debug("退出时停止危险计时器异常已忽略", exc_info=True)
        QTimer.singleShot(0, app.quit)

    # 退出上方放「设置」（与桌宠右键菜单的「设置」同一条路：落到通用设置页）
    tray_menu.addAction("设置", lambda: open_pet_nav(2))
    tray_menu.addAction("退出", quit_app)
    tray.setContextMenu(tray_menu)

    def on_tray(reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            show_main_window()

    tray.activated.connect(on_tray)
    tray.show()

    # 角色切换：更新 cfg，并由 win.set_current_role 触发 _role_change_cb 同步桌宠贴图
    def switch_role(key: str):
        # ★不可切换的角色（艾莲）**不落盘、不切换**（2026-09-28；docs/02 §24）——
        #   桌宠菜单那边已经把它灰掉、点不动了，这里是**显式失败**兜底：
        #   万一将来有别的调用方直接调 `pet._on_switch("ellen")`，也不会真的切过去。
        if not is_role_switchable(key):
            return
        cfg["current_role"] = key
        save_config(cfg)
        win.set_current_role(key)

    pet.set_roles([(r["name"], k) for k, r in cfg["roles"].items()])
    pet.set_current_role(role_key)
    # 第二款气泡的「第一类内容」**只在当前 API 是 DeepSeek 时才显示**（用户口径）——
    # 注入**取值回调**（每次要用时现读 cfg），所以设置界面里怎么切 API 都不用再通知桌宠。
    pet.set_thinking_api_provider(lambda: get_current_api(cfg))
    # 启动就把余额后台预取一次：等用户单击贴图时已经有得显示了（60s 内不会重复打网络）。
    stats.prefetch_balance(get_current_api(cfg), force=True)
    pet.set_on_switch(switch_role)
    # 桌宠右键菜单：主界面 → 聊天界面；设置 → 设置界面（都同时把主窗口带到最前面）
    def open_pet_nav(index: int):
        """桌宠右键菜单的跳转：**跳完再按新页面重判气泡**（到聊天页不新弹、已显示保留；到设置页照旧补弹）。

        这里必须自己重判一次：跳转目标就是当前页时 `_switch_right_panel()` 会早返回、
        不发换页回调（「主界面」= 聊天页，正好是最常见的那种）。
        """
        win.open_nav_page(index)
        refresh_pet_bubble()

    pet.set_on_home(lambda: open_pet_nav(0))
    pet.set_on_settings(lambda: open_pet_nav(2))
    pet.set_on_quit(quit_app)

    # 音量：初始化滑块位置；改动时持久化并同步 TTS 播放增益
    pet.set_volume(float(cfg.get("volume", 0.5)))

    def on_volume_changed(v: float):
        """**音量变化的唯一落地点**（桌宠菜单里那条音量条 / 通用设置那一行，都汇到这里）。

        落 cfg + 写 TTS 增益 + 把两处 UI 都同步过去：
          * `pet.set_volume()`：桌宠侧（记下值；菜单正开着就顺手把那条音量条拨过去）；
          * `win.sync_volume()`：通用设置那一行（`notify=False`，不会回环）。
        """
        v = max(0.0, min(1.0, float(v)))
        cfg["volume"] = round(v, 2)
        save_config(cfg)
        try:
            from .tts import set_volume as set_tts_volume
            set_tts_volume(v)
        except Exception:
            LOG.debug("同步 TTS 音量失败已忽略", exc_info=True)
        pet.set_volume(v)
        win.sync_volume(v)

    pet.set_on_volume(on_volume_changed)
    # 「通用设置 → 桌宠调整 → 音量」那条路：与桌宠菜单里那条音量条**收敛到同一个函数**
    win.set_volume_cb(on_volume_changed)

    # 静音：点击喇叭图标时同步 TTS 静音开关（不影响音量值，便于恢复）
    def on_mute_changed(muted: bool):
        try:
            from .tts import set_muted
            set_muted(bool(muted))
        except Exception:
            LOG.debug("同步 TTS 静音状态失败已忽略", exc_info=True)

    pet.set_on_mute(on_mute_changed)

    # 防遮挡形态：**语音入口与右键菜单共用这一条回调** —— 弹一条状态提示 + 落一条系统消息。
    # 回调只在「真的发生切换」时触发一次，所以语音和菜单两条路都不会漏提示、也不会重复。
    # 2026-09-18 用户口径：提示**只要「已进入 / 已退出防遮挡模式」这一句** —— 原来那两句解释
    # 压扁 / 恢复细节的长文案已删（和静音模式那条提示同一副长相、同一个落点）。
    def on_power_save_changed(on: bool):
        text = "已进入防遮挡模式" if on else "已退出防遮挡模式"
        pet.flash_toast(text)
        win.add_system_message(text)

    pet.set_on_power_save(on_power_save_changed)

    # 「显示聊天气泡」（检验用；★2026-09-28 右键菜单那一行已下架）：开 = 强制叫出来并**钉住**
    # （不再看静音模式 / 主界面），关 = 立刻淡出。开关本身记在 pet 里，这里只管「开的时候写什么文字」。
    def on_bubble_preview(on: bool):
        if on:
            pet.show_bubble(BUBBLE_PREVIEW_TEXT)
        else:
            pet.hide_bubble()

    pet.set_on_bubble_preview(on_bubble_preview)

    # 角色切换时同步更新桌宠贴图（由 win.set_current_role 触发）
    def on_role_changed(key: str):
        role = cfg["roles"][key]
        pet.set_pet_dir(BASE_DIR / role["pet_dir"])
        pet.set_current_role(key)

    win.set_role_change_cb(on_role_changed)

    # 右栏换页（进管理 / 设置页、切回聊天页）之后重判桌宠气泡：切回聊天页只禁止新弹，
    # 已经显示的这一轮保留到自然收尾；其余情况照旧按条件补弹。
    win.set_page_change_cb(lambda: refresh_pet_bubble())

    # 关闭主窗口 → 隐藏到托盘
    def hide_to_tray():
        tray.showMessage("Ignotus Assistant", "已最小化到托盘，小人继续陪伴你～")

    win.set_hide_to_tray(hide_to_tray)

    # 「设置 → 通用设置 → 重置角色位置」：点一下把桌宠送回默认位置。
    # **直接落位、不做过渡动画** —— 与气泡翻转那种 0.5s 平移不同，重置是一次性动作。
    # 气泡不用在这里管：`PetWindow.moveEvent → _sync_bubble` 会把它带到新位置，
    # 并按新空间重算朝向（空间不够就自己翻过去）。
    def reset_pet_pos():
        # ★侧别每次现读（用户可能刚在「角色默认位置」里切过）—— 走 config 的唯一入口
        pet.move(*pet_default_pos(pet, pet_default_side(cfg)))

    win.set_reset_pet_pos(reset_pet_pos)

    # 「设置 → 通用设置 → 静音模式」这条路的桌宠提示：设置页自己已经落过 cfg、
    # 也提示过用户了，所以这里**只弹一下状态提示气泡**（别重复写 cfg / 页面提示）。
    # 语音那条路（「开启静音模式」）走 `set_mute_mode()`，两条路各弹各的、不会重叠。
    win.set_mute_mode_cb(
        lambda on: pet.flash_toast("已进入静音模式" if on else "已退出静音模式")
    )

    # ---- patpat 模式（2026-09-20）：**模式开着**时左键点贴图 → 叠一只手（抬起/下压）+ 摸摸音效 ----
    # ★二十一改：模式关着单击也**照样形变**，只是没有手、没有声音 —— 模式这一档只管「手 + 声」。
    # ★★二十二改：音效**分两套、各自独立**（用户口径「互不影响，相互独立」），一次点击只响一套 ——
    #   `voices/patpat/`（模式**开着**）/ `voices/normal_pet/`（模式**关着**，`bibu.mp3`）。
    # 两个目录都只有这里知道，分别注入给桌宠（pet.py 不认识项目根）。
    # 两套都是**原声**播放（不跟音量滑块、静音模式也不影响）—— 用户口径「总是原声」。
    pet.set_patpat_sound_dir(BASE_DIR / "voices" / "patpat")
    pet.set_normal_pet_sound_dir(BASE_DIR / "voices" / "normal_pet")

    def on_patpat_changed(on: bool):
        """patpat 模式切换的**唯一落地点**（右键菜单 / 通用设置两个入口都汇到这里）。

        做三件事：① 弹提示（文案按用户口径，落点 = 贴图上方那条状态气泡）；
        ② 把 cfg 里的值同步过去（设置页那一行是按 cfg 初始化的，不同步的话整页重建时会显示旧值）；
        ③ 同步设置页那一行的滑块（右键菜单切的，设置页也要跟着动）。
        cfg 是纯运行时的（`save_config` 会剔掉），所以写它不会落盘。
        """
        text = "patpat模式启动" if on else "patpat模式关闭"
        pet.flash_toast(text)
        cfg.setdefault("general", {})["patpat_mode"] = bool(on)
        win.sync_patpat_mode(on)

    pet.set_on_patpat(on_patpat_changed)
    # 「设置 → 通用设置 → 模式切换 → patpat模式」这条路：设置页自己已经落过 cfg、
    # 也提示过用户了，这里只把桌宠侧的状态切过去（提示由上面那条回调统一弹，不会重叠）。
    win.set_patpat_mode_cb(pet.set_patpat)

    # ---- 桌宠固定（2026-09-22）：开着 = 贴图**不能被拖动**（只锁「拖」，抚摸 / 思考气泡照旧）----
    # 与 patpat 同一套「唯一落地点」写法：右键菜单 / 通用设置两个入口都汇到 on_pet_lock_changed。
    # ★它是**落盘的偏好**（用户口径「记住选择」）⇒ 回调里 `save_config`；提示文案也就不带
    #   「本次运行有效」那半句。★2026-09-29 起静音模式也是同类（落盘），这类对比现在只剩 patpat。
    # ⚠️ 初始值必须在**挂回调之前**注入：`set_locked()` 会往 `_on_lock` 发一次通知，挂上回调之后
    #    再调就会在启动时弹一条「桌宠已固定」的提示气泡（不该有）。此处 `_on_lock` 还是默认空函数。
    # ⚠️ pet 里那个默认是 **False**（可拖，好让单测不受影响）⇒ 真值只能由这里注入，别忘了。
    pet.set_locked(bool(cfg.get("general", {}).get("lock_pet", True)))

    def on_pet_lock_changed(on: bool):
        """「桌宠固定」切换的**唯一落地点**（右键菜单 / 通用设置两个入口都汇到这里）。

        做三件事：① 弹提示；② 把 cfg 里的值同步过去（设置页那一行是按 cfg 初始化的，
        不同步的话整页重建时会显示旧值）；③ 同步设置页那一行的滑块（右键菜单切的，那一行也要动）。
        ★这一项**要落盘**（它是用户的偏好 —— 与 `patpat` 那种纯运行时状态不同；
        ★2026-09-29 起 `mute_mode` 也已经改成落盘，别再写成「静音 / patpat」）。
        """
        pet.flash_toast("桌宠已固定，不会被拖动" if on else "桌宠已解除固定，可以拖动")
        cfg.setdefault("general", {})["lock_pet"] = bool(on)
        save_config(cfg)
        win.sync_pet_lock(on)

    pet.set_on_lock(on_pet_lock_changed)
    # 「设置 → 通用设置 → 桌宠调整 → 桌宠固定」这条路：设置页自己已经落过 cfg、也提示过用户了，
    # 这里只把桌宠侧的状态切过去（提示由上面那条回调统一弹，不会重叠）。
    win.set_pet_lock_cb(pet.set_locked)

    # ---- 角色默认位置（2026-10-06 第十四批 `rev57`）：左侧 / 右侧 ----
    # 与「音量」同一条路：设置页自己已经落过 cfg、也在底部提示过用户了，这里**只做一件事** ——
    # 把桌宠挪到新的默认位置（用户口径「切完立刻过去」，不用再点一次「重置位置」）。
    # ★不弹桌宠提示气泡：贴图自己动了就是最直接的反馈（与音量那条同一个取舍：看得见的事不补话）。
    # ⚠️这个回调**不许**再写 cfg / `save_config`（那是设置页的活），也别做成动画 —— 落位是
    #   「一步到位」的瞬间动作，和「重置角色位置」共用 `pet_default_pos` 这一处计算。
    def on_pet_side_changed(side: str):
        pet.move(*pet_default_pos(pet, side))

    win.set_pet_side_cb(on_pet_side_changed)

    # 「设置 → 通用设置」里选「关闭软件」时走完全退出（含托盘、麦克风清理）
    win.set_quit_app(quit_app)

    # ---- 语音识别与唤醒（本地离线）----
    listening = {"active": False}
    # 本轮「回到聆听」的界面切换是否被压着（`rev72`）：气泡还在逐页显示时置 True，
    # 等气泡淡出结束（`on_pet_bubble_done`）再真正切姿态 / 状态栏。
    listen_ui_pending = {"v": False}
    # 是否已经「睡下」（待机 / 说了「休息吧」）。**这是聆听的唯一否决票**：
    # 一旦睡下，任何迟到的回复收尾都不许再把聆听接回来（否则用户会看到
    # 「说了休息吧，她还在听、还在答」—— 静音模式下必现，原因见 `go_idle`）。
    asleep = {"v": False}
    # ★2026-12-28（v0.13.0）：聊天输入区「打字输入」态。True 期间**语音输入全停**
    #   （`on_text` 入口把麦克风来的话整段丢弃），角色保持「被唤醒、聆听中」；
    #   回复仍按静音模式设置决定出不出声。唯一进入口是界面切到打字输入（`on_input_mode_changed`）。
    text_mode = {"v": False}
    # ★2026-12-26（v0.12.2）：休眠指令已经给出、正在按角色设定回最后一句（回完就睡下）。
    #   对外的效果是**拒绝接收任何新指令**（含唤醒词，见 `on_text`）；`gen` 给超时兜底认轮次。
    sleep_pending = {"v": False, "gen": 0}
    # ★是否**已经醒着**（被唤醒过、且还没睡下）。**只有 `go_idle()` 才解除**。
    #
    # ★★它解决的是「反复被唤醒」：`listening["active"]` 只表示「**这一刻**在等指令」——
    #   她思考 / 说话的整段时间里它是 `False`。于是用户在那几秒里再喊一次唤醒词，
    #   会**又**走一遍唤醒流程：**又**弹「已唤醒」、**又**系统消息、**又**主动打招呼
    #   （2026-09-27 用户报「叫出角色名唤醒后如果再喊唤醒词会显示反复被唤醒」）。
    #   ⇒ 有了 `awake`，唤醒流程的成立条件就从「不在聆听」收紧成「**还没醒**」；
    #     醒着时再喊唤醒词 = 一句普通的话，走正常交流（用户 2026-09-27 拍板）。
    awake = {"v": False}
    # 「唤醒这一轮」的状态（2026-09-30；`rev70` 起回到三键）：
    #   pending         = 当前这一轮回复就是唤醒那一轮（据此记下 `last`）；
    #   awaiting_visible = 招呼已发起、但第一段文字还没上屏（重复纯唤醒词去重用）；
    #   last            = 上一次**实际说过**的开场原文（回带给模型，要求换一种说法）；
    #   index           = 轮转号，每唤醒一次 +1（保证相邻两次换角度）。
    # ★`rev70` 起判档改成**完全 1 : 1 随机**（与时间 / 历史无关）⇒ 原先那两个「小时键」
    #   整套撤掉（旧整点口径的死状态不留）。
    # ★只活在内存里、**不落盘**：重启后从"第一次唤醒"重新开始，符合直觉。
    greet_ui = {"pending": False, "awaiting_visible": False, "last": "", "index": 0}

    def strip_punct(text: str) -> str:
        """去掉标点与空白，只保留文字，用于判断是否真的有指令内容。"""
        import re
        return re.sub(r"[\s\W]+", "", text, flags=re.UNICODE)

    def match_wake_word(text: str):
        # 用去标点后的文本比对，避免"爱丽丝。"这类带标点识别结果匹配不到
        clean = strip_punct(text)
        for key, role in cfg["roles"].items():
            for w in role.get("wake_words", []):
                wc = strip_punct(w)
                if wc and wc in clean:
                    return key, w
        return None, None

    # 唤醒超时定时器：唤醒后启动，收到指令或超时都会取消
    wake_timer = QTimer()
    wake_timer.setSingleShot(True)

    def go_idle(reason: str = ""):
        # ★ 睡下之后，**在途的那条回复流水线必须掐掉** —— 它的收尾会 `emit tts_done`
        #   → `back_to_listening()`，把刚睡下的她重新叫回聆听。静音模式里这条路**必踩**：
        #   没有音频，文字一显示就恢复聆听了（见 `rearm_listening`），于是用户完全可以在
        #   「说话态」还没结束（`silent_hold` 窗口）时就说出「休息吧」—— 此时旧流水线还在
        #   `_interruptible_sleep` 里没走完，走完就把聆听接回来了（现象：说了休息吧，
        #   她还在听、还在答）。
        asleep["v"] = True
        # ★2026-12-26（v0.12.2）：睡下即结束「等最后一句」的挂起态（唯一出口仍只有唤醒词）。
        sleep_pending["v"] = False
        # 手（2026-12-18）：睡下 = 不再动手 —— 任务作废（token 改变 ⇒ 在途结果丢弃），
        # 记录不送记忆（没有下一句由模型说出来的回复可以带它）。
        try:
            if hands_task.active or hands_task.busy:
                hands_task.cancel("cancelled")
            hands_task.records = []
            hands_task.stop_reason = ""
            _hands_invalidate_screen()
        except (NameError, AttributeError):
            pass
        # 睡下时取消「首次招呼尚未可见」的去重状态：下一轮唤醒必须重新走完整流程，
        # 不能被上一轮遗留的 awaiting_visible 卡住。
        greet_ui["pending"] = False
        greet_ui["awaiting_visible"] = False
        # ★睡下**同时**清掉「已经醒着」：唤醒流程的成立条件是「还没醒」，所以
        #   `awake` 必须跟着 `asleep` 一起翻 —— 否则她睡下之后再喊唤醒词会被
        #   「醒着」那条守卫拦住，变成「叫也叫不醒」（`smoke_sleep` 那条
        #   「喊一声能重新唤醒（wake_msgs == 2）」正是守这个的）。
        awake["v"] = False
        # 顺手让上一轮挂下的「文字兜底」定时器作废（seq 一变，`_reply_text_fallback` 就丢弃）
        stream_ui["seq"] += 1
        # 2026-12-17 视觉：睡下后把「忙碌 / 实时在途」标记清掉（实时定时器仍照常打分，但不调用模型）
        round_busy["v"] = False
        live["in_flight"] = False
        # ★同时清掉「分次进行中」：只增 seq 不清它 ⇒ `rearm_listening` 被**持续否决**，
        #   睡醒之后她永远不接指令（方案 §9.3 那个坑的另一种表现）。
        _reset_split()
        # 用户已经点名的「打开类」动作**不该因为一句「休息吧」被悄悄吞掉**：它已经过了
        # 权限校验，只是原计划等语音开场时才执行（`_run_pending_action`）。这里先把它落掉，
        # 免得「掐掉在途回复」顺带变成一个『说了打开却没打开』的回归。
        _run_pending_action()
        pipe = pipeline_state.get("pipe")
        if pipe is not None:
            pipe.cancel()
        listening["active"] = False
        wake_timer.stop()
        listen_ui_pending["v"] = False   # 睡下：上一轮压着的「回到聆听」作废
        bubble_ui["active"] = False
        bubble_ui["shown"] = False
        pet.hide_bubble()          # 睡下之后不许在桌上留一个气泡
        # 常驻提示换成「休眠中」：关掉主界面后光看贴图（尤其防遮挡形态那张不换帧的
        # 扁平图）也能一眼看出她是睡着了，而不是还在等指令。
        pet.set_state_toast("休眠中")
        pet.set_state(State.IDLE.value)
        win.set_status(State.IDLE)
        # ---- 记忆巩固（睡下 / 唤醒超时进入待机）：抽取剩余对话 → 合并护栏 → 状态迁移 ----
        # 在后台线程里做（只调用模型一到两次），不阻塞界面；失败只记日志。
        try:
            _sleep_key = str(cfg.get("current_role") or "alice")
            memory_manager.consolidate(_sleep_key)
        except Exception:  # noqa: BLE001
            LOG.debug("睡下时触发记忆巩固失败已忽略", exc_info=True)
        if reason:
            win.add_system_message(reason)

    def _on_wake_timeout():
        """唤醒超时（1 分钟未收到指令）→ 待机。

        ★2026-12-28（v0.13.0）：打字输入期间不自动进入待机 —— 用户可能正对着键盘打字。
        """
        if text_mode["v"]:
            return
        go_idle("已超过 1 分钟未收到指令，进入待机")

    wake_timer.timeout.connect(_on_wake_timeout)

    def _finish_sleep_pending(gen: int | None = None):
        """休眠指令后的那一轮角色回复已经完整显示（含气泡收完）⇒ 真正睡下。

        ★2026-12-26（v0.12.2）：`sleep_pending` 期间不接新指令；`gen` 给 30s 超时兜底
          认轮次（上一轮的兜底定时器不许把新一轮的挂起态提前结束）。
        """
        if not sleep_pending["v"] or asleep["v"]:
            return
        if gen is not None and int(gen) != int(sleep_pending["gen"]):
            return
        go_idle("好的，我先休息了～")

    def is_sleep_word(text: str) -> bool:
        """兼容旧调用点：休眠判定已统一到注册表（含疑问句闸门与阈值）。"""
        match = command_registry.match_control(text, danger_wake_words)
        if match is None:
            match = _learned_control_for(text)
        return bool(match and match.intent == "sleep")

    def _learned_control_for(text, log_hit: bool = True):
        """2026-12-20：老师教过的本地口令（记忆 / 知识卡 / learned_commands 账本）。

        只在**内置 `match_control` 没命中**时才调用（内置优先）；命中的是白名单里的
        本地控制 intent（防遮挡开/关/开关、静音开/关/开关、实时视觉开/关、休息、住手），
        外层照旧走 `on_command` 里同一套「本地控制」分支 —— 不新增动作类型。

        `log_hit=False`：给 `on_text` 的早拦预判用（不记命中日志，避免同一句话记两条）。
        """
        try:
            role_key = str(cfg.get("current_role") or "alice")
            return learned_commands.match_control(str(text or ""), role_key,
                                                  danger_wake_words, log_hit=log_hit)
        except Exception:  # noqa: BLE001
            LOG.debug("学习口令匹配失败已忽略", exc_info=True)
            return None

    def _explicit_open_action(text):
        """原句是否带**明确的强打开动作**（open_app / open_url / open_path …）。

        ★2026-12-22（v0.11.1）：给「学习到的实时看口令」让位判断用 —— 旧账本把「想看抖音」
        记成 live_on 时，不能让它吞掉句子里明确的「打开抖音」。失败当无。
        """
        try:
            from .tools import detect_action as _detect
            act = _detect(str(text or ""), danger_wake_words)
        except Exception:  # noqa: BLE001
            return None
        return act if (act and _is_strong_action(act)) else None

    def _learned_setting_for(text):
        """2026-12-21：老师教过的通用设置口令（账本 / 记忆扫描 → SettingIntent）。

        只在**内置 `match_setting_command` 没命中**时才调用（内置优先）；返回的意图交给
        `_apply_setting_intent` 统一落地（不写第二套执行逻辑）。
        """
        try:
            role_key = str(cfg.get("current_role") or "alice")
            return learned_commands.match_setting(str(text or ""), role_key,
                                                  danger_wake_words)
        except Exception:  # noqa: BLE001
            LOG.debug("学习设置口令匹配失败已忽略", exc_info=True)
            return None

    def _learned_feature_for(text):
        """2026-12-21：角色自建功能 L1 宏（说法命中已启用功能 → feature dict）。"""
        try:
            return learned_features.match_feature(str(text or ""), danger_wake_words)
        except Exception:  # noqa: BLE001
            LOG.debug("学习功能匹配失败已忽略", exc_info=True)
            return None

    def _learned_action_for(text):
        """★2026-12-22（v0.11.1）：老师教过的「打开某样东西」口令（账本 action 目标）。

        只看账本条目命中；真正动作**当场重新解析** `detect_action(条目里存的指令原文)`
        （例如「打开抖音」），只认强打开类（open_app / open_url / open_path）。
        解析不出来（软件 / 网址变了、剩 search）就当没命中，交给后面照常处理。
        """
        try:
            role_key = str(cfg.get("current_role") or "alice")
            entry = learned_commands.match_action(str(text or ""), role_key,
                                                  danger_wake_words)
            if not entry:
                return None
            target = entry.get("target") or {}
            from .tools import detect_action
            act = detect_action(str(target.get("text") or ""), danger_wake_words)
            if (not isinstance(act, dict)
                    or str(act.get("type") or "") not in learned_commands.OPEN_ACTION_TYPES):
                LOG.warning("学习动作口令「%s」的目标现在解析不出来：%r",
                            entry.get("alias"), target.get("text"))
                return None
            return act
        except Exception:  # noqa: BLE001
            LOG.debug("学习动作口令匹配失败已忽略", exc_info=True)
            return None

    def _run_learned_feature(key: str, feature: dict, text: str, on_fail=None) -> None:
        """按步骤执行 L1 宏（主线程 QTimer 链）。任一步失败 ⇒ 如实回执「第 n 步没成」。

        `on_fail(failed_index)`：可选覆盖失败回执（语义触发路径用它追加角色口吻的失败回执）。
        """
        steps = list((feature or {}).get("steps") or [])
        name = str((feature or {}).get("name") or "")

        def finish(ok: bool, failed_index: int = 0) -> None:
            if ok:
                done_text = str((feature or {}).get("announce") or "").strip()
                if not done_text:
                    done_text = f"「{name}」做完啦"
                _announce_setting(done_text, system_text="")
            else:
                if on_fail is not None:
                    on_fail(int(failed_index))
                else:
                    _announce_setting(f"「{name}」没做完：第 {int(failed_index)} 步没成",
                                      system_text="")

        def run_step(i: int) -> None:
            if asleep["v"]:
                LOG.info("学习功能「%s」执行中断：已睡下", name)
                return
            if i >= len(steps):
                finish(True)
                return
            step = steps[i]
            try:
                learned_features.apply_step(pet, step, index=i + 1)
            except Exception as exc:  # noqa: BLE001
                LOG.warning("学习功能「%s」第 %d 步没成：%s", name, i + 1, exc)
                finish(False, i + 1)
                return
            try:
                wait_ms = max(0, int((step or {}).get("wait_ms") or 0))
            except (TypeError, ValueError):
                wait_ms = 0
            QTimer.singleShot(wait_ms, lambda nxt=i + 1: run_step(nxt))

        run_step(0)

    def rearm_listening():
        """只把「继续聆听」接回来，**不动桌宠姿态**。

        静音模式没有真实音频，说话态时长是**估算**出来的（见 `pipeline.silent_hold_seconds`）。
        若因此把「继续聆听」也一起拖住，就等于凭空禁止用户接着下指令 —— 那才是真的影响
        回应速度。所以**没有音频时**：文字一显示就恢复聆听，桌宠姿态该停多久停多久。

        ★ 但她**已经睡下**时一律不许接回来：这是「休息吧」之后还答话的根因所在
        （迟到的回复收尾会走到这里）。睡下的唯一解除方式是唤醒词，见 `on_text`。

        ★★2026-10-08（第十七批 `rev61`）新增**分次期间的持续否决**：分次还没走完时不接回来
        （方案 §9「完全禁死」——那 1~2 秒里说的话一律丢弃，含唤醒词）。判据是
        `split_ui["split"]` 这个**状态**而不是一次性的布尔，且各处自增 `seq`，
        所以迟到的收尾回调改不回来（本项目登记过的坑：见方案 §9.3）。

        ★2026-12-26（v0.12.2）：休眠指令后、角色最后一句还没显示完（`sleep_pending`）时
        同样不许接回来 —— 那一轮只是「说完就睡」，说完由 `go_idle` 落睡下态。
        """
        if asleep["v"] or sleep_pending["v"]:
            return
        if _split_speaking():
            return
        listening["active"] = True
        # ★2026-12-28（v0.13.0）：打字输入期间不给 `wake_timer` 续时（否则 1 分钟后会走
        #   `_on_wake_timeout`；这里干脆不启动，回语音时由 `on_input_mode_changed` 重新起表）。
        if not text_mode["v"]:
            wake_timer.start(WAKE_TIMEOUT_MS)

    def apply_listening_ui():
        """把界面切回「聆听」：常驻提示「待机中」+ 贴图站姿 + 状态栏。

        ★`rev72`：这一组**不再**在 `back_to_listening()` 里无条件执行 —— 桌宠气泡还在
        逐页显示时必须保持「说话」姿态（用户报：静音模式下第一句一翻页，她就变回待机，
        气泡却还在讲）。等气泡真正收完（`on_pet_bubble_done`）再调这里。
        """
        # 实时视觉运行中：常驻状态提示改为「正在看屏幕」（同一位置、同一样式），
        # 停止时再回到「待机中」（视觉方案 §5.7）。
        toast = "正在看屏幕" if live["active"] and not asleep["v"] else "待机中"
        pet.set_state_toast(toast, dots=True)
        pet.set_state(State.LISTENING.value)
        win.set_status(State.LISTENING)

    def on_pet_bubble_done():
        """气泡淡出结束：休眠回复收完就正式睡下；否则把之前压着的「回到聆听」补上。"""
        if sleep_pending["v"] and not asleep["v"]:
            _finish_sleep_pending()
            return
        if listen_ui_pending["v"] and not asleep["v"]:
            listen_ui_pending["v"] = False
            apply_listening_ui()

    pet.set_bubble_done_cb(on_pet_bubble_done)

    def back_to_listening():
        """收到指令并处理完后，回到聆听状态，继续等待下一条指令。"""
        if asleep["v"]:
            return      # 睡下之后不许被「迟到的回复收尾」叫醒（连桌宠姿态一起挡住）
        # 2026-12-17 视觉：一轮回复真正收尾 ⇒ 解除「忙碌」并记下时刻（实时视觉要隔 0.8s）
        round_busy["v"] = False
        live["in_flight"] = False
        live["last_done"] = time.monotonic()
        # ★分次输出还没走完时**不能**在这里收尾（方案 §9）：
        #   · 没有音频（静音 / 静音模式 / 合成失败）：分次是纯计时驱动的，慢一点很正常
        #     ⇒ 等她显示完，`_finish_split` 会再来一次；
        #   · 有音频：`tts_done` 就代表声音已经放完了 ⇒ 剩下的段**立刻补齐**，
        #     绝不能因为「音频回退路径没报段边界」而永远卡在「分次中」（那就是永久禁听）。
        if _split_speaking():
            if reply_silent["v"]:
                return
            _flush_split()
        bubble_ui["active"] = False
        if sleep_pending["v"]:
            # ★2026-12-26（v0.12.2）：休眠指令后的那一轮回复 —— 等气泡（聊天界面 / 贴图气泡）
            #   完整显示并淡出结束再真正睡下；期间绝不把聆听接回来。
            pet.hide_bubble_when_done()
            if pet.is_bubble_visible() and not pet.is_bubble_preview():
                return
            _finish_sleep_pending()
            return
        rearm_listening()
        # 这一轮说完了 -> **等气泡这一页停够**再淡出（`rev71`：最后一页不许刚露头就消失；
        # 强制收起仍走 `hide_bubble()`，见 `PetWindow.hide_bubble_when_done`）。
        pet.hide_bubble_when_done()
        if pet.is_bubble_visible() and not pet.is_bubble_preview():
            # ★`rev72`（静音模式分段 bug）：气泡还在逐页显示 ⇒ 桌宠**保持说话姿态**，
            #   等它真正收完（`on_pet_bubble_done`）再切「聆听 + 待机中」。
            #   以前这里直接切，于是第一句一翻页她就变回待机，气泡却还在讲。
            listen_ui_pending["v"] = True
            return
        # 又能等指令了：常驻提示挂回「待机中」，点动画（1s 一个点）自己走。
        apply_listening_ui()

    # ---- AI 对话（想）----
    ai_history = {}  # {role_key: [{"role", "content"}]}
    # 思考提示延迟显示协调：pending=True 表示"1.5s 后仍需显示思考提示"
    thinking_ui = {"pending": False}
    # 待执行的动作（打开类），在语音开始播放时同步执行
    pending_action = {"action": None}
    # 危险级操作倒计时的界面状态：label = 当前正在倒计时的排程名（None 表示无排程）；
    # card = 屏幕正中央那张弹窗**已经放出来了**（它要等回复开口才弹，见 `sync_danger_card`）
    danger_ui = {"label": None, "card": False}

    # 倒计时弹窗的两个按钮：点击 → 与语音那条路**共用同一个函数**（GUI 不认识 tools）
    def on_danger_run_now():
        from .tools import run_pending_danger_now
        label = run_pending_danger_now()
        if not label:
            return                      # 排程已经没了（到点 / 被取消）：什么都不做
        danger_ui["label"] = None
        win.set_notice("")
        win.hide_danger_countdown()     # 排队都执行了：弹窗当场淡出
        win.add_system_message(f"已立刻执行「{label}」，不再等待倒计时。")

    def on_danger_cancel():
        from .tools import cancel_pending_danger
        label = cancel_pending_danger()
        if not label:
            return
        danger_ui["label"] = None
        win.set_notice("")
        # 点按钮取消 = 语音取消：弹窗也要转**红色取消态**（保持 1.5s 再自己淡出），
        # 不能只在下一秒被 tick 当成「队列空了」白白收掉。
        win.cancel_danger_countdown()
        win.add_system_message(f"已中止「{label}」，没有执行。")

    win.set_danger_callbacks(on_danger_run_now, on_danger_cancel)
    # 正在跑的那条回复流水线（工作线程里创建；主线程只用它 cancel）
    pipeline_state = {"pipe": None}
    # 在途回复的作废开关（给 `chat_stream(should_stop=...)` 用；UI 迟到回调另由 seq 守卫）
    reply_state = {"abort": None}

    def _abort_reply_inflight() -> None:
        """取消 / 立即执行时把在途回复作废：停流、停回调、清掉旧气泡。"""
        ev = reply_state.get("abort")
        if ev is not None:
            ev.set()
        pipe = pipeline_state.get("pipe")
        if pipe is not None:
            pipe.cancel()
        # 已排队的旧回调（`on_reply_done` / 固定回复 / 兜底定时器）也一并作废：
        # seq 是主线程这边唯一的「轮次判据」，不增号它们还会照常落历史、冒气泡。
        stream_ui["seq"] += 1
        round_busy["v"] = False
        live["in_flight"] = False
        # 手（2026-12-18）：在途的手部任务一并作废（token 改变 → 迟到结果丢弃）
        try:
            if hands_task.active or hands_task.busy:
                hands_task.cancel("cancelled")
                hands_task.records = []
                hands_task.stop_reason = ""
            _hands_invalidate_screen()
        except (NameError, AttributeError):
            pass
        _reset_split()
        thinking_ui["pending"] = False
        win.hide_thinking()
        bubble_ui["active"] = False
        bubble_ui["shown"] = False
        pet.hide_bubble()
    # 回复的界面状态（**只在主线程读写**）：
    #   bubble 气泡是否已建；saved 聊天记录是否已落；zh 已到的完整中文；key 角色；
    #   seq 请求序号（过期的兜底定时器靠它丢弃）
    #   allow_split = 本轮**是否参与**分次（开关关着 / 危险固定回复 ⇒ False；★唤醒招呼也参与）
    stream_ui = {"bubble": False, "saved": False, "zh": "", "key": "", "seq": 0,
                 "allow_split": False, "user_text": "", "live_round": False,
                 "zoom_used": False}
    # 是否有一轮回复正在进行（思考 / 合成 / 播放 / 分次都算）。实时视觉只在空闲时调用模型。
    round_busy = {"v": False}
    # 本轮桌宠聊天气泡的载荷与显示状态。**前后台变化要能重判**：主窗口被打开软件 /
    # 浏览器盖住时，开场那一刻可能还是前台，抢焦点发生在动作执行之后。
    bubble_ui = {"active": False, "shown": False, "zh": "", "segments": None,
                 "total_ms": None}
    # 这一轮是不是「没有音频」（静音 / 静音模式 / 合成失败）：文字显示后要立刻恢复聆听 ——
    # 因为此时并没有声音在播，把「继续聆听」一起拖住是凭空降低响应性。
    reply_silent = {"v": False}
    # ---- 分次输出（2026-10-08 第十七批 `rev61`；方案见仓库外 `new-proj/角色分次输出方案.md`）----
    # 「一条回复分几次吐」的界面状态（**只在主线程读写**；工作线程只通过 `_SplitSegBridge`
    # 发信号回来）：
    #   segs  = 本轮要显示的若干段（`split_reply.display_segments` 的产物，唯一真值）
    #   shown = 已显示的段数（0 = 还没开场 ⇒ 还没建气泡）
    #   split = 分次是否**仍在进行**：这是禁听「持续否决」的判据（方案 §9.3）——
    #           不能用瞬时布尔，否则迟到的收尾回调会把聆听状态改回来。
    split_ui = {"segs": [], "shown": 0, "split": False, "timed": False}

    def _reset_split():
        """给新一轮（或掐掉在途回复）腾位：分段与「分次进行中」一起清掉。

        ★必须与 `stream_ui["seq"] += 1` **成对出现** —— 只增 seq 不清 split，界面就永远
        停在「分次进行中」⇒ `rearm_listening` 被持续否决，她从此不接指令。
        """
        split_ui["segs"] = []
        split_ui["shown"] = 0
        split_ui["split"] = False
        split_ui["timed"] = False

    def _split_speaking() -> bool:
        """本轮分次输出是否还在进行（禁听的**唯一**判据，方案 §9.3）。"""
        return bool(split_ui["split"])

    def _reply_in_progress() -> bool:
        """这一轮回复是否还在进行 / 还没彻底收尾。

        ★2026-12-26（v0.12.2，用户报的 bug）：她回复过程中（思考 / 合成 / 语音播放 /
          说话态 / 分次 / 聊天界面或贴图气泡还在显示）用户再说话，旧行为会**接收并直接
          开始下一轮**（打断上一轮）：
            · 静音模式开场就把 `listening["active"]` 接回来（`on_speak_started` → `rearm_listening`）；
            · 话里带唤醒词时 `listening["active"] or key` 更是不看状态直接进 `on_command`；
            · 语音收尾后气泡还在翻页时聆听也已经接回（`listen_ui_pending`）。
          `on_text` 用这里挡住「回复中开新一轮」，等这一轮彻底收完才重新接收指令。
        """
        return bool(round_busy["v"] or split_ui["split"] or bubble_ui["active"]
                    or listen_ui_pending["v"])

    def _split_segments(zh: str):
        """这条中文回复在界面上要显示成几条（**唯一入口**：主线程显示与工作线程的音频切点
        都从它取值 —— 工作线程那边走的是同一个纯函数 `split_display_segments`）。

        ★「这一轮参不参与分次」**在这里统一判**：开关关着 / 危险固定回复
        ⇒ 整条一段（只去段末句号）。★别只拦一边 —— 显示拆成 N 条、音频却没切（或反过来），
        文字就会去等一个**永远不会来**的段边界，表现是「卡住 + 永久禁听」。
        """
        if not stream_ui.get("allow_split"):
            one = split_strip_end_period(zh)
            return [one] if one else []
        segs = win.display_segments(zh)
        return [s for s in segs if str(s or "").strip()]

    def _show_thinking_delayed(name: str):
        """延迟回调：若思考提示仍待显示（AI 尚未回复），则显示。"""
        if thinking_ui["pending"]:
            win.show_thinking(name)

    def _ja_usable(text: str) -> bool:
        """这一份文本能不能当日语送去合成（★唯一判据在 `app/ai.py::ja_usable`）。

        ★这里**不做第二份判据**，只做三件事：
          ① 空串直接 False；
          ② 延迟导入（顶层 import `openai` 没必要，本模块其余地方同款）；
          ③ 替身模块（探针把 `app.ai` 整个换掉时）没有这个函数 ⇒ **保守放行** ——
             一道守卫绝不能把「本来能出声」变成「一声不吭」。
        """
        if not (text or "").strip():
            return False
        try:
            from .ai import ja_usable
        except Exception:  # noqa: BLE001
            return True
        return ja_usable(text)

    def _notice_no_voice(key: str, zh: str, ja: str) -> None:
        """★`rev65`：本轮**本该出声**却拿不到合规日语 ⇒ 明确告诉用户「这一句不出声」。

        为什么要有：按新口径，日语三次都不合规时**不再**中文兜底合成（以前会「用中文说话」），
        用户能看到的只有中文文字 —— 不提示的话，现象看起来就是「莫名没声音」。

        ★只在「本来该有声」时提示：静音模式 / 点了喇叭静音 / 音量 0 本来就该安静，
          那几种情况下没声音是**预期**，再弹一行提示只会是噪音。
        ★**只提示、不动任何状态**（水印类注释里那条「不许骗用户」的反面：这里是在
          「不出声」这件事上**如实告知**）。
        """
        if ja or not zh or asleep["v"]:
            return
        try:
            from .tts import is_muted
            if mute_mode_on() or is_muted() or float(cfg.get("volume", 0.5)) <= 0.0:
                return
        except Exception:  # noqa: BLE001
            LOG.debug("查询语音静音状态失败已忽略", exc_info=True)
        win.add_system_message("（本条的日语没生成成功，这一句就不出声了）")

    def _maybe_zoom_retry(key: str, zh: str) -> bool:
        """放大看（§4.4）：她回答「看不清」且上一轮带过图 ⇒ 改用 1596×1064 单帧再发一次。

        仅自动放大一次（`stream_ui["zoom_used"]`）：第二次再回看不清就照常显示。
        用户明说「放大看看」走 `_perform_explicit_look(zoom=True)`，不走这里。
        """
        if stream_ui.get("zoom_used") or stream_ui.get("live_round"):
            return False
        if not vision.looks_unclear(zh):
            return False
        if not reply_state.get("had_images", {}).get(key):
            return False
        if not _vision_ready(key):
            return False
        api = _vision_api_for(key)
        url = _capture_look_image(True)
        if not url:
            return False
        pipe = pipeline_state.get("pipe")
        if pipe is not None:
            try:
                pipe.cancel()
            except Exception:  # noqa: BLE001
                LOG.debug("放大重试时取消旧流水线异常已忽略", exc_info=True)
        _vision_notice(vision.ZOOM_NOTICE.format(name=str(api.get("name") or "")))
        LOG.info("模型说看不清 ⇒ 改用放大单帧（1596×1064）重发一次")
        _ask_ai(key, str(stream_ui.get("user_text") or ""), add_user_to_history=False,
                images=[url], look_enabled=False, vision_continue=True, zoom_used=True,
                hands_continue=bool(_hands_on()), hands_context=_hands_screen_context())
        _hands_mark_screen_sent()
        return True

    def on_ai_reply(seq: int, key: str, zh: str, ja: str, api_name: str = ""):
        # 迟到的上一轮回复（取消 / 立即执行 / 新指令已经开了下一轮）→ 丢弃。
        if seq and seq != stream_ui["seq"]:
            return
        # ★2026-12-22（v0.11.0）：模型误吐的控制标记行不进台词 / 历史（只给控制层读）。
        zh = hands_protocol.strip_marker_lines(zh)
        # 实时看的沉默回复（§5.4）：不出声、不显示，直接回待机。
        if stream_ui.get("live_round") and vision.is_silent_reply(zh, ja):
            greet_ui["awaiting_visible"] = False
            thinking_ui["pending"] = False
            win.hide_thinking()
            live["in_flight"] = False
            LOG.info("实时视觉：这一眼没有值得说的（沉默）")
            back_to_listening()
            return
        if _maybe_zoom_retry(key, zh):
            return
        # 非流式回退也可能承接「首次唤醒招呼」。这里和 `on_reply_done` 同一口径：
        # 先记下实际说出的招呼，再清 `pending`；`awaiting_visible` 要留到文字真正出现，
        # 否则等待语音的这段时间里，重复唤醒词仍会另开一轮。
        if greet_ui["pending"]:
            greet_ui["pending"] = False
            if zh:
                greet_ui["last"] = zh
            else:
                greet_ui["awaiting_visible"] = False
        # 回复回来后若当前 API 已经换人，直接丢弃这条回复：
        # 保证同一时刻只有「当前 API」在参与对话，被换下去的 API 立即停止使用，
        # 不会出现旧 API 的回复和新 API 的回复同时冒出来的情况。
        if api_name and api_name != current_api_name(cfg, key):
            greet_ui["awaiting_visible"] = False
            thinking_ui["pending"] = False
            win.hide_thinking()
            back_to_listening()
            return
        if not zh and not ja:
            greet_ui["awaiting_visible"] = False
            thinking_ui["pending"] = False
            win.hide_thinking()
            win.add_system_message("（AI 回复失败，请检查 API 配置或网络）")
            back_to_listening()
            return
        # ★★`rev65`：模型把**中文**写进「日语：」那一槽时（真机 bug：合成出来的是没有意义的
        #   怪音），这里就**当成没有日语** —— 既不送合成，也不写进历史（历史里存「中文当日语」
        #   只会把模型越带越偏）。界面提示统一由 `_notice_no_voice` 给。
        if ja and not _ja_usable(ja):
            LOG.warning("本轮的日语不合规（一个假名都没有 ⇒ 大概率是中文）⇒ 当成没有日语：%r",
                        ja[:40])
            ja = ""
        # 历史存完整双语格式（含间隔符），保持格式一致性，避免 AI 后续模仿纯中文导致日语缺失
        if ja:
            history_content = f"中文：{zh}|||日语：{ja}"
        else:
            history_content = zh
        ai_history.setdefault(key, []).append({"role": "assistant", "content": history_content})
        # 只保留最近 6 条（3 轮），避免历史过长拖慢生成
        if len(ai_history[key]) > 6:
            del ai_history[key][:-6]
        # ---- 记忆结算（2026-12-16）：强 / 弱命中、出界检测与熔断、记一轮待抽取对话 ----
        try:
            _mem_name = str((cfg.get("roles") or {}).get(key, {}).get("name") or key)
            # 手（2026-12-18，方案 §9）：本轮帮忙操作电脑的记录随对话交给记忆整理。
            memory_manager.finish_reply(key, _mem_name, zh,
                                        record=_hands_on_answer_done())
        except Exception:  # noqa: BLE001
            LOG.warning("回复后结算记忆失败（不影响已显示的回复）", exc_info=True)
        # 保持 thinking 状态（合成语音期间仍显示「正在思考...」），不提前切 speaking
        # 后台合成日语语音；合成完成后（经信号切回主线程）再切说话态、同步显示文字 + 播放声音
        try:
            from .tts import DEFAULT_TEXT_LANGUAGE, synthesize_with_bang, is_muted

            def synth_worker():
                # 静音（点击喇叭 / 音量=0）或「静音模式」时跳过合成，加快回复速度；否则一定走合成
                if mute_mode_on() or is_muted() or float(cfg.get("volume", 0.5)) <= 0.0:
                    tts_ready_bridge.ready.emit(seq, key, zh, ja, "")
                    return
                if ja:
                    # ★主语言取自 `tts.DEFAULT_TEXT_LANGUAGE`（= 「回复语言」的唯一真值），
                    #   别在这儿再写一次 "ja" —— 那会让「设定卡」页显示的语言与实际合成的不一致。
                    tmp = synthesize_with_bang(key, ja, text_language=DEFAULT_TEXT_LANGUAGE)
                else:
                    # ★★`rev65`：没有可用日语 ⇒ **不出声**（原先改用中文兜底合成，用户听到的
                    #   就是「角色用中文说话」）。用户口径：三次输出都没拿到合规日语 ⇒
                    #   「不出声 + 界面提示」（提示由 `on_tts_ready` 统一给）。
                    LOG.warning("本轮没有可用的日语（模型未按人设输出）⇒ 不出声，只显示中文：%r",
                                zh[:40])
                    tmp = ""
                tts_ready_bridge.ready.emit(seq, key, zh, ja, tmp or "")

            threading.Thread(target=synth_worker, daemon=True).start()
        except Exception:
            tts_ready_bridge.ready.emit(seq, key, zh, ja, "")

    def _run_pending_action():
        """待执行的「打开类」动作：与语音播放同步执行（先出字 / 先出声两条路都调它）。

        ★定义在 `on_tts_ready` **之前**：它会被 `on_tts_ready` 引用，先定义后使用，
        免掉「事件在定义之前就被驱动到」的隐患。
        """
        action = pending_action.get("action")
        if not action:
            return
        pending_action["action"] = None

        def exec_worker():
            try:
                from .tools import execute_action
                execute_action(action)
            except Exception:
                LOG.debug("待执行动作执行异常已忽略", exc_info=True)

        threading.Thread(target=exec_worker, daemon=True).start()

    def on_tts_ready(seq: int, key: str, zh: str, ja: str, tmp: str):
        # 上一轮的合成结果迟到了（取消 / 立即执行 / 新指令）→ 不再显示、不再播放。
        if seq and seq != stream_ui["seq"]:
            if tmp:
                try:
                    import os as _os
                    _os.remove(tmp)
                except OSError:
                    pass
            return
        # 已经睡下（说了「休息吧」/ 待机超时）：这是一条**迟到的回复**，别再出声、别再冒字。
        # 不拦的话，她「休息」之后还会在聊天区冒出一句回复（用户报的就是这类现象）。
        if asleep["v"]:
            if tmp:
                try:
                    import os as _os
                    _os.remove(tmp)      # 别把已经用不上的临时 wav 留在磁盘上
                except OSError:
                    pass
            return
        # ★分次（方案 §13.1 #3）：**非流式回退**这条路径只对**界面文字**分次（按估算节奏），
        #   不做音频插静音 / 不做段边界回调（`play_wav(tmp)` 照旧整段播）。
        #   `timed=True` = 后半段交给计时器链，不等任何音频段边界。
        split_ui["segs"] = _split_segments(zh)
        split_ui["shown"] = 0
        stream_ui["key"] = key
        stream_ui["bubble"] = False
        reply_silent["v"] = not tmp     # 没音频 ⇒ 分次走完才算这一轮说完（`_finish_split`）
        # 本轮序号**按值**抓下来：下面要跨线程回传（到点才读会读到下一轮的号，守卫形同虚设）
        seq_now = seq or stream_ui["seq"]
        if not tmp:
            _notice_no_voice(key, zh, ja)
            # 没有音频可播（静音 / 静音模式 / 合成失败）：连「声音开始」那一刻都没有 ⇒
            #   文字就地显示（`_start_reply_display` 顺手切「说话态」、清「思考中」）。
            #   接下来只是「说话态」该停多久的问题：按文本长度估算（音频时长 ≈ 0.22 s/字），
            #   让静音与出声两种模式的说话态时长一致 —— 原先静音写死 ≤1.5s，长回复的动画一闪就没了。
            _start_reply_display(key, zh, timed=True)
            # 执行待执行的动作（打开类），与「文字与声音同刻」那一刻同步 —— 与
            # `on_speak_started` / `on_tts_reveal` 是同一件事（三条开场路径都调它），只留一份实现。
            _run_pending_action()
            from .pipeline import silent_hold_seconds
            # 说话态该停多久：**分次的停顿也算进去**（否则贴图姿态会比文字先收）
            rearm_listening()      # 并没有声音在播，别把「继续聆听」也一起拖住
            hold = silent_hold_seconds(ja or zh) + sum(
                split_pause_schedule(split_ui["segs"], mute=mute_mode_on()))
            QTimer.singleShot(int(hold * 1000),
                              lambda: tts_done_bridge.done.emit(seq_now))
            return
        # ★★有音频：文字必须挂在「**声音真正开始**」那一刻（2026-10-08 第十九批 `rev63`，
        #   真机 bug「先出字、后出声」）。以前这里是**先 `_start_reply_display` 出字、
        #   再起播放线程** —— 而打开音频设备 / 读文件 / 写缓冲都发生在那之后 ⇒ 文字必然
        #   早于声音（真机 0.4s 上下）。本模块的硬不变式是「文字与声音同刻」⇒ 出字改由
        #   `play_wav` 的开场回调驱动（与流水线路径同一条不变式，只是那条路走
        #   `speak_start_bridge`；区别只在「第 2 段起由谁推进」，故分成两个回传，见
        #   `_TtsRevealBridge`）。顺带把「清思考提示 / 切说话态」一并挪到那一刻
        #   （它们本来就在 `_enter_speaking_ui` 里）—— 留在原地会出现
        #   「思考提示已经没了、回复文字还没出来」的 ~0.4s 空档。
        def reveal():
            tts_reveal_bridge.reveal.emit(seq_now, key, zh)

        # 后台播放声音，播放完成后回到聆听状态
        def play_worker():
            from .tts import play_wav
            import os
            try:
                play_wav(tmp, on_started=reveal)
            finally:
                # 保险：`play_wav` 没回调（打不开设备 / 直接抛异常）也必须把文字放出来，
                # 绝不能因为「声音没起来」把整条回复吞掉（`reveal` / `_start_reply_display`
                # 都幂等，多调一次无害）。
                reveal()
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                tts_done_bridge.done.emit(seq_now)

        threading.Thread(target=play_worker, daemon=True).start()

    # ---- 流式回复的三个回传（第一句出声 / 中文陆续到达 / 整段完整）----

    def _finish_stream_message(key: str, zh: str):
        """把这条回复落进聊天记录（**只落一次**：兜底先出字、随后语音才就绪时别落两遍）。"""
        if stream_ui["saved"] or not zh:
            return
        stream_ui["saved"] = True
        win.finish_assistant_message(key, zh)

    def pet_bubble_allowed() -> bool:
        """桌宠聊天气泡的出现条件（**只此一条**）：**用户现在看不到聊天区**。

        ① 主界面关着（关闭到托盘 / 开机自启的静默启动）；② 主界面开着但当前不是聊天页
        （停在各管理页 / 设置页）；③ 停在聊天页但**最小化到任务栏**（`isVisible()` 仍是 True，
        可聊天区同样在屏幕上看不见）；④ 停在聊天页、没最小化，但**主窗口已不是前台**
        （打开软件 / 浏览器把它盖住了）。这些情况下这一轮的回复就只剩声音 —— 静音模式下连声音也没有。
        **静音模式不参与判定**（2026-09-18 起），见 docs/01 F6、design.md 4.16。
        """
        return not win.is_chat_visible()

    def refresh_pet_bubble() -> None:
        """条件变了（换页 / 主界面显示 / 前台变化）之后重判一次。

        用户看不到聊天区时要能**补弹**：`打开 XXX` / `搜索 XXX` 会抢走前台，但动作是在
        回复开场之后才执行的；只在开场判一次会漏掉这种「主窗口明明开着、却被别的软件盖住」。
        只用**本轮仍有效**的载荷，回复结束后 `bubble_ui["active"]` 已置假，不会把旧回复翻出来。

        ★2026-11-16：聊天区重新可见时只**阻止新建**，已经显示的气泡不在这里收掉 ——
        用户要求「从关闭 / 设置页转到聊天界面时保持该次输出」；自然收尾仍由
        `back_to_listening()` 的 `hide_bubble_when_done()` 负责。
        """
        bubble_ui["shown"] = _refresh_pet_bubble_state(
            bool(bubble_ui["active"]),
            pet_bubble_allowed(),
            bool(bubble_ui["shown"]),
            pet.is_bubble_preview(),
            lambda: pet.hide_bubble(),
            lambda: pet.show_bubble(bubble_ui["zh"], segments=bubble_ui["segments"],
                                    total_ms=bubble_ui["total_ms"]),
        )

    def show_pet_bubble(zh: str, segments=None, total_ms=None) -> None:
        """桌宠聊天气泡：记录本轮载荷，再交给 `refresh_pet_bubble()` 按统一条件判。

        用户看不到聊天区时，这一轮的回复就只剩声音（静音模式下连声音也没有）—— 气泡把这一轮的
        中文回复搬到贴图旁边（见 docs/01 F6 小节、design.md 4.16）。

        条件不满足时**只禁止新建**（2026-11-16），不再主动收起已经显示的气泡 ——
        从关闭 / 设置页转到聊天界面时，用户要求保留这一次输出。强制收起点仍是
        `back_to_listening`（本轮自然结束）/ `go_idle` / 新一轮作废 / 预览关闭；
        `show_main_window()` / `open_pet_nav()` / 换页回调 / 前后台切换只负责重判「要不要新建」。

        `segments`（2026-10-08）：分次输出时把**这几段**交给气泡分页 —— 气泡本身**不分次**
        （一次性出来），但口癖那一段会**单独占一页**（方案 §10.2 #11）。
        """
        bubble_ui.update(active=bool(zh), shown=False, zh=zh or "",
                         segments=segments, total_ms=total_ms)
        refresh_pet_bubble()

    def sync_danger_card() -> None:
        """危险操作排程中 -> 把**屏幕正中央**的倒计时弹窗亮出来（回复开口的那一刻调）。

        用户口径：弹窗要**等语音和文字回复输出时同步弹出**，而不是排程一落地就抢在回复前面跳出来。
        所以「弹出」这个动作挂在这里（`_enter_speaking_ui` 是「文字与声音同刻出现」的唯一入口），
        每秒的 `_tick_danger` 只负责**改数字**（它那边有一条 `danger_ui["card"]` 守卫）。
        """
        from .tools import pending_danger
        pd = pending_danger()
        if not pd:
            return
        danger_ui["label"] = pd["label"]
        danger_ui["card"] = True
        win.set_notice(f"{pd['label']}将在 {pd['remaining']} 秒后执行 · 仅可回复「取消」或「立刻执行」")
        win.show_danger_countdown(pd["label"], pd["remaining"])

    def _enter_speaking_ui(zh: str = "", pages=None):
        """切到「说话」界面态：关掉「思考中」提示与状态、桌宠转说话、按需冒气泡。

        开场有两条路径（正常开场 / 兜底先出字），**都要走这里** —— 漏一处就会出现
        「状态栏还写着『思考中…』、回复文字却已经显示」的错位（真机报过的 bug）。
        气泡也挂在这里：它是「说话」这个界面态的一部分，不该另开第二个入口。
        `pages`：分次输出时交给桌宠气泡的**分段**（气泡不分次，但按段分页，见
        `show_pet_bubble`）。
        """
        thinking_ui["pending"] = False
        listen_ui_pending["v"] = False   # 新一轮开口：上一轮压着的「回到聆听」作废
        win.hide_thinking()
        pet.set_state(State.SPEAKING.value)
        win.set_status(State.SPEAKING)
        # ★`rev71`（节拍同源）：气泡的**总时长** = 阅读节拍 + 段间停顿，与这一轮同源 ——
        #   否则气泡按 220ms/字自己算，最后一页会与「这一轮说完」对不上（用户报的那个 bug）。
        segs = list(pages or [])
        total_ms = None
        if len(segs) >= 2:
            pauses = split_pause_schedule(segs, mute=mute_mode_on())
            total_ms = int(round(sum(pauses) * 1000)) + sum(
                bubble_page_dwell_ms(s) for s in segs)
        show_pet_bubble(zh, pages, total_ms=total_ms)
        # 危险操作排程中：倒计时弹窗与这一句回复**同刻**亮出来（排在气泡后面，互不相干）
        sync_danger_card()

    def on_speak_started(seq: int, key: str, zh: str):
        if seq and seq != stream_ui["seq"]:
            return
        """这一轮语音要出声了：切说话态、把**第 1 段**文字冒出来。

        这一刻就是「文字与声音同刻出现」的时刻 —— 中文已经吐完（闸门才放行），
        而且 `play_wav` 已经把音频设备跑起来了（开场回调就是它发的），所以这里
        写进去的就是完整文本，不再有「先出字、后出声」的错位。

        ★分次输出（2026-10-08，第十七批 `rev61`）：这里只建**第 1 段**；后面几段由
        `play_wav` 的段边界回调（有音频）或 `_schedule_next_segment`（没有音频）推进。
        """
        # 已经睡下：这条回复是「休息吧」之前发出的，属于迟到 → 不出字、不出声、不执行动作
        if asleep["v"]:
            return
        _start_reply_display(key, zh)
        _run_pending_action()
        # 没有音频在播（静音 / 静音模式）：文字已经出来了，就别再占着「聆听」——
        # 说话态只管桌宠的姿态多久收回，不该挡住用户接着下一条指令。
        # ★分次期间这条会被 `_split_speaking()` **持续否决**（方案 §9.3）。
        if reply_silent["v"]:
            rearm_listening()

    def on_tts_reveal(seq: int, key: str, zh: str):
        """（**非流式回退**路径）声音真正开始了 → 把**第 1 段**文字冒出来。

        与 `on_speak_started` 是同一件事的两条入口（那条来自流水线的开场回调，这里来自
        `play_wav` 的开场回调），**唯一**的区别是后续几段由谁推进：本路径没有音频段边界
        回调 ⇒ `timed=True`（计时器链，方案 §13.1 #3）。其余（切说话态 / 执行待执行动作 /
        没有声音就恢复聆听）与 `on_speak_started` 逐条对齐 —— 两条开场路径不许有第二种行为。

        `seq` 由**主线程按值**传入 ⇒ 上一轮 / 已作废的回调在这里被丢掉（同 `_show_segment`）。
        """
        if seq != stream_ui["seq"] or asleep["v"]:
            return
        _start_reply_display(key, zh, timed=True)
        _run_pending_action()
        if reply_silent["v"]:
            rearm_listening()

    # ---- 分次输出：把「一条回复」按段陆续冒出来（2026-10-08 第十七批 `rev61`）----
    # 三条推进路径，**都汇到 `_show_segment`**（它是唯一真正建气泡的地方）：
    #   ① 有音频：`play_wav` 的段边界回调（`_SplitSegBridge`）—— 与那一段的声音同刻；
    #   ② 无音频（静音 / 静音模式 / 合成失败）：`_schedule_next_segment` 的 QTimer 链；
    #   ③ 兜底 / 非流式回退：同 ②（方案 §13.1 #3：只对界面文字分次）。

    def _start_reply_display(key: str, zh: str, timed=None):
        """把这一轮的**第 1 段**冒出来（**幂等**：兜底先出字、随后语音才就绪时不会建两遍）。

        所有开场路径（正常开场 / 兜底先出字 / 非流式回退）**都走这里** —— 与
        `_enter_speaking_ui` 是「说话界面态唯一入口」同一条思路。

        `timed`：这一段之后用**计时器链**推进（True）/ 交给音频段边界（False）。
        不传就按「这一轮有没有音频」判（`reply_silent`）。
        """
        if split_ui["shown"] > 0:
            return                      # 已经出过字（兜底先跑过了）：一个都不许再建
        # 第一段文字已经要上屏 ⇒ 「首次招呼尚未可见」这段等待期结束。
        greet_ui["awaiting_visible"] = False
        segs = split_ui["segs"] or _split_segments(zh)
        split_ui["segs"] = segs
        split_ui["shown"] = 1
        split_ui["split"] = len(segs) >= 2
        split_ui["timed"] = bool(reply_silent["v"] if timed is None else timed)
        text0 = segs[0] if segs else zh
        stream_ui["key"] = key
        _enter_speaking_ui(text0, pages=segs or None)
        if text0 and not stream_ui["bubble"]:
            win.begin_assistant_message(key, cfg["roles"][key]["name"], text0)
            stream_ui["bubble"] = True
        _finish_stream_message(key, zh)     # 历史只落**一条原文**（`zh` 是完整原文）
        if split_ui["split"] and split_ui["timed"] and len(segs) > 1:
            # 没有音频（或已经放弃同步的兜底路径）⇒ 分次节奏靠计时器；
            # 有音频时由段边界回调推进（见 `_ask_ai` 的 `play`）。
            _schedule_next_segment(stream_ui["seq"])

    def _schedule_next_segment(seq: int):
        """（无音频路径）按估算节奏把**下一段**冒出来。

        `seq` **按值抓下来**：上一轮挂下的定时器不许在下一轮中途醒来（与
        `_reply_text_fallback` 同一条守卫）。间隔见 `split_reply.split_pause_seconds`。
        """
        if seq != stream_ui["seq"] or not split_ui["split"]:
            return
        segs = split_ui["segs"]
        nxt = split_ui["shown"]          # 下一段的下标（已显示段数）
        if nxt >= len(segs):
            _finish_split(seq)
            return
        # ★间隔：**静音模式**下一律 1.0s（`rev62` 用户口径），其余按下一段字数插值 0.3~0.7s。
        pauses = split_pause_schedule(segs, mute=mute_mode_on())
        delay_ms = int(round(pauses[nxt - 1] * 1000)) if pauses else 0
        QTimer.singleShot(delay_ms, lambda: _show_segment(seq, nxt))

    def _show_segment(seq: int, index: int):
        """把第 `index` 段冒出来（**唯一真正建气泡的地方**，幂等：重复 / 乱序一律丢弃）。"""
        if seq != stream_ui["seq"] or not split_ui["split"]:
            return
        if index != split_ui["shown"]:
            return                       # 已经显示过 / 还没轮到它（两条推进路径会撞车）
        segs = split_ui["segs"]
        if index >= len(segs):
            return
        split_ui["shown"] = index + 1
        key = stream_ui["key"] or cfg["current_role"]
        win.add_assistant_segment(key, cfg["roles"][key]["name"], segs[index])
        if split_ui["shown"] < len(segs):
            if split_ui["timed"]:
                _schedule_next_segment(seq)
        else:
            _finish_split(seq)

    def on_split_boundary(seq: int, index: int):
        """（有音频路径）`play_wav` 报「第 `index` 段要开口了」⇒ 把那一段文字冒出来。"""
        _show_segment(seq, index)

    def _finish_split(seq: int):
        """分次走完：解除「持续否决」，让她重新能接指令。

        ★有音频时不在这里恢复聆听 —— 那是 `tts_done`（`back_to_listening`）的活儿。
        """
        if seq != stream_ui["seq"] or not split_ui["split"]:
            return
        split_ui["split"] = False
        if reply_silent["v"]:
            back_to_listening()

    def _flush_split():
        """把**还没显示**的段一次补齐并结束分次（只在「已经没法再等」时调）。

        唯一的调用点是 `back_to_listening`：有音频而声音已经放完 ⇒ 剩下的段必须立刻出来，
        否则分次状态永远走不完（表现为**永久禁听**）。
        """
        if not split_ui["split"]:
            return
        segs = split_ui["segs"]
        key = stream_ui["key"] or cfg["current_role"]
        name = cfg["roles"][key]["name"]
        while split_ui["shown"] < len(segs):
            win.add_assistant_segment(key, name, segs[split_ui["shown"]])
            split_ui["shown"] += 1
        split_ui["split"] = False

    def _abandon_late_audio(seq: int):
        """文字兜底后语音仍未开口 ⇒ 到点放弃本轮语音，别让贴图永久停在说话态。"""
        pipe = pipeline_state.get("pipe")
        if pipe is None:
            return
        if not should_abandon_late_audio(seq, stream_ui["seq"], asleep["v"],
                                         bool(pipe.has_started)):
            return
        LOG.warning("文字兜底后语音仍迟迟未开口（seq=%s）⇒ 放弃本轮语音并恢复待机", seq)
        try:
            pipe.cancel()
        except Exception:  # noqa: BLE001
            LOG.debug("放弃迟到语音时取消流水线异常已忽略", exc_info=True)
        back_to_listening()

    def _reply_text_fallback(seq: int):
        """最后兜底：中文已到、但语音迟迟不就绪（合成线程卡住）时，先把文字显示出来。

        它**放弃了同步**（文字先出、声音后到），所以必须同时切到「说话」界面态 ——
        否则「思考中」提示会与回复文字同时留在屏幕上。

        ★分次（方案 §13.1 #3）：这条路径**只对界面文字分次**（按估算节奏），
        不做音频插静音 / 不做段边界回调。
        """
        if asleep["v"]:
            return      # 已经睡下：迟到的回复不冒字（go_idle 也已让 seq 作废）
        if seq != stream_ui["seq"] or stream_ui["bubble"] or not stream_ui["zh"]:
            return
        LOG.warning("文字兜底触发（seq=%s）：语音迟迟未就绪 ⇒ 先显示文字（本轮放弃同步）", seq)
        key = stream_ui["key"] or cfg["current_role"]
        split_ui["segs"] = _split_segments(stream_ui["zh"])
        # 兜底**已经放弃同步**（文字先出、声音后到）⇒ 后半段直接交给计时器链推进，
        # 不再等那个迟迟不来的音频段边界（真等不到时由 `back_to_listening` 的
        # `_flush_split()` 兜底补齐，不会永久卡在「分次中」）。
        _start_reply_display(key, stream_ui["zh"], timed=True)
        # ★2026-12-17：语音迟迟不就绪（TTS 服务异常 / 冷启动慢）时文字由这条兜底路径先出。
        #   它同样要触发待执行动作 —— 否则「打开文件夹 / 网页 / 软件」只会得到一句回复，
        #   动作永远等不到 `on_speak_started` / `on_tts_ready` 的同步点（用户实测）。
        _run_pending_action()
        if not reply_silent["v"]:
            QTimer.singleShot(REPLY_AUDIO_ABANDON_MS,
                              lambda: _abandon_late_audio(seq))

    def on_reply_done(seq: int, key: str, zh: str, ja: str, api_name: str = ""):
        if seq and seq != stream_ui["seq"]:
            return
        # ★2026-12-22（v0.11.0）：模型误吐的控制标记行不进台词 / 历史（只给控制层读）。
        zh = hands_protocol.strip_marker_lines(zh)
        # 实时看的沉默回复（§5.4）：不显示、不出声、不写历史，直接回待机。
        if stream_ui.get("live_round") and vision.is_silent_reply(zh, ja):
            stream_ui["zh"] = ""
            greet_ui["awaiting_visible"] = False
            thinking_ui["pending"] = False
            win.hide_thinking()
            live["in_flight"] = False
            LOG.info("实时视觉：这一眼没有值得说的（沉默）")
            back_to_listening()
            return
        if _maybe_zoom_retry(key, zh):
            return
        """整段回复已完整：存下完整中文、写 API 历史。**不建气泡** —— 气泡留给
        `on_speak_started`（文字要与声音同刻出现）；这里只备好文字，并挂一道兜底。"""
        # 这一轮若是「唤醒打招呼」：把**实际说出**的话记下来（供下次唤醒避免重复）。
        # ★放在最前面（连下面「API 被切走」那条提前 return 之前）—— 否则标记会一直挂着，
        #   下一条完全不相干的回复会被当成"招呼"记进去，反而让下次唤醒躲错句子。
        if greet_ui["pending"]:
            greet_ui["pending"] = False
            if zh:
                greet_ui["last"] = zh
            else:
                greet_ui["awaiting_visible"] = False
        # 回复回来后若当前 API 已经换人，直接丢弃这条回复（同一时刻只有「当前 API」参与对话）
        if api_name and api_name != current_api_name(cfg, key):
            greet_ui["awaiting_visible"] = False
            thinking_ui["pending"] = False
            win.hide_thinking()
            back_to_listening()
            return
        if not zh:
            greet_ui["awaiting_visible"] = False
            # 只有日语、没有中文 → 界面只显示中文，这条就没得显示（别把日语摆上去）
            win.add_system_message("（本次回复缺少中文版本，已跳过文字显示）")
            # ★2026-12-26（v0.12.2）：休眠回复没拿到中文也要收尾睡下，别卡在「不接指令」。
            if sleep_pending["v"]:
                _finish_sleep_pending()
            return
        stream_ui["zh"] = zh
        stream_ui["key"] = key
        # 历史存完整双语格式（含间隔符），保持格式一致性，避免 AI 后续模仿纯中文导致日语缺失
        history_content = f"日语：{ja}|||中文：{zh}" if ja else zh
        ai_history.setdefault(key, []).append({"role": "assistant", "content": history_content})
        if len(ai_history[key]) > 6:
            del ai_history[key][:-6]
        # ---- 记忆结算（2026-12-16）：强 / 弱命中、出界检测与熔断、记一轮待抽取对话 ----
        try:
            _mem_name = str((cfg.get("roles") or {}).get(key, {}).get("name") or key)
            # 手（2026-12-18，方案 §9）：本轮帮忙操作电脑的记录随对话交给记忆整理。
            memory_manager.finish_reply(key, _mem_name, zh,
                                        record=_hands_on_answer_done())
        except Exception:  # noqa: BLE001
            LOG.warning("回复后结算记忆失败（不影响已显示的回复）", exc_info=True)
        _notice_no_voice(key, zh, ja)
        # 中文已到、就差语音 → 过了这段时间还没开场就先把文字显示出来（最后兜底）。
        # **窗口按「实际要合成的文本」自适应**（见 `reply_text_fallback_ms` 的标定）：固定 20s 会把
        # 「正常但慢」的长回复误判成卡死，反而制造出「先出字、后出声」。
        # **必须把本轮 seq 按值抓下来**：若让 lambda 到点时才读 stream_ui["seq"]，上一轮
        # 挂下、还没到点的定时器会在**下一轮中途**醒来，读到的已是下一轮的 seq → 守卫
        # 形同虚设，会把下一轮的文字提前捅出来（实测：第 2 轮文字比声音早 ~16.6s 出现）。
        seq_now = stream_ui["seq"]
        # ★★窗口按**实际要合成的文本**算（2026-10-08 第十九批 `rev63`，真机 bug）：
        #   本轮没有日语时（模型违规）`lang` 会被翻成 `"zh"`、改送**中文**去合成 ——
        #   此时拿空的 `ja` 去算窗口只会得到「5s 常量」那一档，而中文合成实测要 **12.3s**
        #   （29 字，本机 9880 服务实测）⇒ 窗口先到 → 主动放弃同步 → **文字比声音早 7s**。
        #   中文兜底与日语共用同一台服务、耗时同一量级 ⇒ 窗口取「非空的那个」。
        QTimer.singleShot(reply_text_fallback_ms(ja or zh),
                          lambda: _reply_text_fallback(seq_now))

    def _recent_persona_line(key: str) -> str:
        """取该角色最近一条已显示的中文回复（用于提醒模型换一种说法）。"""
        for item in reversed(ai_history.get(key) or ()):
            if str(item.get("role") or "") != "assistant":
                continue
            content = str(item.get("content") or "")
            marker = "中文："
            if marker in content:
                line = content.split(marker, 1)[1].split("|||")[0].strip()
                if line:
                    return line[:60]
        return ""

    def _begin_thinking(key: str) -> None:
        """进入「思考中」界面态（有 API 的台词生成比固定台词慢，不能让她看起来卡住）。"""
        pet.set_state(State.THINKING.value)
        win.set_status(State.THINKING)
        name = str((cfg.get("roles", {}).get(key) or {}).get("name") or "")
        thinking_ui["pending"] = True
        QTimer.singleShot(1500, lambda: _show_thinking_delayed(name))

    # ===================== 视觉（2026-12-17，第三版视觉方案） =====================
    def _vision_on() -> bool:
        return bool((cfg.get("general") or {}).get("vision_enabled") is True)

    def _vision_live_on() -> bool:
        return bool((cfg.get("general") or {}).get("vision_live_enabled") is True)

    def _vision_rate() -> str:
        rate = str((cfg.get("general") or {}).get("vision_live_rate") or "normal")
        return rate if rate in vision.VISION_LIVE_RATES else "normal"

    def _vision_interval() -> float:
        return float(vision.VISION_LIVE_INTERVALS.get(_vision_rate(), 15.0))

    def _vision_api_for(key: str):
        return vision_api(cfg, key)

    def _vision_ready(key: str) -> bool:
        return bool(_vision_on() and _vision_api_for(key) is not None and not asleep["v"])

    def _role_name(key: str) -> str:
        return str((cfg.get("roles", {}).get(key) or {}).get("name") or key)

    def _vision_notice(text: str) -> None:
        """视觉专用的聊天区灰字留痕（每次发送都要写明接收方 / 帧数）。"""
        try:
            win.add_vision_notice(str(text))
        except Exception:  # noqa: BLE001
            LOG.debug("视觉灰字留痕失败已忽略", exc_info=True)

    # 实时看的运行状态（只在主线程读写；工作线程只通过信号传 int / str）
    live = {
        "timer": QTimer(),
        "active": False,
        "collector": vision.LiveCollector(),
        "pending": None,
        "last_send": 0.0,
        "last_done": 0.0,
        "sent": 0,
        "unanswered": 0,
        "last_interaction": time.monotonic(),
        "started_at": 0.0,
        "black_since": None,
        "in_flight": False,
    }
    live["timer"].setInterval(vision.LIVE_TICK_MS)

    def _note_user_interaction() -> None:
        """「互动」= 对她说话 / 点击桌宠 / 在聊天区输入（视觉方案 §5.5）。

        每次都把自动停止的「连续 8 次没有回应」清零，并刷新「10 分钟没有互动」的起点。
        """
        live["last_interaction"] = time.monotonic()
        live["unanswered"] = 0

    def _vision_refuse(key: str, notice: str, reply: tuple[str, str]) -> None:
        """按需看检查不通过：一条灰字 + 一条角色固定台词（不截图、不联网）。"""
        _vision_notice(notice)
        try:
            _ask_ai(key, "", add_user_to_history=False, canned=reply)
        except Exception:  # noqa: BLE001
            LOG.debug("视觉拒绝台词失败已忽略", exc_info=True)

    def _capture_look_image(zoom: bool = False):
        """在主线程截屏（不隐藏桌宠）→ 编码成 data URL；全黑 / 失败返回 None。

        缩放与编码在这里同步完成（数据只在内存；不落盘、不进日志正文）。
        """
        t0 = time.monotonic()
        try:
            img = vision.grab_screen()
        except Exception:  # noqa: BLE001
            LOG.exception("视觉截图失败")
            img = None
        if img is None:
            return None
        if vision.is_black(img):
            return None
        w, h = img.size
        tokens = vision.VISION_ZOOM_MAX_TOKENS if zoom else vision.VISION_LOOK_MAX_TOKENS
        max_side = vision.VISION_ZOOM_MAX_SIDE if zoom else vision.VISION_CANVAS_MAX_SIDE
        try:
            url = vision.encode_image(img, tokens, max_side=max_side)
        except Exception:  # noqa: BLE001
            LOG.exception("视觉截图编码失败")
            return None
        # ★手部操作（2026-12-18 二改）：记下「模型看到的那张画面」的坐标信息 ——
        #   画布尺寸（模型按它给 x y）+ 这块屏的物理矩形（程序据此换算成真实鼠标坐标）。
        #   只记数字；原图 / 缩略图不保留（与视觉「不发截图、不保存图片」一致）。
        try:
            cw, ch = vision.canvas_for(w, h, tokens, max_side=max_side)
        except Exception:  # noqa: BLE001
            cw, ch = w, h
        try:
            rect = hands_mouse.screen_rect_at_cursor()
        except Exception:  # noqa: BLE001
            rect = None
        if not rect or int(rect[2]) <= 0 or int(rect[3]) <= 0:
            rect = (0, 0, int(w), int(h))
        hands_screen_view.update(
            valid=False, seq=-1, canvas_w=int(cw), canvas_h=int(ch),
            orig_w=int(w), orig_h=int(h), left=int(rect[0]), top=int(rect[1]),
            width=int(rect[2]), height=int(rect[3]),
        )
        vision.log_metrics(LOG, url, w, h, time.monotonic() - t0,
                           "视觉截图（放大）" if zoom else "视觉截图")
        return url

    def _perform_explicit_look(key: str, text: str, req, zoom: bool = False) -> None:
        """明说要看屏幕的分支（§4.2）：先检查，再截图，最后把图片随本轮用户消息发给模型。"""
        if asleep["v"]:
            _vision_refuse(key, vision.VISION_ASLEEP_NOTICE, vision.LOOK_ASLEEP_REPLY)
            return
        if not _vision_on():
            _vision_refuse(key, vision.VISION_OFF_NOTICE, vision.LOOK_DENIED_REPLY)
            return
        api = _vision_api_for(key)
        if api is None:
            cur = get_current_api(cfg, key) or {}
            _vision_refuse(key, vision.VISION_API_NOTICE.format(
                name=str(cur.get("name") or "当前")), vision.LOOK_DENIED_REPLY)
            return
        url = _capture_look_image(bool(zoom))
        if not url:
            _vision_refuse(key, vision.VISION_BLACK_NOTICE, vision.LOOK_BLACK_REPLY)
            return
        _vision_notice(vision.look_send_notice(str(api.get("name") or "")))
        # 「剩下的部分作为具体问题交给模型」：有具体问题时用户消息用它，否则用原话。
        ask_text = (req.question or text) if req is not None else vision.ZOOM_REQUEST_HINT
        # ★2026-12-18 二改：与手部操作配合 —— 画面说明里写明画布尺寸，模型可以输出
        #   【操作】点击坐标 x y 让她点图上这个位置（同样不经过 TTS / 不进历史）。
        _ask_ai(key, ask_text, add_user_to_history=True,
                images=[url], look_enabled=False, memory_text=text,
                hands_continue=bool(_hands_on()), hands_context=_hands_screen_context())
        _hands_mark_screen_sent()

    def on_look_request(seq: int, key: str) -> None:
        """模型回复一开始就是「【看屏幕】」→ 主线程截图，再用同一句话 + 画面重发一次（§4.3）。

        每轮最多自动看一次：第二次请求 `look_enabled=False`（不再带那段提示，不会循环）。
        用户消息不重复：`add_user_to_history=False`，直接沿用上一轮写进历史的用户消息。
        """
        if seq != stream_ui["seq"]:
            return
        if not _vision_ready(key):
            thinking_ui["pending"] = False
            win.hide_thinking()
            back_to_listening()
            return
        api = _vision_api_for(key)
        url = _capture_look_image(False)
        if not url:
            _vision_notice(vision.VISION_BLACK_NOTICE)
            thinking_ui["pending"] = False
            win.hide_thinking()
            back_to_listening()
            return
        _vision_notice(vision.auto_look_notice(_role_name(key), str(api.get("name") or "")))
        text = str(stream_ui.get("user_text") or "")
        _ask_ai(key, text, add_user_to_history=False, images=[url],
                look_enabled=False, vision_continue=True,
                hands_continue=bool(_hands_on()), hands_context=_hands_screen_context())
        _hands_mark_screen_sent()

    def _live_restore_toast() -> None:
        """实时看停止后：提示消失、恢复「待机中」（睡着时保持「休眠中」）。"""
        if not asleep["v"] and not round_busy["v"]:
            apply_listening_ui()
        elif asleep["v"]:
            win.set_status(State.IDLE)

    def _live_start() -> None:
        now = time.monotonic()
        live["active"] = True
        live["collector"].reset()
        live["pending"] = None
        live["last_send"] = 0.0
        live["last_done"] = now - 10.0
        live["sent"] = 0
        live["unanswered"] = 0
        live["last_interaction"] = now
        live["started_at"] = now
        live["black_since"] = None
        live["in_flight"] = False
        live["timer"].start()
        win.set_vision_live_status(True)
        if not asleep["v"] and not round_busy["v"] and not split_ui["split"]:
            pet.set_state_toast("正在看屏幕", dots=True)
        LOG.info("实时视觉开始：频率=%s（间隔 %.0fs）", _vision_rate(), _vision_interval())

    def _live_stop(*, notice: str | None = None) -> None:
        """停止实时采集（§5.1 / §5.6 / §5.7）：停表、清帧、作废在途结果、恢复状态提示。"""
        was_active = live["active"]
        try:
            live["timer"].stop()
        except Exception:  # noqa: BLE001
            pass
        live["active"] = False
        win.set_vision_live_status(False)
        live["collector"].reset()
        live["pending"] = None
        live["black_since"] = None
        live["in_flight"] = False
        live_round = bool(stream_ui.get("live_round"))
        # ★关闭时把本轮序号加一：之后从工作线程回来的结果带着旧序号，会被现有 seq 检查挡掉
        if was_active or live_round:
            stream_ui["seq"] += 1
        if live_round:
            ev = reply_state.get("abort")
            if ev is not None:
                ev.set()
            pipe = pipeline_state.get("pipe")
            if pipe is not None:
                try:
                    pipe.cancel()
                except Exception:  # noqa: BLE001
                    pass
            thinking_ui["pending"] = False
            win.hide_thinking()
            _reset_split()
            bubble_ui["active"] = False
            bubble_ui["shown"] = False
            pet.hide_bubble()
            round_busy["v"] = False
        if notice:
            _vision_notice(notice)
        if was_active or live_round:
            _live_restore_toast()
        LOG.info("实时视觉停止")

    def _live_stop_auto(reason: str) -> None:
        """自动停止（§5.5）：开关回到关闭并落盘，**需要重新打开**才会继续。"""
        general = cfg.setdefault("general", {})
        general["vision_live_enabled"] = False
        try:
            save_config(cfg)
        except Exception:  # noqa: BLE001
            LOG.exception("保存实时视觉自动停止状态失败")
        try:
            win.sync_setting("vision_live_enabled", False)
        except Exception:  # noqa: BLE001
            LOG.debug("同步实时视觉开关失败已忽略", exc_info=True)
        LOG.info("实时视觉自动停止：%s", reason)
        _live_stop(notice=vision.live_stopped_notice(reason))

    def on_vision_enabled_changed(on: bool) -> None:
        """设置页改了「视觉」：关掉时「实时视觉」同时关闭并立刻停采集定时器。"""
        if on:
            return
        general = cfg.setdefault("general", {})
        was_live = bool(live["active"] or general.get("vision_live_enabled"))
        general["vision_live_enabled"] = False
        try:
            save_config(cfg)
        except Exception:  # noqa: BLE001
            LOG.exception("保存视觉关闭状态失败")
        try:
            win.sync_setting("vision_live_enabled", False)
        except Exception:  # noqa: BLE001
            LOG.debug("同步实时视觉开关失败已忽略", exc_info=True)
        _live_stop(notice=("视觉已关闭，实时视觉已停止。需要时请重新打开"
                           if was_live else None))

    def on_vision_live_changed(on: bool) -> None:
        """设置页打开 / 关闭「实时视觉」。开关状态已由设置页写进 cfg。"""
        if on:
            if not live["active"]:
                _live_start()
            else:
                if not asleep["v"] and not round_busy["v"]:
                    pet.set_state_toast("正在看屏幕", dots=True)
            return
        _live_stop(notice=None)

    def on_vision_rate_changed(value: str) -> None:
        LOG.info("实时视觉频率改为 %s（%s）", value, _vision_rate())

    def _live_tick() -> None:
        """实时看的 500ms 主线程定时器（§5.2 / §5.3 / §5.5）。"""
        if not live["active"]:
            return
        now = time.monotonic()
        # 实时看期间保持醒着（等价于把 1 分钟唤醒超时续上）：否则看一会儿视频她就自动休眠了。
        # 打字输入期间不续时（v0.13.0）：打字态由 `_on_wake_timeout` 自己挡住超时。
        if (awake["v"] and not asleep["v"] and listening["active"]
                and not round_busy["v"] and not split_ui["split"]
                and not text_mode["v"]):
            wake_timer.start(WAKE_TIMEOUT_MS)
        if not _vision_on() or not _vision_live_on():
            return
        key = str(cfg.get("current_role") or "alice")
        api = _vision_api_for(key)
        black_sec = (now - live["black_since"]) if live["black_since"] is not None else 0.0
        reason = vision.auto_stop_reason(
            unanswered=live["unanswered"],
            idle_seconds=now - live["last_interaction"],
            elapsed_seconds=now - live["started_at"],
            black_seconds=black_sec,
        )
        if reason:
            _live_stop_auto(reason)
            return
        if not vision.can_sample_live(_vision_on(), _vision_live_on(), api is not None):
            return
        try:
            frame = vision.grab_frame()
        except Exception:  # noqa: BLE001
            LOG.exception("实时视觉抓屏失败")
            frame = None
        if frame is None:
            return
        if vision.is_black(frame):
            if live["black_since"] is None:
                live["black_since"] = now
            return
        live["black_since"] = None
        try:
            done = live["collector"].push(frame, now)
        except Exception:  # noqa: BLE001
            LOG.exception("实时视觉留帧失败")
            done = None
        if done is not None:
            live["pending"] = done
        if live["pending"] is None:
            return
        busy = bool(round_busy["v"] or split_ui["split"] or bubble_ui["active"]
                    or listen_ui_pending["v"] or live["in_flight"])
        if not vision.live_should_speak(
                asleep=asleep["v"], busy=busy,
                last_done_age=now - live["last_done"],
                last_sent_age=now - live["last_send"],
                interval=_vision_interval()):
            return
        pending = live["pending"]
        live["pending"] = None
        seconds = int(pending.get("seconds") or 1)
        count = int(pending.get("frames") or 1)
        try:
            url = vision.encode_live_collage(pending["image"])
        except Exception:  # noqa: BLE001
            LOG.exception("实时视觉拼图编码失败")
            return
        live["sent"] += 1
        live["last_send"] = now
        live["unanswered"] += 1
        live["in_flight"] = True
        _vision_notice(vision.live_send_notice(seconds, count, live["sent"]))
        vision.log_metrics(LOG, url, 714, 476, 0.0, "实时视觉拼图")
        _ask_ai(key, vision.live_prompt(seconds, count), add_user_to_history=False,
                images=[url], look_enabled=False, live_round=True)

    def _voice_live_reply(key: str, reply: tuple[str, str], notice: str | None = None) -> None:
        if notice:
            _vision_notice(notice)
        try:
            _ask_ai(key, "", add_user_to_history=False, canned=reply)
        except Exception:  # noqa: BLE001
            LOG.debug("实时视觉语音回执失败已忽略", exc_info=True)

    def _voice_live_off(text: str, add_user_message: bool = True) -> None:
        """「别看了 / 停止看」：任何情况下都有效（§5.8）—— 立刻停止并关掉开关状态。"""
        key = str(cfg.get("current_role") or "alice")
        if add_user_message and not asleep["v"]:
            try:
                win.add_user_message(text)
            except Exception:  # noqa: BLE001
                LOG.debug("记录停止实时视觉的用户消息失败已忽略", exc_info=True)
        was_active = bool(live["active"])
        general = cfg.setdefault("general", {})
        if was_active or general.get("vision_live_enabled"):
            general["vision_live_enabled"] = False
            try:
                save_config(cfg)
            except Exception:  # noqa: BLE001
                LOG.exception("保存实时视觉停止状态失败")
            try:
                win.sync_setting("vision_live_enabled", False)
            except Exception:  # noqa: BLE001
                LOG.debug("同步实时视觉开关失败已忽略", exc_info=True)
        if was_active:
            _live_stop(notice=vision.LIVE_STOPPED_BY_USER_NOTICE)
        else:
            _live_stop(notice=vision.LIVE_NOT_RUNNING_NOTICE)
        if not asleep["v"]:
            _note_user_interaction()
            _voice_live_reply(key, vision.LIVE_STOP_REPLY if was_active
                              else vision.LIVE_NOT_RUNNING_REPLY)

    def _voice_live_on(text: str, add_user_message: bool = True) -> None:
        """「开始实时看 / 一直看着」：开关打开着时开始；关着时提示去设置里打开（§5.8）。"""
        key = str(cfg.get("current_role") or "alice")
        if add_user_message:
            try:
                win.add_user_message(text)
            except Exception:  # noqa: BLE001
                pass
        _note_user_interaction()
        if live["active"]:
            _voice_live_reply(key, vision.LIVE_START_REPLY, vision.LIVE_ALREADY_RUNNING_NOTICE)
            return
        if not _vision_on() or not _vision_live_on():
            _voice_live_reply(key, vision.LIVE_SWITCH_OFF_REPLY, vision.LIVE_SWITCH_OFF_NOTICE)
            return
        _live_start()
        api = _vision_api_for(key)
        notice = None
        if api is None:
            cur = get_current_api(cfg, key) or {}
            notice = vision.VISION_API_NOTICE.format(name=str(cur.get("name") or "当前"))
        _voice_live_reply(key, vision.LIVE_START_REPLY, notice)

    live["timer"].timeout.connect(_live_tick)

    # 模型要求看屏幕的跨线程信号：只传 (int, str) → 主线程截图（QScreen 只能主线程用）
    look_bridge = _LookRequestBridge()
    look_bridge.look.connect(on_look_request)
    # 设置页 / 桌宠的视觉相关回调
    win.set_vision_enabled_cb(on_vision_enabled_changed)
    win.set_vision_live_cb(on_vision_live_changed)
    win.set_vision_rate_cb(on_vision_rate_changed)
    win.set_user_interaction_cb(_note_user_interaction)
    pet.set_on_click(_note_user_interaction)

    # ===================== 手（2026-12-18，手部操作方案第二版） =====================
    # ★用户口径（覆盖方案里的「确认卡」部分）：**所有操作都不需要确认卡** ——
    #   没有「首次开启确认卡」、没有危险级确认卡（危险级并入直接执行）。
    #   仍然保留：开关默认关 / 单任务步数上限 / 连续两步没做成即停 / 「住手」/
    #   关掉开关立刻作废在途结果 / 禁止级（密码框、关机类控件、手不碰的窗口）。
    hands_task = HandsTask(hands_safety.max_steps(cfg))
    hands_task.round_seq = -1
    hands_actor = HandsActor()
    # ★2026-12-18 二改（与视觉配合）：最近一次屏幕截图的坐标信息（全是数字）。
    #   `valid + seq == 当前 stream_ui["seq"]` ⇒ 模型刚看过这张画面，可以发【操作】点击坐标 x y。
    #   一张画面只用一次（点完 / 重新看屏幕 / 新一轮 / 睡下 / 关开关都作废）。
    hands_screen_view = {"valid": False, "seq": -1, "canvas_w": 0, "canvas_h": 0,
                         "orig_w": 0, "orig_h": 0, "left": 0, "top": 0,
                         "width": 0, "height": 0}

    def _hands_screen_context():
        """截图请求里附带的坐标说明（system，当轮）；手关着 ⇒ None（视觉一字不变）。"""
        v = hands_screen_view
        if not hands_safety.hands_enabled(cfg) or int(v.get("canvas_w") or 0) <= 0:
            return None
        return hands_protocol.screen_context(int(v["canvas_w"]), int(v["canvas_h"]))

    def _hands_mark_screen_sent() -> None:
        """刚把屏幕画面作为请求发给模型 ⇒ 这张画面在这一轮里可用于「点击坐标」。

        同时把之前的窗口控件清单编号作废（看过画面之后，「紧跟的那一轮清单」已经不是它了）。
        """
        if not hands_safety.hands_enabled(cfg) or asleep["v"] or not round_busy["v"]:
            return
        hands_screen_view["valid"] = True
        hands_screen_view["seq"] = int(stream_ui["seq"])
        hands_task.invalidate()

    def _hands_invalidate_screen() -> None:
        hands_screen_view["valid"] = False

    def _hands_on() -> bool:
        return hands_safety.hands_enabled(cfg)

    def _hands_notice(text: str) -> None:
        """手部操作的聊天区灰字（新入口 `add_hands_notice`，不恢复已下线的系统灰字）。"""
        try:
            win.add_hands_notice(str(text))
        except Exception:  # noqa: BLE001
            LOG.debug("手部操作灰字留痕失败已忽略", exc_info=True)

    def _hands_protected() -> list:
        """当前生效的「手不碰的窗口」名单（唯一真值 = tools.get_permissions()）。"""
        try:
            from .tools import get_permissions
            return list(get_permissions().get("protected_windows") or [])
        except Exception:  # noqa: BLE001
            return list(hands_safety.DEFAULT_PROTECTED_WINDOWS)

    def _hands_toast() -> None:
        """操作期间桌宠常驻提示「正在操作窗口」（位置与样式同「正在看屏幕」）。"""
        if not asleep["v"] and hands_task.active:
            pet.set_state_toast("正在操作窗口", dots=True)

    def _hands_round_ok(payload) -> bool:
        """工作线程回来的结果是否仍属于**此刻这一轮**（插话 / 新一轮 / 关开关后一律作废）。"""
        try:
            return (int(payload.get("token")) == int(hands_task.token)
                    and int(payload.get("gen")) == int(hands_task.gen)
                    and bool(hands_task.busy)
                    and int(getattr(hands_task, "round_seq", -1)) == int(stream_ui["seq"]))
        except (TypeError, ValueError):
            return False

    def _hands_emit(payload) -> None:
        """把结果（只含 int / str / 扁平 dict）用一段 JSON 文字发回主线程。"""
        try:
            hands_bridge.done.emit(json.dumps(payload, ensure_ascii=False))
        except Exception:  # noqa: BLE001
            LOG.debug("手部结果信号发送失败已忽略", exc_info=True)

    def _hands_spawn_look(token: int, gen: int, key: str, title: str) -> None:
        """工作线程：按标题找窗口 + 读控件清单（一次 0.1~1 秒，绝不占主线程）。"""
        def work():
            try:
                outcome = hands_actor.look(int(token), str(key), int(gen), str(title),
                                           _hands_protected())
                payload = {"kind": "look", **vars(outcome)}
            except Exception:  # noqa: BLE001
                LOG.exception("读取窗口控件清单异常")
                payload = {"kind": "look", "token": int(token), "gen": int(gen),
                           "key": str(key), "status": "error", "title": str(title),
                           "notice": hands_protocol.error_notice(str(title)),
                           "context": hands_protocol.final_context(
                               f"读取「{title}」的控件清单时出了错。",
                               extra="请用平常的语气跟老师道歉，说明这次读不到窗口里的内容。"),
                           "count": 0}
            _hands_emit(payload)

        hands_task.busy = True
        threading.Thread(target=work, daemon=True, name="hands-look").start()

    def _hands_spawn_act(op, key: str, gen: int) -> None:
        """工作线程：执行一个动作（真实鼠标点击 / SetValue / 关闭窗口）+ 四样对照。"""
        def work():
            try:
                outcome = hands_actor.act(int(hands_task.token), str(key), int(gen), op,
                                          _hands_protected())
                payload = {"kind": "act", **vars(outcome)}
            except Exception:  # noqa: BLE001
                LOG.exception("执行手部操作异常")
                payload = {"kind": "act", "token": int(hands_task.token), "gen": int(gen),
                           "new_gen": int(gen), "key": str(key), "code": "error",
                           "notice": "操作时出了错，没有做成", "context":
                           hands_protocol.final_context(
                               "操作时出了错，没有做成。",
                               extra="请用平常的语气跟老师说明这次没有做成。"),
                           "title": "", "record": None, "result": "failed",
                           "counted": False, "terminal": True, "stop_reason": "",
                           "has_snapshot": False, "stop_step": 0}
            _hands_emit(payload)

        threading.Thread(target=work, daemon=True, name="hands-act").start()

    def _hands_spawn_point(key: str, gen: int, view: dict, op) -> None:
        """工作线程：点击屏幕坐标（画布像素 → 物理像素；受保护窗口不点 / 等你停手 / 真实鼠标点）。"""
        token = int(hands_task.token)
        safe_view = {k: int(view.get(k) or 0) for k in
                     ("left", "top", "width", "height", "canvas_w", "canvas_h")}
        px, py = int(op.x), int(op.y)

        def work():
            try:
                outcome = hands_actor.click_point(token, str(key), int(gen), safe_view,
                                                  px, py, _hands_protected())
                payload = {"kind": "act", **vars(outcome)}
            except Exception:  # noqa: BLE001
                LOG.exception("点击屏幕坐标异常")
                payload = {"kind": "act", "token": token, "gen": int(gen), "new_gen": int(gen),
                           "key": str(key), "code": "error", "notice": "操作时出了错，没有做成",
                           "context": hands_protocol.final_context(
                               "操作时出了错，没有做成。",
                               extra="请用平常的语气跟老师说明这次没有做成。"),
                           "title": "屏幕", "record": None, "result": "failed",
                           "counted": False, "terminal": True, "stop_reason": "",
                           "has_snapshot": False, "stop_step": 0}
            _hands_emit(payload)

        threading.Thread(target=work, daemon=True, name="hands-point").start()

    def _hands_saved_url_ok(key: str, name: str, safe: str, user_text: str, *, source: str) -> None:
        """网址账本落盘 + 灰字 + 让模型按人设确认（2026-12-19 六改）。"""
        try:
            entry = url_memory.remember(name, safe, source=source)
        except Exception:  # noqa: BLE001
            LOG.exception("记住网址写入失败")
            _hands_notice("这个网址没记住：写入失败")
            _ask_ai(key, user_text, add_user_to_history=False,
                    hands_context=hands_protocol.url_bad_context("写入失败"), keep_memory=True)
            return
        LOG.info("记住网址：「%s」→ %s（来源 %s）", entry["name"], entry["url"], source)
        _hands_notice(hands_protocol.url_saved_notice(entry["name"], entry["url"]))
        _ask_ai(key, user_text, add_user_to_history=False,
                hands_context=hands_protocol.url_saved_context(entry["name"], entry["url"]),
                keep_memory=True)

    def _hands_saved_url_failed(key: str, user_text: str, why: str) -> None:
        _hands_notice("这个网址没记住：" + why)
        _ask_ai(key, user_text, add_user_to_history=False,
                hands_context=hands_protocol.url_bad_context(why), keep_memory=True)

    def _hands_save_url_request(key: str, arg: str, seq: int) -> None:
        """【记住网址】称呼 [| 网址] —— 2026-12-19 五改；六改：没带网址时从浏览器地址栏读。

        ★真机日志 21:45：模型写的是 `【记住网址】QIQI直播间 | 当前网页的网址`（占位文字，不是网址）
        ⇒ 严格解析失败 → 整行被当普通文字显示、账本里一条都没有 → 之后「打开QIQI直播间」当然打不开。
        现在：宽松解析只取称呼；没有真网址就起工作线程调 `HandsActor.browser_url()`（UIA 读 Edge/Chrome
        地址栏 Edit 的 value）拿**真实网址** → 回报主线程 `on_hands_saved_url` → 落盘 / 失败如实说。
        """
        from .web_guard import normalize_web_url
        parsed = hands_protocol.parse_save_url_lenient(arg)
        if not parsed:
            return
        name, raw_url = parsed
        user_text = str(stream_ui.get("user_text") or "")
        safe = normalize_web_url(raw_url) if raw_url else None
        if safe:
            _hands_saved_url_ok(key, name, safe, user_text, source="chat")
            return
        _hands_notice("正在读当前浏览器地址栏的网址…")
        LOG.info("记住网址：模型没给真实网址（称呼=%r）⇒ 读当前浏览器地址栏", str(name)[:30])

        def work():
            url = ""
            try:
                url = str(hands_actor.browser_url() or "")
            except Exception:  # noqa: BLE001
                LOG.exception("读浏览器地址栏异常")
            payload = {"kind": "save_url", "key": str(key), "name": str(name),
                       "url": url, "seq": int(seq)}
            try:
                hands_bridge.done.emit(json.dumps(payload, ensure_ascii=False))
            except Exception:  # noqa: BLE001
                LOG.debug("记住网址信号发送失败已忽略", exc_info=True)

        threading.Thread(target=work, daemon=True, name="hands-url").start()

    def on_hands_saved_url(payload) -> None:
        """工作线程读完浏览器地址栏回来了（主线程，★2026-12-19 六改）。"""
        try:
            if int(payload.get("seq") or -1) != int(stream_ui["seq"]):
                return
        except (TypeError, ValueError):
            return
        key = str(payload.get("key") or "")
        name = str(payload.get("name") or "")
        url = str(payload.get("url") or "")
        user_text = str(stream_ui.get("user_text") or "")
        from .web_guard import normalize_web_url
        safe = normalize_web_url(url) if url else None
        if safe:
            _hands_saved_url_ok(key, name, safe, user_text, source="address_bar")
        else:
            _hands_saved_url_failed(
                key, user_text,
                "没有读到当前浏览器地址栏的网址（浏览器可能没开，或这个浏览器读不到）")

    def _remember_learned_memory(key: str, sentence: str) -> None:
        """★2026-12-26（v0.12.1）：学习 / 改记成功后同步写一条规范记忆（不靠模型抽取）。"""
        text = str(sentence or "").strip()
        if not text:
            return
        try:
            _role_name = str((cfg.get("roles") or {}).get(key, {}).get("name") or key)
            memory_manager.remember_instruction(key, _role_name, text)
        except Exception:  # noqa: BLE001
            LOG.debug("学习结果同步写入记忆失败已忽略", exc_info=True)

    def _strip_learn_wake(text: str) -> str:
        """★2026-12-26（v0.12.1 自查）：剥掉句首唤醒词（「爱丽丝，……」）及其后标点。

        唤醒 + 指令同句时 `on_text` 把**带唤醒词的原句**交给 `on_command`（其它匹配器
        都经 `normalize(text, wake_words)` 去词）；教学 / 遗忘解析是句首锚定的，不剥就漏。
        """
        s = str(text or "").strip()
        words = sorted((str(w) for w in danger_wake_words if str(w).strip()),
                       key=len, reverse=True)
        for w in words:
            if s.startswith(w):
                s = s[len(w):].lstrip("，,。.!！?？、;；:： \t\u3000")
                break
        return s

    def _try_teach_from_text(key: str, text: str, *, add_user_message: bool = True) -> bool:
        """★2026-12-26（v0.12.1）：教学 / 纠正句的代码侧确定性兜底。

        模型没按提示输出 `【记住指令】`（或只口头答应了）时，只要原句是封闭教学句式、
        能确定解析出「说法 → 白名单目标」，就直接落账本（覆盖旧定义并留底）并写记忆。
        解析拿不准返回 False，交回模型标记路径 / 原对话，不猜。
        """
        clean = _strip_learn_wake(text)
        if not learned_commands.is_teaching_text(clean, key):
            return False
        parsed = learned_commands.parse_teaching_text(clean, key)
        if parsed is None:
            return False
        alias, target = parsed
        overwrote_old = ""
        try:
            try:
                entry = learned_commands.remember(alias, target, role_key=key, source="chat")
            except learned_commands.ConflictError as _conflict:
                _old_t = (_conflict.existing or {}).get("target") or {}
                overwrote_old = learned_commands.target_label(_old_t)
                entry = learned_commands.remember(
                    alias, target, role_key=key, source="chat", overwrite=True)
                del _conflict
        except Exception as exc:  # noqa: BLE001
            LOG.warning("对话学习（本地解析）保存失败：%r → %r（%s）", alias, target, exc)
            return False
        entry_alias = str(entry.get("alias") or alias)
        entry_target = entry.get("target") or target
        label = learned_commands.target_label(entry_target)
        LOG.info("对话学习（本地解析）：口令「%s」→ %s%s", entry_alias,
                 learned_commands.target_id(entry_target),
                 "（覆盖旧定义）" if overwrote_old else "")
        _remember_learned_memory(
            key, learned_commands.memory_sentence(entry_alias, entry_target))
        if add_user_message and not asleep["v"]:
            try:
                win.add_user_message(text)
            except Exception:  # noqa: BLE001
                LOG.debug("记录教学用户消息失败已忽略", exc_info=True)
        if overwrote_old:
            _announce_setting(
                f"已改记：以后说「{entry_alias}」就能{label}（原来记成「{overwrote_old}」）",
                system_text="")
        else:
            _announce_setting(f"已记住：以后说「{entry_alias}」就能{label}", system_text="")
        return True

    def _try_forget_from_text(key: str, text: str, *, add_user_message: bool = True) -> bool:
        """★2026-12-26（v0.12.1）：会话语义删除 —— 「忘掉口令 X / 把这个功能删掉」。

        只有当前角色确实存在该口令 / 功能才动作（停用保留条目，可恢复）；否则不改任何东西。
        """
        parsed = learned_commands.parse_forget_text(_strip_learn_wake(text))
        if parsed is None:
            return False
        kind, name = parsed
        if kind == "alias":
            if learned_commands.disable(name, role_key=key):
                if add_user_message and not asleep["v"]:
                    try:
                        win.add_user_message(text)
                    except Exception:  # noqa: BLE001
                        pass
                LOG.info("对话遗忘：口令「%s」已停用", name)
                _announce_setting(f"已忘掉口令「{name}」", system_text="")
                return True
        feat = learned_features.find_feature(name)
        if feat is None:
            return False
        learned_features.set_feature_enabled(str(feat.get("feature_id") or ""), False)
        if add_user_message and not asleep["v"]:
            try:
                win.add_user_message(text)
            except Exception:  # noqa: BLE001
                pass
        LOG.info("对话遗忘：功能「%s」已停用（feature_id=%s）",
                 feat.get("name"), feat.get("feature_id"))
        _announce_setting(f"已忘掉功能「{feat.get('name') or name}」", system_text="")
        return True

    def _hands_learn_command_invalid(key: str, arg: str, seq: int) -> None:
        """非法 `【记住指令】` 标记（2026-12-21 方案 §3.5.2）：不能当台词念，走「没记住」。"""
        LOG.info("记住指令：标记不合法 %r", str(arg or "")[:80])
        user_text = str(stream_ui.get("user_text") or "")
        _hands_notice("这个口令没记住：没看懂对应哪个本地操作")
        _ask_ai(
            key, user_text, add_user_to_history=False,
            hands_context=(
                "[记住指令] 老师刚才是在教你一个自定义口令，但这条【记住指令】写法不对、"
                "系统没看懂它对应哪个已有操作。请按你的语气如实告诉老师这次没记住，"
                "请她再说清楚是哪个操作；不要假装已经记住或已经执行。"),
            keep_memory=True, learn_enabled=False)
        hands_task.round_seq = int(stream_ui["seq"])

    def _hands_learn_command_request(key: str, arg: str, seq: int) -> None:
        """【记住指令】说法 | 操作（2026-12-20 / 2026-12-21 v2 / 2026-12-22 v0.11.1 action）。

        目标只收白名单：本地控制 intent（`INTENT_LABELS`）+ 通用设置显式声明的
        `learn_actions` + 明确目标的打开类 action（`OPEN_ACTION_TYPES`，如「打开抖音」）。
        落盘后**下一次**说这个说法就由 `on_command` 直接执行。
        任何不合法 / 冲突 / 写入失败都如实回执「没记住」，并把 learn 提示关掉防止循环输出。
        """
        parsed = learned_commands.parse_learned_arg(arg)
        user_text = str(stream_ui.get("user_text") or "")
        if parsed is None:
            LOG.info("记住指令：解析失败 %r", str(arg or "")[:80])
            _hands_notice("这个口令没记住：没看懂对应哪个本地操作")
            _ask_ai(
                key, user_text, add_user_to_history=False,
                hands_context=(
                    "[记住指令] 老师刚才是在教你一个自定义口令，但系统没看懂它对应哪个"
                    "已有操作（本地控制 / 可学习设置 / 打开某个软件、网站或文件夹，"
                    "如 打开抖音）。请按你的语气如实告诉老师这次没记住，"
                    "请她再说清楚一点。"),
                keep_memory=True, learn_enabled=False)
            hands_task.round_seq = int(stream_ui["seq"])
            return
        alias, target = parsed
        # ★2026-12-22（v0.11.1）：模型旧习惯把「打开抖音」写成「开始实时看」——原句有明确
        #   「打开X」时以原句为准（只看 intent live_on/off 这种模型常误选的目标）。
        if str(target.get("kind") or "") == "intent" and str(target.get("id") or "") in ("live_on", "live_off"):
            _fix_action = learned_commands.open_action_from_text(user_text)
            if _fix_action is not None:
                LOG.info("记住指令：「%s」模型给的是 %s，老师原句有明确打开动作 %s ⇒ 改记打开动作",
                         alias, learned_commands.target_id(target),
                         learned_commands.target_id(_fix_action))
                target = _fix_action
        overwrote_old = ""
        try:
            try:
                entry = learned_commands.remember(alias, target, role_key=key, source="chat")
            except learned_commands.ConflictError as _conflict:
                # ★2026-12-22（v0.11.1）：旧账本把「想看抖音」学成了 live_on（旧提示词里模型
                #   只能从固定清单挑最近的）；老师重教成「打开抖音」时直接改正，不拿冲突拦住。
                # ★2026-12-26（v0.12.1）：不止这一种 —— 老师通过对话重教 / 纠正任何旧口令时，
                #   都按新目标覆盖旧定义（旧条目写进 history 留底）；旧版只在 live_on/off → action
                #   时自动覆盖，其余全部 ConflictError 拒收（对话里又没有「忘掉」入口），
                #   结果错的改不掉、对的存不进。冲突只可能来自显式教学标记，覆盖是老师本意。
                _old_t = (_conflict.existing or {}).get("target") or {}
                if (str(_old_t.get("kind") or "") == "intent"
                        and str(_old_t.get("id") or "") in ("live_on", "live_off")
                        and str(target.get("kind") or "") == "action"):
                    LOG.info("记住指令：「%s」旧目标是实时看类（模型误选）⇒ 改为打开动作 %s",
                             alias, learned_commands.target_id(target))
                else:
                    LOG.info("记住指令：「%s」旧目标 %s ⇒ 覆盖为 %s（旧定义留底）",
                             alias, learned_commands.target_id(_old_t),
                             learned_commands.target_id(target))
                overwrote_old = learned_commands.target_label(_old_t)
                entry = learned_commands.remember(
                    alias, target, role_key=key, source="chat", overwrite=True)
                del _conflict
        except Exception as exc:  # noqa: BLE001
            LOG.warning("记住指令写入失败：%r → %r（%s）", alias, target, exc)
            reason = str(exc) or "没有保存成功"
            _hands_notice(f"这个口令没记住：{reason}")
            _ask_ai(
                key, user_text, add_user_to_history=False,
                hands_context=(
                    f"[记住指令] 想记住的口令没有保存成功（{reason}）。请按你的语气如实"
                    "告诉老师这次没记住，原因照实说；不要假装已经记住。"),
                keep_memory=True, learn_enabled=False)
            hands_task.round_seq = int(stream_ui["seq"])
            return
        label = learned_commands.target_label(entry["target"])
        LOG.info("记住指令：「%s」→ %s%s", entry["alias"],
                 learned_commands.target_id(entry["target"]),
                 "（覆盖旧定义）" if overwrote_old else "")
        _remember_learned_memory(
            key, learned_commands.memory_sentence(entry["alias"], entry["target"]))
        if overwrote_old:
            _announce_setting(
                f"已改记：以后说「{entry['alias']}」就能{label}"
                f"（原来记成「{overwrote_old}」）", system_text="")
        else:
            _announce_setting(f"已记住：以后说「{entry['alias']}」就能{label}", system_text="")
        hands_task.round_seq = int(stream_ui["seq"])

    def _hands_feature_command_invalid(key: str, arg: str, seq: int) -> None:
        """非法 `【记住功能】` 标记：走「没记住」通道，不进 TTS。"""
        LOG.info("记住功能：标记不合法 %r", str(arg or "")[:80])
        user_text = str(stream_ui.get("user_text") or "")
        _hands_notice("这个功能没记住：没看懂步骤")
        _ask_ai(
            key, user_text, add_user_to_history=False,
            hands_context=(
                "[记住功能] 老师刚才是在让你把几个已有动作组合成一个新功能，但这条"
                "【记住功能】写法不对、系统没看懂步骤。请按你的语气如实告诉老师这次"
                "没记住，不要假装已经记住或已经完成。"),
            keep_memory=True, learn_enabled=False)
        hands_task.round_seq = int(stream_ui["seq"])

    def _hands_feature_command_request(key: str, arg: str, seq: int) -> None:
        """【记住功能】名称 | 步骤1；步骤2（2026-12-21 方案 §4.2 L1 宏）。"""
        user_text = str(stream_ui.get("user_text") or "")
        draft = learned_features.parse_feature_arg(arg)
        if draft is None:
            _why = learned_features.explain_feature_arg(arg)
            LOG.info("记住功能：解析失败 %r（%s）", str(arg or "")[:120], _why)
            _hands_notice("这个功能没记住：没看懂步骤")
            _ask_ai(
                key, user_text, add_user_to_history=False,
                hands_context=(
                    f"[记住功能] 老师刚才是在让你把几个已有动作组合成一个新功能，但系统"
                    f"没看懂步骤写法（原因：{_why}）。请按你的语气如实告诉老师这次没记住，"
                    "并可以请她按提示说清楚每一步做什么；不要假装已经记住。"),
                keep_memory=True, learn_enabled=False)
            hands_task.round_seq = int(stream_ui["seq"])
            return
        try:
            entry = learned_features.remember_feature(
                draft, role_key=key, source="chat", overwrite=True)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("记住功能写入失败：%r（%s）", draft.get("name"), exc)
            reason = str(exc) or "没有保存成功"
            _hands_notice(f"这个功能没记住：{reason}")
            _ask_ai(
                key, user_text, add_user_to_history=False,
                hands_context=(
                    f"[记住功能] 想记住的功能没有保存成功（{reason}）。请按你的语气如实"
                    "告诉老师这次没记住，原因照实说。"),
                keep_memory=True, learn_enabled=False)
            hands_task.round_seq = int(stream_ui["seq"])
            return
        first = str((entry.get("trigger") or [entry.get("name") or ""])[0] or "")
        LOG.info("记住功能：%s「%s」触发=%s 步数=%d", entry["feature_id"], entry["name"],
                 entry["trigger"], len(entry["steps"]))
        _remember_learned_memory(
            key, f"老师教过功能“{entry['name']}”：说“{first}”就按步骤做。")
        _announce_setting(f"已记住功能「{entry['name']}」：以后说「{first}」就照做",
                          system_text="")
        hands_task.round_seq = int(stream_ui["seq"])

    # ---- 语义触发兜底（2026-12-22 v0.12.0）：模型输出【执行口令】/【执行功能】后的回查与执行 ----
    def _learned_trigger_decline(key: str, reason: str, ref: str) -> None:
        """语义触发被确定性守卫拦下（教学 / 否定 / 问含义 / 与老师原话对不上）：不执行，用角色语气如实回应。"""
        user_text = str(stream_ui.get("user_text") or "")
        LOG.info("语义触发被拦截：ref=%r reason=%s", str(ref or ""), reason)
        if reason == "teaching":
            hint = ("[执行口令拦截] 老师刚才这句话是在教学 / 定义口令，不是让你现在真的执行，"
                    "系统没有执行任何操作。请用你自己的语气正常回应老师，不要假装已经执行。")
        elif reason == "negated":
            hint = ("[执行口令拦截] 老师刚才这句话是在否定 / 不让你执行，系统没有执行任何操作。"
                    "请用你自己的语气正常回应老师，不要执行，也不要假装已经执行。")
        elif reason == "question":
            hint = ("[执行口令拦截] 老师刚才是在问这个口令 / 功能的含义或用法，不是让你现在执行，"
                    "系统没有执行任何操作。请用你自己的语气回应老师，不要假装已经执行。")
        elif reason == "unrelated":
            # ★2026-12-29（v0.13.3）：模型把表里最像的口令套到老师说的另一件事上
            #   （「我想看 QYQY 直播」→ 挑「想看抖音」）；不执行、不打开任何东西、也不提那条口令。
            hint = ("[执行口令拦截] 模型挑的那条口令 / 功能跟老师刚才说的话对不上，系统没有执行任何操作，"
                    "也不会打开任何东西。请按老师的原话用你自己的语气正常回应；"
                    "不要提那条口令，不要假装已经打开或执行。")
        else:
            hint = ("[执行口令拦截] 系统没有执行任何操作。请用你自己的语气正常回应老师，"
                    "不要假装已经执行。")
        _ask_ai(key, user_text, add_user_to_history=False, hands_context=hint,
                keep_memory=True, learn_enabled=False, trigger_enabled=False)
        hands_task.round_seq = int(stream_ui["seq"])

    def _learned_trigger_fail(key: str, notice: str, context: str) -> None:
        """语义触发执行失败：灰字留痕 + 追加一句角色口吻的失败回执（不假装成功）。"""
        user_text = str(stream_ui.get("user_text") or "")
        _hands_notice(notice)
        _ask_ai(
            key, user_text, add_user_to_history=False,
            hands_context=(
                f"[执行口令失败] {context} 请按你的语气如实告诉老师这次没做成，"
                "不要假装已经执行，也不要说已经打开 / 已经完成。"),
            keep_memory=True, learn_enabled=False, trigger_enabled=False)
        hands_task.round_seq = int(stream_ui["seq"])

    def _learned_trigger_invalid(key: str, arg: str, kind: str) -> None:
        """非法语义触发标记（行首空参数）：不执行，也不让标记当台词念。"""
        LOG.info("语义触发标记不合法（%s）：%r", kind, str(arg or "")[:80])
        _learned_trigger_fail(
            key, "没有执行：没看懂这条执行请求",
            "系统收到了一条格式不完整的执行请求，无法执行，也没有执行任何操作。")

    def _on_learned_trigger_request(key: str, arg: str, seq: int) -> None:
        """模型语义触发 `【执行口令】ref`：代码按 ref 回查账本条目，走原有执行链路。"""
        ref = str(arg or "").strip()
        user_text = str(stream_ui.get("user_text") or "")
        reason = learned_commands.trigger_guard(user_text, ref)
        if reason:
            if reason == "teaching" and _try_teach_from_text(
                    key, user_text, add_user_message=False):
                return
            _learned_trigger_decline(key, reason, ref)
            return
        # ★2026-12-29（v0.13.3）：模型挑的口令必须能跟老师原话对上（字面出现或 token 过半覆盖）——
        #   不能把表里最像的「想看抖音」套到「我想看 QYQY 直播」上真去打开抖音。
        if not learned_commands.trigger_relevance(user_text, ref):
            _learned_trigger_decline(key, "unrelated", ref)
            return
        entry = learned_commands.find_alias(ref, key)
        if entry is None:
            LOG.info("语义触发：口令「%s」已不存在 / 已停用", ref)
            _learned_trigger_fail(
                key, f"没有执行：口令「{ref}」已经不在了",
                f"模型想执行口令「{ref}」，但这条口令已经不在当前角色的有效口令里"
                "（可能被删除、停用或改掉了）。")
            return
        alias = str(entry.get("alias") or ref)
        target = entry.get("target") or {}
        kind = str(target.get("kind") or "")
        LOG.info("语义触发命中：口令「%s」→ %s", alias, learned_commands.target_id(target))
        if kind == "intent":
            intent = str(target.get("id") or "")
            if not _execute_local_control(intent, user_text, add_user_message=False):
                LOG.warning("语义触发：口令「%s」的控制目标 %r 不认识", alias, intent)
                _learned_trigger_fail(
                    key, f"没有执行：口令「{alias}」对应的操作已经不可用",
                    f"模型想执行口令「{alias}」，但它对应的本地操作现在不可用。")
            return
        if kind == "setting":
            intent = learned_commands.setting_intent_from_entry(
                entry, learned_commands._norm(user_text))
            if intent is None:
                LOG.warning("语义触发：口令「%s」的设置目标已不存在", alias)
                _learned_trigger_fail(
                    key, f"没有执行：口令「{alias}」对应的设置已经不存在",
                    f"模型想执行口令「{alias}」，但它对应的设置项目现在不存在了。")
                return
            if not _apply_setting_intent(intent, user_text):
                LOG.info("语义触发：设置口令「%s」没能改好", alias)
            return
        if kind == "action":
            from .tools import check_permission, detect_action, is_danger
            target_text = str(target.get("text") or "")
            act = detect_action(target_text, danger_wake_words)
            if (not isinstance(act, dict)
                    or str(act.get("type") or "") not in learned_commands.OPEN_ACTION_TYPES):
                LOG.warning("语义触发：口令「%s」的打开目标现在解析不出来：%r",
                            alias, target_text)
                _learned_trigger_fail(
                    key, f"没有执行：口令「{alias}」现在找不到要打开的目标",
                    f"模型想执行口令「{alias}」，但它对应的目标（{target_text}）"
                    "现在解析不出来 / 找不到了。")
                return
            ok, why = check_permission(act, user_text)
            if not ok:
                LOG.info("语义触发：口令「%s」的打开目标被权限拦截（原文只进日志）：%s",
                         alias, why)
                try:
                    win.notify_permission_denied()
                except Exception:  # noqa: BLE001
                    LOG.debug("权限拦截提示发送失败已忽略", exc_info=True)
                _learned_trigger_fail(
                    key, "没有执行：没有打开它的权限",
                    f"模型想执行口令「{alias}」，但目标被权限白名单拦住了，没有执行。"
                    "请如实告诉老师可以去权限管理里添加。")
                return
            if is_danger(act):
                LOG.info("语义触发：口令「%s」的打开目标属于危险级，没有直接执行", alias)
                _learned_trigger_fail(
                    key, "没有执行：这一步需要老师确认",
                    f"模型想执行口令「{alias}」，但目标被判定为危险操作，系统没有直接执行。")
                return
            pending_action["action"] = act
            if act.get("type") == "open_app":
                pet.set_power_save(True)
            _ask_ai(key, user_text, add_user_to_history=False,
                    action_result=_pending_action_hint(act), keep_memory=True,
                    learn_enabled=False, trigger_enabled=False)
            hands_task.round_seq = int(stream_ui["seq"])
            return
        LOG.warning("语义触发：口令「%s」的目标类型 %r 不认识", alias, kind)
        _learned_trigger_fail(
            key, f"没有执行：口令「{alias}」的目标类型不认识",
            f"模型想执行口令「{alias}」，但系统不认识它对应的目标类型，没有执行。")

    def _on_learned_feature_trigger_request(key: str, arg: str, seq: int) -> None:
        """模型语义触发 `【执行功能】name`：按功能名回查已启用功能，走原有宏执行链。"""
        ref = str(arg or "").strip()
        user_text = str(stream_ui.get("user_text") or "")
        reason = learned_commands.trigger_guard(user_text, ref)
        if reason:
            if reason == "teaching" and _try_teach_from_text(
                    key, user_text, add_user_message=False):
                return
            _learned_trigger_decline(key, reason, ref)
            return
        feature = learned_features.find_feature(ref)
        if feature is None:
            LOG.info("语义触发：功能「%s」已不存在 / 已停用", ref)
            _learned_trigger_fail(
                key, f"没有执行：功能「{ref}」已经不在了",
                f"模型想执行功能「{ref}」，但这个功能已经不在当前启用的功能里"
                "（可能被删除或停用了）。")
            return
        name = str(feature.get("name") or ref)
        # ★2026-12-29（v0.13.3）：功能同样要对得上老师原话 —— 功能名或任一触发说法命中即可。
        _feat_refs = [name] + [str(x) for x in (feature.get("trigger") or ())]
        if not learned_commands.trigger_relevance(user_text, _feat_refs):
            _learned_trigger_decline(key, "unrelated", ref)
            return
        LOG.info("语义触发命中：功能「%s」（feature_id=%s）", name,
                 feature.get("feature_id"))
        _run_learned_feature(
            key, feature, user_text,
            on_fail=lambda idx: _learned_trigger_fail(
                key, f"没做成：功能「{name}」第 {int(idx)} 步没成",
                f"模型执行功能「{name}」时在第 {int(idx)} 步没做成，"
                "所以这个功能没有全部完成。"))

    def _hands_spawn_switch(key: str, gen: int, query: str) -> None:
        """工作线程：切换窗口（列窗口 / 按标题或程序名查找 / 恢复最小化并调到前台）。"""
        token = int(hands_task.token)

        def work():
            try:
                outcome = hands_actor.switch_window(token, str(key), int(gen), str(query),
                                                    _hands_protected())
                payload = {"kind": "switch", **vars(outcome)}
            except Exception:  # noqa: BLE001
                LOG.exception("切换窗口异常")
                payload = {"kind": "switch", "token": token, "gen": int(gen),
                           "key": str(key), "status": "error", "title": "",
                           "notice": "切换窗口时出了错", "record": None,
                           "context": hands_protocol.final_context(
                               "切换窗口时出了错。",
                               extra="请用平常的语气跟老师说明这次没有切成。")}
            _hands_emit(payload)

        threading.Thread(target=work, daemon=True, name="hands-switch").start()

    def _hands_switch_request(key: str, arg: str, seq: int) -> None:
        """【切换窗口】标题文字 / 空（= 列窗口）—— 2026-12-19 三改。

        把「已经打开、可能最小化或被挡在后面」的窗口调到最前面；**不要求它在屏幕上可见**。
        空参数 ⇒ 列出全部窗口（含「已最小化」）让模型挑；带文字 ⇒ 在工作线程里按标题 / 程序名找。
        """
        hands_task.max_steps = hands_safety.max_steps(cfg)
        hands_task.start(key, "")
        hands_task.round_seq = int(stream_ui["seq"])
        _hands_invalidate_screen()      # 要换窗口了：之前那张屏幕画面不再当「当前画面」
        _hands_toast()
        _hands_spawn_switch(key, int(hands_task.gen), arg.strip())

    def _hands_click_point_request(key: str, op, seq: int) -> None:
        """【操作】点击坐标 x y（2026-12-18 二改，与视觉配合）。

        必须有一张**刚发给模型、还没用过**的屏幕画面（`hands_screen_view.valid`
        且 `seq` 就是模型刚回复的这一轮）。没有画面 ⇒ 不点，先请她【看屏幕】；
        视觉关着 / API 不支持看图 ⇒ 直接如实回答做不到。
        """
        v = hands_screen_view
        view_ok = (bool(v.get("valid")) and int(v.get("seq", -1)) == int(seq)
                   and int(seq) == int(stream_ui["seq"]))
        LOG.info("手部点击坐标：x=%s y=%s view_ok=%s（valid=%s seq=%s 本轮=%s）",
                 op.x, op.y, view_ok, v.get("valid"), v.get("seq"), seq)
        if not view_ok:
            notice = hands_protocol.screen_needed_notice()
            _hands_notice(notice)
            can_look = bool(_vision_on() and _vision_api_for(key) is not None and not asleep["v"])
            hands_task.round_seq = int(stream_ui["seq"])
            if can_look:
                _ask_ai(key, str(stream_ui.get("user_text") or ""), add_user_to_history=False,
                        hands_continue=True, look_enabled=True,
                        hands_context=hands_protocol.need_screen_context(notice))
            else:
                _ask_ai(key, str(stream_ui.get("user_text") or ""), add_user_to_history=False,
                        hands_context=hands_protocol.final_no_screen_context(), keep_memory=True)
            hands_task.round_seq = int(stream_ui["seq"])
            return
        hands_task.max_steps = hands_safety.max_steps(cfg)
        # 标题留空：这是「按屏幕画面点坐标」的任务，不是某个窗口的控件清单。
        # （若模型之后又拿窗口编号来用，`_hands_stale_op` 会走「标题为空 ⇒ 请先【看窗口】」那条路。）
        hands_task.start(key, "")
        v["valid"] = False       # 一张画面只能点一次；要再点先重新【看屏幕】
        gen = int(hands_task.gen)
        hands_task.round_seq = int(stream_ui["seq"])
        _hands_toast()
        _hands_spawn_point(key, gen, dict(v), op)

    def _hands_ask(key: str, context: str, *, continue_: bool) -> None:
        """把清单 / 操作结果交回模型：续步带 `hands_continue`（不带「可以操作窗口」提示，
        避免循环，方案 §12 用例 22）；终态只带上下文让它直接用平常的话回答老师。"""
        if continue_:
            # ★`look_enabled=True`：续步也允许模型再输出【看屏幕】——
            #   点完屏幕坐标 / 想确认效果 / 换位置再点时，都要能重新看画面（视觉开关自身还会再夹一次）。
            _ask_ai(key, str(stream_ui.get("user_text") or ""), add_user_to_history=False,
                    hands_continue=True, hands_context=context, look_enabled=True)
        else:
            _ask_ai(key, str(stream_ui.get("user_text") or ""), add_user_to_history=False,
                    hands_context=context, keep_memory=True)
        hands_task.round_seq = int(stream_ui["seq"])

    def _hands_stop_task(key: str, reason: str, *, context: str | None = None) -> None:
        """步数上限 / 连续两步没做成 / 其它停止原因：停下来，让模型说明做到了哪一步。"""
        # ★2026-12-20 用户口径：点击之后不再在聊天区提「已做了 N 步，到达上限」/
        #   「连续两步没有做成，已停止操作」这类内部进度提醒（上下文里也不再带步数）。
        hands_task.stop_reason = str(reason)
        hands_task.active = False
        hands_task.busy = False
        hands_task.invalidate()
        if context is None:
            summary = hands_protocol.stop_reason_text(reason, hands_task.steps)
            context = hands_protocol.final_context(
                f"{summary}。{hands_task.record_text()}",
                extra="请用你自己的语气告诉老师：做到了哪一步、为什么停下。")
        _ask_ai(key, str(stream_ui.get("user_text") or ""), add_user_to_history=False,
                hands_context=context, keep_memory=True)
        hands_task.round_seq = int(stream_ui["seq"])

    def _hands_stale_op(key: str, *, notice: str = "") -> None:
        """模型拿旧编号来操作（或没看过清单就发【操作】）：**不执行**，回它「清单已过期」。"""
        notice = str(notice or hands_protocol.stale_notice())
        _hands_notice(notice)
        if hands_task.active:
            hands_task.max_steps = hands_safety.max_steps(cfg)
            stop = hands_task.note("failed", counted=False)
            if stop:
                _hands_stop_task(key, stop)
                return
            if hands_task.title:
                hands_task.gen = int(hands_task.gen) + 1
                hands_task.sent_gen = 0
                hands_task.round_seq = int(stream_ui["seq"])
                _hands_toast()
                _hands_spawn_look(hands_task.token, hands_task.gen, key, hands_task.title)
                return
            hands_task.active = False
        hands_task.round_seq = int(stream_ui["seq"])
        _ask_ai(key, str(stream_ui.get("user_text") or ""), add_user_to_history=False,
                hands_continue=True,
                hands_context="[操作结果] " + notice + " 请先输出【看窗口】和窗口标题。")
        hands_task.round_seq = int(stream_ui["seq"])

    def on_hands_looked(payload) -> None:
        """【看窗口】的清单回来了（主线程）。"""
        if not _hands_round_ok(payload):
            return
        key = str(payload.get("key") or "")
        hands_task.busy = False
        if not hands_safety.continue_allowed(cfg, asleep=asleep["v"])[0]:
            return
        status = str(payload.get("status") or "")
        notice = str(payload.get("notice") or "")
        context = str(payload.get("context") or "")
        LOG.info("手部读清单结果：status=%s | %s", status, notice)
        if notice:
            _hands_notice(notice)
        if status == "ok":
            hands_task.mark_sent()
            _hands_toast()
            _hands_ask(key, context, continue_=True)
        else:
            # ★2026-12-19 三改（用户实测）：模型常按老师叫的名字去【看窗口】（例如「B站」），
            #   但窗口标题是网页标题 / 程序名 ⇒ not_found ⇒ 点不了。
            #   现在：找不到 / 标题太泛 / 读不到清单，**不再直接认输** ——
            #   只要视觉可用，就自动改为「看当前屏幕」，让它按画面上的位置用【操作】点击坐标来点。
            if status in ("not_found", "ambiguous", "empty") and _vision_ready(key):
                url = _capture_look_image(False)
                if url:
                    api = _vision_api_for(key)
                    _vision_notice(vision.auto_look_notice(
                        _role_name(key), str((api or {}).get("name") or "")))
                    hands_task.title = ""
                    hands_task.invalidate()
                    _ask_ai(key, str(stream_ui.get("user_text") or ""),
                            add_user_to_history=False, images=[url],
                            look_enabled=False, vision_continue=True,
                            hands_continue=True,
                            hands_context=(str(_hands_screen_context() or "") + "\n"
                                           + hands_protocol.screen_fallback_context(notice)))
                    _hands_mark_screen_sent()
                    hands_task.round_seq = int(stream_ui["seq"])
                    LOG.info("手部看窗口失败（%s）⇒ 自动改为看当前屏幕", status)
                    return
            # 受保护 / 看不了屏幕 / 出错：任务到此为止，模型按人设回应。
            hands_task.active = False
            hands_task.invalidate()
            hands_task.stop_reason = ""
            _hands_ask(key, context, continue_=False)

    def on_hands_acted(payload) -> None:
        """【操作】的结果回来了（主线程）：记步数 / 连续失败 / 决定继续还是停。"""
        if not _hands_round_ok(payload):
            return
        key = str(payload.get("key") or "")
        gen = int(payload.get("gen") or 0)
        new_gen = int(payload.get("new_gen") or gen)
        hands_task.busy = False
        if not hands_safety.continue_allowed(cfg, asleep=asleep["v"])[0]:
            return
        code = str(payload.get("code") or "")
        if code == "stale":
            _hands_stale_op(key)
            return
        notice = str(payload.get("notice") or "")
        context = str(payload.get("context") or "")
        result = str(payload.get("result") or "")
        LOG.info("手部操作结果：code=%s result=%s counted=%s | %s",
                 code, result or "-", bool(payload.get("counted", True)), notice)
        counted = bool(payload.get("counted", True))
        terminal = bool(payload.get("terminal"))
        stop_reason = str(payload.get("stop_reason") or "")
        has_snapshot = bool(payload.get("has_snapshot", True))
        screen_click = bool(payload.get("screen_click"))
        record = payload.get("record")
        # ★2026-12-20：屏幕坐标点击成功这条「已点击屏幕 (x, y)，正在查看点击后的画面」不再
        #   显示在聊天区（用户口径）；失败类（越界 / 受保护 / 没画面）的 notice 照常展示。
        if notice and not screen_click:
            _hands_notice(notice)
        hands_task.gen = int(new_gen)
        hands_task.sent_gen = int(new_gen) if has_snapshot else 0
        hands_task.max_steps = hands_safety.max_steps(cfg)
        if counted:
            stop = hands_task.took_step(result, record, counted=True)
        else:
            if record:
                hands_task.add_record(record)
            stop = hands_task.note(result, counted=False)
        if terminal:
            hands_task.active = False
            hands_task.stop_reason = stop_reason
            _ask_ai(key, str(stream_ui.get("user_text") or ""), add_user_to_history=False,
                    hands_context=context, keep_memory=True)
            hands_task.round_seq = int(stream_ui["seq"])
            return
        # ★2026-12-19 六改：屏幕坐标点击之后**自动再截一张「点击后」的画面**给模型确认，
        #   不再只说「已点击屏幕 (x,y)，无法确认」就完事（用户要求：「点击完成后再进行一次截图，查看点击后的情况」）。
        #   即使这一步刚好到了步数上限也照截:那张图只用来确认、不能再输出【操作】。
        if screen_click and not terminal:
            url = _capture_look_image(False)
            if url:
                try:
                    _api = _vision_api_for(key)
                    _vision_notice(vision.auto_look_notice(
                        _role_name(key), str((_api or {}).get("name") or "")))
                except Exception:  # noqa: BLE001
                    LOG.debug("点击后复看的留痕失败已忽略", exc_info=True)
                px = int(payload.get("point_px") or 0)
                py = int(payload.get("point_py") or 0)
                _ctx = hands_protocol.after_click_context(
                    px, py, steps=int(hands_task.steps), stopped=str(stop or ""))
                if stop:
                    hands_task.active = False
                    hands_task.busy = False
                    hands_task.stop_reason = str(stop)
                    hands_task.invalidate()
                    # ★2026-12-20：这里不再发「已做了 N 步，到达上限」等灰字；
                    #   `after_click_context` 也不再向模型提步数上限（只让模型确认新画面）。
                    _ask_ai(key, str(stream_ui.get("user_text") or ""),
                            add_user_to_history=False, images=[url],
                            vision_continue=True, hands_context=_ctx, keep_memory=True)
                else:
                    _ask_ai(key, str(stream_ui.get("user_text") or ""),
                            add_user_to_history=False, images=[url],
                            look_enabled=True, vision_continue=True,
                            hands_continue=True, hands_context=_ctx)
                    _hands_mark_screen_sent()
                hands_task.round_seq = int(stream_ui["seq"])
                LOG.info("点击后复看：已截取点击后的画面（%s, %s）stopped=%s", px, py, bool(stop))
                return
            LOG.info("点击后复看：截图失败 ⇒ 走原来的「无法确认」续问")
        if stop:
            _hands_stop_task(key, stop)
            return
        if has_snapshot:
            hands_task.mark_sent()
        _hands_toast()
        _hands_ask(key, context, continue_=True)

    def on_hands_switched(payload) -> None:
        """切换窗口的结果（主线程）：记步 / 继续（把窗口列表或成功说明交回模型）。"""
        if not _hands_round_ok(payload):
            return
        key = str(payload.get("key") or "")
        hands_task.busy = False
        if not hands_safety.continue_allowed(cfg, asleep=asleep["v"])[0]:
            return
        status = str(payload.get("status") or "")
        notice = str(payload.get("notice") or "")
        context = str(payload.get("context") or "")
        record = payload.get("record")
        LOG.info("手部切换窗口结果：status=%s | %s", status, notice)
        if notice:
            _hands_notice(notice)
        if status == "ok":
            stop = hands_task.took_step("ok", record, counted=True)
            if stop:
                _hands_stop_task(key, stop)
                return
            hands_task.invalidate()
            _hands_toast()
            _hands_ask(key, context, continue_=True)
            return
        if status == "failed":
            stop = hands_task.took_step("failed", record, counted=True)
            if stop:
                _hands_stop_task(key, stop)
                return
            _hands_toast()
            _hands_ask(key, context, continue_=True)
            return
        if status == "protected":
            hands_task.active = False
            hands_task.invalidate()
            hands_task.stop_reason = "blocked"
            _ask_ai(key, str(stream_ui.get("user_text") or ""), add_user_to_history=False,
                    hands_context=context, keep_memory=True)
            hands_task.round_seq = int(stream_ui["seq"])
            return
        if status in ("listed", "not_found", "ambiguous"):
            # 列表 / 找不到 / 多个同名：都没有真的切换窗口 ⇒ 不计步；
            # 找不到 / 多个同名按「没做成」累计（最多两次就停），列表不算失败。
            if status in ("not_found", "ambiguous"):
                stop = hands_task.note("failed", counted=False)
                if stop:
                    _hands_stop_task(key, stop)
                    return
            _hands_toast()
            _hands_ask(key, context, continue_=True)
            return
        # error / 其它：不再继续，让模型直接回答
        hands_task.active = False
        hands_task.invalidate()
        _hands_ask(key, context or hands_protocol.final_context("切换窗口时出了错。"),
                   continue_=False)

    def on_hands_done(payload_text: str) -> None:
        """工作线程 → 主线程的唯一入口（只收一段 JSON 文字）。"""
        try:
            payload = json.loads(str(payload_text))
        except Exception:  # noqa: BLE001
            LOG.debug("手部结果 JSON 解析失败已忽略", exc_info=True)
            return
        if not isinstance(payload, dict):
            return
        kind = payload.get("kind")
        if kind == "look":
            on_hands_looked(payload)
        elif kind == "act":
            on_hands_acted(payload)
        elif kind == "switch":
            on_hands_switched(payload)
        elif kind == "save_url":
            on_hands_saved_url(payload)

    def on_hands_request(seq: int, key: str, kind: str, arg: str) -> None:
        """模型要求「看窗口」或「操作」（工作线程信号 → 主线程）。"""
        if int(seq) != int(stream_ui["seq"]):
            return
        kind, arg, key = str(kind or ""), str(arg or ""), str(key or "")
        # ★2026-12-21（方案 §3.5.1）：学习类标记与「手」解耦 —— 不经过手部开关 / 平台门禁。
        if kind == "learn_command":
            _hands_learn_command_request(key, arg, seq)
            return
        if kind == "learn_command_invalid":
            _hands_learn_command_invalid(key, arg, seq)
            return
        if kind == "feature_command":
            _hands_feature_command_request(key, arg, seq)
            return
        if kind == "feature_command_invalid":
            _hands_feature_command_invalid(key, arg, seq)
            return
        # ★2026-12-22（v0.12.0）：语义触发（模型在已学清单里认出老师要执行某项）——
        #   与学习类同属「与手解耦」，必须在手部开关 / 平台门禁之前分派。
        if kind == "run_learned":
            _on_learned_trigger_request(key, arg, seq)
            return
        if kind == "run_learned_feature":
            _on_learned_feature_trigger_request(key, arg, seq)
            return
        if kind in ("run_learned_invalid", "run_learned_feature_invalid"):
            _learned_trigger_invalid(key, arg, kind)
            return
        ok, _why = hands_safety.continue_allowed(cfg, asleep=asleep["v"])
        if not ok:
            thinking_ui["pending"] = False
            win.hide_thinking()
            back_to_listening()
            return
        if kind == "look":
            title = arg.strip()
            hands_task.max_steps = hands_safety.max_steps(cfg)
            token = hands_task.start(key, title)
            hands_task.round_seq = int(stream_ui["seq"])
            _hands_invalidate_screen()      # 改看窗口清单：之前那张屏幕画面不再当「当前画面」
            _hands_toast()
            _hands_spawn_look(token, hands_task.gen, key, title)
            return
        if kind == "switch":
            # ★2026-12-19 三改：切换窗口（空 = 列窗口；带字 = 按标题/程序名切换）
            _hands_switch_request(key, arg, seq)
            return
        if kind == "save_url":
            # ★2026-12-19 五改：记住网址（称呼 | url）→ 存 url_memory
            _hands_save_url_request(key, arg, seq)
            return
        if kind != "op":
            return
        op = hands_protocol.parse_operation(arg)
        # ★2026-12-18 二改：点击屏幕坐标走「视觉画面」那条路，不要求有窗口控件清单。
        if op is not None and op.verb == "click_point":
            _hands_click_point_request(key, op, seq)
            return
        if not hands_task.active or not hands_task.can_operate():
            _hands_stale_op(key)
            return
        if op is None:
            _hands_stale_op(key, notice=hands_protocol.UNPARSED_NOTICE)
            return
        gen = int(hands_task.gen)
        hands_task.invalidate()          # 每轮只做一个动作：这张清单已经用掉
        _hands_invalidate_screen()       # 走窗口控件这条路：旧的屏幕画面不再可用
        hands_task.round_seq = int(stream_ui["seq"])
        hands_task.busy = True
        _hands_spawn_act(op, key, gen)

    def on_hands_enabled_changed(on: bool) -> None:
        """设置页关了「手」：立刻停掉在进行的任务、作废在途结果（之后到达的一律丢弃）。"""
        if on:
            return
        was = bool(hands_task.active or hands_task.busy)
        hands_task.cancel("cancelled")
        hands_task.records = []
        hands_task.stop_reason = ""
        hands_task.busy = False
        _hands_invalidate_screen()
        if was:
            _abort_reply_inflight()
            if not asleep["v"]:
                back_to_listening()
        LOG.info("手已关闭：%s", "已立刻停掉正在进行的任务" if was else "当前没有进行中的任务")

    def _hands_stop_by_user(text: str, add_user_message: bool = True) -> None:
        """「住手 / 停手 / 别动了」：任何情况下都有效（包括她睡着的时候）。"""
        key = str(cfg.get("current_role") or "alice")
        was = bool(hands_task.active or hands_task.busy)
        if add_user_message and not asleep["v"]:
            try:
                win.add_user_message(text)
            except Exception:  # noqa: BLE001
                LOG.debug("记录停手用户消息失败已忽略", exc_info=True)
        stop_text = ""
        if was:
            hands_task.stop_reason = "user_stop"
            stop_text = hands_task.stop_text()
        hands_task.cancel("user_stop")
        _hands_invalidate_screen()
        _hands_notice(hands_protocol.stopped_notice())
        if asleep["v"]:
            hands_task.records = []
            hands_task.stop_reason = ""
            return
        _note_user_interaction()
        if was:
            context = (f"[已停手] {stop_text}\n老师让你住手，已经停下来。"
                       "请用你自己的语气告诉老师做到了哪一步。"
                       + hands_protocol.FINAL_TAIL)
        else:
            context = "[已停手] 现在没有正在进行的窗口操作。" + hands_protocol.FINAL_TAIL
        _ask_ai(key, text, add_user_to_history=False, hands_context=context, keep_memory=True)
        hands_task.round_seq = int(stream_ui["seq"])

    def _hands_on_answer_done() -> str:
        """回复收尾：把本轮手部操作记录取走（交给记忆整理），并结束任务。"""
        _hands_invalidate_screen()
        if hands_task.active:
            hands_task.active = False
            hands_task.busy = False
            hands_task.invalidate()
        if hands_task.records or hands_task.stop_reason:
            rec = hands_task.record_text()
            hands_task.records = []
            hands_task.stop_reason = ""
            return rec
        return ""

    hands_req_bridge = _HandsRequestBridge()
    hands_req_bridge.request.connect(on_hands_request)
    hands_bridge = _HandsBridge()
    hands_bridge.done.connect(on_hands_done)
    win.set_hands_enabled_cb(on_hands_enabled_changed)

    def _ask_ai(key: str, text: str, add_user_to_history: bool = True,
                action_result: str | None = None, canned: tuple[str, str] | None = None,
                is_greeting: bool = False,
                images: list[str] | None = None,
                look_enabled: bool = False,
                vision_continue: bool = False, live_round: bool = False,
                zoom_used: bool = False, memory_text: str | None = None,
                hands_hint: bool = False, hands_continue: bool = False,
                hands_context: str | None = None, keep_memory: bool = False,
                learn_enabled: bool = True, trigger_enabled: bool = True):
        """开一轮回复。

        `canned=(中文, 日语)` = **不经过 AI**：直接把这两句丢进同一条流水线（危险操作排程用，
        见 `DANGER_REPLY`）。所以这一条**不需要 API Key**，也不受「API 被切走」那条守卫影响。

        手（2026-12-18）：`hands_hint=True` = 用户刚开口的这一轮，带「可以操作窗口」的提示；
        `hands_continue=True` = 手部任务的续步（带清单 / 操作结果，**不再**带提示）；
        `hands_context` = 当轮附带的清单 / 操作结果（system，不进聊天历史）。
        """
        prev_abort = reply_state.get("abort")
        if prev_abort is not None:
            prev_abort.set()
        abort = threading.Event()
        reply_state["abort"] = abort
        if not live_round:
            live["in_flight"] = False
        from .ai import chat_once, chat_stream, set_usage_sink  # 延迟导入 openai
        # 把「一次对话用掉多少 token」接到本地累计上（落 `stats.json`）。
        # ★读的是响应里**本来就会返回**的 usage，不发新请求、不额外耗 token；
        #   重复设置同一个出口是幂等的（每次回复设一遍，省掉「只在启动时装一次」的时序问题）。
        # ★2026-09-27：气泡里的「今日 Token 用量」已按用户要求**去掉显示**（数字不准），
        #   但**这条接线刻意保留** —— 底层累计照旧在跑（要彻底停掉统计需另行拍板；`stats.py` 没动）。
        set_usage_sink(stats.record_tokens)
        api = get_current_api(cfg)
        # ---- 视觉（2026-12-17）：本轮附带的图片 / 「可以看屏幕」提示 ----
        img_list = [str(u) for u in (images or []) if str(u or "").strip()]
        _api_sees = bool(api is not None and api.get("vision") is True)
        if img_list and not _api_sees:
            img_list = []       # 当前 API 不支持看图 ⇒ 绝不把画面发出去
        # ★2026-12-19 五改：本轮已经有本地动作结果（时间 / 日期 / 位置 / [将执行] 的打开类…）时
        #   **不再附带「你可以看屏幕」的提示** —— 以前视觉恒开后模型几乎每轮都先【看屏幕】，
        #   把「现在几点」这种本来直接有答案（query_info）的问话也带去看画面、反而答不出来。
        look_enabled = bool(look_enabled and _vision_on() and _api_sees and not asleep["v"]
                            and canned is None and not action_result)
        had_images = reply_state.setdefault("had_images", {})
        vision_followup = bool(
            not live_round and not vision_continue and _vision_on() and _api_sees
            and had_images.get(key))
        had_images[key] = bool(img_list)
        # ---- 手（2026-12-18）：第一轮带「可以操作窗口」提示；续步只带清单 / 操作结果 ----
        # `_hands_flag`：这一轮**认不认**两类标记（第一轮 + 续步）；`_hands_prompt`：这一轮
        # 带不带「可以操作窗口」的提示（**只有第一轮** —— 续步带清单不再带提示，避免循环）。
        _hands_flag = bool((hands_hint or hands_continue)
                           and hands_safety.hands_enabled(cfg)
                           and not asleep["v"] and canned is None and not live_round)
        _hands_prompt = bool(_hands_flag and hands_hint and not hands_continue)
        _hands_ctx = str(hands_context or "")
        # ★2026-12-18 二改：视觉真的可用时（视觉开着 + 当前 API 支持看图 + 没睡着），
        #   才在第一轮告诉模型「读不到控件的地方可以先【看屏幕】→ 看过画面【操作】点击坐标 x y」。
        #   视觉不可用 => 不给这段（否则模型会输出没人认的【看屏幕】被当普通文字念出来）。
        if _hands_prompt and _vision_on() and _api_sees and not asleep["v"]:
            _hands_ctx = ((_hands_ctx + "\n") if _hands_ctx else "") + hands_protocol.SCREEN_FIRST_HINT
        # ★2026-12-21（方案 §3.5.1）：学习口令 / 自建功能标记与「手」解耦；LEARN_HINT 只在
        #   教学触发词回合（不论手开没开）或手部提示轮附上，不常驻、失败追问时 learn_enabled=False。
        _learn_active = bool(learn_enabled and canned is None and not live_round
                             and not asleep["v"])
        if _learn_active and (learned_commands.is_teaching_text(text, key) or _hands_prompt):
            _hands_ctx = ((_hands_ctx + "\n") if _hands_ctx else "") + hands_protocol.LEARN_HINT
        # ★2026-12-22（v0.12.0）：API 语义触发兜底 —— 只对「真实用户指令轮」生效
        #   （本地精确匹配没命中才会走到 AI；固定回复 / 实时看 / 图片轮 / 续步排除）。
        #   把「已学口令表 + 已建功能表」作为封闭清单注入；模型只能选表内项，
        #   输出受限标记，回来由 `on_hands_request` 回查原定义并走原有执行链路。
        _trigger_active = False
        if (trigger_enabled and add_user_to_history and not img_list and canned is None
                and not live_round and not asleep["v"] and api and api.get("api_key")):
            _gen = cfg.get("general") or {}
            if bool(_gen.get("learned_semantic_trigger_enabled", True)):
                _teach_only = (learned_commands.is_teaching_text(text, key)
                               and not learned_commands.has_test_cue(text))
                if not _teach_only:
                    try:
                        _trig_max = max(1, min(20, int(
                            _gen.get("learned_semantic_trigger_max", 20))))
                    except (TypeError, ValueError):
                        _trig_max = 20
                    _role_trig = str(key or cfg.get("current_role") or "alice")
                    try:
                        _trig_aliases = learned_commands.trigger_items(_role_trig)
                    except Exception:  # noqa: BLE001
                        LOG.debug("语义触发：读取口令清单失败已忽略", exc_info=True)
                        _trig_aliases = []
                    try:
                        _trig_features = learned_features.feature_items()
                    except Exception:  # noqa: BLE001
                        LOG.debug("语义触发：读取功能清单失败已忽略", exc_info=True)
                        _trig_features = []
                    if _trig_aliases or _trig_features:
                        _trig_hint = hands_protocol.build_trigger_hint(
                            _trig_aliases, _trig_features,
                            max_items=_trig_max, max_chars=600)
                        if _trig_hint:
                            _hands_ctx = (((_hands_ctx + "\n") if _hands_ctx else "")
                                          + _trig_hint)
                            _trigger_active = True
        # ★★2026-11-16：招呼轮由这里统一置位；任何非招呼轮立即清掉。
        #   `awaiting_visible` 与 `pending` 不同：它一直留到**第一段文字真正出现**，
        #   因为「AI 已返回中文、但语音 / 兜底还没让文字上屏」这段时间仍在等待期内，
        #   重复唤醒词同样不能再开一轮（2026-10-21 真机事故）。
        greeting = bool(is_greeting and canned is None)
        greet_ui["pending"] = greeting
        greet_ui["awaiting_visible"] = greeting
        if canned is None and (not api or not api.get("api_key")):
            # ★2026-10-02 用户点一：没配 API 时**只**靠这一条灰字提示（不再往顶部提示区塞）。
            #   文案按用户逐字给的来（引号换成项目惯用的「」，其余一字不改）。
            win.add_system_message("当前未提供API，请在「管理API」界面中添加新的API KEY")
            greet_ui["pending"] = False
            greet_ui["awaiting_visible"] = False
            back_to_listening()
            return
        # ★人设在这里**不再读文件**（2026-09-30 晚，「设定卡」可切换）：取值统一走
        #   `config.resolve_persona_text` —— `load_config` 已经把该字段解析成人设**全文**，
        #   这里再过一遍是**兜底**（探针/测试会直接塞一份带路径的 cfg 进来，不该因此拿到
        #   一句「persona/alice.md」当 system prompt）。★唯一入口，别在别处再写第二份读法。
        #   切换即时生效：每轮回复都重新读一次 cfg，**下一句就用新设定**。
        persona = None if canned else resolve_persona_text(cfg["roles"][key]["persona"])
        history = ai_history.setdefault(key, [])
        if add_user_to_history:
            history.append({"role": "user", "content": text})
            # 只保留最近 6 条（3 轮），避免历史过长拖慢生成
            if len(history) > 6:
                del history[:-6]

        # ---- 长期记忆（2026-12-16）：真实用户轮次发送前检索注入块；固定回复 / 招呼不参与 ----
        # 检索在**主线程**里做（纯磁盘 + BM25，毫秒级）；结果是一个字符串，随请求传入
        # `chat_stream` / `chat_once`，两条路径与它们的补请求 / 回退都带同一份。
        memory_block = ""
        memory_active = bool(add_user_to_history and canned is None and not live_round)
        if memory_active:
            _mem_name = str((cfg.get("roles") or {}).get(key, {}).get("name") or key)
            try:
                # `memory_text`：给长期记忆记录用的用户原话。明说要看屏幕时模型收到的是
                # 去掉「看看屏幕」后的具体问题（`text`），但记忆里要留**用户原话**
                # （「帮我看看屏幕右上角有没有动态按钮」），否则抽取时只剩无上下文片段。
                memory_block = memory_manager.prepare(
                    key, _mem_name,
                    text if memory_text is None else str(memory_text or ""))
                reply_state["last_memory_block"] = memory_block
            except Exception:  # noqa: BLE001
                LOG.warning("记忆检索失败（本轮不注入）", exc_info=True)
                memory_block = ""
            try:
                _touch_memory_idle()
            except Exception:  # noqa: BLE001
                LOG.debug("重置记忆空闲计时器失败已忽略", exc_info=True)
        elif vision_continue or hands_continue or keep_memory:
            # 「模型要求看屏幕 / 手部任务的续步 / 终态回答」：同一个真实用户轮次，
            # 沿用上一轮的注入块，不清掉待结算的记忆选择（否则这轮的用户话就进不了长期记忆）。
            memory_block = str(reply_state.get("last_memory_block") or "")
        elif live_round:
            # 实时看不是用户轮次：不注入、不结算、不写长期记忆（图片也不进记忆）。
            memory_block = ""
        else:
            try:
                memory_manager.discard(key)
            except Exception:  # noqa: BLE001
                LOG.debug("清理记忆选择失败已忽略", exc_info=True)

        # 记录发起请求时用的是哪个 API：回复回来时若已被切换，则丢弃（不参与当前对话）。
        # 固定回复与 API 无关 -> `api_name` 留空，别让「切了 API」那条守卫把我们的通报吞掉。
        api_name = "" if canned is not None else str(api.get("name", "") or "")
        # 分次输出（2026-10-08，第十七批 `rev61`）：本条回复**是否参与**分次。
        # ★只排除**危险操作固定回复**（`canned`，它要走同一条闸门、不该被拆成几段）。
        #   ★**唤醒招呼也参与**（2026-10-08 第十八批 `rev62` 用户口径：「角色被唤醒时的
        #   输出内容没有被分次输出而是一次全输出的，需要改为分次输出」）—— 原先那句
        #   `and not greet_ui["pending"]` 的例外**已删**；招呼只有一句时本来就只会有一段
        #   （`should_split` 判否），多句时现在也会按节奏分次吐出来。
        split_on = canned is None

        # 发起新一轮回复：重置界面状态。兜底定时器到 `on_reply_done`（拿到中文）时才挂 ——
        # 在那之前没有可显示的文字，挂了也无事可做。
        stream_ui["bubble"] = False
        stream_ui["saved"] = False
        stream_ui["zh"] = ""
        stream_ui["key"] = key
        stream_ui["seq"] += 1
        stream_ui["user_text"] = str(text)
        stream_ui["live_round"] = bool(live_round)
        stream_ui["zoom_used"] = bool(zoom_used)
        _reset_split()      # 新一轮：分段与「分次进行中」一起清（与 seq += 1 成对，见 `_reset_split`）
        stream_ui["allow_split"] = split_on
        # 段边界回调要带回「本轮序号」（跨线程只能传 int）—— **按值**抓下来
        # （到点时才读会读到下一轮的号，守卫形同虚设，同 `_reply_text_fallback` 那条注释）。
        seq_at = stream_ui["seq"]

        def worker():
            from .pipeline import SpeakPipeline
            from .tts import DEFAULT_TEXT_LANGUAGE, is_muted, play_wav, synthesize_with_bang

            # 上一条还在播 → 先掐掉，避免两段语音叠在一起
            prev = pipeline_state.get("pipe")
            if prev is not None:
                prev.cancel()
            muted = False
            try:
                muted = is_muted() or float(cfg.get("volume", 0.5)) <= 0.0
            except Exception:
                LOG.debug("读取静音或音量配置失败，按未静音处理", exc_info=True)
            # 静音模式：AI 只出中文，且**完全不做合成**（连「中文兜底合成」也跳过）。
            # 于是文字在中文吐完（`done` → 放行闸门）的那一刻就出现，不必再等语音。
            # 注意仍要走同一条流水线：`reveal` / `_enter_speaking_ui` 是唯一入口，
            # 合成返回 None 时流水线会**就地**放行 —— 这是既有的「静音」行为，不是新分支。
            zh_only = mute_mode_on()
            silent = muted or zh_only
            # 告诉主线程「这一轮没有音频」：文字一显示就恢复聆听（见 on_speak_started）。
            # 只是个 bool 标志，而且**必定**在 reveal 之前写、由主线程在 reveal 时读，
            # 所以不需要更重的同步手段。
            reply_silent["v"] = silent

            zh_holder = {"zh": ""}       # 中文吐完后的完整文本（on_started 拿它建气泡）
            # ★`rev65`：这里原来有一份 `lang = {"v": DEFAULT_TEXT_LANGUAGE}`（缺日语时翻成
            #   "zh" 去走**中文兜底合成**）。兜底已按用户口径撤掉（改成「不出声 + 界面提示」）
            #   ⇒ 语言恒为 `DEFAULT_TEXT_LANGUAGE`，那份可变状态随之删除。
            ja_issued = {"v": False, "text": ""}   # 日语整段是否已提交合成 + 送出去的那份原文
            done_seen = {"v": False}

            def synth(t):
                # 静音 / 静音模式：跳过合成（文字照常显示），省掉一次无用的推理
                if silent:
                    return None
                # ★`rev72`：记一次**成功**合成的真实速度（兜底窗口据此自适应）——
                #   旧标定 0.45s/字 在 TTS 冷启动那一轮实测 0.88s/字 ⇒ 兜底先到，
                #   文字比声音早好几秒（真机复现）。
                t0 = time.monotonic()
                path = synthesize_with_bang(key, t, text_language=DEFAULT_TEXT_LANGUAGE)
                if path is not None:
                    note_synth_seconds(t, time.monotonic() - t0)
                return path

            def play(path, on_started):
                # 界面文字挂到「声音真正开始」那一刻：打开音频设备、读文件都在那之前，
                # 若在 play 之前就显示文字，真机上会「先看见字、后听见声」。
                # ★分次（方案 §四 B2 / §13.3）：把整段音频按**各段字数占比**切开、在切点插
                #   停顿，并在每一段开口时回主线程报一次 —— 于是「文字与声音同刻」这条
                #   不变式对**每一段**都成立。
                #   ★分段在**工作线程**里现算（与主线程的 `gui.display_segments` 走的是
                #     同一个纯函数 ⇒ 两边结果必然一致；不能靠共享状态，因为闸门可能先开）。
                segs = (split_display_segments(zh_holder["zh"], split_on=True)
                        if split_on else [])
                if len(segs) >= 2:
                    play_wav(path, on_started=on_started,
                             cuts=split_segment_ratios(segs),
                             pauses=split_pause_schedule(segs),
                             on_segment=lambda i: split_seg_bridge.seg.emit(seq_at, i))
                    return
                play_wav(path, on_started=on_started)

            def remove(path):
                import os
                try:
                    os.remove(path)
                except OSError:
                    pass

            def should_start():
                # 开场前核一次 API 是否已被切走（切走了就当这条回复作废：不出字、不出声）
                # ★★必须带角色问（`current_api_name(cfg, key)`）：`cfg["current_api"]` 现在是
                #   **每个角色一份的 dict**，拿它跟 `api_name`（str）比**永远不等** ⇒ 每条回复
                #   都会被当成「API 被切走」丢掉，她一声不吭（不报错、只是哑）。与 717/949 行同款。
                return not (api_name and api_name != current_api_name(cfg, key))

            def on_started():
                if abort.is_set():
                    return
                speak_start_bridge.started.emit(seq_at, key, zh_holder["zh"])

            def on_finished():
                if abort.is_set():
                    return
                tts_done_bridge.done.emit(seq_at)

            pipe = SpeakPipeline(synth=synth, play=play, remove=remove,
                                 on_started=on_started, on_finished=on_finished,
                                 should_start=should_start)
            pipeline_state["pipe"] = pipe

            if canned is not None:
                if abort.is_set():
                    return
                # 固定回复：不进 AI、不等模型。走**同一条流水线**（`speak` 起合成线程、
                # `release_text_gate` 放行开场）—— 于是「文字与声音同刻出现」这条既有保证原样成立，
                # 而屏幕正中央那张倒计时弹窗就挂在这一刻亮起来（见 `_enter_speaking_ui`）。
                zh_canned, ja_canned = canned
                zh_holder["zh"] = zh_canned
                reply_done_bridge.done.emit(seq_at, key, zh_canned, ja_canned, api_name)
                pipe.speak(ja_canned)
                pipe.release_text_gate()
                return

            def on_event(kind, payload):
                """AI 流式线程的回调：日语整段一到就送去合成；中文吐完才放行开场。"""
                # 取消 / 立即执行 / 新指令已经让这一轮作废：迟到的「日语」绝不能再进 TTS。
                if abort.is_set():
                    return
                if kind == "ja":
                    # 分界符出现 → 日语已完整。整段**一次**提交：合成与「中文段的生成」并行，
                    # 于是既无缝、又不比逐句慢多少。
                    if not ja_issued["v"]:
                        ja_issued["v"] = True
                        ja_issued["text"] = payload or ""
                        # 实时看允许沉默（§5.4）：模型只回「……|||……」时，
                        # 不把省略号送去合成（不出声、不显示，直接回待机）。
                        if live_round and vision.is_silent_reply(payload or ""):
                            return
                        # ★诊断（2026-10-08 第二十批 `rev64`）：真机「每次打开软件后的初次
                        #   唤醒，语音只合成了一句」—— 先留痕，才知道是「送进 TTS 的日语本来
                        #   就少了半句」还是「TTS 首请求交回一段残 wav」（后者看
                        #   `tts._log_synth` 那一行）。一行一条，别再加更多噪音。
                        LOG.info("送 TTS 的日语：%d 字 %r", len(ja_issued["text"]),
                                 ja_issued["text"][:60])
                        pipe.speak(payload)
                elif kind == "done":
                    if abort.is_set():
                        return
                    payload = payload or {}
                    zh_holder["zh"] = (payload.get("zh") or zh_holder["zh"]).strip()
                    done_seen["v"] = True
                    if live_round and vision.is_silent_reply(payload.get("zh", ""),
                                                             payload.get("ja", "")):
                        # 沉默回复：不出声、不显示；取消流水线，由 on_reply_done 收尾回待机。
                        try:
                            pipe.cancel()
                        except Exception:  # noqa: BLE001
                            pass
                        reply_done_bridge.done.emit(seq_at, key, payload.get("zh", ""),
                                                    payload.get("ja", ""), api_name)
                        return
                    reply_done_bridge.done.emit(seq_at, key, payload.get("zh", ""),
                                                payload.get("ja", ""), api_name)
                    # 中文吐完 → 放行开场（合成若也已就绪，文字与声音此刻同时出现）
                    pipe.release_text_gate()

            failure = False
            reply = None
            t_start = time.monotonic()
            try:
                # 直接把整个 API 条目交给 chat_stream：其中含 base_url / model，
                # 每个 API 可以用不同的服务与模型（兼容任意 OpenAI 兼容接口）
                reply = chat_stream(api, persona, history, text,
                                    action_result=action_result, on_event=on_event,
                                    zh_only=zh_only, split_reply=split_on,
                                    should_stop=abort.is_set,
                                    ja_retry_limit=0 if greeting else None,
                                    memory_block=memory_block, images=img_list,
                                    look_enabled=look_enabled,
                                    vision_followup=vision_followup,
                                    hands_hint=_hands_prompt, hands_active=_hands_flag,
                                    hands_context=_hands_ctx, learn_active=_learn_active,
                                    trigger_active=_trigger_active)
                if abort.is_set():
                    return
                # ★视觉（2026-12-17，§4.3）：模型一开始只要「【看屏幕】」⇒ 本轮作废
                #   （不出声、不显示、不走回退重试）；切回主线程截图后重发同一句话 + 画面。
                if reply.get("look"):
                    LOG.info("模型要求看屏幕（seq=%d）：本轮文字作废，交主线程截图", seq_at)
                    look_bridge.look.emit(seq_at, key)
                    return
                # ★手（2026-12-18）：模型一开始输出「【看窗口】…」/「【操作】…」⇒ 本轮文字作废
                #   （不出声、不显示、不走回退重试）；交主线程读清单 / 执行动作。
                if reply.get("hands"):
                    _h = reply["hands"]
                    LOG.info("模型要求操作窗口（seq=%d）：%s %s", seq_at,
                             _h.get("kind"), str(_h.get("arg") or "")[:40])
                    hands_req_bridge.request.emit(seq_at, key, str(_h.get("kind") or ""),
                                                  str(_h.get("arg") or ""))
                    return
                failure = bool(reply.get("truncated"))
                LOG.info("回复生成完成 seq=%d key=%s 用时=%.1fs（中文 %d 字 / 日语 %d 字）",
                         seq_at, key, time.monotonic() - t_start,
                         len((reply.get("zh") or "").strip()),
                         len((reply.get("ja") or "").strip()))
            except Exception:  # noqa: BLE001
                # ★2026-10-01：这里以前是**光秃秃的 `failure = True`** —— 整个 API 异常
                #   零痕迹地消失，用户看到的就是「AI 不回复」。现在留完整调用栈。
                #   ★只加这一行，控制流（置 failure、走回退）一个字没改。
                LOG.exception("流式回复失败（api=%s）⇒ 回退非流式", api_name)
                failure = True

            if failure and not pipe.has_started:
                # **还没开场**才值得回退：回退到非流式路径（带"被截断 / 缺日语"的重试保障）。
                # 已经开场就不能重来，否则同一段会被念两遍。
                if abort.is_set():
                    return
                pipe.cancel()
                try:
                    reply = chat_once(api, persona, history, text,
                                      action_result=action_result, zh_only=zh_only,
                                      split_reply=split_on,
                                      memory_block=memory_block, images=img_list,
                                      look_enabled=look_enabled,
                                      vision_followup=vision_followup,
                                      hands_hint=_hands_prompt, hands_active=_hands_flag,
                                      hands_context=_hands_ctx, learn_active=_learn_active,
                                      trigger_active=_trigger_active)
                except Exception:  # noqa: BLE001
                    # ★同上的第二处：非流式回退也失败 ⇒ 这条回复变成空字符串。
                    LOG.exception("非流式回退也失败（api=%s）⇒ 本条回复为空", api_name)
                    reply = {"zh": "", "ja": ""}
                if abort.is_set():
                    return
                if reply.get("look"):
                    look_bridge.look.emit(seq_at, key)
                    return
                if reply.get("hands"):
                    _h = reply["hands"]
                    hands_req_bridge.request.emit(seq_at, key, str(_h.get("kind") or ""),
                                                  str(_h.get("arg") or ""))
                    return
                reply_bridge.reply_ready.emit(seq_at, key, reply["zh"], reply["ja"], api_name)
                return      # 余下交给非流式路径（on_ai_reply → on_tts_ready）
            if not done_seen["v"]:
                # 没走到 done（流式中断）→ 用手上最好的结果收尾
                reply_done_bridge.done.emit(seq_at, key, (reply or {}).get("zh") or zh_holder["zh"],
                                            (reply or {}).get("ja", ""), api_name)
            # 整条流都没拿到日语（模型没按人设输出）→ 现在补一次：
            # 有日语就合成日语；没有就用**中文兜底合成**，保证「一定有声音」（沿用原行为）。
            if not ja_issued["v"]:
                zh_final = ((reply or {}).get("zh") or zh_holder["zh"] or "").strip()
                ja_final = ((reply or {}).get("ja") or "").strip()
                if ja_final and _ja_usable(ja_final):
                    pipe.speak(ja_final)
                else:
                    # ★★`rev65`：没有**合规**日语 ⇒ **不出声**（原先改用中文兜底合成，用户听到的
                    #   就是「角色用中文说话」）。用户口径：三次输出都没拿到合规日语 ⇒
                    #   「不出声 + 界面提示」（提示由 `on_reply_done` 统一给）。
                    #   ★仍然分两种情形留痕：有文本但**不是日语**（模型写错语言）
                    #     还是压根没给（模型没按人设输出）—— 排查方向完全不同。
                    LOG.warning("本轮没有可用的日语（%s）⇒ 不出声，只显示中文：%r",
                                "日语不合规" if ja_final else "模型未按人设输出",
                                (ja_final or zh_final)[:40])
                    pipe.speak("")      # 不合成：只走节拍（文字照常显示）
            else:
                # ★★`rev64` 诊断：收尾这次解析是**权威**的。若它比已经送出去的日语更长，说明模型
                #   把日语拆成了**交替写**的形状（`日语：A|||中文：B|||日语：C…`）—— 流式在
                #   第一个分界处只看得到 A（这种形状要等收尾的 `_reclaim_labeled_lines` 才能把
                #   C 搬回来）⇒ 这一轮语音会少了后半句（界面文字是对的）。★本批**只留痕不改判**
                #   （真机复测有据之后再定怎么救），免得在音频链路上引入「念两遍」的风险。
                ja_all = ((reply or {}).get("ja") or "").strip()
                if ja_all and len(ja_all.replace("\n", "")) > len(
                        (ja_issued["text"] or "").replace("\n", "")):
                    LOG.warning("本轮送合成的是半句日语（收尾解析更长：已送 %d 字 / 实际 %d 字）",
                                len((ja_issued["text"] or "").replace("\n", "")),
                                len(ja_all.replace("\n", "")))
            # 兜底：中文若没到也放行闸门，免得合成线程干等（已放行过就是幂等空操作）
            pipe.release_text_gate()

        round_busy["v"] = True
        threading.Thread(target=worker, daemon=True).start()

    def _announce_setting(feedback: str, system_text: str | None = None) -> None:
        """语音改完设置后的统一回执：系统消息 + 角色本人回复。

        只在语音入口调用；设置页自己的底部回执不受影响。角色回复走 `canned` 固定文案，
        不额外消耗 token，也不重复把用户原话写进 AI 历史（`on_command` 已写过聊天区）。
        """
        message = str(feedback or "").strip()
        system = str(system_text if system_text is not None else message).strip()
        if system:
            win.add_system_message(system)
        if not message:
            return
        role_key = str(cfg.get("current_role") or "alice")
        zh, ja = _setting_reply(role_key, message)
        _ask_ai(role_key, "", add_user_to_history=False, canned=(zh, ja))

    def set_mute_mode(on: bool, *, from_voice: bool = False, text: str = "") -> None:
        """切换静音模式（通用设置里的滑块与语音开关共用这条落地逻辑）。

        ★★2026-09-29 起静音模式是**落盘的偏好**（用户口径「完全退出后重开要保留开关状态」）：
        改内存 cfg 之后**必须 `save_config(cfg)`**。两条路各写各的、都要写盘 —— 设置页那条
        （`gui._toggle_mute_mode`）自己会存；**语音这条路**以前只改内存（因为当时 `save_config`
        会把它剔掉），本次一并补上。只补一边的话会变成「用语音开的静音重启就丢、用滑块开的
        就记得住」—— 同一个开关两种记性，是最难查的那类不一致。

        `from_voice=True` 时多一道**模型门禁**：没有音色克隆模型就关静音，等于让她彻底失声。
        这时不写 cfg、不动设置页，直接让角色按人设解释「为什么现在关不了、要去哪里下载模型」
        （2026-10-20 用户口径：不能只回一句「没听清」）。
        """
        on = bool(on)
        if from_voice and not on and not voice_model.is_installed(cfg):
            _reply_mute_locked(text)
            return
        cfg.setdefault("general", {})["mute_mode"] = on
        save_config(cfg)          # ★★ 两条路都落盘（唯一真值仍是 cfg["general"]["mute_mode"]）
        win.sync_mute_mode(on)    # 通用设置里那一行跟着动（只同步这一行，不整页重建）
        # 桌宠提示：这条路是**语音**开关（「开启 / 关闭静音模式」）；通用设置里点滑块那条
        # 路走 gui.notify_mute_mode 的回调。两条路各弹各的，不会重叠。
        pet.flash_toast("已进入静音模式" if on else "已退出静音模式")
        # 注意：这里**不再**收聊天气泡 —— 2026-09-18 起出现条件里没有静音模式了
        # （只看「主界面在不在聊天界面」），关掉静音不会让正在显示的气泡失去理由。
        detail = (
            "已开启静音模式：之后的回复只输出中文、不再合成语音，速度会快很多。"
            "（已记住该设置，重启后仍是开启）"
            if on else
            "已关闭静音模式：恢复日语语音。（已记住该设置）"
        )
        if from_voice:
            mute_spec = settings_registry.get_setting("mute_mode")
            if mute_spec is not None:
                # 详细说明走 `system_text`，避免系统灰字出现两遍；角色回执只留一句。
                _announce_setting(settings_registry.feedback_text(mute_spec, on),
                                  system_text=detail)
            else:
                win.add_system_message(detail)
        else:
            win.add_system_message(detail)

    def _reply_mute_locked(text: str) -> None:
        """没有音色克隆模型时，用角色本人的话解释静音为什么关不掉。

        有 API ⇒ 把「操作结果 + 去哪里下载」交给模型，按当前人设组织回答；
        没有 API ⇒ 读 `persona_replies.json` 的固定台词，仍走同一条角色回复 / 语音流水线。
        两条都不写系统灰字、不回答「没听清」，也不改 cfg。
        """
        role_key = str(cfg.get("current_role") or "alice")
        prompt = (text or "关闭静音模式").strip()
        api = get_current_api(cfg)
        if api and api.get("api_key"):
            _ask_ai(role_key, prompt, add_user_to_history=False,
                    action_result=MUTE_LOCKED_HINT)
            return
        _ask_ai(role_key, "", add_user_to_history=False,
                canned=_persona_reply("mute_locked", role_key))

    def _reply_not_heard(kind: str, text: str) -> None:
        """没听清时的角色回应：有 API 交给模型按人设说，没有才用台词池兜底。

        ★2026-12-07 用户口径：不要每次都说同一句「没听清」。有 API 时把
        「老师说了什么 + 系统没有执行」交给模型，措辞由当前人设决定；
        无 API 时从 `NOT_HEARD_REPLY` 的多句池里随机取一条，仍走同一条回复流水线。
        """
        role_key = str(cfg.get("current_role") or "alice")
        table = NOT_HEARD_REPLY.get(kind) or NOT_HEARD_REPLY["command"]
        reply = _reply_variants(table.get(role_key) or table["alice"])
        wake_timer.stop()
        listening["active"] = False
        pet.clear_state_toast()
        # 聊天区要留下「她实际听到的那句话」：低置信 / 截断指令同样是一次用户输入，
        # 只显示角色回应会让人看不出她为什么没听懂。
        win.add_user_message(text)
        api = get_current_api(cfg)
        if api and api.get("api_key"):
            hint = (_NOT_HEARD_HINT.get(kind) or _NOT_HEARD_HINT["command"]).replace("{text}", text)
            prev = _recent_persona_line(role_key)
            if prev:
                hint += f"（你上一次说的是「{prev}」，这次换一种说法，别用一样的开头。）"
            _begin_thinking(role_key)
            _ask_ai(role_key, text, add_user_to_history=False, action_result=hint)
            return
        _ask_ai(role_key, "", add_user_to_history=False, canned=reply)

    def _reply_ambiguous(action, text: str) -> None:
        """同名 / 近似候选时让角色反问；绝不执行，也不让 AI 自己挑一个。"""
        role_key = str(cfg.get("current_role") or "alice")
        labels = []
        for item in (action or {}).get("candidates") or ():
            label = str((item or {}).get("label") or "").strip()
            if label and label not in labels:
                labels.append(label)
        if not labels:
            _reply_not_heard("action", text)
            return
        labels = labels[:3]
        quoted = [f"「{label}」" for label in labels]
        if len(quoted) == 1:
            phrase = quoted[0]
        elif len(quoted) == 2:
            phrase = quoted[0] + "还是" + quoted[1]
        else:
            phrase = "、".join(quoted[:-1]) + "还是" + quoted[-1]
        table = AMBIGUOUS_REPLY.get(role_key) or AMBIGUOUS_REPLY["alice"]
        base = _reply_variants(table)
        reply = (base[0].format(labels=phrase), base[1].format(labels=phrase))
        wake_timer.stop()
        listening["active"] = False
        pet.clear_state_toast()
        win.add_user_message(text)
        api = get_current_api(cfg)
        if api and api.get("api_key"):
            hint = _AMBIGUOUS_HINT.replace("{text}", text).replace("{labels}", phrase)
            prev = _recent_persona_line(role_key)
            if prev:
                hint += f"（你上一次说的是「{prev}」，这次换一种说法，别用一样的开头。）"
            _begin_thinking(role_key)
            _ask_ai(role_key, text, add_user_to_history=False, action_result=hint)
            return
        _ask_ai(role_key, "", add_user_to_history=False, canned=reply)

    def _apply_setting_intent(intent, raw_text: str = "") -> bool:
        """把一条通用设置语音意图落地。

        普通开关 / 选项 / 数值走 `settings_registry.generic_value()` + `win.sync_setting()`，
        **不需要**在 `on_command` 里为每一项写 if/elif；只有确实有副作用的项才按
        `handler_key` 分发（自启、静音、patpat、桌宠固定、音量、侧别、重置、输入模式）。
        以后新增普通设置：注册表加一条、设置页行加同一个 `setting_key`，就自动接通语音与同步。
        """
        spec = settings_registry.get_setting(intent.key)
        if spec is None or not spec.voice:
            _announce_setting("这条设置暂时还不能用语音改")
            return False
        if spec.kind == "toggle" and intent.action == "toggle":
            # 学习到的开关类口令：方向永远按当前状态取反（§3.4.4），再走同一条落地逻辑。
            _toggled = settings_registry.generic_value(cfg, spec, intent)
            intent = settings_registry.SettingIntent(
                spec.key, "set", _toggled, intent.score, intent.text)
        handler = spec.handler_key

        if handler == "mute":
            set_mute_mode(bool(intent.value), from_voice=True,
                          text=raw_text or intent.text)
            return True

        if handler == "autostart":
            from .autostart import disable, enable, is_enabled
            want = bool(intent.value)
            ok, msg = enable() if want else disable()
            actual = is_enabled()
            cfg.setdefault("general", {})["auto_start"] = actual
            save_config(cfg)
            win.sync_setting("auto_start", actual)
            if ok and actual == want:
                _announce_setting(settings_registry.feedback_text(spec, actual), msg)
            else:
                _announce_setting(f"这次没能改好「{spec.title}」", msg or "开机自启没有改成")
            return bool(ok)

        if handler == "patpat":
            value = bool(intent.value)
            pet.set_patpat(value)
            win.sync_setting("patpat_mode", value)
            _announce_setting(settings_registry.feedback_text(spec, value))
            return True

        if handler == "pet_lock":
            value = bool(intent.value)
            pet.set_locked(value)       # 切换回调负责弹提示 / 写 cfg / 同步设置页
            cfg.setdefault("general", {})["lock_pet"] = value
            win.sync_setting("lock_pet", value)
            _announce_setting(settings_registry.feedback_text(spec, value))
            return True

        if handler == "volume":
            value = settings_registry.generic_value(cfg, spec, intent)
            if value is None:
                _announce_setting(f"这次没能改好「{spec.title}」")
                return False
            on_volume_changed(value)    # 落盘 + TTS 增益 + 桌宠菜单 / 设置页两处同步
            _announce_setting(settings_registry.feedback_text(
                spec, cfg.get("volume", value)))
            return True

        if handler == "pet_side":
            value = settings_registry.generic_value(cfg, spec, intent)
            if value is None:
                _announce_setting(f"这次没能改好「{spec.title}」")
                return False
            save_config(cfg)
            win.sync_setting("pet_default_side", value)
            on_pet_side_changed(value)  # 与设置页同一个落地回调：立刻挪过去
            _announce_setting(settings_registry.feedback_text(spec, value))
            return True

        if handler == "pet_reset":
            reset_pet_pos()
            _announce_setting(settings_registry.feedback_text(spec, None))
            return True

        if handler == "input_mode":
            # ★v0.13.4：指令「切换输入模式」只切**当前**输入模式，与设置页「默认输入模式」解耦 ——
            #   **不**写 cfg / 不落盘 / 不同步设置页那一行（那项只决定下次打开软件时的初始模式）。
            #   value 直接取 intent.value（不走 generic_value，免得把值写进 cfg）。
            value = str(intent.value)
            if value not in INPUT_MODES:
                _announce_setting(f"这次没能改好「{spec.title}」")
                return False
            is_text = (value == "text")
            win.set_chat_input_mode(is_text, notify=False)
            _apply_input_mode_state(is_text)
            _announce_setting(settings_registry.feedback_text(spec, value))
            return True

        if handler:
            LOG.warning("设置「%s」声明了未注册的 handler_key=%r，语音未落地",
                        spec.key, handler)
            _announce_setting(f"这次没能改好「{spec.title}」")
            return False

        # 普通项：没有副作用，统一改 cfg / 写盘 / 同步那一行 / 给一句反馈。
        value = settings_registry.generic_value(cfg, spec, intent)
        if value is None:
            _announce_setting(f"这次没能改好「{spec.title}」")
            return False
        save_config(cfg)
        win.sync_setting(spec.key, value)
        _announce_setting(settings_registry.feedback_text(spec, value))
        return True

    def _begin_sleep_reply(text: str, add_user_message: bool = True) -> None:
        """休眠指令后的收尾（2026-12-26 v0.12.2）：按角色设定回一轮 → 完整显示后睡下。

        用户口径：给出休眠指令后**不再接收任何新指令**，并按角色设定进行一轮回复后直接
        进入休眠。流程：置 `sleep_pending`（`on_text` 期间一律忽略输入，含唤醒词）→
        掐掉在途旧回复（若是在她回复途中下的休眠）→ 带 `SLEEP_REPLY_HINT` 让模型按人设
        回一句 → 回复真正显示完（分次 / 语音 / 气泡淡出结束）由 `back_to_listening` /
        `_finish_sleep_pending` 调 `go_idle` 落睡下态。
        """
        if sleep_pending["v"] or asleep["v"]:
            return
        _abort_reply_inflight()      # 若在回复途中说了休眠：先作废旧回复（含语音 / 气泡 / 分次）
        sleep_pending["gen"] += 1
        sleep_pending["v"] = True
        gen = int(sleep_pending["gen"])
        key = str(cfg.get("current_role") or "alice")
        if add_user_message:
            win.add_user_message(text)
        wake_timer.stop()
        listening["active"] = False
        pet.clear_state_toast()
        pet.set_state(State.THINKING.value)
        win.set_status(State.THINKING)
        _name = cfg["roles"][key]["name"]
        thinking_ui["pending"] = True
        QTimer.singleShot(1500, lambda: _show_thinking_delayed(_name))
        # ★超时兜底：模型 / 网络异常一直不回来时，也不能把她永远卡在「不接指令、又没睡下」。
        QTimer.singleShot(SLEEP_REPLY_TIMEOUT_MS, lambda g=gen: _finish_sleep_pending(g))
        # `add_user_to_history=add_user_message`：语义触发那条路老师原话已经进过历史（别写两遍），
        # 用 `keep_memory=True` 沿用同一轮记忆选择（与 `_learned_trigger_fail` 同口径）。
        _ask_ai(key, text, add_user_to_history=bool(add_user_message),
                keep_memory=not bool(add_user_message),
                look_enabled=False, hands_context=SLEEP_REPLY_HINT,
                learn_enabled=False, trigger_enabled=False)

    def _execute_local_control(intent: str, text: str,
                               add_user_message: bool = True) -> bool:
        """本地控制意图的统一落地（2026-12-22 v0.12.0：从 on_command 抽出，语义触发复用同一套）。

        返回 True = 已处理；False = 这个 intent 不归这里管。
        `add_user_message=False` 给「模型语义触发」用：老师原话早就在聊天区显示过，别重复。
        """
        if intent == "live_off":
            _voice_live_off(text, add_user_message=add_user_message)
            return True
        if intent == "live_on":
            _voice_live_on(text, add_user_message=add_user_message)
            return True
        if intent == "hands_stop":
            _hands_stop_by_user(text, add_user_message=add_user_message)
            return True
        if intent == "sleep":
            # ★2026-12-26（v0.12.2）：不再立刻 `go_idle` —— 先按角色设定回一轮，显示完再睡下。
            _begin_sleep_reply(text, add_user_message=add_user_message)
            return True
        if intent in ("mute_on", "mute_off", "mute_toggle"):
            if add_user_message:
                win.add_user_message(text)
            if intent == "mute_on":
                set_mute_mode(True, from_voice=True, text=text)
            elif intent == "mute_off":
                set_mute_mode(False, from_voice=True, text=text)
            else:
                # 2026-12-20：学习口令可映射到「开关」（如「安静开关」）；内置
                # 「开关静音模式」也会命中这里。方向 = 当前状态取反。
                set_mute_mode(not mute_mode_on(), from_voice=True, text=text)
            wake_timer.start(WAKE_TIMEOUT_MS)  # 保持聆听，接着还能继续下指令
            return True
        if intent in ("power_save_on", "power_save_off", "power_save_toggle"):
            if add_user_message:
                win.add_user_message(text)
            if intent == "power_save_on":
                if pet.is_power_save():
                    _announce_setting("防遮挡模式已经开着了", system_text="")
                elif pet.set_power_save(True):
                    # 系统提示已由 pet 的切换回调落下；这里只补角色回执。
                    _announce_setting("已进入防遮挡模式", system_text="")
                else:
                    _announce_setting("这个角色暂时没有防遮挡形态")
            elif intent == "power_save_off":
                if not pet.is_power_save():
                    _announce_setting("防遮挡模式已经关着了", system_text="")
                elif pet.set_power_save(False):
                    _announce_setting("已退出防遮挡模式", system_text="")
                else:
                    _announce_setting("这次没能退出防遮挡模式")
            else:
                want = not pet.is_power_save()
                if pet.set_power_save(want):
                    _announce_setting(
                        "已进入防遮挡模式" if want else "已退出防遮挡模式",
                        system_text="")
                else:
                    _announce_setting("这个角色暂时没有防遮挡形态")
            wake_timer.start(WAKE_TIMEOUT_MS)
            return True
        return False

    def on_command(text: str, danger_intent: str | None = None):
        _note_user_interaction()
        # 手（2026-12-18）：一句新的话 = 新的一轮 —— 上一条手部任务若还没结束就作废
        # （token 改变 ⇒ 在途结果丢弃；记录也不留给这一轮）。
        try:
            if hands_task.active or hands_task.busy:
                hands_task.cancel("cancelled")
                hands_task.records = []
                hands_task.stop_reason = ""
            _hands_invalidate_screen()      # 新的一轮：旧的屏幕画面坐标作废
        except (NameError, AttributeError):
            pass
        from .tools import (
            cancel_pending_danger,
            check_permission,
            detect_action,
            execute_action,
            is_danger,
            pending_danger,
            uncertain_action,
        )

        pd = pending_danger()
        if pd:
            # 倒计时窗口：只认「取消 / 立即执行」。`on_text` 已经在最前面挡过一次；
            # 这里再判一次，防止 on_command 被其它入口直接调用时绕过闸门。
            intent = danger_intent or danger_commands.classify_danger_command(
                text, danger_wake_words)
            if intent is None:
                return
        else:
            intent = danger_intent

        if intent == danger_commands.RUN_NOW:
            from .tools import run_pending_danger_now
            label = run_pending_danger_now()
            if not label:
                # 定时器已经到点执行 / 排程被别处撤掉：不误报「已立刻执行」。
                danger_ui["label"] = None
                win.set_notice("")
                win.hide_danger_countdown()
                rearm_listening()
                return
            _abort_reply_inflight()
            danger_ui["label"] = None
            win.set_notice("")
            win.hide_danger_countdown()
            win.add_user_message(text)
            win.add_system_message(f"已立刻执行「{label}」，不再等待倒计时。")
            wake_timer.start(WAKE_TIMEOUT_MS)
            return

        action = None
        if not pd:
            # ★2026-12-26（v0.12.1）：老师这句话如果是在教 / 改 / 忘口令（或自建功能），
            #   先用代码侧封闭句式确定性落地（不赌模型一定输出标记）；解析不出再走原链路。
            _learn_role = str(cfg.get("current_role") or "alice")
            if _try_forget_from_text(_learn_role, text):
                wake_timer.start(WAKE_TIMEOUT_MS)
                return
            if _try_teach_from_text(_learn_role, text):
                wake_timer.start(WAKE_TIMEOUT_MS)
                return
            # 静音 / 防遮挡 / 休眠这类本地控制只在「没有危险排程」时认；倒计时期间其他话一律忽略。
            # ★`rev76`：判定走注册表（动词 + 同义词 + 阈值），不再用 `w in text` 的子串匹配。
            #   必须早于 `detect_action`：否则「打开静音模式」会被当成打开某样东西去搜索兜底。
            control = command_registry.match_control(text, danger_wake_words)
            # ★2026-12-20：内置没命中时问「学习到的口令」（记忆 / 知识卡 / 账本）。
            #   例如记忆里学过「变大变小」= 开关防遮挡 → 命中同一个本地控制分支。
            #   内置优先：学习来的说法不能覆盖写死的指令。
            if control is None:
                control = _learned_control_for(text)
                # ★2026-12-22（v0.11.1）：旧账本可能把「想看抖音」学成了「开始实时看」（模型从旧
                #   提示词的固定清单里挑了最像的）。实时视觉开关不能吞掉句子里**明确的打开目标**：
                #   原句 detect_action 得到强打开动作时，让给后面的打开分支去真正执行。
                if control is not None and control.intent in ("live_on", "live_off"):
                    _explicit_act = _explicit_open_action(text)
                    if _explicit_act is not None:
                        LOG.info("学习口令是实时看类（%s），但原句有明确打开目标（%s）⇒ 按打开执行",
                                 control.intent, _explicit_act.get("type"))
                        control = None
            if control is not None:
                # ★2026-12-22（v0.12.0）：本地控制落地统一走 `_execute_local_control`
                #   （语义触发复用同一套；内置词 / 学习词共用，行为不变）。
                if _execute_local_control(control.intent, text):
                    return
            # 通用设置（分段回复、patpat、桌宠固定、音量、侧别、重置……）：声明式注册表。
            # ★必须早于 `detect_action`：「打开分段回复」否则会被当成「打开某样东西」去搜索。
            # 普通项不需要在这里逐项写分支 —— 注册表给出意图，`_apply_setting_intent` 统一落地。
            setting_intent = settings_registry.match_setting_command(
                text, danger_wake_words)
            # ★2026-12-21：内置设置没命中 → 学到的设置口令（内置优先，排在 detect_action 前）。
            if setting_intent is None:
                setting_intent = _learned_setting_for(text)
            if setting_intent is not None:
                win.add_user_message(text)
                _apply_setting_intent(setting_intent, text)
                wake_timer.start(WAKE_TIMEOUT_MS)
                return
            # ★2026-12-21（方案 §4.2）：角色自建功能 L1 宏（在 intent / setting 之后，先于视觉 / detect_action）。
            learned_feature = _learned_feature_for(text)
            if learned_feature is not None:
                win.add_user_message(text)
                _run_learned_feature(str(cfg.get("current_role") or "alice"),
                                     learned_feature, text)
                wake_timer.start(WAKE_TIMEOUT_MS)
                return
            # ★2026-12-22（v0.11.1）：学到的「打开某样东西」口令（`想看抖音 | 打开抖音`）——
            #   排在视觉 / detect_action 前，命中后直接作为 action 走下面的权限 / 打开流程。
            if action is None:
                action = _learned_action_for(text)
            # ★视觉（2026-12-17，§4.2）：明说要看屏幕的本地识别 —— 必须排在 `detect_action` 之前。
            #   「看看桌面」不命中（对象只认屏幕 / 显示器），仍然走原来的列目录。
            zoom_req = None
            look_req = None
            if action is None:
                zoom_req = vision.is_zoom_request(text)
                look_req = None if zoom_req else vision.match_look_request(text)
                if zoom_req or look_req is not None:
                    wake_timer.stop()
                    listening["active"] = False
                    pet.clear_state_toast()
                    pet.set_state(State.THINKING.value)
                    win.set_status(State.THINKING)
                    win.add_user_message(text)
                    _role_cur = str(cfg.get("current_role") or "alice")
                    _name_cur = _role_name(_role_cur)
                    thinking_ui["pending"] = True
                    QTimer.singleShot(1500, lambda: _show_thinking_delayed(_name_cur))
                    _perform_explicit_look(_role_cur, text, look_req, zoom=zoom_req)
                    return
            if action is None:
                try:
                    action = detect_action(text, danger_wake_words)
                except Exception:  # noqa: BLE001
                    LOG.exception("动作识别失败（按无动作继续）")
                    action = None
            # 同名 / 近似候选：让角色反问，不执行、不交给 AI 自己挑一个。
            # 必须早于「疑似指令」判定：歧义是明确解析结果，不是没听清。
            if action and action.get("type") == "ambiguous":
                LOG.info("动作存在歧义，已让角色反问：%r -> %s", text,
                         [c.get("label") for c in action.get("candidates") or ()])
                _reply_ambiguous(action, text)
                return
            # 有明确目标的动作优先；只有没有动作或退化成通用搜索时，才判“疑似指令”。
            if not _is_strong_action(action):
                uncertain_ctl = command_registry.uncertain_control(
                    text, danger_wake_words, resolved_action=action)
                if uncertain_ctl is not None:
                    LOG.info("疑似本地控制指令但置信不足，已用角色台词回应：%r（%s %.2f）",
                             text, uncertain_ctl.intent, uncertain_ctl.score)
                    _reply_not_heard("command", text)
                    return
                uncertain_setting = settings_registry.uncertain_setting_command(
                    text, danger_wake_words)
                if uncertain_setting is not None:
                    LOG.info("疑似设置指令但置信不足，已用角色台词回应：%r（%s）",
                             text, uncertain_setting.key)
                    _reply_not_heard("command", text)
                    return
                if uncertain_action(text, danger_wake_words):
                    LOG.info("疑似打开指令但置信不足，已用角色台词回应：%r", text)
                    _reply_not_heard("action", text)
                    return

        cancelled = None
        canned = None
        if intent == danger_commands.CANCEL:
            label = cancel_pending_danger()
            if not label:
                # 定时器已经到点 / 排程已消失：不误报「已取消」。
                danger_ui["label"] = None
                win.set_notice("")
                win.hide_danger_countdown()
                rearm_listening()
                return
            _abort_reply_inflight()
            cancelled = label
            danger_ui["label"] = None  # 防止 tick 的「已执行」收尾提示误报
            win.set_notice("")
            win.cancel_danger_countdown()  # 弹窗转**红色取消态**（保持 1.5s 再自己淡出）
            win.hide_danger_countdown()    # 红色态下是空操作：别让下面这行把它当场收掉
            win.add_system_message(f"已中止「{cancelled}」，没有执行。")
            # ★用户 2026-10-18 口径：「取消」要照常让角色回一句 ⇒ 这里**不 return**，
            #   继续走下面的普通 AI 分支（action_result 会带 [已取消]）。
        # 普通指令：进入思考，异步调用 DeepSeek
        wake_timer.stop()
        listening["active"] = False
        # 她开始答话了 = 不再「等指令」，常驻提示收掉（「已唤醒」那种事件提示还留着，
        # 这一轮说完由 back_to_listening() 把「待机中」挂回来）。
        pet.clear_state_toast()
        pet.set_state(State.THINKING.value)
        win.set_status(State.THINKING)
        # 先弹出用户消息
        win.add_user_message(text)
        # 分流：撤销 → 取消说明；查询类先执行取结果；危险级排入延迟队列；打开类暂存等语音同步执行
        action_result = None
        pending_action["action"] = None
        try:
            if cancelled:
                action_result = (
                    f"[已取消] 老师要求中止，原定要执行的「{cancelled}」已撤销、没有执行。"
                )
            else:
                if action:
                    ok, reason = check_permission(action, text)
                    if not ok:
                        # ★★被白名单挡住（2026-10-02 用户点三）：**分两路**走。
                        #   ① 技术原文（`[权限拦截] 路径…`）**只进日志** —— 它以前是被直接塞给
                        #      模型复述的，"权限拦截 / 白名单 / 路径"这些词就是这么漏到
                        #      用户眼前的（模型转述 = 二次传话，没人能保证她不照念）。
                        #   ② 模型拿到的是 `PERMISSION_DENIED_HINT`：一句让她**按设定说人话**
                        #      的结果说明（"我不太清楚…去权限管理里添加"）。
                        #   ③ 界面另出一条**可点**的灰字（"去添加" → 权限管理页）——
                        #      这才是用户要的"出路"：以前只告诉老师"被拦了"，不说去哪加。
                        LOG.info("动作被权限拦截（原文只进日志）：%s", reason)
                        action_result = PERMISSION_DENIED_HINT
                        win.notify_permission_denied()
                    elif is_danger(action):
                        # 危险级：排入延迟队列，期间可说「取消」中止。回复**走固定文案**（不经 AI）——
                        # 「任务执行中…」/「ミッション実行中…」既快又不会被模型改写语义；
                        # 倒计时弹窗会跟着这句回复**同刻**弹出来（见 `sync_danger_card`）。
                        execute_action(action, text)
                        canned = DANGER_REPLY
                    elif action.get("type") in ("list_dir", "query_info"):
                        # 查询类：先执行，结果交给 AI 回应（如"桌面上有XX文件"）
                        action_result = execute_action(action, text)
                    else:
                        # 打开类：暂存，等语音开始播放时同步执行
                        pending_action["action"] = action
                        # ★★2026-09-30（用户报「打开文件夹/网站时会说『不清楚』却照样执行」）：
                        #   这一支**现在还没执行**，所以以前 `action_result` 是 None —— 模型手里
                        #   只有老师那句话，就自己发挥（常答成"爱丽丝不太清楚…"），而动作其实
                        #   照做（`_run_pending_action` 在语音开场时执行）⇒ **言行不一致**。
                        #   这里把"马上要做什么"如实交给模型（见 `_pending_action_hint`）。
                        #   ★执行时机**没有变**（仍是语音开场时同步执行），也不是放宽权限。
                        action_result = _pending_action_hint(action)
                        # 「打开软件」→ 桌宠进入防遮挡形态待机，免得压住刚打开的窗口
                        # （用户要求）。权限已在上一步校验通过，这里只是提前把桌宠让开。
                        if action.get("type") == "open_app":
                            pet.set_power_save(True)
        except Exception:
            action_result = None
            pending_action["action"] = None
        # 「正在思考...」提示延迟 1.5 秒后出现（微信式：先消息、后提示）；若 AI 已回复则跳过
        name = cfg["roles"][cfg["current_role"]]["name"]
        thinking_ui["pending"] = True
        QTimer.singleShot(1500, lambda: _show_thinking_delayed(name))
        # ★视觉（2026-12-17，§4.3）：普通用户轮也要把「需要时可以要求看屏幕」的提示带上
        #   （由 `_ask_ai` 再按 视觉开着 / API 支持 / 没睡着 / 非固定回复 四道门夹一次）。
        #   漏传这个 True 的话，模型永远不会输出【看屏幕】—— 只有明说「看看屏幕」才截图。
        # ★手（2026-12-18）：所有入口走**同一个**判断函数 `hands_safety.start_allowed`：
        #   开关关着 / 睡下了 / 正在说话或有回复在进行 / 系统不支持 ⇒ 不带「可以操作窗口」提示。
        _hands_start_ok, _hands_why = hands_safety.start_allowed(
            cfg, asleep=asleep["v"],
            busy=bool(round_busy["v"] or split_ui["split"] or bubble_ui["active"]))
        _ask_ai(cfg["current_role"], text, action_result=action_result, canned=canned,
                look_enabled=True, hands_hint=bool(_hands_start_ok))

    def on_text(text: str, *, from_ui: bool = False):
        text = (text or "").strip()
        if not text:
            return
        # ★★2026-12-28（v0.13.0）：打字输入期间**语音输入全停** —— 麦克风来的（唤醒词 / 指令 /
        #   「别看了」/「住手」）一律整段丢弃；只有输入框提交（`from_ui=True`）能进主流程。
        if text_mode["v"] and not from_ui:
            return
        # 实时视觉：任何非空的话都算「有互动」（§5.5）；「别看了」任何情况下都有效（§5.8 / §5.6）——
        # 所以放在危险倒计时、分次禁听、睡眠这几道门之前，直接拦。
        _note_user_interaction()
        _early_ctl = command_registry.match_control(text, danger_wake_words)
        if _early_ctl is None:
            # 2026-12-20：学到的口令也认「别看了 / 住手」；log_hit=False 防重复命中日志
            _early_ctl = _learned_control_for(text, log_hit=False)
        if _early_ctl is not None and _early_ctl.intent == "live_off":
            _voice_live_off(text)
            return
        # 手（2026-12-18，方案 §6.6）：「住手 / 停手 / 别动了」任何情况下都有效（含睡着时）——
        # 放在危险倒计时、分次禁听、睡眠这几道门之前，直接拦。
        if _early_ctl is not None and _early_ctl.intent == "hands_stop":
            _hands_stop_by_user(text)
            return
        # ★2026-10-18（`rev75`）：危险操作倒计时期间是**危险指令独占窗口** ——
        #   只认「取消 / 立即执行」，其余识别结果在这里就丢掉（不写用户消息、不进历史、
        #   不调 AI、不执行动作）。必须放在 `_split_speaking()` 和唤醒词判断**之前**：
        #   否则她正在说话 / 不在聆听态时，用户说的「取消」会被后面两道门挡掉。
        from .tools import pending_danger
        if pending_danger():
            intent = danger_commands.classify_danger_command(text, danger_wake_words)
            if intent is not None:
                on_command(text, danger_intent=intent)
            return
        # ★★分次输出期间**一律不处理**（含唤醒词）—— 方案 §9.2 的「完全禁死」。
        #   麦克风是**常开**的（`listening["active"]` 只是「这一刻在不在等指令」的标记），
        #   所以光把 `listening["active"]` 按住是不够的：下面那道门是
        #   `if listening["active"] or key`，只要用户说的话里含**唤醒词**就照样会
        #   `on_command` ⇒ 在分次中途触发第二次思考与输出（正是要防的那件事）。
        #   ⇒ 守卫必须放在**最前面**，把「唤醒词穿透」这条单独堵掉。
        if _split_speaking():
            return
        # ★2026-12-26（v0.12.2）：休眠指令已经给出 ⇒ 在她按人设回完那一句、真正睡下之前
        #   （`sleep_pending`）任何话都不接（含唤醒词）。「别看了 / 住手」两道紧急控制
        #   在上面已经拦过；睡下之后仍按原口径（只认唤醒词，见下面的唤醒流程）。
        if sleep_pending["v"]:
            return
        # ★2026-12-26（v0.12.2，用户报的 bug）：她正在回复（思考 / 合成 / 语音播放 /
        #   说话态 / 分次 / 聊天界面或贴图气泡还在显示）⇒ 新说的话**不接收、不打断、
        #   不另开一轮**（旧行为：静音模式一开场就接回聆听；带唤醒词还会穿透
        #   `listening["active"] or key`；气泡翻页期间聆听也早已接回 ⇒ 直接开下一轮）。
        #   唯一例外：休眠指令属于控制类收尾 —— 仍要认（作废当前回复 → 按人设回一句 → 睡下）。
        if _reply_in_progress():
            if _early_ctl is not None and _early_ctl.intent == "sleep":
                on_command(text)
            return
        key, word = match_wake_word(text)
        # ★★★唤醒流程成立的条件是「**还没醒**」（`awake` 的含义见它的定义处），
        #   而**不是**「此刻不在聆听」。两者差别就是「反复被唤醒」这个 bug：
        #   她思考 / 说话的整段时间里 `listening["active"]` 都是 False，改之前
        #   那几秒里再喊一次唤醒词就会**又**走一遍下面这一整套（又弹「已唤醒」、
        #   又落系统消息、又主动打招呼）。
        if key and not awake["v"]:
            switch_role(key)
            # 唤醒 = 解除「睡下」。**必须先于 `on_command`** —— 否则她醒来后
            # 第一轮回复的收尾会被 `rearm_listening` 的 asleep 守卫吃掉，
            # 变成「叫醒了却只答一句、之后又聋了」。
            asleep["v"] = False
            awake["v"] = True
            listening["active"] = True
            # 两层一起下：事件先盖在常驻状态上，2s 后淡出、自然露出「待机中…」。
            # （她要是接着就答话，on_command / back_to_listening() 会接管这两层。）
            pet.set_state_toast("正在看屏幕" if live["active"] else "待机中", dots=True)
            pet.flash_toast("已唤醒")
            pet.set_state(State.LISTENING.value)
            win.set_status(State.LISTENING)
            win.add_system_message(f"已唤醒：{cfg['roles'][key]['name']}")
            # 去掉唤醒词本身后，剩余内容去标点判断是否真有指令
            rest = strip_punct(text.split(word, 1)[-1])
            if rest:
                on_command(text)
            else:
                # 只喊了唤醒词：**一定要回应**，但开场问不问候由 `wake_flavor()` 定
                # （用户口径 2026-10-16：整点窗口必问候、其余按 2:7 抽 —— **不是每次都问好**）。
                wake_timer.stop()
                # （`listening["active"]` 这里要置回 False：她转入思考，不再「等指令」）
                listening["active"] = False
                pet.clear_state_toast()   # 转思考：常驻提示收掉（「已唤醒」事件还留着）
                pet.set_state(State.THINKING.value)
                win.set_status(State.THINKING)
                # 「思考中」提示延迟 1.5 秒出现（先"已唤醒"消息，后思考提示）
                gname = cfg["roles"][key]["name"]
                thinking_ui["pending"] = True
                QTimer.singleShot(1500, lambda: _show_thinking_delayed(gname))
                # 唤醒这一轮：提示词**轮转换角度 + 回带上次那句**（见 `wake_greeting_prompt`）。
                # 修的是用户 2026-09-30 报的「初次唤醒太单调、出现重复同一句话」——
                # 招呼不进历史（`add_user_to_history=False`），所以必须**主动把上次那句喂回去**，
                # 否则模型在完全相同的上下文里会稳定地给出同一句。
                # ★`rev70`：先判档（问候档 / 普通档）—— **完全 1 : 1 随机**、与时间无关；
                #   **两档都要回应**，只是提示词不同。
                wake_now = datetime.datetime.now()
                greet = wake_flavor()
                _ask_ai(
                    key,
                    wake_greeting_prompt(greet_ui["last"], greet_ui["index"], wake_now, greet=greet),
                    add_user_to_history=False,
                    is_greeting=True,
                )
                greet_ui["index"] += 1
            return
        # ★★2026-11-16：首次唤醒招呼已经发起、但还没有任何可见回复时，**纯唤醒词**
        #   只是在催同一个回复，不能再开一轮 AI（否则会 abort 第一轮、多写一条用户消息，
        #   并触发多次回复）。第一段文字出现后这条守卫自动失效。
        if key and should_ignore_wake_repeat(
                awake["v"], greet_ui["awaiting_visible"], stream_ui["bubble"]):
            clean = strip_punct(text)
            if not clean.replace(strip_punct(word), ""):
                LOG.info("首次招呼尚未出现，忽略重复唤醒词：%r", text)
                return
        # 已唤醒（聆听中）：唤醒词**不再有特殊含义**，一律当普通说话。
        # ★两条路都走 `on_command`，但**进入条件不同**，别图省事合并成只看 `awake`：
        #   · 在聆听（`listening["active"]`）：**任何**话都当普通说话 —— 含只喊唤醒词。
        #     ★改之前这一支会把「纯唤醒词回声」**吞掉**（只把超时重新计时）。用户
        #       2026-09-27 明确要求「再识别到唤醒词则正常交流」，所以现在连只喊名字也发出去。
        #   · 不在聆听、但醒着（她正在思考 / 说话）：**只有唤醒词**当普通话说，其余照旧
        #     丢弃 —— 那几秒是她的「说话时间」，不能变成谁出声都插一嘴。
        if listening["active"] or key:
            on_command(text)

    # ---- 聊天输入区：语音 / 打字切换（2026-12-28，v0.13.0；docs/02 §75）----

    def _text_mode_listening_ui() -> None:
        """把角色切到「被唤醒、聆听中」。

        用户口径：切到打字输入后只切状态 —— **不弹「已唤醒」、不主动问候、不调模型**。
        正在回复 / 休眠收尾时只记状态，不去覆盖界面（由那一轮自己的收尾把姿态接回来）。
        """
        asleep["v"] = False
        awake["v"] = True
        listening["active"] = True
        wake_timer.stop()
        if sleep_pending["v"] or _reply_in_progress():
            return
        pet.set_state_toast("正在看屏幕" if live["active"] else "待机中", dots=True)
        pet.set_state(State.LISTENING.value)
        win.set_status(State.LISTENING)

    def _apply_input_mode_state(is_text: bool) -> None:
        """按输入模式切换主流程状态（界面里的输入条由调用方负责同步）。"""
        if is_text:
            text_mode["v"] = True
            _text_mode_listening_ui()
            LOG.info("切到打字输入：语音输入停用，角色进入被唤醒 / 聆听中")
            return
        text_mode["v"] = False
        LOG.info("切回语音输入")
        if asleep["v"] or sleep_pending["v"]:
            return
        # 切回语音后保持「已唤醒、聆听中」（不用再喊唤醒词）；1 分钟无指令才回待机
        awake["v"] = True
        listening["active"] = True
        if not _reply_in_progress():
            wake_timer.start(WAKE_TIMEOUT_MS)

    def on_input_mode_changed(is_text: bool) -> None:
        """界面切到打字输入 / 切回语音输入（`win.set_input_mode_cb` 注入）。

        ★v0.13.4：只切**当前**输入模式（主流程状态由 `_apply_input_mode_state` 负责），
        **不**写 `general.input_mode`、**不**改设置页「默认输入模式」那一行 —— 那一项
        只作用于每次打开软件时的输入模式。
        """
        is_text = bool(is_text)
        _apply_input_mode_state(is_text)

    def on_typed_text_submit(text: str) -> bool:
        """输入框提交（回车 / 点发送键；`win.set_text_submit_cb` 注入）。

        返回 True ⇒ 界面清空输入框并保持焦点（留在打字态）；
        返回 False ⇒ 界面弹提示「角色回复中，请稍候」、保留文字（与语音同规矩：回复中不接新话）。
        """
        t = (text or "").strip()
        if not t:
            return False
        if sleep_pending["v"] or _reply_in_progress():
            return False
        # 一句「休息吧」把自己送去睡了之后再打字：先把角色叫回「被唤醒、聆听中」
        if asleep["v"] or not awake["v"] or not listening["active"]:
            _text_mode_listening_ui()
        on_text(t, from_ui=True)
        return True

    win.set_input_mode_cb(on_input_mode_changed)
    win.set_text_submit_cb(on_typed_text_submit)

    def on_tts_done(seq: int = 0):
        if seq and seq != stream_ui["seq"]:
            return
        back_to_listening()

    # ★`rev76`：麦克风回调在**后台线程**，这里先经 Qt 信号切回主线程，再把碎片喂给
    #   `UtteranceAssembler`（它没有锁，只能在主线程用）。100ms 的 flush 定时器负责把
    #   「等够 merge_window 仍没有后半句」的缓存派发出去，避免一句话永远卡在 pending。
    assembler = UtteranceAssembler(merge_window=0.6)

    def on_asr_chunk(chunk: str):
        for line in assembler.feed(chunk):
            on_text(line)

    def flush_asr():
        for line in assembler.flush():
            on_text(line)

    # 早期识别到的文本由收件箱先攒着；处理器一就绪就按序补投（启动期唤醒词不丢）。
    asr_inbox.set_handler(on_asr_chunk)
    asr_flush_timer = QTimer()
    asr_flush_timer.setInterval(100)
    asr_flush_timer.timeout.connect(flush_asr)
    asr_flush_timer.start()
    reply_bridge = _ReplyBridge()
    reply_bridge.reply_ready.connect(on_ai_reply)
    tts_ready_bridge = _TtsReadyBridge()
    tts_ready_bridge.ready.connect(on_tts_ready)
    tts_done_bridge = _TtsDoneBridge()
    tts_done_bridge.done.connect(on_tts_done)
    # 整段回复（流水线）两条回传：开场（文字与声音同刻出现）+ 整段就绪（写历史）
    speak_start_bridge = _SpeakStartBridge()
    speak_start_bridge.started.connect(on_speak_started)
    # 非流式回退路径的开场（文字与声音同刻；后续段走计时器链）
    tts_reveal_bridge = _TtsRevealBridge()
    tts_reveal_bridge.reveal.connect(on_tts_reveal)
    reply_done_bridge = _ReplyDoneBridge()
    reply_done_bridge.done.connect(on_reply_done)
    # 分次输出：音频播到段边界时从**工作线程**回主线程把下一段文字冒出来（方案 §13.4）
    split_seg_bridge = _SplitSegBridge()
    split_seg_bridge.seg.connect(on_split_boundary)

    # ---- 记忆与遗忘（2026-12-16）----
    # 后台抽取 / 巩固线程只通过这个桥把**字符串**发回主线程显示成系统消息；
    # 其余失败一律只写日志，绝不影响对话主流程。
    def on_memory_notice(text: str) -> None:
        win.add_system_message(str(text))

    memory_notice_bridge = _MemoryNoticeBridge()
    memory_notice_bridge.notice.connect(on_memory_notice)
    memory_manager = MemoryManager(cfg, notify=memory_notice_bridge.notice.emit)
    # 空闲 10 分钟以上 → 巩固（方案 §4.7 ③）。每次真实用户消息重新计时（`_touch_memory_idle`）。
    memory_idle_timer = QTimer()
    memory_idle_timer.setSingleShot(True)
    memory_idle_timer.setInterval(IDLE_CONSOLIDATE_MS)

    def _on_memory_idle() -> None:
        try:
            _key = str(cfg.get("current_role") or "alice")
            memory_manager.consolidate(_key)
        except Exception:  # noqa: BLE001
            LOG.debug("空闲巩固触发失败已忽略", exc_info=True)

    def _touch_memory_idle() -> None:
        memory_idle_timer.start()

    memory_idle_timer.timeout.connect(_on_memory_idle)

    # ★★上屏顺序（2026-10-16 第二十三批 `rev67`）：**凡是会改可见性的启动逻辑，一律排在
    #   `win.show()` / `pet.show()` 之前**。真机实测（本机 Windows、普通启动、单位 s）：
    #     `win.show()` 0.510 调用 → 0.579 就**画完第一帧**（主窗口是**在 `show()` 内部同步画**
    #     的），而提示区那时还没摆（`show_startup_notices()` 排在 `main()` 最末）⇒ 用户看到的
    #     就是「窗口先出来、标题栏下方那条提示晚 0.4~1s 才补上」；桌宠贴图同样晚 0.42s
    #     （0.605 `show()` → **1.005** 才首次 `paintEvent`，它得等事件循环）。
    #   ⇒ 顺序固定为「启动消息 → 静音闸门 → 提示区 → 上屏」，三样东西**同一帧**出现。
    #   ⚠️别把这段挪回 `win.show()` 之后 —— 那不是"少走一步"，是**肉眼可见的错帧**。
    # **刻意不挂「休眠中」提示**：冷启动 / 开机自启不是「用户让她睡下」，一上来就顶个
    # 提示反而吵。「休眠中」只在 go_idle()（说了「休息吧」/ 唤醒超时）那一刻弹。
    # 桌宠进入休眠（待机）状态：只播待机帧，等唤醒词把它叫醒；麦克风仍在监听唤醒词
    # ★v0.13.2：启动按「默认输入模式」初始化聊天输入区（`general.input_mode`，默认 voice）。
    #   默认是文字输入 ⇒ 输入条直接展开在打字态、主流程进入打字态（语音输入停用、角色被唤醒聆听中）。
    #   ⚠️排在 `silent_boot` 之前：开机自启（收在托盘）时仍要显示「待机」姿态，别被聆听姿态盖掉。
    if default_input_mode(cfg) == "text":
        win.set_chat_input_mode(True, notify=False)
        _apply_input_mode_state(True)
    if silent_boot:
        pet.set_state(State.IDLE.value)
        win.set_status(State.IDLE)
        win.add_system_message(
            "已开机自启：主界面收在托盘里（点托盘图标可打开），"
            f"喊「{cfg['roles'][role_key]['name']}」唤醒我～"
        )
    if healed:
        win.add_system_message(f"开机自启的启动路径已自动更新为新位置：{healed_cmd}")

    # ---- 音色克隆模型缺失 ⇒ 启动即静音（2026-09-22）----
    # 与设置页里那条「静音滑块锁死在开」是**同一个规则**（docs/01 F7 / docs/02 §22.5），
    # 这里只是让它在「从没打开过设置页」的情况下也生效：没有模型时合成必然失败，
    # 与其让她默默一声不出（用户只会以为软件坏了），不如直接进静音模式 ——
    # 回复更快，界面上也说得清。模型就位时这一段什么都不做（静音仍按老规则从「关」开始）。
    def _apply_model_gate():
        from . import voice_model
        if voice_model.is_installed(cfg):
            win.refresh_health()          # 让自检拿到「模型就位」这个事实
            return
        cfg.setdefault("general", {})["mute_mode"] = True
        win.sync_mute_mode(True)
        win.add_system_message(
            "没有找到音色克隆模型，已自动进入静音模式（回复只输出中文、不出声）。"
            "可在「设置 → 通用设置 → 语音模型」里查看状态。"
        )
        win.refresh_health()              # 刚被判进静音 ⇒ 自检那条要跟着变

    # ★静音闸门**必须排在提示区之前**（判据在 `tests/smoke_health.py`）：没装模型时这一步会
    #   就地切进静音，先摆提示的话会摆出一句与现状不符的话（说"静音模式已关闭"）。
    _apply_model_gate()

    # ★★提示区（2026-10-02 改口径）：白名单那条常显 + 语音那条启动时显示一次（5s 倒计时）。
    #   ★它与下面那句「未提供API」不冲突：那条走聊天区，这条走标题栏下方，互不覆盖。
    #   ★★必须摆在 `win.show()` **之前**（见本节抬头）：它内部**第一次** `row.setVisible(True)`
    #     还要吃一次 Qt 的进程级一次性开销（本机实测 **0.40s**，第二次 0.0002s）——
    #     放在 show 之后，这 0.4s 就正好变成用户眼里的「提示区迟到」。
    win.show_startup_notices()

    # 先显示窗口和桌宠（不等语音识别初始化，避免启动慢）
    if silent_boot:
        # 开机自启：**不弹主界面**，只把桌宠放到桌面上（托盘点一下才打开窗口）
        win.hide()
    else:
        win.show()
        # ★2026-10-02（用户点六）：**初次打开**（`config.json` 还不存在）时问一句
        #   「要不要现在装语音模型」—— 旧口径那个「使用引导卡」不再自动弹了
        #   （用户点一改口径：没配 API 只走聊天区那条灰字提示）。
        #   ★★它是**非阻塞**的（`ModelSetupDialog.show_setup` 走 `open()` 而不是 `exec()`）：
        #     `exec()` 会在这里嵌一个模态事件循环，`main()` 就再也回不去了 ——
        #     那些「真跑一次 main()」的探针（boot_probe / reply_probe…）会直接挂到硬超时。
        #   ★延后 600ms：先把主窗口画出来，别一开机就糊一张弹窗在屏幕上。
        if first_launch:
            QTimer.singleShot(600, win.show_model_setup)
        # ★2026-10-02（用户点一）：**当前角色**还没有可用 API ⇒ 聊天区出一句灰字。
        #   判据走 `health.check_api`（与一键自检同一份），别在这里自己翻 cfg。
        #   ★延后 200ms：让主窗口先把手上的启动消息（开机自启 / 路径自愈）落完，
        #     这句提示排在最后，用户第一眼看到的是它。
        if health.check_api(cfg).level == health.LEVEL_FAIL:
            QTimer.singleShot(200, lambda: win.add_system_message(
                "当前未提供API，请在「管理API」界面中添加新的API KEY"))

    # ★侧别取 cfg（`general.pet_default_side`）：与「重置角色位置」共用同一个函数、同一个真值
    pet.move(*pet_default_pos(pet, pet_default_side(cfg)))

    pet.show()
    # ★ 开机自启这条路：登录早期桌面 / 外壳还没稳定，Qt 可能只把 `WS_EX_TOPMOST`「位」挂上、
    #   却没把窗口放进「置顶带」⇒ 之后任何窗口（浏览器）一激活就盖住她（2026-09-21 实测定位）。
    #   `show()` 已在 showEvent 里兜过一次，这里再补一次（此刻窗户已真在屏上），
    #   剩下的交给 PetWindow 那张看门狗表。
    pet.ensure_topmost_band()
    # ★★桌宠的**第一帧**必须在这里同步画掉（2026-10-16 第二十三批 `rev67`）：
    #   她是 `WA_TranslucentBackground` 的分层窗，`show()` 只把窗户挂上屏 —— 首帧要等事件
    #   循环转起来才补（真机实测 0.605 `show()` → **1.005** 首次 `paintEvent`，比主窗口晚
    #   0.42s）。必须 `repaint()`（**同步**）而不是 `update()`（只投递绘制请求、等下一帧）——
    #   本批要的正是「三个一起上屏」，那 0.4s 的空窗期用户是看得见的。
    pet.repaint()

    # 视觉（2026-12-17）：上次退出时「实时视觉」开着 ⇒ 启动后接着留意（仍需视觉也开着）。
    if _vision_on() and _vision_live_on():
        _live_start()

    # 后台自动拉起 GPT-SoVITS 语音合成服务（不在则启动，避免手动开 start_api）
    try:
        from .tts import start_in_background as start_tts, set_volume as set_tts_volume
        set_tts_volume(float(cfg.get("volume", 0.5)))
        start_tts(role_key, on_ready=tts_startup_bridge.ready.emit)
    except Exception:
        # ★「没声音」的第一现场：以前这里是 `pass`，真因完全无从查起。
        LOG.exception("后台拉起语音合成服务失败（不影响窗口显示）")

    # 语音识别线程已在主窗口构造前启动（见上方 `asr_state` 之后那一段）：
    # 麦克风先开、模型后载，启动提示区还在的 5 秒里喊唤醒词也能收进 pending 队列。

    # 危险级操作倒计时：左栏提示 + **屏幕正中央的倒计时弹窗**，到点执行后补一条「已执行」提示
    def _danger_elapsed(pd) -> int:
        """排程已经过去几秒（「设定的延迟 − 剩余」）——只给下面那条兜底用。"""
        try:
            from .tools import get_permissions
            return max(0, int(get_permissions().get("danger_delay", 0)) - int(pd["remaining"]))
        except Exception:  # noqa: BLE001
            return 0

    def _tick_danger():
        from .tools import pending_danger
        pd = pending_danger()
        if pd:
            danger_ui["label"] = pd["label"]
            win.set_notice(f"{pd['label']}将在 {pd['remaining']} 秒后执行 · 仅可回复「取消」或「立刻执行」")
            # **弹窗与回复同刻出现**：回复还没开口就先不弹（`sync_danger_card` 会在开口那一刻弹）。
            # 兜底：万一那一轮回复没开成（合成线程挂了 / 流水线被掐掉），排程过了 2 秒也把弹窗放出来 ——
            # 宁可晚一点，也不能让「倒计时正在跑」这件事没有界面。
            if danger_ui["card"] or _danger_elapsed(pd) >= 2:
                danger_ui["card"] = True
                win.show_danger_countdown(pd["label"], pd["remaining"])
            return
        # 队列空了**无条件**收弹窗：执行、语音取消、被新排程顶掉都算
        #（取消那条路会把 danger_ui["label"] 提前置 None，所以不能放进下面的 if 里）
        danger_ui["card"] = False
        win.hide_danger_countdown()
        if danger_ui["label"]:
            label = danger_ui["label"]
            danger_ui["label"] = None
            win.set_notice("")
            win.add_system_message(f"已执行「{label}」")

    danger_timer = QTimer()
    danger_timer.setInterval(1000)
    danger_timer.timeout.connect(_tick_danger)
    danger_timer.start()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
