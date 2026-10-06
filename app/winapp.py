# -*- coding: utf-8 -*-
r"""进程身份（Windows AppUserModelID + 应用名）：让系统 / 管家类软件认出这是「Ignotus Assistant」。

为什么要它（2026-10-06，用户报「桌宠被当成弹窗拦截」）：
  桌宠是**无边框 + 置顶 + `Qt.Tool`（无任务栏项）**的顶层窗，而进程身份一片空白 ——
  真机探针（`tools/pet_popup_probe.py`）量到：窗口标题 literally `python`、
  `GetCurrentProcessExplicitAppUserModelID` 返回 `E_FAIL`（没有 AUMID）、
  `GetWindow(..., GW_OWNER)` 为空。本机装的**华为电脑管家**里正有一个
  `components\PCOptimization\PopUpBlockingMgr.dll`（「弹窗拦截」）——
  「匿名进程 + 无主 + 无标题 + 置顶小窗」正是那套启发式要抓的画像。

本模块只做两件事，都必须在**建任何窗口之前**做完：
  1. `SetCurrentProcessExplicitAppUserModelID(APP_ID)`：给进程一个显式身份，
     任务管理器 / 管家类软件看到的就是应用名，而不是解释器名 `python`；
  2. `APP_TITLE` 交给 `QApplication.setApplicationName(...)`（调用点在 `app/main.py`）：
     Qt 拿它给**所有没显式设标题的顶层窗**兜底 —— 桌宠 / 聊天气泡 / 状态提示 /
     思考气泡 / 手图这一票窗口的标题从此是 `Ignotus Assistant` 而不是 `python`。

★为什么必须**最早**调：AUMID 是进程级的，但窗口在**创建那一刻**把当时的身份记进窗口属性，
  晚了不生效；`setApplicationName` 同理（Qt 只在窗口创建时取一次标题兜底值）。
★非 Windows（或没有 `shell32`）⇒ 空操作，绝不抛 —— 与 `app/pet.py` 的 `_HAS_WIN32` 同一套口径。
"""
from __future__ import annotations

import ctypes
import sys

# ★两道都要查：`sys.platform` + `ctypes` 上有没有 `windll` —— 与 `app/pet.py` 的 `_HAS_WIN32`
#   同一条判据（★只写 `ctypes.windll` 的话，非 Windows 上连属性都没有，直接 AttributeError）。
_HAS_WIN32 = sys.platform == "win32" and hasattr(ctypes, "windll")

# 显式身份串：**进程级**，角色切换（爱丽丝 ↔ 艾莲）不改它 —— 一台机器上只有一个应用的窗口。
APP_ID = "IgnotusAssistant"

# 应用名：同时作为「没显式设标题的顶层窗」的标题兜底
# （真机实测：设它**之前**建的窗口，`GetWindowTextW` 读回来是 `python`）。
APP_TITLE = "Ignotus Assistant"

__all__ = ["APP_ID", "APP_TITLE", "ensure_app_id"]


def ensure_app_id(app_id: str = APP_ID) -> bool:
    """注册进程级 AppUserModelID。成功 True；非 Windows / 失败 False（**绝不抛**）。"""
    if not _HAS_WIN32:          # ★读模块级全局（不是常量快照）—— 测试注入替身时才看得见
        return False
    try:
        shell32 = ctypes.windll.shell32
        shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [ctypes.c_wchar_p]
        shell32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long
        # `S_OK` = 0；非 0 只当作「没设上」，不拦启动。
        return shell32.SetCurrentProcessExplicitAppUserModelID(str(app_id)) == 0
    except Exception:  # noqa: BLE001 —— 身份注册失败不该拦住启动
        return False