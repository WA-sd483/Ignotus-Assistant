# -*- coding: utf-8 -*-
"""真实鼠标：移动 / 按下 / 抬起；检查某个点上露出的是哪个窗口；查询最近有没有动鼠标键盘。

★只在工作线程里调用；模块 import 不碰系统（测试用假实现替换）。
"""
from __future__ import annotations

import ctypes
import sys
import time

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
GA_ROOT = 2


def _require_windows():
    if sys.platform != "win32":
        raise RuntimeError("鼠标操作只支持 Windows")


def _user32():
    _require_windows()
    return ctypes.windll.user32


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("rcMonitor", ctypes.c_long * 4),
                ("rcWork", ctypes.c_long * 4), ("dwFlags", ctypes.c_uint)]


MONITOR_DEFAULTTONEAREST = 2


def screen_rect_at_cursor() -> tuple:
    """鼠标所在显示器的**物理**矩形 `(left, top, width, height)`；取不到返回 None。

    与 `vision.grab_screen()` 抓的是同一块屏（「鼠标所在的那块屏幕」）。
    只在主线程的截图成功之后调；未做 DPI 感知的系统会拿到缩放后的值 —— 与截图尺寸对不上时
    调用方（main）直接回退成 `(0, 0, 截图宽, 截图高)`。
    """
    try:
        u32 = _user32()
        pt = _POINT()
        if not u32.GetCursorPos(ctypes.byref(pt)):
            return None
        u32.MonitorFromPoint.argtypes = [_POINT, ctypes.c_ulong]
        u32.MonitorFromPoint.restype = ctypes.c_void_p
        hmon = u32.MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return None
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        u32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        if not u32.GetMonitorInfoW(ctypes.c_void_p(int(hmon)), ctypes.byref(info)):
            return None
        l, t, r, b = int(info.rcMonitor[0]), int(info.rcMonitor[1]), \
            int(info.rcMonitor[2]), int(info.rcMonitor[3])
        if r <= l or b <= t:
            return None
        return (l, t, r - l, b - t)
    except Exception:  # noqa: BLE001
        return None


def in_canvas(x: int, y: int, canvas_w: int, canvas_h: int) -> bool:
    """模型给的坐标是不是落在那张截图画布里（左上角 (0,0)，右下角 (cw-1, ch-1)）。"""
    try:
        return 0 <= int(x) < int(canvas_w) and 0 <= int(y) < int(canvas_h)
    except (TypeError, ValueError):
        return False


def map_canvas_point(x: int, y: int, canvas_w: int, canvas_h: int, rect) -> tuple:
    """**画布像素 → 真实屏幕物理像素**（纯函数）。

    `canvas_w/h`：模型看到的那张截图的尺寸；`rect`：那块屏的物理矩形 `(left, top, width, height)`。
    取像素中心映射（`(x+0.5)·物理宽/画布宽`），画布边缘的像素也落在屏内。
    """
    left, top, width, height = (int(v) for v in rect)
    cw = max(1, int(canvas_w))
    ch = max(1, int(canvas_h))
    px = int(left) + int(round((float(x) + 0.5) * float(width) / float(cw)))
    py = int(top) + int(round((float(y) + 0.5) * float(height) / float(ch)))
    # 夹回这块屏的物理范围（最右/最下取 width-1 / height-1）
    px = max(int(left), min(int(left) + int(width) - 1, px))
    py = max(int(top), min(int(top) + int(height) - 1, py))
    return px, py


def cursor_pos() -> tuple:
    u32 = _user32()
    pt = _POINT()
    u32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def move_to(x: int, y: int) -> None:
    u32 = _user32()
    u32.SetCursorPos(int(x), int(y))


def click_at(x: int, y: int) -> None:
    """把鼠标移到 (x, y)，按下、抬起；**鼠标留在原地，不挪回去**。"""
    move_to(int(x), int(y))
    time.sleep(0.03)
    u32 = _user32()
    u32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.03)
    u32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def window_at_point(x: int, y: int) -> int:
    """屏幕 (x, y) 这个点上**露出来的是哪个顶层窗口**（被别的窗口挡住 ⇒ 不是目标窗口）。"""
    try:
        u32 = _user32()
        pt = _POINT(int(x), int(y))
        child = u32.WindowFromPoint(pt)
        if not child:
            return 0
        u32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        u32.GetAncestor.restype = ctypes.c_void_p
        root = u32.GetAncestor(ctypes.c_void_p(int(child)), GA_ROOT)
        return int(root or 0)
    except Exception:  # noqa: BLE001
        return 0


def idle_seconds() -> float:
    """距离上一次真实鼠标 / 键盘输入过了多少秒（GetLastInputInfo）。"""
    try:
        u32 = _user32()
        info = _LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not u32.GetLastInputInfo(ctypes.byref(info)):
            return 999.0
        tick = u32.GetTickCount() & 0xFFFFFFFF
        return float(((tick - info.dwTime) & 0xFFFFFFFF) / 1000.0)
    except Exception:  # noqa: BLE001
        return 999.0


def wait_for_idle(max_wait: float = 30.0, quiet: float = 1.0, *,
                  sleep=time.sleep, clock=time.monotonic, poll: float = 0.1) -> bool:
    """老师最近 1 秒内动过鼠标或键盘 ⇒ 等他停下来，最多等 30 秒。按时停手返回 True。"""
    deadline = clock() + float(max_wait)
    while True:
        if idle_seconds() >= quiet:
            return True
        if clock() >= deadline:
            return False
        sleep(poll)


__all__ = ["click_at", "cursor_pos", "idle_seconds", "in_canvas", "map_canvas_point",
           "move_to", "screen_rect_at_cursor", "wait_for_idle", "window_at_point"]
