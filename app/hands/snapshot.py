# -*- coding: utf-8 -*-
"""把读到的控件整理成**带编号的清单**、算指纹、在新清单里找回原来的控件。

纯数据函数（不碰系统）。方案 §4 / §5.2 / §11：
  - 只保留「在屏幕上、能点或能输入」的控件，按从上到下编号（从 1 开始）；
  - 名字最多 30 个字；名字完全相同的有 6 个以上时只列前 5 个，后面写「另有 N 个同名」；
  - 输入框只说有内容 / 空，**不说内容**；
  - 指纹 = 每个控件的角色、名字、值、选中状态合起来的一个数。
"""
from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field

MAX_NAME_CHARS = 30
COLLAPSE_AT = 6
COLLAPSE_SHOW = 5

# 能点的控件角色（取自 `docs/02 §63` 记录的实测：与参考项目同一份列表）
CLICKABLE_ROLES = frozenset({
    "Button", "CheckBox", "RadioButton", "MenuItem", "ListItem", "TreeItem",
    "TabItem", "Hyperlink", "ComboBox", "SplitButton", "DataItem", "Slider",
    "Spinner",
})
# 能输入的控件角色
INPUT_ROLES = frozenset({"Edit", "Document", "Spinner", "ComboBox"})
ACTION_ROLES = CLICKABLE_ROLES | INPUT_ROLES

# 点了只看不出变化（只是让光标 / 焦点进去）的角色 —— 方案 §5.2：
# 「输入框、纯文本区域、文档没法用有没有变化判断点击…… 当成「已点击，无法确认」」。
FOCUS_ONLY_ROLES = frozenset({"Edit", "Document", "Text", "Pane"})

ROLE_LABELS = {
    "Button": "按钮", "CheckBox": "复选框", "RadioButton": "单选框",
    "MenuItem": "菜单项", "ListItem": "列表项", "TreeItem": "树节点",
    "TabItem": "标签页", "Hyperlink": "链接", "ComboBox": "下拉框",
    "SplitButton": "拆分按钮", "DataItem": "数据项", "Slider": "滑块",
    "Spinner": "微调框", "Edit": "输入框", "Document": "文档",
    "Text": "文本", "Image": "图片", "Window": "窗口", "Pane": "面板",
    "Group": "分组", "Menu": "菜单", "MenuBar": "菜单栏", "ToolBar": "工具栏",
    "List": "列表", "Tree": "树", "Tab": "标签栏", "Custom": "自定义控件",
    "ScrollBar": "滚动条", "Header": "表头", "HeaderItem": "表头项",
    "Table": "表格", "DataGrid": "数据表", "Separator": "分隔线",
    "TitleBar": "标题栏", "ToolTip": "提示", "StatusBar": "状态栏",
    "ProgressBar": "进度条", "Calendar": "日历", "Thumb": "滑块",
}


def role_label(role: str, localized: str = "") -> str:
    if localized.strip():
        return localized.strip()
    return ROLE_LABELS.get(str(role), str(role) or "控件")


@dataclass
class Control:
    """一个能点或能输入的控件（编号只在这次清单里有效）。"""

    index: int
    role: str
    name: str
    rect: tuple = (0, 0, 0, 0)       # (left, top, right, bottom) 物理像素
    role_text: str = ""
    enabled: bool = True
    offscreen: bool = False
    password: bool = False
    value: str = ""
    toggle: int = -1                  # -1 无该状态；0 关 / 1 开 / 2 不确定
    expand: int = -1                  # -1 无该状态；0 收起 / 1 展开 / 2 部分 / 3 叶子
    selected: bool = False
    automation_id: str = ""
    class_name: str = ""

    @property
    def label(self) -> str:
        """给人看的名字（没名字就用角色名）。"""
        return self.name.strip() or ROLE_LABELS.get(self.role, self.role_text or self.role)

    @property
    def center(self) -> tuple:
        l, t, r, b = self.rect
        return ((int(l) + int(r)) // 2, (int(t) + int(b)) // 2)


@dataclass
class Snapshot:
    """一次读取的完整结果（**只在工作线程里保存**，主线程只拿它的文字）。"""

    gen: int = 0
    hwnd: int = 0
    title: str = ""
    process: str = ""
    pid: int = 0
    minimized: bool = False
    controls: list = field(default_factory=list)
    # 同一程序当时的所有顶层窗口：((hwnd, title, minimized), …) ——
    # 判「同一个程序弹出了新窗口」用（方案 §5.2 第 4 条）。
    windows: tuple = ()

    @property
    def fingerprint(self):
        return fingerprint(self.controls)


def _as_int(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _rect_of(raw) -> tuple:
    r = raw.get("rect")
    if isinstance(r, (tuple, list)) and len(r) == 4:
        return tuple(_as_int(x) for x in r)
    return (_as_int(raw.get("left")), _as_int(raw.get("top")),
            _as_int(raw.get("right")), _as_int(raw.get("bottom")))


def is_actionable(raw) -> bool:
    """在屏幕上、可用、角色能点或能输入、有面积。"""
    role = str(raw.get("role") or "")
    if role not in ACTION_ROLES:
        return False
    if raw.get("offscreen"):
        return False
    if raw.get("enabled") is False:
        return False
    rect = _rect_of(raw)
    if rect[2] - rect[0] <= 0 or rect[3] - rect[1] <= 0:
        return False
    return True


def control_from_raw(raw, index: int) -> Control:
    role = str(raw.get("role") or "")
    return Control(
        index=int(index),
        role=role,
        name=str(raw.get("name") or "").strip(),
        rect=_rect_of(raw),
        role_text=str(raw.get("localized") or raw.get("role_text") or "").strip(),
        enabled=raw.get("enabled") is not False,
        offscreen=bool(raw.get("offscreen")),
        password=bool(raw.get("password")),
        value=str(raw.get("value") or ""),
        toggle=_as_int(raw.get("toggle"), -1),
        expand=_as_int(raw.get("expand"), -1),
        selected=bool(raw.get("selected")),
        automation_id=str(raw.get("automation_id") or ""),
        class_name=str(raw.get("class_name") or ""),
    )


def filter_actionable(raw_controls) -> list:
    """只保留在屏幕上、能点或能输入的控件，按从上到下（同高从左到右）编号。"""
    kept = [raw for raw in (raw_controls or []) if is_actionable(raw)]
    kept.sort(key=lambda raw: (_rect_of(raw)[1], _rect_of(raw)[0],
                               _rect_of(raw)[3], _rect_of(raw)[2]))
    return [control_from_raw(raw, i + 1) for i, raw in enumerate(kept)]


def build_snapshot(raw_controls, *, window=None, gen: int = 0) -> Snapshot:
    """由原始控件数据造一次快照。`window` 是 `windows.window_info()` 的那份 dict。"""
    w = window or {}
    return Snapshot(
        gen=int(gen),
        hwnd=_as_int(w.get("hwnd")),
        title=str(w.get("title") or ""),
        process=str(w.get("process") or ""),
        pid=_as_int(w.get("pid")),
        minimized=bool(w.get("minimized")),
        controls=filter_actionable(raw_controls),
        windows=tuple(tuple(x) for x in (w.get("windows") or ())),
    )


def _short(name: str) -> str:
    s = str(name or "").strip()
    return s if len(s) <= MAX_NAME_CHARS else s[:MAX_NAME_CHARS]


def state_suffix(c: Control) -> str:
    """清单行尾的状态（输入框只写有内容 / 空，**不写内容本身**）。"""
    bits = []
    if c.role == "Edit" or c.role == "Document":
        bits.append("有内容" if c.value else "空")
    elif c.toggle >= 0:
        bits.append("已勾选" if c.toggle == 1 else ("未勾选" if c.toggle == 0 else "勾选状态不明"))
    if c.expand in (0, 1, 2):
        bits.append({0: "已折叠", 1: "已展开", 2: "部分展开"}[c.expand])
    if c.selected:
        bits.append("已选中")
    return "（" + "，".join(bits) + "）" if bits else ""


def format_snapshot(snap: Snapshot) -> str:
    """模型看到的那份文字清单（方案 §4 的格式）。"""
    title = str(snap.title or "窗口")
    head = f"窗口：{title}（{'已最小化' if snap.minimized else '未最小化'}）"
    lines = [head]
    total = Counter(c.name for c in snap.controls if c.name)
    shown = Counter()
    for c in snap.controls:
        key = c.name
        if key and total[key] >= COLLAPSE_AT:
            if shown[key] >= COLLAPSE_SHOW:
                if shown[key] == COLLAPSE_SHOW:
                    lines.append(f"   另有 {total[key] - COLLAPSE_SHOW} 个同名")
                shown[key] += 1
                continue
            shown[key] += 1
        name = _short(c.name)
        label = ROLE_LABELS.get(c.role, c.role_text or c.role)
        body = f"{label} {name}".strip() if name else label
        lines.append(f"{c.index:>2d}. {body}{state_suffix(c)}")
    if not snap.controls:
        lines.append("（没有读到可以点或可以输入的控件）")
    return "\n".join(lines)


def fingerprint(controls) -> str:
    """整份清单的指纹：角色、名字、值、选中 / 勾选 / 展开状态合起来算一个数。"""
    h = hashlib.sha1()
    for c in controls or ():
        h.update(str(c.role).encode("utf-8", "replace"))
        h.update(b"\x1f")
        h.update(str(c.name).encode("utf-8", "replace"))
        h.update(b"\x1f")
        h.update(str(c.value).encode("utf-8", "replace"))
        h.update(b"\x1f")
        h.update(str(int(c.selected)).encode("ascii"))
        h.update(b"\x1f")
        h.update(str(int(c.toggle)).encode("ascii"))
        h.update(b"\x1f")
        h.update(str(int(c.expand)).encode("ascii"))
        h.update(b"\x1e")
    return h.hexdigest()


def state_of(c: Control) -> tuple:
    """目标控件自己的状态（名字、值、选中、勾选、展开）。"""
    return (str(c.name), str(c.value), int(c.toggle), int(c.expand), bool(c.selected))


def refind(old: Control, controls):
    """在新的清单里找回原来的控件（先按自动化 ID + 角色 + 名字，再看距离最近）。"""
    pool = [c for c in (controls or ()) if c.role == old.role]
    if old.automation_id:
        same_id = [c for c in pool if c.automation_id == old.automation_id]
        if same_id:
            pool = same_id
    same_name = [c for c in pool if c.name == old.name]
    if same_name:
        pool = same_name
    if not pool:
        return None
    ox, oy = old.center

    def dist(c):
        cx, cy = c.center
        return abs(cx - ox) + abs(cy - oy)

    return min(pool, key=dist)


def same_target_changed(old_snap: Snapshot, new_snap: Snapshot, target: Control) -> bool:
    """「目标控件自己的状态」有没有变（找不到原控件也算变了）。"""
    found = refind(target, new_snap.controls)
    if found is None:
        return True
    return state_of(found) != state_of(target)


def windows_gained(old_snap: Snapshot, new_snap: Snapshot) -> list:
    """同一个程序是不是弹出了新窗口（返回新出现的窗口的标题列表）。"""
    old = {int(w[0]) for w in (old_snap.windows or ()) if w}
    out = []
    for w in (new_snap.windows or ()):
        if not w:
            continue
        try:
            hwnd = int(w[0])
        except (TypeError, ValueError):
            continue
        if hwnd not in old:
            out.append(str(w[1]) if len(w) > 1 else "")
    return out


def outcome_changed(old_snap: Snapshot, new_snap: Snapshot, target: Control):
    """方案 §5.2 的四样：控件总数 / 整份清单指纹 / 目标控件状态 / 窗口状态。

    返回 `(changed: bool, detail: str)`；detail 是给灰字用的一句「已…」。
    """
    found = refind(target, new_snap.controls)
    if found is not None:
        if found.toggle >= 0 and old_snap and target.toggle >= 0 and found.toggle != target.toggle:
            return True, "已勾选" if found.toggle == 1 else "已取消勾选"
        if found.expand in (0, 1, 2) and target.expand in (0, 1, 2) and found.expand != target.expand:
            return True, "已展开" if found.expand == 1 else "已折叠"
    if len(new_snap.controls) != len(old_snap.controls):
        return True, "已生效"
    if new_snap.fingerprint != old_snap.fingerprint:
        return True, "已生效"
    if same_target_changed(old_snap, new_snap, target):
        return True, "已生效"
    if bool(new_snap.minimized) != bool(old_snap.minimized):
        return True, "已生效"
    if windows_gained(old_snap, new_snap):
        return True, "已生效"
    return False, ""


__all__ = [
    "ACTION_ROLES", "CLICKABLE_ROLES", "COLLAPSE_AT", "COLLAPSE_SHOW",
    "Control", "FOCUS_ONLY_ROLES", "INPUT_ROLES", "MAX_NAME_CHARS", "ROLE_LABELS",
    "Snapshot", "build_snapshot", "control_from_raw", "filter_actionable",
    "fingerprint", "format_snapshot", "is_actionable", "outcome_changed",
    "refind", "role_label", "same_target_changed", "state_of", "state_suffix",
    "windows_gained",
]
