# -*- coding: utf-8 -*-
"""Verbatim MainWindowCoreMixin methods for MainWindow."""
from .theme import (COLOR_BLUE_LIGHT, COLOR_INPUT_BG, COLOR_TEXT_MUTED, COLOR_TEXT_SUBTLE)

from .common import *

class MainWindowCoreMixin:

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self._hide_to_tray = None
        self._role_change_cb = None
        self._quit_app = None
        self._reset_pet_pos_cb = None     # 「通用设置 → 重置角色位置」的动作（main.py 注入）
        self._on_mute_mode = None         # 「通用设置 → 静音模式」切换后的通知（main.py 注入，只弹提示）
        self._on_patpat_mode = None       # 「通用设置 → patpat模式」切换后的通知（main.py 注入）
        self._on_pet_lock = None          # 「通用设置 → 桌宠固定」切换后的通知（main.py 注入）
        self._on_volume = None            # 「通用设置 → 音量」改动后的通知（main.py 注入）
        self._on_pet_side = None          # 「通用设置 → 角色默认位置」切换后的通知（main.py 注入）
        # 聊天输入区（2026-12-28，v0.13.0）：语音 / 打字切换通知 + 打字提交（main.py 注入）
        self._on_input_mode = None
        self._on_text_submit = None
        # 视觉（2026-12-17，第三版视觉方案）：设置页改完视觉开关 / 节奏后的通知（main.py 注入）
        self._on_vision_enabled = None
        self._on_vision_live = None
        self._on_vision_rate = None
        self._vision_live_running = False   # 实时视觉运行中 ⇒ 状态栏显示「实时视觉 · 运行中」
        self._user_interaction_cb = None  # 「用户有互动」回调（实时视觉自动停止用）
        self._page_change_cb = None        # 右栏换页后的通知（main.py 用它重判桌宠气泡）
        # ★提示区（2026-10-02 改口径）：`_health_facts_fn` 由 main.py 注入（只有它知道
        #   「麦克风 / 语音识别就绪没」）；未注入时退回 `health.collect_facts`（只探模型）。
        #   ★`_health_facts` 是**缓存**：翻页时用 `refresh_health(recompute_facts=False)`
        #     复用上一次的结果 —— 免得每次切页都去 stat 一遍几百 MB 的模型目录。
        #   ★★哪两行、什么时候出现，全由 `health` 说了算（`whitelist_notice` / `voice_notice`）；
        #     MainWindow 只负责**摆**和**记住"这一轮已经关掉了"**。
        self._health_facts_fn = None
        self._health_facts = {}
        self._perm_dismissed = False       # 白名单那条被 ✕ 关掉了（本次运行内不再自动冒出来）
        self._voice_dismissed = False      # 语音那条被 ✕ 关掉 / 倒计时走完了（启动只显示一次）
        self._voice_left = 0
        # ★"哪几行正在显示"必须**自己记**，不能用 `isVisible()` 反推：整块提示区一隐藏，
        #   子控件的 `isVisible()` 就恒为 False（Qt 语义是"实际可见"）⇒ 永远算成 0 行、
        #   提示区再也露不出来，而且**不报错**（本项目最怕的那一类）。
        self._notice_on = {}
        # ★提示区**上一次占过**的那条（主窗口坐标系）：重画时得「旧 ∪ 新」一起标脏，
        #   否则关掉一条提示后那块腾出来的像素没人重画（2026-10-07 用户点二）——
        #   见 `_mark_notice_band_dirty`。
        self._notice_rect = None
        self._quitting = False          # 正在退出：closeEvent 一律放行（见 closeEvent 注释）
        self._left_mode = self.LEFT_MODE_ROLE   # 左栏形态：role / manage / settings
        self._settings_page = self.SETTINGS_BASE   # 上次停留的设置页（右栏页索引）
        self._left_bg_t = 0.0            # 底色插值：0=白，1=深蓝
        self._current_role_key = cfg.get("current_role", "alice")
        self._switching_role = False
        self._chat_history = {}  # {role_key: [(role, text)]} role: "user"|"assistant"|"system"
        # 历史上限
        self._chat_max = 200
        self.setWindowTitle("Ignotus Assistant")
        # 无系统标题栏（自定义）
        self.setWindowFlags(Qt.FramelessWindowHint)
        # ★★**主窗口不许用透明底**（`WA_TranslucentBackground`）—— 2026-10-07 用户报
        #   「点 ✕ / 倒计时结束后，提示那一行不消失」，终端同时吐
        #   `UpdateLayeredWindowIndirect failed for ptDst=…, size=…, dirty=(1278x180 -24, 30)（参数错误。）`：
        #   设了它，Windows 上这个窗口就是**分层窗口**（真机量到 `WS_EX_LAYERED`），Qt 每帧走
        #   `UpdateLayeredWindowIndirect`；而**提示区是整窗宽的浮层、还挂着
        #   `QGraphicsDropShadowEffect`**，阴影画在控件几何**之外**（左右各外扩 `blur=16` 逻辑 px，
        #   真机 150% 缩放下正好是报错里那个 24）⇒ 脏区域必然伸出窗口左右边界 ⇒ `prcDirty` 落在
        #   源位图之外 ⇒ ULW 直接失败（`ERROR_INVALID_PARAMETER`）⇒ **这一帧一个像素都不重画**
        #   （界面上什么都不说，只在终端留一句 Qt 警告）⇒ 屏幕上留着上一帧：正是「关不掉 / 剩半条」。
        #   ★去掉它**外观零变化**：圆角一直由 `_apply_rounded_corners()` 的 `setMask()`
        #     （`SetWindowRgn`）在管（真机四角是**硬裁**的锯齿边，不是分层窗口的平滑 AA），
        #     窗口内容本来也不透明（`_apply_style` 的白底 + 各面板自己铺满）。
        #   ⚠️**别再加回来**：只要它回来，任何"脏区域越出窗口"的时刻（提示区一动就是）都会
        #     **整帧不更新**。★弹窗 / 桌宠那几类**要**透明底（卡片圆角靠 alpha，且它们的卡片是
        #     **内缩**的、阴影不越界，见 design.md §4.5）—— 主窗口是全项目**唯一**
        #     「整窗宽浮层 + 阴影」的窗口。
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.resize(820, 540)
        self._build()
        self._apply_style()
        self._load_chat_history()  # 加载内存中的聊天记录
        self._set_role(self._current_role_key)
        self._switch_right_panel(0, animate=False)  # 默认聊天面板
        self._apply_rounded_corners()

    @property
    def _settings_mode(self) -> bool:
        """是否处于设置区左栏形态 —— **只读**，真值是 `_left_mode`。

        只为兼容既有读取点（tests/boot_probe.py、tools/render_shots.py、冒烟测试）而保留；
        没有 setter，往它赋值会立刻 AttributeError，以防左栏形态出现第二个真值。
        """
        return self._left_mode == self.LEFT_MODE_SETTINGS

    # ---- 构建 ----
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._titlebar = self._build_titlebar()      # ★存下来：浮层要知道自己该从哪一行开始摆
        root.addWidget(self._titlebar)
        # ★★提示区**不进布局**（2026-10-02 用户点：关掉提示时下方界面会整体上移，很难看）：
        #   它是主窗口的**浮层子控件**，由 `_position_notice_area()` 摆到标题栏正下方。
        #   不进布局 ⇒ 它的显隐**完全不参与布局计算** ⇒ 关掉它时底下那半屏一个像素都不动。
        #   ⚠️它建得比正文早（同一个 `_build` 里），所以显示时必须 `raise_()`，
        #     否则会被后建的正文盖住（**不报错，就是看不见**）。
        self._build_notice_area()
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_left_panel(), 0)
        body.addWidget(self._build_divider(), 0)
        body.addWidget(self._build_right_panel(), 1)
        root.addLayout(body, 1)

    def _build_notice_area(self):
        """标题栏正下方的**提示区**（**浮层**）：最多两行，由 `health` 决定摆哪几行。

        - 浅蓝底 `#F6FAFF` + 1px 下边框 `#E6F1FB`（= design.md §1 的输入框底色与弹窗边框，
          不新增颜色）；每行高 30px。
        - ★★**它不在任何布局里**（2026-10-02 用户点）：`parent = 主窗口`，位置由
          `_position_notice_area()` 算、`raise_()` 置顶 ⇒ 关掉它时下方界面**一点不上移**。
          之前它是 `root.addWidget(...)` 摆进去的，占着 30px 的布局高度 ⇒ 一关就整屏上跳。
        - 第 ① 行 = **白名单为空**（`health.whitelist_notice`）：每次启动都显示，
          右侧只有 ✕、**没有倒计时**，点掉才消失。
        - 第 ② 行 = **语音那条**（`health.voice_notice`）：只有启动时说一次，
          右侧是「5s 倒计时 + ✕」，倒计时走完或点 ✕ 都消失。
        - ★★**文案 / 顺序 / 存活时间都不由这里决定** —— `health` 说了算，
          它与「一键自检」「使用引导」用的是**同一份判据**（见 app/health.py 抬头）。
        - ★两行都没有时**整块收起来**（高度 0）：改口径前那条是「常显一切就绪」的绿字，
          用户 2026-10-02 明确不要了 —— 没事就别占一行屏幕。
        """
        # ★parent = 主窗口，但**不进布局**（浮层，见方法抬头）
        area = QFrame(self)
        area.setObjectName("noticeArea")
        area.setStyleSheet(
            ('QFrame#noticeArea{background:' + COLOR_INPUT_BG + '; border:none; border-bottom:1px solid ' + COLOR_BLUE_LIGHT + ';}')
        )
        shadow = QGraphicsDropShadowEffect(area)
        shadow.setBlurRadius(self.NOTICE_SHADOW_BLUR)
        shadow.setOffset(0, self.NOTICE_SHADOW_DY)
        shadow.setColor(QColor(*self.NOTICE_SHADOW_RGBA))
        area.setGraphicsEffect(shadow)
        v = QVBoxLayout(area)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # ★白名单那行在**上**、语音那行在**下**（用户口径「三条语音文案显示在白名单文案之下」）
        self._perm_row = self._make_notice_row(with_countdown=False)
        self._perm_row[4].clicked.connect(self._dismiss_perm_notice)
        v.addWidget(self._perm_row[0])
        self._voice_row = self._make_notice_row(with_countdown=True)
        self._voice_row[4].clicked.connect(self._dismiss_voice_notice)
        v.addWidget(self._voice_row[0])

        self._voice_timer = QTimer(self)
        self._voice_timer.setInterval(1000)
        self._voice_timer.timeout.connect(self._tick_voice_notice)

        # ★两行**初始都藏起来**：QWidget 建出来默认就是"可见"，不关掉的话，整块提示区一露头
        #   就会多出一行空白（有圆点、有 ✕、没有字），而且它**不占 `_notice_on` 的计数**
        #   ⇒ 高度也是错的。这两句是"少一句就露馅"的那一类。
        self._perm_row[0].setVisible(False)
        self._voice_row[0].setVisible(False)

        self._notice_area = area
        area.setVisible(False)
        return area

    def _make_notice_row(self, *, with_countdown: bool):
        """造一行提示。返回 `(row, dot, label, countdown_label, close_btn)`。

        ★倒计时那一格**无条件建出来**（不要的那行留空字符串）—— 两行的控件布局逐字相同，
          只有"有没有字数"的区别；条件建控件会让两行的右边距在真机上对不齐。
        """
        row = QFrame()
        row.setStyleSheet("background:transparent; border:none;")
        row.setFixedHeight(self.NOTICE_ROW_H)
        h = QHBoxLayout(row)
        h.setContentsMargins(20, 0, 12, 0)
        h.setSpacing(8)

        dot = _status_dot(health.LEVEL_OK)
        h.addWidget(dot, 0, Qt.AlignVCenter)

        label = QLabel("")
        label.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; font-size:12px; background:transparent;'))
        # ★横向 `Ignored` + 自己按宽度省略（同 `_SettingRow` 的教训：不换行的 QLabel 的
        #   minimumSizeHint 等于整段文字宽度，会把这一行顶宽、把右边的 ✕ 挤出去）
        pol = label.sizePolicy()
        pol.setHorizontalPolicy(QSizePolicy.Ignored)
        label.setSizePolicy(pol)
        # ★★**不挂 `setToolTip`**（2026-10-07 用户点一：鼠标悬停在提示上会冒出一条**黑底**提示，
        #   要去掉）：本机原生 tooltip 会被渲染成黑条 —— 项目里早有自绘的 `_ToolTip` 兜这个，
        #   另见 `_ApiDialog` 抬头「这两个下拉一律不挂 setToolTip」那一句。
        #   ⇒ 省略用的**完整文案**不再借 tooltip 存，改放 `_full_text` 属性
        #     （与 `_SettingRow._title_text` 同一条路子，见 `_apply_notice_elide`）。
        label._full_text = ""
        h.addWidget(label, 1)

        count = QLabel("")
        count.setStyleSheet(('color:' + COLOR_TEXT_SUBTLE + '; font-size:12px; background:transparent;'))
        count.setVisible(False)
        h.addWidget(count, 0, Qt.AlignVCenter)

        close = QPushButton("✕")
        close.setCursor(Qt.PointingHandCursor)
        close.setFixedSize(self.NOTICE_MIN_W, self.NOTICE_MIN_W)
        # ★★同样**不挂 tooltip**（2026-10-07 用户点一：悬停在 ✕ 上是一条**纯黑**条）——
        #   「关掉这条提示」这层意思由 ✕ 本身 + `PointingHandCursor` 已经说清。
        # ★灰色字 + 悬停浅灰底：与两行的浅蓝底同族，不抢主蓝（"颜色注意适配"）。
        close.setStyleSheet(
            ('QPushButton{background:transparent; color:' + COLOR_TEXT_SUBTLE + '; border:none; font-size:12px; padding:0;}QPushButton:hover{background:' + COLOR_BLUE_LIGHT + '; color:' + COLOR_TEXT_MUTED + '; border-radius:4px;}')
        )
        h.addWidget(close, 0, Qt.AlignVCenter)
        return row, dot, label, count, close

    def _set_notice(self, row_tuple, notice):
        """把一条 `health.Notice` 灌进某一行的控件（并染上它那一档语义色）。"""
        row, dot, label, _count, _close = row_tuple
        color = _HL_COLORS.get(notice.level, COLOR_TEXT_MUTED)
        dot.setStyleSheet("background:%s; border-radius:4px;" % color)
        label.setText(notice.text)
        label.setStyleSheet("color:%s; font-size:12px; background:transparent;" % color)
        # ★完整文案存**属性**（不再是 tooltip —— 悬停会冒黑条，见 `_make_notice_row`）：
        #   省略 / 还原全靠它（`_apply_notice_elide`），宽度变回去时不会「越省略越短」。
        label._full_text = notice.text
        row.setVisible(True)
        # ★★状态必须**自己记**，不能靠 `row.isVisible()`：整块提示区一旦隐藏，
        #   子控件的 `isVisible()` 就恒为 False（Qt 的语义是"实际可见"）⇒
        #   用它算"该显示几行"会永远算成 0 行，提示区**再也露不出来**（而且不报错）。
        self._notice_on[notice.key] = True

    def _mark_notice_band_dirty(self, rect):
        """把「提示区上一次占过的那条 ∪ 这一次要占的那条」在**父窗口**上标脏（★2026-10-07 用户点二）。

        **为什么非要自己标**：浮层**不进布局**、位置全由 `_position_notice_area()` 自己给。
        布局里的控件一动，Qt 会连它的**旧位置**一起重画；浮层没有那条路 ⇒ 只改几何 / 显隐时，
        那块**腾出来的像素**没人补，屏幕上就留着上一帧的残影 —— 用户报的正是
        「关掉一条提示后，该条所在行仍有部分没消失」（倒计时走完那条也一样）。

        ★外扩 `NOTICE_REPAINT_PAD`：阴影画在控件**几何之外**（blur + dy），不带它，
          提示区收起来之后底下会留着半截影子。
        ★在**父窗口**上标脏（不是 `area.update()`）：得连它下面的正文一起重画 ——
          只重画浮层自己，抹不掉它**曾经占过**的位置。
        """
        prev = getattr(self, "_notice_rect", None)
        band = rect if prev is None else rect.united(prev)
        pad = self.NOTICE_REPAINT_PAD
        band = band.adjusted(-pad, -pad, pad, pad + self.NOTICE_SHADOW_DY)
        self._notice_rect = rect            # ★先记下"这一次占的"，下次才算得出「旧 ∪ 新」
        band = band.intersected(self.rect())
        if band.isEmpty():
            return
        self.update(band)

    def _position_notice_area(self, rows=None):
        """把浮层摆到「标题栏正下方、整窗宽」——★**它不在布局里，位置只能自己算**。

        - `rows` 不给就按 `_notice_on` 现数（`resizeEvent` 走这条路：只是窗口变宽了）。
        - 高度 = 行数 × 30；一行都没有时高度 0（配合 `setVisible(False)` 彻底不画）。
        - ★宽度取**窗口宽**而不是某个父控件的宽：它挂的就是主窗口。
        - ★`raise_()`：浮层必须在正文之上（见 `_build` 的注释）。
        """
        area = getattr(self, "_notice_area", None)
        if area is None:
            return
        if rows is None:
            rows = sum(1 for k in ("whitelist", "voice") if self._notice_on.get(k))
        bar = getattr(self, "_titlebar", None)
        top = bar.height() if (bar is not None and bar.height() > 0) else self.NOTICE_TOP_FALLBACK
        rect = QRect(0, top, self.width(), self.NOTICE_ROW_H * rows)
        area.setGeometry(rect)
        self._mark_notice_band_dirty(rect)     # ★旧 ∪ 新一起标脏（理由见该函数抬头）
        # ★立刻把内部布局跑一遍：不然紧接着的 `_apply_notice_elide()` 读到的还是
        #   **上一次**的行宽（省略号会按旧宽度算 ⇒ 单次 resize 后文案被截错，
        #   要等下一次 resize 才自己修好 —— 这类"慢一拍"最难查）。
        lay = area.layout()
        if lay is not None:
            lay.activate()

    def _apply_notice_layout(self):
        """按"现在有几行要显示"收放整块提示区（都没了就把高度收到 0）。

        ★高度先落到几何上、再 `setVisible`：反过来会在"高度还是旧值"的那一帧上闪一条空白。
        """
        shown = [r for key, r in (("whitelist", self._perm_row), ("voice", self._voice_row))
                 if self._notice_on.get(key)]
        area = getattr(self, "_notice_area", None)
        if area is None:
            return
        self._position_notice_area(len(shown))
        area.setVisible(bool(shown))
        if shown:
            area.raise_()       # ★浮层置顶（它建得比正文早，不 raise 会被正文盖住）
        self._apply_notice_elide()

    def _apply_notice_elide(self):
        """提示区文案按当前宽度做右侧省略（窄窗口下不许把 ✕ 挤出去）。

        ★**一律拿 `_full_text` 里的原文去省略**（`_set_notice` 会把完整文案同时写进这个属性；
          ★2026-10-07 起**不再用 tooltip 存原文** —— 悬停会冒黑条，见 `_make_notice_row`）：
          宽度变回去时能自动还原，不会「越省略越短」——与 `PresetPanel` 那处同一条教训。
        ★可见性判据同样用 `_notice_on`（理由见 `_set_notice`）。
        """
        for key, tup in (("whitelist", getattr(self, "_perm_row", None)),
                         ("voice", getattr(self, "_voice_row", None))):
            if not tup or not self._notice_on.get(key):
                continue
            lbl = tup[2]
            full = getattr(lbl, "_full_text", "")
            avail = lbl.width()
            if avail <= 0 or not full:
                continue
            elided = lbl.fontMetrics().elidedText(full, Qt.ElideRight, avail)
            if elided != lbl.text():
                lbl.setText(elided)

    def _dismiss_perm_notice(self):
        """白名单那条被 ✕ 关掉 ⇒ 本次运行不再显示（下次启动照旧会显示）。"""
        self._perm_dismissed = True
        self._notice_on.pop("whitelist", None)
        self._perm_row[0].setVisible(False)
        self._apply_notice_layout()

    def _dismiss_voice_notice(self):
        """语音那条被 ✕ 关掉 / 倒计时走完 ⇒ 收起来（**启动只显示一次**，不会自己回来）。"""
        self._voice_dismissed = True
        self._voice_timer.stop()
        self._notice_on.pop("voice", None)
        self._voice_row[0].setVisible(False)
        self._apply_notice_layout()

    def _tick_voice_notice(self):
        self._voice_left -= 1
        if self._voice_left <= 0:
            self._dismiss_voice_notice()
            return
        self._voice_row[3].setText("%ds" % self._voice_left)

    def show_startup_notices(self):
        """启动时调**一次**：摆好提示区（白名单按现状 + 语音那条起倒计时）。

        ★必须在 `main.py::_apply_model_gate()` **之后**调：那一步会在「没装模型」时
          就地把她切进静音模式 —— 先摆提示的话，会摆出一条与配置不符的话
          （说"静音模式已关闭"，可她其实已经被切进静音了）。
        ★★语音那条**全生命周期只摆这一次**（`_voice_dismissed` 一旦为真就不再回来）：
          用户口径是「提示仅在启动软件时显示一次」，refresh_health 那种高频回调
          绝不能让它重新冒出来。
        """
        facts = self._compute_health_facts()
        self._health_facts = facts
        self._refresh_perm_notice()
        if not self._voice_dismissed:
            notice = health.voice_notice(self.cfg, facts.get("tts_installed"))
            if notice is not None:
                self._set_notice(self._voice_row, notice)
                self._voice_left = max(1, int(notice.auto_ms) // 1000)
                self._voice_row[3].setVisible(True)
                self._voice_row[3].setText("%ds" % self._voice_left)
                self._voice_timer.start()
        self._apply_notice_layout()

    def _refresh_perm_notice(self):
        """白名单那一行：**按现状现算**（用户在权限页加完目录，切回来就该消失）。

        ★只有它跟着 `refresh_health` 走；语音那条不跟（见 `show_startup_notices`）。
        """
        if self._perm_dismissed:
            self._notice_on.pop("whitelist", None)
            self._perm_row[0].setVisible(False)
            return
        notice = health.whitelist_notice(self.cfg)
        if notice is None:
            # ★「条件不再成立」这条路也要把**计数**清掉，只 `setVisible(False)` 是不够的
            #   —— 计数留着，提示区就会为一行不显示的行留出 30px 空白。
            self._notice_on.pop("whitelist", None)
            self._perm_row[0].setVisible(False)
        else:
            self._set_notice(self._perm_row, notice)

    def set_health_facts_provider(self, fn):
        """注入「外部事实」的取值回调（main.py 用；返回 `{"tts_installed": bool|None,
        "asr_ok": bool|None}`）。不注入时退回 `health.collect_facts`（只探模型）。"""
        self._health_facts_fn = fn

    def _compute_health_facts(self) -> dict:
        if self._health_facts_fn is not None:
            try:
                return dict(self._health_facts_fn() or {})
            except Exception:  # noqa: BLE001  取事实失败不该把界面搞崩
                return {}
        return health.collect_facts(self.cfg)

    def refresh_health(self, recompute_facts: bool = True):
        """重算提示区（返回白名单那条 `Notice`，没有则 `None`）。

        - `recompute_facts=True`（默认）：**重新探一遍**外部事实（会 stat 模型目录）——
          启动、ASR 初始化完成、模型下载完成之后调它。
        - `recompute_facts=False`：**复用缓存的事实**，只重跑那几条纯判据（读 cfg）——
          翻页时调它，用来接住「用户刚在设置页填了 key / 加了目录 / 拨了静音」。

        ★**故意不缓存结论**：每次现算。缓存了就会出现「改了设置、提示区还写着旧的」。
        ★★**只碰白名单那一行**（+ 收放整块）：语音那条是「启动只显示一次」的，
          绝不能在这里复活 —— 详见 `show_startup_notices`。
        ★返回值仍保留（自检 / 测试要看「现在主提示是什么」），但**不再是**旧的 `Status`。
        """
        if recompute_facts:
            self._health_facts = self._compute_health_facts()
        self._refresh_perm_notice()
        self._apply_notice_layout()
        return health.whitelist_notice(self.cfg)

    def open_health_target(self, page):
        """跳到某个问题所在的页（`page` 是 `health.PAGE_*` 字符串）。

        ★走 `_show_manage_page` / `_show_settings_page` —— 与「点左栏导航」完全同一条路，
          所以进入设置页该刷新的会刷新、折叠分组该复位的会复位，不另起一套。
        """
        if not page:
            return
        self.bring_to_front()
        if page == health.PAGE_API:
            self._show_manage_page(self.PAGE_API)
        elif page == health.PAGE_PERMISSIONS:
            self._show_settings_page(self._settings_index.get("permissions", self.SETTINGS_BASE))
        else:
            self._show_settings_page(self._settings_index.get("general", self.SETTINGS_BASE))

    # ---- P2：一键自检 / 检查更新 / 首次引导 ----

    def health_facts(self) -> dict:
        """把「外部事实」取回来（自检清单与提示区**共用**这一份）。"""
        return self._compute_health_facts()

    def _build_checks(self):
        """现算一份自检清单（`on_recheck` 与首次弹窗都走它 —— 不吃缓存）。"""
        f = self.health_facts()
        return health.check_all(self.cfg, tts_installed=f.get("tts_installed"),
                                asr_ok=f.get("asr_ok"))

    def self_check(self):
        """跑一次「一键自检」并弹窗（设置页 / 托盘菜单都汇到这里）。

        ★`on_target=self._go_health_target`：失败项那颗「跳转」与引导卡的「去设置」**共用同一个
          落点函数**（2026-10-06 第十四批 `rev57`）—— 「先跳页、后展开分组」那句顺序只维护一处。
        """
        SelfCheckDialog.run_check(self, self._build_checks(), on_recheck=self._build_checks,
                                  on_target=self._go_health_target)

    def check_update(self):
        """「检查更新」：弹窗 + 后台线程查 GitHub 最新 release。"""
        UpdateDialog.show_check(self, APP_VERSION)

    def show_first_run(self):
        """弹「首次使用引导」（启动时若还没配过 API 会自动调；也可从托盘 / 设置页手动打开）。

        ★**非阻塞**（见 `FirstRunDialog.show_guide`）：启动路径里不许 `exec()` 一个模态窗，
          否则 `main()` 回不去、探针全挂。
        ★★2026-10-06（`rev55`）用户口径：卡片里**每一项各有一颗「去设置」**，点哪一项去哪一项的
          落点 —— 由 `_go_health_target` 落地（不再是「一颗按钮只会送管理 API 页」）。
        """
        FirstRunDialog.show_guide(
            self,
            health.guide_items(self.cfg),
            on_target=self._go_health_target,
        )

    def _go_health_target(self, page, expand=None):
        """引导卡某项的「去设置」：先按页跳过去，再（按需）展开那一个折叠分组。

        ★白名单那条必须**展开**「可操作目录/文件夹」（`expand="dirs"`）：收起态下该卡标题行
          右端的「添加目录」是淡出隐藏的 —— 用户落到权限页只会看到一行标题，不知道下一步点哪
          （用户口径「这样添加按钮才会显示出来」）。
        ★**先跳页、后展开**：`open_health_target` 会走一次 `_refresh_settings_panel`（内含
          `_rebuild()`），分组控件是**新建**的 —— 对着旧对象展开等于没展开。
        """
        self.open_health_target(page)
        if page == health.PAGE_PERMISSIONS and expand:
            self._perm_panel.expand_group(expand)

    def show_model_setup(self):
        """弹「要不要现在装语音模型」（首启那一次；2026-10-02 用户点六）。

        ★**非阻塞**（见 `ModelSetupDialog.show_setup`）：启动路径里不许 `exec()` 一个模态窗，
          否则 `main()` 回不去、四个「真跑一次 main()」的探针全挂。
        ★点「立即安装」⇒ `start_model_download()`：**当场开下 + 跳到通用设置**，
          让用户能直接看着进度条（用户口径）。
        """
        if voice_download.is_running():
            return None                      # 已经在下了（比如上一轮没退干净）就别再问一遍
        return ModelSetupDialog.show_setup(self, on_install=self.start_model_download)

    def start_model_download(self):
        """「立即安装」的落地：**先跳到通用设置**，再开始下载。

        ★顺序不能反：`GeneralPanel._download_model()` 会把状态灌进那一行的控件、
          并起一个 200ms 的轮询表；页面先切过去，用户在**同一帧**里就能看到「下载中 x%」。
        ★`confirm=False`：用户刚刚在首启卡上按过「立即安装」，再弹一次「确认下载？」是多余的。
        """
        self.bring_to_front()
        self._show_settings_page(self._settings_index.get("general", self.SETTINGS_BASE))
        panel = self._settings_panels.get("general")
        if panel is not None:
            panel.start_download(confirm=False)

    def notify_permission_denied(self):
        """兼容旧调用点：聊天区灰字提示已全部下线（2026-12-04）。

        权限被拒时仍由角色把 `PERMISSION_DENIED_HINT` 用人话复述；这里不再额外写一条
        带「去添加」链接的系统灰字。保留空方法只为让 `main.py` 的旧调用点不必改线。
        """
        return None

    def _build_divider(self):
        """左栏与右栏之间的分界：向右 3px 渐变阴影。"""
        return _ShadowBar(width=3)
