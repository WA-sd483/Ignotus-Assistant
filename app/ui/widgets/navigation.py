# -*- coding: utf-8 -*-
"""GUI navigation; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_BLACK, COLOR_BLUE, COLOR_BORDER, COLOR_WHITE)

from ..common import *

class _Segment(QWidget):
    """标题栏三等分容器：重写 sizeHint 为 0，配合 stretch 严格均分三段空间。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def sizeHint(self):
        return QSize(0, 32)

    def minimumSizeHint(self):
        return QSize(0, 32)

class _NavGroup(_Segment):
    """三个导航按钮 + 一颗在它们之间移动的白底胶囊。

    ★滑动 = `_liquid_rect`（前缘先走、后缘后跟，中途拉长再收回）；
    ★到达目标后再弹一下 = `_bounce_offset`（向目标方向多走 `BOUNCE_PX` 再回来）。
    """

    RADIUS = 16.0
    SLIDE_MS = 240
    BOUNCE_MS = 140
    BOUNCE_PX = 3.0
    SPACING = 8

    def __init__(self, buttons, parent=None):
        super().__init__(parent)
        self._buttons = list(buttons)
        self._index = 0
        self._rect = QRectF()
        self._src_rect = QRectF()
        self._dst_rect = QRectF()
        self._bounce_dir = 1
        self._active = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(self.SPACING)
        lay.addStretch(1)
        for btn in self._buttons:
            btn._group = self
            lay.addWidget(btn)
        lay.addStretch(1)

        self._slide = QVariantAnimation(self)
        self._slide.setDuration(self.SLIDE_MS)
        self._slide.setEasingCurve(QEasingCurve.Linear)
        self._slide.setStartValue(0.0)
        self._slide.setEndValue(1.0)
        self._slide.valueChanged.connect(self._on_slide)
        self._slide.finished.connect(self._on_slide_done)

        self._bounce = QVariantAnimation(self)
        self._bounce.setDuration(self.BOUNCE_MS)
        self._bounce.setEasingCurve(QEasingCurve.Linear)
        self._bounce.setStartValue(0.0)
        self._bounce.setEndValue(1.0)
        self._bounce.valueChanged.connect(self._on_bounce)
        self._bounce.finished.connect(self._on_bounce_done)

    # ---- 几何 ----

    def _button_rect(self, index: int) -> QRectF:
        return QRectF(self._buttons[index].geometry())

    def _apply(self) -> None:
        """滑块几何变了 → 重画自己，并把裁剪路径同步给三颗按钮（文字换色用）。"""
        self.update()
        if self._rect.isNull() or self._rect.width() <= 0:
            path = QPainterPath()
        else:
            path = continuous_rect_path(self._rect, self.RADIUS)
        for btn in self._buttons:
            local = path.translated(-btn.x(), -btn.y()) if not path.isEmpty() else QPainterPath()
            btn.set_slider_path(local)

    def _snap(self) -> None:
        target = self._button_rect(self._index)
        if target.width() > 0 and target.height() > 0:
            self._rect = QRectF(target)
            self._apply()

    def _stop(self) -> None:
        self._slide.stop()
        self._bounce.stop()
        self._active = False

    # ---- 对外 ----

    def set_index(self, index, animate=True) -> None:
        """把胶囊拨到第 `index` 颗按钮；同一项重复同步不重放动画。"""
        if not self._buttons:
            return
        index = max(0, min(len(self._buttons) - 1, int(index)))
        target = self._button_rect(index)
        same = index == self._index
        self._index = index
        if target.width() <= 0 or target.height() <= 0:
            self._rect = QRectF()
            self._apply()
            return
        if not animate:
            self._stop()
            self._rect = QRectF(target)
            self._apply()
            return
        if same:
            if self._active:
                return
            self._rect = QRectF(target)
            self._apply()
            return
        src = QRectF(self._rect) if not self._rect.isNull() else QRectF(target)
        if src == target:
            self._rect = QRectF(target)
            self._apply()
            return
        self._stop()
        self._src_rect = QRectF(src)
        self._dst_rect = QRectF(target)
        self._bounce_dir = 1 if target.center().x() >= src.center().x() else -1
        self._active = True
        self._slide.start()

    # ---- 动画 ----

    def _on_slide(self, value) -> None:
        self._rect = _liquid_rect(self._src_rect, self._dst_rect, float(value))
        self._apply()

    def _on_slide_done(self) -> None:
        self._rect = QRectF(self._dst_rect)
        self._apply()
        if self.BOUNCE_PX > 0:
            self._bounce.start()
        else:
            self._active = False

    def _on_bounce(self, value) -> None:
        self._rect = QRectF(self._dst_rect).translated(
            _bounce_offset(float(value), self.BOUNCE_PX, self._bounce_dir), 0.0,
        )
        self._apply()

    def _on_bounce_done(self) -> None:
        self._rect = QRectF(self._dst_rect)
        self._active = False
        self._apply()

    # ---- 绘制 ----

    def paintEvent(self, event):
        super().paintEvent(event)
        # 1) hover 底色先铺（在滑块**下面**，滑块跨过去时不会被它盖住）
        for btn in self._buttons:
            if btn.underMouse() and not btn.isChecked():
                paint_continuous_rect(
                    self, QRectF(btn.geometry()), self.RADIUS, COLOR_BLUE, None, 0.0,
                )
        # 2) 选中态白胶囊（可能正处于拉伸 / 平移 / 弹动途中）
        if not self._rect.isNull() and self._rect.width() > 0:
            paint_continuous_rect(
                self, self._rect, self.RADIUS, COLOR_WHITE, None, 0.0,
            )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._active:
            self._snap()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._active:
            self._snap()

class _ShadowBar(QWidget):
    """竖向阴影条：左侧（靠左栏）最深，向右渐变到透明。宽度可调（默认 3px）。"""

    def __init__(self, width: int = 3, parent=None):
        super().__init__(parent)
        self.setFixedWidth(width)

    def paintEvent(self, event):
        p = QPainter(self)
        # 先填充白色背景，避免半透明渐变混合到未初始化的黑底
        p.fillRect(self.rect(), QColor(255, 255, 255))
        p.setRenderHint(QPainter.Antialiasing)
        grad = QLinearGradient(0, 0, self.width(), 0)
        c0 = QColor(0, 0, 0)
        c0.setAlpha(60)  # 左深
        c1 = QColor(0, 0, 0)
        c1.setAlpha(0)   # 右透明
        grad.setColorAt(0.0, c0)
        grad.setColorAt(1.0, c1)
        p.setPen(Qt.NoPen)
        p.setBrush(grad)
        p.drawRect(self.rect())
        p.end()

class _ColorPanel(QFrame):
    """背景色自绘的容器。

    左栏底色需要在「白 ↔ 浅蓝」之间做 260ms 插值。若用 setStyleSheet 改 QSS，
    每一帧都会触发整棵子树的样式重算 + 布局激活，而布局激活会把正在做位移动画的
    子页面 geometry 重置回满尺寸 —— 表现为切换末尾的画面回弹抽搐。改为 paintEvent
    自绘后，改色只是 set_bg() + update()，零样式重算、零布局激活。
    """

    def __init__(self, color, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_StyledBackground, False)  # 底色由 paintEvent 负责
        self._bg = QColor(*color)

    def set_bg(self, color):
        c = QColor(*color)
        if c != self._bg:
            self._bg = c
            self.update()

    def bg_rgb(self):
        return (self._bg.red(), self._bg.green(), self._bg.blue())

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), self._bg)
        p.end()

class _SlideStack(QWidget):
    """页面宿主：手动管理页面显隐与 geometry，替代 QStackedWidget。

    QStackedLayout 在任何一次布局激活时都会把当前页 geometry 重置成满尺寸，
    于是在做「平移入场」动画时会出现「动画设值 → 布局重置 → 动画再设值」的
    逐帧对抗，肉眼看到的就是画面抖动/回弹。这里自己摆放页面即可彻底避免。

    保留 QStackedWidget 的常用接口（addWidget / count / widget / indexOf /
    currentIndex / currentWidget / setCurrentIndex），上层代码无需改动。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("background:transparent;")
        self._pages = []
        self._index = -1
        self._sliding = None   # 正在被动画驱动的页面：动画期间不做满尺寸对齐

    # ---- 接口 ----
    def addWidget(self, w):
        w.setParent(self)
        w.setGeometry(0, 0, self.width(), self.height())
        w.setVisible(False)
        self._pages.append(w)
        if self._index < 0:
            self._index = 0
            w.setGeometry(0, 0, self.width(), self.height())
            w.setVisible(True)
        return len(self._pages) - 1

    def count(self):
        return len(self._pages)

    def widget(self, i):
        return self._pages[i] if 0 <= i < len(self._pages) else None

    def indexOf(self, w):
        try:
            return self._pages.index(w)
        except ValueError:
            return -1

    def currentIndex(self):
        return self._index

    def currentWidget(self):
        return self.widget(self._index)

    def setCurrentIndex(self, i):
        if not 0 <= i < len(self._pages) or i == self._index:
            return
        old = self.currentWidget()
        self._index = i
        new = self._pages[i]
        new.setGeometry(0, 0, self.width(), self.height())
        new.setVisible(True)
        new.raise_()
        if old is not None and old is not new:
            old.setVisible(False)

    # ---- 动画协作 ----
    def begin_slide(self, page):
        """标记 page 交给动画驱动，期间 resizeEvent 不再抢占它的 geometry。"""
        self._sliding = page

    def end_slide(self, page):
        """动画收尾：解锁并对齐到宿主实际尺寸，保证停位精确。"""
        if self._sliding is page:
            self._sliding = None
        page.setGeometry(0, 0, self.width(), self.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        cur = self.currentWidget()
        if cur is not None and cur is not self._sliding:
            cur.setGeometry(0, 0, self.width(), self.height())

class _ToolTip(QLabel):
    """自定义悬浮提示：白底 + 灰边、贴合文字，带自下而上 5px 出现动画、淡出动画。

    ⚠️ **不要退回 Qt 自带的 `QToolTip`**：默认深色 tooltip 在本机会被渲染成一条「黑条」
    （用户明确要求去掉），所以全项目统一用这个自绘控件。当前唯一使用者是左侧悬浮操作按钮
    （`_ActionButton`，悬停 0.6s 出现）。

    📌 历史备注：2026-09-16 曾把「免 UAC」的说明做成**聊天气泡皮肤**（蓝边 + 浅蓝底 +
    深蓝字、280px 钉宽换行）+ `show_above()`（贴控件上方、右端对齐）；同日用户改为
    **只保留确认弹窗**，悬停气泡整体删除，相关代码（换肤参数 / 钉宽换行 / `show_above` /
    `cancel_hide`）一并移除。若将来还要做换行气泡，**高度绝不能用 `heightForWidth()`**
    （QSS 生效前后返回值不一致），改用 `QFontMetrics.boundingRect(...) + 2·pad_y`；
    完整配方见 `design.md` §4.14 与 `devlog/2026-09-16.md` §八 / §九。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.ToolTip | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        # 提示绝不能吃鼠标事件：否则它盖在触发它的控件上会引发 Leave → 自己把自己抖掉
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAlignment(Qt.AlignCenter)
        self._bg = QColor(COLOR_WHITE)
        self._border = QColor(COLOR_BORDER)
        self._radius = 6.0
        # 背景用 paintEvent 绘制（QSS background 在 QLabel 上不可靠）
        self.setStyleSheet(
            ('color:' + COLOR_BLACK + '; padding:4px 8px; font-size:12px; background:transparent;')
        )
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)
        self._op_anim = QPropertyAnimation(self._effect, b"opacity", self)
        self._op_anim.setDuration(200)
        self._op_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._pos_anim = QPropertyAnimation(self, b"pos", self)
        self._pos_anim.setDuration(200)
        self._pos_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)
        self.hide()

    def paintEvent(self, event):
        # 画底 + 边 + 连续曲率文本框
        p = QPainter(self)
        draw_continuous_rect(
            p, QRectF(self.rect()), self._radius, self._bg, self._border, 1.0,
        )
        p.end()
        super().paintEvent(event)  # 画文字

    def _clamp(self, pos, size):
        """把提示拉回屏幕内（贴近屏幕边缘时不至于露到屏幕外）。"""
        scr = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        if scr is None:
            return pos
        a = scr.availableGeometry()
        x = min(max(pos.x(), a.left() + 8), a.right() - size.width() - 8)
        y = min(max(pos.y(), a.top() + 8), a.bottom() - size.height() - 8)
        return QPoint(x, y)

    def _present(self, target):
        """从 target 下移 5px、全透明处，自下而上淡入到位。"""
        self.move(target.x(), target.y() + 5)
        self._effect.setOpacity(0.0)
        self.show()
        self._pos_anim.stop()
        self._pos_anim.setStartValue(QPoint(target.x(), target.y() + 5))
        self._pos_anim.setEndValue(target)
        self._op_anim.stop()
        self._op_anim.setStartValue(0.0)
        self._op_anim.setEndValue(1.0)
        self._pos_anim.start()
        self._op_anim.start()

    def show_text(self, anchor: QPoint, text: str):
        """anchor 为按钮左下角全局坐标，提示显示在其左下角下方。"""
        self.setText(text)
        self.adjustSize()  # 文字与边框一起确定尺寸，避免先空白后撑大的闪烁
        target = QPoint(anchor.x() - 5, anchor.y() + 8)  # 按钮左下角（左移 5px、下移 8px）
        self._present(self._clamp(target, self.size()))

    def fade_out(self):
        """淡出（不平移），动画结束后隐藏。"""
        self._hide_timer.stop()
        self._op_anim.stop()
        self._op_anim.setStartValue(self._effect.opacity())
        self._op_anim.setEndValue(0.0)
        self._op_anim.start()
        self._hide_timer.start(200)

    def hide_now(self):
        """立即隐藏（无动画）。"""
        self._op_anim.stop()
        self._pos_anim.stop()
        self._hide_timer.stop()
        self._effect.setOpacity(0.0)
        self.hide()

class _SmoothScrollBar(QScrollBar):
    """带 0.2s hover 颜色渐变的胶囊形滚动条。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hover = 0.0  # 0=默认 #DCDCDC，1=hover #C9C9C9
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(200)
        self._anim.valueChanged.connect(self._apply)
        self._apply(0.0)

    def _apply(self, t):
        self._hover = float(t)
        r = int(220 + (201 - 220) * t)  # #DC → #C9
        g = int(220 + (201 - 220) * t)
        b = int(220 + (201 - 220) * t)
        self.setStyleSheet(
            "QScrollBar:vertical { background:transparent; width:8px; margin:0px; }"
            f"QScrollBar::handle:vertical {{ background:rgb({r},{g},{b}); border-radius:4px; min-height:30px; }}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0px; width:0px; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background:transparent; }"
        )

    def paintEvent(self, e):  # noqa: N802 (Qt 命名)
        """**没有滚动量时整条不画。**

        `_panel_scroll` 把滚动条策略钉成 `AlwaysOn`（防卡片右边框跳变），短页面
        （`maximum() <= minimum()`）下 Qt 会画一根占满全高的滑块 —— 那就是一条常驻灰柱。
        直接 return 即可：滑块 / 轨道在 QSS 里都是 `background:transparent`，非不透明子控件
        的底由父级（白色面板）透出来，不会有残影。
        """
        if self.maximum() <= self.minimum():
            return
        super().paintEvent(e)

    def enterEvent(self, e):
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(1.0)
        self._anim.start()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(0.0)
        self._anim.start()
        super().leaveEvent(e)

class _HoverRow:
    """行 hover 渐变（白 → 淡蓝）的公共实现：4 个行类共用同一套 `enterEvent` / `leaveEvent`。

    ★子类必须：① 在 `__init__` 里把 `self._hover` 置 0；② 用 `_make_hover_anim(...)`
    建好 `self._hover_anim`；③ 提供 `_apply_bg(t)`（把 hover 强度落到样式表上）。
    `super()` 沿 MRO 走到后面的 QFrame / QWidget —— 与原先「各自直接继承 QFrame」同一条路。
    """

    def _make_hover_anim(self, duration=200):
        """`_hover` 的 0↔1 渐变：`valueChanged` 直接喂给 `_apply_bg(t)`。"""
        anim = QVariantAnimation(self)
        anim.setDuration(duration)
        anim.valueChanged.connect(self._apply_bg)
        return anim

    def _set_surface(self, fill, border=None, radius=10.0, *, round_top=None,
                     round_bottom=None):
        """记录连续曲率底色 / 边框；`paintEvent` 用它覆盖 QSS 的普通圆角。"""
        self._surface_fill = QColor(fill)
        self._surface_border = QColor(border) if border is not None else None
        if isinstance(radius, (tuple, list)):
            self._surface_radii = tuple(float(v) for v in radius)
        else:
            r = float(radius)
            # ★三态：两个关键字都不传 = 独立卡片，四角全圆；只要传了任意一个 =
            #   合并列表的行，按 True 的边裁角（连传两个 False 也意味着四角全方）。
            #   不能把“未传”和“显式 False”混为一谈，否则 flat 中间行会被误变圆角。
            if round_top is None and round_bottom is None:
                self._surface_radii = (r, r, r, r)
            else:
                top = bool(round_top)
                bottom = bool(round_bottom)
                self._surface_radii = (
                    r if top else 0.0,
                    r if top else 0.0,
                    r if bottom else 0.0,
                    r if bottom else 0.0,
                )
        self.update()

    def paintEvent(self, event):
        # 先让 QFrame 画完（QSS 背景也已在 paintEvent 之前落过一次），再用连续曲率
        # 覆盖掉普通圆角；子控件仍由 Qt 在本函数返回后绘制。
        super().paintEvent(event)
        fill = getattr(self, "_surface_fill", None)
        if fill is None:
            return
        paint_continuous_rect(
            self, QRectF(self.rect()), self._surface_radii,
            fill, getattr(self, "_surface_border", None),
            1.0 if getattr(self, "_surface_border", None) is not None else 0.0,
        )

    def set_round_bottom(self, flag=True):
        """标记为内容区末行：底部圆角，与外框圆角对齐（否则 hover 色块会顶出圆角）。"""
        self._round_bottom = bool(flag)
        self._apply_bg(self._hover)

    def enterEvent(self, e):
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(1.0)
        self._hover_anim.start()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(0.0)
        self._hover_anim.start()
        super().leaveEvent(e)
