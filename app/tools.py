"""工具：让角色能操作电脑（打开文件夹/文件/软件/网页、执行系统命令、查看目录）。

打开 XXX 的分层查找顺序（用户指定）：
1. 明确路径（如 D:\项目）
2. 本地搜索文件夹/文件（桌面/下载/文档等常见目录）
3. 浏览器书签查找（网址）
4. Bing 搜索兜底

仅提供安全/受控操作。安全边界为三级风险模型（详见 docs/01-需求规格说明书.md §5）：
1. 安全级：白名单内且非危险类型 → 直接执行；
2. 危险级：关机/重启/注销/锁屏等 → 延迟 danger_delay 秒执行，期间可语音说「取消」中止；
3. 禁止级：不在白名单、或命中禁止词 → 拒绝执行，由角色说明原因。
"""

from .logging_setup import get_logger
LOG = get_logger("tools")

import datetime
import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path

from .privacy import redact
from .web_guard import normalize_web_url

try:
    import winreg            # Windows 注册表（读「用户外壳文件夹」表，见 _resolve_user_dir）
except ImportError:          # 非 Windows：本模块整体是 Windows 专用，这里只是不让 import 就炸
    winreg = None

from . import command_registry
from . import url_memory        # 2026-12-19 五改：老师让记住的网址（称呼 → 网址）

# 系统操作（关机/重启用延迟，可 shutdown /a 取消）
# 延迟由本模块的危险级队列统一负责（见 schedule_danger），系统层面不再叠加 /t 30
COMMAND_MAP = {
    "关机": ["shutdown", "/s", "/t", "0"],
    "重启": ["shutdown", "/r", "/t", "0"],
    "重新启动": ["shutdown", "/r", "/t", "0"],
    "注销": ["shutdown", "/l"],
    "锁屏": ["rundll32.exe", "user32.dll,LockWorkStation"],
}

# 常用软件名 → Windows 启动命令（系统程序，在 PATH 中可直接启动）
APP_MAP = {
    "记事本": "notepad",
    "记事板": "notepad",
    "计算器": "calc",
    "画图": "mspaint",
    "写字板": "write",
    "任务管理器": "taskmgr",
    "控制面板": "control",
    "文件资源管理器": "explorer",
    "资源管理器": "explorer",
    "命令提示符": "cmd",
    "cmd": "cmd",
    "powershell": "powershell",
    "画图工具": "mspaint",
}

# ★★2026-09-29：原来那行「写死开发机用户目录」的 `USER_DIR` 常量已删 —— 它不只是**隐私**问题，
#   本身就是**功能 bug**：别人机器上多半没有 D 盘 ⇒「打开桌面 / 下载」会指向一个不存在的目录
#   （开发机是「把桌面搬到 D 盘」的特殊机器，那个值正是它的实际位置）。
#   现在改成**问 Windows 自己**：注册表里那张「用户外壳文件夹」表就是资源管理器真正在用的那份，
#   桌面被重定向到 D 盘（开发机就是）或任何别的盘的机器都能答对。
#   ★为什么不用 `Path.home() / "Desktop"`：实测在「搬过家」的机器上，用户主目录下**仍会残留一个
#      同名的空壳 Desktop 目录** ⇒ 用 home 会静默打开那个空目录：能开、但内容是错的，比报错更难发现。
#      注册表那份才是「真的桌面在哪」。
_USER_SHELL_FOLDERS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"

# 六个常见用户目录：文件系统英文名 → 注册表里的**值名**（★值名的大小写与 GUID 都不能改）
_SHELL_FOLDER_VALUES = {
    "Desktop": "Desktop",
    "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",   # 「下载」只有 GUID，没有好记的名字
    "Documents": "Personal",
    "Pictures": "My Pictures",
    "Music": "My Music",
    "Videos": "My Video",
}


def _resolve_user_dir(folder_en: str) -> Path:
    """问 Windows：某个用户目录（传入文件系统英文名，如 `Desktop`）到底在哪。

    顺序：注册表（用户外壳文件夹表，支持重定向到别的盘）→ 用户主目录下的同名文件夹。
    ★注册表里存的是 `%USERPROFILE%\\Desktop` 这种**可展开**字符串 ⇒ 必须 `expandvars`，
      否则会拿到一个字面量路径（且 `Path` 会把它当成相对路径，静默失效）。
    """
    if winreg is None:                          # 非 Windows
        return Path.home() / folder_en
    value_name = _SHELL_FOLDER_VALUES.get(folder_en)
    if value_name:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _USER_SHELL_FOLDERS_KEY) as k:
                raw, _ = winreg.QueryValueEx(k, value_name)
            d = Path(os.path.expandvars(raw))
            if d.is_dir():
                return d
        except (OSError, ValueError):
            pass                                # 表里没有 / 取不到 / 值坏了 ⇒ 走下面那条回落
    return Path.home() / folder_en


# 常见目录名 → 路径（支持"打开桌面文件夹""打开此电脑"等常用称呼）
DIR_MAP = {
    "桌面": str(_resolve_user_dir("Desktop")),
    "下载": str(_resolve_user_dir("Downloads")),
    "文档": str(_resolve_user_dir("Documents")),
    "图片": str(_resolve_user_dir("Pictures")),
    "音乐": str(_resolve_user_dir("Music")),
    "视频": str(_resolve_user_dir("Videos")),
    "此电脑": "shell:MyComputerFolder",
    "我的电脑": "shell:MyComputerFolder",
    "回收站": "shell:RecycleBinFolder",
}

# ============ 安全边界：白名单 + 危险级延迟执行 ============

# 允许执行的操作类型（detect_action 产出的 type）
DEFAULT_ALLOWED_ACTIONS = (
    "query_info",   # 查时间 / 日期 / IP / 位置
    "list_dir",     # 查看目录内容（结果交给 AI 复述）
    "open_path",    # 打开文件或文件夹
    "open_url",     # 打开书签网址
    "open_app",     # 打开软件
    "search",       # 浏览器搜索兜底
    "run_command",  # 系统操作（关机/重启/注销/锁屏），同时属危险级
)

# 危险级操作类型：延迟执行 + 期间可语音取消
# run_command 覆盖关机/重启/注销/锁屏；file_* 为将来扩展预留，实现时自动继承本机制
DANGER_TYPES = ("run_command", "file_delete", "file_move", "file_overwrite")

# 默认不允许打开的软件（等价于任意命令入口，需在权限面板手动添加才放行）
DEFAULT_DENIED_APPS = ("cmd", "powershell", "命令提示符")

# `open_path` 只能打开「数据」，不能借允许目录启动软件 / 脚本 / 快捷方式。
# 这些扩展名必须走 `open_app` 白名单（权限管理 → 可启动软件），否则目录白名单会变成旁路。
EXECUTABLE_EXTENSIONS = frozenset({
    ".exe", ".lnk", ".bat", ".cmd", ".com", ".msi", ".ps1", ".scr",
    ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta", ".cpl",
    ".pif", ".reg", ".py", ".pyw", ".jar",
})

# 默认允许的目录范围：**空**（2026-09-28 用户拍板）。
# ★以前是「开发机用户目录 + 六个常见用户目录」，那会把**打包机自己的路径**带进成品：
#   别人装上后，「可操作目录/文件夹」里列的是开发机的目录 —— 既不可用，又暴露了用户名。
# ⇒ 现在**一律不预设**，由用户自己在 权限管理 →「可操作目录/文件夹」→「添加目录」里加。
# ★空列表的后果是**预期行为**（不是 bug）：`_path_allowed()` 对任何路径都返回 False ⇒
#   没添加之前「打开路径 / 查看目录」一律被拦（并如实回一句 [权限拦截] 交给角色复述）；
#   `shell:` 那几条固定快捷方式（此电脑 / 回收站）走的是 `DIR_MAP` 直通分支，不受影响。
# ★唯一真值就是这一行 —— `apply_permissions({})`（配置里留空 = 沿用内置默认）与权限面板
#   「恢复默认」都读它，**别在别处再写一份目录清单**。
DEFAULT_ALLOWED_DIRS = ()

# 默认允许的软件：APP_MAP 中排除默认禁止项（按名称与启动命令双重排除）
DEFAULT_ALLOWED_APPS = tuple(
    name for name, cmd in APP_MAP.items()
    if cmd.lower() not in DEFAULT_DENIED_APPS and name.lower() not in DEFAULT_DENIED_APPS
)

# ---- 手部操作（2026-12-18）：受保护窗口名单的唯一真值在 app/hands/safety.py ----
# 默认四项：任务管理器(Taskmgr) / 注册表编辑器(regedit) / 权限提示和锁屏(固定) /
# IgnotusAssistant 自己的窗口(固定)。和「可操作目录」「可启动软件」用同一套保存 / 读取方式。
from .hands.safety import (  # noqa: E402
    DEFAULT_PROTECTED_WINDOWS, FIXED_PROTECTED,
)

_perms = {
    "allowed_dirs": list(DEFAULT_ALLOWED_DIRS),
    "allowed_apps": list(DEFAULT_ALLOWED_APPS),
    "allowed_actions": list(DEFAULT_ALLOWED_ACTIONS),
    "blocked_keywords": [],
    "danger_delay": 30,
    # 用户从磁盘选进来的软件：软件名 → 可执行文件绝对路径（来自 config.permissions.custom_apps）。
    # 与 APP_MAP 的区别：APP_MAP 是「系统自带、在 PATH 里能直接起」的命令，
    # 这些只有绝对路径，启动时直接 Popen 那个路径。
    "custom_apps": {},
    # 开启了「免 UAC 启动」的软件名（来自 config.permissions.no_uac）。
    # 命中的软件改走计划任务启动（schtasks /run），不再弹 UAC —— 见 app/launch_task.py。
    "no_uac": [],
    # 手不碰的窗口（程序名 或 窗口标题里的文字；两个 @ 开头的是固定项，永远保留）
    "protected_windows": list(DEFAULT_PROTECTED_WINDOWS),
}

# 待执行的危险级操作（同一时间只保留一个，新的排程会顶掉旧的）
_danger = {"action": None, "label": "", "deadline": 0.0, "timer": None}


def _pick_list(raw, key, default):
    """取权限列表，兼容「旧配置空列表 = 默认」与「用户显式清空」两种语义。

    - 键缺失、值不是列表、或旧配置里的空列表 ⇒ 沿用内置默认；
    - 非空列表 ⇒ 完全以配置为准；
    - 空列表且 `explicit_lists is True` ⇒ 保持空列表。

    最后一条给权限面板用：用户删掉最后一项后，列表必须真的为空，
    不能在 `_commit()` 里被默认值悄悄填回来。GUI 每次物化权限时都会写这个标记，
    存量配置没有标记，因此升级后仍然保持原来的默认行为。
    """
    if not isinstance(raw, dict):
        return list(default)
    val = raw.get(key)
    if isinstance(val, list) and val:
        return [str(x) for x in val]
    if isinstance(val, list) and raw.get("explicit_lists") is True:
        return []
    return list(default)


def apply_permissions(raw) -> dict:
    """把 config 中的 permissions 段生效（启动时与权限面板保存后各调一次）。"""
    raw = raw if isinstance(raw, dict) else {}
    _perms["allowed_dirs"] = _pick_list(raw, "allowed_dirs", DEFAULT_ALLOWED_DIRS)
    _perms["allowed_apps"] = _pick_list(raw, "allowed_apps", DEFAULT_ALLOWED_APPS)
    _perms["allowed_actions"] = _pick_list(raw, "allowed_actions", DEFAULT_ALLOWED_ACTIONS)
    blocked = raw.get("blocked_keywords")
    _perms["blocked_keywords"] = (
        [str(x).strip() for x in blocked if str(x).strip()] if isinstance(blocked, list) else []
    )
    try:
        delay = int(raw.get("danger_delay", 30))
    except (TypeError, ValueError):
        delay = 30
    _perms["danger_delay"] = max(5, min(120, delay))
    # 自定义软件（从磁盘添加的 exe）：只收「非空字符串 → 非空字符串」
    custom = raw.get("custom_apps")
    apps = {}
    if isinstance(custom, dict):
        for k, v in custom.items():
            name, path = str(k).strip(), str(v).strip()
            if name and path:
                apps[name] = path
    _perms["custom_apps"] = apps
    # 开了「免 UAC」的软件名：只收真正非空的**字符串**（数字之类直接丢，
    # 反正 str() 出来的假名字永远匹配不上任何软件）。是否有 exe 由 app_exe_path 判定。
    no_uac = raw.get("no_uac")
    _perms["no_uac"] = (
        [x.strip() for x in no_uac if isinstance(x, str) and x.strip()]
        if isinstance(no_uac, list) else []
    )
    # 手不碰的窗口（2026-12-18）：和上面几组同一套 `_pick_list` 口径；
    # 两个固定项（@self / @secure）无论如何都要在 —— 名单可以清空，但固定项不能删。
    protected = _pick_list(raw, "protected_windows", DEFAULT_PROTECTED_WINDOWS)
    for _fixed in FIXED_PROTECTED:
        if _fixed not in protected:
            protected.append(_fixed)
    _perms["protected_windows"] = protected
    return _perms


def get_permissions() -> dict:
    """当前生效的权限（权限面板读取用）。"""
    return _perms


def default_permissions() -> dict:
    """内置默认权限（权限面板「恢复默认」用）。"""
    return {
        "allowed_dirs": list(DEFAULT_ALLOWED_DIRS),
        "allowed_apps": list(DEFAULT_ALLOWED_APPS),
        "allowed_actions": list(DEFAULT_ALLOWED_ACTIONS),
        "blocked_keywords": [],
        "danger_delay": 30,
        "custom_apps": {},
        "no_uac": [],
        # 手不碰的窗口：恢复默认回到四项（方案 §6.3）
        "protected_windows": list(DEFAULT_PROTECTED_WINDOWS),
    }


def app_exe_path(name: str) -> str | None:
    """软件的 exe 绝对路径；拿不到就返回 None。

    只有「从磁盘添加的软件」（`custom_apps`）才有路径 —— 内置 `APP_MAP` 存的是
    PATH 命令（notepad / calc …），不能用于建计划任务，也就无法免 UAC。
    """
    return (_perms.get("custom_apps") or {}).get(str(name or "")) or None


def no_uac_apps() -> list:
    """当前开了「免 UAC 启动」的软件名（权限面板与启动分支共用）。"""
    return list(_perms.get("no_uac") or [])


def known_app_names() -> list:
    """所有已登记的软件名（内置 APP_MAP + 用户从磁盘添加的）。"""
    return sorted(set(APP_MAP) | set(_perms.get("custom_apps", {})))


def is_denied_app(name: str) -> bool:
    """是否是默认禁止的「任意命令入口」（cmd / powershell / 命令提示符）。

    权限面板「添加软件」现在是从磁盘选 exe，直接挑一个 `cmd.exe` 就等于绕过
    默认黑名单，所以添加前要用它拦一道（按文件名 basename 判断）。
    """
    return str(name or "").strip().lower() in DEFAULT_DENIED_APPS


def _path_allowed(target: str) -> bool:
    """目标路径是否落在允许目录内（含子目录）。shell: 固定快捷方式按预定义表放行。"""
    if not target:
        return False
    if target.startswith("shell:"):
        return target in DIR_MAP.values()
    try:
        p = Path(os.path.abspath(os.path.expanduser(target))).resolve()
    except (OSError, ValueError):
        return False
    for d in _perms["allowed_dirs"]:
        try:
            base = Path(os.path.abspath(os.path.expanduser(d))).resolve()
        except (OSError, ValueError):
            continue
        if p == base or base in p.parents:
            return True
    return False


def _is_executable_target(target: str) -> bool:
    """路径本身是否是软件 / 脚本 / 快捷方式（扩展名判断，不依赖文件是否存在）。"""
    raw = str(target or "").strip().strip('"').strip("'")
    if not raw or raw.startswith("shell:"):
        return False
    try:
        suffix = Path(raw).suffix.casefold()
    except (OSError, ValueError):
        return False
    return suffix in EXECUTABLE_EXTENSIONS


def _command_target_matches(action) -> bool:
    """`run_command` 的目标必须与 `COMMAND_MAP[label]` 完全一致。

    权限层和执行层共用这一条：调用方自己拼一个 `["shutdown", "/s"]` 不应该
    因为 label 写着「关机」就放行。固定命令表之外的目标一律拒绝。
    """
    expected = COMMAND_MAP.get(str(action.get("label", "")))
    if expected is None:
        return False
    raw = action.get("target")
    if isinstance(raw, (list, tuple)):
        got = [str(x) for x in raw]
    elif raw is None:
        got = []
    else:
        got = [str(raw)]
    return got == list(expected)


def check_permission(action, text: str = "") -> tuple[bool, str]:
    """白名单校验。返回 (是否放行, 拒绝说明)。

    拒绝说明带 [权限拦截] 前缀，会作为 action_result 交给 AI，由角色用自己的语气
    告知老师「这个操作被安全设置挡住了」，而不是静默失败。
    """
    if not action:
        return True, ""
    haystack = f"{text} {action.get('label', '')}"
    for kw in _perms["blocked_keywords"]:
        if kw and kw in haystack:
            return False, f"[权限拦截] 禁止词「{kw}」命中了这条指令，已拒绝执行。"
    atype = action.get("type")
    if atype not in _perms["allowed_actions"]:
        return False, f"[权限拦截] 权限设置里没有开启「{atype}」这类操作，已拒绝执行。"
    if atype == "run_command" and not _command_target_matches(action):
        return False, (
            f"[权限拦截] 系统操作「{action.get('label', '')}」的目标不在固定命令表内，"
            "已拒绝执行。"
        )
    if atype == "open_app":
        label = str(action.get("label", ""))
        target = str(action.get("target", "")).lower()
        if label not in _perms["allowed_apps"] or target in DEFAULT_DENIED_APPS:
            return False, (
                f"[权限拦截] 软件「{label}」不在允许打开的列表里"
                "（需要在权限管理中手动添加），已拒绝执行。"
            )
    if atype == "open_path":
        target = str(action.get("target", ""))
        if _is_executable_target(target):
            return False, (
                f"[权限拦截]「{action.get('label', target)}」是软件 / 脚本 / 快捷方式，"
                "不能通过目录白名单直接启动。请在权限管理的「可启动软件」里添加后再打开。"
            )
        if not _path_allowed(target):
            return False, (
                f"[权限拦截] 路径「{target}」不在允许操作的目录范围内，已拒绝执行。"
            )
    if atype == "open_url":
        target = str(action.get("target", ""))
        if normalize_web_url(target) is None:
            return False, (
                f"[权限拦截] 链接「{target}」不是 http/https 地址，已拒绝打开。"
            )
    if atype == "list_dir":
        target = str(action.get("target", ""))
        if not _path_allowed(target):
            return False, (
                f"[权限拦截] 目录「{target}」不在允许操作的目录范围内，已拒绝查看。"
            )
    return True, ""


def is_danger(action) -> bool:
    """是否为危险级操作（需延迟执行 + 可语音取消）。"""
    return bool(action) and action.get("type") in DANGER_TYPES


def _abort_native_shutdown() -> None:
    """双保险：中止系统层面可能存在的等待中关机计划（无计划时仅静默失败）。"""
    try:
        subprocess.run(["shutdown", "/a"], capture_output=True, timeout=10)
    except Exception:  # noqa: BLE001
        LOG.debug("中止等待中的系统关机计划失败已忽略", exc_info=True)


def _clear_danger(abort_native: bool = False) -> str | None:
    """内部：清空待执行队列，返回被清掉的操作名（无则 None）。"""
    timer = _danger.get("timer")
    if timer is not None:
        try:
            timer.cancel()
        except Exception:  # noqa: BLE001
            LOG.debug("取消危险操作计时器异常已忽略", exc_info=True)
    label = _danger.get("label") or None
    _danger.update({"action": None, "label": "", "deadline": 0.0, "timer": None})
    if abort_native:
        _abort_native_shutdown()
    return label


def schedule_danger(action) -> str:
    """把危险级操作排入延迟队列，返回给 AI 复述的结果说明。"""
    delay = int(_perms["danger_delay"])
    _clear_danger(abort_native=True)  # 同一时间只保留一个待执行操作
    label = action.get("label") or action.get("type") or "操作"
    _danger["action"] = action
    _danger["label"] = label
    _danger["deadline"] = time.time() + delay
    timer = threading.Timer(delay, _run_pending_danger)
    timer.daemon = True
    _danger["timer"] = timer
    timer.start()
    return f"[已排程] 「{label}」将在 {delay} 秒后执行，期间说「取消」可以中止。"


def pending_danger():
    """返回待执行危险操作的 {label, remaining}；无则 None。"""
    if not _danger.get("action"):
        return None
    return {
        "label": _danger["label"],
        "remaining": max(0, int(round(_danger["deadline"] - time.time()))),
    }


def cancel_pending_danger() -> str | None:
    """语音撤销：中止已排程的危险操作，返回被取消的操作名（无则 None）。"""
    if not _danger.get("action"):
        return None
    return _clear_danger(abort_native=True)


def run_pending_danger_now() -> str | None:
    """「立刻关机」：**跳过剩余倒计时**，把排队中的危险操作当场执行；返回操作名（没排程则 None）。

    与语音「取消」是一对：取消是「不执行」，它是「不等了」。**只在确实有排程时才干活** ——
    调用方（`main.py`）负责守「没排程时语音说『立刻关机』只当作普通关机」这条线。
    """
    action = _danger.get("action")
    if not action:
        return None
    label = _clear_danger()          # 停掉定时器 + 清空队列（**不** abort_native：马上要自己执行）
    threading.Thread(target=_run_action_now, args=(action,), daemon=True).start()
    return label or action.get("label") or ""


def _run_pending_danger() -> None:
    """延迟结束：真正执行（在 Timer 线程中运行）。"""
    action = _danger.get("action")
    _danger.update({"action": None, "label": "", "deadline": 0.0, "timer": None})
    if action:
        try:
            _run_action_now(action)
        except Exception:  # noqa: BLE001
            LOG.debug("执行已到期危险动作异常已忽略", exc_info=True)


# 打开/启动类动词
_OPEN_VERBS = ("打开", "启动", "运行", "开一下", "帮我打开", "给我打开", "开个")
# 搜索/访问类动词
_SEARCH_VERBS = ("搜索", "搜一下", "查一下", "查询", "查查", "访问", "浏览", "上一下", "帮我查", "帮我搜", "搜搜", "搜", "查")
# 查看/列出类动词
_LIST_VERBS = ("看看", "查看", "列出", "有什么", "有哪些", "看下")

# 系统操作的否定词：说「别关机」「不要重启」时不能当成执行指令（否则会误触发关机）
_NEGATE_WORDS = ("别", "不要", "不用", "不允许", "不许", "不准", "禁止", "取消", "算了", "停止", "我不想")

# 查询类关键词：位置 / 日期 / 时间 / IP（位置需联网定位，其余本地查询）
# 「哪个城市 / 哪个省 / 什么地方」这类问法也要命中 —— 漏掉就会退回让模型自己猜，
# 猜出来的多半是它自己「家乡」（模型长期关联的那座城市），而不是设备所在地。
_LOCATION_WORDS = (
    "在哪", "位置", "定位", "地理位置", "我在哪",
    "哪个城市", "哪个省", "哪个地区", "哪个市", "什么地方", "所在地",
)
_IP_WORDS = ("ip",)
_TIME_WORDS = ("几点", "时间", "几点了", "现在几点")
_DATE_WORDS = ("几号", "日期", "星期", "周几", "几月几号")

# 提取关键词时要去掉的词（长词在前，避免残留）
_STRIP_WORDS = (
    "帮我搜索一下", "帮我打开一下", "帮我搜索", "帮我打开", "帮我查询", "帮我查", "帮我搜", "给我打开", "给我搜索",
    "搜索一下", "打开一下", "搜一下", "查一下", "查询一下", "开一下",
    "打开", "启动", "运行", "搜索", "查询", "访问", "浏览", "搜", "查",
    "帮我", "给我", "请", "麻烦", "麻烦你",
    "一下", "网页", "网站",
)


def normalize_keyword(keyword: str) -> str:
    """规范化关键词：标准名 / 别名 → 标准名；未登记的词原样保留。"""
    variants = keyword_variants(keyword)
    return variants[0] if variants else ""


def keyword_variants(keyword: str) -> tuple[str, ...]:
    """同一实体的全部称呼；未登记别名时只返回原词。"""
    raw = str(keyword or "").strip()
    if not raw:
        return ()
    return command_registry.entity_alias_variants(raw) or (raw,)


def extract_keyword(text: str) -> str:
    """从指令中提取关键词（去掉动词/助词/位置词）。"""
    kw = text
    for w in _STRIP_WORDS:
        kw = kw.replace(w, "")
    # 去掉"XX上的/里的/内的"位置修饰词（如"桌面上的报告"→"报告"）
    kw = re.sub(r"[A-Za-z0-9\u4e00-\u9fa5]+[上的里内]", "", kw)
    return kw.strip(" 的呀啊吧了吗呢。，！？、,.!? \t")


def is_path(s: str) -> bool:
    """判断是否为本地路径（含盘符或路径分隔符，排除网址）。"""
    s = s.strip()
    if s.lower().startswith(("http://", "https://")):
        return False
    return ":" in s or "\\" in s or "/" in s


def _search_local(keyword: str):
    """在常见目录里搜索匹配关键词的文件夹/文件，返回 Path 或 None。"""
    matches = _search_local_matches(keyword)
    return matches[0] if len(matches) == 1 else None


def _local_search_dirs() -> list[Path]:
    return [
        _resolve_user_dir("Desktop"),
        _resolve_user_dir("Downloads"),
        _resolve_user_dir("Documents"),
        _resolve_user_dir("Pictures"),
        _resolve_user_dir("Music"),
        _resolve_user_dir("Videos"),
    ]


def _search_local_matches(keyword: str) -> list[Path]:
    """返回**完整同名**的本地文件 / 文件夹候选。

    ★不能退化成“名称包含关键词”：用户说「打开抖音」时，桌面的
      「抖音开发者工具.lnk」也包含「抖音」—— 那是完全不同的软件。
      文件允许按 stem 匹配（「报告」→「报告.docx」），但仍不允许子串匹配。
    """
    keys = {value.casefold() for value in keyword_variants(keyword)}
    if not keys:
        return []
    exact: list[Path] = []
    seen: set[str] = set()
    for d in _local_search_dirs():
        if not d.exists():
            continue
        try:
            for item in d.iterdir():
                name = item.name.casefold()
                stem = item.stem.casefold() if item.is_file() else ""
                if name not in keys and stem not in keys:
                    continue
                signature = str(item).casefold()
                if signature not in seen:
                    seen.add(signature)
                    exact.append(item)
        except Exception:  # noqa: BLE001
            continue
    return exact


def _search_local_partial_matches(keyword: str) -> list[Path]:
    """按名称包含匹配本地文件（只供「搜索 XX 文件」这类明确文件搜索使用）。"""
    kw = str(keyword or "").strip().casefold()
    if not kw:
        return []
    matches: list[Path] = []
    for d in _local_search_dirs():
        if not d.exists():
            continue
        try:
            for item in d.iterdir():
                name = item.name.casefold()
                if kw in name or (item.is_file() and kw in item.stem.casefold()):
                    matches.append(item)
        except Exception:  # noqa: BLE001
            continue
    return matches


def _bookmark_files() -> list:
    """常见浏览器书签文件路径列表。"""
    local = os.environ.get("LOCALAPPDATA", "")
    return [
        os.path.join(local, "Microsoft", "Edge", "User Data", "Default", "Bookmarks"),
        os.path.join(local, "Google", "Chrome", "User Data", "Default", "Bookmarks"),
    ]


def _walk_bookmarks(node):
    """递归遍历书签树，yield (name, url)。兼容 roots 的键值对结构（bookmark_bar/other/synced...）。"""
    if isinstance(node, dict):
        url = node.get("url")
        if url:
            yield node.get("name", ""), url
        for child in node.get("children", []) or []:
            yield from _walk_bookmarks(child)
        # roots 结构：键是 folder 名（bookmark_bar 等），值是 folder dict
        for key, value in node.items():
            if key in ("url", "name", "children", "type", "date_added", "date_modified", "id", "guid"):
                continue
            if isinstance(value, (dict, list)):
                yield from _walk_bookmarks(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_bookmarks(item)


_BOOKMARK_PREFIX_SEPARATORS = re.compile(r"^(?:\s+|[-_|·:：—–/\\（(【\[「『《<])")


def _bookmark_prefix_match(name: str, keyword: str) -> bool:
    """书签名以关键词开头，且关键词后紧跟分隔符（`抖音-记录美好生活`）。

    ★这不是无边界包含匹配：`抖音开发者工具` 没有分隔符，不能因为共享「抖音」就算命中。
    """
    raw_name = str(name or "").strip()
    raw_kw = str(keyword or "").strip()
    if not raw_name or not raw_kw or len(raw_name) <= len(raw_kw):
        return False
    if not raw_name.casefold().startswith(raw_kw.casefold()):
        return False
    return bool(_BOOKMARK_PREFIX_SEPARATORS.match(raw_name[len(raw_kw):]))


def _bookmark_matches(keyword: str) -> list[dict]:
    """返回收藏夹候选：完整同优先；其次任一实体称呼的受控前缀。"""
    raw = str(keyword or "").strip()
    if not raw:
        return []
    variants = keyword_variants(raw)
    keys = {command_registry.normalize(value) for value in variants}
    keys.discard("")
    if not keys:
        return []
    exact: list[dict] = []
    prefix: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for bf in _bookmark_files():
        if not os.path.exists(bf):
            continue
        try:
            with open(bf, "r", encoding="utf-8") as f:
                data = json.load(f)
            for name, url in _walk_bookmarks(data.get("roots", {})):
                name = str(name or "").strip()
                url = str(url or "").strip()
                if not name or not url:
                    continue
                signature = (name.casefold(), url)
                if signature in seen:
                    continue
                if command_registry.normalize(name) in keys:
                    exact.append({"label": name, "target": url})
                    seen.add(signature)
                elif any(_bookmark_prefix_match(name, value) for value in variants):
                    prefix.append({"label": name, "target": url})
                    seen.add(signature)
        except Exception:  # noqa: BLE001
            continue
    return exact or prefix


def find_in_bookmarks(keyword: str):
    """查找唯一收藏夹候选；多个候选返回 None，由调用方给出歧义。"""
    matches = _bookmark_matches(keyword)
    return matches[0]["target"] if len(matches) == 1 else None


def _bookmark_action(matches, label: str):
    """把收藏夹候选转成动作；多个候选返回 ambiguous，不擅自选一个。"""
    if not matches:
        return None
    if len(matches) == 1:
        return {"type": "open_url", "label": label, "target": matches[0]["target"]}
    return {
        "type": "ambiguous", "kind": "bookmark",
        "query": command_registry.normalize(label),
        "candidates": [
            {"id": "bookmark:" + str(item["target"]).casefold(),
             "label": item["label"], "target": item["target"], "score": 1.0}
            for item in matches[:command_registry.AMBIGUOUS_CANDIDATE_LIMIT]
        ],
    }


def _open_in_edge(target: str) -> bool:
    """用 Edge 打开 URL；只接受 http/https。"""
    safe_target = normalize_web_url(target)
    if safe_target is None:
        return False
    edge_paths = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for ep in edge_paths:
        if os.path.exists(ep):
            subprocess.Popen([ep, safe_target])
            return True
    webbrowser.open(safe_target)
    return True


def _search_in_edge(keyword: str) -> bool:
    """在 Edge 用 Bing 搜索关键词（URL 编码，避免中文被补"/"）。"""
    search_url = f"https://www.bing.com/search?q={urllib.parse.quote(keyword)}"
    return _open_in_edge(search_url)


_BA_OPEN_SUFFIXES = ("给打开", "打开一下", "开一下", "打开", "开开", "启动", "运行")


_OPEN_TAIL_PARTICLES = "了啦呀啊哦哈嘛呢吧呗喔"
_OPEN_LEAD_WORDS = (
    "我现在", "我这就", "我马上", "我一会儿", "我待一会儿", "我待会", "我待会儿",
    "现在我", "现在", "那就", "那", "我",
)


def _open_variants(base: str) -> list:
    """★2026-12-22（v0.11.1）：口语打开句的变体 —— 去尾部语气词 / 去开头口语主语。

    真机失败例：「我现在想看抖音了。」「我想看抖音了」旧改写一条都对不上
    （开头「我现在」挡在「我想看」前、末尾「了」粘在对象上），于是掉进「疑似指令」。
    只剥固定词表的边界词，不做中缀 / 模糊。
    """
    out: list = []

    def add(x: str) -> None:
        x = str(x or "").strip(" ，,")
        if x and x not in out:
            out.append(x)

    add(base)
    add(base.rstrip(_OPEN_TAIL_PARTICLES).strip())
    for start in list(out):
        cur = start
        for _ in range(3):
            for w in _OPEN_LEAD_WORDS:
                if cur.startswith(w) and len(cur) > len(w):
                    cur = cur[len(w):].strip(" ，,")
                    break
            else:
                break
        add(cur)
        add(cur.rstrip(_OPEN_TAIL_PARTICLES).strip())
    return out


def _rephrase_open(text: str):
    """★2026-12-19 七改：把「把X打开」「你能打开X吗」「我想看X」这类口语改写成「打开X」。

    返回 [(改写后的句子, only_open_url)]；`only_open_url` = 只接受 open_url 动作
    （「我想看X」不改写成随便搜索）。
    ★2026-12-22（v0.11.1）：先展开口语变体（去「我现在 / 我 / 了 / 啦」等边界词），
    让「我现在想看抖音了。」→「打开抖音」；「打开抖音了」也给出「打开抖音」候选。
    """
    s = str(text or "").strip()
    if not s:
        return []
    base = s.rstrip("。.!！?？~～ ")
    out: list = []
    seen: set = set()

    def emit(alt: str, only_url: bool) -> None:
        alt = str(alt or "").strip(" ，,")
        if not alt or alt == base or alt == s:
            return
        key = (alt, bool(only_url))
        if key in seen:
            return
        seen.add(key)
        out.append(key)

    def _clean_who(x: str) -> str:
        for w in ("你能不能", "你可不可以", "你可以帮我", "你能帮我", "你帮我", "你能", "你可以"):
            x = x.replace(w, "帮我" if w.endswith("帮我") else "")
        return x

    for b in _open_variants(base):
        if b != base:
            # 只去边界词后的整句（「打开抖音了」→「打开抖音」）本身就是一个候选
            emit(b, False)
        # 1) 「你能打开X吗 / 你可以打开X吗 / 你帮我打开X」
        for pre in ("你能不能", "你可不可以", "你能帮我", "你可以帮我", "你能", "你可以", "你帮我"):
            if b.startswith(pre):
                rest = b[len(pre):].lstrip("，, ")
                if rest:
                    if pre.endswith("帮我") and not rest.startswith("帮我"):
                        rest = "帮我" + rest
                    emit(rest, False)
                    emit(rest.rstrip("吗嘛呢"), False)
                break
        # 2) 「把X打开」→「打开X」（也处理带前缀的「你能把X打开吗」）
        if "把" in b:
            i = b.index("把")
            pre = b[:i].replace("你能不能", "").replace("你可不可以", "")
            pre = pre.replace("你能", "").replace("你可以", "")
            tail = b[i + 1:].strip(" ，,").rstrip("吗嘛吧啊哦呀" + _OPEN_TAIL_PARTICLES)
            tail = tail.rstrip("。.!！?？ ")
            for suf in _BA_OPEN_SUFFIXES:
                if tail.endswith(suf):
                    obj = tail[:-len(suf)].strip(" ，,")
                    if obj:
                        emit(_clean_who(pre) + "打开" + obj, False)
                    break
        # 2.5) 「点开X / 帮我点开X / 点一下X / 帮我开X」→「打开X」
        for _pre in ("帮我点一下", "帮我点开", "点一下", "点开", "帮我开一下", "帮我开"):
            if b.startswith(_pre):
                rest = b[len(_pre):].lstrip("，, ")
                if rest:
                    emit(("帮我" if _pre.startswith("帮我") else "") + "打开" + rest, False)
                break
        # 3) 「我想看X / 看看X / 帮我看X / 给我看X / 去X / 进入X」—— 只在最终命中记住的网址
        #    （open_url）时才接受（★2026-12-29 v0.13.3：补「帮我看 / 给我看 / 替我看」前缀）
        for pat in (r"^(?:(?:你|请)?(?:帮我|给我|替我)?)?(?:我)?(?:现在|这就|马上)?(?:想要|想|要)?(?:看一下|看一看|看看|看|刷)(.+)$",
                    r"^去(.+)$", r"^进入?(.+)$"):
            m = re.match(pat, b)
            if not m:
                continue
            obj = m.group(1).strip(" ，,").rstrip(_OPEN_TAIL_PARTICLES + "。.!！?？ ")
            if obj:
                emit("打开" + obj, True)
    return out


def detect_action(text: str, wake_words=()):
    """从用户文本检测操作意图。返回动作 dict 或 None。

    ★2026-10-18（`rev76`）：这里不再为每条指令写 `if`，而是把「动词 + 槽位 + 实体」交给
    `command_registry.match_action`。软件名来自 `APP_MAP + 权限里登记的自定义软件`，
    目录名来自 `DIR_MAP`；新增软件 / 新说法只改数据（`app/data/commands.json` 或
    `command_aliases.json`），不改本函数。
    ★2026-12-19 七改：「把X打开」「你能打开X吗」「我想看X」直接匹配不到 → 改写成「打开X」再匹配一次
    （「我想看X」只接受 `open_url`，不会变成随便搜索）。
    """
    if not text:
        return None
    _kw = dict(
        apps=list(APP_MAP.items()) + list(_perms.get("custom_apps", {}).items()),
        dirs=DIR_MAP,
        aliases=command_registry.app_aliases(),
        resolve_open=_resolve_open,
        resolve_search=_resolve_search,
        resolve_web=_resolve_web,
        wake_words=wake_words,
    )
    result = command_registry.match_action(text, **_kw)
    if result is not None and result.get("type") != "search":
        return result
    # ★2026-12-22（v0.11.1）：原句只给出弱结果（search / None）时，用口语改写再试一次；
    #   改写结果不能退化成 search（否则「打开抖音了」永远停在搜「抖音了」），
    #   全部失败仍返回原结果（保持旧的搜索兜底）。
    for alt, only_url in _rephrase_open(text):
        alt_result = command_registry.match_action(alt, **_kw)
        if not alt_result or alt_result.get("type") == "search":
            continue
        if only_url and alt_result.get("type") != "open_url":
            continue
        return alt_result
    return result


def asr_hotword_terms(wake_words=()) -> tuple[str, ...]:
    """给 ASR 热词引擎的动态词表：软件、自定义软件、别名、目录、唤醒词。"""
    terms: list[str] = []
    # 自定义软件与用户别名优先：Qwen3 的提示词预算有限，不能让内置记事本先占满。
    terms.extend(str(name) for name in _perms.get("custom_apps", {}))
    aliases = command_registry.app_aliases()
    for name, extras in aliases.items():
        terms.append(str(name))
        terms.extend(str(x) for x in (extras or ()))
    for canonical, extras in command_registry.entity_aliases().items():
        terms.append(str(canonical))
        terms.extend(str(x) for x in (extras or ()))
    terms.extend(str(x) for x in (wake_words or ()))
    terms.extend(DIR_MAP.keys())
    terms.extend(APP_MAP.keys())
    out: list[str] = []
    seen: set[str] = set()
    for term in terms:
        term = str(term or "").strip()
        key = command_registry.normalize(term)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(term)
    return tuple(out)


def uncertain_action(text: str, wake_words=()) -> bool:
    """像「打开 + 已知实体」但置信不足 —— 调用方应本地提示，不要送 AI。"""
    return command_registry.uncertain_action(
        text,
        apps=list(APP_MAP.items()) + list(_perms.get("custom_apps", {}).items()),
        dirs=DIR_MAP,
        aliases=command_registry.app_aliases(),
        wake_words=wake_words,
    )


def _resolve_open(keyword: str):
    """打开 XXX 的分层查找：★记住的网址 → 路径 → 本地文件/文件夹 → 书签 → Bing 搜索。

    ★2026-12-19 六改（用户要求「将查询记忆加入打开指令的第一步」）：老师让记住的网址账本
    （`url_memory`）**第一个查** —— 命中就直接 `open_url`；没命中再走原来的分层查找。
    """
    remembered = url_memory.action_for(keyword)
    if remembered:
        return remembered
    # 明确路径
    if is_path(keyword):
        return {"type": "open_path", "label": keyword, "target": keyword}
    # 本地搜索（文件夹/文件）
    local = _search_local(keyword)
    if local:
        return {"type": "open_path", "label": keyword, "target": str(local)}
    # 书签查找
    kw = normalize_keyword(keyword)
    bookmark = _bookmark_action(_bookmark_matches(keyword), kw)
    if bookmark:
        return bookmark
    # Bing 搜索兜底
    return {"type": "search", "keyword": kw}


def _resolve_web(keyword: str):
    """「网页版 / 官网」等明确网页意图：只解析直接网址或完整同名书签。"""
    raw = str(keyword or "").strip()
    if not raw:
        return None
    lower = raw.casefold()
    if lower.startswith(("http://", "https://")):
        safe = normalize_web_url(raw)
        if safe:
            return {"type": "open_url", "label": raw, "target": safe}
    if lower.startswith("www."):
        safe = normalize_web_url(raw)
        if safe:
            return {"type": "open_url", "label": raw, "target": safe}
    # ★2026-12-19 五改：记住过的网址也要认（「打开QIQI直播间的网页版」）
    remembered = url_memory.action_for(raw)
    if remembered:
        return remembered
    kw = normalize_keyword(raw)
    return _bookmark_action(_bookmark_matches(raw), kw)


def _resolve_search(keyword: str):
    """显式“搜索”语义：默认浏览器搜索；只有路径 / “XXX+文件”才走本地 open_path。"""
    raw = str(keyword or "").strip()
    if not raw:
        return None
    if is_path(raw):
        return {"type": "open_path", "label": raw, "target": raw}
    markers = tuple(sorted(command_registry.search_file_markers(), key=len, reverse=True))
    wants_file = any(marker in raw for marker in markers)
    if wants_file:
        local_kw = raw
        for marker in markers:
            if local_kw.endswith(marker):
                local_kw = local_kw[:-len(marker)]
            else:
                local_kw = local_kw.replace(marker, "", 1)
        local_kw = local_kw.strip(" 的呀啊吧了吗呢。，！？、,.!? \t")
        matches = _search_local_partial_matches(local_kw)
        if len(matches) == 1:
            return {"type": "open_path", "label": local_kw, "target": str(matches[0])}
        if len(matches) > 1:
            return {
                "type": "search", "keyword": local_kw, "file_requested": True,
                "status": "ambiguous", "labels": [p.name for p in matches[:5]],
            }
        return {
            "type": "search", "keyword": local_kw, "file_requested": True,
            "status": "missing",
        }
    normalized = normalize_keyword(raw)
    if normalized.lower().startswith(("http://", "https://")):
        return {"type": "open_url", "label": raw, "target": normalized}
    return {"type": "search", "keyword": normalized}


def _get_local_ip() -> str:
    """获取本机局域网 IP（UDP 连接外部地址取得路由出口 IP，不实际发包）。"""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "未知"
    finally:
        s.close()


# 公网 IP 定位接口
_GEO_API = "http://ip-api.com/json?lang=zh-CN&fields=status,country,regionName,city"


def _format_region(data: dict) -> str:
    """把 IP 库返回整理成「国家、省/地区」。

    **刻意丢掉 `city`**：运营商（尤其电信）的 IP 池大量挂在省会，实测浙江某地的
    IP 会被标成杭州 —— 城市级基本不可信。只说到省/地区一级，宁可粗一点，
    也不要报一个错的城市（用户会以为 AI 在说它自己所在的城市）。
    """
    country = str(data.get("country") or "").strip()
    region = str(data.get("regionName") or "").strip()
    if country and region:
        return f"{country}、{region}"
    return country or region or "未知位置"


def _get_geo_location() -> str:
    """通过公网 IP 获取**设备**所在地区（国家、省/地区），不是 API 服务器的位置。

    这是网络出口 IP 的归属地：换代理/VPN 会跟着变，城市级不可信（见 `_format_region`）。
    """
    import json
    import urllib.request
    try:
        req = urllib.request.Request(_GEO_API)
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data.get("status") == "success":
            return _format_region(data)
    except Exception:
        LOG.debug("联网定位失败，返回不可用", exc_info=True)
    return "无法联网定位"


def _query_info(kind: str) -> str:
    """查询位置/日期/时间/IP，返回结果描述（供 AI 回应用户）。"""
    now = datetime.datetime.now()
    if kind == "location":
        return _get_geo_location()
    if kind == "time":
        return f"现在是 {now.hour} 点 {now.minute} 分 {now.second} 秒"
    if kind == "date":
        weekday = "一二三四五六日"[now.weekday()]
        return f"今天是 {now.year} 年 {now.month} 月 {now.day} 日，星期{weekday}"
    if kind == "ip":
        return f"本机 IP 地址是 {_get_local_ip()}"
    return "未知查询"


def execute_action(action, text: str = "") -> str:
    """执行动作（唯一入口，先过安全边界），返回结果描述（供 AI 回应用户）。

    三级分流：白名单拦截 → 拒绝；危险级 → 排入延迟队列（可语音取消）；安全级 → 立即执行。
    """
    ok, reason = check_permission(action, text)
    if not ok:
        return reason
    if is_danger(action):
        return schedule_danger(action)
    return _run_action_now(action)


def _run_action_now(action) -> str:
    """真正执行动作（危险级操作由延迟队列在到点后调用）。"""
    t = action.get("type")
    label = action.get("label", "")
    try:
        if t == "query_info":
            return _query_info(action.get("kind"))
        if t == "run_command":
            if not _command_target_matches(action):
                return (f"[权限拦截] 系统操作「{label}」的目标不在固定命令表内，"
                        "已拒绝执行。")
            subprocess.Popen(action["target"])
            return f"已执行「{label}」"
        if t == "open_app":
            # 免 UAC：开了开关的软件改走「最高权限计划任务」，由任务计划服务代为启动
            # → 不再弹 UAC（详见 app/launch_task.py）。任务没建好/启动失败则退回普通方式，
            # 绝不因为免 UAC 没生效而打不开软件。
            note = ""
            if label in _perms.get("no_uac", []):
                exe = app_exe_path(label)
                if exe:
                    from . import launch_task
                    if launch_task.run_task(exe):
                        return f"已打开软件「{label}」（已按管理员权限免 UAC 启动）"
                note = "（免 UAC 启动未生效，已按普通方式打开）"
            subprocess.Popen([action["target"]])
            return f"已打开软件「{label}」{note}"
        if t == "open_path":
            target = action["target"]
            os.startfile(target)
            return f"已打开「{label}」"
        if t == "open_url":
            if not _open_in_edge(action["target"]):
                return f"[权限拦截] 无法打开「{label}」：链接不是 http/https 地址。"
            return f"已在 Edge 打开你收藏的「{label}」"
        if t == "search":
            if action.get("file_requested"):
                status = str(action.get("status") or "")
                if status == "ambiguous":
                    labels = "、".join(str(x) for x in (action.get("labels") or ()))
                    return f"找到多个与「{action.get('keyword', '')}」有关的文件：{labels}。请说得更具体一些。"
                return f"没有找到与「{action.get('keyword', '')}」匹配的本地文件。"
            _search_in_edge(action["keyword"])
            return f"已在 Edge 搜索「{action['keyword']}」"
        if t == "list_dir":
            p = Path(action["target"])
            if not p.exists():
                return f"目录「{label}」不存在"
            items = sorted(p.iterdir(), key=lambda x: (x.is_file(), x.name))
            if not items:
                return f"「{label}」目录是空的"
            lines = [("文件 " if x.is_file() else "文件夹 ") + x.name for x in items[:20]]
            more = f"（共 {len(items)} 项，仅显示前 20 项）" if len(items) > 20 else f"（共 {len(items)} 项）"
            return f"「{label}」目录内容：\n" + "\n".join(lines) + "\n" + more
    except Exception as e:  # noqa: BLE001
        return f"执行「{label}」时出错：{redact(e)}"
    return f"未知操作：{t}"
