"""连续曲率（squircle / 超椭圆）圆角路径与轻量控件。

普通 `drawRoundedRect()` 的四个角是圆弧：直线 → 圆弧的接缝处曲率会**突然**从 0
跳到 1/r。连续曲率把这一段改成超椭圆（默认 n=4），曲率过渡更平缓，视觉上不再
像一块「被刀切过的直角板」。

本模块只负责**形状**；颜色仍由各控件 / QSS 决定。所有圆角矩形都应当走
`continuous_rect_path()` / `draw_continuous_rect()`，不要退回 `drawRoundedRect()`。
控件自己的 `paintEvent` 里只画一块底色 / 边框时，优先用 `paint_continuous_rect(self, ...)`：
它负责开关 painter，异常路径也不会把 `QPainter` 漏在控件上。
"""
from __future__ import annotations
from .ui.theme import (COLOR_BLUE, COLOR_BLUE_BORDER, COLOR_BLUE_LIGHT, COLOR_BORDER, COLOR_INPUT_BG, COLOR_TEXT, COLOR_WHITE)

import math

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QLabel, QLineEdit, QMenu

DEFAULT_EXPONENT = 4.0


def _normalized_radii(rect: QRectF, radius) -> tuple[float, float, float, float]:
    """把标量 / 四元组半径夹到合法范围（相邻两角不能在同一侧边重叠）。"""
    if isinstance(radius, (int, float)):
        radii = [float(radius)] * 4
    else:
        radii = [float(v) for v in radius]
        if len(radii) != 4:
            raise ValueError("radius 必须是标量或 (tl, tr, br, bl) 四元组")
    w = max(0.0, rect.width())
    h = max(0.0, rect.height())
    limit = min(w, h) / 2.0
    radii = [max(0.0, min(v, limit)) for v in radii]
    tl, tr, br, bl = radii
    factors = []
    if w > 0:
        factors.extend([w / (tl + tr) if tl + tr > w else 1.0,
                        w / (bl + br) if bl + br > w else 1.0])
    if h > 0:
        factors.extend([h / (tl + bl) if tl + bl > h else 1.0,
                        h / (tr + br) if tr + br > h else 1.0])
    scale = min(factors) if factors else 1.0
    if scale < 1.0:
        radii = [v * scale for v in radii]
    return tuple(radii)


def _append_corner(path: QPainterPath, cx: float, cy: float,
                   rx: float, ry: float, kind: str,
                   steps: int, power: float) -> None:
    """从当前切点沿超椭圆走到本角另一个切点（不重复起点）。"""
    for i in range(1, steps + 1):
        phi = (math.pi / 2.0) * i / steps
        # ★先夹到 [0,1] 再取幂：浮点误差会让最后一个采样点的 cos(π/2) 变成极小的
        #   负数（实测 r=6 → steps=13 时为 -1.6e-16），负底数开 0.5 次方得到复数，
        #   整个 paintEvent 抛 TypeError → painter 卡在异常路径上 → 控件整块不绘制。
        s = max(0.0, min(1.0, math.sin(phi))) ** power
        c = max(0.0, min(1.0, math.cos(phi))) ** power
        if kind == "tr":
            x, y = cx + rx * s, cy - ry * c
        elif kind == "br":
            x, y = cx + rx * c, cy + ry * s
        elif kind == "bl":
            x, y = cx - rx * s, cy + ry * c
        else:  # tl
            x, y = cx - rx * c, cy - ry * s
        path.lineTo(x, y)


def continuous_rect_path(rect, radius, *, exponent: float = DEFAULT_EXPONENT) -> QPainterPath:
    """构造连续曲率圆角矩形路径。

    `radius` 可以是标量，也可以是 `(左上, 右上, 右下, 左下)`；后续用于
    `_HeadFrame` / 合并分组的首末行这类「只有某两个角是圆角」的部件。
    """
    r = QRectF(rect)
    path = QPainterPath()
    if r.width() <= 0 or r.height() <= 0:
        return path
    tl, tr, br, bl = _normalized_radii(r, radius)
    n = max(2.0, float(exponent))
    power = 2.0 / n

    def steps_for(a: float, b: float) -> int:
        return max(6, min(28, int(math.ceil(max(a, b) * 1.5)) + 4))

    left, top, right, bottom = r.left(), r.top(), r.right(), r.bottom()
    path.moveTo(left + tl, top)
    path.lineTo(right - tr, top)
    if tr > 0:
        _append_corner(path, right - tr, top + tr, tr, tr, "tr",
                       steps_for(tr, tr), power)
    path.lineTo(right, bottom - br)
    if br > 0:
        _append_corner(path, right - br, bottom - br, br, br, "br",
                       steps_for(br, br), power)
    path.lineTo(left + bl, bottom)
    if bl > 0:
        _append_corner(path, left + bl, bottom - bl, bl, bl, "bl",
                       steps_for(bl, bl), power)
    path.lineTo(left, top + tl)
    if tl > 0:
        _append_corner(path, left + tl, top + tl, tl, tl, "tl",
                       steps_for(tl, tl), power)
    path.closeSubpath()
    return path


def draw_continuous_rect(painter: QPainter, rect, radius,
                         fill=None, border=None, border_width: float = 1.0,
                         *, exponent: float = DEFAULT_EXPONENT) -> None:
    """在当前 painter 上画一块连续曲率圆角矩形（填充 + 可选描边）。"""
    r = QRectF(rect)
    if r.width() <= 0 or r.height() <= 0:
        return
    inset = max(0.0, float(border_width)) / 2.0 if border is not None else 0.0
    shape = r.adjusted(inset, inset, -inset, -inset)
    path = continuous_rect_path(shape, radius, exponent=exponent)
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    if fill is not None:
        painter.fillPath(path, QColor(fill))
    if border is not None and border_width > 0:
        pen = QPen(QColor(border), float(border_width))
        pen.setJoinStyle(Qt.RoundJoin)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
    painter.restore()


def paint_continuous_rect(widget, rect, radius, fill=None, border=None,
                          border_width: float = 1.0, *,
                          exponent: float = DEFAULT_EXPONENT) -> None:
    """在控件自己的 `paintEvent` 里铺一块连续曲率矩形（painter 由本函数开关）。

    ★**异常也保证 `end()`**：`paintEvent` 里若把 `QPainter` 漏在异常路径上，traceback
    会持有它的引用，Qt 会报 `QBackingStore::endPaint() called with active painter`，
    并且该控件的**子控件不再绘制**（2026-11-21：`_SideSwitch` 的 r=6 路径曾整块空白）。
    """
    painter = QPainter(widget)
    try:
        draw_continuous_rect(painter, rect, radius, fill, border, border_width,
                             exponent=exponent)
    finally:
        painter.end()


class SquircleFrame(QFrame):
    """带连续曲率底色 / 边框的 QFrame；QSS 仍可保留（用于布局与测试口径）。"""

    def __init__(self, fill=COLOR_WHITE, border=COLOR_BORDER, radius=10.0,
                 border_width=1.0, parent=None):
        super().__init__(parent)
        self._surface_fill = QColor(fill) if fill is not None else None
        self._surface_border = QColor(border) if border is not None else None
        self._surface_radius = radius
        self._surface_border_width = float(border_width)

    def set_surface(self, fill=None, border=None, radius=None, border_width=None):
        if fill is not None:
            self._surface_fill = QColor(fill)
        if border is not None:
            self._surface_border = QColor(border)
        if radius is not None:
            self._surface_radius = radius
        if border_width is not None:
            self._surface_border_width = float(border_width)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._surface_fill is not None or self._surface_border is not None:
            paint_continuous_rect(
                self, QRectF(self.rect()), self._surface_radius,
                self._surface_fill, self._surface_border,
                self._surface_border_width,
            )


class SquircleLabel(QLabel):
    """带连续曲率底色的 QLabel（状态胶囊等）。"""

    def __init__(self, text="", fill=COLOR_BLUE_LIGHT, border=None, radius=10.0,
                 border_width=1.0, parent=None):
        super().__init__(text, parent)
        self._surface_fill = QColor(fill) if fill is not None else None
        self._surface_border = QColor(border) if border is not None else None
        self._surface_radius = radius
        self._surface_border_width = float(border_width)

    def paintEvent(self, event):
        paint_continuous_rect(
            self, QRectF(self.rect()), self._surface_radius,
            self._surface_fill, self._surface_border, self._surface_border_width,
        )
        super().paintEvent(event)


class SquircleLineEdit(QLineEdit):
    """项目统一文本框：底色 / 边框自绘，内部文字仍交给 QLineEdit。"""

    RADIUS = 15.0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setStyleSheet(
            ('QLineEdit{background:transparent; border:none; padding:6px 12px; color:' + COLOR_TEXT + ';}')
        )

    def paintEvent(self, event):
        border = COLOR_BLUE if self.hasFocus() else COLOR_BLUE_BORDER
        if not self.isEnabled():
            border = COLOR_BORDER
        paint_continuous_rect(
            self, QRectF(self.rect()), self.RADIUS,
            COLOR_INPUT_BG, border, 1.0,
        )
        super().paintEvent(event)


class SquircleMenu(QMenu):
    """浅色菜单：面板与选中项都走连续曲率。"""

    RADIUS = 8.0
    ITEM_RADIUS = 6.0
    FILL = COLOR_WHITE
    BORDER = COLOR_BLUE_LIGHT
    SELECTED = COLOR_BLUE_LIGHT
    _SURFACE_MARK = "/* ignotus-squircle-menu */"
    _SURFACE_QSS = (
        "QMenu{background:transparent; border:none;}"
        "QMenu::item{background:transparent;}"
        "QMenu::item:selected{background:transparent;}"
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self._ensure_surface_qss()

    def setStyleSheet(self, qss):  # noqa: N802 (Qt 命名)
        QMenu.setStyleSheet(self, qss)
        self._ensure_surface_qss()

    def _ensure_surface_qss(self):
        """把 QSS 的矩形 / 普通圆角背景让出来，面板改由 `paintEvent` 自绘。"""
        qss = self.styleSheet()
        if self._SURFACE_MARK in qss:
            return
        QMenu.setStyleSheet(
            self, (qss + "\n" if qss else "") + self._SURFACE_MARK + "\n" + self._SURFACE_QSS
        )

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            draw_continuous_rect(
                painter, QRectF(self.rect()), self.RADIUS,
                self.FILL, self.BORDER, 1.0,
            )
            act = self.activeAction()
            if act is not None and not act.isSeparator() and act.isEnabled():
                rect = QRectF(self.actionGeometry(act))
                if rect.width() > 0 and rect.height() > 0:
                    draw_continuous_rect(painter, rect, self.ITEM_RADIUS,
                                         self.SELECTED, None, 0.0)
        finally:
            painter.end()
        super().paintEvent(event)
