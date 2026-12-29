# -*- coding: utf-8 -*-
"""手部操作的**安全规则唯一真值**（方案 §6，用户 2026-12-18 口径改定）。

★用户口径：「确认卡部分需改为所有操作都不需要确认卡」。
  方案 §14.1 原本问：「如果你的意思是所有操作都不弹确认卡，告诉我，我把危险级这一档去掉。」
  ⇒ 本实现按该口径：**危险级整档取消**，并入直接执行；没有首次开启确认卡、没有危险操作确认卡。
  仍然保留的边界（禁止级，手永远不碰）：
    - 密码输入框；
    - 名字里带「关机 / 重启 / 注销 / 锁屏 / 删除文件」的控件；
    - 「手不碰的窗口」名单里的任何窗口（含本软件自己的窗口、权限提示和锁屏）；
  以及：开关默认关、单任务步数上限、连续两步没做成即停、「住手」、关掉开关立刻作废。

规则只写这一份：`main.py` 的执行入口 / 健康检查 / 权限界面都引用这里。
"""
from __future__ import annotations

import os
import sys

# 名单里的两个**固定项**（不可删除，权限界面显示成人话）。
PROTECTED_SECURE = "@secure"
PROTECTED_SELF = "@self"
FIXED_PROTECTED = (PROTECTED_SECURE, PROTECTED_SELF)

# 「手不碰的窗口」默认名单（方案 §6.3：默认四项）。唯一真值；`tools.py` 引用它。
DEFAULT_PROTECTED_WINDOWS = ("Taskmgr", "regedit", PROTECTED_SECURE, PROTECTED_SELF)

# 固定项在权限界面上的显示文字。
PROTECTED_SECURE_LABEL = "权限提示和锁屏"
PROTECTED_SELF_LABEL = "IgnotusAssistant 窗口"
PROTECTED_FIXED_LABELS = {
    PROTECTED_SECURE: PROTECTED_SECURE_LABEL,
    PROTECTED_SELF: PROTECTED_SELF_LABEL,
}

# ★2026-12-19 用户要求：权限管理列表里的 Taskmgr / regedit 改成中文名称（存的值仍是程序名，
# 匹配逻辑不变；只在界面 / 灰字显示时换成中文）。
PROTECTED_PROGRAM_LABELS = {
    "Taskmgr": "任务管理器",
    "regedit": "注册表编辑器",
}

# 禁止级：名字里带这些词的控制永远不碰（方案 §6.2）。
# ★危险级（发送 / 提交 / 删除 / 支付 / 转账 / 购买 / 安装 / 卸载 / 运行 / 同意 / 确定、
#   往浏览器地址栏输入文字）已按用户口径**取消**（所有操作都不需要确认卡）⇒ 直接执行。
FORBIDDEN_CONTROL_WORDS = ("关机", "重启", "注销", "锁屏", "删除文件")

# 单任务步数上限（方案 §6.5）：默认 5，可在 1~20 之间调整。
DEFAULT_MAX_STEPS = 5
MIN_MAX_STEPS = 1
MAX_MAX_STEPS = 20

# 权限界面「手不碰的窗口」分组的 key / 标题（面板与健康检查共用）。
PROTECTED_GROUP_KEY = "protected"
PROTECTED_GROUP_TITLE = "禁止点击窗口"

# 关掉开关 / 停止任务的原因（`protocol.stop_reason_text` 认这些）。
STOP_REASONS = ("user_stop", "step_limit", "two_fails", "dialog", "blocked",
                "user_busy", "covered", "cancelled")


def hands_enabled(cfg) -> bool:
    """「手」开关（默认关；只认真正的 bool True）。"""
    general = cfg.get("general") if isinstance(cfg, dict) else None
    return bool(isinstance(general, dict) and general.get("hands_enabled") is True)


def max_steps(cfg) -> int:
    """单任务最多几步（脏值 / 越界回默认 5，再夹到 1~20）。"""
    general = cfg.get("general") if isinstance(cfg, dict) else None
    raw = general.get("hands_max_steps", DEFAULT_MAX_STEPS) if isinstance(general, dict) else DEFAULT_MAX_STEPS
    try:
        n = int(raw)
    except (TypeError, ValueError):
        n = DEFAULT_MAX_STEPS
    if isinstance(raw, bool):
        n = DEFAULT_MAX_STEPS
    return max(MIN_MAX_STEPS, min(MAX_MAX_STEPS, n))


def hands_supported() -> bool:
    """本机能不能用「手」：只有 Windows 有 UI 自动化。"""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.user32 and ctypes.windll.ole32)
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# 统一的入口判断（方案 §6.1：「所有入口走同一个判断函数」）
# ---------------------------------------------------------------------------
def start_allowed(cfg, *, asleep: bool, busy: bool = False) -> tuple:
    """能不能**开始**动手：开关关着 / 睡下了 / 正在说话或有回复在进行 / 系统不支持 都不动手。

    返回 `(ok, reason)`；`reason` ∈ off / asleep / busy / unsupported。
    """
    if not hands_enabled(cfg):
        return False, "off"
    if asleep:
        return False, "asleep"
    if busy:
        return False, "busy"
    if not hands_supported():
        return False, "unsupported"
    return True, ""


def continue_allowed(cfg, *, asleep: bool) -> tuple:
    """任务进行中的续步：开关关着或睡下了立刻停。"""
    if not hands_enabled(cfg):
        return False, "off"
    if asleep:
        return False, "asleep"
    if not hands_supported():
        return False, "unsupported"
    return True, ""


# ---------------------------------------------------------------------------
# 三级 → 两级：allowed（直接做） / forbidden（永远不做）
# ---------------------------------------------------------------------------
def is_forbidden_name(name: str) -> bool:
    text = str(name or "")
    return any(w in text for w in FORBIDDEN_CONTROL_WORDS)


def classify_control(*, role: str = "", name: str = "", is_password: bool = False,
                     window_protected: bool = False) -> str:
    """一个控件是 allowed（直接做）还是 forbidden（不做）。

    ★没有 danger 这一档 —— 所有非禁止的操作都不弹确认卡（用户 2026-12-18 口径）。
    """
    if window_protected:
        return "forbidden"
    if is_password:
        return "forbidden"
    if str(role) in ("Edit", "Document") and is_password:
        return "forbidden"
    if is_forbidden_name(name):
        return "forbidden"
    return "allowed"


def classify_text(target: str) -> str:
    """要「输入文字」的目标（输入框的名字）是否禁止。密码框由控件属性另判。"""
    if is_forbidden_name(target):
        return "forbidden"
    return "allowed"


def protected_match_title(title: str) -> bool:
    return str(title or "").strip().lower() in ("权限提示", "用户账户控制", "lock screen", "锁屏")


def _proc_stem(name: str) -> str:
    base = os.path.basename(str(name or "").strip()).lower()
    return base[:-4] if base.endswith(".exe") else base


def _entry_matches(entry: str, info: dict, self_pid) -> bool:
    entry = str(entry or "").strip()
    if not entry:
        return False
    title = str(info.get("title") or "")
    process = str(info.get("process") or "")
    pid = info.get("pid")
    if entry == PROTECTED_SELF:
        if self_pid is not None and pid is not None:
            try:
                if int(pid) == int(self_pid):
                    return True
            except (TypeError, ValueError):
                pass
        # 兜底：本软件窗口通常带标题 / 进程名（不依赖 pid 的调用方也能拦）
        return ("ignotus" in process.lower()
                or "ignotus assistant" in title.lower())
    if entry == PROTECTED_SECURE:
        if _proc_stem(process) in ("logonui", "consent", "lockapp"):
            return True
        return protected_match_title(title)
    # 用户填的：程序名（可带 .exe）或窗口标题里的文字
    want = _proc_stem(entry)
    if want and _proc_stem(process) == want:
        return True
    raw = entry.lower()
    return bool(raw) and raw in title.lower()


def is_protected_window(info: dict, protected=None, *, self_pid=None) -> bool:
    """这个窗口是否命中「手不碰的窗口」名单（程序名 或 窗口标题里的文字）。"""
    info = info or {}
    if self_pid is None:
        self_pid = os.getpid()
    for entry in (protected if protected is not None else DEFAULT_PROTECTED_WINDOWS):
        if _entry_matches(entry, info, self_pid):
            return True
    return False


def protected_label(entry: str) -> str:
    """名单项在界面 / 灰字里的显示文字（固定项 → 人话；Taskmgr / regedit → 中文名称）。"""
    entry = str(entry or "")
    if entry in PROTECTED_FIXED_LABELS:
        return PROTECTED_FIXED_LABELS[entry]
    if entry in PROTECTED_PROGRAM_LABELS:
        return PROTECTED_PROGRAM_LABELS[entry]
    return entry


def is_fixed_protected(entry: str) -> bool:
    return str(entry) in FIXED_PROTECTED


__all__ = [
    "DEFAULT_MAX_STEPS", "DEFAULT_PROTECTED_WINDOWS", "FIXED_PROTECTED",
    "FORBIDDEN_CONTROL_WORDS", "MAX_MAX_STEPS", "MIN_MAX_STEPS",
    "PROTECTED_FIXED_LABELS", "PROTECTED_GROUP_KEY", "PROTECTED_GROUP_TITLE",
    "PROTECTED_PROGRAM_LABELS", "PROTECTED_SECURE", "PROTECTED_SECURE_LABEL", "PROTECTED_SELF",
    "PROTECTED_SELF_LABEL", "STOP_REASONS", "classify_control", "classify_text",
    "continue_allowed", "hands_enabled", "hands_supported", "is_fixed_protected",
    "is_forbidden_name", "is_protected_window", "max_steps", "protected_label",
    "start_allowed",
]
