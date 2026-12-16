# -*- coding: utf-8 -*-
"""Volume widgets shared by pet menu; moved verbatim from app/pet.py."""
from ..theme import (COLOR_BLUE, COLOR_SCROLLBAR)

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QWidget
from ...volume import VolumeSlider
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # runtime names are wired by app.pet after all modules load
    from ...pet.geometry import (
        MENU_ITEM_H, VOL_BAR_ICON_X, VOL_BAR_RIGHT_PAD, VOL_BAR_SLIDER_X,
        _SPEAKER_AUDIO, _SPEAKER_MUTE,
    )
del TYPE_CHECKING

class _VolumeIcon(QWidget):
    """音量条左端的喇叭图标：**贴 assets/icon/speaker_<state>.png**，点击切换静音。

    图标边长 20px（= 图标框内高，见 `VOL_BAR_H`）—— 所在那一行是菜单项高 `MENU_ITEM_H`，垂直居中，
    音量条本身的样式（容器底色 / 边框 / 轨道 / 圆钮）一律不变。
    贴图缺失时回退为原手绘喇叭（锥体 + 声波 / 静音斜线），保证按钮始终可见可点。
    """

    ICON = 20   # 图标边长（px）；在菜单项高（MENU_ITEM_H）的行里垂直居中

    def __init__(self, parent=None):
        super().__init__(parent)
        self._muted = False
        self._on_click = lambda: None
        self._pix = {
            False: QPixmap(_SPEAKER_AUDIO),
            True: QPixmap(_SPEAKER_MUTE),
        }
        self.setFixedSize(self.ICON, self.ICON)
        self.setCursor(Qt.PointingHandCursor)

    def set_on_click(self, cb):
        self._on_click = cb or (lambda: None)

    def set_muted(self, muted: bool):
        if bool(muted) != self._muted:
            self._muted = bool(muted)
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._on_click()
            e.accept()

    def paintEvent(self, e):
        pm = self._pix[self._muted]
        p = QPainter(self)
        try:
            if pm is None or pm.isNull():
                self._paint_fallback(p)
                return
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            side = self.ICON
            p.drawPixmap(
                (self.width() - side) // 2,
                (self.height() - side) // 2,
                pm.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation),
            )
        finally:
            p.end()

    def _paint_fallback(self, p):
        """贴图缺失时的兜底：手绘喇叭（按 18px 原稿等比放大到图标框）。"""
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(self.ICON / 18.0, self.ICON / 18.0)
        color = QColor(COLOR_SCROLLBAR) if self._muted else QColor(COLOR_BLUE)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        body = QPolygonF([
            QPointF(2, 8), QPointF(6, 8), QPointF(10, 4), QPointF(10, 14),
            QPointF(6, 10), QPointF(2, 10),
        ])
        p.drawPolygon(body)
        pen = QPen(color, 1.5)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        if self._muted:
            p.drawLine(QPointF(12, 4), QPointF(17, 14))
        else:
            p.drawArc(QRectF(12, 6, 4, 6), -80 * 16, 160 * 16)
            p.drawArc(QRectF(15, 4, 3, 10), -80 * 16, 160 * 16)

class _VolumeBar(QWidget):
    """**右键菜单里**那条音量条：左端喇叭图标 + 滑块，**没有容器盒子**（直接摆在菜单底色上）。

    2026-09-19：它原来挂在小人下方（单击贴图弹出来），这一轮搬到右键菜单最顶端。
    2026-09-19 二改（用户口径）：
      * **不要边框** —— 旧的「白底 `#FFFFFF` + `1px solid #7DD3FC` + 圆角 8px」的壳整个去掉；
      * **行高 = 菜单项高度 `MENU_ITEM_H`（28px）**，与「切换」那一行等高（原来写死 22px）；
      * **宽度 = `MENU_CONTENT_W`（145px）** → 靠它适配的菜单也跟着定成 155px。
    2026-09-19 十六改：宽度**不再跟贴图走**（原来是 `_base_w − MENU_NARROW`，切到方形贴图的角色会撑到
    245/255）—— 现在由 `MENU_CONTENT_W` 钉死，**与当前角色无关**（见那个常量的注释）。

    ⚠️ **每次开菜单现造一条**：`QWidgetAction` 会接管控件所有权（菜单销毁 → 控件跟着销毁），
    所以这里不缓存任何状态，值由 `PetWindow._volume` 传入、改动原样回调出去。
    （通用设置那一行用的是同一颗 `volume.VolumeSlider`，那边同样不加边框。）
    """

    def __init__(self, width, value, on_change, on_mute, muted=False, parent=None):
        super().__init__(parent)
        self.setFixedSize(int(width), MENU_ITEM_H)
        self._on_change = on_change or (lambda v: None)
        self._on_mute = on_mute or (lambda m: None)
        self._muted = bool(muted)

        # 喇叭图标在左（点击切换静音）、滑块在右；几何与旧版逐字一致。
        self.icon = _VolumeIcon(self)
        self.icon.set_on_click(self._toggle_mute)
        self.icon.set_muted(self._muted)
        side = self.icon.ICON
        self.icon.setGeometry(VOL_BAR_ICON_X, (MENU_ITEM_H - side) // 2, side, side)

        self.slider = VolumeSlider(self)
        self.slider.setGeometry(VOL_BAR_SLIDER_X, 0,
                                max(0, int(width) - VOL_BAR_SLIDER_X - VOL_BAR_RIGHT_PAD),
                                MENU_ITEM_H)
        self.slider.setValue(self._pct(value))
        self.slider.set_muted(self._muted)
        self.slider.valueChanged.connect(self._on_value)

    @staticmethod
    def _pct(value) -> int:
        return int(round(max(0.0, min(1.0, float(value))) * 100))

    # ---- 对外（只给 `PetWindow` 用）----
    def set_muted(self, muted: bool, notify: bool = True) -> None:
        muted = bool(muted)
        if muted == self._muted:
            return
        self._muted = muted
        self.icon.set_muted(muted)
        self.slider.set_muted(muted)
        if notify:
            self._on_mute(muted)

    def sync(self, value, muted=None) -> None:
        """外部（通用设置那一行 / 语音）改了音量 → 把这条拨过去，**不回调**（防回环）。"""
        self.slider.blockSignals(True)
        self.slider.setValue(self._pct(value))
        self.slider.blockSignals(False)
        if muted is not None:
            self.set_muted(bool(muted), notify=False)

    # ---- 内部 ----
    def _toggle_mute(self):
        self.set_muted(not self._muted)

    def _on_value(self, val):
        if self._muted:
            self.set_muted(False)      # 拖动滑块自动解除静音
        self._on_change(val / 100.0)
