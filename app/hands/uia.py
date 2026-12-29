# -*- coding: utf-8 -*-
"""UI Automation 的 ctypes 封装：读取控件、设置输入框的文字、关闭窗口。

按《IgnotusAssistant-手部操作方案-2026-12-18.md》§11：
  - **只用 Python 标准库 ctypes，不加任何依赖**；
  - **方法编号从 Windows SDK 头文件里取**（`UIAutomationClient.h` 的 vtable 顺序；
    解析报告 4.4 记录过凭记忆写错三次）—— 见下面每个槽位号的注释（= 头文件里的 0 基槽位）；
  - 只在工作线程里调用（读一次 0.1~1 秒）；模块 import 不碰系统。

本模块只做「读原始数据」：把元素转成 dict（role / name / rect / toggle / expand / value / …），
筛选、编号、指纹、文案都在 `snapshot.py` / `protocol.py` 里（纯数据、可离线测）。
"""
from __future__ import annotations

import ctypes
import sys
import time
import uuid

from .snapshot import ACTION_ROLES, ROLE_LABELS  # noqa: F401  (供调用方取角色表)

# ---- 头文件里的 vtable 槽位（0 = QueryInterface；`UIAutomationClient.h` 逐条核对） ----
# IUIAutomationElement
_EL_RELEASE = 2
_EL_FIND_ALL = 6          # 0 QueryInterface,1 AddRef,2 Release,3 SetFocus,4 GetRuntimeId,5 FindFirst,6 FindAll
_EL_GET_CURRENT_PATTERN = 16
_EL_CURRENT_PROCESS_ID = 20
_EL_CURRENT_CONTROL_TYPE = 21
_EL_CURRENT_LOCALIZED_TYPE = 22
_EL_CURRENT_NAME = 23
_EL_CURRENT_IS_ENABLED = 28
_EL_CURRENT_AUTOMATION_ID = 29
_EL_CURRENT_CLASS_NAME = 30
_EL_CURRENT_IS_PASSWORD = 35
_EL_CURRENT_NATIVE_WINDOW_HANDLE = 36
_EL_CURRENT_IS_OFFSCREEN = 38
_EL_CURRENT_BOUNDING_RECTANGLE = 43
# IUIAutomationElementArray: 0..2 IUnknown, 3 get_Length, 4 GetElement
_ARR_LENGTH = 3
_ARR_GET_ELEMENT = 4
# IUIAutomation: 5 GetRootElement, 6 ElementFromHandle, 21 CreateTrueCondition
_UIA_ROOT = 5
_UIA_ELEMENT_FROM_HANDLE = 6
_UIA_CREATE_TRUE_CONDITION = 21
# 模式接口（槽位；同样是头文件里的 0 基槽位 = 解析输出里「打印号 − 3」）
_PAT_RELEASE = 2
_VALUE_SET_VALUE = 3
_VALUE_CURRENT_VALUE = 4
_VALUE_IS_READONLY = 5
_TOGGLE_TOGGLE = 3
_TOGGLE_STATE = 4
_EXPAND_EXPAND = 3
_EXPAND_STATE = 5
_WINDOW_CLOSE = 3
_SELECTION_IS_SELECTED = 6

# 模式 ID（`UIAutomationClient.h` 的 `const long UIA_xxxPatternId`）
UIA_InvokePatternId = 10000
UIA_ValuePatternId = 10002
UIA_RangeValuePatternId = 10003
UIA_ExpandCollapsePatternId = 10005
UIA_WindowPatternId = 10009
UIA_SelectionItemPatternId = 10010
UIA_TogglePatternId = 10015
UIA_LegacyIAccessiblePatternId = 10018

TREE_SCOPE_SUBTREE = 7
WM_CLOSE = 0x0010

CONTROL_TYPES = {
    50000: "Button", 50001: "Calendar", 50002: "CheckBox", 50003: "ComboBox",
    50004: "Edit", 50005: "Hyperlink", 50006: "Image", 50007: "ListItem",
    50008: "List", 50009: "Menu", 50010: "MenuBar", 50011: "MenuItem",
    50012: "ProgressBar", 50013: "RadioButton", 50014: "ScrollBar", 50015: "Slider",
    50016: "Spinner", 50017: "StatusBar", 50018: "Tab", 50019: "TabItem",
    50020: "Text", 50021: "ToolBar", 50022: "ToolTip", 50023: "Tree",
    50024: "TreeItem", 50025: "Custom", 50026: "Group", 50027: "Thumb",
    50028: "DataGrid", 50029: "DataItem", 50030: "Document", 50031: "SplitButton",
    50032: "Window", 50033: "Pane", 50034: "Header", 50035: "HeaderItem",
    50036: "Table", 50037: "TitleBar", 50038: "Separator",
}

CLSID_CUIAutomation = "ff48dba4-60ef-4201-aa87-54103eef594e"
IID_IUIAutomation = "30cbe57d-d9d0-452a-ab13-7ac5ac4825ee"

_CALLTYPE = getattr(ctypes, "WINFUNCTYPE", None)


class _GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16),
                ("d", ctypes.c_ubyte * 8)]


def _guid(s: str):
    h = s.replace("-", "")
    g = _GUID()
    g.a = int(h[0:8], 16)
    g.b = int(h[8:12], 16)
    g.c = int(h[12:16], 16)
    for i in range(8):
        g.d[i] = int(h[16 + 2 * i:18 + 2 * i], 16)
    return g


def _require_windows():
    if sys.platform != "win32" or _CALLTYPE is None:
        raise RuntimeError("UI Automation 只支持 Windows")


class _Com:
    """最小的 COM vtable 调用器（ctypes）。"""

    def __init__(self):
        _require_windows()
        self.ole32 = ctypes.windll.ole32
        self.oleaut32 = ctypes.windll.oleaut32
        self._init = False

    @staticmethod
    def _fn(obj, slot, *argtypes):
        vt = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return _CALLTYPE(ctypes.c_int32, ctypes.c_void_p, *argtypes)(vt[slot])

    @staticmethod
    def hr(r, what: str) -> None:
        if r != 0:
            raise OSError(f"{what} HRESULT 0x{r & 0xFFFFFFFF:08X}")

    @staticmethod
    def release(obj) -> None:
        if not obj:
            return
        try:
            _Com._fn(obj, 2)(obj)
        except Exception:  # noqa: BLE001
            pass

    def start(self):
        self.ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        r = self.ole32.CoInitializeEx(None, 0)       # COINIT_MULTITHREADED
        self._init = r in (0, 1)
        self.ole32.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                                ctypes.c_void_p, ctypes.c_void_p]
        self.ole32.CoCreateInstance.restype = ctypes.c_int32
        cls, iid = _guid(CLSID_CUIAutomation), _guid(IID_IUIAutomation)
        self.aut = ctypes.c_void_p()
        r = self.ole32.CoCreateInstance(ctypes.byref(cls), None, 1, ctypes.byref(iid),
                                        ctypes.byref(self.aut))
        self.hr(r, "CoCreateInstance(CUIAutomation)")
        return self

    def stop(self):
        try:
            self.release(getattr(self, "aut", None))
        finally:
            self.aut = None
            if self._init:
                try:
                    self.ole32.CoUninitialize()
                except Exception:  # noqa: BLE001
                    pass

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
        return False

    # ---- 基础读取 ----
    def _get_int(self, obj, slot) -> int:
        v = ctypes.c_int(0)
        self.hr(self._fn(obj, slot, ctypes.c_void_p)(obj, ctypes.byref(v)), "get int")
        return int(v.value)

    def _get_bool(self, obj, slot) -> bool:
        return bool(self._get_int(obj, slot))

    def _get_str(self, obj, slot) -> str:
        p = ctypes.c_void_p()
        r = self._fn(obj, slot, ctypes.c_void_p)(obj, ctypes.byref(p))
        if r != 0 or not p.value:
            return ""
        try:
            return ctypes.wstring_at(p.value)
        finally:
            self.oleaut32.SysFreeString(p)

    def _get_rect(self, obj):
        from ctypes import wintypes
        r = wintypes.RECT()
        self.hr(self._fn(obj, _EL_CURRENT_BOUNDING_RECTANGLE, ctypes.c_void_p)(obj, ctypes.byref(r)),
                "get rect")
        return int(r.left), int(r.top), int(r.right), int(r.bottom)

    def _pattern(self, el, pattern_id: int):
        """取元素上的模式接口；不支持返回 None。"""
        out = ctypes.c_void_p()
        try:
            r = self._fn(el, _EL_GET_CURRENT_PATTERN, ctypes.c_int, ctypes.c_void_p)(
                el, int(pattern_id), ctypes.byref(out))
        except Exception:  # noqa: BLE001
            return None
        if r != 0 or not out.value:
            return None
        return out

    def _element_from_handle(self, hwnd: int):
        el = ctypes.c_void_p()
        r = self._fn(self.aut, _UIA_ELEMENT_FROM_HANDLE, ctypes.c_void_p, ctypes.c_void_p)(
            self.aut, ctypes.c_void_p(int(hwnd)), ctypes.byref(el))
        if r != 0 or not el.value:
            return None
        return el

    # ---- 对外：读取一个窗口里的控件 ----
    def read_controls(self, hwnd: int) -> list:
        """读一个窗口的全部后代元素，返回**在屏幕上、能点或能输入**的原始数据列表。"""
        el = self._element_from_handle(hwnd)
        if el is None:
            return []
        cond = ctypes.c_void_p()
        arr = ctypes.c_void_p()
        try:
            r = self._fn(self.aut, _UIA_CREATE_TRUE_CONDITION, ctypes.c_void_p)(
                self.aut, ctypes.byref(cond))
            if r != 0 or not cond.value:
                return []
            r = self._fn(el, _EL_FIND_ALL, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(
                el, TREE_SCOPE_SUBTREE, cond, ctypes.byref(arr))
            if r != 0 or not arr.value:
                return []
            n = self._get_int(arr, _ARR_LENGTH)
            out = []
            for i in range(int(n)):
                child = ctypes.c_void_p()
                rr = self._fn(arr, _ARR_GET_ELEMENT, ctypes.c_int, ctypes.c_void_p)(
                    arr, i, ctypes.byref(child))
                if rr != 0 or not child.value:
                    continue
                try:
                    raw = self._describe(child)
                    if raw is not None:
                        out.append(raw)
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    self.release(child)
            return out
        finally:
            self.release(arr)
            self.release(cond)
            self.release(el)

    def _describe(self, el):
        """把一个元素转成 raw dict；不是能点 / 能输入的就返回 None（省掉模式调用）。"""
        from .snapshot import is_actionable
        try:
            code = self._get_int(el, _EL_CURRENT_CONTROL_TYPE)
        except Exception:  # noqa: BLE001
            return None
        role = CONTROL_TYPES.get(code, "Custom")
        if role not in ACTION_ROLES:
            return None
        try:
            raw = {
                "role": role,
                "name": self._get_str(el, _EL_CURRENT_NAME),
                "localized": self._get_str(el, _EL_CURRENT_LOCALIZED_TYPE),
                "enabled": self._get_bool(el, _EL_CURRENT_IS_ENABLED),
                "offscreen": self._get_bool(el, _EL_CURRENT_IS_OFFSCREEN),
                "password": self._get_bool(el, _EL_CURRENT_IS_PASSWORD),
                "automation_id": self._get_str(el, _EL_CURRENT_AUTOMATION_ID),
                "class_name": self._get_str(el, _EL_CURRENT_CLASS_NAME),
                "rect": self._get_rect(el),
                "value": "", "toggle": -1, "expand": -1, "selected": False,
            }
            # 先做「在屏幕上、可用、有面积」的粗筛，不通过就不调模式（省时间）
            if not is_actionable(raw):
                return None
            if role in ("Edit", "Document", "ComboBox", "Spinner"):
                pat = self._pattern(el, UIA_ValuePatternId)
                if pat:
                    try:
                        raw["value"] = self._get_str(pat, _VALUE_CURRENT_VALUE)
                    finally:
                        self.release(pat)
            if role in ("CheckBox", "RadioButton", "MenuItem", "ListItem", "TreeItem",
                        "TabItem", "Button", "DataItem"):
                pat = self._pattern(el, UIA_TogglePatternId)
                if pat:
                    try:
                        raw["toggle"] = self._get_int(pat, _TOGGLE_STATE)
                    finally:
                        self.release(pat)
            if role in ("MenuItem", "ListItem", "TreeItem", "TabItem", "ComboBox",
                        "SplitButton", "Button"):
                pat = self._pattern(el, UIA_ExpandCollapsePatternId)
                if pat:
                    try:
                        raw["expand"] = self._get_int(pat, _EXPAND_STATE)
                    finally:
                        self.release(pat)
            if role in ("ListItem", "TreeItem", "TabItem", "DataItem"):
                pat = self._pattern(el, UIA_SelectionItemPatternId)
                if pat:
                    try:
                        raw["selected"] = self._get_bool(pat, _SELECTION_IS_SELECTED)
                    finally:
                        self.release(pat)
            return raw
        except Exception:  # noqa: BLE001
            return None

    # ---- 对外：给输入框设置文字（不是按键） ----
    def set_value(self, hwnd: int, target: dict, text: str) -> tuple:
        """找到 `target` 对应的输入框，调用它的 ValuePattern.SetValue。

        返回 `(ok, reason)`；reason ∈ ok / unsupported / readonly / not_found / error。
        输入框不支持「设置文字」时如实返回 unsupported —— **不改用按键**（方案 §5.1）。
        """
        el = self._element_from_handle(hwnd)
        if el is None:
            return False, "not_found"
        cond = ctypes.c_void_p()
        arr = ctypes.c_void_p()
        best = ctypes.c_void_p()
        best_dist = None
        try:
            r = self._fn(self.aut, _UIA_CREATE_TRUE_CONDITION, ctypes.c_void_p)(
                self.aut, ctypes.byref(cond))
            if r != 0 or not cond.value:
                return False, "error"
            r = self._fn(el, _EL_FIND_ALL, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(
                el, TREE_SCOPE_SUBTREE, cond, ctypes.byref(arr))
            if r != 0 or not arr.value:
                return False, "not_found"
            n = self._get_int(arr, _ARR_LENGTH)
            for i in range(int(n)):
                child = ctypes.c_void_p()
                rr = self._fn(arr, _ARR_GET_ELEMENT, ctypes.c_int, ctypes.c_void_p)(
                    arr, i, ctypes.byref(child))
                if rr != 0 or not child.value:
                    continue
                try:
                    if self._get_int(child, _EL_CURRENT_CONTROL_TYPE) not in (
                            50004, 50030, 50003, 50016):      # Edit / Document / ComboBox / Spinner
                        self.release(child)
                        continue
                    if self._get_bool(child, _EL_CURRENT_IS_PASSWORD):
                        self.release(child)
                        continue
                    name = self._get_str(child, _EL_CURRENT_NAME)
                    auto_id = self._get_str(child, _EL_CURRENT_AUTOMATION_ID)
                    role = CONTROL_TYPES.get(self._get_int(child, _EL_CURRENT_CONTROL_TYPE), "")
                    if role != target.get("role") or name != target.get("name"):
                        self.release(child)
                        continue
                    if target.get("automation_id") and auto_id != target.get("automation_id"):
                        self.release(child)
                        continue
                    # 同名时取离原位置最近的
                    try:
                        rc = self._get_rect(child)
                    except Exception:  # noqa: BLE001
                        rc = (0, 0, 0, 0)
                    tr = target.get("rect") or (0, 0, 0, 0)
                    d = abs((rc[0] + rc[2]) // 2 - (tr[0] + tr[2]) // 2) + \
                        abs((rc[1] + rc[3]) // 2 - (tr[1] + tr[3]) // 2)
                    if best_dist is None or d < best_dist:
                        if best.value:
                            self.release(best)
                        best = child
                        best_dist = d
                    else:
                        self.release(child)
                except Exception:  # noqa: BLE001
                    self.release(child)
            if not best.value:
                return False, "not_found"
            pat = self._pattern(best, UIA_ValuePatternId)
            if not pat:
                return False, "unsupported"
            try:
                try:
                    readonly = self._get_bool(pat, _VALUE_IS_READONLY)
                except Exception:  # noqa: BLE001
                    readonly = False
                if readonly:
                    return False, "readonly"
                r = self._fn(pat, _VALUE_SET_VALUE, ctypes.c_void_p)(
                    pat, ctypes.c_wchar_p(str(text)))
                if r != 0:
                    return False, "error"
                return True, "ok"
            finally:
                self.release(pat)
        finally:
            self.release(best)
            self.release(arr)
            self.release(cond)
            self.release(el)

    # ---- 对外：关闭窗口（WindowPattern.Close，效果等同点右上角叉） ----
    def close_window(self, hwnd: int) -> bool:
        el = self._element_from_handle(hwnd)
        if el is None:
            return False
        try:
            pat = self._pattern(el, UIA_WindowPatternId)
            if pat:
                try:
                    r = self._fn(pat, _WINDOW_CLOSE)(pat)
                    if r == 0:
                        return True
                finally:
                    self.release(pat)
            # 兜底：窗口没实现 WindowPattern ⇒ 等价于点右上角的叉（PostMessage WM_CLOSE）
            try:
                u32 = ctypes.windll.user32
                return bool(u32.PostMessageW(ctypes.c_void_p(int(hwnd)), WM_CLOSE, 0, 0))
            except Exception:  # noqa: BLE001
                return False
        finally:
            self.release(el)


def read_controls(hwnd: int) -> list:
    """便捷入口：读一个窗口里能点或能输入的控件（在工作线程里调用）。"""
    with _Com() as c:
        return c.read_controls(hwnd)


def set_value(hwnd: int, target: dict, text: str) -> tuple:
    """便捷入口：给输入框设置文字。"""
    with _Com() as c:
        return c.set_value(hwnd, target, text)


def close_window(hwnd: int) -> bool:
    """便捷入口：关闭窗口。"""
    with _Com() as c:
        return c.close_window(hwnd)


def wait(seconds: float) -> None:
    time.sleep(seconds)


__all__ = [
    "CONTROL_TYPES", "TREE_SCOPE_SUBTREE", "UIA_ExpandCollapsePatternId",
    "UIA_InvokePatternId", "UIA_RangeValuePatternId", "UIA_SelectionItemPatternId",
    "UIA_TogglePatternId", "UIA_ValuePatternId", "UIA_WindowPatternId",
    "close_window", "read_controls", "set_value",
]
