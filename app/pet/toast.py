# -*- coding: utf-8 -*-.
"""Pet class _PetToast; moved verbatim from app/pet.py."""
from .geometry import *

class _PetToast(QWidget):
    """桌宠**贴图正上方**的状态提示气泡（长方形、小圆角、深蓝边 + 淡蓝底）。

    一个控件装两种文本，叠在一起：
      - **状态**（常驻）：`set_state()` / `clear_state()` —— 「待机中」+ 点动画 / 「休眠中」；
      - **事件**（一闪）：`flash()` —— 「已唤醒」/「已进入静音模式」…，到点淡出后**自动露出**底下的状态。

    为什么不复用 `_PetBubble`：尺寸随谁变正好相反（这个是**高钉死、宽随文字**）、没有尾巴、不做让位、
    不做分段 —— 硬套会让两边都长出用不到的参数（见 docs/02 §15.1）。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        # 与聊天气泡同一套窗口 flags：顶层、不吃鼠标（窗比看到的气泡大一圈，那圈透明区域不能挡住桌面点击）
        self.setWindowFlags(
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._font = _toast_font()
        self._state_text = ""
        self._state_dots = False
        self._flash_text = ""
        # 淡出期间继续画的那条：正文（`_flash_text` / 瞬态状态）在淡出**开始时**就被清掉了，
        # 不留这一份的话 `paintEvent` 会因为「没有文本」直接 return -> 画面上什么都不剩，
        # 看着就是「啪」地消失、根本没有淡出（真机报过）。
        self._fade_text = ""
        self._dots_n = 0
        self._sprite = None
        self._avail = QRect()           # 贴图所在屏幕的可用区域（判「上方放不放得下」）
        self._above = True              # 当前挂在上方还是下方（迟滞要拿它比）
        self._flip_anim = None          # 让位是**平移**（TOAST_FLIP_MS），不是重建
        self._flip_delta = QPointF(0.0, 0.0)
        self._opacity = 0.0
        self._dy = 0.0
        self._anim = None
        self._anim_kind = None          # "show" / "hide"：判「淡入还在不在跑」不能靠 _opacity（会被手工收尾绕过）
        # 瞬态文本（一闪事件 / 休眠中）的「停留」计时：**淡入结束后**起表，到点淡出。
        # 唯一不走这条的是「待机中 + 点动画」—— 那是常驻，她一直等你下指令（见 _is_transient）。
        self._hold_timer = None
        self._hold_ms = TOAST_HOLD_MS
        self._hold_pending = False
        self._hold_text = ""
        self._dots_timer = QTimer(self)
        self._dots_timer.setInterval(TOAST_DOT_MS)
        self._dots_timer.timeout.connect(self._on_dot)
        self._body_w = 0
        self._scale = 1.0
        # 窗口比本体**上下各高 `TOAST_POP_DY`**：弹出时本体先画在下方 5px 处，收起时再往上走 5px ——
        # 上下都得留白，只留一边会在另一边被窗口自己裁掉。
        self._win_h = TOAST_H + 2 * TOAST_POP_DY
        self._sync_geometry()
        self.hide()

    # ---- 对外：两类文本 ----
    def set_state(self, text, *, dots: bool = False):
        """挂一条状态：`待机中`（**带点 = 常驻**）/ `休眠中`（**瞬态**：淡入后停留 2s 就走）；
        `text` 为空 = 收起。"""
        text = str(text or "")
        dots = bool(dots and text)
        if (text, dots) == (self._state_text, self._state_dots):
            return                      # 同一个状态重复设：什么都不做（别打断正在跑的动画）
        self._state_text, self._state_dots = text, dots
        self._dots_n = 0                # 从「0 个点」起步，1s 后加第一个
        if dots:
            self._dots_timer.start()
        else:
            self._dots_timer.stop()
        self._refresh()
        self._after_text_change()

    def clear_state(self):
        """收起状态（她开始答话 / 离开等待指令时）。"""
        self.set_state("")

    def flash(self, text, ms=None):
        """弹一条**事件**提示：**淡入结束后**停留 `ms` 毫秒再淡出（默认 `TOAST_HOLD_MS`）。"""
        text = str(text or "")
        if not text:
            return
        self._flash_text = text
        self._hold_ms = int(ms if ms is not None else TOAST_HOLD_MS)
        self._hold_text = ""            # 连着来两条（哪怕文字一样）：后一条重新起表
        self._refresh()
        self._after_text_change()

    def follow(self, sprite, avail=None):
        """贴图挪了 / 变形了：跟到它的**正上方居中**；上方放不下就让到**下方 5px**（平移 0.5s）。"""
        if avail is not None:
            self._avail = avail
        self._sprite = sprite
        want = self._want_above()
        if want != self._above:
            self._start_flip(want)
        else:
            self._move_to_target()

    def _want_above(self) -> bool:
        """按当前贴图 / 可用屏幕空间算**想要**挂哪边（迟滞要拿当前朝向做比较）。"""
        if self._sprite is None or self._avail.isNull():
            return self._above
        return toast_above(self._sprite, self._avail, TOAST_H, self._above)

    # ---- 只读状态（冒烟测试用）----
    @property
    def shown_text(self) -> str:
        """这一帧真正画出来的那条文本（事件优先）。"""
        return self._shown_text()

    @property
    def state_text(self) -> str:
        return self._state_text

    @property
    def flash_text(self) -> str:
        return self._flash_text

    @property
    def dots_n(self) -> int:
        return self._dots_n

    @property
    def body_w(self) -> int:
        return self._body_w

    @property
    def opacity(self) -> float:
        return self._opacity

    @property
    def scale(self) -> float:
        return self._scale

    @property
    def above(self) -> bool:
        """当前是挂在贴图**上方**（True，默认）还是**下方**（False，上方放不下时让位）。"""
        return self._above

    def is_flipping(self) -> bool:
        """让位的平移动画是否正在跑。"""
        return self._flip_anim is not None

    def is_shown(self) -> bool:
        """是否正在显示（淡出过程中仍算显示，直到不透明度归零）。"""
        return self.isVisible() and self._opacity > 0.0

    # ---- 内部：文本 ----
    def _shown_text(self) -> str:
        if self._flash_text:
            return self._flash_text
        if not self._state_text:
            return ""
        return self._state_text + ("." * self._dots_n if self._state_dots else "")

    def _paint_text(self) -> str:
        """这一帧画什么：活的文本优先；正在淡出就继续画淡出前那条（见 `_fade_text`）。"""
        return self._shown_text() or self._fade_text

    def _is_transient(self) -> bool:
        """这条文本要不要「淡入结束后停留 2s 再淡出」。

        **唯一常驻的是「待机中 + 点动画」** —— 它表示「她一直在等你下指令」，得一直挂着；
        其余（一闪事件、`休眠中`）都是「报一下就走」的瞬态提示（用户 2026-09-18 口径）。
        """
        if not self._shown_text():
            return False
        if self._flash_text:
            return True
        return not self._state_dots

    def _after_text_change(self):
        """文本变了：按新文本决定要不要上（或续）「停留」计时。

        只有**显示文本真的换了**才重新起表 —— `clear_state_toast()` 在事件盖着的时候不该把事件的
        停留时间重新计一遍。
        """
        txt = self._shown_text()
        if not txt or not self._is_transient():
            self._stop_hold()
            self._hold_text = ""
            return
        if txt != self._hold_text:
            self._hold_text = txt
            self._arm_hold()

    def _arm_hold(self):
        """给当前这条瞬态文本起「停留」计时。

        **从淡入动画结束那一刻开始算**（用户口径）：动画还在跑就先挂起，
        等 `_on_show_done()` 里再起表。
        """
        self._stop_hold()
        if self._anim_kind == "show":
            self._hold_pending = True   # 淡入还在跑：等 _on_show_done() 再起表
            return
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setInterval(self._hold_ms)
        timer.timeout.connect(self._on_hold_done)
        self._hold_timer = timer
        timer.start()

    def _stop_hold(self):
        """停掉停留计时（文本换成常驻 / 收起了 / 要重新起表）。"""
        self._hold_pending = False
        if self._hold_timer is not None:
            self._hold_timer.stop()
            self._hold_timer = None

    def _widest_text(self) -> str:
        """**量宽**用的那条：点按最多算 —— 否则点动画每秒都要改一次宽度（看着像在抖）。"""
        if self._flash_text:
            return self._flash_text
        if not self._state_text:
            return ""
        return self._state_text + ("." * TOAST_DOT_MAX if self._state_dots else "")

    # ---- 内部：几何 / 动画 ----
    def _target_pos(self):
        """当前落点（QPointF：让位时要和 QPointF 的偏移量相加）。"""
        if self._sprite is None:
            return QPointF(self.x(), self.y())
        x, y, _w, _h = toast_rect(self._sprite, self._body_w, below=not self._above)
        return QPointF(x, y - TOAST_POP_DY)     # 窗口在本体上下各多留一圈白

    def _move_to_target(self):
        if self._sprite is None or self._flip_anim is not None:
            return                              # 让位动画在跑时不许被别的重排打断
        pos = self._target_pos()
        self.move(int(round(pos.x())), int(round(pos.y())))

    # ---- 内部：让位（上方放不下 -> 平移到底下）----
    def _start_flip(self, above):
        """让位 = **平移**（500ms）：先换落点（上/下），再让窗口从旧位置插值过去。

        与聊天气泡的翻转同一套做法：偏移量按「当前位置 − 新落点的 ideal」算，
        动画每帧把 ideal 重算一遍 —— 动画期间继续拖贴图也不会脱节。
        """
        self._stop_flip()
        old = QPointF(self.pos())
        self._above = bool(above)
        self._flip_delta = old - self._target_pos()
        _p = self._target_pos() + self._flip_delta
        self.move(int(round(_p.x())), int(round(_p.y())))
        self._flip_anim = self._run(0.0, 1.0, self._on_flip_value, self._on_flip_done,
                                    dur=TOAST_FLIP_MS)

    def _on_flip_value(self, p):
        pos = self._target_pos() + self._flip_delta * (1.0 - float(p))
        self.move(int(round(pos.x())), int(round(pos.y())))

    def _on_flip_done(self):
        self._flip_anim = None
        self._flip_delta = QPointF(0.0, 0.0)
        self._move_to_target()

    def _stop_flip(self):
        if self._flip_anim is not None:
            self._flip_anim.stop()
            self._flip_anim = None
            self._flip_delta = QPointF(0.0, 0.0)

    def _sync_geometry(self):
        """按**最长那条文本**定宽（高度恒定），并跟到贴图正上方。"""
        w = toast_body_w(self._widest_text(), self._font)
        if w != self._body_w or self.size().height() != self._win_h:
            self._body_w = w
            self.setFixedSize(w, self._win_h)
        self._move_to_target()

    def _refresh(self):
        """文本变了：重排 + 该出现就弹出、该消失就淡出。"""
        live = self._shown_text()
        if live:
            self._fade_text = live      # 记下最后画过的那条：淡出期间还得靠它继续画
            self._sync_geometry()
        # 没有活文本 = 要淡出：**不重算几何** —— 现在按空文本量出来只有二十几像素宽，
        # 缩完再淡出就完全看不出「由大到小」了；保持原尺寸、画原来那条。
        self.update()
        if live:
            if not self.isVisible() or self._opacity <= 0.0:
                self._start_show()
            elif self._anim is None and self._opacity < 1.0:
                self._start_show()
        else:
            self._start_hide()

    def _set_frame(self, opacity, dy, scale=1.0):
        self._opacity, self._dy, self._scale = float(opacity), float(dy), float(scale)
        self.update()

    @staticmethod
    def _scale_for(v):
        """缩放：收起态 50% → 到位态 100%（用户口径「大小的 50% 到 100%」）。"""
        return TOAST_MIN_SCALE + (1.0 - TOAST_MIN_SCALE) * float(v)

    def _pop_frame(self, v):
        """弹出中（`v` 0→1）：从**下方 5px** 上来 + 由小到大 + 淡入。"""
        return (float(v), TOAST_POP_DY * (1.0 - float(v)), self._scale_for(v))

    def _out_frame(self, v):
        """收起中（`v` 1→0）：再**往上**走 5px + 由大到小 + 淡出（方向与弹出相反）。"""
        return (float(v), -TOAST_POP_DY * (1.0 - float(v)), self._scale_for(v))

    def _run(self, a0, a1, on_value, on_done, dur=None):
        anim = QVariantAnimation(self)
        anim.setStartValue(float(a0))
        anim.setEndValue(float(a1))
        anim.setDuration(TOAST_POP_MS if dur is None else int(dur))
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.valueChanged.connect(on_value)
        anim.finished.connect(on_done)
        anim.start()
        return anim

    def _start_show(self):
        """自下而上 5px + 由小到大 + 淡入（已经在显示时改文本**不重放**：点动画每秒都会走到这里）。"""
        self._stop_anim()
        self.show()
        self.raise_()
        self._anim_kind = "show"
        self._anim = self._run(
            self._opacity, 1.0,
            lambda v: self._set_frame(*self._pop_frame(v)),
            self._on_show_done)

    def _start_hide(self):
        """淡出：不透明度 1→0 + 由大到小（100% → 50%）+ 再向上 5px，0.5s，归零后 hide()。"""
        if not self.isVisible():
            self._fade_text = ""
            self._set_frame(0.0, 0.0, TOAST_MIN_SCALE)
            return
        self._stop_anim()
        self._anim_kind = "hide"
        self._anim = self._run(self._opacity, 0.0,
                               lambda v: self._set_frame(*self._out_frame(v)), self._on_hide_done)

    def _on_show_done(self):
        # 先 `_stop_anim()`：这个回调平时由动画的 `finished` 触发（那时它已经跑完，stop 是空操作），
        # 但测试 / 截图工具会**手工**叫它 —— 这时动画还在跑，只把 `_anim` 置空会让它变成脱缰的孤儿，
        # 0.5s 后自己 `finished` 回头再打一次，把后面手工摆的那一帧盖掉（真踩过）。
        self._stop_anim()
        self._set_frame(1.0, 0.0, 1.0)
        if self._hold_pending:
            self._arm_hold()            # 淡入结束 -> 从**这一刻**起算 2s 停留

    def _on_hide_done(self):
        self._stop_anim()               # 同上：手工触发时把还在跑的淡出动画掐掉
        self._hold_pending = False
        self._fade_text = ""            # 淡完了才把「最后画过的那条」丢掉
        self.hide()

    def _stop_anim(self):
        self._anim_kind = None
        if self._anim is not None:
            self._anim.stop()
            self._anim = None

    def stop_all(self):
        """收干净（退出流程 / 冒烟测试）：停掉所有动画与两个定时器，姿态复位到「到位态」。"""
        self._stop_anim()
        self._stop_flip()
        self._set_frame(self._opacity, 0.0, 1.0)
        self._stop_hold()
        self._hold_text = ""
        self._dots_timer.stop()

    def _on_hold_done(self):
        """停留到点：把这条**瞬态**文本收掉（事件优先，否则是 `休眠中`）。"""
        if self._hold_timer is not None:
            self._hold_timer.stop()     # 手工调用（测试 / 截图）时别留一颗还在跑的定时器
        self._hold_timer = None
        self._hold_pending = False
        if self._flash_text:
            self._flash_text = ""       # 露出底下的常驻状态（没有就整条收起）
        elif self._state_text and not self._state_dots:
            self._state_text = ""       # `休眠中` 也是瞬态：报一下就走
            self._dots_n = 0
        self._hold_text = ""
        self._refresh()
        self._after_text_change()       # 露出来的那条要是也瞬态，给它自己的一轮停留

    def _on_dot(self):
        # 0 → 1 → 2 → 3 → 0 …（**清空那一步也占满 1 秒**，与用户口径一致）
        self._dots_n = (self._dots_n + 1) % (TOAST_DOT_MAX + 1)
        self.update()                   # 宽度按最长那条算 → 只重画、不重排

    def paintEvent(self, event):
        text = self._paint_text()
        if not text:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setOpacity(self._opacity)
        # 先绕**本体下边中点**缩放，再整体上下平移 —— 弹出「由小到大 + 自下而上」、收起反过来
        cx, base = self._body_w / 2.0, float(TOAST_POP_DY + TOAST_H)
        p.translate(cx, base + self._dy)
        p.scale(self._scale, self._scale)
        p.translate(-cx, -base)
        body = QRectF(0, TOAST_POP_DY, self._body_w, TOAST_H)
        draw_continuous_rect(
            p, body, TOAST_RADIUS,
            BUBBLE_COLOR_FILL, BUBBLE_COLOR_BORDER, TOAST_BORDER,
        )
        p.setPen(QColor(BUBBLE_COLOR_TEXT))
        p.drawText(QRectF(0, TOAST_POP_DY, self._body_w, TOAST_H), Qt.AlignCenter, text)
        p.end()
