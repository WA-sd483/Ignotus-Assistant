# -*- coding: utf-8 -*-
"""设置区 · 记忆管理（2026-12-16，按《记忆与遗忘》方案 §8 阶段 6 / design.md §4.22）。

2026-12-17 用户口径简化：页面只读查看当前记忆与已遗忘记忆；不提供修改 / 删除入口，
已遗忘记忆仍可「恢复」；「停用回忆」先弹确认框（左「确认停用」、右「取消」）。

2026-12-18 用户口径（显示层分类 + 保存位置）：
- 记忆按类型（事件 / 约定 / 纠正 / 偏好 / 事实 / 身份）分成可折叠卡片，样式同权限管理的
  `_CollapsibleGroup`（标题行 hover 白→淡蓝 200ms 渐变；点击展开 / 收起）；分类内按
  **活跃程度（可提取性 R）从高到低** 排序（活跃 → 沉睡 → 已遗忘）。★只改显示顺序，
  真正的 memory.md / forgotten.md 内容与行序一个字不动（不调用 save_entries）。
- 标题下显示当前角色记忆与遗忘文档所在的保存位置，并提供「打开文件位置」「修改默认位置」。

2026-12-20 用户口径（左栏子菜单 + 一页三分区 + 保存位置并排）：
- 同一页滚动区分成「记忆 / 整理 / 遗忘」三个分区（各带与通用设置同款的小标题）；
  左栏「记忆管理」的子菜单（由 `MainWindowNavMixin` 的 `_NavSubmenu` 画）点击后只是
  平滑滚动到这里，滚动右侧时通过 `sectionChanged` 反向同步左栏选中态。
- 「记忆」只放当前记忆；「整理」放学习状态行 + 学到的 / 待确认；「遗忘」放 forgotten.md
  的条目（按类型折叠，只保留「恢复」）。
- 保存位置行：地址按可用宽度从右省略（`_LocationLabel`，完整路径留在 `full_text()`）+
  「打开文件位置」「修改默认位置」两颗按钮并排（不再放标题行）。

2026-12-27 用户口径（只读铁律 + 两处列表收敛）：
- **在软件内，角色的记忆仅可查看不可手动修改** —— 记忆 / 知识卡 / 学会的口令都没有修改 /
  删除入口；「学会的口令」账本行不再带「删除」（只剩记忆扫描行的「存进账本」）。
- 「学到的」不再列 `question` 与 `contested` 卡（它们只在「待确认」出现，避免同一张卡显示两遍）。

数据直接来自 `app.memory.store`（用户目录、按角色隔离），本面板只做展示与调用现成的
原子写接口 —— 不自己拼文件、不另写一套解析。
"""
from __future__ import annotations

import datetime as _dt
from types import SimpleNamespace

from ..theme import (COLOR_BLUE, COLOR_BLUE_BORDER, COLOR_BLUE_DARK, COLOR_BLUE_LIGHT,
                     COLOR_BORDER, COLOR_INPUT_BG, COLOR_TEXT, COLOR_TEXT_MUTED, COLOR_WHITE)

from ..common import *
from .api import _MessagePanel
from ..widgets.navigation import _HoverRow
from ..widgets.permissions import _CollapsibleGroup
from ... import learned_commands
from ...config import save_config
from ...logging_setup import get_logger
from ...memory import guard, knowledge, model, store

LOG = get_logger("ui.memory")


def _shorten_path_for_width(path, width: int, fm) -> str:
    """把保存位置按可用宽度从右省略（保留开头目录，末尾 `...`）。

    例：``C:\\Users\\xyz13\\AppData\\Local\\IgnotusAssistant\\memory\\alice``
    → ``C:\\Users\\xyz13\\AppData\\Local\\IgnotusAssistant\\...``（整段放得下则原样返回）。
    宽度连盘符都放不下时退回 Qt 的 `ElideRight`（至少还有信息）。
    """
    text = str(path or "")
    if not text or width <= 0:
        return ""
    if fm.horizontalAdvance(text) <= width:
        return text
    sep = "\\" if "\\" in text else "/"
    parts = text.split(sep)
    for n in range(len(parts) - 1, 0, -1):
        cand = sep.join(parts[:n]) + sep + "..."
        if fm.horizontalAdvance(cand) <= width:
            return cand
    return fm.elidedText(text, Qt.ElideRight, width)


class _LocationLabel(QLabel):
    """「保存位置：<路径>」单行标签（2026-12-20）。

    与「打开文件位置 / 修改默认位置」并排后，路径可用宽度变窄 —— 不能再用会撑宽布局的
    普通 QLabel（QScrollArea 关着水平滚动条，长路径会把按钮顶出视口）。水平策略用
    `Ignored`（不参与最小宽度协商），在 `resizeEvent` 里按当前宽度重算：
    `保存位置：C:\\Users\\...\\IgnotusAssistant\\...`。完整路径仍保留在 `_path`，
    `full_text()` 可读（测试 / 复制用）。
    """

    PREFIX = "保存位置："

    def __init__(self, parent=None):
        super().__init__(parent)
        self._path = ""
        self.setWordWrap(False)
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.setStyleSheet(
            "font-size:12px; color:" + COLOR_TEXT_MUTED + "; background:transparent;")
        self._refresh()

    def set_path(self, path) -> None:
        self._path = str(path or "")
        self._refresh()

    def path(self) -> str:
        return self._path

    def full_text(self) -> str:
        return self.PREFIX + self._path

    def _refresh(self) -> None:
        width = int(self.width())
        if width <= 0:
            # 尚未布局：先存完整文本（resizeEvent 会立刻按实际宽度重截）
            self.setText(self.full_text())
            return
        fm = self.fontMetrics()
        room = width - fm.horizontalAdvance(self.PREFIX)
        if room <= 0:
            self.setText(self.PREFIX)
            return
        self.setText(self.PREFIX + _shorten_path_for_width(self._path, room, fm))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._refresh()


class _MemoryRow(_HoverRow, QFrame):
    """记忆行：折叠分组内的一行（正文 + 类别·状态；已遗忘的带「恢复」按钮）。

    hover 用全项目同一条 `_HoverRow` 机制：白 #FFFFFF → 淡蓝 #E6F1FB、200ms 渐变
    （与权限管理的 `_PermRow(flat=True)` 同款）；组内行间无缝，末行补底部圆角。
    """

    HOVER_MS = 200

    def __init__(self, entry, *, state, forgotten, on_restore=None, parent=None):
        super().__init__(parent)
        self.entry = entry
        self._hover = 0.0
        self._round_bottom = False
        # 2026-12-18：展开动画平滑的关键 —— 记忆行必须是**固定高度**（同权限行 44px 的语义）。
        # 不钉高时，动画把内容区压矮 → 行内的 wordWrap QLabel 会被 QBoxLayout 逐帧压缩换行
        # （高度 68→15→68），文字在动画中反复重排（抽搐）；而且默认 sizeHint 对 wordWrap
        # 会报偏大的 113 而非真实 68，导致 `_CollapsibleGroup._measure()` 的展开目标过高、收尾回弹。
        self._fixed_h = 0
        self.setObjectName("memRow")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self._text_label = QLabel(entry.text)
        self._text_label.setWordWrap(True)
        self._text_label.setStyleSheet(
            "font-size:13px; color:" + COLOR_TEXT + "; background:transparent; border:none;")
        self._text_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        top.addWidget(self._text_label, 1)
        self._restore_btn = None
        if forgotten:
            self._restore_btn = QPushButton("恢复")
            self._restore_btn.setObjectName("outlineBtn")
            self._restore_btn.setCursor(Qt.PointingHandCursor)
            self._restore_btn.setFocusPolicy(Qt.NoFocus)
            if on_restore is not None:
                self._restore_btn.clicked.connect(lambda _=False: on_restore())
            top.addWidget(self._restore_btn, 0, Qt.AlignTop)
        lay.addLayout(top)
        self._top = top
        self._meta_label = QLabel(MemoryPanel.meta_text(entry, state))
        self._meta_label.setWordWrap(True)
        self._meta_label.setStyleSheet(
            "font-size:12px; color:" + COLOR_TEXT_MUTED + "; background:transparent; border:none;")
        lay.addWidget(self._meta_label)
        self._hover_anim = self._make_hover_anim(self.HOVER_MS)
        self._apply_bg(0.0)

    def _height_for_width(self, width: int) -> int:
        """当前宽度下的真实高度（按布局的 heightForWidth，而不是 wordWrap 的虚高 sizeHint）。"""
        width = int(width)
        if width <= 0:
            return 0
        lay = self.layout()
        if lay is None:
            return 0
        h = lay.heightForWidth(width) if lay.hasHeightForWidth() else lay.sizeHint().height()
        return max(1, int(h))

    def sync_height(self, width: int | None = None) -> None:
        """把行高钉成当前宽度下的最终高度（只在真正变了时 setFixedHeight，避免重复失效）。"""
        w = int(width if width is not None else self.width())
        if w <= 0:
            return
        h = self._height_for_width(w)
        if h <= 0 or h == self._fixed_h:
            return
        self._fixed_h = h
        self.setFixedHeight(h)
        self.updateGeometry()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if e.size().width() != e.oldSize().width():
            self.sync_height(e.size().width())

    def sizeHint(self):
        # 固定高度后 sizeHint 也报这个高度，`_CollapsibleGroup._measure()` 的 expanded_h 才准。
        s = super().sizeHint()
        if self._fixed_h:
            return QSize(s.width(), self._fixed_h)
        return s

    def hasHeightForWidth(self):
        """固定高度后对父布局声明「高度不随宽度变」。

        `_CollapsibleGroup` 的权限行是固定 44px、没有 wordWrap 的普通行；记忆行内嵌 wordWrap
        QLabel，默认 `hasHeightForWidth()==True` 会沿 `_content` 一路冒到卡片外层的 QVBoxLayout：
        动画压矮时外层布局按「可收缩」分配几何，`_content` 的 y 从 31 漂到 61、标题与内容一起
        抖动。行高已由 `sync_height()` 钉死（并在 resizeEvent 重算），所以这里报 False，
        让外层布局走与权限管理完全相同的「固定行 → 只被卡片裁切」路径。
        """
        return False

    def heightForWidth(self, width):
        return self._fixed_h or -1

    def add_action(self, text: str, on_click=None):
        """在行右上角加一颗同款描边小按钮（删除 / 固化口令等；2026-12-21）。"""
        btn = QPushButton(str(text))
        btn.setObjectName("outlineBtn")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFocusPolicy(Qt.NoFocus)
        if on_click is not None:
            btn.clicked.connect(lambda _=False: on_click())
        self._top.addWidget(btn, 0, Qt.AlignTop)
        return btn

    def set_round_bottom(self, flag=True):
        """标记为组内末行：底部圆角与卡片外框对齐（`_CollapsibleGroup.finish_body` 调）。"""
        self._round_bottom = bool(flag)
        self._apply_bg(self._hover)

    def _apply_bg(self, t):
        self._hover = float(t)
        # 白 #FFFFFF → 淡蓝 #E6F1FB（与权限 / 设置页同一插值）
        r = int(255 + (230 - 255) * self._hover)
        g = int(255 + (241 - 255) * self._hover)
        b = 255
        self._set_surface(QColor(r, g, b), None, PAGE_CARD_INNER_RADIUS,
                          round_bottom=self._round_bottom)
        radius = (
            "border-bottom-left-radius:%dpx; border-bottom-right-radius:%dpx;"
            % (PAGE_CARD_INNER_RADIUS, PAGE_CARD_INNER_RADIUS)
            if self._round_bottom else ""
        )
        self.setStyleSheet(
            f"QFrame#memRow{{background:rgb({r},{g},{b}); border:none; {radius}}}"
            "QFrame#memRow QLabel{background:transparent;}"
            "QPushButton#outlineBtn{background:transparent; color:" + COLOR_BLUE
            + "; border:1px solid " + COLOR_BLUE + "; border-radius:8px; padding:4px 12px;}"
            "QPushButton#outlineBtn:hover{background:" + COLOR_BLUE_LIGHT + ";}"
        )


class _KnowledgeRow(_MemoryRow):
    """知识卡行（2026-12-19，方案 §10.1）：「学到的 / 待确认」折叠组里的一行。

    复用 `_MemoryRow` 的 hover 渐变（200ms 白→淡蓝）与固定高度三件套（`sync_height` /
    `hasHeightForWidth()->False` / `heightForWidth` / `sizeHint`）—— 否则展开动画会被
    wordWrap 的 HFW 冒泡带出 2026-12-18 那套抽搐坑。只读，没有按钮。
    """

    def __init__(self, card, *, meta_text: str, parent=None):
        super().__init__(card, state="", forgotten=False, parent=parent)
        self.card = card
        self._text_label.setText(str(getattr(card, "text", "") or ""))
        self._meta_label.setText(str(meta_text or ""))


class _AliasRow(_MemoryRow):
    """「学会的口令」行（2026-12-21，方案 §3.6 / §3.7）：说法 → 目标中文 · 来源时间。

    复用 `_MemoryRow` 的 hover 渐变与固定高度三件套；★2026-12-27 只读铁律：账本条目
    不提供「删除」（没有操作按钮），记忆扫描到的条目只保留「存进账本」（不自动固化）。
    """

    SOURCE_LABELS = {
        "chat": "对话学会", "from-memory": "记忆固化", "memory": "记忆里发现",
        "memory-sync": "记忆同步", "manual": "手动添加",
    }

    def __init__(self, item, *, on_pin=None, parent=None):
        alias = str(item.get("alias") or "")
        target = item.get("target") or {}
        label = learned_commands.target_label(target)
        super().__init__(SimpleNamespace(text=f"「{alias}」→ {label}", kind=""),
                         state="", forgotten=False, parent=parent)
        self.alias = alias
        source = str(item.get("source") or "memory")
        src_label = self.SOURCE_LABELS.get(source, source or "记忆里发现")
        when = str(item.get("created_at") or "")
        meta = f"来源：{src_label}" + (f" · {when}" if when else "")
        if item.get("enabled") is False:
            meta += " · 已停用"
        self._meta_label.setText(meta)
        if on_pin is not None:
            self.add_action("存进账本", on_pin)


class MemoryPanel(_MessagePanel, QWidget):
    """设置区第三页：记忆管理（一页三分区：记忆 / 整理 / 遗忘，2026-12-20）。

    左栏「记忆管理」展开的子菜单（记忆 / 整理 / 遗忘）并不切换页面 ——
    它们只是同一张滚动区里的三个分区，点击后平滑滚动过去；反过来滚动右侧内容时
    由 `sectionChanged` 通知左栏更新选中态。
    """

    KIND_LABELS = {
        "fact": "事实", "pref": "偏好", "promise": "约定",
        "episode": "事件", "correction": "纠正", "identity": "身份",
    }
    # 分类卡片的显示顺序（用户举例的 事件 / 约定 / 纠正 / 偏好 在前，其余按原枚举补后）
    KIND_ORDER = ("episode", "promise", "correction", "pref", "fact", "identity")
    STATE_LABELS = {
        model.ACTIVE: "活跃", model.DORMANT: "沉睡", model.FORGOTTEN: "已遗忘",
    }
    STATE_ORDER = {model.ACTIVE: 0, model.DORMANT: 1, model.FORGOTTEN: 2}
    # 停用确认弹窗的提示语（按用户原话做了轻微顺口优化，保留三层意思）：
    STOP_CONFIRM_TEXT = "停用后不会删除已有记忆，但无法写入新记忆，对话时也不会再带上这些回忆。"
    GROUP_GAP = 20
    BODY_SPACING = 8
    # 三个滚动分区（顺序 = 页面从上到下；与 MainWindow.MEMORY_SECTIONS 保持一致）
    SECTIONS = (
        ("memory", "记忆"),
        ("organize", "整理"),
        ("forget", "遗忘"),
    )
    SECTION_KEYS = tuple(_k for _k, _n in SECTIONS)
    SECTION_LABELS = dict(SECTIONS)
    DEFAULT_SECTION = "memory"
    # 与通用设置的小标题分组间距同档（30px；组内仍是滚动区默认的 8px，卡片间 20px）
    SECTION_GAP = 30
    # 点击子菜单 → 平滑滚动（QVariantAnimation 逐帧写 QScrollBar.value；与「回到顶部」同档 300ms）
    SCROLL_MS = 300
    FORGOTTEN_PREFIX = "forget:"
    # 知识卡类型顺序与中文名（唯一真值在 `app.memory.knowledge`，这里只引用）
    CARD_KIND_ORDER = knowledge.CARD_KINDS
    CARD_KIND_LABELS = knowledge.KIND_LABELS
    # 当前选中的滚动分区变化（"memory" / "organize" / "forget"）→ MainWindow 同步左栏子菜单
    sectionChanged = Signal(str)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        # 配置里的记忆默认位置（2026-12-18）：面板独立构造（测试 / 渲染）时也让 store 认它；
        # `IGNOTUS_MEMORY_DIR` 仍优先（测试隔离）。
        store.configure_from_config(self.cfg)
        self._group_state = {}
        self._groups = {}
        self._last_sorted_ids = {}
        self._last_forgotten_ids = {}
        self._active_section = self.DEFAULT_SECTION
        self._section_heads = {}
        self._section_count = 0
        self._group_gap_pending = False
        self._scroll_anim = None
        self._scroll_lock = False
        self._scroll_epoch = 0
        self._learn_label = None
        # 2026-12-20（卡顿优化）：上一次 refresh 时的「数据指纹」。进入页面时数据没变
        # 就直接复用现有控件树 —— 不再把 500+ 个子控件全部销毁重建（实测省 ~100ms 同步卡顿）。
        self._last_signature = None
        self._build()
        self._apply_style()
        self.refresh()

    # ---- 数据 ----

    def _role_key(self) -> str:
        roles = self.cfg.get("roles")
        key = str(self.cfg.get("current_role") or "alice")
        if isinstance(roles, dict) and key not in roles and roles:
            key = str(next(iter(roles)))
        return key

    def _role_name(self, role_key: str) -> str:
        roles = self.cfg.get("roles")
        if isinstance(roles, dict) and isinstance(roles.get(role_key), dict):
            return str(roles[role_key].get("name") or role_key)
        return role_key

    def _general(self) -> dict:
        general = self.cfg.get("general")
        if not isinstance(general, dict):
            general = {}
            self.cfg["general"] = general
        return general

    def _location_text(self) -> str:
        return "保存位置：" + str(store.role_dir(self._role_key()))

    def _data_signature(self):
        """当前页显示数据的轻量指纹（role / 路径 / 开关 / 当天 / 5 个文件的 mtime+size）。

        只用来判断「重新进入页面时能不能复用已经建好的控件树」—— 不用读文件内容。
        """
        role_key = self._role_key()
        parts = [
            str(role_key),
            str(store.role_dir(role_key)),
            "on" if bool(self._general().get("memory_enabled", True)) else "off",
            _dt.date.today().isoformat(),
        ]
        for path in (store.memory_path(role_key), store.forgotten_path(role_key),
                     store.state_path(role_key), store.knowledge_path(role_key),
                     store.learning_path(role_key), learned_commands.store_path()):
            try:
                st = path.stat()
                parts.append((str(path), int(st.st_mtime_ns), int(st.st_size)))
            except OSError:
                parts.append((str(path), -1, -1))
        return tuple(parts)

    def refresh_if_stale(self) -> bool:
        """数据没变 ⇒ 不重建（进页零卡顿）；变了才 `refresh()`。返回是否真的重建了。

        ★什么时候会变：后台整理 / 抽取写了文件（mtime+size 变）、改过默认位置、换角色、
          停用 / 启用。`_last_signature` 在每次 `refresh()` 末尾更新。
        """
        if not hasattr(self, "_scroll"):
            return False
        sig = self._data_signature()
        if (self._last_signature == sig and self._section_heads
                and self._learn_label is not None):
            self._location_label.set_path(str(store.role_dir(self._role_key())))
            return False
        self.refresh()
        return True

    # ---- 界面 ----

    def _build(self):
        lay = QVBoxLayout(self)
        # 与 4.11 / 4.13 同一套底部尺寸：底边距 4 + 消息行前间距 4 + 消息行 16 = 24px
        lay.setContentsMargins(24, 20, 24, TAIL_BOTTOM)
        lay.setSpacing(14)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        title = QLabel("记忆管理")
        title.setStyleSheet(
            "font-size:16px; font-weight:bold; color:" + COLOR_BLUE_DARK + "; background:transparent;")
        head.addWidget(title, 0, Qt.AlignVCenter)
        head.addStretch(1)
        self._enable_btn = QPushButton("停用回忆")
        self._enable_btn.setObjectName("outlineBtn")
        self._enable_btn.setCursor(Qt.PointingHandCursor)
        self._enable_btn.clicked.connect(self._on_enable_clicked)
        head.addWidget(self._enable_btn, 0, Qt.AlignVCenter)
        lay.addLayout(head)

        # 保存位置行（2026-12-20 用户口径）：「打开文件位置 / 修改默认位置」移到这一行、
        # 排在地址后面；地址按可用宽度从右省略（`_LocationLabel`），给两颗按钮留出位置。
        self._open_location_btn = QPushButton("打开文件位置")
        self._open_location_btn.setObjectName("outlineBtn")
        self._open_location_btn.setCursor(Qt.PointingHandCursor)
        self._open_location_btn.clicked.connect(self._open_location)
        self._change_location_btn = QPushButton("修改默认位置")
        self._change_location_btn.setObjectName("outlineBtn")
        self._change_location_btn.setCursor(Qt.PointingHandCursor)
        self._change_location_btn.clicked.connect(self._change_location)
        self._location_label = _LocationLabel()
        self._location_label.set_path(str(store.role_dir(self._role_key())))
        loc_row = QHBoxLayout()
        loc_row.setContentsMargins(0, 0, 0, 0)
        loc_row.setSpacing(8)
        loc_row.addWidget(self._location_label, 1, Qt.AlignVCenter)
        loc_row.addWidget(self._open_location_btn, 0, Qt.AlignVCenter)
        loc_row.addWidget(self._change_location_btn, 0, Qt.AlignVCenter)
        lay.addLayout(loc_row)

        self._scroll, self._body, self._body_lay, self._msg_label = _panel_bottom(lay)
        # 学习状态行 `_learn_label` 现在在滚动区的「整理」分区里（每次 refresh 重建）；
        # 滚动时它按分区小标题的位置更新左栏子菜单选中态。
        self._scroll.verticalScrollBar().valueChanged.connect(self._on_scroll_value_changed)

    def _apply_style(self):
        self.setStyleSheet(
            "QWidget { background:" + COLOR_WHITE + "; color:" + COLOR_TEXT + "; font-size:13px; }"
            "QPushButton#outlineBtn { background:transparent; color:" + COLOR_BLUE
            + "; border:1px solid " + COLOR_BLUE + "; border-radius:8px; padding:6px 14px; }"
            "QPushButton#outlineBtn:hover { background:" + COLOR_BLUE_LIGHT + "; }"
            "QFrame#warnCard { background:" + COLOR_INPUT_BG + "; border:1px solid "
            + COLOR_BLUE_BORDER + "; border-radius:12px; }"
        )

    # ---- 分区小标题 / 滚动同步（2026-12-20）----

    def _section_header(self, key: str, name: str):
        """分区小标题：与通用设置「启动 / 语音模型」同一条 `_group_header` 样式 + 30px 组间距。"""
        if self._section_count:
            self._body_lay.addSpacing(self.SECTION_GAP - self.BODY_SPACING)
        self._section_count += 1
        lbl = _group_header(self._body_lay, name)
        self._section_heads[key] = lbl
        self._group_gap_pending = False
        return lbl

    def _section_y(self, key: str) -> int:
        """某分区小标题顶边在滚动内容里的 y（未夹紧）。"""
        lbl = self._section_heads.get(str(key))
        if lbl is None:
            return 0
        try:
            return int(lbl.mapTo(self._body, QPoint(0, 0)).y())
        except Exception:  # noqa: BLE001
            return int(lbl.y())

    def _section_target(self, key: str) -> int:
        """某分区在滚动条上的落点（小标题顶边；夹到 maximum 内）。"""
        bar = self._scroll.verticalScrollBar()
        return max(0, min(self._section_y(key), int(bar.maximum())))

    def _section_for_scroll(self, value) -> str:
        """滚动位置 → 应为选中的分区 key（滚动联动选中态的唯一判据）。"""
        keys = [k for k, _n in self.SECTIONS if k in self._section_heads]
        if not keys:
            return self._active_section
        bar = self._scroll.verticalScrollBar()
        mx = int(bar.maximum())
        value = int(value)
        if mx <= 0:
            # 整页不用滚：选中态只由点击决定（滚动不会发生）
            return self._active_section
        if value <= 2:
            return keys[0]                  # 在顶端 = 第一个分区（空记忆时三个标题挨得很近）
        if value >= mx - 1:
            return keys[-1]                 # 滚到底 = 最后一个分区（遗忘）
        # 小标题滚到视口上沿（留 ~1/3 屏的提前量）就算进入该分区 —— 判据用**原始 y**
        # （不是被 maximum 夹紧的落点）：滚到页面中段时仍能依次经过 记忆 → 整理；
        # 滚到底则直接归最后一个分区（「遗忘」的落点常被 maximum 夹住）。
        reach = value + max(24, int(self._scroll.viewport().height()) // 3)
        chosen = keys[0]
        for key in keys:
            if self._section_y(key) <= reach:
                chosen = key
            else:
                break
        return chosen

    def _on_scroll_value_changed(self, value) -> None:
        """用户滚轮 / 拖动滚动条 / 程序复位 → 选中态跟着滚动位置走。"""
        if getattr(self, "_scroll_lock", False) or self._scroll_anim is not None:
            return
        if not getattr(self, "_section_heads", None):
            return
        self._set_active_section(self._section_for_scroll(int(value)))

    def _set_active_section(self, key: str, force: bool = False) -> None:
        key = str(key or "")
        if key not in self.SECTION_KEYS:
            return
        if not force and key == self._active_section:
            return
        self._active_section = key
        try:
            self.sectionChanged.emit(key)
        except RuntimeError:
            pass

    def active_section(self) -> str:
        return self._active_section

    def _cancel_scroll_anim(self) -> None:
        anim = getattr(self, "_scroll_anim", None)
        self._scroll_anim = None
        if anim is not None:
            try:
                anim.stop()
                anim.valueChanged.disconnect()
            except (RuntimeError, TypeError):
                pass

    def scroll_to_section(self, key: str, animate: bool = True) -> bool:
        """平滑滚到某个分区（左栏子菜单点击 / 测试用）。

        选中态立即切到被点的那一项；动画期间 `_scroll_lock=True` 屏蔽 valueChanged
        的「按滚动位置反推」，避免动画途中选中态来回跳。滚动结束保持被点的选中态。
        """
        key = str(key or "")
        if key not in self._section_heads:
            return False
        self._set_active_section(key, force=True)
        bar = self._scroll.verticalScrollBar()
        target = self._section_target(key)
        self._cancel_scroll_anim()
        if not animate or not self.isVisible() or target == int(bar.value()):
            # 直接落位也要暂时锁住 valueChanged（否则点「整理」但落点被夹到
            # maximum 时，会被「滚到底 = 遗忘」的判据反手改成「遗忘」）。
            self._scroll_lock = True
            if int(bar.value()) != int(target):
                bar.setValue(int(target))
            self._scroll_lock = False
            return True
        anim = QVariantAnimation(self)
        anim.setDuration(self.SCROLL_MS)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.setStartValue(int(bar.value()))
        anim.setEndValue(int(target))
        anim.valueChanged.connect(lambda v: bar.setValue(int(v)))
        anim.finished.connect(self._scroll_anim_finished)
        self._scroll_anim = anim
        self._scroll_lock = True
        anim.start()
        return True

    def _scroll_anim_finished(self) -> None:
        anim = self._scroll_anim
        if anim is None:
            return
        self._scroll_anim = None
        try:
            self._scroll.verticalScrollBar().setValue(int(anim.endValue()))
        except (RuntimeError, TypeError, ValueError):
            pass
        self._scroll_lock = False

    def _after_scroll_to_top(self) -> None:
        """进页复位到顶之后：作废延迟的滚动恢复、停止滚动动画、选中态回到「记忆」。

        `MainWindow._refresh_settings_panel` 在 `_scroll_to_top(panel)` 之后调用。
        """
        if not hasattr(self, "_scroll"):
            return
        self._scroll_epoch = int(getattr(self, "_scroll_epoch", 0)) + 1
        self._cancel_scroll_anim()
        bar = self._scroll.verticalScrollBar()
        if int(bar.value()) != int(bar.minimum()):
            bar.setValue(int(bar.minimum()))
        self._scroll_lock = False
        self._set_active_section(self.DEFAULT_SECTION, force=True)

    # ---- 分类 / 排序（只影响显示，不改 store 文件）----

    @classmethod
    def meta_text(cls, entry, state: str) -> str:
        """行内灰色小字只留类别与状态（例如「事件 · 活跃」）。"""
        kind = cls.KIND_LABELS.get(entry.kind, entry.kind)
        state_label = cls.STATE_LABELS.get(state, state)
        return f"{kind} · {state_label}"

    @staticmethod
    def _learn_status_text(learning: dict, now=None) -> str:
        """状态行文案（方案 §10.1）：`上次整理：今天 02:14 · 新增 2 条理解 · 修正 1 处矛盾`。"""
        data = learning if isinstance(learning, dict) else {}
        raw = str(data.get("last_organize") or "").strip()
        if not raw:
            return "还没有整理过"
        when = raw[:16]
        try:
            dt = _dt.datetime.fromisoformat(raw.replace("Z", ""))
        except (TypeError, ValueError):
            dt = None
        now_dt = now if isinstance(now, _dt.datetime) else _dt.datetime.now()
        if dt is not None:
            if dt.date() == now_dt.date():
                when = "今天 " + dt.strftime("%H:%M")
            elif dt.date() == now_dt.date() - _dt.timedelta(days=1):
                when = "昨天 " + dt.strftime("%H:%M")
            elif dt.year == now_dt.year:
                when = f"{dt.month}月{dt.day}日 " + dt.strftime("%H:%M")
            else:
                when = f"{dt.year}年{dt.month}月{dt.day}日 " + dt.strftime("%H:%M")
        stats = data.get("stats") if isinstance(data.get("stats"), dict) else {}
        summary = stats.get("last_summary") if isinstance(stats.get("last_summary"), dict) else {}
        try:
            new_n = int(summary.get("new") or 0)
            upd_n = int(summary.get("updated") or 0)
            cf_n = int(summary.get("conflicts") or 0)
        except (TypeError, ValueError):
            new_n = upd_n = cf_n = 0
        parts = [f"上次整理：{when}", f"新增 {new_n} 条理解"]
        if upd_n:
            parts.append(f"更新 {upd_n} 条")
        parts.append(f"修正 {cf_n} 处矛盾")
        return " · ".join(parts)

    @classmethod
    def card_meta_text(cls, card) -> str:
        """知识卡行内小字：`类型 · 确信度 · 依据 N 条`；有争议显示「有争议」。"""
        kind = cls.CARD_KIND_LABELS.get(str(getattr(card, "kind", "") or ""),
                                        str(getattr(card, "kind", "") or ""))
        status = str(getattr(card, "status", "active") or "active")
        try:
            cf = float(getattr(card, "cf", 0.0) or 0.0)
        except (TypeError, ValueError):
            cf = 0.0
        if status == knowledge.STATUS_CONTESTED:
            mid = "有争议"
        elif getattr(card, "kind", "") == "question":
            mid = "待确认"
        else:
            mid = f"确信度 {cf:.2f}"
        try:
            n_ev = len(getattr(card, "evidence", None) or ())
        except TypeError:
            n_ev = 0
        return f"{kind} · {mid} · 依据 {n_ev} 条"

    @classmethod
    def sort_cards(cls, cards):
        """「学到的」显示顺序（只影响显示，不改文件）：按类型序，再按确信度降序、id。"""
        order = {k: i for i, k in enumerate(cls.CARD_KIND_ORDER)}
        shown = [c for c in (cards or ())
                 if str(getattr(c, "status", "active")) != knowledge.STATUS_RETIRED]
        return sorted(
            shown,
            key=lambda c: (order.get(str(getattr(c, "kind", "")), len(order)),
                           -float(getattr(c, "cf", 0.0) or 0.0),
                           str(getattr(c, "id", ""))),
        )

    @staticmethod
    def _sort_items(items, now):
        """分类内按活跃程度排序（显示用）：可提取性 R 高→低；同 R 时次数多→少、最近提取新→旧。"""
        return sorted(
            items,
            key=lambda item: (
                float(model.retrievability(item[0], now)),
                int(getattr(item[0], "n", 0) or 0),
                str(getattr(item[0], "last", "") or ""),
            ),
            reverse=True,
        )

    @classmethod
    def group_entries(cls, entries, forgotten, now):
        """把当前 / 已遗忘条目按类型分组并排好显示顺序。

        返回 `(当前: {kind: [(entry, False, state)]}, 已遗忘: {kind: [(entry, True, FORGOTTEN)]})`
        —— 2026-12-20 起「记忆」与「遗忘」是两个滚动分区，不再混在同一张类型卡片里。
        ★纯显示函数：不改 entries / forgotten 列表，也不写文件。
        """
        current: dict[str, list] = {}
        for e in entries or []:
            current.setdefault(e.kind, []).append((e, False, model.memory_state(e, now)))
        gone: dict[str, list] = {}
        for e in forgotten or []:
            gone.setdefault(e.kind, []).append((e, True, model.FORGOTTEN))
        for kind in list(current):
            current[kind] = cls._sort_items(current[kind], now)
        for kind in list(gone):
            gone[kind] = cls._sort_items(gone[kind], now)
        return current, gone

    def refresh(self):
        """进入设置页时刷新（`MainWindow._refresh_settings_panel` 调它）。

        2026-12-20：一页三分区（记忆 / 整理 / 遗忘）——
        ①「记忆」：当前记忆的 6 类折叠卡片（+ 熔断警告卡）；
        ②「整理」：学习状态行 +「学到的 / 待确认」两张只读折叠组；
        ③「遗忘」：来自 forgotten.md 的条目按类型折叠卡片，带「恢复」按钮。
        内部刷新（恢复 / 重开 / 改位置）保留原滚动位置并据此重算选中分区；
        进页复位到顶由 `_after_scroll_to_top` 负责（会作废这里的延迟滚动恢复）。
        """
        if not hasattr(self, "_scroll"):
            return
        sb = self._scroll.verticalScrollBar()
        keep = sb.value()
        self._cancel_scroll_anim()
        self._scroll_lock = True
        self._scroll_epoch = int(getattr(self, "_scroll_epoch", 0)) + 1
        epoch = self._scroll_epoch
        sig = self._data_signature()
        _clear_body(self._body_lay)
        self._groups = {}
        self._section_heads = {}
        self._section_count = 0
        self._group_gap_pending = False
        role_key = self._role_key()
        role_name = self._role_name(role_key)
        today = _dt.date.today().isoformat()
        enabled = bool(self._general().get("memory_enabled", True))
        self._enable_btn.setText("停用回忆" if enabled else "启用回忆")
        self._location_label.set_path(str(store.role_dir(role_key)))
        state = store.load_state(role_key)
        entries = store.load_entries(role_key, today=today)
        forgotten = store.load_entries(role_key, kind="forgotten", today=today)
        now = _dt.datetime.now()
        learning = store.load_learning(role_key)
        cards = store.load_cards(role_key, today=today)
        self._last_sorted_ids = {}
        self._last_forgotten_ids = {}
        by_kind, gone_kind = self.group_entries(entries, forgotten, now)
        order = list(self.KIND_ORDER) + [k for k in list(by_kind) + list(gone_kind)
                                         if k not in self.KIND_ORDER]

        # ---- 分区 1：记忆（当前还在的记忆，按类型折叠）----
        self._section_header("memory", "记忆")
        if state.get("disabled"):
            self._add_warning_card(state)
        for kind in order:
            items = by_kind.get(kind) or []
            if not items:
                continue
            label = self.KIND_LABELS.get(kind, kind)
            group = self._collapsible_group(kind, f"{label}（{len(items)} 条）")
            for entry, _is_forgotten, st in items:
                row = _MemoryRow(
                    entry, state=st, forgotten=False,
                    on_restore=(lambda eid=entry.id: self._restore(eid)),
                )
                group.body_lay.addWidget(row)
            group.finish_body()
            self._last_sorted_ids[kind] = [entry.id for entry, _f, _s in items]

        # ---- 分区 2：整理（学习状态 + 学到的 / 待确认）----
        # ★学习状态行是**动态状态**（上次整理时间与计数），不属于 design.md §4.22 禁的
        #   「说明性灰色小字」；只显示时间与计数，不显示内容，只读。
        self._section_header("organize", "整理")
        self._learn_label = QLabel(self._learn_status_text(learning, now))
        self._learn_label.setWordWrap(True)
        self._learn_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._learn_label.setStyleSheet(
            "font-size:12px; color:" + COLOR_TEXT_MUTED + "; background:transparent;")
        self._body_lay.addWidget(self._learn_label)
        self._add_knowledge_groups(cards)
        self._add_learned_aliases(role_key)

        # ---- 分区 3：遗忘（forgotten.md 的条目，按类型折叠，保留「恢复」）----
        self._section_header("forget", "遗忘")
        for kind in order:
            items = gone_kind.get(kind) or []
            if not items:
                continue
            label = self.KIND_LABELS.get(kind, kind)
            group = self._collapsible_group(
                self.FORGOTTEN_PREFIX + kind, f"{label}（{len(items)} 条）")
            for entry, _is_forgotten, st in items:
                row = _MemoryRow(
                    entry, state=st, forgotten=True,
                    on_restore=(lambda eid=entry.id: self._restore(eid)),
                )
                group.body_lay.addWidget(row)
            group.finish_body()
            self._last_forgotten_ids[kind] = [entry.id for entry, _f, _s in items]

        self._body_lay.addStretch(1)
        # 固定行高（见 `_MemoryRow.sync_height`）：布局完成后再按真实宽度校准一次，
        # 这样随后点击展开时 `_CollapsibleGroup._measure()` 拿到的是最终高度。
        self._sync_row_heights()
        QTimer.singleShot(0, self._sync_row_heights)
        # 延迟恢复滚动位置（布局完成后 maximum 才准）。进入页面时 `_after_scroll_to_top`
        # 会把 `_scroll_epoch` +1 作废这一发并复位到顶 —— 修掉老版「进页复位后又弹回旧位置」。
        QTimer.singleShot(0, lambda ep=epoch, kp=keep: self._finish_refresh_scroll(ep, kp))
        self._last_signature = sig

    def _finish_refresh_scroll(self, epoch: int, keep: int) -> None:
        """刷新后恢复滚动位置；只有本轮的延迟回调才算数（进页复位会作废它）。"""
        if epoch != int(getattr(self, "_scroll_epoch", 0)):
            return
        sb = self._scroll.verticalScrollBar()
        sb.setValue(min(int(keep), int(sb.maximum())))
        self._scroll_lock = False
        # 只有真的滚动过（或被夹短）才按滚动位置重算选中分区；一直停在顶端时保留
        # 当前选中（点击「整理」而整页无需滚动的场景，选中态不应被反推成「记忆」）。
        if getattr(self, "_section_heads", None) and (
                int(keep) > 0 or int(sb.value()) != int(keep)):
            self._set_active_section(self._section_for_scroll(sb.value()))

    def _add_knowledge_groups(self, cards):
        """「学到的（N 条）」与「待确认（N 条）」：只读，默认收起，展开状态走 `_group_state`。

        2026-12-27：两张组互斥 —— `question` 与 `contested` 只进「待确认」，不再同时出现在
        「学到的」里（用户反馈两处内容重复）。
        """
        shown = self.sort_cards(cards)
        pending = [c for c in shown if self.is_pending_card(c)]
        learned = [c for c in shown if not self.is_pending_card(c)]
        if learned:
            group = self._collapsible_group("learned", f"学到的（{len(learned)} 条）")
            for card in learned:
                group.body_lay.addWidget(
                    _KnowledgeRow(card, meta_text=self.card_meta_text(card)))
            group.finish_body()
        if pending:
            group = self._collapsible_group("pending", f"待确认（{len(pending)} 条）")
            for card in pending:
                group.body_lay.addWidget(
                    _KnowledgeRow(card, meta_text=self.card_meta_text(card)))
            group.finish_body()

    @staticmethod
    def is_pending_card(card) -> bool:
        """是否属于「待确认」清单（疑问卡或有争议卡）—— 与「学到的」互斥的唯一判据。"""
        return (str(getattr(card, "kind", "")) == "question"
                or str(getattr(card, "status", "active")) == knowledge.STATUS_CONTESTED)

    def _add_learned_aliases(self, role_key):
        """「学会的口令（N 条）」折叠组（2026-12-21，方案 §3.6 / §3.7）：账本 + 记忆扫描。

        - 账本条目：只显示来源 / 时间，**没有任何操作按钮**（2026-12-27 只读铁律：不可删除）；
        - 只在记忆 / 知识卡里扫到、尚未固化的：只带「存进账本」（用户手动点，**不自动写入**）。
        """
        try:
            ledger = learned_commands.ledger_entries_for(role_key)
            memory_only = learned_commands.memory_only_aliases(role_key)
        except Exception:  # noqa: BLE001
            LOG.debug("读取学会的口令列表失败已忽略", exc_info=True)
            return
        total = len(ledger) + len(memory_only)
        if total <= 0:
            return
        group = self._collapsible_group("learned_aliases", f"学会的口令（{total} 条）")
        for item in ledger:
            row = _AliasRow(item)
            row.sync_height(max(1, int(self._body.width())))
            group.body_lay.addWidget(row)
        for item in memory_only:
            row = _AliasRow(
                item,
                on_pin=(lambda it=item: self._pin_alias(it)),
            )
            row.sync_height(max(1, int(self._body.width())))
            group.body_lay.addWidget(row)
        group.finish_body()

    def _pin_alias(self, item: dict):
        role_key = str(item.get("role") or self._role_key())
        alias = str(item.get("alias") or "")
        try:
            learned_commands.remember(alias, item.get("target"),
                                      role_key=role_key, source="from-memory")
        except Exception as exc:  # noqa: BLE001
            self._msg(f"没能存进账本：{exc}", True)
            return
        self._msg("已把这条口令存进账本", False)
        self.refresh()

    def _sync_row_heights(self):
        """通知所有记忆行按当前宽度重算固定高度（窗口 / 面板缩放时也走这里）。"""
        for group in self._groups.values():
            cw = int(group._content.width())
            for i in range(group.body_lay.count()):
                row = group.body_lay.itemAt(i).widget()
                if isinstance(row, _MemoryRow):
                    row.sync_height(row.width() if row.width() > 0 else cw)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(0, self._sync_row_heights)

    def _collapsible_group(self, key: str, title: str):
        """分类折叠卡片：同权限管理 `_CollapsibleGroup`（hover 渐变 + 点击展开 / 收起）。"""
        if getattr(self, "_group_gap_pending", False):
            self._body_lay.addSpacing(self.GROUP_GAP - self.BODY_SPACING)
        group = _CollapsibleGroup(
            title, "", collapsed=self._group_state.get(key, True),
        )
        group.toggled.connect(lambda c, k=key: self._group_state.__setitem__(k, c))
        self._groups[key] = group
        self._body_lay.addWidget(group)
        self._group_gap_pending = True
        return group

    def reset_groups(self):
        """页面切换重新进入时把分类卡片恢复成默认收起态（同权限管理）。

        2026-12-20：现在不只是清 `_group_state` —— 还会把**已经在屏幕上的**分组直接收起
        （`animate=False`），这样数据没变、跳过重建时也能回到「全部收起」。
        """
        self._group_state = {}
        for group in list(self._groups.values()):
            try:
                if not group.is_collapsed():
                    group.set_collapsed(True, animate=False)
            except RuntimeError:
                pass

    def expand_group(self, key: str, animate: bool = False):
        """展开某个分类（给测试 / 将来「跳转查看」用；走 `_CollapsibleGroup` 同一路径）。"""
        group = self._groups.get(key)
        if group is None:
            return False
        group.set_collapsed(False, animate=animate)
        return True

    def _add_warning_card(self, state: dict):
        card = QFrame()
        card.setObjectName("warnCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(8)
        reason = str(state.get("reason") or "回复里出现了不该有的说法")
        since = str(state.get("since") or "")
        text = "回忆注入已暂停：" + reason
        if since:
            text += f"（{since}）"
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet("font-size:13px; color:" + COLOR_TEXT + "; background:transparent;")
        lay.addWidget(label)
        btn = QPushButton("重新打开回忆")
        btn.setObjectName("outlineBtn")
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(self._reopen)
        lay.addWidget(btn, 0, Qt.AlignLeft)
        self._body_lay.addWidget(card)
        self._group_gap_pending = True

    # ---- 保存位置操作（2026-12-18）----

    def _open_location(self) -> bool:
        """「打开文件位置」：直接打开当前角色的记忆 / 遗忘文档所在目录。"""
        role_key = self._role_key()
        if not store.ensure_ready(role_key):
            self._msg("打不开记忆位置：目录不可写或无法创建", True)
            return False
        path = store.role_dir(role_key)
        try:
            ok = bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))))
        except Exception:  # noqa: BLE001
            LOG.warning("打开记忆位置失败：%s", path, exc_info=True)
            ok = False
        self._msg("已打开记忆文件位置" if ok else "没能打开记忆文件位置", not ok)
        return ok

    def _change_location(self):
        """「修改默认位置」：选文件夹 → 自动复制已有文件 → 落盘并切换 store 根目录。"""
        start = str(store.memory_root())
        chosen = QFileDialog.getExistingDirectory(self, "选择记忆默认位置", start)
        if chosen:
            self.set_memory_dir(chosen)

    def set_memory_dir(self, path) -> bool:
        """修改记忆默认位置（根目录）：把当前已有的文件复制到目标下，再保存并切换。

        目标可以是任意目录；保留角色子目录结构（`<目标>/<role_key>/memory.md` 等）。
        只复制、不删除源文件；失败时配置不改、store 根目录不动。
        """
        raw = str(path or "").strip()
        if not raw:
            self._msg("没有选择记忆位置。", True)
            return False
        target = Path(raw).expanduser().resolve(strict=False)
        old_root = store.memory_root().resolve(strict=False)
        if target == old_root:
            self._msg("记忆默认位置没有变化。", False)
            return False
        try:
            copied = store.copy_memory_files(target)
        except OSError as exc:
            LOG.warning("复制已有记忆文件失败：%s → %s（%s）", old_root, target, exc)
            self._msg("复制已有记忆失败：目标位置不可写？请换一个文件夹。", True)
            return False
        general = self._general()
        old_value = general.get("memory_dir", "")
        general["memory_dir"] = str(target)
        try:
            save_config(self.cfg)
        except OSError:
            general["memory_dir"] = old_value
            self._msg("保存失败：记忆默认位置没有改成", True)
            return False
        store.set_configured_root(target)
        self.refresh()
        self._msg(
            f"已修改记忆默认位置：{store.role_dir(self._role_key())}"
            + (f"（已复制 {copied} 个已有文件）" if copied else "（没有需要复制的旧文件）"),
            False,
        )
        return True

    # ---- 交互 ----

    def _restore(self, entry_id: str):
        ok = store.restore_entry(self._role_key(), entry_id)
        self._msg("已恢复到当前回忆" if ok else "没有找到这条已遗忘的回忆", not ok)
        self.refresh()

    def _reopen(self):
        role_key = self._role_key()
        state = guard.reopen(store.load_state(role_key))
        try:
            store.save_state(role_key, state)
        except OSError:
            self._msg("重新打开失败：写不进去", True)
            return
        self._msg("已重新打开回忆", False)
        self.refresh()

    def _on_enable_clicked(self):
        """「停用回忆」先确认（左确认停用、右取消）；「启用回忆」直接恢复。"""
        general = self._general()
        if bool(general.get("memory_enabled", True)):
            if not ConfirmDialog.confirm(self, self.STOP_CONFIRM_TEXT,
                                         "确认停用", "取消", confirm_first=True):
                return
            self._set_enabled(False)
        else:
            self._set_enabled(True)

    def _set_enabled(self, enabled: bool):
        general = self._general()
        old = bool(general.get("memory_enabled", True))
        general["memory_enabled"] = bool(enabled)
        try:
            save_config(self.cfg)
        except OSError:
            general["memory_enabled"] = old
            self._msg("保存失败：没有改成", True)
            return
        self._msg("已启用回忆" if general["memory_enabled"] else "已停用回忆", False)
        self.refresh()


__all__ = ["MemoryPanel"]
