# -*- coding: utf-8 -*-
"""GUI settings_rows; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_BLUE, COLOR_BLUE_DARK, COLOR_BORDER, COLOR_TEXT, COLOR_TEXT_MUTED, COLOR_TEXT_SUBTLE, COLOR_WHITE)

from ..common import *
from .navigation import _HoverRow

class _SettingRow(_HoverRow, QFrame):
    """设置行基类：左「标题 13px #0C447C + **可选**说明 12px #64748B」，右侧挂控件。

    高 58px。**两种形态**：
    - `flat=False`（默认，独立卡片）：圆角 12px、`1px solid #CBD5E1` 边框（同 4.11 权限行视觉）。
    - `flat=True`（合并进 `_SettingGroupCard` 分组卡）：**无边框、无圆角、行间无缝**，
      只给首 / 末行补上与卡片内圆角对齐的圆角（`set_round_top` / `set_round_bottom`）。

    ★**行底色随鼠标 hover 渐变**（2026-10-06 用户口径）：白 `#FFFFFF` → 淡蓝 `#E6F1FB`、
    200ms（`_HoverRow` 混入类 + `QVariantAnimation`，与 API / 唤醒词 / 权限 / 设定卡
    **同一条**插值）。以前每行各是一张带边框的小卡、没有 hover；合并成分组卡后靠这层变色
    指示当前行。

    **说明行是可选的**（2026-09-18 用户口径）：通用设置里那些解释性小字**全部删掉**了 ——
    标题下再挂一行灰字只会显得拥挤。传空串时不显示那一行（`setVisible(False)`，不占位），
    只剩标题时 QLabel 自己**垂直居中**，行高仍是 58px —— 与权限页的行高一致。
    `set_hint()` 之后按新文本重新决定显不显示，别写死。

    标题 / 说明都是**单行** QLabel，而 QLabel 不换行时 `minimumSizeHint` 就等于整段
    文字宽度 —— 文字较长时会把行顶宽，滚动区的 body 随之被撑到可视区之外
    （`widgetResizable` 取 max(viewport, 最小宽)，水平滚动条又是 AlwaysOff），
    **行的右边框就被裁掉了**（实测窗口 820 默认尺寸：body 608 > viewport 589）。
    所以文字块的横向策略设为 `Ignored`（不参与最小宽度协商），并改由
    `_apply_elide()` 按当前宽度做右侧省略 —— 行宽永远跟着可视区走，四边闭合。
    """

    HOVER_MS = 200        # hover 渐变时长（与全项目 hover 同一档）
    FLAT_RADIUS = PAGE_CARD_INNER_RADIUS  # flat 行贴卡片内侧（外框 12 − 1px 边框）

    def __init__(self, title, hint, parent=None, flat=False):
        super().__init__(parent)
        self.setObjectName("settingRow")
        self.setFixedHeight(58)
        self._flat = bool(flat)
        # hover 0↔1 渐变（`_HoverRow` 的 enter / leave 直接喂给 `_apply_bg`）
        self._hover = 0.0
        self._round_top = False
        self._round_bottom = False
        self._bg = QColor(COLOR_WHITE)
        # 文案原文：宽度变化时按可用宽度重新省略（见 `_apply_elide`）
        self._title_text = str(title)
        self._hint_text = str(hint or "")
        hl = QHBoxLayout(self)
        hl.setContentsMargins(16, 8, 12, 8)
        hl.setSpacing(10)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)
        self._title = QLabel(self._title_text)
        self._title.setStyleSheet(('color:' + COLOR_BLUE_DARK + '; font-size:13px; background:transparent;'))
        self._title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        left.addWidget(self._title)
        self._hint = QLabel(self._hint_text)
        self._hint.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; font-size:12px; background:transparent;'))
        self._hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        # 没有说明就不占那一行（QSizePolicy.Ignored 只保证不吃宽度，高度得靠 hide 收掉）
        self._hint.setVisible(bool(self._hint_text))
        left.addWidget(self._hint)
        hl.addLayout(left, 1)
        self._row = hl

        self._hover_anim = self._make_hover_anim(self.HOVER_MS)
        self._apply_bg(0.0)

    def _apply_bg(self, t):
        """把 hover 强度落到行底色：白 `#FFFFFF` → 淡蓝 `#E6F1FB`（与别的卡片同一条插值）。"""
        self._hover = float(t)
        r = int(255 + (230 - 255) * self._hover)
        g = int(255 + (241 - 255) * self._hover)
        b = 255
        self._bg = QColor(r, g, b)
        if self._flat:
            self._set_surface(self._bg, None, self.FLAT_RADIUS,
                              round_top=self._round_top,
                              round_bottom=self._round_bottom)
            radius = ""
            if self._round_top:
                radius += ("border-top-left-radius:%dpx; border-top-right-radius:%dpx;"
                           % (self.FLAT_RADIUS, self.FLAT_RADIUS))
            if self._round_bottom:
                radius += ("border-bottom-left-radius:%dpx; border-bottom-right-radius:%dpx;"
                           % (self.FLAT_RADIUS, self.FLAT_RADIUS))
            frame = ("QFrame#settingRow{background:rgb(%d,%d,%d); border:none; %s}"
                     % (r, g, b, radius))
        else:
            self._set_surface(self._bg, COLOR_BORDER, PAGE_CARD_RADIUS)
            frame = (('QFrame#settingRow{background:rgb(%d,%d,%d); border:1px solid ' + COLOR_BORDER + '; border-radius:%dpx;}')
                     % (r, g, b, PAGE_CARD_RADIUS))
        self.setStyleSheet(
            frame
            + "QFrame#settingRow QLabel{background:transparent;}"
            + "QFrame#settingRow QWidget{background:transparent;}"
        )

    def set_round_top(self, flag=True):
        """首行：补上圆角，与分组卡内圆角对齐（hover 色块不顶出卡片）。"""
        self._round_top = bool(flag)
        self._apply_bg(self._hover)

    def add_right(self, widget, alignment=None):
        """右侧控件（自动靠右：左侧标题占 stretch=1）。"""
        if alignment is None:
            self._row.addWidget(widget)
        else:
            self._row.addWidget(widget, 0, alignment)
        return widget

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply_elide()

    def _apply_elide(self):
        """按当前宽度把「标题 / 说明」做右侧省略（宽度不足时不再顶宽整行）。"""
        for lbl, full in ((self._title, self._title_text), (self._hint, self._hint_text)):
            avail = lbl.width()
            if avail <= 0 or not full:
                continue
            elided = lbl.fontMetrics().elidedText(full, Qt.ElideRight, avail)
            if elided != lbl.text():
                lbl.setText(elided)

    def set_hint(self, text):
        self._hint_text = str(text or "")
        self._hint.setText(self._hint_text)
        self._hint.setVisible(bool(self._hint_text))
        self._apply_elide()

class _SettingToggleRow(_SettingRow):
    """开关行：右侧**圆形滑块开关**（与权限管理页的 `_ToggleSwitch` 同款）。

    开 = 蓝轨道 `#378ADD` + 圆钮靠右，关 = 灰轨道 `#CBD5E1` + 圆钮靠左；
    滑块自绘、点击即切换（圆钮位置 140ms OutCubic 过渡）。点击后只回调面板，
    由面板按**注册表实际状态**回拨 —— 写失败时滑块自动回到真实状态。
    """

    def __init__(self, title, hint, enabled, on_toggle, parent=None, flat=False):
        super().__init__(title, hint, parent, flat=flat)
        self._enabled = bool(enabled)
        self._on_toggle = on_toggle
        sw = _ToggleSwitch(self._enabled)
        sw.set_bg(COLOR_WHITE)                 # 行底色为白：透明态铺底，防露黑块
        sw.clicked.connect(self._on_clicked)
        self._switch = sw
        self.add_right(sw, Qt.AlignVCenter)

    def _on_clicked(self):
        # 滑块自己已经切换了视觉状态，这里只同步行内记录再回调面板
        self._enabled = self._switch.isChecked()
        self._on_toggle()

    def is_enabled(self):
        return self._enabled

    def set_enabled(self, enabled, animate=True):
        """把滑块拨到指定状态（面板按注册表实际值同步；写失败时回弹）。"""
        self._enabled = bool(enabled)
        self._switch.setChecked(self._enabled, animate=animate)

    def set_locked(self, locked):
        """锁死这一行：滑块置灰 + 点不动 + 标题降成 `#94A3B8`（design.md §4.13）。

        目前唯一使用者是通用设置里的「静音模式」—— 没下载音色克隆模型时它被锁死在「开」。
        """
        locked = bool(locked)
        self._switch.set_locked(locked)
        self._title.setStyleSheet(
            "color:%s; font-size:13px; background:transparent;"
            % (COLOR_TEXT_SUBTLE if locked else COLOR_BLUE_DARK)
        )

    def is_locked(self):
        return self._switch.is_locked()

    def _apply_bg(self, t):
        # 行底色变化时同步滑块「透明铺底」的底色，否则开关周围会留一块白（同 `_PermRow`）
        super()._apply_bg(t)
        if getattr(self, "_switch", None) is not None:
            self._switch.set_bg(self._bg)

class _RadioItem(QWidget):
    """一个选项 = **实心圆单选 + 文字**，整块可点（点文字等同点圆点）。"""

    clicked = Signal()

    def __init__(self, text: str, checked: bool = False, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        hl = QHBoxLayout(self)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(6)
        self._dot = _PresetDot(checked)      # ★2026-10-01：与设定卡同一个类（实心圆）
        self._lbl = QLabel(str(text))
        self._lbl.setStyleSheet(('color:' + COLOR_TEXT + '; font-size:13px; background:transparent;'))
        # 文字不吃鼠标事件：点击透给本控件，整块算一次点击
        self._lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        hl.addWidget(self._dot, 0, Qt.AlignVCenter)
        hl.addWidget(self._lbl, 0, Qt.AlignVCenter)

    def isChecked(self) -> bool:
        return self._dot.isChecked()

    def setChecked(self, on: bool, animate: bool = True) -> None:
        self._dot.setChecked(on, animate=animate)

    def mousePressEvent(self, e):  # noqa: N802 (Qt 命名)
        if e.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(e)

class _SettingChoiceRow(_SettingRow):
    """互斥选项行：右侧一排**实心圆单选**（如「最小化到托盘 / 关闭软件」）。

    2026-09-18 用户口径：原来是「蓝底 / 蓝边」胶囊按钮，改成圆型单选。
    ★★2026-10-01 用户口径：「改成和设定卡里的一样」⇒ 圆点换成 `_PresetDot`（实心圆），
    旧款「圆心留白」的 `_RadioDot` **已整块删除** —— 两处现在是**同一个类**，
    选中态由**实心圆 + 外圈**表达，文字两侧不再有底色。改 `_PresetDot` = 同时改两处。
    """

    def __init__(self, title, hint, options, current, on_pick, parent=None, flat=False):
        super().__init__(title, hint, parent, flat=flat)
        self._on_pick = on_pick
        self._items = {}
        box = QWidget()
        hl = QHBoxLayout(box)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(16)                     # 两个选项之间留出呼吸位
        for value, label in options:
            item = _RadioItem(label, value == current)
            item.clicked.connect(lambda v=value: self._pick(v))
            hl.addWidget(item, 0, Qt.AlignVCenter)
            self._items[value] = item
        self.add_right(box, Qt.AlignVCenter)
        self.set_current(current)

    def _pick(self, value):
        self.set_current(value)
        self._on_pick(value)

    def set_current(self, current, animate: bool = True):
        self._current = current
        for value, item in self._items.items():
            item.setChecked(value == current, animate=animate)

class _SettingSideRow(_SettingRow):
    """侧别切换行：右侧一颗**两段式切换件**「左侧 ｜ 右侧」（`_SideSwitch`）。

    **通用设置 → 桌宠调整的第四行**（在「重置角色位置」之下；`GeneralPanel.refresh()` 里挂）。
    ★它管的是 `cfg["general"]["pet_default_side"]` —— **启动落位**与「重置角色位置」共用的那一个
      默认位置（docs/02 §35.2）；改完由 main.py 把桌宠**立刻**挪过去。
    """

    def __init__(self, title, hint, value, on_pick, parent=None, flat=False,
                 values=None, labels=None):
        super().__init__(title, hint, parent, flat=flat)
        self._on_pick = on_pick
        self._switch = _SideSwitch(value, values=values, labels=labels)
        self._switch.changed.connect(self._pick)
        self.add_right(self._switch, Qt.AlignVCenter)

    def _pick(self, value):
        self._on_pick(value)

    def set_value(self, value, animate=True):
        """把这一行同步到指定侧别（**只同步这一行、不整页重建** —— 同 `sync_volume`）。"""
        self._switch.set_value(value, animate=animate)

    def value(self) -> str:
        return self._switch.value()

class _SettingActionRow(_SettingRow):
    """动作行：右侧一个蓝色镂空按钮（`#outlineBtn`，高 28px），点一下就执行动作。

    与开关行 / 互斥选项行的区别：它**没有状态**（不存任何东西、也不需要同步），
    点完只回调一次。通用设置里的「重置角色位置」用它（见 design.md 4.13）。
    """

    def __init__(self, title, hint, button_text, on_click, parent=None, flat=False):
        super().__init__(title, hint, parent, flat=flat)
        self._on_click = on_click
        btn = _setting_outline_button(button_text)
        btn.clicked.connect(lambda _=False: self._on_click())
        self._button = btn
        self.add_right(btn, Qt.AlignVCenter)

class _SettingDownloadRow(_SettingRow):
    """下载行：右侧「**状态文字** + `[下载]` `[卸载]`」两颗蓝色镂空按钮（2026-09-22）。

    与别的设置行同一套写法：**只同步这一行、不整页重建**。

    ★**状态不存在行里**（`docs/02` §22.1）：`GeneralPanel.refresh()` 会把行全部销毁重建，
    状态若存在行里，「切到权限管理再回来」就丢了。真实状态由 `voice_model.is_installed()`
    **现算**，行只负责显示 —— 所以这里只有 `set_state / set_buttons` 两个显示用接口。

    三态（未下载 / 下载中 / 已下载）的文字与按钮可用性见 `docs/01` F7；视觉见 `design.md` §4.13。
    """

    BTN_GAP = 8        # 两颗按钮之间 8px（与 4.11 标题行右侧那两颗同一规格）
    # 状态文字宽度**钉死**：文字在「未下载 / 下载中 42% / 已下载」之间变化时按钮不位移。
    # ★100 而不是 84：二期加了「下载中　NN%」这一态，实测**最宽的 `下载中　100%` = 96px**
    #   （12px 字体，全角空格）—— 84px 会把最后的 `%` 裁掉。留 4px 余量。
    STATE_W = 100

    def __init__(self, title, hint, state_text, on_download, on_uninstall, parent=None,
                 flat=False):
        super().__init__(title, hint, parent, flat=flat)
        self._on_download = on_download
        self._on_uninstall = on_uninstall
        self._state = QLabel(str(state_text))
        self._state.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; font-size:12px; background:transparent;'))
        self._state.setFixedWidth(self.STATE_W)
        self._state.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.add_right(self._state, Qt.AlignVCenter)

        self._download_btn = _setting_outline_button("下载")
        self._download_btn.clicked.connect(lambda _=False: self._on_download())
        self._uninstall_btn = _setting_outline_button("卸载")
        self._uninstall_btn.clicked.connect(lambda _=False: self._on_uninstall())
        # 两颗按钮放进自己的容器：`_SettingRow._row` 的 spacing 是 10px，而这里要的是 8px
        box = QWidget()
        hl = QHBoxLayout(box)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(self.BTN_GAP)
        hl.addWidget(self._download_btn)
        hl.addWidget(self._uninstall_btn)
        self.add_right(box, Qt.AlignVCenter)

    # ---- 显示（状态一律由面板现算后灌进来）----

    def set_state(self, text):
        self._state.setText(str(text))

    def state_text(self):
        return self._state.text()

    def set_download_text(self, text):
        """改「下载」那颗按钮的文字 —— 下载中要变成「取消」（二期，2026-09-22）。

        ★只 `setText()`，**不碰 QSS**：这一行行高钉死 58px，下载期间每 200ms 刷一次，
        改样式会闪。文字都是两个字（「下载」/「取消」）⇒ 宽度不变、右边的按钮不位移。
        """
        self._download_btn.setText(str(text))

    def download_text(self):
        return self._download_btn.text()

    def uninstall_text(self):
        return self._uninstall_btn.text()

    def download_enabled(self):
        return self._download_btn.isEnabled()

    def uninstall_enabled(self):
        return self._uninstall_btn.isEnabled()

    def set_buttons(self, download=None, uninstall=None):
        """设两颗按钮的可用性。禁用时同时把光标换回箭头（灰按钮还带手型会误导）。"""
        if download is not None:
            self._set_btn_enabled(self._download_btn, bool(download))
        if uninstall is not None:
            self._set_btn_enabled(self._uninstall_btn, bool(uninstall))

    @staticmethod
    def _set_btn_enabled(btn, on):
        btn.setEnabled(on)
        btn.setCursor(Qt.PointingHandCursor if on else Qt.ArrowCursor)

class _SettingPathRow(_SettingRow):
    """路径行：左侧标题，右侧「**当前路径**（`…` 中段截断）+ `[更改]` 按钮」（2026-09-22）。

    用于通用设置的「安装位置」。路径可能很长，所以**钉死一块宽度 + `ElideMiddle` 截断**
    —— 与 4.13 里标题 / 说明「不顶宽整行」是同一条道理（QScrollArea 关掉了水平滚动条，
    长文本会把行撑到视口之外，右边框整条被裁）。
    """

    PATH_W = 240       # 路径文字区宽度（固定；超出用 `…` 截断）

    def __init__(self, title, hint, path_text, button_text, on_click, parent=None,
                 flat=False):
        super().__init__(title, hint, parent, flat=flat)
        self._on_click = on_click
        self._path_text = str(path_text or "")
        self._path = QLabel(self._path_text)
        self._path.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; font-size:12px; background:transparent;'))
        self._path.setFixedWidth(self.PATH_W)
        self._path.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.add_right(self._path, Qt.AlignVCenter)
        self._button = _setting_outline_button(button_text)
        self._button.clicked.connect(lambda _=False: self._on_click())
        self.add_right(self._button, Qt.AlignVCenter)
        self._apply_path_elide()

    def set_path(self, path_text):
        self._path_text = str(path_text or "")
        self._apply_path_elide()

    def path_text(self):
        return self._path_text

    def shown_text(self):
        """实际显示出来的（可能已被 `…` 截断）文本。"""
        return self._path.text()

    def _apply_path_elide(self):
        elided = self._path.fontMetrics().elidedText(
            self._path_text, Qt.ElideMiddle, self.PATH_W)
        self._path.setText(elided)

class _SettingVolumeRow(_SettingRow):
    """音量行（2026-09-19）：左侧只有**「音量」二字**，右侧是 `[−] ──── [+]`。

    - 音量条**不带容器边框**（与桌宠右键菜单里那条**同一颗** `volume.VolumeSlider`，
      只是少了菜单里那层白底圆角壳 —— 用户口径：这里不需要另外加边框）；
    - **整组宽度 = 原来的 90%**（2026-09-19 二改）：原来 22+8+160+8+22 = 220px → 现在 **198px**。
      宽度是**从音量条身上减的**（160 → 138），两颗按钮与 8px 间距不动 —— 按钮是视觉锚点，
      缩小它们只会让 `−` / `+` 看着发虚，而音量条本来就有余量；
    - 两颗圆形按钮无边框、**底色 = 界面底色**，鼠标移入 / 移出时底色**渐变**到浅蓝
      （`volume.VolumeStepButton`，200ms 线性，见 design.md §5）；
    - 点一下 `−` / `+` = 音量 ∓ / ± `STEP`（5%）；改动**只回调面板**，由面板落 cfg 并通知 main
      （`pet` 那条音量条与 TTS 增益的同步都在 `main.on_volume_changed` 一个函数里）。
    """

    SLIDER_W = 138      # 音量条宽度（固定：行内右对齐，拖窗口不会忽宽忽窄；整组 198px = 原来的 90%）
    SLIDER_H = 22       # 与桌宠那条同高
    STEP = 5            # 单击一次 ±5%（1% 要点十几次才听得出差别）

    def __init__(self, title, hint, value, on_change, parent=None, flat=False):
        super().__init__(title, hint, parent, flat=flat)
        self._on_change = on_change
        box = QWidget()
        hl = QHBoxLayout(box)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(8)                     # 按钮与音量条之间留 8px
        self._minus = VolumeStepButton(-1)
        # 设置页滚轮只滚动页面：停在音量条上滑动不该顺手改音量（2026-10-20）。
        # 桌宠右键菜单里那条仍用默认的 `wheel_adjust=True`，保留滚轮微调。
        self._slider = VolumeSlider(wheel_adjust=False)
        self._slider.setFixedSize(self.SLIDER_W, self.SLIDER_H)
        self._plus = VolumeStepButton(+1)
        self._minus.clicked.connect(lambda _=False: self._step(-1))
        self._plus.clicked.connect(lambda _=False: self._step(+1))
        self._slider.valueChanged.connect(self._on_slider)
        hl.addWidget(self._minus, 0, Qt.AlignVCenter)
        hl.addWidget(self._slider, 0, Qt.AlignVCenter)
        hl.addWidget(self._plus, 0, Qt.AlignVCenter)
        self.add_right(box, Qt.AlignVCenter)
        self.set_value(value, notify=False)   # 构建期只摆位置，不回调

    # ---- 数据 ----
    def value(self) -> float:
        return self._slider.value() / 100.0

    def set_value(self, value, notify=True):
        """把音量条拨到指定值；`notify=False` 时不回调（构建期 / 反向同步用）。"""
        pct = int(round(max(0.0, min(1.0, float(value))) * 100))
        self._slider.blockSignals(True)
        self._slider.setValue(pct)
        self._slider.blockSignals(False)
        if notify:
            self._on_change(pct / 100.0)

    def _on_slider(self, val):
        # 拖动滑块 / 点微调按钮都汇到这里 —— **唯一出口**，不会出现两套逻辑各写一次 cfg
        self._on_change(val / 100.0)

    def _step(self, sign):
        self._slider.setValue(max(0, min(100, self._slider.value() + sign * self.STEP)))

class _SettingGroupCard(SquircleFrame):
    """通用设置的分组卡：把同一小标题下的多行合并进**一张**带边框的卡（2026-10-06 用户口径）。

    - 卡片：白底 + `1px solid #CBD5E1` + 圆角 **12px**（与 4.11 `_CollapsibleGroup` 那张卡同规格）；
    - 行：一律以 `flat=True` 建（**无边框、无圆角、行间无缝**），加完行调 `finish()` 给首 / 末行
      补上与卡片内圆角对齐的 11px 圆角（`_PermRow.set_round_bottom` 同一手法）；
      ★自检弹窗复用本类时显式传 `radius=10`（其 `_CheckRow` 仍是 9px），不属于管理 / 设置页。
    - hover：行底色白 → 淡蓝渐变由 `_SettingRow._apply_bg` 负责，与别的卡片同一条。

    用法：`card = _SettingGroupCard(); card.add_row(...); card.finish()`。
    """

    RADIUS = PAGE_CARD_RADIUS

    def __init__(self, parent=None, *, radius=None):
        _radius = self.RADIUS if radius is None else int(radius)
        super().__init__(COLOR_WHITE, COLOR_BORDER, _radius, parent=parent)
        self._radius = _radius
        self.setObjectName("settingGroup")
        self.setStyleSheet(
            ('QFrame#settingGroup{background:' + COLOR_WHITE + '; border:1px solid ' + COLOR_BORDER + '; border-radius:%dpx;}') % self._radius
        )
        self.body_lay = QVBoxLayout(self)
        self.body_lay.setContentsMargins(0, 0, 0, 0)
        self.body_lay.setSpacing(0)      # 行间无缝：相邻两行的 hover 色块正好拼满整张卡
        self._rows = []

    def add_row(self, row, setting_key=None):
        """把一行挂进卡片；`setting_key` 是它与 `settings_registry` 共用的稳定主键。

        通用设置的每一行都必须带这个主键：语音落地后要靠它找到要同步的控件，
        完整性测试也会用同一份键双向核对「设置页有的项 / 注册表有的项」。
        """
        if setting_key:
            row.setting_key = str(setting_key)
        self._rows.append(row)
        self.body_lay.addWidget(row)
        return row

    def finish(self):
        """所有行加完后调用：给首 / 末行补上与卡片对齐的圆角。"""
        if self._rows:
            self._rows[0].set_round_top(True)
            self._rows[-1].set_round_bottom(True)

class _CheckRow(_HoverRow, QFrame):
    """自检清单的**一行**：圆点 + 加粗标题 + 一句状态（+ 可选的「怎么办」）。

    - 本行活在 `_SettingGroupCard` 里（flat 行：**无边框、行间无缝**，只有首 / 末行补上与卡片
      内圆角对齐的 9px 圆角）；hover 走 `_HoverRow` 那条插值：白 `#FFFFFF` → 淡蓝 `#E6F1FB`、
      200ms —— 与通用设置 / 权限 / API 那批行**同一条**（§4.13）。
    - ★**「点亮」渐变**（2026-10-06 用户口径）：`set_reveal(t)` 把这一行四个色块从**灰**
      `#94A3B8` 插到各自的定案色（圆点 / 标题 = 三档语义色、状态句 = `#334155`、「怎么办」=
      `#378ADD`）。`t` 由 `SelfCheckDialog` 那台 16ms 的钟按「从上到下、每条 0.2s」推 ——
      本类只管把 t 画出来，**不自己管时间**。
    """

    HOVER_MS = 200
    FLAT_RADIUS = 9      # 贴卡片内侧的圆角（卡片 10px − 1px 边框），同 §4.13
    GRAY = COLOR_TEXT_SUBTLE     # 「还没查到」的中性灰（与全项目禁用态同一档）
    DONE_COLOR = COLOR_TEXT
    FIX_COLOR = COLOR_BLUE

    def __init__(self, check, on_go=None, parent=None):
        super().__init__(parent)
        self.setObjectName("checkRow")
        self._hover = 0.0
        self._reveal = 0.0
        self._round_top = False
        self._round_bottom = False
        self._dot_color = _HL_COLORS.get(check.level, COLOR_TEXT_MUTED)
        self._name_color = _HL_COLORS.get(check.level, self.DONE_COLOR)

        hl = QHBoxLayout(self)
        hl.setContentsMargins(16, 8, 12, 8)      # 与 §4.13 的设置行同一套内边距
        hl.setSpacing(10)
        v = QVBoxLayout()
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        self._dot = QLabel()
        self._dot.setFixedSize(8, 8)
        head.addWidget(self._dot, 0, Qt.AlignVCenter)
        self._name = QLabel(check.title)
        head.addWidget(self._name, 1)
        v.addLayout(head)

        self._detail = _wrap_ignored(QLabel(check.detail))
        v.addWidget(self._detail)
        self._fix = None
        if check.fix:
            self._fix = _wrap_ignored(QLabel("怎么办：" + check.fix))
            v.addWidget(self._fix)
        hl.addLayout(v, 1)

        # ★★失败项的「跳转」（2026-10-06 第十四批 `rev57` 用户口径「仅失败项会显示按钮」）：
        #   **只有 `fail` + 有落点**才挂这颗按钮 —— 通过 / 提示项**根本不建它**（不是「建了再透明」：
        #   那会在右侧留一块占位，把长文案挤窄）。样式直接吃 `_setting_outline_button`
        #   （`#outlineBtn`：透明底 + 1px `#378ADD` + 圆角 8px + hover `#E6F1FB`）。
        #   显隐 = **行 hover × 本行点亮进度**（`_apply_fade`），两个都满才看得见、才点得动。
        self._go_btn = None
        self._go_effect = None
        _page, _expand = _CHECK_TARGETS.get(check.key, (None, None))
        if check.level == health.LEVEL_FAIL and _page and on_go is not None:
            btn = _setting_outline_button("跳转")
            # 行内临时按钮不抢键盘焦点（同 `_PermRow`：它拿着焦点时 rebuild 会让滚动区乱滚）
            btn.setFocusPolicy(Qt.NoFocus)
            btn.clicked.connect(lambda _=False, p=_page, e=_expand: on_go(p, e))
            hl.addWidget(btn, 0, Qt.AlignVCenter)
            self._go_btn = btn
            self._go_effect = QGraphicsOpacityEffect(btn)
            self._go_effect.setOpacity(0.0)
            btn.setGraphicsEffect(self._go_effect)
            btn.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self._hover_anim = self._make_hover_anim(self.HOVER_MS)
        self._apply_bg(0.0)
        self.set_reveal(0.0)

    def set_reveal(self, t):
        """把「点亮」进度 `t`（0 = 全灰，1 = 定案色）落到这一行的四个色块上。"""
        self._reveal = 0.0 if t < 0 else (1.0 if t > 1 else float(t))
        p = self._reveal
        self._dot.setStyleSheet(
            "background:%s; border-radius:4px;" % _blend_hex(self.GRAY, self._dot_color, p)
        )
        self._name.setStyleSheet(
            "font-size:13px; font-weight:bold; color:%s; background:transparent;"
            % _blend_hex(self.GRAY, self._name_color, p)
        )
        self._detail.setStyleSheet(
            "color:%s; font-size:12px; background:transparent;"
            % _blend_hex(self.GRAY, self.DONE_COLOR, p)
        )
        if self._fix is not None:
            self._fix.setStyleSheet(
                "color:%s; font-size:12px; background:transparent;"
                % _blend_hex(self.GRAY, self.FIX_COLOR, p)
            )
        self._apply_fade()

    def reveal(self) -> float:
        """当前「点亮」进度（测试要看它）。"""
        return self._reveal

    def _apply_bg(self, t):
        """行底色 hover 渐变：白 → 淡蓝（与 §4.13 同一条）；flat 行无边框，只有首 / 末行圆角。"""
        self._hover = float(t)
        r = int(255 + (230 - 255) * self._hover)
        g = int(255 + (241 - 255) * self._hover)
        b = 255
        radius = ""
        if self._round_top:
            radius += ("border-top-left-radius:%dpx; border-top-right-radius:%dpx;"
                       % (self.FLAT_RADIUS, self.FLAT_RADIUS))
        if self._round_bottom:
            radius += ("border-bottom-left-radius:%dpx; border-bottom-right-radius:%dpx;"
                       % (self.FLAT_RADIUS, self.FLAT_RADIUS))
        self._set_surface(QColor(r, g, b), None, self.FLAT_RADIUS,
                          round_top=self._round_top,
                          round_bottom=self._round_bottom)
        self.setStyleSheet(
            "QFrame#checkRow{background:rgb(%d,%d,%d); border:none; %s}" % (r, g, b, radius)
            + "QFrame#checkRow QLabel{background:transparent;}"
        )
        self._apply_fade()

    def _apply_fade(self):
        """「跳转」按钮的可视强度 = **行 hover × 本行的点亮进度**（两个都满才看得见、才点得动）。

        ★用透明度而不是 `setVisible`：隐藏的控件在布局里尺寸归零，左侧文案会重新排版（抖动）；
          ★`WA_TransparentForMouseEvents` 保证「淡出之后点不到它」（否则等于一颗隐形按钮）——
          两条都是 `_PermRow._apply_action_opacity` 踩过的坑，照抄。
        """
        if self._go_btn is None or self._go_effect is None:
            return
        t = self._hover * self._reveal                 # 自检刚开跑（灰）时不许抢先亮出来
        t = 0.0 if t < 0 else (1.0 if t > 1 else float(t))
        self._go_effect.setOpacity(t)
        blocked = t < 0.5
        if self._go_btn.testAttribute(Qt.WA_TransparentForMouseEvents) != blocked:
            self._go_btn.setAttribute(Qt.WA_TransparentForMouseEvents, blocked)

    def go_button(self):
        """失败项那颗「跳转」按钮；**通过 / 提示项 = None**（测试拿它做判据）。"""
        return self._go_btn

    def set_round_top(self, flag=True):
        """首行：补上圆角，与分组卡内圆角对齐（`_SettingRow.set_round_top` 同款）。"""
        self._round_top = bool(flag)
        self._apply_bg(self._hover)
