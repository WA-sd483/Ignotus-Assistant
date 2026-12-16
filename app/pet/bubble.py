# -*- coding: utf-8 -*-.
"""Pet class _PetBubble; moved verbatim from app/pet.py."""
from .geometry import *

class _PetBubble(QWidget):
    """桌宠旁边的聊天气泡：**独立顶层窗**，自绘卡片 + 尾巴，绕尾巴尖弹出 / 淡出，贴边时让位。

    只在「静音模式开 + 主界面关」时由 `main.show_pet_bubble()` 叫出来（本文件不判条件）。
    `PetWindow` 在 move / resize 时用 `follow()` 把它摆到贴图旁边，并按**可用屏幕空间**决定朝向
    （左右 / 上下翻转，见 `bubble_side()` / `bubble_face()`）。

    为什么不做成桌宠窗的子控件：桌宠窗的「窗口尺寸 == 贴图尺寸」是承重不变量（`_normal_size` /
    `_apply_window_size` / 防遮挡变形逐帧 `move(x, 底边-h)` 全按它算），气泡要挂在贴图**外面**，
    加宽窗口就得给贴图补横向偏移、那一串几何算法全得跟着改。详见 design.md 4.16 与 docs/02 14.1。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        # WindowTransparentForInput：控件尺寸是「动画全程的并集包围盒」，比看到的气泡大一圈，
        # 那圈透明区域**不能吃掉桌面上的点击**。WA_ShowWithoutActivating：不许抢焦点。
        self.setWindowFlags(
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._font = QFont("Microsoft YaHei UI")
        self._font.setPixelSize(BUBBLE_FONT_PX)
        # 量高与绘制用**同一个** QTextDocument：量到的就是画出来的（见 docs/02 14.4）
        self._doc = QTextDocument()
        self._doc.setDocumentMargin(0)
        self._doc.setDefaultFont(self._font)
        self._text_w = bubble_text_width()
        self._body_w = BUBBLE_W
        self._body_h = bubble_body_h(15)
        self._side, self._face = SIDE_LEFT, FACE_DOWN
        self._bbox = bubble_pop_bbox(self._body_w, self._body_h)
        self._anchor = QPointF(-self._bbox.left(), -self._bbox.top())
        self._angle, self._scale, self._opacity = 0.0, 1.0, 0.0
        self._pop_anim = None
        self._fade_anim = None
        self._flip_anim = None
        # 分段显示（四改）：这一轮的全文 / 切好的段 / 当前第几段；`_text_op` 是**文字自己**的
        # 不透明度（整条气泡那个是 `_opacity`）—— 段间淡字**只动它**。
        self._full_text = ""
        self._pages = []
        self._page_i = 0
        self._text_op = 1.0
        self._page_timer = None
        self._page_anim = None
        # ★`rev71`：每页的停留时长（由 `bubble_page_dwells` 算好）/ 这一页从什么时候开始停；
        #   `_hide_after_done` = 已经收到「这一轮说完了」、等这一页停够再淡出；
        #   `_hide_cap` = 收尾等待的安全上限（防止极长回复把气泡钉在桌上）。
        self._page_ms = []
        self._page_started_at = 0.0
        self._hide_after_done = False
        self._hide_cap = None
        self._done_cb = None            # 气泡真正收完（淡出结束）时的回调（`rev72`）
        self._flip_delta = QPointF(0.0, 0.0)
        self._sprite = None
        self._avail = QRect()
        self.setFixedSize(self._bbox.width(), self._bbox.height())
        self._build_shapes()

    # ---- 形状 / 几何（一律以锚点为原点）----
    def _build_shapes(self):
        tail_pts = bubble_tail((0.0, 0.0), side=self._side, face=self._face)
        self._tail = QPolygonF([QPointF(x, y) for (x, y) in tail_pts])
        self._tail_path = bubble_tail_path(tail_pts)
        bx, by, bw, bh = bubble_body_rect((0.0, 0.0), self._body_w, self._body_h,
                                          side=self._side, face=self._face)
        self._body_rect = QRectF(bx, by, bw, bh)
        inner = BUBBLE_BORDER + BUBBLE_PAD
        self._text_rect = QRectF(self._body_rect.x() + inner, self._body_rect.y() + inner,
                                 self._text_w, self._body_h - 2 * inner)

    def _apply_orientation(self, side, face):
        """换朝向：重算包围盒 / 控件尺寸 / 内部锚点 / 三角与本体矩形（**只改布局**）。"""
        self._side, self._face = side, face
        self._bbox = bubble_pop_bbox(self._body_w, self._body_h, side=side, face=face)
        self._anchor = QPointF(-self._bbox.left(), -self._bbox.top())
        self.setFixedSize(self._bbox.width(), self._bbox.height())
        self._build_shapes()

    def _anchor_xy(self, side=None, face=None):
        r = self._sprite
        return bubble_anchor(r.x(), r.y(), r.width(), r.height(),
                             side=self._side if side is None else side,
                             face=self._face if face is None else face)

    def _target_pos(self):
        """当前朝向 + 当前贴图矩形下，窗口左上角**该在**的位置。"""
        ax, ay = self._anchor_xy()
        return QPointF(ax + self._bbox.left(), ay + self._bbox.top())

    def _move_to(self, pos):
        self.move(int(round(pos.x())), int(round(pos.y())))

    def want_orientation(self):
        """按当前贴图 / 可用屏幕空间算**想要**的朝向（迟滞要拿当前朝向做比较）。"""
        if self._sprite is None or self._avail.isNull():
            return (self._side, self._face)
        side = bubble_side(self._sprite, self._avail, self._side)
        face = bubble_face(self._sprite, self._avail, self._body_h, self._face)
        return (side, face)

    # ---- 对外只读状态（冒烟测试用）----
    @property
    def text(self) -> str:
        """这一轮回复的**全文**（分段后 doc 里只有当前那段，所以这里给的是 `_full_text`）。"""
        return self._full_text

    @property
    def page_text(self) -> str:
        """当前这一段（就是量高 / 绘制那个 doc 里的文字）。"""
        return self._doc.toPlainText()

    @property
    def page_count(self) -> int:
        """这一轮切成了几段（短回复恒为 1）。"""
        return len(self._pages)

    @property
    def page_index(self) -> int:
        """正在显示第几段（0 起）。"""
        return self._page_i

    @property
    def text_opacity(self) -> float:
        """文字自己的不透明度（段间淡字动的是它；整条气泡的是 `pop_pose[2]`）。"""
        return self._text_op

    @property
    def body_height(self) -> int:
        """气泡本体（不含尾巴、不含弹出时的缩放）的高度。"""
        return self._body_h

    @property
    def pop_pose(self):
        """当前这一帧的（旋转角, 缩放, 不透明度）。"""
        return self._angle, self._scale, self._opacity

    @property
    def side(self):
        """气泡在贴图的哪一侧（SIDE_LEFT / SIDE_RIGHT）。"""
        return self._side

    @property
    def face(self):
        """尾巴朝下还是朝上（FACE_DOWN / FACE_UP）。"""
        return self._face

    @property
    def anchor_point(self) -> QPointF:
        """锚点在这个控件里的位置。"""
        return QPointF(self._anchor)

    def is_shown(self) -> bool:
        """是否正在显示（淡出过程中仍算显示，直到不透明度归零）。"""
        return self.isVisible() and self._opacity > 0.0

    def is_flipping(self) -> bool:
        """翻转的平移动画是否正在进行。"""
        return self._flip_anim is not None

    # ---- 收尾回调（`rev72`）----
    def set_done_cb(self, cb):
        """气泡**真正收完**（淡出结束）时回调一次；`None` = 不回调。

        用途：这一轮说完后气泡还要逐页翻 —— main 把「切回聆听」压在
        `hide_bubble_when_done()` 之后，等这里回调再切，桌宠才不会在气泡还在讲时
        就变回待机（用户 2026-10-17 报的静音模式分段 bug）。
        """
        self._done_cb = cb

    def _notify_done(self):
        cb = self._done_cb
        if cb is not None:
            cb()

    def _char_color(self) -> str:
        """气泡文字的字符格式颜色（#334155）—— 冒烟测试用它守住「别退回调色板色」。"""
        cursor = QTextCursor(self._doc)
        cursor.select(QTextCursor.Document)
        return cursor.charFormat().foreground().color().name().upper()

    # ---- 对外：显示 / 淡出 / 跟随 ----
    def show_text(self, text, sprite, avail=None, segments=None, total_ms=None):
        """把气泡叫出来（文字变了就重算高度与朝向），并**重放**弹出动画。

        已经在显示时再叫一次 = 用新文字重放（同一轮里用户抢话 -> 新一轮），不叠加两个气泡。
        **四改**：超长回复先切段（`bubble_pages`），这里只摆出**第一段**；段与段之间的切换由
        `_schedule_page()` / `_next_page()` 接手。**只有一段时全程没有定时器、不淡字** ——
        短回复的行为与四改前逐位一致。

        `segments`（2026-10-08，第十七批 `rev61`）：「分次输出」这一轮要显示的**若干段**
        （`app/split_reply.py` 的产物）。给了它就按**它**分页（每段自己再按高度切），
        于是口癖「邦邦卡邦——！」会**单独成一页**（方案 §10.2 #11：桌宠气泡不分次，
        但口癖的单独显示在气泡里也要生效）；不给则与改动前逐位一致（按高度整条分页）。
        """
        self._stop_anims()                 # 上一轮的段定时器 / 淡字动画一律作废，必须**先**停
        self._hide_after_done = False      # 新一轮：上一轮挂的收尾请求作废
        self._full_text = str(text or "")
        segs = [str(s) for s in (segments or []) if str(s or "").strip()]
        if segs:
            # 每段仍各自过一遍 `bubble_pages`：段本身也可能比气泡高（长段照样要翻页）
            self._pages = [p for s in segs for p in bubble_pages(s)]
        else:
            self._pages = bubble_pages(self._full_text)
        self._page_ms = bubble_page_dwells(self._pages, total_ms)
        self._page_i = 0
        self._set_page_text(self._pages[0] if self._pages else self._full_text)
        self._sprite = sprite
        if avail is not None:
            self._avail = avail
        self._apply_orientation(*self.want_orientation())
        self._move_to(self._target_pos())
        self._start_pop()
        # 必须排在 `_start_pop()` **之后**：它内部还会 `_stop_anims()`，排在前面会被它清掉
        self._schedule_page()

    def _set_page_text(self, text):
        """把**这一段**写进量高 / 绘制共用的那个 doc，并重算本体高。"""
        self._doc.setPlainText(text)
        # 颜色**必须显式写进字符格式**：`QTextDocument` 既不认 painter 的笔色、也不吃 QSS，
        # 它去用**调色板**的 Text 色 —— 深色主题下那是白色，字会在淡蓝底上直接隐形
        # （本机开发环境就是深色调色板：Text=#FFFFFF / Base=#2D2D2D，实测踩过）。
        cursor = QTextCursor(self._doc)
        cursor.select(QTextCursor.Document)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(BUBBLE_COLOR_TEXT))
        cursor.mergeCharFormat(fmt)
        self._doc.setTextWidth(self._text_w)
        text_h = int(math.ceil(self.doc_height()))
        self._body_h = bubble_body_h(text_h)

    def doc_height(self) -> float:
        """当前这段文字量出来的高度（量高与绘制共用同一个 doc）。"""
        return self._doc.documentLayout().documentSize().height()

    def hide_animated(self):
        """淡出（**只降不透明度**，不反向旋转、不缩小），归零后隐藏。没显示时是空操作。

        分段的段定时器 / 淡字动画一并停掉（走 `_stop_anims`）—— 气泡都要没了，下一段自然不用再翻。
        """
        if not self.isVisible():
            self._set_frame(0.0, 1.0, 0.0)
            return
        self._hide_after_done = False      # 强制收起 / 正在收：收尾请求到此为止
        self._stop_anims()
        self._fade_anim = self._run_anim(self._opacity, 0.0, BUBBLE_FADE_MS,
                                         QEasingCurve.Linear,
                                         lambda v: self._set_frame(0.0, 1.0, v),
                                         self._on_fade_done)

    def follow(self, sprite, avail=None):
        """贴图挪了 / 变形了：把气泡摆到它的新位置；空间不够就翻到另一侧（平移动画）。"""
        self._sprite = sprite
        if avail is not None:
            self._avail = avail
        if sprite is None or not self.isVisible():
            return
        want = self.want_orientation()
        if want != (self._side, self._face):
            self._start_flip(*want)
        elif self._flip_anim is None:
            self._move_to(self._target_pos())

    # ---- 内部：翻转 ----
    def _start_flip(self, side, face):
        """翻转 = **平移**（500ms）：立即换朝向（尾巴换边是瞬时的），锚点插值到新位置。

        偏移量按「当前位置 − 新朝向的 ideal 位置」算，动画每帧把 ideal 重算一遍 —— 动画期间
        继续拖贴图也不会脱节（ideal 跟着最新贴图走），也不会重放弹出动画 / 闪一下。
        """
        self._stop_flip()
        old = QPointF(self.pos())
        self._apply_orientation(side, face)
        self._flip_delta = old - self._target_pos()
        self._move_to(self._target_pos() + self._flip_delta)
        self._flip_anim = self._run_anim(0.0, 1.0, BUBBLE_FLIP_MS, QEasingCurve.OutCubic,
                                         self._on_flip_value, self._on_flip_done)

    def _on_flip_value(self, p):
        self._move_to(self._target_pos() + self._flip_delta * (1.0 - float(p)))

    def _on_flip_done(self):
        self._flip_anim = None
        self._move_to(self._target_pos())

    def _stop_flip(self):
        if self._flip_anim is not None:
            self._flip_anim.stop()
            self._flip_anim = None
            self._flip_delta = QPointF(0.0, 0.0)

    # ---- 内部：分段显示（超长回复，四改）----
    def _schedule_page(self):
        """排「当前这页」的停留定时器 —— 多页必排；**最后一页只在有收尾请求时才排**。

        存 `QTimer` **实例**（不用 `QTimer.singleShot`）：静态方法那个停不掉，而气泡被收起 /
        换新回复时必须能立刻把它掐掉（`_stop_anims`）。
        ★`rev71`：最后一页也记下「这一页从什么时候开始停」（`_page_started_at`）——
        收尾时按**还差多少**补足，不能从零重算（那会把最后一页又拖满一整段）。
        """
        if self._page_timer is not None:
            self._page_timer.stop()
            self._page_timer = None
        if not self._pages:
            return
        self._page_started_at = time.monotonic()
        last = self._page_i + 1 >= len(self._pages)
        if last and not self._hide_after_done:
            return
        t = QTimer(self)
        t.setSingleShot(True)
        t.setInterval(self._page_dwell())
        t.timeout.connect(self._on_page_timeout)
        self._page_timer = t
        t.start()

    def _page_dwell(self) -> int:
        """当前这页该停多久（`_page_ms` 由 `bubble_page_dwells` 算好；缺省退回逐页 220ms/字）。"""
        if 0 <= self._page_i < len(self._page_ms):
            return int(self._page_ms[self._page_i])
        return bubble_page_dwell_ms(self._pages[self._page_i] if self._pages else "")

    def _page_remain_ms(self) -> float:
        """当前这页「还差多少才算停够」（ms）。"""
        if not self._pages:
            return 0.0
        elapsed = (time.monotonic() - self._page_started_at) * 1000.0
        return max(0.0, float(self._page_dwell()) - elapsed)

    def _on_page_timeout(self):
        """停留到点：还有下一页就翻页；已经是最后一页 ⇒ 这一页停够了，收尾（淡出）。"""
        self._page_timer = None
        if self._page_i + 1 >= len(self._pages):
            self.hide_animated()
            return
        self._next_page()

    def hide_when_done(self):
        """「这一轮说完了」—— **等这一页停够再淡出**，而不是立刻收（用户 2026-10-17 口径）。

        背景：气泡按自己的节拍一页页翻（`bubble_page_dwell_ms`），而「说完」由音频 / 分次计时
        触发；两者不同源 ⇒ 最后一页常常刚露头就被 `hide_bubble()` 收掉。这里改成：
        · 还有没翻到的页 ⇒ 记下请求，照常一页页翻，**最后一页停满自己的停留**再淡出；
        · 已经在最后一页 ⇒ 只补「这一页还差的那点时间」，不重头再等一整段；
        · **强制收起**（睡下 / 新一轮 / 预览关掉）仍走 `hide_animated()`。
        ★安全上限 `BUBBLE_HIDE_CAP_MS`：再长也不把气泡钉在桌上超过 20s。
        """
        if not self.isVisible():
            self._set_frame(0.0, 1.0, 0.0)
            self._hide_after_done = False
            return
        if self._hide_after_done:
            return
        if self._fade_anim is not None:
            return          # 已经在淡出（强制收起 / 收尾）：等它收完，别再排定时器
        self._hide_after_done = True
        if (self._page_i + 1 >= len(self._pages) and self._page_timer is None
                and self._page_anim is None):
            remain = self._page_remain_ms()
            if remain > 0:
                t = QTimer(self)
                t.setSingleShot(True)
                t.setInterval(int(remain))
                t.timeout.connect(self.hide_animated)
                self._page_timer = t
                t.start()
            else:
                self.hide_animated()
                return
        self._arm_hide_cap()

    def _arm_hide_cap(self):
        """收尾等待的安全上限：剩余停留 + 1.5s，封顶 `BUBBLE_HIDE_CAP_MS`。"""
        self._cancel_hide_cap()
        rest = self._page_remain_ms()
        for j in range(self._page_i + 1, len(self._pages)):
            dwell = (self._page_ms[j] if j < len(self._page_ms)
                     else bubble_page_dwell_ms(self._pages[j]))
            rest += 2 * BUBBLE_TEXT_FADE_MS + dwell
        t = QTimer(self)
        t.setSingleShot(True)
        t.setInterval(int(min(BUBBLE_HIDE_CAP_MS, rest + 1500)))
        t.timeout.connect(self.hide_animated)
        self._hide_cap = t
        t.start()

    def _cancel_hide_cap(self):
        if self._hide_cap is not None:
            self._hide_cap.stop()
            self._hide_cap = None

    def _next_page(self):
        """停留到点：先把这段文字淡掉（200ms）—— 换段放在「文字不可见」的那一刻做。"""
        self._page_timer = None
        if self._page_i + 1 >= len(self._pages) or not self.isVisible():
            return
        self._page_anim = self._run_anim(self._text_op, 0.0, BUBBLE_TEXT_FADE_MS,
                                         QEasingCurve.Linear,
                                         self._set_text_op, self._on_text_out_done)

    def _on_text_out_done(self):
        """文字已经淡没了：换段 + 改高度 + 重摆，然后再把新的一段淡进来。"""
        self._page_anim = None
        self._page_i += 1
        if self._page_i >= len(self._pages):
            return
        self._set_page_text(self._pages[self._page_i])
        self._relayout()
        self._page_anim = self._run_anim(0.0, 1.0, BUBBLE_TEXT_FADE_MS,
                                         QEasingCurve.Linear,
                                         self._set_text_op, self._on_text_in_done)

    def _on_text_in_done(self):
        self._page_anim = None
        self._set_text_op(1.0)
        self._schedule_page()

    def _set_text_op(self, v):
        """只改**文字**的不透明度（本体与尾巴照旧全不透明）。"""
        self._text_op = float(v)
        self.update()

    def _relayout(self):
        """换段后重摆：位置 / 朝向按**新的本体高**重算（需要换朝向就走 14.7 那条 500ms 平移）。"""
        want = self.want_orientation()
        if want != (self._side, self._face):
            self._start_flip(*want)
        else:
            self._apply_orientation(*want)
            self._move_to(self._target_pos())

    # ---- 内部：动画 ----
    def _set_frame(self, angle, scale, opacity):
        self._angle, self._scale, self._opacity = float(angle), float(scale), float(opacity)
        self.update()

    def _run_anim(self, start, end, ms, curve, on_value, on_done):
        anim = QVariantAnimation(self)
        anim.setStartValue(float(start))
        anim.setEndValue(float(end))
        anim.setDuration(int(ms))
        anim.setEasingCurve(curve)
        anim.valueChanged.connect(on_value)
        anim.finished.connect(on_done)
        anim.start()
        return anim

    def _stop_anims(self):
        for name in ("_pop_anim", "_fade_anim", "_flip_anim", "_page_anim"):
            anim = getattr(self, name)
            if anim is not None:
                anim.stop()
                setattr(self, name, None)
        if self._page_timer is not None:       # 段定时器不是动画，得单独停
            self._page_timer.stop()
            self._page_timer = None
        self._cancel_hide_cap()                # 收尾上限也不是动画，同样单独停
        self._hide_after_done = False          # 「停」= 收尾请求一并作废（`rev71`）
        self._flip_delta = QPointF(0.0, 0.0)
        # 停 = 回到「文字全不透明」的静止态：新一轮回复从头开始时靠这条，
        # 否则会继承上一轮停在半途的淡字透明度（半透明的字）
        self._text_op = 1.0

    def _start_pop(self):
        """从「逆时针 15 度、缩放 0.30、全透明」转 / 放大 / 淡入到位（以锚点为轴）。"""
        self._stop_anims()
        self._set_frame(*bubble_pop_state(0.0))
        self.show()
        self.raise_()
        self._pop_anim = self._run_anim(
            0.0, 1.0, BUBBLE_POP_MS, QEasingCurve.OutCubic,
            lambda v: self._set_frame(*bubble_pop_state(v)), self._on_pop_done)

    def _on_pop_done(self):
        self._pop_anim = None
        self._set_frame(*bubble_pop_state(1.0))

    def _on_fade_done(self):
        self._fade_anim = None
        self.hide()
        self._notify_done()             # 气泡真的收完了 -> main 可以切回「聆听」了

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        # 旋转 / 缩放 / 透明度**同一条绘制链**（不要拆成 effect）：三者必须严格同步，
        # 而且这样 grab() 抓到的就是真机像素，截图核对才有意义。
        p.setOpacity(self._opacity)
        p.translate(self._anchor)
        p.rotate(self._angle)            # 负角 = 视觉逆时针
        p.scale(self._scale, self._scale)
        # 尾巴：与本体**同款**「深蓝描边 + 淡蓝底」（2026-09-17 三改：原来是实心深蓝），
        # 三个角倒成 BUBBLE_RADIUS 的圆角
        p.setPen(QPen(QColor(BUBBLE_COLOR_BORDER), BUBBLE_BORDER,
                      Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(QColor(BUBBLE_COLOR_FILL))
        p.drawPath(self._tail_path)
        # 本体：深蓝边框 + 淡蓝底，圆角走连续曲率（描边居中由 helper 自己内缩）。
        draw_continuous_rect(
            p, self._body_rect, BUBBLE_RADIUS,
            BUBBLE_COLOR_FILL, BUBBLE_COLOR_BORDER, BUBBLE_BORDER,
        )
        # 文字：同一个 doc 量高 + 绘制（drawContents 会跟着 painter 的透明度一起淡；
        # 颜色在 _set_page_text 里写进了字符格式，这里不靠 p.setPen）。
        # **分段换字只动 `_text_op`**（本体与尾巴仍用整条的 `_opacity`）—— 所以这里是乘法
        p.setOpacity(self._opacity * self._text_op)
        p.translate(self._text_rect.x(), self._text_rect.y())
        self._doc.drawContents(p, QRectF(0, 0, self._text_rect.width(), self._text_rect.height()))
        p.end()
