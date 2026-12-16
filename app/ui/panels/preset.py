# -*- coding: utf-8 -*-
"""GUI preset; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_BLUE, COLOR_BLUE_DARK, COLOR_BLUE_HOVER, COLOR_BORDER, COLOR_TEXT, COLOR_WHITE)

from ..common import *
from ..widgets.navigation import _HoverRow
from .api import _MessagePanel

class _PresetDot(QWidget):
    """设定卡预设卡最左侧的**实心圆单选**（自绘）。

    用户口径（2026-09-30）：**外圈 1px 细线；未选中 = 空心；选中 = 内部填一个略小于
    外圈半径的实心圆**。

    ★★2026-10-01 用户口径：「设置里『关闭行为』的单选框也改成和设定卡一样」
      ⇒ **全项目只剩这一款单选钮** —— 设定卡 + 设置页「关闭行为」共用**同一个类**。
      旧款 `_RadioDot`（圆心**永远留白**的「两圈描边 + 中间一圈蓝环」）**已整块删除**；
      `_RadioItem`（设置页那一行）现在直接拿这个类当圆点。
      ⇒ **改这里的观感 = 同时改两处**。别再按调用方在 `paintEvent` 里分叉
        （那是当初保留两个类的理由，随本轮口径作废）；也别把「圆心留白」那款加回来。

    - 外径 18px（设置页「关闭行为」那行行高钉死 **58px**，两处必须同尺寸才对得齐）、
      边框 1px、实心圆直径 12px
      （比外圈半径 9px 小 ⇒ 留 1px 边框 + 2px 空隙，看起来才是"略小"而不是"顶满"）。
    - 选中 ↔ 未选中是 **500ms 变色淡入淡出**（设定卡与设置页同一节奏）：着色进度 `_t` 在 0↔1
      之间插值，外圈灰→蓝、实心圆按同一进度淡入淡出。**不要每帧 `setStyleSheet`**（会 polish + 重排）。
    - **自己不处理鼠标、让事件穿透到卡片**（`WA_TransparentForMouseEvents`）：
      2026-09-30 晚起**整张卡都可点切换**（用户口径：「点整张卡或圆点都可以切换」）——
      圆点保持"纯展示、不自己写 `mousePressEvent`"，点击直接落到 `_PresetCard` 上，
      于是「点圆点」与「点卡片」走的是**同一条**切换路径（不必在这里再写一份）。
      ★别把 `WA_TransparentForMouseEvents` 去掉改成自己接事件：那就有了两条切换路径。
    """

    DOT = 18
    BORDER = 1
    SOLID = 12
    ON = COLOR_BLUE          # 选中：外圈与实心圆同为主蓝
    IDLE = COLOR_BORDER        # 未选中：只有外圈，灰（与滑块关态、行边框同色）
    FADE_MS = 500

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self._checked = bool(checked)
        # 着色进度：0 = 未选中（只画灰外圈），1 = 选中（蓝外圈 + 实心圆）。
        # 绘制读 `_t` 而不是 `_checked`，切换才是渐变而非瞬间跳变。
        self._t = 1.0 if self._checked else 0.0
        self.setFixedSize(self.DOT, self.DOT)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(self.FADE_MS)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._set_t)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, on: bool, animate: bool = True) -> None:
        """拨到选中 / 未选中。`animate=False` 直接落终态（构建期用，省一次无谓动画）。"""
        on = bool(on)
        if on == self._checked:
            return
        self._checked = on
        target = 1.0 if on else 0.0
        self._anim.stop()
        if not animate:
            self._set_t(target)
            return
        self._anim.setStartValue(self._t)   # 从当前进度续上，连点两次不会闪
        self._anim.setEndValue(target)
        self._anim.start()

    def _set_t(self, value) -> None:
        self._t = float(value)
        self.update()

    def paintEvent(self, _e):  # noqa: N802 (Qt 命名)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        s, b, t = self.DOT, self.BORDER, self._t
        outer = QRectF(b / 2, b / 2, s - b, s - b)
        p.setPen(QPen(_mix_color(self.IDLE, self.ON, t), b))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(outer)                 # 外圈：灰 → 蓝，全程可见
        if t > 0.0:
            inner = QRectF((s - self.SOLID) / 2, (s - self.SOLID) / 2, self.SOLID, self.SOLID)
            p.setPen(Qt.NoPen)
            p.setBrush(_fade_color(self.ON, t))
            p.drawEllipse(inner)             # 实心圆：随进度淡入 / 淡出
        p.end()

class _PresetCard(_HoverRow, QFrame):
    """「预设」区块里的一张预设卡（2026-09-30）。

    用户口径：卡片样式**类似设置界面**（= `_SettingRow` 那张卡：白底 / 圆角 12 / 1px `#CBD5E1` /
    高 58px），自左向右依次是「实心圆单选 → 预设命名 → 蓝底白字『查看』」。

    - ★★**整张卡可点 = 切换到这张预设**（2026-09-30 晚用户口径：「点整张卡或圆点都可以切换，
      **但点击右侧的按钮不会切换**」）：
        · 切换落在 `mouseReleaseEvent`（不是 press）—— 按下去又拖出去松手 **不算**点击，
          判据是"松开时指针还在卡里"（`self.rect().contains(...)`）；
        · 「点右侧按钮不切换」**天然成立**，不需要额外判断：`QPushButton` 会把落在自己身上的
          按下/松开**自己吃掉**（它要 press+release 成对才发 `clicked`），父控件根本收不到；
        · 圆点也一样（`WA_TransparentForMouseEvents` ⇒ 事件穿透上来），所以"点圆点"与
          "点卡片"共用这一条路径，**没有第二份切换逻辑**。
    - ★★**悬停效果 = 与「管理 API」/「管理唤醒词」的卡片同一条**（2026-09-30 晚·第五批，用户口径
      「鼠标悬停时卡片的变化效果参照管理 api 和管理唤醒词里的卡片效果」）：
      **底色 200ms 由白 `#FFFFFF` 渐到淡蓝 `#E6F1FB`，描边全程保持 `#CBD5E1`**。
      实现方式是与 `_ApiRow` / `_WakeRow` / `_PermRow` **共用 `_HoverRow` 混入类**
      （`_make_hover_anim` + `enterEvent` / `leaveEvent` → `_apply_bg(t)`）—— 四处视觉必须一致，
      改一处等于改四处。
      ★这推翻了同日早先的「只把描边染蓝、底色保持白」：那时的顾虑是「整块填色会盖过
        『这张选中了』的实心圆观感」，实测淡蓝底上圆点的灰圈 / 蓝实心圆都还看得清
        （对照图 `docs/screenshots/manage-preset-hover.png`）。★改需求时记得复核这条注释。
    - ★早先还有一条「本页只有『查看』可点、不做整行 hover」的口径 —— 那条随「整卡可点」一起反转了：
      卡片成了主操作，就必须有可点反馈。**只要卡片还能点，hover 就不能删。**
    - 单选状态由 `checked` 参数决定、**不写死**：由调用方按「哪张是角色 `persona` 指向的那份」传值。
      切换后**不重建卡片**，只调 `set_checked()` —— 保住那颗圆点 500ms 的变色动画
      （重建的话新圆点直接落终态，看起来像"瞬移"）。
    - 名称是单行 `QLabel` ⇒ 横向策略设 `Ignored` + `resizeEvent` 里按当前宽度右侧省略：
      不这么做，长预设名会把行顶宽、把右边那颗「查看」挤出可视区（`_SettingRow` 踩过同一个坑）。
    """

    def __init__(self, name: str, checked: bool, on_view, on_switch=None, parent=None):
        super().__init__(parent)
        self.setObjectName("presetCard")
        self.setFixedHeight(58)
        self._name_text = str(name)
        self._on_switch = on_switch
        self._hover = 0.0          # 0=白, 1=淡蓝（与 `_ApiRow` / `_WakeRow` 同一套）
        # 整卡可点 ⇒ 给个"手型"，否则用户不知道点得动（「查看」那颗按钮自带同一个光标）
        if on_switch is not None:
            self.setCursor(Qt.PointingHandCursor)
        hl = QHBoxLayout(self)
        hl.setContentsMargins(16, 8, 12, 8)
        hl.setSpacing(10)

        self._dot = _PresetDot(checked)
        hl.addWidget(self._dot, 0, Qt.AlignVCenter)

        self._name = QLabel(self._name_text)
        self._name.setStyleSheet(('color:' + COLOR_BLUE_DARK + '; font-size:13px; background:transparent;'))
        self._name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        hl.addWidget(self._name, 1)

        self._view_btn = QPushButton("查看")
        self._view_btn.setObjectName("presetViewBtn")
        self._view_btn.setCursor(Qt.PointingHandCursor)
        # ★NoFocus：与权限页行内按钮同一条理由 —— 这类临时操作按钮不该进键盘焦点链，
        #   否则关掉弹窗后焦点被移交给别的控件，滚动区会 ensureWidgetVisible 去追它。
        self._view_btn.setFocusPolicy(Qt.NoFocus)
        self._view_btn.setFixedHeight(28)
        self._view_btn.clicked.connect(lambda _=False: on_view())
        hl.addWidget(self._view_btn, 0, Qt.AlignVCenter)

        # hover 渐变：复用 `_HoverRow` 的那条 **200ms** 动画（`valueChanged` → `_apply_bg(t)`），
        # 与 `_ApiRow` / `_WakeRow` 同款 —— 底色白 → 淡蓝、描边不动。
        self._hover_anim = self._make_hover_anim(200)
        # ★布局装完之后再落一次底色：构造期就 `setStyleSheet` 会多触发一轮无用 polish。
        self._apply_bg(0.0)

    def _apply_bg(self, t: float):
        """把 hover 强度 `t`（0 = 白 → 1 = 淡蓝）落到样式表上。

        ★**与 `_ApiRow._apply_bg` / `_WakeRow._apply_bg` 是同一条插值**（白 `#FFFFFF` →
          `#E6F1FB`）、**描边一律 `#CBD5E1`**（hover 不染蓝）、圆角同为 12px ——
          三处必须保持一致，改一处等于改三处。
        """
        self._hover = float(t)
        r = int(255 + (230 - 255) * t)
        g = int(255 + (241 - 255) * t)
        b = 255
        self._set_surface(QColor(r, g, b), COLOR_BORDER, PAGE_CARD_RADIUS)
        self.setStyleSheet(
            f"QFrame#presetCard{{background:rgb({r},{g},{b}); border:1px solid {COLOR_BORDER}; border-radius:{PAGE_CARD_RADIUS}px;}}"
            + ('QFrame#presetCard QLabel{background:transparent;}QPushButton#presetViewBtn{background:' + COLOR_BLUE + '; color:' + COLOR_WHITE + '; border:none; border-radius:8px; padding:4px 12px; font-size:12px;}QPushButton#presetViewBtn:hover{background:' + COLOR_BLUE_HOVER + ';}')
        )

    def set_checked(self, on: bool, animate: bool = True) -> None:
        """只拨那颗圆点（**不重建**卡片）—— 切换后保住 500ms 变色动画的入口。"""
        self._dot.setChecked(on, animate=animate)

    def mouseReleaseEvent(self, e):  # noqa: N802 (Qt 命名)
        """松开鼠标 ⇒ 切到这张预设（★判据见类 docstring：落在「查看」上的事件收不到、不必特判）。"""
        super().mouseReleaseEvent(e)
        if e.button() != Qt.LeftButton:
            return
        # 按下去又拖到卡外才松手 ⇒ 不算点击（`QPushButton` 同一套规矩，用户习惯一致）
        if not self.rect().contains(e.position().toPoint()):
            return
        if self._on_switch is not None:
            self._on_switch()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        avail = self._name.width()
        if avail > 0 and self._name_text:
            # 一律拿**原文**去省略：宽度变回去时能自动还原，不会越省略越短
            self._name.setText(
                self._name.fontMetrics().elidedText(self._name_text, Qt.ElideRight, avail)
            )

class PresetPanel(_MessagePanel, QWidget):
    """设定卡面板（管理区，2026-09-30）：显示**当前角色**的设定预设。

    结构与其他管理 / 设置面板同一条：标题 → 滚动区 → 底部消息行（`_panel_bottom`）。
    页面内容只有「预设」一个分组（`_group_header`）—— 将来的「自定义」区块接在它**下面**。
    ★卡片顺序 = 配置里的列表顺序，**选中态不改变位置**（用户口径）。
    """

    def __init__(self, cfg, role_key, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.role_key = role_key
        self._cards = []      # 当前页上的卡片引用，切换后只拨圆点、**不重建**（见 `_sync_checked`）
        self._build()
        self._apply_style()
        self._rebuild()

    def set_role(self, role_key):
        """跟随当前角色（与 `WakeWordPanel.set_role` 同一套做法）。"""
        self.role_key = role_key
        self._rebuild()

    def _build(self):
        lay = QVBoxLayout(self)
        # 与 4.11 / 4.13 同一套底部尺寸：底边距 4 + 消息行前间距 4 + 消息行 16 = 24px
        lay.setContentsMargins(24, 20, 24, TAIL_BOTTOM)
        lay.setSpacing(14)
        _panel_title(lay, "设定卡")
        self._scroll, self._body, self._body_lay, self._msg_label = _panel_bottom(lay)

    def _apply_style(self):
        self.setStyleSheet(('QWidget { background:' + COLOR_WHITE + '; color:' + COLOR_TEXT + '; font-size:13px; }'))

    def _role(self) -> dict:
        role = self.cfg.get("roles", {}).get(self.role_key)
        return role if isinstance(role, dict) else {}

    def _presets(self) -> list:
        presets = self._role().get("presets")
        return presets if isinstance(presets, list) else []

    def current_name(self) -> str:
        """**哪张卡是选中的**：presets 里 `persona` == 角色 `persona` 的那一张。

        ★判据只用「当前生效的人设」这一个事实（见 `config.DEFAULT_CONFIG` 里 roles 的注释）
          —— 不引入 `current_preset` 之类的第二份状态：两份状态一旦漂移，
          页面上显示的是这一份、实际用的是那一份，而且**不会有任何报错**。
        ★两边都是**人设全文**（`config.resolve_persona_text` 在 `load_config` 里统一解析过），
          **逐字相等**才算选中 —— 所以「切换」只要把那串文本写进 `role["persona"]` 就完事，
          本函数**一个字都不用改**。
        """
        current = str(self._role().get("persona") or "").strip()
        for item in self._presets():
            if isinstance(item, dict) and str(item.get("persona") or "").strip() == current:
                return str(item.get("name") or "")
        return ""

    def refresh(self):
        self._rebuild()

    def _rebuild(self):
        _clear_body(self._body_lay)
        self._cards = []
        _group_header(self._body_lay, "预设")
        presets = [p for p in self._presets() if isinstance(p, dict)]
        if not presets:
            _hint_tip(self._body_lay, "当前角色还没有预设。")
            return
        current = self.current_name()
        for item in presets:
            name = str(item.get("name") or "")
            card = _PresetCard(
                name, name == current,
                lambda n=name, i=item: self._on_view(n, i),
                on_switch=lambda i=item: self._on_switch(i),
            )
            self._cards.append(card)
            self._body_lay.addWidget(card)
        self._body_lay.addStretch(1)

    def _on_switch(self, item):
        """点卡片（或圆点）⇒ **把这张预设切为当前使用**（2026-09-30 晚；本页从"只读"变成有交互）。

        写回的是 `role["persona"]` —— 它同时是「哪张卡选中」的**唯一判据**（不设第二份指针）；
        而 `main.py` 每轮回复都重新读一次 cfg ⇒ **下一句话就用新设定**，不必重启。
        ★已经是这张 ⇒ **直接返回、不写盘**（否则"点一下当前那张"也会产生一次磁盘写 + 一条回执）。
        ★卡内容为空 ⇒ 只提示、不切（切过去等于把 system prompt 变空，模型会丢掉全部人设）。
        ★落盘走 `save_config`：这一步把**人设全文**写进 `config.json`，此后运行时就
          **不再读 `persona/*.md`** 了（用户口径"直接读设定卡"；取舍见 docs/02 §25.17）。
        """
        name = str(item.get("name") or "")
        text = resolve_persona_text(item.get("persona"))
        role = self._role()
        if not text:
            self._msg(f"「{name}」没有内容，不能切换。", error=True)
            return
        if text == str(role.get("persona") or ""):
            return
        role["persona"] = text
        save_config(self.cfg)
        self._sync_checked()
        self._msg(f"已切换到「{name}」。", error=False)

    def _sync_checked(self):
        """按当前 cfg **只拨圆点**（不重建卡片）⇒ 卡片顺序、滚动位置都不动，还保住变色动画。"""
        current = self.current_name()
        for card in getattr(self, "_cards", []):
            card.set_checked(card._name_text == current)

    def _on_view(self, name, item):
        """「查看」：把**这张卡自带的人设全文**里的四条 + 「回复语言」装进弹窗。

        ★内容与实际喂给模型的**是同一串字符**（都取自 `presets[*].persona`）⇒
          这一页不可能出现"看着是 A、实际用的是 B"。
        """
        fields = persona_sections_from_text(resolve_persona_text(item.get("persona")))
        rows = [(title, fields.get(key) or PRESET_EMPTY) for key, title, _head in _PRESET_FIELDS]
        rows.append(("回复语言", preset_language_name()))
        PresetViewDialog.view(self, name, rows)
