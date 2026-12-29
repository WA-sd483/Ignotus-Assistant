# -*- coding: utf-8 -*-
"""Win32 窗口枚举 / 查找 / 最小化恢复 / 提到最前（纯 ctypes，不加依赖）。

★只在工作线程里调用；模块 import 不碰系统（非 Windows 也能 import，测试用假实现）。
"""
from __future__ import annotations

import ctypes
import os
import sys

SW_RESTORE = 9
SW_SHOWNA = 8
HWND_TOP = 0
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
DWMWA_CLOAKED = 14


def _require_windows():
    if sys.platform != "win32":
        raise RuntimeError("窗口操作只支持 Windows")


def _user32():
    _require_windows()
    return ctypes.windll.user32


def _process_name(pid: int) -> str:
    """进程的可执行文件名（不带 .exe，例如 Taskmgr）；取不到返回空串。"""
    if not pid:
        return ""
    try:
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.OpenProcess.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_uint]
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, int(pid))
        if not handle:
            return ""
        try:
            k32.QueryFullProcessImageNameW.argtypes = [
                ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p,
                ctypes.POINTER(ctypes.c_uint)]
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_uint(1024)
            if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                name = os.path.basename(buf.value)
                return name[:-4] if name.lower().endswith(".exe") else name
        finally:
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            k32.CloseHandle(handle)
    except Exception:  # noqa: BLE001
        return ""
    return ""


def _is_cloaked(hwnd) -> bool:
    try:
        dwm = ctypes.windll.dwmapi
        cloaked = ctypes.c_int(0)
        res = dwm.DwmGetWindowAttribute(ctypes.c_void_p(int(hwnd)), DWMWA_CLOAKED,
                                        ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        return res == 0 and cloaked.value != 0
    except Exception:  # noqa: BLE001
        return False


def _title_of(u32, hwnd) -> str:
    n = u32.GetWindowTextLengthW(ctypes.c_void_p(int(hwnd)))
    if not n:
        return ""
    buf = ctypes.create_unicode_buffer(n + 2)
    u32.GetWindowTextW(ctypes.c_void_p(int(hwnd)), buf, n + 2)
    return buf.value


def _class_of(u32, hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    u32.GetClassNameW(ctypes.c_void_p(int(hwnd)), buf, 256)
    return buf.value


def list_windows() -> list:
    """当前可见、有标题的顶层窗口（按 z 序，最前的在前）。"""
    u32 = _user32()
    u32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    u32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
    u32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
    u32.GetWindowThreadProcessId.restype = ctypes.c_uint
    u32.IsIconic.argtypes = [ctypes.c_void_p]
    u32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    found = []
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_APPWINDOW = 0x00040000

    def _cb(hwnd, _lparam):
        try:
            if not u32.IsWindowVisible(hwnd):
                return True
            title = _title_of(u32, hwnd).strip()
            if not title:
                return True
            if _is_cloaked(hwnd):
                return True
            ex = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            # 工具浮窗（无主、无任务栏按钮）不算「窗口」；有主窗口的对话框（WS_EX_DLGMODALFRAME）保留。
            if (ex & WS_EX_TOOLWINDOW) and not (ex & WS_EX_APPWINDOW):
                return True
            pid = ctypes.c_uint(0)
            u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            found.append({
                "hwnd": int(hwnd),
                "title": title,
                "pid": int(pid.value),
                "process": _process_name(int(pid.value)),
                "minimized": bool(u32.IsIconic(hwnd)),
                "class_name": _class_of(u32, hwnd),
            })
        except Exception:  # noqa: BLE001
            pass
        return True

    try:
        u32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:  # noqa: BLE001
        return []
    return found


def find_windows(title: str) -> list:
    """按标题里的文字（或程序名）找窗口。返回的每一项带 `windows`（同程序全部窗口）。"""
    want = str(title or "").strip().lower()
    if not want:
        return []
    out = []
    for w in list_windows():
        if want in str(w.get("title") or "").lower() or want == str(w.get("process") or "").lower():
            item = dict(w)
            item["windows"] = same_process_windows(int(w.get("pid") or 0))
            out.append(item)
    return out


def same_process_windows(pid: int) -> tuple:
    """同一进程当时的所有可见顶层窗口：((hwnd, title, minimized), …)。"""
    if not pid:
        return ()
    return tuple((w["hwnd"], w["title"], w["minimized"])
                 for w in list_windows() if int(w.get("pid") or 0) == int(pid))


def window_info(hwnd: int) -> dict:
    """一个窗口的当前信息；窗口不存在返回 None。"""
    _require_windows()
    hwnd = int(hwnd)
    u32 = _user32()
    u32.IsWindow.argtypes = [ctypes.c_void_p]
    if not u32.IsWindow(ctypes.c_void_p(hwnd)):
        return None
    pid = ctypes.c_uint(0)
    u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
    u32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    u32.IsIconic.argtypes = [ctypes.c_void_p]
    return {
        "hwnd": hwnd,
        "title": _title_of(u32, hwnd),
        "pid": int(pid.value),
        "process": _process_name(int(pid.value)),
        "minimized": bool(u32.IsIconic(ctypes.c_void_p(hwnd))),
        "class_name": _class_of(u32, hwnd),
        "windows": same_process_windows(int(pid.value)),
    }


def window_exists(hwnd: int) -> bool:
    """这个窗口还在不在（IsWindow）。"""
    try:
        u32 = _user32()
        u32.IsWindow.argtypes = [ctypes.c_void_p]
        return bool(u32.IsWindow(ctypes.c_void_p(int(hwnd))))
    except Exception:  # noqa: BLE001
        return False


def is_minimized(hwnd: int) -> bool:
    try:
        u32 = _user32()
        u32.IsIconic.argtypes = [ctypes.c_void_p]
        return bool(u32.IsIconic(ctypes.c_void_p(int(hwnd))))
    except Exception:  # noqa: BLE001
        return False


def restore(hwnd: int) -> None:
    """把最小化的窗口恢复到屏幕上。"""
    try:
        u32 = _user32()
        u32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u32.ShowWindow(ctypes.c_void_p(int(hwnd)), SW_RESTORE)
    except Exception:  # noqa: BLE001
        pass


def bring_to_front(hwnd: int) -> bool:
    """把目标窗口提到其他窗口前面 —— **不激活、不抢键盘焦点**（SWP_NOACTIVATE）。"""
    try:
        u32 = _user32()
        u32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW
        return bool(u32.SetWindowPos(ctypes.c_void_p(int(hwnd)), ctypes.c_void_p(HWND_TOP),
                                     0, 0, 0, 0, flags))
    except Exception:  # noqa: BLE001
        return False


def foreground_window() -> int:
    """当前前台窗口的 hwnd（GetForegroundWindow）；取不到返回 0。"""
    try:
        u32 = _user32()
        u32.GetForegroundWindow.restype = ctypes.c_void_p
        return int(u32.GetForegroundWindow() or 0)
    except Exception:  # noqa: BLE001
        return 0


def _window_thread(hwnd: int) -> int:
    try:
        u32 = _user32()
        u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        u32.GetWindowThreadProcessId.restype = ctypes.c_uint
        return int(u32.GetWindowThreadProcessId(ctypes.c_void_p(int(hwnd)), None))
    except Exception:  # noqa: BLE001
        return 0


def activate_window(hwnd: int) -> bool:
    """把窗口调到最前面（最小化的先恢复，最大化的保持最大化）。**会切换键盘焦点** —— 切换窗口就是要到前台。

    返回它是否真的成了前台窗口（`GetForegroundWindow() == hwnd`）。
    Windows 限制后台程序抢前台：依次试 SetForegroundWindow → 挂到当前前台输入队列再试 →
    SwitchToThisWindow（任务栏点击走的老 API）。
    """
    hwnd = int(hwnd)
    try:
        u32 = _user32()
        u32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u32.IsIconic.argtypes = [ctypes.c_void_p]
        u32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        u32.BringWindowToTop.argtypes = [ctypes.c_void_p]
        if u32.IsIconic(ctypes.c_void_p(hwnd)):
            u32.ShowWindow(ctypes.c_void_p(hwnd), SW_RESTORE)
        u32.SetForegroundWindow(ctypes.c_void_p(hwnd))
        if foreground_window() == hwnd:
            return True
        fg = foreground_window()
        cur_tid = int(u32.GetCurrentThreadId())
        fg_tid = _window_thread(fg) if fg else 0
        attached = False
        try:
            if fg_tid and fg_tid != cur_tid:
                u32.AttachThreadInput.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_int]
                attached = bool(u32.AttachThreadInput(cur_tid, fg_tid, 1))
            if u32.IsIconic(ctypes.c_void_p(hwnd)):
                u32.ShowWindow(ctypes.c_void_p(hwnd), SW_RESTORE)
            u32.BringWindowToTop(ctypes.c_void_p(hwnd))
            u32.SetForegroundWindow(ctypes.c_void_p(hwnd))
        finally:
            if attached:
                try:
                    u32.AttachThreadInput(cur_tid, fg_tid, 0)
                except Exception:  # noqa: BLE001
                    pass
        if foreground_window() == hwnd:
            return True
        try:
            u32.SwitchToThisWindow.argtypes = [ctypes.c_void_p, ctypes.c_bool]
            u32.SwitchToThisWindow(ctypes.c_void_p(hwnd), True)
        except Exception:  # noqa: BLE001
            pass
        return foreground_window() == hwnd
    except Exception:  # noqa: BLE001
        return False


def new_windows_for_pid(pid: int, before_hwnds) -> list:
    """同一程序在 `before_hwnds` 之外新出现的可见窗口（弹窗 / 是否保存对话框）。"""
    seen = {int(h) for h in (before_hwnds or ())}
    out = []
    for w in list_windows():
        if int(w.get("pid") or 0) == int(pid) and int(w["hwnd"]) not in seen:
            out.append(w)
    return out


def list_process_windows(pid: int) -> list:
    return [w for w in list_windows() if int(w.get("pid") or 0) == int(pid)]


__all__ = [
    "activate_window", "bring_to_front", "find_windows", "foreground_window",
    "is_minimized", "list_process_windows", "list_windows", "new_windows_for_pid",
    "restore", "same_process_windows", "window_exists", "window_info",
]
