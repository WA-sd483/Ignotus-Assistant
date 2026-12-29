# -*- coding: utf-8 -*-
"""GUI permissions; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_BLUE, COLOR_BLUE_DARK, COLOR_BLUE_LIGHT, COLOR_BORDER, COLOR_DANGER, COLOR_DANGER_BG, COLOR_TEXT, COLOR_TEXT_MUTED, COLOR_WHITE)

from ..common import *
from .navigation import _HoverRow

class _PermRow(_HoverRow, QFrame):
    """权限列表行：hover 淡蓝渐变 + 右侧操作按钮（删除 / 修改）。

    `flat=True` 用于折叠分组的内容区：**无边框、无圆角、行间无缝**，且右侧操作按钮
    默认隐藏（透明但占位），随行 hover 渐变**同步 200ms 淡入 / 淡出**。
    """

    HOVER_MS = 200
    # 行内右侧按钮宽度**下限**：两字文案（删除 / 修改）正好 56px；
    # 三字文案（如「重命名」，sizeHint=62）必须按文字自动放宽 —— 写死 56 会把
    # 最后一个字裁掉（QPushButton 不走省略号，直接切）。用 Minimum 策略而非 Fixed：
    # 布局不会把它压回 56，文案不变时也不会抖动。
    BTN_W = 56

    def __init__(self, text, action_text, on_action, danger=True, mono=False,
                 flat=False, extra_text=None, on_extra=None,
                 switch_text=None, switch_checked=False, on_switch=None,
                 parent=None):
        super().__init__(parent)
        self._hover = 0.0
        self._flat = bool(flat)
        self._round_bottom = False
        self.setObjectName("permRow")
        self.setFixedHeight(44)
        hl = QHBoxLayout(self)
        margins = (10, 0, 10, 0) if self._flat else (16, 0, 12, 0)
        hl.setContentsMargins(*margins)
        hl.setSpacing(10)
        lbl = QLabel(_elide_middle(text))
        lbl.setStyleSheet(
            ('color:' + COLOR_TEXT + '; font-size:12px; background:transparent;')
            if mono else
            ('color:' + COLOR_BLUE_DARK + '; font-size:13px; background:transparent;')
        )
        hl.addWidget(lbl, 1)
        # 行内开关（目前只有「免 UAC」用）：小字标签 + 圆形滑块。
        # 显隐与行内按钮一致：**随行 hover 200ms 淡入 / 淡出**（用户要求「和重命名、删除
        # 按钮一样，仅鼠标悬停时显示」）。滑块是自绘控件，走它自己的 `set_opacity`
        # （内部同时管 alpha 与鼠标穿透）；旁边的小字另配一个 `QGraphicsOpacityEffect`
        # —— 两者必须同进同出，否则会看到「文字还在、开关没了」。
        self._switch = None
        self._switch_lbl = None
        self._switch_lbl_effect = None
        self._on_switch = on_switch
        if switch_text:
            self._switch_lbl = QLabel(switch_text)
            self._switch_lbl.setStyleSheet(
                ('color:' + COLOR_TEXT_MUTED + '; font-size:12px; background:transparent;')
            )
            # 点字样 = 点滑块 → 手型光标给出暗示
            self._switch_lbl.setCursor(Qt.PointingHandCursor)
            hl.addWidget(self._switch_lbl, 0, Qt.AlignVCenter)
            self._switch = _ToggleSwitch(bool(switch_checked))
            self._switch.set_bg(COLOR_WHITE)   # 透明态铺底，防露黑块
            self._switch.clicked.connect(self._switch_clicked)
            hl.addWidget(self._switch, 0, Qt.AlignVCenter)
            if self._flat:
                self._switch_lbl_effect = QGraphicsOpacityEffect(self._switch_lbl)
                self._switch_lbl_effect.setOpacity(0.0)
                self._switch_lbl.setGraphicsEffect(self._switch_lbl_effect)
            # 标签要装过滤器：**点「字样」等同点滑块**（见 `eventFilter`）。
            # 悬停说明已按用户要求删除（2026-09-16：只保留开启前的确认弹窗），
            # 所以这里**不再**接管 Enter/Leave，也不再建 `_ToolTip` 气泡。
            self._switch_lbl.installEventFilter(self)
        # 额外按钮（蓝色镂空 = 非破坏性）排在主按钮**左侧**，与 API 行「蓝编辑 / 红删除」同序。
        # 权限页只有「从磁盘添加的软件」行会用到它（重命名）。
        self._btn_extra = None
        if extra_text:
            self._btn_extra = QPushButton(extra_text)
            self._btn_extra.setObjectName("outlineBtn")
            self._btn_extra.setMinimumWidth(self.BTN_W)
            self._btn_extra.setCursor(Qt.PointingHandCursor)
            # 行内按钮是「hover 才现形」的临时操作，不该抢键盘焦点：一旦它拿着焦点，
            # rebuild 销毁它时 Qt 会转移焦点、滚动区随之 ensureWidgetVisible → 画面乱滚。
            self._btn_extra.setFocusPolicy(Qt.NoFocus)
            self._btn_extra.clicked.connect(lambda _=False: on_extra())
            hl.addWidget(self._btn_extra)
        # `action_text=None` = 这一行**没有操作按钮**（「手不碰的窗口」里的两个固定项：
        # 固定项不能删除 —— 界面上就不给按钮，而不是给了再拒绝）。
        self._btn = None
        if action_text:
            self._btn = QPushButton(action_text)
            self._btn.setObjectName("dangerBtn" if danger else "outlineBtn")
            self._btn.setMinimumWidth(self.BTN_W)
            self._btn.setCursor(Qt.PointingHandCursor)
            self._btn.setFocusPolicy(Qt.NoFocus)
            self._btn.clicked.connect(lambda _=False: on_action())
            hl.addWidget(self._btn)

        # flat 行：按钮默认「完全透明但依然占位」。用透明度而不是 setVisible ——
        # 隐藏的控件在 QLayout 里尺寸归零，左侧文字会重新排版（抖动）；再用
        # WA_TransparentForMouseEvents 保证淡出后点不到它（否则等于隐形按钮）。
        # 一行可能有 2 个按钮，**各自一个 effect 并一起渐变**，否则会一亮一暗。
        self._btn_effect = None
        self._btn_extra_effect = None
        self._action_btns = [b for b in (self._btn_extra, self._btn) if b is not None]
        if self._flat:
            for _b in self._action_btns:
                _eff = QGraphicsOpacityEffect(_b)
                _eff.setOpacity(0.0)
                _b.setGraphicsEffect(_eff)
                _b.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                if _b is self._btn_extra:
                    self._btn_extra_effect = _eff
                else:
                    self._btn_effect = _eff

        self._hover_anim = self._make_hover_anim(self.HOVER_MS)
        self._apply_bg(0.0)

    def _apply_bg(self, t):
        self._hover = float(t)
        # 白 #FFFFFF → 淡蓝 #E6F1FB
        r = int(255 + (230 - 255) * t)
        g = int(255 + (241 - 255) * t)
        b = 255
        if self._flat:
            self._set_surface(QColor(r, g, b), None, PAGE_CARD_INNER_RADIUS,
                              round_bottom=self._round_bottom)
            radius = (
                "border-bottom-left-radius:%dpx; border-bottom-right-radius:%dpx;"
                % (PAGE_CARD_INNER_RADIUS, PAGE_CARD_INNER_RADIUS)
                if self._round_bottom else ""
            )
            frame = f"QFrame#permRow{{background:rgb({r},{g},{b}); border:none; {radius}}}"
        else:
            self._set_surface(QColor(r, g, b), COLOR_BORDER, PAGE_CARD_RADIUS)
            frame = (
                f"QFrame#permRow{{background:rgb({r},{g},{b});"
                f" border:1px solid {COLOR_BORDER}; border-radius:{PAGE_CARD_RADIUS}px;}}"
            )
        self.setStyleSheet(
            frame
            + ('QFrame#permRow QLabel{background:transparent;}QPushButton#dangerBtn{background:transparent; color:' + COLOR_DANGER + '; border:1px solid ' + COLOR_DANGER + '; border-radius:8px; padding:4px 12px;}QPushButton#dangerBtn:hover{background:' + COLOR_DANGER_BG + ';}QPushButton#outlineBtn{background:transparent; color:' + COLOR_BLUE + '; border:1px solid ' + COLOR_BLUE + '; border-radius:8px; padding:4px 12px;}QPushButton#outlineBtn:hover{background:' + COLOR_BLUE_LIGHT + ';}')
        )
        # 开关是自绘控件，底色要跟着行底色走（透明铺底时用它，否则露黑块）
        if self._switch is not None:
            self._switch.set_bg(QColor(r, g, b))
        self._apply_action_opacity(t)

    def _switch_clicked(self):
        """开关自己已经切好了视觉状态，这里把**新状态**交给面板。

        面板负责真正落地（可能弹一次管理员授权），失败时用 `set_switch` 拨回来 ——
        与「设置页开关按真实状态回拨」是同一套约定。
        """
        if self._on_switch is not None:
            self._on_switch(self._switch.isChecked())

    def set_switch(self, checked, animate=True):
        """把行内开关拨到指定状态（面板在落地失败 / 外部同步时调用）。"""
        if self._switch is not None:
            self._switch.setChecked(bool(checked), animate=animate)

    def switch_checked(self):
        return bool(self._switch is not None and self._switch.isChecked())

    def _apply_action_opacity(self, t):
        """按钮 / 行内开关随 hover 渐变淡入 / 淡出（与底色变化同一动画、同一 200ms）。

        一行最多 2 个按钮 + 1 个开关，各自持有自己的 effect —— 必须**一起**设置透明度，
        否则会出现「一个已经亮了、另一个还是暗的」的错位。
        开关是自绘控件，走它自己的 `set_opacity`（内部同时管 alpha 与鼠标穿透）；
        旁边的小字用 `QGraphicsOpacityEffect`，并一起屏蔽鼠标事件（透明白字不该能点）。
        """
        if not self._flat:
            return
        blocked = t < 0.5
        for b in self._action_btns:
            eff = b.graphicsEffect()
            if eff is not None:
                eff.setOpacity(t)
            if b.testAttribute(Qt.WA_TransparentForMouseEvents) != blocked:
                b.setAttribute(Qt.WA_TransparentForMouseEvents, blocked)
        if self._switch is not None:
            self._switch.set_opacity(t)
        if self._switch_lbl_effect is not None:
            self._switch_lbl_effect.setOpacity(t)
        if self._switch_lbl is not None:
            if self._switch_lbl.testAttribute(Qt.WA_TransparentForMouseEvents) != blocked:
                self._switch_lbl.setAttribute(Qt.WA_TransparentForMouseEvents, blocked)

    # ---- 点「字样」等同点滑块 ----

    def eventFilter(self, obj, ev):
        """**点「开关字样」等同点滑块本体**。

        悬停说明气泡已按用户要求删除（2026-09-16：说明只在**开启前的确认弹窗**里出现），
        所以这里不再接管 Enter/Leave，只保留点击转发。
        """
        if (obj is self._switch_lbl and ev.type() == QEvent.MouseButtonPress
                and ev.button() == Qt.LeftButton):
            self._switch_toggle_from_label()
            return True
        return super().eventFilter(obj, ev)

    def _switch_toggle_from_label(self):
        """点「免 UAC」字样 = 点滑块（同一个语义，走同一条确认 / 回落逻辑）。"""
        if self._switch is None:
            return
        self._switch.toggle()
        self._switch.clicked.emit()

class _PermToggleRow(_HoverRow, QFrame):
    """操作类型开关行：名称 + 右侧圆形滑块（开=允许，关=禁止）。

    `flat=True`（折叠分组内容区）：无边框无圆角、与相邻行无缝；滑块默认隐藏，
    随行 hover 渐变**同步 200ms 淡入 / 淡出**。
    """

    HOVER_MS = 200

    def __init__(self, atype, text, allowed, on_toggle, flat=False, parent=None):
        super().__init__(parent)
        self._atype = atype
        self._on_toggle = on_toggle
        self._hover = 0.0
        self._flat = bool(flat)
        self._round_bottom = False
        self._allowed = bool(allowed)
        self.setObjectName("permToggleRow")
        self.setFixedHeight(44)
        hl = QHBoxLayout(self)
        margins = (10, 0, 10, 0) if self._flat else (16, 0, 12, 0)
        hl.setContentsMargins(*margins)
        hl.setSpacing(10)
        lbl = QLabel(text)
        lbl.setStyleSheet(('color:' + COLOR_BLUE_DARK + '; font-size:13px; background:transparent;'))
        hl.addWidget(lbl, 1)
        self._btn = _ToggleSwitch(self._allowed)
        self._btn.clicked.connect(self._on_clicked)
        hl.addWidget(self._btn, 0, Qt.AlignVCenter)
        # flat 行：滑块默认完全隐藏，随行 hover 淡入；否则常显
        self._btn.set_opacity(0.0 if self._flat else 1.0)
        self._hover_anim = self._make_hover_anim(self.HOVER_MS)
        self._apply_bg(0.0)

    def _on_clicked(self):
        # 滑块自己已经切换了视觉状态，这里只同步行内记录并回调面板
        self._allowed = self._btn.isChecked()
        self._on_toggle(self._atype)

    def set_allowed(self, allowed):
        self._allowed = bool(allowed)
        self._btn.setChecked(self._allowed, animate=False)
        self._apply_bg(self._hover)

    def _apply_bg(self, t):
        self._hover = float(t)
        # 白 #FFFFFF → 淡蓝 #E6F1FB
        r = int(255 + (230 - 255) * t)
        g = int(255 + (241 - 255) * t)
        if self._flat:
            self._set_surface(QColor(r, g, 255), None, PAGE_CARD_INNER_RADIUS,
                              round_bottom=self._round_bottom)
            radius = (
                "border-bottom-left-radius:%dpx; border-bottom-right-radius:%dpx;"
                % (PAGE_CARD_INNER_RADIUS, PAGE_CARD_INNER_RADIUS)
                if self._round_bottom else ""
            )
            frame = f"QFrame#permToggleRow{{background:rgb({r},{g},255); border:none; {radius}}}"
            self._btn.set_bg(QColor(r, g, 255))
            self._btn.set_opacity(t)
        else:
            self._set_surface(QColor(COLOR_WHITE), COLOR_BORDER, PAGE_CARD_RADIUS)
            frame = (('QFrame#permToggleRow{background:' + COLOR_WHITE + ';') + 
                     f" border:1px solid {COLOR_BORDER}; border-radius:{PAGE_CARD_RADIUS}px;}}")
        self.setStyleSheet(frame + "QFrame#permToggleRow QLabel{background:transparent;}")

class _HeadFrame(QFrame):
    """`_CollapsibleGroup` 的标题行容器：**自绘圆角底色**（不设 QSS）。

    hover 底色是逐帧渐变的。若用 `setStyleSheet` 落地，每帧都会触发样式重算 ——
    实测一次 200ms 的 hover 淡入会给标题行带来 **14 次 style + 14 次 layout**，
    里面的文字控件被反复 polish，视觉上就是「小字在重新渲染」。与左栏 `_ColorPanel`
    同一手法：`paintEvent` 自绘，动画期间零样式开销。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, False)
        self._bg = QColor(COLOR_WHITE)
        self._r_top = 0
        self._r_bottom = 0

    def set_bg(self, color, r_top, r_bottom):
        """底色 + 上/下圆角。值没变时直接返回，避免无谓重绘。"""
        color = QColor(color)
        r_top, r_bottom = int(r_top), int(r_bottom)
        if (color.rgb(), r_top, r_bottom) == (self._bg.rgb(), self._r_top, self._r_bottom):
            return
        self._bg = color
        self._r_top = r_top
        self._r_bottom = r_bottom
        self.update()

    def bg_rgb(self):
        return self._bg.rgb()

    def paintEvent(self, e):
        r = QRectF(self.rect())
        tl = tr = self._r_top
        bl = br = self._r_bottom
        path = continuous_rect_path(r, (tl, tr, br, bl))
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            p.fillPath(path, self._bg)
        finally:
            p.end()

class _CollapsibleGroup(QWidget):
    """权限面板的可折叠分组：**一张带边框卡片**（标题行 + 内容区）。

    标题行 = **一个富文本 `QLabel`（大字标题 + 小字提示合成一个整体）** + 右端的
    「添加按钮 + 展开箭头」（装在固定高 28px 的 `_head_btns` 里）；添加按钮**只在
    展开时显示**（200ms 淡入淡出）。标题行底色由 `_HeadFrame` 自绘（hover 渐变不能走
    QSS，否则子控件每帧被 polish → 小字看起来在重新渲染）。

    卡片自带 `1px` 边框与 12px 圆角，展开时随高度动画**一起被拉长**，内容行自上而下
    逐条露出（超出卡片的部分会被裁掉）。默认收起。

    标题行（大字 + 小字）**全程贴在卡片上边框**：展开 / 收起时只有边框向下拉长 / 缩短，
    文字相对上边框的位置不动（高度恒 ≥ `HEAD_MIN_H`，无小字时文字块在这 60px 里垂直居中，
    见 `_head_height()`）。保证这一点需要**两条**措施：

    1. 标题行高度用 `setFixedHeight` 硬约束（`_sync_head_height()`）→ 卡片被强制改高时
       它自己不被"等比压缩"；标题行内底部 `addStretch(1)` 兜底把多余空白落到底部。
    2. **动画期间把内容区垂直策略临时改成 `Ignored`**（`_set_content_shrinkable`）→ 内容区
       不再向布局报"最小高度"，布局永远"装得下"，内容区因而**恒贴在标题行正下方**
       （`y = 标题行高 + 2×边框`），只被卡片裁掉。

    第 2 条是关键：只做第 1 条时，展开动画一轮里卡片高度会被强制压到「标题行 + 内容区
    最小高度」以下，`QBoxLayout` 兜底压缩会把**内容区整体上移**（实测 y 从 61 掉到
    0/36/42/48/55），它那些不透明白底的列表行就盖在标题行的小字上 → 标题 / 小字
    「消失后又逐帧露出」，即用户看到的抽动。逐帧采样验证见 `tests/smoke_settings.py`。

    展开 / 收起的动画沿用 API 管理里 API 行的方案 —— QTimer 16ms 手动驱动
    `setMinimumHeight` + `setMaximumHeight`（用 QPropertyAnimation 改 maximumHeight
    时 layout 的 sizeHint 不更新，视觉上常常看不到变化）。
    """

    HEAD_HOVER_MS = 200
    HEAD_HOVER_BG = (230, 241, 251)   # hover 终态底色 = 淡蓝 #E6F1FB（与 4.x 列表行同色）
    ANIM_MS = 200
    ADD_FADE_MS = 200    # 标题行内「添加按钮」淡入淡出时长（展开显示 / 收起隐藏）
    TIP_GAP = 4          # 标题（大字）与小字提示之间的间距，写进富文本的 margin-top
    HEAD_ROW_H = 28      # 首行高度 = 添加按钮高度：让「有无添加按钮」的分组标题行等高
    HEAD_MIN_H = 60      # 标题行**最小**高度：小字删掉之后仍保留原来的两行高度（文字垂直居中，卡片 62px）
    TICK_MS = 16
    RADIUS = PAGE_CARD_RADIUS          # 卡片外框圆角（2026-11-21：10 → 12）
    INNER_RADIUS = PAGE_CARD_INNER_RADIUS  # 内部色块圆角 = 外框圆角 − 1px 边框（9 → 11）
    CARD_BORDER = 1      # 卡片边框宽度（QSS 值，仅用于高度换算）

    toggled = Signal(bool)   # 参数：切换后的「是否收起」

    def __init__(self, title, hint=None, add_text=None, on_add=None,
                 collapsed=True, parent=None):
        super().__init__(parent)
        self._collapsed = bool(collapsed)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        # 1) 卡片：外框边框随高度动画拉长，内部自上而下是 标题行 → 内容区
        self._card = SquircleFrame(COLOR_WHITE, COLOR_BORDER, self.RADIUS)
        self._card.setObjectName("permGroupBox")
        self._card.setStyleSheet(
            ('QFrame#permGroupBox{background:' + COLOR_WHITE + '; border:1px solid ' + COLOR_BORDER + ';') + 
            f" border-radius:{self.RADIUS}px;}}"
            "QFrame#permGroupBox QLabel{background:transparent;}"
        )
        card_lay = QVBoxLayout(self._card)
        # 子控件让开 1px 边框：Qt 会把 QSS 的边框宽度算进布局可用区（自动 1px 内缩），
        # 这里不再手动加 margins，高度计算时按 CARD_BORDER*2 补回来即可。
        card_lay.setContentsMargins(0, 0, 0, 0)
        card_lay.setSpacing(0)

        # 2) 标题行（+ 小字提示）：整块可点，右端依次是「添加按钮」「展开指示箭头」
        self._head = _HeadFrame()
        self._head.setCursor(Qt.PointingHandCursor)
        # 标题行**不可压缩**（垂直 Minimum）+ `resizeEvent` 里 `setFixedHeight` 钉死：
        # 展开 / 收起动画期间卡片高度被强制改变，容器一旦小于布局的 minimumSize，
        # QBoxLayout 会「等比压缩所有子项」（实测标题行 56 → 28），小字提示被逐帧
        # 压扁又弹回 → 文字抽动。与 API 行把名称行 setFixedHeight(60) 是同一手法。
        self._head.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        hv = QVBoxLayout(self._head)
        hv.setContentsMargins(10, 6, 10, 6)
        hv.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        # 「大字标题 + 小字提示」= **同一个富文本 QLabel**（一个整体，一起排布 / 一起绘制）。
        # 拆成两个 widget 时它们会被各自 polish / 重排，hover 淡入一次各被刷 28 次，
        # 小字就会出现「重新渲染」的观感。
        self._title_lbl = QLabel()
        self._title_lbl.setTextFormat(Qt.RichText)
        self._title_lbl.setWordWrap(True)
        self._title_lbl.setStyleSheet("background:transparent;")
        self._title_lbl.setText(self._head_html(title, hint))
        top.addWidget(self._title_lbl, 1)
        # 添加按钮 + 展开箭头：装在**固定高 HEAD_ROW_H 的容器**里，整体贴首行对齐。
        # 首行的高度就由这个容器撑着（`QLabel` 的文档比 28px 矮，靠默认 AlignVCenter 居中），
        # 所以 `_head_html` 里**不需要**再写 `line-height` —— 见那边的说明。容器内两者垂直居中、间距 8px。
        self._head_btns = QWidget()
        self._head_btns.setFixedHeight(self.HEAD_ROW_H)
        btns = QHBoxLayout(self._head_btns)
        btns.setContentsMargins(0, 0, 0, 0)
        btns.setSpacing(8)
        # 添加按钮：标题行右端、箭头左侧；**仅展开时显示**（200ms 淡入淡出）
        self._add_btn = None
        self._add_btn_eff = None
        self._add_anim = None
        self._live_add_effect = None
        if add_text:
            self._add_btn = QPushButton(add_text)
            self._add_btn.setObjectName("outlineBtn")
            self._add_btn.setCursor(Qt.PointingHandCursor)
            self._add_btn.setFixedHeight(self.HEAD_ROW_H)   # 与首行同高（等高）
            self._add_btn.clicked.connect(lambda _=False: on_add())
            # ★透明度状态镜像：**不挂到按钮上**。真正的 QGraphicsOpacityEffect 只在
            #   200ms 淡入 / 淡出期间临时挂载，动画结束就摘掉 —— 否则滚动区滚动时
            #   effect 的离屏 pixmap 会留在原地，表现为「添加按钮不跟着卡片走」。
            self._add_btn_eff = QGraphicsOpacityEffect(self._add_btn)
            self._add_btn_eff.setOpacity(0.0)   # 默认收起 → 初始全透明
            btns.addWidget(self._add_btn, 0, Qt.AlignVCenter)
        self._chevron = QLabel()
        self._chevron.setFixedSize(14, 14)
        btns.addWidget(self._chevron, 0, Qt.AlignVCenter)
        top.addWidget(self._head_btns, 0, Qt.AlignTop)
        # **首尾各一个 addStretch**：把「大字（+ 小字）+ 右侧按钮容器」整行在标题行里
        # **垂直居中**。高度 = max(文字行所需高度, HEAD_MIN_H = 60px)（见 `_head_height()`）：
        #   - 文字行本身由右侧那个固定 28px 的 `_head_btns` 撑高（文档只有 16px 上下，
        #     在 QLabel 里按默认 AlignVCenter 居中），带小字时再叠 4px 间距 + 16px 小字行；
        #   - 没小字（现行的四个分组）：28px 的行放进 60px 里，多出来的 20px 上下各分 10px。
        # 这正是 2026-09-18 用户口径「卡片高度改回原来的 62px、边框内的文字居中」的实现；
        # 文字相对上边框的位置**全程不变**（展开 / 收起只改卡片高度，见类文档）。
        # 注意：居中**不是**抽动问题的修复 —— 抽动的真因是动画期间内容区被
        # `QBoxLayout` 上移盖住标题行，见类文档第 2 条。
        hv.addStretch(1)
        hv.addLayout(top)
        hv.addStretch(1)
        card_lay.addWidget(self._head)

        # 4) 内容区：行都加到 body_lay（收起时整体隐藏）；行间无缝，靠卡片裁切
        self._content = QWidget()
        self._content.setStyleSheet("background:transparent;")
        # 备份默认垂直策略：动画期间会被临时改成 Ignored（见 `_set_content_shrinkable`），
        # 动画结束必须原样还原。
        self._content_v_policy = self._content.sizePolicy().verticalPolicy()
        self.body_lay = QVBoxLayout(self._content)
        self.body_lay.setContentsMargins(0, 0, 0, 0)
        self.body_lay.setSpacing(0)
        card_lay.addWidget(self._content)
        lay.addWidget(self._card)

        # 标题 hover 渐变：白 #FFFFFF → 淡蓝 #E6F1FB（与 _PermRow 同手感）
        self._hover_t = 0.0
        self._head_anim = QVariantAnimation(self)
        self._head_anim.setDuration(self.HEAD_HOVER_MS)
        self._head_anim.valueChanged.connect(self._apply_head_bg)
        self._head.mousePressEvent = self._head_press
        self._head.enterEvent = self._head_enter
        self._head.leaveEvent = self._head_leave
        self._apply_head_bg(0.0)

        # 高度动画（QTimer 手动驱动，同 API 行）
        self._h_anim_timer = QTimer(self)
        self._h_anim_timer.setInterval(self.TICK_MS)
        self._h_anim_timer.timeout.connect(self._h_anim_tick)

        # 展开收尾「放开最小高度」的延迟触发器：见 `_release_min_height`
        self._min_release_timer = QTimer(self)
        self._min_release_timer.setSingleShot(True)
        self._min_release_timer.setInterval(0)
        self._min_release_timer.timeout.connect(self._release_min_height)

        self.set_collapsed(self._collapsed, animate=False)

    # ---- 状态 ----

    def is_collapsed(self):
        return self._collapsed

    def toggle(self):
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed, animate=True):
        """切换展开 / 收起。状态真的变化时发 `toggled`（程序化调用也会被记录）。"""
        collapsed = bool(collapsed)
        changed = collapsed != self._collapsed
        self._collapsed = collapsed
        self._update_chevron()
        # 标题行在「收起」时是卡片最后一块（四角都要圆），展开后只圆上面两角
        self._apply_head_bg(self._hover_t)
        collapsed_h, expanded_h = self._measure()
        if not animate or not self.isVisible():
            # 免动画路径：直接落到终态（首次构建走这里，避免开局闪一下）
            self._h_anim_timer.stop()
            self._min_release_timer.stop()
            # 兜底还原策略：若上一次动画被此处打断（快速连点），策略可能还停在 Ignored
            self._set_content_shrinkable(False)
            self._content.setVisible(not collapsed)
            self._set_add_btn_visible(not collapsed, animate=False)
            # 收起态把高度钉死（min = max）：卡片不允许被父布局压扁，
            # 否则滚动区内容超高时标题 / 小字提示会被裁掉
            self.setMinimumHeight(collapsed_h if collapsed else 0)
            self.setMaximumHeight(collapsed_h if collapsed else MAX_WIDGET_H)
        else:
            start_h = max(self.height(), collapsed_h)
            # 动画开始：作废上一次「展开收尾延迟放开最小高度」（否则它会在本帧把最小高度清零，
            # 让正在进行的收起动画被父布局拉回 sizeHint）
            self._min_release_timer.stop()
            # **必须在显示内容区之前**先让它"没有最小高度诉求"：否则会存在一瞬
            # 「内容区已可见、卡片还只有收起高度」，布局立刻把它上移盖住标题行
            # （逐次布局采样实测 content.y 会掉到 31）。见 `_set_content_shrinkable`。
            self._set_content_shrinkable(True)
            if not collapsed:
                # 先显示内容（它在标题下方），再由高度动画逐步露出
                self._content.setVisible(True)
            # 添加按钮随展开淡入 / 随收起淡出（与高度动画同时进行）
            self._set_add_btn_visible(not collapsed, animate=True)
            # 立刻锁住当前高度，防 setVisible 让 layout 跳到 sizeHint
            self.setMinimumHeight(start_h)
            self.setMaximumHeight(start_h)
            self._animate_height(expanded_h if not collapsed else collapsed_h)
        if changed:
            self.toggled.emit(collapsed)

    def _release_min_height(self):
        """展开收尾：等布局把 sizeHint 重算完之后，再把最小高度交还给父布局。

        `_set_content_shrinkable(False)` 引起的布局失效是**排队投递**的 —— 同一个事件循环
        轮次里，分组自己的 `sizeHint()` 读到的还是「内容区按 Ignored 算」的旧值（只有标题
        行 62px）。若当场 `setMinimumHeight(0)`，父布局会先按 62px 摆一次、下一轮才弹回
        370px，展开收尾闪一下。推迟到下一轮就正好用上正确的 370px，不产生这个中间态。
        """
        if not self._collapsed:
            self.setMinimumHeight(0)

    @classmethod
    def _head_html(cls, title, hint):
        """标题行的富文本：**大字标题与小字提示合成同一个控件**（一个整体）。

        ⚠️ **首行刻意不写 `line-height`**（2026-09-18 第十二轮）：Qt 的富文本遇到固定行高时会把
        字形**贴着行盒底部**摆 —— 真机字体实测「28px 行盒里墨迹中心比行盒中心低 5.8px」，
        于是按行盒居中 = 大字看着偏下（用户看到的就是这个）。交给字体自己的行高时字形天然居中
        （实测偏差 -0.2px），再由 `hv` 首尾两个拉伸项把行盒居中，才是真的视觉居中。
        首行高度照样是 28px：右侧那个固定 `HEAD_ROW_H` 的 `_head_btns` 撑着，
        `QLabel` 默认 `AlignVCenter` 把这段文档在 28px 里居中 —— **几何一点没变**，
        所以展开 / 收起动画的那套「位置全程不变」断言不受影响。
        提示行补 `margin-top:4px`。文本一律 HTML 转义，避免标题 / 提示里的 `<` `&` 破坏富文本。
        """
        esc = lambda s: html.escape(str(s), quote=False)   # noqa: E731
        out = (f'<div style="margin:0; font-weight:bold;'
               f' color:{COLOR_TEXT};">{esc(title)}</div>')
        if hint:
            out += (f'<div style="margin:{cls.TIP_GAP}px 0 0 0; line-height:16px;'
                    f' color:{COLOR_TEXT_MUTED}; font-size:12px;">{esc(hint)}</div>')
        return out

    def _head_height(self):
        """标题行真实高度：小字提示会自动换行，必须按**当前宽度**算而不是裸 sizeHint。

        `sizeHint()` 在控件还没有宽度时（构造阶段）返回的是「按方形估算」的多行高度，
        比实际所需的单行高度大好几像素，直接用会让卡片上下留白不一致。

        **下限 `HEAD_MIN_H`（60px）**：小字提示删掉之后（2026-09-18）四个分组的文字块只剩
        28px，按布局算出来是 40px —— 卡片会跟着缩到 42px。用户要求「改回原来的高度」，
        所以这里兜一道底：恒 ≥ 60px，短出来的部分由 `hv` 首尾两个拉伸项上下均分
        （文字垂直居中，卡片 = 60 + 上下各 1px 边框 = 62px）。
        ⚠️ `setFixedHeight` **不会**改变 `sizeHint()`（仍返回 40px），断言高度请用本函数或
        `HEAD_MIN_H`，不要用 `_head.sizeHint().height()`。
        """
        width = self._head.width() or self._card.width()
        lay = self._head.layout()
        if width > 0 and lay.hasHeightForWidth():
            h = lay.heightForWidth(width)
        else:
            h = self._head.sizeHint().height()
        return max(h, self.HEAD_MIN_H)

    def _sync_head_height(self):
        """把标题行高度**钉死**为当前宽度下的真实高度（`setFixedHeight`）。

        展开 / 收起动画期间卡片高度被强制改变，而 QBoxLayout 在容器小于自己的 minimumSize 时
        会**等比压缩所有子项**（实测标题行 56→28）。`setFixedHeight` 给的是硬约束、布局必须
        遵守，于是标题行高度全程不变。与 API 行把名称行 `setFixedHeight(60)` 是同一手法。
        注意：这只解决了"标题行自己被压扁"，**没有**解决"内容区被上移盖住标题行" ——
        后者由 `_set_content_shrinkable` 在动画期间处理。
        """
        h = self._head_height()
        if h > 0 and self._head.minimumHeight() != h:
            self._head.setFixedHeight(h)

    def _set_content_shrinkable(self, on):
        """动画期间临时把内容区**垂直策略改成 `Ignored`**（无最小高度诉求）。

        展开 / 收起动画会强制改变卡片高度。只要「标题行 + 内容区最小高度」超过当前卡片
        高度，`QBoxLayout` 就会兜底压缩，并把内容区**整体上移**（实测 `content.y` 从 61
        掉到 0/36/42/48/55），它那些不透明白底的列表行随即盖在标题行的小字上 → 标题 / 小字
        「消失后又逐帧露出」（抽动）。把内容区垂直策略设为 `Ignored` 后，它向布局报的
        最小高度是 0 → 布局永远"装得下" → 内容区恒贴在标题行正下方，只被卡片裁掉。

        **动画结束必须还原**：`Ignored` 会让卡片 `sizeHint` 不含内容区高度，若一直保留，
        松开高度约束（`setMinimumHeight(0)`）后卡片会缩回"只有标题行"的高度、内容被裁没。
        """
        pol = self._content.sizePolicy()
        target = QSizePolicy.Ignored if on else self._content_v_policy
        if pol.verticalPolicy() != target:
            pol.setVerticalPolicy(target)
            self._content.setSizePolicy(pol)

    def _measure(self):
        """返回 (收起高度, 展开高度)。与内容区当前可见性无关，直接按 sizeHint 算。"""
        head = self._head_height()
        # 卡片自身上下各 1px 边框不占 sizeHint，要显式加进高度里
        border = 2 * self.CARD_BORDER
        collapsed = head + border
        return collapsed, collapsed + self._content.sizeHint().height()

    def finish_body(self):
        """内容区收尾：把末行标记为「底部圆角」，与卡片外框圆角对齐。

        行本身没有边框、左右铺满卡片，方形色块会在卡片圆角处顶出去，所以末行
        单独补上底部圆角。每次往 `body_lay` 加完行后调用一次。
        """
        last = None
        for i in range(self.body_lay.count()):
            w = self.body_lay.itemAt(i).widget()
            if w is not None:
                last = w
        if last is not None and hasattr(last, "set_round_bottom"):
            last.set_round_bottom(True)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if not getattr(self, "_card", None):
            return
        # 宽度确定后（首次布局 / 滚动条出现消失 / 窗口缩放）把标题行高度钉死，
        # 这样展开动画期间它不会被卡片「等比压缩」→ 文字不再抽动。
        self._sync_head_height()
        # 首次布局后卡片宽度才确定，标题行（小字提示换行）的真实高度随之确定 →
        # 重新校准收起高度。否则初始收起态会和「手动收起一次」差几像素，
        # 几个分组之间也不一致。
        if not self._collapsed:
            return
        if self._h_anim_timer.isActive():
            return
        target = self._measure()[0]
        if target != self.maximumHeight():
            self.setMinimumHeight(target)
            self.setMaximumHeight(target)

    def _animate_height(self, target_h):
        # 注意：调用前 `set_collapsed` 已把内容区策略切成 Ignored（必须在 `setVisible` 之前），
        # 动画结束时由 `_h_anim_tick` 还原。这里不再重复切换，避免两处状态分叉。
        self._h_start = self.height()
        self._h_end = int(target_h)
        self._h_steps = max(1, self.ANIM_MS // self.TICK_MS)
        self._h_step = 0
        self._h_anim_timer.start()

    def _h_anim_tick(self):
        self._h_step += 1
        t = min(1.0, self._h_step / self._h_steps)
        h = int(self._h_start + (self._h_end - self._h_start) * t)
        # 同时设最小和最大高度，让 layout 接受新高度
        self.setMinimumHeight(h)
        self.setMaximumHeight(h)
        if self._h_step >= self._h_steps:
            self._h_anim_timer.stop()
            if self._collapsed:
                # 收起完成：先隐藏内容，再还原策略（内容已隐藏，还原后布局不会把它上移闪一下）
                self._content.setVisible(False)
                self._set_content_shrinkable(False)
                # 高度钉死：不允许父布局把卡片压扁
                self.setMinimumHeight(self._h_end)
                self.setMaximumHeight(self._h_end)
            else:
                # 展开完成：先还原策略（让卡片 sizeHint 重新包含内容区高度），再放开高度限制。
                self._set_content_shrinkable(False)
                self.setMaximumHeight(MAX_WIDGET_H)
                # 关键：**本帧先钉住展开高度，把"放开最小高度"推迟到下一轮布局之后**。
                # `setSizePolicy` 的失效是排队投递的，同一轮里分组自己的 sizeHint 还是旧值
                # （内容区按 Ignored 算 = 只剩标题行 62px）；此刻若放开最小高度，父布局会先按
                # 62px 摆一次、下一轮才弹回 370px → 展开收尾闪一下（实测收尾 5 个布局事件里
                # 卡片掉回 62、内容区 y 掉到 31，标题行小字又被盖住一瞬）。
                self.setMinimumHeight(self._h_end)
                self._min_release_timer.start()

    def _update_chevron(self):
        pm = _chevron_pixmap(self._collapsed)
        if not pm.isNull():
            self._chevron.setPixmap(pm)

    def _set_add_btn_visible(self, visible, animate=True):
        """添加按钮只随分组展开显示：展开 → 淡入并显示；收起 → 淡出后隐藏。

        用 `QGraphicsOpacityEffect` + `QPropertyAnimation` 做 200ms 淡入淡出；
        免动画（首次构建 / 面板尚未显示）时直接落到终态。

        ★effect **只在动画期间挂载**，结束立刻 `setGraphicsEffect(None)`：常驻 effect 会让
          滚动区里的按钮在滚动时留下固定残影（2026-12-04 用户报障）。
        """
        if self._add_btn is None:
            return
        self._stop_add_fade()
        if not animate or not self.isVisible():
            self._add_btn_eff.setOpacity(1.0 if visible else 0.0)
            self._add_btn.setVisible(visible)
            return
        start = self._add_btn_eff.opacity()
        if visible:
            self._add_btn.setVisible(True)
        live = QGraphicsOpacityEffect(self._add_btn)
        live.setOpacity(start)
        self._live_add_effect = live
        self._add_btn.setGraphicsEffect(live)
        self._add_anim = QPropertyAnimation(live, b"opacity", self)
        self._add_anim.setDuration(self.ADD_FADE_MS)
        self._add_anim.finished.connect(
            lambda v=1.0 if visible else 0.0: self._finish_add_fade(v)
        )
        self._add_anim.setStartValue(start)
        self._add_anim.setEndValue(1.0 if visible else 0.0)
        self._add_anim.start()

    def _stop_add_fade(self):
        """停掉在途动画并摘掉临时 effect；把当前透明度记回状态镜像。"""
        if self._add_anim is not None:
            self._add_anim.stop()
            self._add_anim = None
        if self._add_btn is not None:
            live = self._live_add_effect
            if live is not None:
                self._add_btn_eff.setOpacity(live.opacity())
                if self._add_btn.graphicsEffect() is live:
                    self._add_btn.setGraphicsEffect(None)
            elif self._add_btn.graphicsEffect() is not None:
                self._add_btn.setGraphicsEffect(None)
        self._live_add_effect = None

    def _finish_add_fade(self, final_opacity):
        """动画结束：摘下 effect，记录终值；淡出到 0 时真正隐藏按钮。"""
        if self._add_btn is None:
            return
        self._add_anim = None
        live = self._live_add_effect
        if live is not None and self._add_btn.graphicsEffect() is live:
            self._add_btn.setGraphicsEffect(None)
        self._live_add_effect = None
        self._add_btn_eff.setOpacity(final_opacity)
        if final_opacity <= 0.0:
            self._add_btn.setVisible(False)

    # ---- 交互 ----

    def _head_press(self, e):
        if e.button() != Qt.LeftButton:
            return
        self.toggle()
        e.accept()

    def _head_enter(self, e):
        self._head_anim.stop()
        self._head_anim.setStartValue(self._hover_t)
        self._head_anim.setEndValue(1.0)
        self._head_anim.start()

    def _head_leave(self, e):
        # 鼠标移到标题行内的添加按钮上时也会触发本控件的 leaveEvent，
        # 这种情况不该收起 hover 底色（否则底色会在按钮周围「缺一块」）
        if self._add_btn is not None and self._add_btn.underMouse():
            return
        self._head_anim.stop()
        self._head_anim.setStartValue(self._hover_t)
        self._head_anim.setEndValue(0.0)
        self._head_anim.start()

    def _apply_head_bg(self, t):
        """标题行底色（**自绘**，不设 QSS —— 见 `_HeadFrame` 的说明）。

        白 `#FFFFFF` → 淡蓝 `#E6F1FB`（`HEAD_HOVER_BG`）按 t 插值；它位于卡片顶部：
        上面两角恒为内圆角；收起时它同时是卡片底部 → 四角全圆。
        """
        self._hover_t = float(t)
        r0, g0, b0 = 255, 255, 255
        r1, g1, b1 = self.HEAD_HOVER_BG
        color = QColor(
            int(r0 + (r1 - r0) * self._hover_t),
            int(g0 + (g1 - g0) * self._hover_t),
            int(b0 + (b1 - b0) * self._hover_t),
        )
        inner = self.INNER_RADIUS
        self._head.set_bg(color, inner, inner if self._collapsed else 0)
