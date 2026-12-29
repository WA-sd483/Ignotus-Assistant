# -*- coding: utf-8 -*-
"""GUI chat; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_BLUE, COLOR_BLUE_DARK, COLOR_BLUE_HOVER, COLOR_BLUE_LIGHT, COLOR_INPUT_BG, COLOR_MUTED_GRAY, COLOR_TEXT, COLOR_TEXT_MUTED, COLOR_WHITE)

from ..common import *

class _InkLabel(QLabel):
    """聊天气泡里的文字标签：静止时走 QLabel 原生绘制，首次出现时逐字水墨显影。

    ★只有**聊天页当前可见、窗口在前台且用户仍跟随最新消息时**新增的角色回复会开启
      （`ink=True`）；用户消息、思考提示、切页重建的历史消息、隐藏 / 其他页期间产生的
      消息，以及事后才滚动进视口的旧消息都保持原生即时绘制。
    ★动画时钟在控件创建时启动，不等第一次 `paintEvent`：否则气泡先建好、几秒后才第一次
      被绘制时，会把早已过去的实时输出补播成一轮完整水墨动画。
    ★清晰文字仍用 `QPainter.drawText()` 矢量绘制；晕染层是按字预生成的
      `QGraphicsBlurEffect` 高斯模糊位图，缓存后逐帧只做淡出 / 外扩，避免每帧重算模糊。
    """

    PAD = 2

    def __init__(self, text="", parent=None, *, ink=False):
        super().__init__(text, parent)
        # QLabel 默认 indent=-1 会按字体产生隐式缩进；自绘从 contentsRect 左缘开始，
        # 不归零的话动画结束切回原生绘制时会整段向右跳几像素。
        self.setIndent(0)
        self._ink_enabled = bool(ink)
        self._ink_done = not self._ink_enabled
        self._ink_clock = QElapsedTimer()
        self._ink_layout_key = None
        self._ink_glyphs = []
        self._ink_art_cache = {}
        self._ink_timer = QTimer(self)
        self._ink_timer.setTimerType(Qt.PreciseTimer)
        self._ink_timer.setInterval(INK_TICK_MS)
        self._ink_timer.timeout.connect(self._ink_tick)
        if self._ink_enabled:
            self._ink_clock.start()

    @property
    def ink_enabled(self) -> bool:
        return self._ink_enabled

    @property
    def ink_done(self) -> bool:
        return self._ink_done

    def finish_ink(self) -> None:
        """立即结束显影（截图 / 测试可跳过等待）。"""
        if not self._ink_enabled:
            return
        self._ink_timer.stop()
        self._ink_done = True
        self.update()

    def _ink_tick(self) -> None:
        if not self._ink_enabled or self._ink_done:
            self._ink_timer.stop()
            return
        total = _ink_total_ms(len(self._ink_glyphs))
        if self._ink_clock.elapsed() >= total:
            self.finish_ink()
        else:
            self.update()

    def _ink_layout(self):
        """按 QLabel 当前内容区宽度排一遍文字，返回每个非空白字的绘制数据。"""
        text = self.text()
        cr = self.contentsRect()
        key = (text, cr.width(), self.font().toString())
        if key == self._ink_layout_key:
            return self._ink_glyphs
        self._ink_layout_key = key
        self._ink_glyphs = []
        if not text or cr.width() <= 0:
            return self._ink_glyphs

        layout = QTextLayout(text, self.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        line_top = 0.0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(float(cr.width()))
            line_x = float(line.x())
            line_h = float(line.height())
            ascent = float(line.ascent())
            descent = float(line.descent())
            # QTextLine 的行框比字身略高。QLabel 原生绘制会把字身在行框里居中；
            # 自绘也按同一基线放，结束后切回原生绘制才不会向下跳 1px。
            baseline = ascent + (line_h - ascent - descent) / 2.0
            line.setPosition(QPointF(line_x, line_top))
            start = int(line.textStart())
            end = start + int(line.textLength())
            for i in range(start, end):
                ch = text[i]
                if ch.isspace():
                    continue
                x_raw = line.cursorToX(i)
                x1_raw = line.cursorToX(i + 1)
                x0 = float(x_raw[0] if isinstance(x_raw, tuple) else x_raw)
                x1 = float(x1_raw[0] if isinstance(x1_raw, tuple) else x1_raw)
                self._ink_glyphs.append({
                    "ch": ch,
                    "x": line_x + x0,
                    "adv": max(1.0, x1 - x0),
                    "y": line_top,
                    "h": line_h,
                    "baseline": baseline,
                    "order": len(self._ink_glyphs),
                })
            line_top += line_h
        layout.endLayout()
        return self._ink_glyphs

    def _ink_art(self, glyph):
        """返回 (`晕染后的 QImage`, `模糊外扩像素`)，按字形 / 颜色 / 字号缓存。"""
        color = self.palette().color(self.foregroundRole())
        key = (
            glyph["ch"], round(glyph["adv"], 3), round(glyph["h"], 3),
            round(glyph["baseline"], 3), self.font().toString(), color.name(),
        )
        cached = self._ink_art_cache.get(key)
        if cached is not None:
            return cached

        pad = self.PAD
        w = max(1, int(math.ceil(glyph["adv"]))) + pad * 2
        h = max(1, int(math.ceil(glyph["h"]))) + pad * 2
        crisp = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        crisp.fill(Qt.transparent)
        painter = QPainter(crisp)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.setFont(self.font())
        painter.setPen(color)
        painter.drawText(QPointF(float(pad), float(pad) + glyph["baseline"]), glyph["ch"])
        painter.end()

        blur_pad = int(math.ceil(INK_BLUR_RADIUS))
        bw = w + blur_pad * 2
        bh = h + blur_pad * 2
        scene = QGraphicsScene()
        scene.setSceneRect(0.0, 0.0, float(bw), float(bh))
        item = scene.addPixmap(QPixmap.fromImage(crisp))
        item.setPos(float(blur_pad), float(blur_pad))
        effect = QGraphicsBlurEffect()
        effect.setBlurRadius(INK_BLUR_RADIUS)
        effect.setBlurHints(QGraphicsBlurEffect.BlurHint.QualityHint)
        item.setGraphicsEffect(effect)
        blurred = QImage(bw, bh, QImage.Format_ARGB32_Premultiplied)
        blurred.fill(Qt.transparent)
        painter = QPainter(blurred)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        scene.render(painter, QRectF(0.0, 0.0, float(bw), float(bh)),
                     QRectF(0.0, 0.0, float(bw), float(bh)))
        painter.end()
        cached = (blurred, blur_pad)
        self._ink_art_cache[key] = cached
        return cached

    def _paint_ink(self, elapsed_ms: float) -> None:
        glyphs = self._ink_glyphs
        if not glyphs:
            return
        cr = self.contentsRect()
        color = self.palette().color(self.foregroundRole())
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.Antialiasing, True)
            painter.setRenderHint(QPainter.TextAntialiasing, True)
            painter.setFont(self.font())
            painter.setPen(color)
            for glyph in glyphs:
                halo, sharp, spread = _ink_layers_at(glyph["order"], elapsed_ms)
                if halo <= 0.0 and sharp <= 0.0:
                    continue
                x = float(cr.left()) + glyph["x"]
                y = float(cr.top()) + glyph["y"]
                if halo > 0.0:
                    image, blur_pad = self._ink_art(glyph)
                    painter.setOpacity(halo)
                    painter.drawImage(
                        QRectF(x - self.PAD - blur_pad - spread,
                               y - self.PAD - blur_pad - spread,
                               image.width() + spread * 2.0,
                               image.height() + spread * 2.0),
                        image,
                    )
                if sharp > 0.0:
                    painter.setOpacity(sharp)
                    painter.drawText(QPointF(x, y + glyph["baseline"]), glyph["ch"])
        finally:
            painter.end()

    def paintEvent(self, event):
        if (not self._ink_enabled or self._ink_done
                or self.textFormat() == Qt.RichText or not self.text()):
            super().paintEvent(event)
            return
        self._ink_layout()
        now = float(self._ink_clock.elapsed())
        if now >= _ink_total_ms(len(self._ink_glyphs)):
            self.finish_ink()
            super().paintEvent(event)
            return
        if not self._ink_timer.isActive():
            self._ink_timer.start()
        self._paint_ink(now)

class _Bubble(QWidget):
    """聊天气泡：纯圆角文本框（无尾巴）。

    宽度规则（上限由 `ChatView` 按聊天区宽度下发）：
      * 文字**单行装得下**（自然单行宽 ≤ 上限）→ 紧贴文字、一行显示；
      * 装不下 → **撑到上限**再换行，上限 = 聊天区可用宽的一半。
    实际宽度用 `fit_width()` 钉死，不依赖 Qt 对换行文本那条「猜宽度」的 sizeHint
    启发式（那会让长文本只撑到 200px 上下、永远到不了上限）。
    """

    RADIUS = 12             # 圆角半径
    FALLBACK_MAX_W = 400    # 聊天区宽度未知时的兜底上限

    def __init__(self, text, role, parent=None, dim=False, max_width=None, ink=False):
        super().__init__(parent)
        self._role = role  # "assistant"(左) 或 "user"(右)
        self._max_w = int(max_width) if max_width else self.FALLBACK_MAX_W
        self._fit_w = 0     # 已钉下的实际宽度（0 = 还没钉过）
        self._lbl = _InkLabel(text, ink=bool(ink))
        self._lbl.setTextFormat(Qt.PlainText)
        self._lbl.setWordWrap(True)
        self._lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._lbl.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self._lbl.setMaximumWidth(self._max_w)  # fit 之前先按上限兜住
        if role == "assistant":
            color = COLOR_MUTED_GRAY if dim else COLOR_TEXT
            self._lbl.setStyleSheet(f"padding:10px 14px; color:{color}; background:transparent;")
            self._body = QColor(COLOR_INPUT_BG)
        else:
            color = COLOR_MUTED_GRAY if dim else COLOR_BLUE_DARK
            self._lbl.setStyleSheet(f"padding:10px 14px; color:{color}; background:transparent;")
            self._body = QColor(COLOR_BLUE_LIGHT)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self._lbl)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        h = self.height()
        body = QRectF(0, 0, w, h)
        draw_continuous_rect(p, body, self.RADIUS, self._body, None, 0.0)
        p.end()
        super().paintEvent(event)  # 画子 QLabel 文字

    @property
    def role(self) -> str:
        """"assistant"（左）或 "user"（右）。"""
        return self._role

    @property
    def text(self) -> str:
        """气泡里的文字（宽度重算时要用它量自然单行宽）。"""
        return self._lbl.text()

    @property
    def max_width(self) -> int:
        """气泡能撑到的最大宽（= 聊天区可用宽的一半，assistant 已扣头像占位）。"""
        return self._max_w

    @property
    def fit_width_value(self) -> int:
        """当前实际钉下的宽度（0 = 还没钉过、仍按上限兜着）。"""
        return self._fit_w

    def set_max_width(self, width: int):
        """更新「能撑到的上限」（聊天区变宽/变窄时由 `ChatView` 下发）。"""
        width = int(width)
        if width > 0:
            self._max_w = width
            if self._fit_w == 0:      # 尚未 fit，同步把兜底上限也挪过去
                self._lbl.setMaximumWidth(width)

    def fit_width(self, natural_width: int):
        """按「自然单行宽」和「上限」钉出实际宽度。

        `natural_width` 由 `ChatView._natural_width()` 用同款内边距的非换行标签量得。
        """
        width = max(1, min(int(natural_width), self._max_w))
        if width != self._fit_w:
            self._fit_w = width
            self._lbl.setFixedWidth(width)

class _CircleIconButton(QWidget):
    """聊天输入区右下角的圆形切换钮（2026-12-28，v0.13.0；design.md §4.26）。

    自绘 48×48 圆钮：常态主蓝、悬停渐变到深蓝（图标同时放大 1.12）、按下整圆缩 0.94；
    图标纯白。`_icon_progress` 0 = 麦克风、1 = 向上箭头（发送）：
      · p ≤ 0.5 画麦克风，缩放 1-2p（旧图标缩小消失）
      · p > 0.5 画发送箭头，缩放 2p-1（新图标从最小放大）
    两个图标共用一个进度 ⇒ 同一位置交接，不会出现两颗图标同时在屏上叠着。
    """

    SIZE = 48
    HOVER_MS = 150
    ICON_MS = 200
    HOVER_SCALE = 1.12
    PRESS_SCALE = 0.94
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setCursor(Qt.PointingHandCursor)
        self._hover_t = 0.0
        self._hovered = False
        self._pressed = False
        self._icon_mode = False       # False = 麦克风；True = 发送
        self._icon_progress = 0.0     # 0 = 麦克风；1 = 发送
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setDuration(self.HOVER_MS)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hover_anim.valueChanged.connect(self._on_hover_tick)
        self._icon_anim = QVariantAnimation(self)
        self._icon_anim.setDuration(self.ICON_MS)
        self._icon_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._icon_anim.valueChanged.connect(self._on_icon_tick)

    # ---- 状态读取（测试 / 截图用）----

    @property
    def icon_mode(self) -> bool:
        return self._icon_mode

    @property
    def icon_progress(self) -> float:
        return self._icon_progress

    @property
    def hover_t(self) -> float:
        return self._hover_t

    # ---- 动画 ----

    def _animate_hover(self, target: float) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(float(self._hover_t))
        self._hover_anim.setEndValue(float(target))
        self._hover_anim.start()

    def _on_hover_tick(self, value) -> None:
        self._hover_t = float(value)
        self.update()

    def _on_icon_tick(self, value) -> None:
        self._icon_progress = float(value)
        self.update()

    def set_icon_mode(self, on: bool) -> None:
        """切换图标（False = 麦克风，True = 发送），旧图标缩小消失、新图标从最小放大。"""
        target = 1.0 if on else 0.0
        self._icon_mode = bool(on)
        if abs(self._icon_progress - target) < 1e-6:
            return
        self._icon_anim.stop()
        self._icon_anim.setStartValue(float(self._icon_progress))
        self._icon_anim.setEndValue(float(target))
        self._icon_anim.start()

    def finish_animations(self) -> None:
        """把悬停 / 图标切换动画直接落到终值（测试 / 截图用）。"""
        self._hover_anim.stop()
        self._icon_anim.stop()
        self._hover_t = 1.0 if self._hovered else 0.0
        self._icon_progress = 1.0 if self._icon_mode else 0.0
        self.update()

    # ---- 鼠标事件 ----

    def enterEvent(self, event):
        self._hovered = True
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._pressed = False
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._pressed = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            was = self._pressed
            self._pressed = False
            self.update()
            if was and self.rect().contains(event.position().toPoint()):
                self.clicked.emit()
        super().mouseReleaseEvent(event)

    # ---- 绘制 ----

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            cx = self.width() / 2.0
            cy = self.height() / 2.0
            base = min(self.width(), self.height()) / 2.0
            press = self.PRESS_SCALE if self._pressed else 1.0
            radius = base * press
            color = _mix_color(COLOR_BLUE, COLOR_BLUE_HOVER, _clamp01(self._hover_t))
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawEllipse(QPointF(cx, cy), radius, radius)
            icon_scale = (1.0 + (self.HOVER_SCALE - 1.0) * _clamp01(self._hover_t)) * press
            progress = _clamp01(self._icon_progress)
            if progress <= 0.5:
                local = 1.0 - 2.0 * progress
                if local > 0.0:
                    self._paint_mic(p, cx, cy, icon_scale * local)
            else:
                local = 2.0 * progress - 1.0
                if local > 0.0:
                    self._paint_send(p, cx, cy, icon_scale * local)
        finally:
            p.end()

    @staticmethod
    def _icon_pen(p: QPainter, width: float) -> None:
        pen = QPen(QColor(COLOR_WHITE))
        pen.setWidthF(width)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)

    def _paint_mic(self, p: QPainter, cx: float, cy: float, scale: float) -> None:
        """纯白麦克风图标（描边，约 18px 见方）。"""
        p.save()
        try:
            p.translate(cx, cy)
            p.scale(scale, scale)
            self._icon_pen(p, 1.8)
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(-3.2, -9.0, 6.4, 10.6), 3.2, 3.2)
            arc = QRectF(-6.4, -6.2, 12.8, 10.8)
            p.drawArc(arc, 180 * 16, 180 * 16)
            p.drawLine(QPointF(0.0, 4.6), QPointF(0.0, 7.4))
            p.drawLine(QPointF(-4.0, 7.4), QPointF(4.0, 7.4))
        finally:
            p.restore()

    def _paint_send(self, p: QPainter, cx: float, cy: float, scale: float) -> None:
        """纯白发送图标（实心向上箭头：尖顶、两翼、底边内凹；约 16×17px，v0.13.1 改）。"""
        p.save()
        try:
            p.translate(cx, cy)
            p.scale(scale, scale)
            path = QPainterPath()
            path.moveTo(0.0, -8.6)
            path.lineTo(7.2, 7.4)
            path.lineTo(0.0, 3.2)
            path.lineTo(-7.2, 7.4)
            path.closeSubpath()
            self._icon_pen(p, 1.6)
            p.setBrush(QColor(COLOR_WHITE))
            p.drawPath(path)
        finally:
            p.restore()


class ChatInputBar(QWidget):
    """聊天页右下角的浮动输入条（2026-12-28，v0.13.0；design.md §4.26）。

    语音态：只有一颗圆形麦克风钮；点一下 → 图标缩小消失、从最小放大出「发送」箭头，
    同时以按钮为起点**向左**伸出文本框（0 → 目标宽，360ms；左右两侧各留 24px 视觉等距）。
    打字态：输入框为空时点按钮（或按 Esc）切回语音；有文字时点按钮 / 回车 = 发送。
    发送结果由 `on_submit(text)` 返回：True 清空并保持焦点；False 弹顶部提示「角色回复中，请稍候」。
    """

    MARGIN_RIGHT = 24
    MARGIN_BOTTOM = 24
    BUTTON_D = 48
    INPUT_H = 44
    GAP = 8
    INPUT_MIN_W = 120
    EXPAND_MS = 360
    TOAST_MS = 1600
    TOAST_H = 48                  # 与顶部导航栏（标题栏）同高
    TOAST_RADIUS = 12             # 连续曲率圆角（长方形圆角，不是胶囊；v0.13.2）
    TOAST_TEXT = "角色回复中，请稍候"
    PLACEHOLDER = "输入消息…"

    def __init__(self, host):
        super().__init__(host)
        self._host = host
        self._text_mode = False
        self._expand_t = 0.0
        self._target_w = 0
        self.on_mode_change = None    # callable(is_text: bool)
        self.on_submit = None         # callable(text: str) -> bool
        self.setStyleSheet("background:transparent;")
        self._button = _CircleIconButton(self)
        self._button.clicked.connect(self._on_button_clicked)
        self._edit = QLineEdit(self)
        self._edit.setObjectName("chatInput")
        self._edit.RADIUS = 22.0      # 胶囊圆角（SquircleLineEdit 自绘底色 / 边框 / 聚焦色）
        self._edit.setPlaceholderText(self.PLACEHOLDER)
        self._edit.setFixedHeight(self.INPUT_H)
        self._edit.setStyleSheet(
            "QLineEdit#chatInput{background:transparent; border:none; padding:0px 14px; "
            "font-size:13px; color:" + COLOR_TEXT + ";}"
        )
        self._edit.returnPressed.connect(self._on_return_pressed)
        self._edit.installEventFilter(self)
        self._edit.hide()
        self._expand_anim = QVariantAnimation(self)
        self._expand_anim.setDuration(self.EXPAND_MS)
        self._expand_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._expand_anim.valueChanged.connect(self._on_expand_tick)
        self._expand_anim.finished.connect(self._on_expand_finished)
        # 顶部提示（父为聊天页，不随输入条几何裁剪）
        # ★v0.13.2：胶囊（border-radius:24px）改为连续曲率长方形圆角（SquircleLabel 自绘底 +
        #   高 48px 同导航栏）；圆角半径 TOAST_RADIUS=12（< 高的一半 ⇒ 不是胶囊）。
        self._toast = SquircleLabel(
            self.TOAST_TEXT, fill=COLOR_BLUE_LIGHT, radius=self.TOAST_RADIUS, parent=host)
        self._toast.setAlignment(Qt.AlignCenter)
        self._toast.setFixedHeight(self.TOAST_H)
        self._toast.setStyleSheet(
            "background:transparent; color:" + COLOR_BLUE_DARK + "; padding:0px 18px; font-size:12px;"
        )
        self._toast.hide()
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.setInterval(self.TOAST_MS)
        self._toast_timer.timeout.connect(self._toast.hide)
        self.reposition()

    # ---- 只读状态 ----

    @property
    def text_mode(self) -> bool:
        return self._text_mode

    @property
    def button(self) -> _CircleIconButton:
        return self._button

    @property
    def edit(self) -> QLineEdit:
        return self._edit

    @property
    def toast(self) -> QLabel:
        return self._toast

    @property
    def expand_t(self) -> float:
        return self._expand_t

    @property
    def target_width(self) -> int:
        return self._target_w

    # ---- 布局 ----

    def _calc_target_w(self) -> int:
        # 展开到底时左右两侧各留 `MARGIN_RIGHT`（输入框左缘到聊天区左缘 = 按钮右缘到聊天区右缘）
        avail = self._host.width() - 2 * self.MARGIN_RIGHT - self.BUTTON_D - self.GAP
        return max(self.INPUT_MIN_W, avail)

    def reposition(self) -> None:
        """聊天页尺寸变化时重摆（右下角锚定 + 顶部提示居中）。"""
        self._target_w = self._calc_target_w()
        self._layout_children()

    def _layout_children(self) -> None:
        host_w = max(1, self._host.width())
        host_h = max(1, self._host.height())
        if self._target_w <= 0:
            self._target_w = self._calc_target_w()
        w_in = int(round(self._target_w * _clamp01(self._expand_t)))
        gap = self.GAP if w_in > 0 else 0
        total_w = self.BUTTON_D + gap + w_in
        x0 = host_w - self.MARGIN_RIGHT - total_w
        y0 = host_h - self.MARGIN_BOTTOM - self.BUTTON_D
        self.setGeometry(x0, y0, total_w, self.BUTTON_D)
        self._button.setGeometry(w_in + gap, 0, self.BUTTON_D, self.BUTTON_D)
        self._edit.setFixedWidth(w_in)
        self._edit.setGeometry(0, (self.BUTTON_D - self.INPUT_H) // 2, w_in, self.INPUT_H)
        self._edit.setVisible(w_in > 0 and (self._text_mode or self._expand_t > 0.0))
        self._place_toast()

    def _place_toast(self) -> None:
        self._toast.adjustSize()
        x = max(0, (self._host.width() - self._toast.width()) // 2)
        self._toast.move(x, 16)

    # ---- 动画 ----

    def _on_expand_tick(self, value) -> None:
        self._expand_t = float(value)
        self._layout_children()

    def _on_expand_finished(self) -> None:
        if not self._text_mode:
            self._expand_t = 0.0
            self._layout_children()
            self._edit.clear()
            self._edit.hide()

    def finish_animations(self) -> None:
        """把展开 / 收起的动画直接落到终值（测试 / 截图用）。"""
        self._button.finish_animations()
        self._expand_anim.stop()
        self._expand_t = 1.0 if self._text_mode else 0.0
        self._layout_children()

    # ---- 状态切换 ----

    def set_text_mode(self, on: bool, notify: bool = True) -> None:
        on = bool(on)
        if on == self._text_mode:
            return
        self._text_mode = on
        self._button.set_icon_mode(on)
        self._expand_anim.stop()
        self._expand_anim.setStartValue(float(self._expand_t))
        self._expand_anim.setEndValue(1.0 if on else 0.0)
        if on:
            self._edit.clear()
        else:
            self._edit.clear()
            self._toast_timer.stop()
            self._toast.hide()
        self._expand_anim.start()
        self._layout_children()
        if on:
            QTimer.singleShot(0, self._focus_edit)
        if notify and self.on_mode_change is not None:
            self.on_mode_change(on)

    def _focus_edit(self) -> None:
        if self._text_mode:
            self._edit.setFocus()

    # ---- 交互 ----

    def _on_button_clicked(self) -> None:
        if not self._text_mode:
            self.set_text_mode(True)
            return
        text = self._edit.text().strip()
        if not text:
            self.set_text_mode(False)
            return
        self._submit(text)

    def _on_return_pressed(self) -> None:
        text = self._edit.text().strip()
        if text:
            self._submit(text)

    def _submit(self, text: str) -> bool:
        text = (text or "").strip()
        if not text:
            return False
        ok = True
        if self.on_submit is not None:
            ok = bool(self.on_submit(text))
        if ok:
            self._edit.clear()
            # 提交的可能是「切回语音输入」这条指令：输入条已经收起时别再给隐藏的文本框设焦点
            if self._text_mode:
                self._edit.setFocus()
        else:
            self.show_busy_toast()
        return ok

    def show_busy_toast(self) -> None:
        """回复进行中：聊天区上方居中弹提示（1.6s 后自动消失；再触发重新计时）。"""
        self._toast.setText(self.TOAST_TEXT)
        self._place_toast()
        self._toast.show()
        self._toast.raise_()
        self._toast_timer.start(self.TOAST_MS)

    def eventFilter(self, obj, ev):
        if (obj is self._edit and ev.type() == QEvent.KeyPress
                and ev.key() == Qt.Key_Escape):
            if self._text_mode:
                self.set_text_mode(False)
            return True
        return super().eventFilter(obj, ev)


class ChatView(QWidget):
    """聊天气泡列表：角色消息（头像+气泡靠左），我的消息（气泡无头像靠右）。"""

    # ---- 气泡宽度策略：左右各占聊天区的一半，两侧气泡的「内边缘」都落在中线上 ----
    # 上限 = 可用宽 / 2；assistant 行左侧被头像占掉，所以要把它扣掉，
    # 否则它的右边缘会越过中线 46px，与 user 气泡不对称。
    ROW_MARGIN = 20        # 与 `_rows_lay` 的左右外边距保持一致
    AVATAR_W = 36          # 头像直径
    AVATAR_GAP = 10        # 头像与气泡间距
    MIN_BUBBLE_W = 140     # 窗口极窄时的兜底，避免气泡被压成竖条
    BUBBLE_PAD_X = 14      # 气泡左右内边距（与 `_Bubble` 的 QSS padding 保持一致）
    # ---- 「一条回复 = 一个组」的两个竖直间距（2026-10-08 第十八批 `rev62`，用户口径）----
    ROW_GAP = 14           # 不同消息之间（`_rows_lay` 的行间距，保持现状）
    GROUP_GAP = 6          # **同一条回复内**、后续气泡与上一个气泡的间距（缩短为 6px）
    INPUT_RESERVE_BOTTOM = 64   # 聊天页底部给悬浮输入条（按钮 / 文本框）留的空白（v0.13.0）

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBar(_SmoothScrollBar())
        self._container = QWidget()
        self._container.setStyleSheet(('background:' + COLOR_WHITE + ';'))
        self._rows_lay = QVBoxLayout(self._container)
        # 左右外边距必须与 `ROW_MARGIN` 一致（气泡上限是按它算出来的）
        # 底部额外留出 `INPUT_RESERVE_BOTTOM`：悬浮的语音 / 打字切换按钮与文本框不挡住最后一条消息
        self._rows_lay.setContentsMargins(
            self.ROW_MARGIN, 20, self.ROW_MARGIN, 20 + self.INPUT_RESERVE_BOTTOM)
        self._rows_lay.setSpacing(self.ROW_GAP)
        self._rows_lay.addStretch(1)
        self._scroll.setWidget(self._container)
        lay.addWidget(self._scroll)
        # 自动滚动到底：粘底模式下，滚动范围变化即滚到底；用户向上滚则退出粘底、不打扰回看
        self._sticky_bottom = True
        sb = self._scroll.verticalScrollBar()
        sb.valueChanged.connect(self._on_scroll_value_changed)
        sb.rangeChanged.connect(self._on_range_changed)
        # 加载角色头像缓存
        self._avatar_cache = {}
        # 当前「角色回复组」（一条回复的 N 段共用一个组行）——见 `begin_reply_group`。
        # 任何**不属于这一组**的新行（用户消息 / 系统消息 / 思考提示 / 清空）都会把它置 None，
        # 免得一条迟到的 `add_segment` 挂到上一条回复的组里去。
        self._reply_group = None
        self._line_pad_cache = None   # 惰性取一次 Qt 的默认布局外边距，见 `_line_pad`
        # 量「自然单行宽」用：**不换行**的同款标签，它的 sizeHint 就是单行总宽（含内边距）。
        # 直接对气泡标签本身取 sizeHint 不行 —— 换行标签的 sizeHint 走 Qt 的「猜宽度」
        # 启发式（长文本只给 200px 上下），撑不到上限。
        self._measure = QLabel(self)
        self._measure.setWordWrap(False)
        self._measure.setStyleSheet(f"padding:10px {self.BUBBLE_PAD_X}px;")
        self._measure.hide()
        self._measure.ensurePolished()
        self._last_content_w = -1
        # 视口尺寸变化（拖窗口 / 竖向滚动条出现或消失）都要重算气泡宽度
        self._scroll.viewport().installEventFilter(self)
        # 右下角浮动的语音 / 打字切换输入条（悬浮层，不归布局管；位置由 `reposition()` 摆）
        self.input_bar = ChatInputBar(self)
        self.input_bar.raise_()
        self.input_bar.reposition()

    # ---- 气泡宽度 ----

    def _natural_width(self, text: str) -> int:
        """这段文字**单行显示**需要的宽度（含气泡内边距）。"""
        self._measure.setText(text)
        return self._measure.sizeHint().width()

    def _content_width(self) -> int:
        """聊天区实际可用宽（已扣掉左右外边距）。"""
        vw = self._scroll.viewport().width()
        if vw <= 0:
            vw = self.width()  # 尚未布局时退回控件自身宽度
        return max(0, vw - 2 * self.ROW_MARGIN)

    def bubble_max_width(self, role: str) -> int:
        """按角色给出气泡最大宽：用户占右半，角色占左半（扣掉头像占位）。"""
        half = self._content_width() // 2
        if role == "assistant":
            half -= self.AVATAR_W + self.AVATAR_GAP
        return max(self.MIN_BUBBLE_W, half)

    def _fit_bubble(self, bubble: "_Bubble"):
        """把气泡实际该占的宽钉下来：装得下就单行紧贴，装不下就撑到上限再换行。"""
        bubble.set_max_width(self.bubble_max_width(bubble.role))
        bubble.fit_width(self._natural_width(bubble.text))

    def _sync_bubble_widths(self):
        """聊天区宽度变了才重算（拖窗口 / 滚动条出现会高频触发，值没变就别白跑）。"""
        content_w = self._content_width()
        if content_w == self._last_content_w:
            return
        self._last_content_w = content_w
        for b in self._container.findChildren(_Bubble):
            self._fit_bubble(b)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._sync_bubble_widths()
        bar = getattr(self, "input_bar", None)
        if bar is not None:
            bar.reposition()

    def eventFilter(self, obj, ev):
        # 竖向滚动条出现/消失时视口会变窄，气泡宽度要跟着收回来
        if obj is self._scroll.viewport() and ev.type() == QEvent.Resize:
            self._sync_bubble_widths()
        return super().eventFilter(obj, ev)

    def avatar(self, role_key):
        if role_key not in self._avatar_cache:
            self._avatar_cache[role_key] = _load_avatar(role_key, self.AVATAR_W)
        return self._avatar_cache[role_key]

    def add_bubble(self, role: str, name: str, text: str, role_key: str = "",
                   ink=False) -> "_Bubble":
        """role: 'user'(右) 或 'assistant'(左)；返回气泡控件。

        ★这是**单条**行的入口（用户消息 / 系统消息 / 独立一条的角色消息）。一条回复
        分成 N 段时走 `begin_reply_group` + `add_segment`（组内的行间距与头像另有口径）。
        """
        self._reply_group = None      # 新的一行不属于任何组 ⇒ 把组关掉
        row = QHBoxLayout()
        row.setSpacing(self.AVATAR_GAP)  # 头像与气泡间留空隙
        if role == "assistant":
            row.addWidget(self._avatar_label(role_key), 0, Qt.AlignTop)
            bubble = _Bubble(text, role="assistant", ink=ink)
            self._fit_bubble(bubble)   # 定宽后再进布局，第一遍 layout 就是对的
            row.addWidget(bubble, 0, Qt.AlignTop)
            row.addStretch(1)  # 右侧占满，气泡紧贴文字
        else:
            row.addStretch(1)  # 左侧占满，气泡靠右
            bubble = _Bubble(text, role="user", ink=ink)
            self._fit_bubble(bubble)
            row.addWidget(bubble, 0, Qt.AlignTop)
        # 插入到 stretch 之上
        self._append_row(self._wrap(row))
        return bubble

    def _avatar_label(self, role_key: str) -> QLabel:
        """头像那一格（固定 `AVATAR_W` 见方，调用方按顶部对齐摆）。"""
        lbl = QLabel()
        lbl.setPixmap(self.avatar(role_key) if role_key else _load_avatar("", self.AVATAR_W))
        lbl.setFixedSize(self.AVATAR_W, self.AVATAR_W)
        return lbl

    # ---- 角色回复的「组」：一条回复的 N 段共用一个行（2026-10-08 第十八批 `rev62`）----
    # ★为什么做成一个组、而不是每段各插一行：`_rows_lay` 只有**一个**全局 spacing，没法
    #   「上一行 14px、这一行 6px」；把同一条回复装进一个组、组内自己排（VBox spacing 0 +
    #   显式 `addSpacing`）才精确到像素（用户口径：组内 6px，带头像的那行保持原间距）。
    # ★不带头像的段用**等宽占位**（`addSpacing(AVATAR_W + AVATAR_GAP)`）顶出头像那一列 ⇒
    #   气泡左边缘与带头像的那些**严丝合缝对齐**（用户口径「注意气泡左侧要对齐」）。
    def _line_pad(self) -> tuple[int, int]:
        """Qt 给「装进 widget 的布局」的**默认外边距** `(横向, 纵向)`（本机 9 / 9）。

        `add_bubble` 那些**单条行**用的就是这个默认值（没人显式设过），组内的行必须复用它
        —— 不然组里的气泡会比单条行偏左 / 偏上几个像素。

        ★★**不能**建个临时 widget 去 `layout().contentsMargins()` 读：那个值**取决于父窗口**
          （实测：主窗口里的控件 9，没有父的裸控件 11）—— 建临时控件读到的 11 会让每条
          气泡偏右 2px、组首尾各多 2px。`pixelMetric` 就是 `QLayout` 内部算这个默认值的
          同一调用（传 `self` ⇒ 与真行同一个上下文），所以这里直接问它。
        """
        if self._line_pad_cache is None:
            st = self.style()
            self._line_pad_cache = (
                st.pixelMetric(QStyle.PM_LayoutLeftMargin, None, self),
                st.pixelMetric(QStyle.PM_LayoutTopMargin, None, self),
            )
        return self._line_pad_cache

    def begin_reply_group(self, role_key: str, name: str, text: str, *,
                          ink=False) -> "_Bubble":
        """建出**一条角色回复**的组（第 1 段，恒带头像），返回第 1 段的气泡。

        ★`ink` 默认关闭，必须由实时可见路径显式 opt-in；不要按 `role == "assistant"`
          自动开启，否则隐藏窗口 / 其他页期间创建的气泡会在事后第一次绘制时补播动画。
        """
        self._reply_group = None
        col = QVBoxLayout()
        # 组内行的**竖直**外边距被清零了（见 `_seg_line_holder`），所以首尾各补一个
        # `_line_pad()` ⇒ 组与上下两条消息的间距跟**单条行**完全一样（14 + 9 = 23）。
        _pad_v = self._line_pad()[1]
        col.setContentsMargins(0, _pad_v, 0, _pad_v)
        col.setSpacing(0)          # 组内间距**全部**由 `_add_seg_to_col` 显式给（6 / 14）
        bubble = self._add_seg_to_col(col, role_key, text, first=True, ink=ink)
        self._append_row(self._wrap(col))
        self._reply_group = {"col": col, "role_key": role_key}
        return bubble

    def add_segment(self, role_key: str, name: str, text: str, *, ink=False):
        """分次输出：把**下一段**并进当前这条回复的组里（组不在 ⇒ 退化成另起一组）。

        带不带头像、间距多少，全由 `split_reply.segment_avatar` 这一个纯函数说了算 ——
        实时显示与历史重建（`_load_chat_history`）走的是同一份判据，切页后长得一模一样。
        """
        if not str(text or "").strip():
            return None
        group = self._reply_group
        if group is None:
            return self.begin_reply_group(role_key, name, text, ink=ink)
        return self._add_seg_to_col(group["col"], role_key, text, first=False, ink=ink)

    def _seg_line_holder(self, line: QHBoxLayout) -> QWidget:
        """把组内一行的 HBox 装进透明容器，并把**竖直**外边距清 0。

        ★为什么只清竖直：横向那 9px 是**单条行**（`add_bubble`）气泡 x 的来历，组内的行必须
        与它同一个 x；竖直那 9px 会混进组内的 6px 间距里（不清 ⇒ 实测「6px」量出来 25px），
        所以竖向间距**全部**交给 `_add_seg_to_col` 的 `addSpacing` 管。
        """
        line.setContentsMargins(self._line_pad()[0], 0, self._line_pad()[0], 0)
        return self._wrap(line)

    def _avatar_row_gap(self) -> int:
        """**带头像**的那一行与上一行的间距 = **现有的**行间距（用户口径「保持现有间隔」）。

        = `ROW_GAP`(14) + 行内**默认外边距**的上下两个（本机 9×2）= **32**，也就是
        「单条消息与单条消息之间」眼睛看到的那段距离（实测 `base_gap == 32`）。
        ★组内的行把竖直外边距清零了（见 `_seg_line_holder`），所以这里必须**显式补**回来；
          不补的话，中间那条短句会比「两条消息之间」近 18px（看着像被挤在一起）。
        ★组**第 1 行**不用它：那一行的 32 由「`_rows_lay` spacing 14 + 组首/上一行尾的
          两个 `pad`」自然给出来，再加一次就成了 64。
        """
        return self.ROW_GAP + 2 * self._line_pad()[1]

    def _add_seg_to_col(self, col, role_key: str, text: str, *, first: bool,
                        ink: bool = False) -> "_Bubble":
        """组内加**一行**：`[头像或等宽占位][gap][气泡][stretch]`，并补上它上面的间距。

        间距：带头像的那一行 = `_avatar_row_gap()`（= 现有的行间距 32），其余 `GROUP_GAP`(6)。
        ★第 1 行**不加**间距 —— 组与上一条消息之间的 32 由 `_rows_lay` 的 spacing 与组首尾
        的 `pad` 给出来，这里再加一次会翻倍。
        """
        avatar = _segment_avatar(text, first=first)
        if not first:
            col.addSpacing(self._avatar_row_gap() if avatar else self.GROUP_GAP)
        line = QHBoxLayout()
        line.setSpacing(self.AVATAR_GAP)   # 与 `add_bubble` 同款：头像与气泡间留空隙
        if avatar:
            line.addWidget(self._avatar_label(role_key), 0, Qt.AlignTop)
        else:
            # ★占位要含 `AVATAR_GAP`：Qt **不会**在显式 `addSpacing` 与下一项之间再加
            #   layout spacing（实测：只占 `AVATAR_W` ⇒ 气泡跑到 45，比带头像那行少 10px）。
            line.addSpacing(self.AVATAR_W + self.AVATAR_GAP)
        bubble = _Bubble(text, role="assistant", ink=ink)
        self._fit_bubble(bubble)            # 定宽后再进布局，第一遍 layout 就是对的
        if avatar:
            # 头像 36px 比单行气泡（约 35px）高；不补齐的话，多出的 1px 会留在
            # 气泡下沿，下一段的 6px 间距被量成 7px（Rebuild 时字体/换行一变就复现）。
            bubble.setMinimumHeight(self.AVATAR_W)
        line.addWidget(bubble, 0, Qt.AlignTop)
        line.addStretch(1)                  # 右侧占满，气泡紧贴文字
        col.addWidget(self._seg_line_holder(line), 0, Qt.AlignLeft)
        return bubble

    def add_system(self, text: str, link_text: str = "", on_link=None):
        """居中灰字系统消息。

        `link_text` + `on_link`（2026-10-02 新增，用户点三）：把正文里**第一次出现**的
        `link_text` 渲染成一条可点的下划线链接 —— 权限被拒时那条「…去添加」就是它。
        ★**只有传了这两个参数才会有链接**：其余调用点（唤醒提示 / 已执行提示…）走的是
          与以前逐字相同的纯文本路径，样式一个像素都不变。
        ★★别让正文自己带 HTML：`text` / `link_text` 都过 `html.escape`，否则用户可控的
          目录名里一个 `<` 就能把这条消息渲染乱（QLabel 认富文本）。
        """
        self._reply_group = None      # 系统消息不属于任何回复组
        row = QHBoxLayout()
        body = html.escape(str(text))
        has_link = bool(link_text) and on_link is not None
        lbl = QLabel()
        if has_link:
            link = html.escape(str(link_text))
            body += (('<a href="#go" style="color:' + COLOR_BLUE + '; text-decoration:underline;">%s</a>')
                     % link)
        # ★**必须换行**（`_hint_tip` 那条坑的同款）：系统消息不换行时，QLabel 的
        #   `minimumSizeHint` = 整段文字的**单行宽**，会把滚动区 `_container` 的**最小宽**
        #   顶到视口之外；而滚动区是 `widgetResizable=True` + 水平滚动条关闭 → 内容比视口宽
        #   就直接被裁右边，且**加过就不会自己恢复**。靠右的**用户气泡**首当其冲：
        #   右端被裁掉，看起来像「向右偏移、只剩左半截」。
        lbl.setText(body)
        lbl.setTextFormat(Qt.RichText if has_link else Qt.PlainText)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; font-size:12px; padding:6px;'))
        lbl.setAlignment(Qt.AlignCenter)
        if has_link:
            lbl.setOpenExternalLinks(False)      # 交给下面那条回调，别去开浏览器
            lbl.linkActivated.connect(lambda _=None: on_link())
        # ★水平策略设 `Ignored`：让它**不参与最小宽度诉求**（长文本也不能把内容区顶宽）。
        #   注意 `setWordWrap(True)` 会把策略重置成 (Preferred, Preferred, heightForWidth=True)，
        #   所以必须在它**之后**改，并且**只改水平轴**、保留 `heightForWidth` —— 否则换行后
        #   高度按单行算，正文会被纵向裁掉。
        pol = lbl.sizePolicy()
        pol.setHorizontalPolicy(QSizePolicy.Ignored)
        lbl.setSizePolicy(pol)
        # 单条 label 铺满整行（文字靠 `AlignCenter` 居中），不再用两侧 stretch 分摊宽度：
        # 那样长文本只会拿到 1/3 行宽、被挤成一条窄柱。
        row.addWidget(lbl, 1)
        self._append_row(self._wrap(row))
        return lbl

    def show_thinking(self, name: str, role_key: str = ""):
        """显示「头像 + 灰色气泡『xxx 正在思考...』」（AI 思考/合成期间）。"""
        self.hide_thinking()
        self._reply_group = None      # 「正在思考」不属于任何回复组
        row = QHBoxLayout()
        row.setSpacing(self.AVATAR_GAP)
        row.addWidget(self._avatar_label(role_key), 0, Qt.AlignTop)
        bubble = _Bubble(f"{name} 正在思考...", role="assistant", dim=True)
        self._fit_bubble(bubble)
        row.addWidget(bubble, 0, Qt.AlignTop)
        row.addStretch(1)
        self._thinking_row = self._wrap(row)
        self._append_row(self._thinking_row)

    def hide_thinking(self):
        """移除「正在思考...」提示（若有）。"""
        if getattr(self, "_thinking_row", None) is not None:
            row = self._thinking_row
            # 先停止其进入动画，避免动画引用已删除的 widget
            anim = getattr(row, "_row_anim", None)
            if anim is not None:
                anim.stop()
                row._row_anim = None
            row.setParent(None)
            row.deleteLater()
            self._thinking_row = None

    def _wrap(self, layout):
        w = QWidget()
        w.setLayout(layout)
        w.setStyleSheet("background:transparent;")
        return w

    @property
    def follows_latest(self) -> bool:
        """用户是否仍停在最新消息附近（粘底）；向上翻看旧消息时为 False。"""
        return self._sticky_bottom

    def _on_scroll_value_changed(self, value):
        # 用户滚轮/拖动滚动时实时更新粘底状态：靠近底部则粘底，向上离开则不粘底
        sb = self._scroll.verticalScrollBar()
        self._sticky_bottom = (sb.maximum() - value) <= 8

    def _on_range_changed(self, _min, _max):
        # 新增消息导致滚动范围更新（此刻 maximum 已是最终值）；粘底模式下自动滚到最新底部
        if self._sticky_bottom:
            self._scroll.verticalScrollBar().setValue(_max)

    def _append_row(self, wrapped):
        self._rows_lay.insertWidget(self._rows_lay.count() - 1, wrapped)
        # 新对话进入动画：自下而上移动 15px 到目标位置（延迟到 layout 完成后再取目标位置）
        QTimer.singleShot(0, lambda: self._animate_row_in(wrapped))

    def _animate_row_in(self, wrapped):
        # 强制 container 更新到新尺寸 + 重新布局，确保取到正确的目标位置（否则多条消息会重叠）
        self._container.adjustSize()
        self._rows_lay.activate()
        target = wrapped.pos()
        start = QPoint(target.x(), target.y() + 15)
        wrapped.move(start)
        anim = QPropertyAnimation(wrapped, b"pos", wrapped)
        anim.setDuration(200)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.setStartValue(start)
        anim.setEndValue(target)

        def on_finished():
            # 动画结束后强制更新尺寸 + 重新布局，让所有行回到正确位置，消除重叠
            self._container.adjustSize()
            self._rows_lay.activate()

        anim.finished.connect(on_finished)
        anim.start()
        wrapped._row_anim = anim  # 保持引用防 GC

    def clear(self):
        # 移除所有气泡行（保留最后的 stretch）
        self._reply_group = None      # 组就在这些行里，一起没了（引用必须同步清掉）
        while self._rows_lay.count() > 1:
            item = self._rows_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        # 「正在思考」那一行也在这批里被删了，引用必须一起清掉，
        # 否则后续 hide_thinking() 会去操作一个已经销毁的控件。
        self._thinking_row = None
