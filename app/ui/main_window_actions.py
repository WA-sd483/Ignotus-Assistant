# -*- coding: utf-8 -*-
"""Verbatim MainWindowActionsMixin methods for MainWindow."""
from .theme import (COLOR_BLUE_DARK, COLOR_BLUE_LIGHT, COLOR_TEXT, COLOR_WHITE)

from .common import *

class MainWindowActionsMixin:

    def _show_actions(self):
        if self._switching_role or self._left_mode != self.LEFT_MODE_ROLE:
            return
        # 取消待执行的隐藏定时器，避免移入后被上一次移出的 timer 隐藏
        if getattr(self, "_action_hide_timer", None) is not None:
            self._action_hide_timer.stop()
        self._action_widget.setVisible(True)
        self._action_anim.stop()
        self._action_anim.setStartValue(self._action_effect.opacity())
        self._action_anim.setEndValue(1.0)
        self._action_anim.start()

    def _hide_actions(self):
        if getattr(self, "_menu_open", False):
            return  # 菜单弹出期间不隐藏按钮
        # 停止当前动画，从当前不透明度开始淡出
        self._action_anim.stop()
        self._action_anim.setStartValue(self._action_effect.opacity())
        self._action_anim.setEndValue(0.0)
        self._action_anim.start()
        # 动画结束后（0.2s）再隐藏，避免占用布局/拦截鼠标
        if getattr(self, "_action_hide_timer", None) is not None:
            self._action_hide_timer.stop()
        self._action_hide_timer = QTimer(self)
        self._action_hide_timer.setSingleShot(True)
        self._action_hide_timer.timeout.connect(lambda: self._action_widget.setVisible(False))
        self._action_hide_timer.start(200)

    def _on_avatar_clicked(self):
        # 点击头像 = 切换角色
        self._enter_switch_mode()

    def _build_pencil_menu(self):
        """构建铅笔按钮的菜单：只保留两个管理入口（设置从顶部「设置」进入）。"""
        menu = QMenu(self)
        # 禁用系统自带的 drop shadow，改用自定义较小阴影
        menu.setWindowFlag(Qt.NoDropShadowWindowHint, True)
        menu.setAttribute(Qt.WA_TranslucentBackground)
        shadow = QGraphicsDropShadowEffect(menu)
        shadow.setBlurRadius(8)
        shadow.setOffset(0, 2)
        shadow.setColor(QColor(0, 0, 0, 60))
        menu.setGraphicsEffect(shadow)
        menu.setStyleSheet(
            ('QMenu{background:' + COLOR_WHITE + '; border:1px solid ' + COLOR_BLUE_LIGHT + '; border-radius:8px; padding:4px;}QMenu::item{padding:8px 20px; border-radius:6px; color:' + COLOR_TEXT + ';}QMenu::item:selected{background:' + COLOR_BLUE_LIGHT + '; color:' + COLOR_BLUE_DARK + ';}')
        )
        menu.addAction("管理 API")
        menu.addAction("管理唤醒词")
        return menu

    def _show_pencil_menu(self):
        # 菜单弹出期间标记，阻止 leaveEvent 触发的淡出把按钮隐藏
        self._menu_open = True
        self._show_actions()  # 确保按钮显示
        menu = self._build_pencil_menu()
        act_api, act_wake = menu.actions()[:2]
        # 菜单从偏左侧弹出：x 对齐到左栏左边缘（距窗口左 8px），y 对齐铅笔按钮底部 + 3px 间距
        pos = self._pencil_btn.mapToGlobal(self._pencil_btn.rect().bottomLeft())
        pos.setX(self.mapToGlobal(QPoint(0, 0)).x() + 8)
        pos.setY(pos.y() + 3)
        chosen = menu.exec(pos)
        self._menu_open = False
        if chosen is act_api:
            self._show_api_panel()
        elif chosen is act_wake:
            self._show_wake_panel()

    def _enter_switch_mode(self):
        # ★v0.13.2：切角色**不再**自动收回打字输入 —— 输入模式只通过指令 / 按钮 / Esc 切换
        self._switching_role = True
        # 记录按钮那一行的 y 坐标（下拉框的目标位置，与按钮同排）
        self._action_row_y = self._action_widget.pos().y()
        # 1. 两个按钮原地淡出 0.2s，完成后隐藏
        self._action_anim.stop()
        self._action_anim.setStartValue(self._action_effect.opacity())
        self._action_anim.setEndValue(0.0)
        self._action_anim.start()
        QTimer.singleShot(200, lambda: self._action_widget.setVisible(False))
        # 2. 显示角色下拉框（初始透明，避免在原位置一闪而过）
        self._switch_combo.setVisible(True)
        self._switch_combo_effect.setOpacity(0.0)
        idx = self._switch_combo.findData(self._current_role_key)
        if idx >= 0:
            self._switch_combo.setCurrentIndex(idx)
        # 3. 下拉框自下而上 10px 上移到按钮那一行 + 淡入动画
        def animate_combo():
            target_x = self._switch_combo.pos().x()  # 保持居中 x
            target_y = self._action_row_y + 5  # 按钮那一行下方 5px
            self._switch_combo.move(target_x, target_y + 10)
            pos_anim = QPropertyAnimation(self._switch_combo, b"pos", self._switch_combo)
            pos_anim.setDuration(200)
            pos_anim.setEasingCurve(QEasingCurve.OutCubic)
            pos_anim.setStartValue(QPoint(target_x, target_y + 10))
            pos_anim.setEndValue(QPoint(target_x, target_y))
            op_anim = QPropertyAnimation(self._switch_combo_effect, b"opacity", self._switch_combo)
            op_anim.setDuration(200)
            op_anim.setEasingCurve(QEasingCurve.OutCubic)
            op_anim.setStartValue(0.0)
            op_anim.setEndValue(1.0)
            pos_anim.start()
            op_anim.start()
            self._combo_anims = [pos_anim, op_anim]  # 保持引用
        QTimer.singleShot(0, animate_combo)
        # 灰色默认头像
        self._set_avatar_default()
        # 右侧切换到空聊天界面（清空）。不再落「请选择要切换的角色」灰字。
        self._chat_view.clear()
        # 只显示下拉框，不自动弹出下拉列表（用户手动点击下拉框再选择）

    def _on_switch_combo_activated(self, idx):
        key = self._switch_combo.itemData(idx)
        # ★兜底（docs/02 §24）：**不可切换的角色（艾莲）即便被程序化选中也不切过去**。
        #   模型层已经把「点它」拦住了（`activated` 不为其发出），所以正常路径走不到这里；
        #   这道闸是**显式失败** —— 万一将来有人绕过模型直接发信号，也不会真的切过去。
        if key and not is_role_switchable(key):
            return
        if not key or key == self._current_role_key:
            self._confirm_switch(key or self._current_role_key)
            return
        self._confirm_switch(key)

    def _confirm_switch(self, new_key):
        self._switching_role = False
        self._switch_combo.setVisible(False)
        self.cfg["current_role"] = new_key
        save_config(self.cfg)
        self._set_role(new_key)
        # 加载历史（如果有）
        self._load_chat_history()
        # 不需要调 _role_change_cb 吗？main.py 里有 set_role_change_cb
        if self._role_change_cb:
            self._role_change_cb(new_key)

    def _set_avatar_default(self):
        self._avatar_btn.setIcon(QIcon(_circular_crop(QPixmap(_DEFAULT_AVATAR), 108)))

    def _set_avatar_role(self, role_key):
        self._avatar_btn.setIcon(QIcon(_circular_crop(_load_avatar(role_key), 108)))

    def _set_role(self, role_key):
        self._current_role_key = role_key
        role = self.cfg["roles"][role_key]
        self._name_label.setText(role["name"])
        self._set_avatar_role(role_key)

    def _build_right_panel(self):
        self._right_panel = QFrame()
        self._right_panel.setStyleSheet(('background:' + COLOR_WHITE + ';'))
        v = QVBoxLayout(self._right_panel)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self._right_stack = _SlideStack()
        v.addWidget(self._right_stack, 1)

        # 聊天面板
        self._chat_view = ChatView(self)
        self._right_stack.addWidget(self._chat_view)
        # 右下角输入条（语音 / 打字切换）：模式变化与提交都转给 main.py
        self._chat_input = self._chat_view.input_bar
        self._chat_input.on_mode_change = self._notify_input_mode
        self._chat_input.on_submit = self._submit_text_input

        # API 面板
        self._api_panel = ApiPanel(self.cfg, self)
        self._right_stack.addWidget(self._api_panel)

        # 唤醒词面板
        self._wake_panel = WakeWordPanel(self.cfg, self._current_role_key, self)
        self._right_stack.addWidget(self._wake_panel)

        # 设定卡面板（管理区第 3 页：跟随当前角色，与唤醒词页同一套做法）
        self._preset_panel = PresetPanel(self.cfg, self._current_role_key, self)
        self._right_stack.addWidget(self._preset_panel)

        # 设置类页面（顺序必须与 SETTINGS_ITEMS 一致，索引从 SETTINGS_BASE 起）
        builders = {
            "general": lambda: GeneralPanel(self.cfg, self),
            "permissions": lambda: PermPanel(self.cfg, self),
            "memory": lambda: MemoryPanel(self.cfg, self),
        }
        self._settings_index = {}
        self._settings_panels = {}
        for key, _name in self.SETTINGS_ITEMS:
            panel = builders[key]()
            self._settings_panels[key] = panel
            self._settings_index[key] = self._right_stack.addWidget(panel)
        self._perm_panel = self._settings_panels["permissions"]
        # 记忆管理页的分区选中变化（点击子菜单 / 滚动 / 进页复位）→ 左栏子菜单选中态
        # （2026-12-20）。信号在面板构造完才接，进页时的首次同步由 `_after_scroll_to_top`
        # 强制发一次，所以初始那一发丢掉也没关系。
        _memory_panel = self._settings_panels.get("memory")
        if _memory_panel is not None and hasattr(_memory_panel, "sectionChanged"):
            _memory_panel.sectionChanged.connect(self._on_memory_section_changed)

        # 给所有页面加透明度效果（用于切换时的淡出/淡入），并记录各自位置
        self._panel_effects = {}
        self._panel_positions = {}
        for i in range(self._right_stack.count()):
            w = self._right_stack.widget(i)
            eff = QGraphicsOpacityEffect(w)
            eff.setOpacity(1.0)
            eff.setEnabled(False)  # 不透明时禁用，避免与子控件 effect 嵌套冲突
            w.setGraphicsEffect(eff)
            self._panel_effects[w] = eff
            self._panel_positions[w] = i

        return self._right_panel

    def _refresh_settings_panel(self, index, reset_groups=False):
        """设置页显示前刷新数据（各面板刷新方法名不一致，统一在这里适配）。

        `reset_groups=True` 时先让面板把折叠分组复位（页面切换进入时用），
        然后再刷新内容，使重建出来的分组就是收起态。
        """
        panel = self._right_stack.widget(index)
        if reset_groups:
            reset = getattr(panel, "reset_groups", None)
            if callable(reset):
                reset()
        for name in ("refresh", "_rebuild"):
            fn = getattr(panel, name, None)
            if callable(fn):
                # 2026-12-20：带 `refresh_if_stale()` 的面板（记忆管理）数据没变时跳过重建，
                # 否则每次点记忆管理都要销毁 / 新建 500+ 控件（实测同步卡 ~100ms）。
                fresh = getattr(panel, "refresh_if_stale", None) if name == "refresh" else None
                if callable(fresh):
                    fresh()
                else:
                    fn()
                break
        # 重新进入设置页时回到顶端（不保留上次的下拉位置）
        _scroll_to_top(panel)
        # 面板可选的「复位到顶之后」钩子：记忆管理页用它把左栏子菜单也复位到「记忆」。
        after_top = getattr(panel, "_after_scroll_to_top", None)
        if callable(after_top):
            after_top()

    def _switch_right_panel(self, index, animate=True):
        # ★v0.13.2：切到设置 / 管理页**不再**自动收回打字输入（输入模式保持不变）
        # 左栏形态**只在这里**跟随右栏目标页：设置页 → 设置导航；管理页 → 管理导航；其余 → 角色区
        self._set_left_mode(self._left_mode_for(index), animate=animate)
        if self._is_settings_page(index):
            # 记住停留页 + 同步左栏选中态（_set_left_mode 进导航页时会先清空选中）
            self._settings_page = index
            self._sync_settings_nav(index)
        elif self._is_manage_page(index):
            # 同步左栏管理导航的选中态（同上，先被 _set_left_mode 清空）
            self._sync_manage_nav(index)
        if self._right_stack.currentIndex() == index:
            self._update_nav_state(index, animate=animate)
            return
        # 同步顶部导航栏选中态（聊天=0；管理=1/2；设置=3 起）
        self._update_nav_state(index, animate=animate)
        target = self._right_stack.widget(index)
        if not animate:
            self._right_stack.setCurrentIndex(index)
            self._notify_page_change()
            return
        cur = self._right_stack.currentWidget()
        w = self._right_stack.width()
        h = self._right_stack.height()
        # 右栏内容一律「自上而下平移」入场：起点在终点上方 RIGHT_SLIDE 像素处
        start_geo = QRect(0, -self.RIGHT_SLIDE, w, h)

        # 1. 当前界面原地淡出（0.2s）
        cur_eff = self._panel_effects[cur]
        cur_eff.setEnabled(True)  # 动画期间启用 effect
        cur_op = QPropertyAnimation(cur_eff, b"opacity", cur)
        cur_op.setDuration(200)
        cur_op.setStartValue(cur_eff.opacity())
        cur_op.setEndValue(0.0)

        # 2. 先切换到目标界面，再立即移到滑动起点（避免先在终点闪现）
        self._right_stack.setCurrentIndex(index)
        self._notify_page_change()
        target_eff = self._panel_effects[target]
        target_eff.setOpacity(1.0)
        target.setGeometry(start_geo)
        self._right_stack.begin_slide(target)  # 动画期间锁住，防布局/尺寸事件抢位
        pos_anim = QPropertyAnimation(target, b"geometry", self._right_stack)
        pos_anim.setDuration(400)
        pos_anim.setEasingCurve(QEasingCurve.OutCubic)
        pos_anim.setStartValue(start_geo)
        pos_anim.setEndValue(QRect(0, 0, w, h))
        pos_anim.finished.connect(lambda: self._right_stack.end_slide(target))

        cur_op.start()
        pos_anim.start()
        self._current_anims = [cur_op, pos_anim]  # 保持引用防被 GC

        # 动画结束后恢复旧界面透明度并禁用 effect，便于下次切换
        def cleanup():
            cur_eff.setOpacity(1.0)
            cur_eff.setEnabled(False)
        cur_op.finished.connect(cleanup)

    def _show_api_panel(self):
        self._api_panel.refresh()
        self._switch_right_panel(self.PAGE_API)

    def _show_wake_panel(self):
        self._wake_panel.set_role(self._current_role_key)
        self._switch_right_panel(self.PAGE_WAKE)

    def _show_preset_panel(self):
        """切到设定卡页 —— 每次进入都按**当前角色**重新渲染（预设是跟随角色的）。"""
        self._preset_panel.set_role(self._current_role_key)
        self._switch_right_panel(self.PAGE_PRESET)

    def _show_chat_panel(self):
        self._switch_right_panel(self.PAGE_CHAT)

    def _apply_style(self):
        self.setStyleSheet(
            ('QWidget { background:' + COLOR_WHITE + '; color:' + COLOR_TEXT + '; font-size:13px; }')
        )

    def _apply_rounded_corners(self):
        """给窗口设置连续曲率遮罩（无边框窗口默认是方角）。"""
        path = continuous_rect_path(QRectF(self.rect()), 16.0)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_rounded_corners()
        # ★浮层不归布局管 ⇒ 窗口一变宽就得自己重新摆位、再按新宽度重算省略
        #   （2026-10-02；少了这两句，改窗口大小后提示区会停在旧宽度上）
        self._position_notice_area()
        self._apply_notice_elide()

    # ---- 对外接口（main.py 依赖）----
    def set_status(self, state: State):
        # 实时视觉运行中：状态栏固定显示「实时视觉 · 运行中」（视觉方案 §5.7）；
        # 停止后 `set_vision_live_status(False)` 再按当前 State 恢复。
        if getattr(self, "_vision_live_running", False):
            self._status_label.setText("实时视觉 · 运行中")
        else:
            self._status_label.setText(STATUS_TEXT.get(state, state.value))

    def set_vision_live_status(self, on: bool):
        """实时视觉运行状态（2026-12-17，§5.7）：状态栏「实时视觉 · 运行中」的开关。"""
        self._vision_live_running = bool(on)
        if self._vision_live_running:
            self._status_label.setText("实时视觉 · 运行中")

    # ---- 危险操作倒计时弹窗（屏幕正中央，2026-09-18）----

    def show_danger_countdown(self, label: str, remaining) -> None:
        """把「{操作}倒计时」摆到**屏幕正中央**（第一次调用建窗 + 落位，之后每秒只改数字）。

        **已经显示时直接返回**：不重建、不重放入场动画、连位置都不动 —— 数字每秒跳一下已经够醒目，
        窗口再弹一下会让人以为「又出事了」。红色取消态例外：新排程进来要把它复位回蓝态。
        """
        dlg = getattr(self, "_danger_dlg", None)
        if dlg is None:
            dlg = DangerCountdownDialog()
            dlg.set_callbacks(getattr(self, "_danger_run_cb", None),
                              getattr(self, "_danger_cancel_cb", None))
            self._danger_dlg = dlg
        if dlg.cancelled:
            dlg.reset_cancelled()      # 上一个操作刚被取消、红色还没散：新排程把它接回蓝态
        dlg.set_countdown(label, remaining)
        if dlg.isVisible():
            return
        scr = QGuiApplication.primaryScreen()
        geo = scr.availableGeometry() if scr is not None else QRect(0, 0, 0, 0)
        # **在 show() 之前搬**：move() 会给窗口打上 WA_Moved，Qt 才不会在 show() 时又按父窗摆回中间
        # 用「(可用区 − 卡片) // 2」这条标准居中算式：拿 center() 减半个宽（`// 2`）在宽高为偶数时
        # 会整体偏 1px（`QRect.center()` 用的是 `(w−1)//2`），几何中心对不上。
        # **按卡片高算**：卡片本体在窗口顶部，多出来的 15px 全在下方（弹出位移用）——
        # 按窗口高的一半摆会让卡片整体偏上 7.5px。
        dlg.move(geo.x() + (geo.width() - DLG_CARD_W) // 2,
                 geo.y() + (geo.height() - DLG_CARD_H) // 2)
        dlg.show()
        dlg.start_show_anim()          # 淡入 0.5s：50%→100% + 自下而上 15px

    def cancel_danger_countdown(self) -> None:
        """「取消」：把倒计时弹窗转成**红色取消态**（保持 1.5s 再自己淡出）。

        **幂等**：没弹窗 / 已经取消过都直接返回。取消态期间 `hide_danger_countdown()` 是空操作
        （否则下一秒 `_tick_danger` 的「队列空了」会把红色态当场抹掉）。
        """
        dlg = getattr(self, "_danger_dlg", None)
        if dlg is None or not dlg.isVisible() or dlg.cancelled:
            return
        dlg.show_cancelled()

    def hide_danger_countdown(self) -> None:
        """收起倒计时弹窗（到点执行 / 队列被清空 / 被新排程顶掉：三种收尾都走它）。

        取消态**不收**（交给它自己的 1.5s 计时），淡出中也不重放。
        """
        dlg = getattr(self, "_danger_dlg", None)
        if dlg is None or not dlg.isVisible():
            return
        if dlg.cancelled or dlg.is_fading_out():
            return
        dlg.hide_with_fade()

    def set_danger_callbacks(self, run_cb, cancel_cb) -> None:
        """把倒计时弹窗的两个按钮接到 `main.py`（点击 → 立刻执行 / 取消）。"""
        self._danger_run_cb = run_cb
        self._danger_cancel_cb = cancel_cb
        dlg = getattr(self, "_danger_dlg", None)
        if dlg is not None:
            dlg.set_callbacks(run_cb, cancel_cb)

    def set_notice(self, text: str):
        """左栏倒计时提示（危险操作排程中显示剩余秒数，传空串隐藏）。"""
        text = (text or "").strip()
        self._notice_label.setText(text)
        self._notice_label.setVisible(bool(text))

    def _general_setting_row(self, attr: str):
        """取「通用设置」页里的某一行（面板 / 行还没建好 ⇒ `None`）。

        所有 `sync_*` 都走它 —— 口径统一为「**只同步这一行、不整页重建**」：重建会打断
        正在进行的动画，也可能销毁别处正在用的控件（与设置页里点滑块的处理一致）。
        """
        panel = self._settings_panels.get("general")
        if panel is None:
            return None
        return getattr(panel, attr, None)

    def sync_setting(self, key: str, value) -> None:
        """按 `settings_registry` 的主键同步通用设置里的**那一行**。

        语音、右键菜单、设置页自身都可能改同一个值；这里不区分入口，也不整页重建，
        只按行的**类型**调用它已有的同步接口。新增普通设置只要在
        `settings_registry.py` 与 `GeneralPanel` 里使用同一个 `setting_key`，这条同步自动生效。
        """
        panel = self._settings_panels.get("general")
        if panel is None or not hasattr(panel, "setting_row"):
            return
        row = panel.setting_row(key)
        if row is None:
            return
        if isinstance(row, _SettingToggleRow):
            row.set_enabled(bool(value), animate=True)
        elif isinstance(row, _SettingChoiceRow):
            row.set_current(value, animate=True)
        elif isinstance(row, _SettingVolumeRow):
            row.set_value(float(value), notify=False)
        elif isinstance(row, _SettingSideRow):
            row.set_value(value, animate=True)
        elif hasattr(row, "set_value"):
            row.set_value(value)

    def sync_mute_mode(self, on: bool) -> None:
        """语音开关切了静音模式后，把通用设置里那一行的**滑块**同步过来。

        **只同步这一行、不整页重建** —— 与设置页里点滑块的处理一致（重建会打断
        正在进行的动画，也可能销毁别处正在用的控件）。面板若还没建好就跳过。
        """
        self.sync_setting("mute_mode", bool(on))

    def append_log(self, text: str):
        """兼容旧接口：聊天区系统灰字已全部下线（2026-12-04），这里只吞掉文本。"""

    def add_assistant_message(self, role_key: str, name: str, text: str):
        """AI 回复气泡（角色头像 + 气泡，靠左）。**整条**一次性给出，并落进聊天记录。"""
        self._chat_view.begin_reply_group(
            role_key, name, text, ink=self._live_ink_enabled())
        self._save_chat_message(role_key, "assistant", text)

    # ---- 回复气泡：**一次性**出现（文字与声音同刻）----
    # ★★2026-10-08（第十七批 `rev61`）起这条不变式**改了**（方案 §13.4 点名作废并改写）：
    #   「分段回复」开着且这一轮触发了分次时，一条回复会有 **N 个气泡**，按节奏陆续出现
    #   （见 `main.py` 的分次调度）；**聊天记录里仍然只存一条**（`finish_assistant_message`
    #   收的是完整原文），切页重建时由 `display_segments` 拆回同样的 N 条。
    #   开关关着时与改动前**逐位一致**（一次建一条、一次写完整文字）。
    def display_segments(self, text: str):
        """这条回复在界面上要显示成几条（**与历史重建共用同一个纯函数**）。"""
        return display_segments(self.cfg, text)

    def _live_ink_enabled(self) -> bool:
        """实时回复是否播逐字水墨：聊天区确实可见，且用户没翻离最新消息。"""
        return self.is_chat_visible() and self._chat_view.follows_latest

    def begin_assistant_message(self, role_key: str, name: str, text: str):
        """建出这条回复的**组**（第 1 段恒带头像）。分次时后面几段用 `add_assistant_segment`。"""
        self._chat_view.begin_reply_group(
            role_key, name, text, ink=self._live_ink_enabled())

    def add_assistant_segment(self, role_key: str, name: str, text: str):
        """分次输出：再冒一个同属这一轮的气泡（**只画，不落历史** —— 历史只存一条）。

        ★头像与行间距的口径落在 `ChatView.add_segment` / `split_reply.segment_avatar`
        （第 1 段与短句带头像、其余段等宽占位对齐、组内 6px）—— 这里只负责转交。
        """
        if (text or "").strip():
            self._chat_view.add_segment(
                role_key, name, text, ink=self._live_ink_enabled())

    def finish_assistant_message(self, role_key: str, text: str):
        """回复结束：把最终中文落进聊天记录。"""
        if (text or "").strip():
            self._save_chat_message(role_key, "assistant", text)

    def add_user_message(self, text: str):
        """用户消息气泡（无头像，靠右）。"""
        # 实时视觉的「互动」计数：说话 / 在聊天区输入都会走到这条（2026-12-17）。
        cb = getattr(self, "_user_interaction_cb", None)
        if cb is not None:
            cb()
        self._chat_view.add_bubble("user", "你", text)
        self._save_chat_message(self._current_role_key, "user", text)

    def add_vision_notice(self, text: str):
        """视觉留痕（2026-12-17，第三版视觉方案 §6 / §8）：居中的灰字系统消息。

        ★为什么另开一个方法、不直接把 `add_system_message` 改回可显示：
          2026-12-04 用户口径是「普通系统灰字全部下线」，`smoke_pipeline` 有断言盯着
          `add_system_message` 的兼容空实现。视觉方案（更新的口径）要求每次发送屏幕画面
          都在聊天区写明接收方 / 帧数，所以只给视觉这一类消息开专用入口，其它系统灰字
          仍然不显示。
        """
        text = str(text or "").strip()
        if not text:
            return
        self._chat_view.add_system(text)
        self._save_chat_message(self._current_role_key, "vision", text)

    def add_hands_notice(self, text: str):
        """手部操作留痕（2026-12-18）：居中的灰字系统消息（与 `add_vision_notice` 同一套）。

        只给「手」这一类消息开这个专用入口 —— 普通系统灰字仍然下线（见 `add_system_message`）。
        """
        text = str(text or "").strip()
        if not text:
            return
        self._chat_view.add_system(text)
        self._save_chat_message(self._current_role_key, "hands", text)

    def add_system_message(self, text: str):
        """兼容旧调用点：普通系统灰字不再显示、也不写聊天记录（2026-12-04）。

        开关反馈、语音/API 错误、危险操作结果、唤醒提示等一律不占聊天区；
        桌宠贴图上方的状态提示走 `pet.set_state_toast` / `flash_toast`，不受影响。
        启动时就绪信息改走 `add_startup_status`。
        """

    def add_startup_status(self, text: str):
        """启动状态灰字：只接受 `STARTUP_STATUS_TEXTS` 里的两条，并写入聊天记录。

        这样「关着窗口时初始化完成」也能在下次打开聊天页时看到，但不会把其他
        系统反馈重新带回界面。
        """
        text = str(text or "").strip()
        if text not in STARTUP_STATUS_TEXTS:
            return
        hist = self._chat_history.get(self._current_role_key, [])
        if any(m.get("role") == "system" and m.get("text") == text for m in hist):
            return
        self._chat_view.add_system(text)
        self._save_chat_message(self._current_role_key, "system", text)

    def show_thinking(self, name: str):
        """AI 思考期间显示「头像 + 灰色气泡『xxx 正在思考...』」提示。"""
        self._chat_view.show_thinking(name, role_key=self._current_role_key)

    def hide_thinking(self):
        """移除「正在思考...」提示。"""
        self._chat_view.hide_thinking()

    def set_role_change_cb(self, cb):
        self._role_change_cb = cb

    def set_hide_to_tray(self, cb):
        self._hide_to_tray = cb

    def set_quit_app(self, cb):
        """设置「完全退出软件」的回调（通用设置里选「关闭软件」时用）。"""
        self._quit_app = cb

    def set_reset_pet_pos(self, cb):
        """设置「把桌宠放回默认位置」的动作（通用设置里的「重置角色位置」）。

        桌宠不归主窗口管（它是独立顶层窗），所以这里只存一个动作；
        真正的落位由 main.py 注入（`pet_default_pos` 与启动落位同一处计算）。
        """
        self._reset_pet_pos_cb = cb

    def reset_pet_pos(self) -> bool:
        """跑一次「重置角色位置」。返回是否真的落位了（main.py 还没接上时 False）。"""
        if self._reset_pet_pos_cb is None:
            return False
        self._reset_pet_pos_cb()
        return True

    def set_mute_mode_cb(self, cb):
        """设置「静音模式被切换」的通知（通用设置里的静音滑块）。

        与 `set_reset_pet_pos` 同一个写法：桌宠不归主窗口管，这里只存一个动作，
        真正的「弹一下状态提示气泡」由 main.py 注入。**注意**：设置页自己已经落过
        cfg、也提示过用户了，这里注册的回调只该弹桌宠提示，别重复写盘 / 发消息。
        """
        self._on_mute_mode = cb

    def notify_mute_mode(self, on: bool) -> None:
        """跑一次「静音模式被切换」的通知（main.py 还没接上时什么也不做）。"""
        if self._on_mute_mode is not None:
            self._on_mute_mode(bool(on))

    def set_patpat_mode_cb(self, cb):
        """设置「patpat 模式被切换」的通知（通用设置里那个滑块）。

        写法与 `set_mute_mode_cb` 一样，但**职责不同**：静音模式的状态在配置里，设置页落完就完了；
        patpat 模式的状态**在桌宠那边**（点击行为归它管），所以这里注册的回调要去 `pet.set_patpat()`
        —— 桌宠那边切完会从它自己的切换回调里弹提示、并回同步这一行。
        """
        self._on_patpat_mode = cb

    def notify_patpat_mode(self, on: bool) -> None:
        """跑一次「patpat 模式被切换」的通知（main.py 还没接上时什么也不做）。"""
        if self._on_patpat_mode is not None:
            self._on_patpat_mode(bool(on))

    # ---- 聊天输入区：语音 / 打字切换（2026-12-28，v0.13.0）----

    def set_input_mode_cb(self, cb):
        """「聊天输入区切到打字 / 切回语音」的通知（main.py 注入，用来停用 / 恢复语音输入）。"""
        self._on_input_mode = cb

    def set_text_submit_cb(self, cb):
        """打字输入提交（回车 / 点发送键）的处理函数（main.py 注入；返回 False ⇒ 界面弹「回复中」）。"""
        self._on_text_submit = cb

    def _notify_input_mode(self, is_text: bool) -> None:
        if self._on_input_mode is not None:
            self._on_input_mode(bool(is_text))

    def _submit_text_input(self, text: str) -> bool:
        """打字提交：main.py 未注入时直接当成功（纯界面场景不弹「回复中」）。"""
        if self._on_text_submit is None:
            return True
        return bool(self._on_text_submit(text))

    def set_chat_input_mode(self, is_text: bool, *, notify: bool = False) -> None:
        """把聊天输入区切到指定输入模式（启动按默认模式初始化 / 指令切换当前模式用）。

        ★v0.13.4：设置页「默认输入模式」只作用于下次打开软件，不再调这里立刻切当前模式；
        指令 / 启动初始化仍走这里。`notify=False`（默认）不回调 `on_mode_change` —— 调用方
        自己知道是谁切的（启动初始化 / 指令），主流程状态由 main.py 自己同步，避免绕一圈。
        """
        bar = getattr(self, "_chat_input", None)
        if bar is not None:
            bar.set_text_mode(bool(is_text), notify=bool(notify))
