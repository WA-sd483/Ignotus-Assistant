# -*- coding: utf-8 -*-
"""Verbatim MainWindowNavMixin methods for MainWindow."""
from .theme import (COLOR_BLUE, COLOR_BLUE_DARK, COLOR_BLUE_HOVER, COLOR_BLUE_LIGHT, COLOR_DANGER, COLOR_STATUS_BLUE, COLOR_WARN, COLOR_WARN_BG, COLOR_WARN_BORDER, COLOR_WHITE)

from .common import *


class _NavSubmenu(QWidget):
    """左栏「记忆管理」下的三个子菜单（记忆 / 整理 / 遗忘，2026-12-20）。

    三者**不是**三个页面：它们只是同一张记忆管理页里的三个滚动分区（见 MemoryPanel）。
    这里只负责左栏这一截：
    - 展开 / 收起 = 与 `_CollapsibleGroup` 同一条「QTimer 16ms 手动改高度」路径（200ms）；
      按钮固定高 32px，动画期间只被容器裁切、不会被压扁重排。
    - 选中态只加粗 + 白字（常态透明底，不跟父级一样整颗变蓝）；hover 仍变色
      （颜色 / 底色见 `widgets/buttons.py` 的 `leftSubNavBtn` 分支）。
    - 点击只回调 `on_pick(key)`；真正的滚动由 MemoryPanel 做，滚动回传的
      `sectionChanged` 再调 `set_active(key)`，所以「选中态」的最终真值是按钮 checked。
    """

    ANIM_MS = 200
    TICK_MS = 16
    BTN_H = 32
    BTN_GAP = 2
    PAD_Y = 2

    def __init__(self, items, on_pick, parent=None):
        super().__init__(parent)
        self._expanded = False
        self._on_pick = on_pick
        self.buttons = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, self.PAD_Y, 0, self.PAD_Y)
        lay.setSpacing(self.BTN_GAP)
        lay.setAlignment(Qt.AlignTop)
        for key, name in items:
            btn = QPushButton(name)
            btn.setObjectName("leftSubNavBtn")
            btn.setFixedHeight(self.BTN_H)
            btn.setCheckable(True)
            btn.setAutoExclusive(False)
            btn.setCursor(Qt.PointingHandCursor)
            # 选中态由 set_active / scroll 联动写；禁止点击时 Qt 先自行 toggle，免得
            # 松开/按下瞬间出现错误底色。
            btn.nextCheckState = lambda: None
            btn.setStyleSheet(
                "QPushButton{background:transparent; color:" + COLOR_BLUE_DARK
                + "; border:1px solid transparent; border-radius:12px; font-size:12px;}"
                "QPushButton:hover{color:" + COLOR_BLUE_DARK + ";}"
                # 2026-12-20 用户口径：选中只让字体变粗（颜色与未选中相同，不改成白字）；
                # 悬停不论选中与否都用浅色底（见 buttons.py 的 leftSubNavBtn 分支）。
                "QPushButton:checked{font-weight:bold;}"
            )
            btn.clicked.connect(lambda _=False, k=key: self._pick(k))
            lay.addWidget(btn)
            self.buttons[key] = btn
        self._timer = QTimer(self)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._start_h = 0
        self._end_h = 0
        self._steps = 1
        self._step = 0
        self.setFixedHeight(0)
        self.setVisible(False)

    # ---- 内容高度 / 状态 ----

    def _content_height(self):
        return int(self.layout().sizeHint().height())

    def is_expanded(self):
        return bool(self._expanded)

    def active_key(self):
        for key, btn in self.buttons.items():
            if btn.isChecked():
                return key
        return ""

    def _pick(self, key):
        if callable(self._on_pick):
            self._on_pick(key)

    def set_active(self, key):
        """按分区 key 点亮子菜单（未命中 = 全部不选）。"""
        for k, btn in self.buttons.items():
            on = (k == key)
            if btn.isChecked() != on:
                btn.setChecked(on)
            elif on:
                btn.update()

    # ---- 展开 / 收起（高度动画，同 `_CollapsibleGroup`） ----

    def set_expanded(self, expanded, animate=True):
        expanded = bool(expanded)
        if expanded == self._expanded and not self._timer.isActive():
            if not expanded:
                self.setFixedHeight(0)
                self.setVisible(False)
            return
        self._expanded = expanded
        target = self._content_height() if expanded else 0
        # 注意不能看 `self.isVisible()`：收起时本控件被显式 `setVisible(False)`，下一次
        # 展开若以此判「不可见就免动画」会直接跳到终态（实测展开动画 0 帧）。看父页面即可。
        _parent = self.parentWidget()
        if not animate or _parent is None or not _parent.isVisible():
            self._timer.stop()
            self.setFixedHeight(target)
            self.setVisible(expanded)
            return
        self._start_h = int(self.height())
        self._end_h = int(target)
        self._steps = max(1, self.ANIM_MS // self.TICK_MS)
        self._step = 0
        if expanded:
            self.setVisible(True)
        self._timer.start()

    def _tick(self):
        self._step += 1
        t = min(1.0, self._step / self._steps)
        h = int(self._start_h + (self._end_h - self._start_h) * t)
        self.setFixedHeight(h)
        if self._step >= self._steps:
            self._timer.stop()
            self.setFixedHeight(self._end_h)
            if not self._expanded:
                self.setVisible(False)


class MainWindowNavMixin:

    def _build_titlebar(self):
        bar = QFrame()
        bar.setFixedHeight(48)
        bar.setStyleSheet(('background:' + COLOR_BLUE_HOVER + '; border:none;'))
        h = QHBoxLayout(bar)
        h.setContentsMargins(20, 0, 20, 0)
        h.setSpacing(0)
        self._title_label = QLabel("Ignotus Assistant")
        self._title_label.setStyleSheet(('color:' + COLOR_WHITE + '; font-size:18px; font-weight:bold; background:transparent;'))
        h.addWidget(self._title_label)

        # 中间导航栏：聊天 / 管理 / 设置（PCL 风格胶囊按钮）
        # ★2026-11-21：按钮只画文字；白底胶囊由 `_NavGroup` 统一画（会伸缩 / 平移 / 弹动）
        self._nav_chat_btn = _NavButton("聊天")
        self._nav_manage_btn = _NavButton("管理")
        self._nav_settings_btn = _NavButton("设置")
        for btn in (self._nav_chat_btn, self._nav_manage_btn, self._nav_settings_btn):
            btn.setObjectName("navBtn")
            btn.setFixedSize(72, 32)
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
        self._nav_chat_btn.setChecked(True)
        self._nav_chat_btn.clicked.connect(lambda: self._select_nav(0))
        self._nav_manage_btn.clicked.connect(lambda: self._select_nav(1))
        self._nav_settings_btn.clicked.connect(lambda: self._select_nav(2))
        # 字体仍走 QSS（`_NavButton.paintEvent` 读 `self.font()`）；文字颜色由自绘控制
        nav_qss = (
            ('QPushButton{background:transparent; color:' + COLOR_WHITE + '; border:none; border-radius:16px; font-size:13px; font-weight:bold;}QPushButton:hover{color:' + COLOR_WHITE + ';}QPushButton:checked{color:' + COLOR_BLUE + ';}')
        )
        self._nav_chat_btn.setStyleSheet(nav_qss)
        self._nav_manage_btn.setStyleSheet(nav_qss)
        self._nav_settings_btn.setStyleSheet(nav_qss)
        # nav 容器：三颗按钮 + 同一颗在它们之间移动的白色胶囊
        nav_w = _NavGroup((self._nav_chat_btn, self._nav_manage_btn, self._nav_settings_btn))
        self._nav_group = nav_w

        # 右侧窗口控制按钮
        self._min_btn = QPushButton()
        self._min_btn.setIcon(QIcon(_MINIMIZE))
        self._min_btn.setIconSize(self._min_btn.iconSize())
        self._min_btn.setFixedSize(40, 36)
        self._min_btn.setStyleSheet(
            ('QPushButton{background:transparent; border:none;}QPushButton:hover{background:' + COLOR_BLUE + ';}')
        )
        self._min_btn.clicked.connect(self.showMinimized)
        self._close_btn = QPushButton()
        self._close_btn.setIcon(QIcon(_CLOSE))
        self._close_btn.setIconSize(self._close_btn.iconSize())
        self._close_btn.setFixedSize(40, 36)
        self._close_btn.setStyleSheet(
            ('QPushButton{background:transparent; border:none;}QPushButton:hover{background:' + COLOR_DANGER + ';}')
        )
        self._close_btn.clicked.connect(self.close)

        # 标题栏三等分：title_w(左对齐) | nav_w(居中) | btns_w(右对齐)，各 stretch=1 均分
        title_w = _Segment()
        title_w_lay = QHBoxLayout(title_w); title_w_lay.setContentsMargins(0, 0, 0, 0); title_w_lay.setSpacing(0)
        title_w_lay.addWidget(self._title_label, 0, Qt.AlignLeft | Qt.AlignVCenter)
        title_w_lay.addStretch(1)
        h.addWidget(title_w, 1)

        h.addWidget(nav_w, 1)

        btns_w = _Segment()
        btns_w_lay = QHBoxLayout(btns_w); btns_w_lay.setContentsMargins(0, 0, 0, 0); btns_w_lay.setSpacing(0)
        btns_w_lay.addStretch(1)
        btns_w_lay.addWidget(self._min_btn, 0, Qt.AlignRight | Qt.AlignVCenter)
        btns_w_lay.addWidget(self._close_btn, 0, Qt.AlignRight | Qt.AlignVCenter)
        h.addWidget(btns_w, 1)

        # 自定义标题栏支持拖动窗口（标题栏整体可拖，不限于文字）
        self._drag_pos = None
        bar.mousePressEvent = self._title_mouse_press
        bar.mouseMoveEvent = self._title_mouse_move
        # ★★2026-10-02 第六批（用户报「双击软件窗口顶部栏时会把窗口铺满整个屏幕」）：**不绑双击**。
        #   这里原来有一句 `bar.mouseDoubleClickEvent = lambda e: self.toggleMaximized()`。
        #   本窗口是 `FramelessWindowHint`，真机量到的 `GWL_STYLE = 0x96000000` —— 只有
        #   `WS_POPUP|WS_VISIBLE|WS_CLIPSIBLINGS|WS_CLIPCHILDREN`，**没有**
        #   `WS_THICKFRAME` / `WS_MAXIMIZEBOX` / `WS_CAPTION` ⇒
        #     · 鼠标拖窗口边缘**本来就改不了大小**（没有 THICKFRAME，Windows 不给缩放边框，
        #       Aero Snap 也不生效），系统按钮里也没有最大化；
        #     · ⇒ **那条双击是唯一能把窗口撑到全屏的入口**。删掉它，「窗口大小恒定」就成立了
        #       （用户口径：不能铺满全屏、也不能拉伸）。
        #   ⚠️别再给它加任何最大化入口（`showMaximized` / `setWindowState` / 系统快捷键）。
        #   ⚠️也别顺手改成 `setFixedSize` 来"加固" —— 用户要的是「**用户**改不了大小」，
        #     不是「程序改不了」：`setFixedSize` 会让 `resize()` 一律变成空操作，而
        #     `tools/render_shots.py` 按 860×560 出图、`tests/smoke_pipeline.py` 按不同窗宽
        #     验证气泡上限，这些都靠程序自己 resize（见 `resizeEvent` 里那两条浮层重摆）。
        return bar

    # ---- 外部唤起（托盘 / 桌宠右键菜单）----

    def bring_to_front(self):
        """显示主窗口并前置，**不改动当前页面**。

        2026-09-19 十五改：**窗口最小化到任务栏时 `show()` 是空操作** —— 最小化态下 `isVisible()`
        本来就是 True（见 §14），`show()` = `setVisible(True)` 因此什么都不做，窗口继续躺在任务栏里，
        「右键桌宠 → 主界面 / 设置」点了等于没点。实测：最小化后 `show()`，`isMinimized()` 仍为真。
        所以最小化时改走 `showNormal()`（只清 `WindowMinimized` 位）。

        为什么**不**无条件调 `showNormal()`：它在「可见的**最大化**窗口」上会把窗口还原成普通大小，
        「最大化着点托盘」会被无辜缩小。只在 `isMinimized()` 为真时才走它；而 Windows 上 Qt 把
        最大化位保留在最小化态里（`windowState()` = `min|max`），所以「最大化 → 最小化 → 唤起」
        仍还原成最大化。
        ★2026-10-02 第六批起，本窗口**已没有任何最大化入口**（标题栏双击那条已删，见
        `_build_titlebar`）⇒ 这段是**防御性**的，别据此又去补一个最大化入口。详见 docs/02 §17。
        """
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    # ---- 页面状态（main.py 用它重判桌宠气泡的出现条件）----

    def is_chat_page(self) -> bool:
        """当前右栏是不是**聊天页**（桌宠气泡的条件之一，见 docs/02 §14.5）。"""
        return self._right_stack.currentIndex() == self.PAGE_CHAT

    def is_chat_visible(self) -> bool:
        """聊天区**用户现在真的看得到**吗：窗口显示着、没最小化、停在聊天页，**且是前台窗口**。

        最小化到任务栏时 `isVisible()` 仍是 True，但聊天区谁都看不见 —— 桌宠气泡的出现条件里
        必须把这一档算进去（否则「最小化着聊天页」时她的回复既没字也没气泡）。
        `打开 XXX` / `搜索 XXX` 会把软件 / 浏览器带到前台；主窗口仍开着但已被盖住，
        这时聊天区同样不可见，必须让桌宠气泡接管。
        """
        return (self.isVisible() and not self.isMinimized() and self.is_chat_page()
                and self.isActiveWindow())

    def changeEvent(self, event):
        """窗口**最小化 / 还原 / 前后台切换**都要重判一次桌宠气泡。"""
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            # ★v0.13.2：最小化**不再**自动收回打字输入（输入模式只通过指令 / 按钮 / Esc 切换）
            self._notify_page_change()
        elif event.type() == QEvent.ActivationChange:
            self._notify_bubble_visibility()

    def set_page_change_cb(self, cb):
        """设置「右栏换页后」的通知（main.py 注入，用来重判桌宠气泡）。"""
        self._page_change_cb = cb

    def _notify_page_change(self):
        """页面**真的换了**之后通知一次。

        必须排在 `setCurrentIndex()` **之后** —— 回调里要读的是新页面（`is_chat_page()`）。
        ★这里**顺带重算一次提示区**（`recompute_facts=False`，只读 cfg、不 stat 模型目录）：
          用户在权限页加完目录、切回聊天页时，「可操作目录为空」那条要当场消失 ——
          否则它一直写着旧结论，比不显示还误导。
        """
        self.refresh_health(recompute_facts=False)
        self._notify_bubble_visibility()

    def _notify_bubble_visibility(self):
        """只通知「聊天区是否可见」这一个结论（激活变化不需要重算提示区）。"""
        if self._page_change_cb is not None:
            self._page_change_cb()

    def open_nav_page(self, nav_index):
        """显示主窗口并切到指定顶部导航：0=聊天 / 1=管理 / 2=设置。

        桌宠右键菜单的「主界面」「设置」走这里 —— 与点击顶部导航按钮完全同一条路径，
        因此「已在设置区再点设置」保持当前页、「从别处进设置」落到通用设置等语义一致。
        """
        self.bring_to_front()
        self._select_nav(nav_index)

    def _select_nav(self, nav_index):
        """顶部导航栏切换：0=聊天，1=管理（管理 API / 管理唤醒词），2=设置（通用 / 权限）。

        左栏形态不在这里决定 —— 它跟着右栏目标页走（`_switch_right_panel` → `_set_left_mode`）。
        """
        cur = self._right_stack.currentIndex()
        if nav_index == 0:
            self._show_chat_panel()
        elif nav_index == 1:
            # 已在某个管理页就保持当前页，只纠正选中态；否则回到管理 API
            if self._is_manage_page(cur):
                self._switch_right_panel(cur)
            else:
                self._show_api_panel()
        else:
            # 已在设置区（通用设置 / 权限管理）→ 点「设置」不改动当前内容；
            # 从别处进设置 → 一律落在「通用设置」（不记忆上次停留的设置页）
            if self._is_settings_page(cur):
                self._switch_right_panel(cur)
            else:
                self._show_settings_page(self.SETTINGS_BASE)

    def _is_manage_page(self, index):
        return index in (self.PAGE_API, self.PAGE_WAKE, self.PAGE_PRESET)

    def _is_settings_page(self, index):
        return index >= self.SETTINGS_BASE

    def _left_mode_for(self, index):
        """右栏页索引 → 左栏形态（唯一的映射入口，别在别处各判一遍）。"""
        if self._is_settings_page(index):
            return self.LEFT_MODE_SETTINGS
        if self._is_manage_page(index):
            return self.LEFT_MODE_MANAGE
        return self.LEFT_MODE_ROLE

    def _update_nav_state(self, current_index=None, animate=True):
        """根据右栏当前页面，同步顶部三个导航按钮的选中态与滑动胶囊。"""
        if current_index is None:
            current_index = self._right_stack.currentIndex()
        self._nav_chat_btn.setChecked(current_index == self.PAGE_CHAT)
        self._nav_manage_btn.setChecked(self._is_manage_page(current_index))
        self._nav_settings_btn.setChecked(self._is_settings_page(current_index))
        if current_index == self.PAGE_CHAT:
            nav_index = 0
        elif self._is_manage_page(current_index):
            nav_index = 1
        else:
            nav_index = 2
        group = getattr(self, "_nav_group", None)
        if group is not None:
            group.set_index(nav_index, animate=animate)

    def _show_settings_page(self, index):
        """切到设置区某个页面（index 为右栏页索引，>=SETTINGS_BASE）。"""
        if not self._is_settings_page(index):
            index = self.SETTINGS_BASE
        # 只有真的发生页面切换才复位折叠分组（重复点同一个设置项不该被弹回去）
        switching = self._right_stack.currentIndex() != index
        self._refresh_settings_panel(index, reset_groups=switching)
        self._switch_right_panel(index)

    def _show_manage_page(self, index):
        """切到管理区某个页面（index 为右栏页索引：管理 API / 管理唤醒词 / 设定卡）。"""
        if index == self.PAGE_WAKE:
            self._show_wake_panel()
        elif index == self.PAGE_PRESET:
            self._show_preset_panel()
        else:
            self._show_api_panel()

    def _sync_settings_nav(self, index):
        for page_index, btn in getattr(self, "_settings_nav_btns", ()):
            btn.setChecked(page_index == index)
        # 「记忆管理」的子菜单只在记忆管理页展开；切到别的设置页 / 别处时顺手收起。
        sub = getattr(self, "_memory_submenu", None)
        if sub is not None:
            mem_index = getattr(self, "_settings_index", {}).get("memory")
            sub.set_expanded(index == mem_index, animate=True)
            if index != mem_index:
                sub.set_active("")      # 离开记忆管理页：子菜单不留任何选中项

    def _sync_manage_nav(self, index):
        for page_index, btn in getattr(self, "_manage_nav_btns", ()):
            btn.setChecked(page_index == index)

    def _title_mouse_press(self, e):
        if e.button() == Qt.LeftButton:
            self._drag_pos = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def _title_mouse_move(self, e):
        if self._drag_pos is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag_pos)

    # ★★2026-10-02 第六批：`toggleMaximized()` 已**整个删掉**（用户口径「窗口大小永远保持不变」）。
    #   它唯一的调用点是标题栏那条双击绑定，绑定删了它就再也没人调 —— 留着会让下一个读代码的
    #   人以为"还有地方能最大化"（§26.4 的规矩：删控件要连槽函数一起删）。
    #   ⚠️窗口的尺寸入口请一律走程序侧 `resize()`；用户侧没有任何入口（见 `_build_titlebar`）。

    def _build_left_panel(self):
        """左栏容器：白底角色区 ↔ 浅蓝底管理导航 / 设置导航，三者互斥切换。"""
        panel = _ColorPanel(self.LEFT_BG_ROLE)
        panel.setObjectName("leftPanel")
        panel.setFixedWidth(self.LEFT_WIDTH)
        self._left_panel = panel

        outer = QVBoxLayout(panel)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._left_stack = _SlideStack()
        outer.addWidget(self._left_stack, 1)

        # 危险操作倒计时提示（胶囊，默认隐藏）：挂在左栏底部而非角色页内，
        # 这样切到管理 / 设置区时倒计时依然可见，不会漏掉关机前的取消时机。
        self._notice_label = SquircleLabel(
            "", fill=COLOR_WARN_BG, border=COLOR_WARN_BORDER, radius=10.0,
        )
        self._notice_label.setWordWrap(True)
        self._notice_label.setMaximumWidth(self.LEFT_WIDTH - 32)
        self._notice_label.setStyleSheet(
            ('color:' + COLOR_WARN + '; background:transparent; padding:4px 10px; font-size:12px;')
        )
        self._notice_label.setAlignment(Qt.AlignCenter)
        self._notice_label.setVisible(False)
        notice_wrap = QHBoxLayout()
        notice_wrap.setContentsMargins(16, 0, 16, 16)
        notice_wrap.addWidget(self._notice_label)
        outer.addLayout(notice_wrap)

        self._left_role_page = self._build_left_role_page()
        self._left_manage_page = self._build_left_manage_page()
        self._left_settings_page = self._build_left_settings_page()
        self._left_stack.addWidget(self._left_role_page)
        self._left_stack.addWidget(self._left_manage_page)
        self._left_stack.addWidget(self._left_settings_page)
        # 形态 → 页面（`_set_left_mode` 唯一的取页入口）
        self._left_pages = {
            self.LEFT_MODE_ROLE: self._left_role_page,
            self.LEFT_MODE_MANAGE: self._left_manage_page,
            self.LEFT_MODE_SETTINGS: self._left_settings_page,
        }

        # 底色渐变：白 ↔ 深蓝（QSS 的 :hover 不支持过渡，这里用 QVariantAnimation 插值）
        self._left_bg_anim = QVariantAnimation(self)
        self._left_bg_anim.setDuration(260)
        self._left_bg_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._left_bg_anim.valueChanged.connect(self._apply_left_bg)
        self._left_slide_anims = []
        self._apply_left_bg(0.0)

        panel.enterEvent = lambda e: self._show_actions()
        panel.leaveEvent = lambda e: self._hide_actions()
        return panel

    def _build_left_role_page(self):
        """角色区：头像 / 名字 / 状态 / 倒计时提示 / 悬浮按钮 / 角色下拉。"""
        page = QWidget()
        page.setStyleSheet("background:transparent;")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 24, 0, 24)
        v.setSpacing(12)
        v.setAlignment(Qt.AlignHCenter)

        # 头像（点击切换角色）
        self._avatar_btn = QPushButton()
        self._avatar_btn.setFixedSize(108, 108)
        self._avatar_btn.setIconSize(QSize(108, 108))
        self._avatar_btn.setStyleSheet(
            ('QPushButton{background:transparent; border:none; border-radius:54px;}QPushButton:hover{background:' + COLOR_BLUE_LIGHT + '; border-radius:54px;}')
        )
        self._avatar_btn.clicked.connect(self._on_avatar_clicked)
        v.addWidget(self._avatar_btn, 0, Qt.AlignHCenter)

        # 角色名
        self._name_label = QLabel()
        self._name_label.setStyleSheet(('font-size:15px; font-weight:bold; color:' + COLOR_BLUE_DARK + '; background:transparent;'))
        self._name_label.setAlignment(Qt.AlignCenter)
        v.addWidget(self._name_label, 0, Qt.AlignHCenter)

        # 状态标签（胶囊）
        self._status_label = SquircleLabel("待机", fill=COLOR_BLUE_LIGHT, radius=10.0)
        self._status_label.setStyleSheet(
            ('color:' + COLOR_STATUS_BLUE + '; background:transparent; padding:4px 12px; font-size:12px;')
        )
        self._status_label.setAlignment(Qt.AlignCenter)
        v.addWidget(self._status_label, 0, Qt.AlignHCenter)

        # 悬浮按钮组（默认隐藏，带 0.3s 淡入淡出）
        self._action_row = QHBoxLayout()
        self._action_row.setSpacing(8)
        self._action_row.setAlignment(Qt.AlignCenter)
        self._pencil_btn = self._make_action_btn(_PENCIL, "编辑")
        self._switch_btn = self._make_action_btn(_SWITCH, "切换角色")
        self._pencil_btn.clicked.connect(self._show_pencil_menu)
        self._switch_btn.clicked.connect(self._enter_switch_mode)
        self._action_row.addWidget(self._pencil_btn)
        self._action_row.addWidget(self._switch_btn)
        self._action_widget = QWidget()
        self._action_widget.setLayout(self._action_row)
        # 透明度效果 + 淡入淡出动画
        self._action_effect = QGraphicsOpacityEffect(self._action_widget)
        self._action_effect.setOpacity(0.0)
        self._action_widget.setGraphicsEffect(self._action_effect)
        self._action_widget.setVisible(False)
        self._action_anim = QPropertyAnimation(self._action_effect, b"opacity", self)
        self._action_anim.setDuration(200)
        v.addWidget(self._action_widget, 0, Qt.AlignHCenter)

        # 切换角色的下拉框（默认隐藏，带透明度效果避免出现时一闪而过）
        self._switch_combo = HoverComboBox()
        for key, role in self.cfg["roles"].items():
            self._switch_combo.addItem(role["name"], key)
            if not is_role_switchable(key):
                # ★艾莲暂不可切换（2026-09-28，用户拍板：贴图未做完）⇒ **灰显 + 选不中**。
                #   走 QComboBox 的标准做法：关掉该行 model item 的 enabled ⇒ 灰字；
                #   `activated` 不会为禁用行发出 ⇒ **点不动**。
                #   ★唯一真值 = `config.SWITCHABLE_ROLES`（别在这儿写死角色名）；见 docs/02 §24。
                item = self._switch_combo.model().item(self._switch_combo.count() - 1)
                if item is not None:
                    item.setEnabled(False)
        self._switch_combo.activated.connect(self._on_switch_combo_activated)
        self._switch_combo.setFixedWidth(140)
        self._switch_combo_effect = QGraphicsOpacityEffect(self._switch_combo)
        self._switch_combo_effect.setOpacity(0.0)
        self._switch_combo.setGraphicsEffect(self._switch_combo_effect)
        self._switch_combo.setVisible(False)
        v.addWidget(self._switch_combo, 0, Qt.AlignHCenter)

        v.addStretch(1)
        return page

    def _build_left_nav_page(self, items, on_pick, submenu_items=None, on_sub_pick=None):
        """左栏导航页（浅蓝底）：若干可切换的胶囊按钮，无标题、各项自顶边留白起等距排列。

        管理导航（`MANAGE_ITEMS`）与设置导航（`SETTINGS_ITEMS`）**共用这一份实现** ——
        两处的尺寸 / 配色 / 选中态 / hover / 入场动画必须完全一致，不允许各写一份。

        `items` 是 `(page_index, 显示名)` 序列，其中 `page_index` 必须等于该面板在
        `_right_stack` 里的真实索引；返回 `(page, [(page_index, btn), ...])`。

        2026-12-20：`submenu_items` 可选（`{page_index: ((key, 名称), ...)}`）——
        有子菜单的那一项下面会跟一个可展开的 `_NavSubmenu`（只有「记忆管理」用到）。
        子菜单按钮**不**进返回的 `btns` 列表（那份仍一一对应设置页）；本方法把子菜单
        对象留在 `self._memory_submenu` 上，供 `_on_memory_section_changed` 同步选中态。
        """
        page = QWidget()
        page.setStyleSheet("background:transparent;")
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 24, 0, 24)
        v.setSpacing(6)

        btns = []
        submenu_items = submenu_items or {}
        for page_index, name in items:
            btn = QPushButton(name)
            btn.setObjectName("leftNavBtn")
            btn.setFixedHeight(40)
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            # 2026-12-20 用户口径：已选中的「记忆管理」再点一次不能有响应（也不能先变成
            # 未选中的浅蓝底再被同步回来）。选中态只由 _sync_settings_nav 写 ——
            # 这里让 Qt 的 nextCheckState 不自行 toggle，点击动作本身交给 clicked 里的
            # `_on_settings_nav_clicked` 判断「是不是同一页」。
            btn.nextCheckState = lambda: None
            btn.setStyleSheet(
                ('QPushButton{background:transparent; color:' + COLOR_BLUE_DARK + '; border:1px solid transparent; border-radius:15px; font-size:13px;}QPushButton:hover{color:' + COLOR_BLUE_DARK + ';}QPushButton:checked{color:' + COLOR_WHITE + '; font-weight:bold;}')
            )
            btn.clicked.connect(lambda _=False, idx=page_index: on_pick(idx))
            row = QHBoxLayout()
            row.setContentsMargins(14, 0, 14, 0)
            row.addWidget(btn)
            v.addLayout(row)
            btns.append((page_index, btn))
            sub_items = submenu_items.get(page_index)
            if sub_items:
                sub = _NavSubmenu(sub_items, on_sub_pick, self)
                sub_row = QHBoxLayout()
                # 左右内边距相等 → 子菜单居中（之前 32/14 会往右偏 9px）。
                sub_row.setContentsMargins(24, 0, 24, 0)
                sub_row.addWidget(sub)
                v.addLayout(sub_row)
                self._memory_submenu = sub

        v.addStretch(1)
        return page, btns

    def _build_left_manage_page(self):
        """管理导航页（浅蓝底）：管理 API / 管理唤醒词（与设置导航同款）。"""
        page, self._manage_nav_btns = self._build_left_nav_page(
            self.MANAGE_ITEMS, self._show_manage_page
        )
        return page

    def _build_left_settings_page(self):
        """设置导航页（浅蓝底）：通用设置 / 权限管理 / 记忆管理（带子菜单）。"""
        memory_index = None
        for i, (key, _name) in enumerate(self.SETTINGS_ITEMS):
            if key == "memory":
                memory_index = self.SETTINGS_BASE + i
        page, self._settings_nav_btns = self._build_left_nav_page(
            ((self.SETTINGS_BASE + i, name)
             for i, (_key, name) in enumerate(self.SETTINGS_ITEMS)),
            self._on_settings_nav_clicked,
            submenu_items=({memory_index: self.MEMORY_SECTIONS}
                           if memory_index is not None else None),
            on_sub_pick=self._pick_memory_section,
        )
        return page

    def _on_settings_nav_clicked(self, index):
        """设置区左侧主菜单点击（2026-12-20）。

        ★已经停在目标设置页时**直接吞掉**这次重复点击：不 refresh、不重放滚动 / 进场动画、
          按钮也不闪（选中态一直由 `_sync_settings_nav` 写）。用户口径：「选中记忆管理后，
          若重复点击『记忆管理』仍会有响应……需要修复该问题」。
        """
        if self._right_stack.currentIndex() == index:
            self._sync_settings_nav(index)
            return
        self._show_settings_page(index)

    # ---- 记忆管理子菜单（左侧选中 / 右侧滚动分区，2026-12-20）----

    def _pick_memory_section(self, key):
        """左栏「记忆管理」子菜单被点击：在同一张记忆管理页里平滑滚到对应分区。"""
        idx = getattr(self, "_settings_index", {}).get("memory")
        panel = getattr(self, "_settings_panels", {}).get("memory")
        if idx is None or panel is None:
            return
        if self._right_stack.currentIndex() != idx:
            self._show_settings_page(idx)
        scroll = getattr(panel, "scroll_to_section", None)
        if callable(scroll):
            scroll(str(key), animate=True)
        self._on_memory_section_changed(str(key))

    def _on_memory_section_changed(self, key):
        """MemoryPanel 的选中分区变化（点击 / 滚动 / 进页复位）→ 同步左栏子菜单选中态。"""
        sub = getattr(self, "_memory_submenu", None)
        if sub is not None:
            sub.set_active(str(key))

    # ---- 左栏形态（角色区 / 管理导航 / 设置导航）----

    def _apply_left_bg(self, t):
        """底色插值：t=0 白底（角色区），t=1 浅蓝（管理 / 设置导航页）。自绘，不走 QSS。"""
        t = max(0.0, min(1.0, float(t)))
        self._left_bg_t = t
        r0, g0, b0 = self.LEFT_BG_ROLE
        r1, g1, b1 = self.LEFT_BG_SETTINGS
        r = int(r0 + (r1 - r0) * t)
        g = int(g0 + (g1 - g0) * t)
        b = int(b0 + (b1 - b0) * t)
        self._left_panel.set_bg((r, g, b))

    def _set_left_mode(self, mode, animate=True):
        """左栏三态切换：role（角色区）/ manage（管理导航）/ settings（设置导航）。

        底色只有「白 ↔ 浅蓝」两种：角色区白底，管理与设置都是浅蓝导航页；
        管理 ↔ 设置之间底色不变，只有内容做 20px 横向平移（`_switch_left_page`）。
        """
        if mode not in self.LEFT_MODES:
            raise ValueError(f"未知的左栏形态：{mode!r}")
        if self._left_mode == mode:
            return
        self._left_mode = mode
        # 清掉两个导航的选中态；随后由 _switch_right_panel 按目标页重新点亮。
        # （回角色区也要清 —— 否则下次进管理区之前，那个隐藏的按钮会一直是选中态。）
        for _page_index, btn in self._settings_nav_btns + self._manage_nav_btns:
            btn.setChecked(False)
        sub = getattr(self, "_memory_submenu", None)
        if sub is not None and mode != self.LEFT_MODE_SETTINGS:
            # 离开设置区：子菜单立即收回（切页重新进入时再按目标页展开 / 收起）。
            sub.set_expanded(False, animate=False)
            sub.set_active("")

        if mode != self.LEFT_MODE_ROLE:
            # 进导航页：角色切换态与悬浮按钮都先收起，避免残留在浅蓝底上；
            # 必须在动画开始前做完 —— 这些显隐会触发布局失效，动画中途发生就会抖一下。
            self._switching_role = False
            self._switch_combo.setVisible(False)
            self._action_widget.setVisible(False)
            self._action_effect.setOpacity(0.0)

        self._left_bg_anim.stop()
        if animate:
            self._left_bg_anim.setStartValue(self._left_bg_t)
            self._left_bg_anim.setEndValue(0.0 if mode == self.LEFT_MODE_ROLE else 1.0)
            self._left_bg_anim.start()
        else:
            self._apply_left_bg(0.0 if mode == self.LEFT_MODE_ROLE else 1.0)

        self._switch_left_page(self._left_pages[mode], animate=animate)

    def _switch_left_page(self, target, animate=True):
        """左栏页面切换：新页自左侧 -LEFT_SLIDE 平移到位（从左向右）。

        注意：这里只做 geometry 平移、不加 QGraphicsOpacityEffect ——
        左栏需要透出外层的底色，而 effect 会把页面先渲染进独立 pixmap，
        半透明期间会糊成一块白底盖住底色（右栏页面本身是白底，所以那边可以用淡入）。
        """
        stack = self._left_stack
        if stack.currentWidget() is target:
            return
        w = stack.width() or self.LEFT_WIDTH
        h = stack.height() or 400

        stack.setCurrentIndex(stack.indexOf(target))
        if not animate:
            stack.end_slide(target)
            return

        start = QRect(-self.LEFT_SLIDE, 0, w, h)
        end = QRect(0, 0, w, h)
        target.setGeometry(start)
        stack.begin_slide(target)

        pos_anim = QPropertyAnimation(target, b"geometry", stack)
        pos_anim.setDuration(320)
        pos_anim.setEasingCurve(QEasingCurve.OutCubic)
        pos_anim.setStartValue(start)
        pos_anim.setEndValue(end)
        pos_anim.finished.connect(lambda: stack.end_slide(target))
        pos_anim.start()
        self._left_slide_anims = [pos_anim]  # 保持引用防被 GC

    def _make_action_btn(self, icon_path, tip):
        return _ActionButton(icon_path, tip, self)
