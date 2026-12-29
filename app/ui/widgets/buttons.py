# -*- coding: utf-8 -*-
"""GUI buttons; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_BLUE, COLOR_BLUE_HOVER, COLOR_BLUE_LIGHT, COLOR_BLUE_SOFT, COLOR_BORDER, COLOR_CANCEL_HOVER, COLOR_DANGER, COLOR_DANGER_BG, COLOR_TEXT_MUTED, COLOR_TEXT_SUBTLE, COLOR_WHITE)

from ..common import *

class QPushButton(_QPushButton):
    """连续曲率按钮：底色 / 边框自绘，文字与图标仍由 QPushButton 画。

    ★只接管「有明确皮肤映射」的按钮（outlineBtn / confirmBtn / navBtn ...）；
      圆形头像按钮、问号按钮与窗口控制按钮仍走原 QSS（圆 / 直角不能被掰成方角）。
    """

    _SURFACE_MARK = "/* ignotus-squircle-surface */"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._squircle_ready = True

    def setObjectName(self, name):  # noqa: N802 (Qt 命名)
        super().setObjectName(name)
        if getattr(self, "_squircle_ready", False):
            self._ensure_surface_qss()

    def setStyleSheet(self, qss):  # noqa: N802 (Qt 命名)
        _QPushButton.setStyleSheet(self, qss)
        if getattr(self, "_squircle_ready", False):
            self._ensure_surface_qss()

    def showEvent(self, event):  # noqa: N802 (Qt 命名)
        self._ensure_surface_qss()
        super().showEvent(event)

    def enterEvent(self, event):  # noqa: N802 (Qt 命名)
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):  # noqa: N802 (Qt 命名)
        super().leaveEvent(event)
        self.update()

    def _surface(self):
        """返回 (fill, border, radius)；`None` = 这个按钮不参与连续曲率映射。"""
        name = self.objectName()
        hover = self.underMouse() and self.isEnabled()
        down = self.isDown() and self.isEnabled()
        disabled = not self.isEnabled()
        checked = self.isCheckable() and self.isChecked()
        if name == "confirmBtn":
            return (COLOR_BLUE_HOVER if (hover or down) else COLOR_BLUE, None, 8.0)
        if name == "cancelBtn":
            fill = COLOR_CANCEL_HOVER if (hover or down) and not disabled else None
            return (fill, COLOR_BORDER, 8.0)
        if name == "outlineBtn":
            fill = COLOR_BLUE_LIGHT if (hover or down) and not disabled else None
            return (fill, COLOR_BORDER if disabled else COLOR_BLUE, 8.0)
        if name == "dangerBtn":
            fill = COLOR_DANGER_BG if (hover or down) and not disabled else None
            return (fill, COLOR_DANGER, 8.0)
        if name == "presetViewBtn":
            return (COLOR_BLUE_HOVER if (hover or down) else COLOR_BLUE, None, 8.0)
        if name == "navBtn":
            if checked:
                return (COLOR_WHITE, COLOR_WHITE, 16.0)
            if hover or down:
                return (COLOR_BLUE, None, 16.0)
            return (None, None, 16.0)
        if name == "leftNavBtn":
            if checked:
                return (COLOR_BLUE, None, 15.0)
            if hover or down:
                return (COLOR_BLUE_LIGHT, None, 15.0)
            return (None, None, 15.0)
        if name == "leftSubNavBtn":
            # 设置区「记忆管理」下的子菜单（记忆 / 整理 / 遗忘）：
            # 选中**只让字体变粗**（2026-12-20 用户口径；颜色与未选中相同、常态不铺底色）；
            # 鼠标悬停时**不论选中与否**都是浅蓝底（不再用蓝色底）。
            if hover or down:
                return (COLOR_BLUE_LIGHT, None, 12.0)
            return (None, None, 12.0)
        if name == "floatActionBtn":
            return (COLOR_BLUE_SOFT if (hover or down) else COLOR_BLUE_LIGHT, None, 8.0)
        return None

    def _surface_qss(self, name: str) -> str:
        color = {
            "outlineBtn": COLOR_BLUE,
            "cancelBtn": COLOR_TEXT_MUTED,
            "confirmBtn": COLOR_WHITE,
            "dangerBtn": COLOR_DANGER,
            "presetViewBtn": COLOR_WHITE,
        }.get(name)
        rules = [f"QPushButton#{name}{{background:transparent; border:none;"
                 + (f" color:{color};" if color else "") + "}"]
        if name == "outlineBtn":
            rules.append(('QPushButton#outlineBtn:disabled{color:' + COLOR_TEXT_SUBTLE + ';}'))
        if name in ("navBtn", "leftNavBtn", "floatActionBtn"):
            rules.insert(0, "QPushButton{background:transparent; border:none;}")
        return "\n".join(rules)

    def _ensure_surface_qss(self):
        surface = self._surface()
        if surface is None:
            return
        qss = self.styleSheet()
        if self._SURFACE_MARK in qss:
            return
        name = self.objectName()
        extra = self._surface_qss(name)
        _QPushButton.setStyleSheet(self, (qss + "\n" if qss else "") + self._SURFACE_MARK + "\n" + extra)

    def paintEvent(self, event):  # noqa: N802 (Qt 命名)
        surface = self._surface()
        if surface is not None:
            fill, border, radius = surface
            paint_continuous_rect(
                self, QRectF(self.rect()), radius,
                fill, border, 1.0 if border is not None else 0.0,
            )
        super().paintEvent(event)

class _SpinnerButton(QPushButton):
    """**带转圈加载**的按钮（自检进行中显示；2026-10-06 用户口径，见 design.md §4.21）。

    Qt 的按钮里塞不下子控件（布局会跟 QSS 打架），所以转圈**自绘**在 `paintEvent` 里：
    先让基类照常画 QSS 皮肤与文字，再在文字左侧那 12px 里画一段圆弧。文字右移靠
    `padding-left`（**只在转动时加、停下即撤**），不重排、不换字体。

    - 禁用态的字色 / 描边按项目口径降成 `#94A3B8` / `#CBD5E1`（与 `_setting_outline_button`
      的 `:disabled` 同一档）—— 「这个按钮现在按不动」这件事得看得见。
    - 转圈也用 `#94A3B8`：它是「忙」的指示，不该抢主色。
    """

    TICK_MS = 60         # 每帧 60ms
    STEP_DEG = 30        # 每帧 30° ⇒ 一圈 720ms
    SPAN_DEG = 100       # 圆弧张角（画一段弧，不是整圈 —— 整圈看不出来在转）
    RADIUS = 6           # 半径 6px ⇒ 直径 12px
    PEN_W = 2
    LEFT = 11            # 圆心距左边缘
    PAD_LEFT = 24        # 转动时给文字让出的位置

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self._deg = 0
        self._timer = QTimer(self)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self._tick)

    def is_spinning(self) -> bool:
        return self._timer.isActive()

    def start_spin(self):
        """开始转（同时把文字右移给转圈让位）。**幂等**：重复调用不会重置相位。"""
        if not self._timer.isActive():
            self._deg = 0
            self._timer.start()
        self._apply_spin_style(True)

    def stop_spin(self):
        self._timer.stop()
        self._apply_spin_style(False)

    def _apply_spin_style(self, on):
        """转动时给自己补两条规则（`padding-left` + 禁用色）。

        ★只写**这两条**：底色 / 描边 / 常态字色仍旧吃祖先那几条 QSS —— Qt 把祖先与自身的
          样式表**按属性合并**，不是用自己这张表把祖先那张整个顶掉。
        """
        self.setStyleSheet(
            ("QPushButton{padding-left:%dpx;}" % self.PAD_LEFT
             + ('QPushButton:disabled{color:' + COLOR_TEXT_SUBTLE + '; border-color:' + COLOR_BORDER + ';}'))
            if on else ""
        )
        self.update()

    def _tick(self):
        self._deg = (self._deg + self.STEP_DEG) % 360
        self.update()

    def paintEvent(self, e):
        super().paintEvent(e)
        if not self._timer.isActive():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = self.RADIUS
        cy = self.height() / 2.0
        box = QRectF(self.LEFT - r, cy - r, 2 * r, 2 * r)
        p.setPen(QPen(QColor(COLOR_TEXT_SUBTLE), self.PEN_W, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(box, -self._deg * 16, -self.SPAN_DEG * 16)
        p.end()

class _NavButton(QPushButton):
    """顶部导航按钮：**只画文字**；白底胶囊与滑动由 `_NavGroup` 统一负责。

    ★文字必须**先画白、再裁剪到滑块里画蓝**：滑块跨过某个字时，这个字会一半白一半蓝，
      即用户要的「字体颜色按滑块边界实时变化」。
    """

    RADIUS = 16.0
    BASE_INK = COLOR_WHITE
    ON_INK = COLOR_BLUE

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._slider_path = QPainterPath()
        self._group = None

    def set_slider_path(self, path: QPainterPath) -> None:
        self._slider_path = path
        self.update()

    def enterEvent(self, event):
        super().enterEvent(event)
        if self._group is not None:
            self._group.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self._group is not None:
            self._group.update()

    def paintEvent(self, event):
        text = self.text()
        if not text:
            return
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.TextAntialiasing, True)
            p.setFont(self.font())
            rect = QRectF(self.rect())
            p.setPen(QColor(self.BASE_INK))
            p.drawText(rect, Qt.AlignCenter, text)
            if not self._slider_path.isEmpty():
                p.save()
                p.setClipPath(self._slider_path)
                p.setPen(QColor(self.ON_INK))
                p.drawText(rect, Qt.AlignCenter, text)
                p.restore()
        finally:
            p.end()

class _ActionButton(QPushButton):
    """悬浮操作按钮：hover 0.6s 后显示提示；点击立即消失；移出淡出。"""

    def __init__(self, icon_path, tip, parent=None):
        super().__init__(parent)
        self._tip = tip
        self.setObjectName("floatActionBtn")
        self.setIcon(QIcon(icon_path))
        self.setIconSize(QSize(20, 20))
        self.setFixedSize(36, 36)
        self.setStyleSheet(
            "QPushButton{background:transparent; border:none; border-radius:8px;}"
        )
        self._tooltip = _ToolTip(parent)
        # 悬停 0.6s 后再显示提示
        self._show_timer = QTimer(self)
        self._show_timer.setSingleShot(True)
        self._show_timer.timeout.connect(self._show_tooltip)

    def _show_tooltip(self):
        anchor = self.mapToGlobal(self.rect().bottomLeft())
        self._tooltip.show_text(anchor, self._tip)

    def enterEvent(self, e):
        super().enterEvent(e)
        self._show_timer.start(600)  # 悬停 0.6s 再出现

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self._show_timer.stop()  # 取消待显示
        self._tooltip.fade_out()  # 移出淡出

    def mousePressEvent(self, e):
        self._show_timer.stop()  # 取消待显示
        self._tooltip.hide_now()  # 点击立即消失
        super().mousePressEvent(e)

class _ScrollTopButton(QPushButton):
    """面板标题行里的「回到顶部」：滚过一定距离才淡入，点击 0.3s 平滑滚回顶部。

    - **显隐**：停在顶部（`value < SHOW_AT`）时收起，往下滚动超过 `SHOW_AT` 后淡入。
    - **不顶动邻居**：它排在标题行 `addStretch(1)` 的**右侧**（在「恢复默认」左边），
      所以隐藏 / 出现都不会让「恢复默认」左右移动 —— 不需要靠"永远占位"来防抖。
    - **回顶**：`QVariantAnimation` 逐帧写 `QScrollBar.value`（300ms OutCubic）。
      起点取**当前值**，连点两次不会先跳回上一次的起点。
    """

    SHOW_AT = 40      # 往下滚过这么多像素才出现
    FADE_MS = 200     # 淡入淡出时长（与分组「添加按钮」同一套）
    SCROLL_MS = 300   # 回到顶部的滚动时长（用户指定 0.3s）

    def __init__(self, scroll: QScrollArea, parent=None):
        super().__init__("回到顶部", parent)
        self.setObjectName("outlineBtn")          # 与「恢复默认」同款蓝色镂空
        self.setCursor(Qt.PointingHandCursor)
        self._scroll = scroll
        self._bar = scroll.verticalScrollBar()

        self._eff = QGraphicsOpacityEffect(self)
        self._eff.setOpacity(0.0)
        self.setGraphicsEffect(self._eff)
        self._fade = QPropertyAnimation(self._eff, b"opacity", self)
        self._fade.setDuration(self.FADE_MS)
        self._fade.finished.connect(self._on_fade_done)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(self.SCROLL_MS)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._apply_scroll)

        self._want_visible = False
        self.setVisible(False)                    # 初始在顶部 → 不显示
        self.clicked.connect(self.scroll_to_top)
        self._bar.valueChanged.connect(self._sync_visible)
        self._sync_visible(animate=False)

    # ---- 显隐 ----

    def _sync_visible(self, _value=None, animate=True):
        self.set_shown(self._bar.value() >= self.SHOW_AT, animate=animate)

    def set_shown(self, visible: bool, animate: bool = True):
        visible = bool(visible)
        if visible == self._want_visible and self.isVisible() == visible:
            return
        self._want_visible = visible
        self._fade.stop()        # stop 不触发 finished，不会误隐藏
        if not animate:
            self._eff.setOpacity(1.0 if visible else 0.0)
            self.setVisible(visible)
            return
        if visible:
            self.setVisible(True)   # 先可见再淡入
        self._fade.setStartValue(self._eff.opacity())
        self._fade.setEndValue(1.0 if visible else 0.0)
        self._fade.start()

    def _on_fade_done(self):
        """淡出结束后真正隐藏（否则透明按钮仍占位、仍可点击）。"""
        if not self._want_visible:
            self.setVisible(False)

    def is_shown(self) -> bool:
        """逻辑上是否处于「显示」状态（测试用；不等同于 isVisible）。"""
        return bool(self._want_visible)

    # ---- 回顶 ----

    def scroll_to_top(self):
        self._anim.stop()
        self._anim.setStartValue(self._bar.value())
        self._anim.setEndValue(self._bar.minimum())
        self._anim.start()

    def _apply_scroll(self, value):
        self._bar.setValue(int(value))
