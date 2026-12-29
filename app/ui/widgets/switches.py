# -*- coding: utf-8 -*-
"""GUI switches; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_BLUE, COLOR_BLUE_HOVER, COLOR_BORDER, COLOR_TEXT, COLOR_TRACK_LOCKED, COLOR_TRACK_OFF_HOVER, COLOR_WHITE)

from ..common import *

class _ToggleSwitch(QWidget):
    """圆形滑块开关：蓝色轨道 + 白色圆钮 = 开，灰色轨道 = 关。

    自绘（不走 QSS），点击即切换；圆钮位置带 140ms 过渡动画。
    """

    clicked = Signal()

    WIDTH = 44           # 轨道宽
    HEIGHT = 24          # 轨道高（圆钮直径 = HEIGHT - 2 * PAD）
    PAD = 3              # 圆钮与轨道边缘的留白
    DURATION = 140

    TRACK_ON = COLOR_BLUE         # 开：主蓝
    TRACK_ON_HOVER = COLOR_BLUE_HOVER   # 开：悬停加深
    TRACK_OFF = COLOR_BORDER        # 关：中性灰
    TRACK_OFF_HOVER = COLOR_TRACK_OFF_HOVER  # 关：悬停加深
    TRACK_LOCKED = COLOR_TRACK_LOCKED     # 锁死：恒定的浅灰（不随开 / 关变色，见 design.md §4.13）
    KNOB = COLOR_WHITE

    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self.setFixedSize(self.WIDTH, self.HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self._checked = bool(checked)
        self._hover = False
        # 锁死（2026-09-22）：点不动 + 恒定灰轨道。目前唯一使用者是「静音模式」
        # —— 没下载音色克隆模型时它被锁死在「开」（见 docs/02 §22.5）。
        self._locked = False
        self._opacity = 1.0                       # 整体透明度（列表行 hover 时淡入）
        self._bg = QColor(COLOR_WHITE)              # 所在行的底色（先铺底再画，防黑块）
        self._t = 1.0 if self._checked else 0.0   # 圆钮归一化位置：0=左 1=右
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(self.DURATION)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)

    # ---- 状态 ----

    def isChecked(self):
        return self._checked

    def set_bg(self, color):
        """同步所在行的底色：透明时用它铺底，否则会露出未初始化的黑底。"""
        self._bg = QColor(color)
        self.update()

    def set_opacity(self, value):
        """整体透明度（0 = 完全隐藏）。由所在行的 hover 动画驱动，与底色同步。

        用自绘 alpha 而不是 QGraphicsOpacityEffect：本控件本来就是 paintEvent 自绘，
        直接给颜色乘 alpha 更省一层离屏渲染。透明时同时屏蔽鼠标事件，避免点到
        「看不见但还在」的滑块。
        """
        value = max(0.0, min(1.0, float(value)))
        self._opacity = value
        blocked = value < 0.5
        if self.testAttribute(Qt.WA_TransparentForMouseEvents) != blocked:
            self.setAttribute(Qt.WA_TransparentForMouseEvents, blocked)
        self.update()

    def set_locked(self, locked):
        """锁死：**点不动** + 轨道恒定画成灰（不随开 / 关变色、也不 hover 加深）。

        ★必须落在**这个控件**上，而不是外面的行控件：滑块是自绘的，而且
        `mousePressEvent` **不查 `isEnabled()`** —— 光调 `setEnabled(False)` 拦不住点击，
        滑块照样会翻过去（design.md §4.13 有记）。
        """
        locked = bool(locked)
        if locked == self._locked:
            return
        self._locked = locked
        self.setCursor(Qt.ArrowCursor if locked else Qt.PointingHandCursor)
        self._hover = False
        self.update()

    def is_locked(self):
        return self._locked

    def setChecked(self, checked, animate=True):
        checked = bool(checked)
        self._checked = checked
        target = 1.0 if checked else 0.0
        if not animate:
            self._anim.stop()
            self._t = target
            self.update()
            return
        self._anim.stop()
        self._anim.setStartValue(self._t)
        self._anim.setEndValue(target)
        self._anim.start()

    def toggle(self):
        self.setChecked(not self._checked)

    def _on_anim(self, value):
        self._t = float(value)
        self.update()

    # ---- 交互 ----

    def mousePressEvent(self, e):
        # 锁死：点了当没点（**不要** super()，否则事件还会冒泡到所在行）
        if self._locked:
            return
        if e.button() == Qt.LeftButton:
            self.toggle()
            self.clicked.emit()
        super().mousePressEvent(e)

    def enterEvent(self, e):
        if not self._locked:
            self._hover = True
            self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        if not self._locked:
            self._hover = False
            self.update()
        super().leaveEvent(e)

    # ---- 绘制 ----

    def paintEvent(self, e):
        p = QPainter(self)
        try:
            # 先铺满所在行的底色：本控件会整体透明（未 hover 时），缺了这步会露出
            # 未初始化的黑块（子控件 backing store 不保证有父级内容）。
            p.setPen(Qt.NoPen)
            p.setBrush(self._bg)
            p.drawRect(self.rect())
            if self._opacity <= 0.0:
                return
            p.setRenderHint(QPainter.Antialiasing, True)
            r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            radius = r.height() / 2.0
            if self._locked:
                track = self.TRACK_LOCKED
            elif self._checked:
                track = self.TRACK_ON_HOVER if self._hover else self.TRACK_ON
            else:
                track = self.TRACK_OFF_HOVER if self._hover else self.TRACK_OFF
            track_c = QColor(track)
            track_c.setAlphaF(self._opacity)
            p.setBrush(track_c)
            p.drawRoundedRect(r, radius, radius)
            d = r.height() - 2 * self.PAD          # 圆钮直径
            x0 = r.left() + self.PAD               # 关：靠左
            x1 = r.right() - self.PAD - d          # 开：靠右
            knob_c = QColor(self.KNOB)
            knob_c.setAlphaF(self._opacity)
            p.setBrush(knob_c)
            p.drawEllipse(QRectF(x0 + (x1 - x0) * self._t, r.top() + self.PAD, d, d))
        finally:
            p.end()

class _SideSwitch(QWidget):
    """「角色默认位置」那颗**两段式切换件**（左侧 ｜ 右侧；2026-10-06 第十四批 `rev57`）。

    ★视觉 = **用户口径逐字**：**选中段 = 蓝底 `#378ADD` + 浅色字 `#FFFFFF`**；**未选中段 = 界面底色
      `#FFFFFF` + 深色字 `#334155`**。整颗是**一个带圆角的矩形**（圆角 `RADIUS`，与 `#outlineBtn` 同档：
      白底 + `1px #CBD5E1` 边框），两段**共用一个底**。
      ★用户括号里那句「与软件窗口顶端切换页面的效果相反」对比的是**形状** —— 顶部导航
      （`_build_left_nav_page`）的选中态**也是**蓝底白字，只是形状是 15px 胶囊。**别照着括号把两档
      颜色翻过来**（design.md §4.13 有记）。
    ★切换动画（2026-11-21 用户口径）：蓝底滑块**前缘先走、后缘后跟**（`_liquid_rect`）—— 移动途中
      会横向拉长，末帧回到原宽；两段文字不再交叉淡入，而是**按滑块边界实时换色**（先画深字、再把
      同一段字裁剪到滑块里画白字 ⇒ 一个字可以一半深一半白，见 design.md §5）。
    ★**必须自绘**：「同底两段 + 会伸缩的滑块 + 按边界换色的文字」QSS 做不出来；而且它所在的行高钉死
      58px，每帧 `setStyleSheet` 会闪（与 `_ToggleSwitch` / `_PresetDot` 同一条理由）。
    """

    changed = Signal(str)

    SEG_W = 52           # 每一段的宽
    HEIGHT = 28          # 控件高（与行内其他右侧控件同档）
    PAD = 2              # 滑块与控件内边缘的留白
    RADIUS = 8           # 圆角矩形（与 #outlineBtn 同档）
    DURATION = 220       # 拉长 → 收回的完整时长（`_liquid_rect` 驱动）
    LAG = 0.18           # 后缘滞后比例（与顶部导航同一档）

    TRACK = COLOR_WHITE    # 未选中段的底 = 界面底色
    BORDER = COLOR_BORDER
    ON_BG = COLOR_BLUE    # 选中段的底 = 主蓝
    ON_INK = COLOR_WHITE   # 选中段的字 = 浅色
    OFF_INK = COLOR_TEXT  # 未选中段的字 = 深色

    def __init__(self, value="right", parent=None, *, values=None, labels=None):
        super().__init__(parent)
        # ★v0.13.2 泛化：默认仍是「左侧 ｜ 右侧」（桌宠默认位置）；「默认输入模式」两颗分别传
        #   values=INPUT_MODES + labels=("语音", "文字")。两段固定：第 1 个值 = 左段。
        vals = tuple(values) if values is not None else PET_SIDES
        _labels_ok = labels is not None and len(tuple(labels)) == 2
        if len(vals) != 2:
            vals = PET_SIDES
            _labels_ok = False          # 值整套回退时标签也得回退，否则两段对不上
        self._values = vals
        self._labels = tuple(labels) if _labels_ok else ("左侧", "右侧")
        self.setFixedSize(self.SEG_W * 2 + self.PAD * 2, self.HEIGHT)
        self.setCursor(Qt.PointingHandCursor)
        self._value = value if value in self._values else self._values[1]
        self._src = self._knob_rect(self._value)
        self._dst = QRectF(self._src)
        self._rect = QRectF(self._src)          # 当前帧的滑块矩形（会拉长 / 平移）
        self._active = False
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(self.DURATION)
        self._anim.setEasingCurve(QEasingCurve.Linear)   # 伸缩曲线在 `_liquid_rect` 里
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.valueChanged.connect(self._on_anim)
        self._anim.finished.connect(self._on_anim_done)

    # ---- 几何 ----

    def _knob_rect(self, value) -> QRectF:
        r = QRectF(self.rect())
        x0 = r.left() + self.PAD
        x1 = r.right() - self.PAD - self.SEG_W
        x = x0 if value == self._values[0] else x1
        return QRectF(x, r.top() + self.PAD, self.SEG_W, r.height() - 2 * self.PAD)

    # ---- 状态 ----

    def value(self) -> str:
        return self._value

    def values(self) -> tuple:
        """两段各自代表的值（第 1 个 = 左段，第 2 个 = 右段）。"""
        return self._values

    def labels(self) -> tuple:
        """两段显示的文字（第 1 个 = 左段，第 2 个 = 右段）。"""
        return self._labels

    def set_value(self, value, animate=True):
        """把滑块拨到左 / 右段的值。★**只动视觉**，不发 `changed`（外部同步用）。"""
        v = value if value in self._values else self._values[1]
        target = self._knob_rect(v)
        if v == self._value and not self._active and self._rect == target:
            return
        self._value = v
        if not animate:
            self._anim.stop()
            self._active = False
            self._src = QRectF(target)
            self._dst = QRectF(target)
            self._rect = QRectF(target)
            self.update()
            return
        if self._rect == target:
            self._anim.stop()
            self._active = False
            self._src = QRectF(target)
            self._dst = QRectF(target)
            self.update()
            return
        self._anim.stop()
        self._src = QRectF(self._rect)
        self._dst = QRectF(target)
        self._active = True
        self._anim.start()

    def _on_anim(self, value):
        self._rect = _liquid_rect(self._src, self._dst, float(value), lag=self.LAG)
        self.update()

    def _on_anim_done(self):
        self._rect = QRectF(self._dst)
        self._active = False
        self.update()

    # ---- 交互 ----

    def mousePressEvent(self, e):
        """点左 / 右半区即选中那一侧；**点已选中的那一半不回调**（避免重复落位 / 复发通知）。"""
        if e.button() == Qt.LeftButton:
            v = self._values[0] if e.position().x() < self.width() / 2.0 else self._values[1]
            if v != self._value:
                self.set_value(v)          # 先切视觉，再通知（面板落地后可能回拨）
                self.changed.emit(v)
        super().mousePressEvent(e)

    # ---- 绘制 ----

    def paintEvent(self, e):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setRenderHint(QPainter.TextAntialiasing, True)
            r = QRectF(self.rect())
            draw_continuous_rect(p, r, self.RADIUS, self.TRACK, self.BORDER, 1.0)
            knob = QRectF(self._rect)
            draw_continuous_rect(
                p, knob, self.RADIUS - self.PAD, self.ON_BG, None, 0.0,
            )
            f = QFont(self.font())
            f.setPixelSize(12)
            p.setFont(f)
            x0 = r.left() + self.PAD
            cells = [QRectF(x0 + i * self.SEG_W, r.top(), self.SEG_W, r.height())
                     for i in range(2)]
            # 先画未选中态深字，再把同一段字裁剪到滑块里画白字 ⇒ 一个字的左右两半可以
            # 分别是深 / 白，边界随滑块实时移动（不再做整段交叉淡入）。
            for cell, text in zip(cells, self._labels):
                p.setPen(QColor(self.OFF_INK))
                p.drawText(cell, Qt.AlignCenter, text)
            p.save()
            p.setClipPath(continuous_rect_path(knob, self.RADIUS - self.PAD))
            p.setPen(QColor(self.ON_INK))
            for cell, text in zip(cells, self._labels):
                p.drawText(cell, Qt.AlignCenter, text)
            p.restore()
        finally:
            p.end()
