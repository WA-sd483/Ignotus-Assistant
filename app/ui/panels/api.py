# -*- coding: utf-8 -*-
"""GUI api; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_BLUE, COLOR_BLUE_BORDER, COLOR_BLUE_DARK, COLOR_BLUE_HOVER, COLOR_BLUE_LIGHT, COLOR_BORDER, COLOR_DANGER, COLOR_DANGER_BG, COLOR_INPUT_BG, COLOR_SUCCESS, COLOR_TEXT, COLOR_TEXT_MUTED, COLOR_WHITE)

from ..common import *
from ..widgets.navigation import _HoverRow

class _ApiRow(_HoverRow, QFrame):
    """API 列表行：默认折叠只显示名称；hover 淡蓝渐变 0.2s；点击展开双倍显示 key + 编辑/删除按钮；删除需确认。"""
    COLLAPSED_H = 60
    EXPANDED_H = 120

    def __init__(self, entry: dict, panel, parent=None):
        super().__init__(parent)
        self.entry = entry
        self.panel = panel
        self._hover = 0.0  # 0=白, 1=淡蓝
        self._expanded = False
        self.setObjectName("apiRow")
        self._apply_bg(0.0)
        self.setCursor(Qt.PointingHandCursor)
        # 主体布局：两行各 60px 高（未展开只显示第 1 行，展开显示两行）
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 0, 12, 0)
        v.setSpacing(0)
        # 第 1 行：API 名称，60px 高，垂直居中
        self._name_lbl = QLabel(f"<b>{entry.get('name','')}</b>")
        self._name_lbl.setStyleSheet(('color:' + COLOR_BLUE_DARK + '; font-size:14px; background:transparent;'))
        self._name_lbl.setFixedHeight(60)
        self._name_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        v.addWidget(self._name_lbl)
        # 第 2 行：key + 编辑/删除，60px 高，内容垂直居中
        self._expand = QWidget()
        self._expand.setStyleSheet("background:transparent;")
        self._expand.setVisible(False)
        self._expand.setFixedHeight(60)
        hl = QHBoxLayout(self._expand)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(10)
        _model = (entry.get("model") or DEFAULT_MODEL).strip()
        self._key_lbl = QLabel(f"{mask_key(entry.get('api_key', ''))}   ·   模型 {_model}")
        self._key_lbl.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; background:transparent;'))
        self._key_lbl.setToolTip(
            f"接口地址：{entry.get('base_url') or DEFAULT_BASE_URL}\n模型名：{_model}"
        )
        hl.addWidget(self._key_lbl, 1, Qt.AlignVCenter)
        edit_btn = QPushButton("编辑")
        edit_btn.setObjectName("outlineBtn")
        edit_btn.setFixedWidth(64)
        edit_btn.setCursor(Qt.PointingHandCursor)
        edit_btn.clicked.connect(lambda _=False: panel._edit_row(entry, self))
        hl.addWidget(edit_btn, 0, Qt.AlignVCenter)
        del_btn = QPushButton("删除")
        del_btn.setObjectName("dangerBtn")
        del_btn.setFixedWidth(64)
        del_btn.setCursor(Qt.PointingHandCursor)
        del_btn.clicked.connect(lambda _=False: self._confirm_delete())
        hl.addWidget(del_btn, 0, Qt.AlignVCenter)
        v.addWidget(self._expand)
        # 折叠态固定最大高度（避免被 QVBoxLayout 拉伸）
        self.setMaximumHeight(self.COLLAPSED_H)
        # hover 渐变动画
        self._hover_anim = self._make_hover_anim(200)
        # 展开/收起高度动画（QTimer 手动驱动，避免 QPropertyAnimation 不生效）
        self._h_anim_timer = QTimer(self)
        self._h_anim_timer.setInterval(16)
        self._h_anim_timer.timeout.connect(self._h_anim_tick)

    def _apply_bg(self, t: float):
        self._hover = float(t)
        # 白色 #FFFFFF → 淡蓝 #E6F1FB
        r = int(255 + (230 - 255) * t)
        g = int(255 + (241 - 255) * t)
        b = 255
        self._set_surface(QColor(r, g, b), COLOR_BORDER, PAGE_CARD_RADIUS)
        self.setStyleSheet(
            f"QFrame#apiRow{{background:rgb({r},{g},{b}); border:1px solid {COLOR_BORDER}; border-radius:{PAGE_CARD_RADIUS}px;}}"
            + ('QFrame#apiRow QLabel{background:transparent;}QFrame#apiRow QWidget{background:transparent;}QPushButton#outlineBtn{background:transparent; color:' + COLOR_BLUE + '; border:1px solid ' + COLOR_BLUE + '; border-radius:8px; padding:4px 12px;}QPushButton#outlineBtn:hover{background:' + COLOR_BLUE_LIGHT + ';}QPushButton#dangerBtn{background:transparent; color:' + COLOR_DANGER + '; border:1px solid ' + COLOR_DANGER + '; border-radius:8px; padding:4px 12px;}QPushButton#dangerBtn:hover{background:' + COLOR_DANGER_BG + ';}')
        )

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            super().mousePressEvent(e)
            return
        pos = e.position().toPoint()
        # 只有点击上面名称行（y < 60）才展开/收起；下面展开区不触发
        if pos.y() >= self.COLLAPSED_H:
            super().mousePressEvent(e)
            return
        self._toggle_expand()
        e.accept()

    def _toggle_expand(self):
        self._expanded = not self._expanded
        target_h = self.EXPANDED_H if self._expanded else self.COLLAPSED_H
        start_h = self.height()  # 记录当前高度（展开前 60，收起前 120）
        if self._expanded:
            # 展开：先显示展开区（位于名称下方），再动画高度
            self._expand.setVisible(True)
        # 立即锁定当前高度，防止 setVisible 触发 layout 跳变到 sizeHint
        self.setMinimumHeight(start_h)
        self.setMaximumHeight(start_h)
        self._animate_height(target_h, duration=200)

    def _animate_height(self, target_h: int, duration: int = 200):
        self._h_anim_start = self.height()
        self._h_anim_end = target_h
        self._h_anim_steps = max(1, duration // 16)
        self._h_anim_step = 0
        self._h_anim_timer.start()

    def _h_anim_tick(self):
        self._h_anim_step += 1
        t = min(1.0, self._h_anim_step / self._h_anim_steps)
        h = int(self._h_anim_start + (self._h_anim_end - self._h_anim_start) * t)
        # 同时设最小和最大高度，让 layout 接受新高度
        self.setMinimumHeight(h)
        self.setMaximumHeight(h)
        if self._h_anim_step >= self._h_anim_steps:
            self._h_anim_timer.stop()
            # 动画结束后，按状态设置最终的高度限制
            if self._expanded:
                self.setMinimumHeight(self.EXPANDED_H)
                self.setMaximumHeight(self.EXPANDED_H)
            else:
                # 收起完成后再隐藏展开区（动画过程中已随高度上移被遮挡）
                self._expand.setVisible(False)
                self.setMinimumHeight(0)
                self.setMaximumHeight(self.COLLAPSED_H)

    def _confirm_delete(self):
        if ConfirmDialog.confirm(
            self, f"确定要删除 API「{self.entry.get('name','')}」吗？此操作不可撤销。"
        ):
            self.panel._delete(self.entry)

class _MessagePanel:
    """面板底部「一行提示」的公共实现（4 个面板共用）：绿色=成功，红色=失败。

    ★子类必须建好 `self._msg_label`（`_panel_bottom()` 返回值之一）。默认参数 `error=False`
    兼容两种旧签名（有的面板原先没有默认值）。
    """

    def _msg(self, text, error=False):
        color = COLOR_DANGER if error else COLOR_SUCCESS
        _animate_message(self._msg_label, text, color)

class ApiPanel(_MessagePanel, QWidget):
    """嵌入右侧的 API 管理面板：当前角色的当前 API + 列表 + 添加。

    ★★2026-10-02（用户口径「每个角色用独立的列表，可以用同个 key，但命名是分开显示的」）：
      数据层 API 是**每个角色一份完全独立的列表**（`cfg["apis"][role]` /
      `cfg["current_api"][role]`），同一个 key 在两个角色下各录一次、名字各起各的，
      删一边不影响另一边 —— **这条没变**。
    ★★2026-10-02 用户点二：面板上的**「配置哪个角色」那一行删掉了** —— 用户不要
      在这个页面上切角色。`_role_key` 因此固定在「进来时的当前角色」
      （`cfg["current_role"]`，`__init__` 里定），本页所有操作只碰它的那一份。
    ★「管理 API」标题旁那个 **?** 是用户点一要求的说明入口（圆圈框住问号）。
    ★**整页可滚**（用户点三）：`_scroll` 把标题 / 卡片 / 按钮 / 列表 / 提示**全包**进去 ——
      原来只有「已有 API」那段是滚动区，悬在半截中间的滚动条很怪。
    """

    HELP_D = 16          # ? 按钮直径（≈ 标题 16px 字号的**三分之二**，用户口径）
    TITLE_PX = 16        # 标题字号（上面那句"三分之二"是相对它算的）

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._key_visible = False
        # ★本页操作哪个角色：**固定**取进面板时的当前角色（顶层那行「配置哪个角色」
        #   已按用户口径删掉，页面内不再切角色）；取不到就落到角色清单第一位。
        self._role_key = str(cfg.get("current_role") or (role_keys(cfg)[0]))
        if self._role_key not in role_keys(cfg):
            self._role_key = role_keys(cfg)[0]
        self._build()
        self._apply_style()
        self.refresh()

    # ---- 数据 ----
    def _role_apis(self) -> list:
        """**正在编辑的那个角色**的列表 —— 就地建好并返回（返回临时 list 会改了个寂寞）。

        ★必须返回 cfg 里那个**真的列表对象**：下面所有增删都是就地改它 / 换它，
          而不是改一个副本（改副本 = 界面上看着成了、落盘却没变，最阴的一种）。
        """
        apis = self.cfg.get("apis")
        if not isinstance(apis, dict):
            apis = {}
            self.cfg["apis"] = apis
        lst = apis.get(self._role_key)
        if not isinstance(lst, list):
            lst = []
            apis[self._role_key] = lst
        return lst

    def _role_display(self, role_key: str) -> str:
        roles = self.cfg.get("roles")
        name = ""
        if isinstance(roles, dict) and isinstance(roles.get(role_key), dict):
            name = str(roles[role_key].get("name") or "").strip()
        return name or str(role_key)

    def _build(self):
        # ★整页滚动（2026-10-02 用户点三）：内容超出窗口高度时**整页**滑动。
        #   原来只有「已有 API」那一段是 QScrollArea ⇒ 滚动条悬在页面中间、上半截永远滑不动。
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea { background:transparent; border:none; }")
        self._scroll.setVerticalScrollBar(_SmoothScrollBar())
        # ★这一层是「整页」的容器：下面每一块都挂到它的 lay 上，最后整体交给滚动区。
        # ★★2026-10-02（用户报「当前 API 那一条底色不统一」+ 主按钮看不见了）：这一层
        #   **故意不设** `setStyleSheet("background:transparent;")`。
        #   Qt 的规矩是「样式表设在某个控件上 ⇒ 对它**自己**、以及它的**全部子孙**生效」，
        #   所以那句 transparent 会把整棵子树里的 `background` 全压成透明：
        #   卡片 `QFrame#card{#F6FAFF}` 变白、主按钮 `QPushButton{#378ADD}` 成了
        #   「白底 + 白字」（**整个按钮看不见**，而它不报错、结构断言也照样绿）。
        #   offscreen 抓像素实测：卡片 #FFFFFF / 按钮 #FFFFFF；**只把这一句删掉** ⇒
        #   卡片 #F6FAFF、按钮 #378ADD。而「重设面板样式」/「把这句挪到最后」/
        #   「改写成 `QWidget{background:transparent}`」**都无效** —— 唯一的解就是不在这里设样式。
        #   ⇒ 页面底色由滚动区视口兜住（白），本来也不需要这句。**别再加回来。**
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        # 标题 + 问号说明（2026-10-02 用户点一：圆圈框住问号，点开是"API 从哪来"）
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(6)
        title = QLabel("管理 API")
        title.setStyleSheet(
            ('font-size:%dpx; font-weight:bold; color:' + COLOR_BLUE_DARK + '; background:transparent;')
            % self.TITLE_PX
        )
        title_row.addWidget(title, 0, Qt.AlignVCenter)
        self.help_btn = QPushButton("?")
        self.help_btn.setCursor(Qt.PointingHandCursor)
        self.help_btn.setFixedSize(self.HELP_D, self.HELP_D)
        self.help_btn.setToolTip("API Key需要从各模型的开放平台获取。")
        self.help_btn.setStyleSheet(
            ('QPushButton{background:transparent; color:' + COLOR_BLUE + '; border:1px solid ' + COLOR_BLUE + '; border-radius:%dpx; font-size:11px; font-weight:bold; padding:0;}QPushButton:hover{background:' + COLOR_BLUE_LIGHT + ';}')
            % (self.HELP_D // 2)
        )
        self.help_btn.clicked.connect(self._show_help)
        title_row.addWidget(self.help_btn, 0, Qt.AlignVCenter)
        title_row.addStretch(1)
        lay.addLayout(title_row)

        # 卡片：当前 API
        current_card = SquircleFrame(COLOR_INPUT_BG, COLOR_BLUE_BORDER, 12.0)
        current_card.setObjectName("card")
        cl = QVBoxLayout(current_card)
        cl.setContentsMargins(16, 14, 16, 14)
        cl.setSpacing(10)
        # ★文案：2026-10-02 用户口径「管理 API 下的『当前使用的 API』文本改为『当前 API』」。
        #   （★「管理 API / 已有 API」都是这个写法，所以这里也留一个空格。）
        self._cur_head = QLabel("当前 API")
        # ★★背景**必须显式透明**：面板级样式里有 `QWidget { background:#FFFFFF; }`，
        #   它会命中卡片里的每一个 QLabel ⇒ 这一行会渲染成一条**白带**。
        #   透明 = 露出卡片的底色。
        #   ★卡片底色 = `#F6FAFF` —— 也就是用户口径里的 **H213S4B100**
        #     （HSB 213/4%/100%，即 design.md §1 那个「输入框淡蓝」，**没有新增颜色**）。
        #     ⚠️卡片那条 `QFrame#card` 规则只有在**不给 `page` 设样式表**时才生效，
        #       见 `_build()` 开头的长注释（这条踩过，别再退回白底）。
        self._cur_head.setStyleSheet("background:transparent;")
        cl.addWidget(self._cur_head)
        self.api_combo = HoverComboBox()
        self.api_combo.currentIndexChanged.connect(self._on_api_select)
        cl.addWidget(self.api_combo)
        info_row = QHBoxLayout()
        self.api_info_label = SquircleLabel("", fill=COLOR_INPUT_BG, border=COLOR_BLUE_BORDER, radius=12.0)
        self.api_info_label.setWordWrap(True)
        self.api_info_label.setStyleSheet(
            ('background:transparent; padding:8px 12px; color:' + COLOR_TEXT + ';')
        )
        info_row.addWidget(self.api_info_label, 1)
        self.toggle_key_btn = QPushButton("显示 Key")
        self.toggle_key_btn.setObjectName("outlineBtn")
        self.toggle_key_btn.clicked.connect(self._toggle_key)
        info_row.addWidget(self.toggle_key_btn)
        cl.addLayout(info_row)
        lay.addWidget(current_card)

        # 操作按钮行
        btn_row = QHBoxLayout()
        self.add_api_btn = QPushButton("添加 API")
        self.add_api_btn.clicked.connect(self._add_api)
        btn_row.addWidget(self.add_api_btn)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)

        list_label = QLabel("已有 API")
        list_label.setStyleSheet(('font-weight:bold; color:' + COLOR_TEXT + '; background:transparent;'))
        lay.addWidget(list_label)

        # ★列表**不再是**自己的滚动区了：整页那一个滚动区说了算（见方法开头）。
        #   这里只要一个纯容器，按行数自然长高 ⇒ 撑出整页的滚动区间。
        self._list_container = QWidget()
        self._list_container.setStyleSheet("background:transparent;")
        self._list_lay = QVBoxLayout(self._list_container)
        self._list_lay.setContentsMargins(0, 0, 8, 0)
        self._list_lay.setSpacing(8)
        lay.addWidget(self._list_container)

        # 消息标签排在列表之后（内容短时用末尾 stretch 顶住，不会浮在半空）
        self._msg_label = QLabel("")
        self._msg_label.setWordWrap(True)
        lay.addWidget(self._msg_label)

        # 末尾 stretch：内容不够高时把上面几块顶在顶部，而不是被均分拉散
        lay.addStretch(1)

        self._scroll.setWidget(page)
        outer.addWidget(self._scroll, 1)

    def _apply_style(self):
        self.setStyleSheet(
            ('QWidget { background:' + COLOR_WHITE + '; color:' + COLOR_TEXT + '; font-size:13px; }QLineEdit { background:' + COLOR_INPUT_BG + '; border:1px solid ' + COLOR_BLUE_BORDER + '; border-radius:15px; padding:6px 12px; }QPushButton { background:' + COLOR_BLUE + '; color:white; border:none; border-radius:8px; padding:8px 18px; font-weight:bold; }QPushButton:hover { background:' + COLOR_BLUE_HOVER + '; }QPushButton#outlineBtn { background:transparent; color:' + COLOR_BLUE + '; border:1px solid ' + COLOR_BLUE + '; border-radius:8px; padding:6px 14px; }QPushButton#outlineBtn:hover { background:' + COLOR_BLUE_LIGHT + '; }QPushButton#dangerBtn { background:transparent; color:' + COLOR_DANGER + '; border:1px solid ' + COLOR_DANGER + '; border-radius:8px; padding:4px 12px; }QPushButton#dangerBtn:hover { background:' + COLOR_DANGER_BG + '; }QFrame#card { background:' + COLOR_INPUT_BG + '; border:1px solid ' + COLOR_BLUE_BORDER + '; border-radius:12px; }')
        )

    def refresh(self):
        self.api_combo.blockSignals(True)
        self.api_combo.clear()
        names = [a.get("name") for a in self._role_apis()]
        self.api_combo.addItems(names)
        cur = current_api_name(self.cfg, self._role_key)
        if cur in names:
            self.api_combo.setCurrentIndex(names.index(cur))
        self.api_combo.blockSignals(False)
        self._refresh_api_info()
        self._rebuild_list()

    def _show_help(self):
        """标题旁那个 **?**：弹「API Key 从哪来」的说明卡（里面的链接可点开）。"""
        ApiHelpDialog.show_help(self)

    def _current_entry(self):
        return get_current_api(self.cfg, self._role_key)

    def _refresh_api_info(self):
        entry = self._current_entry()
        if not entry:
            self.api_info_label.setText("尚未添加 API")
            self.toggle_key_btn.setEnabled(False)
            return
        self.toggle_key_btn.setEnabled(True)
        key = entry.get("api_key", "")
        if self._key_visible:
            shown = key
            self.toggle_key_btn.setText("隐藏 Key")
        else:
            shown = mask_key(key)
            self.toggle_key_btn.setText("显示 Key")
        self.api_info_label.setText(f"key：{shown}")

    def _on_api_select(self):
        set_current_api(self.cfg, self.api_combo.currentText(), self._role_key)
        self._key_visible = False
        save_config(self.cfg)
        self._refresh_api_info()
        self._rebuild_list()

    def _toggle_key(self):
        self._key_visible = not self._key_visible
        self._refresh_api_info()

    def _add_api(self):
        existing = [a.get("name") for a in self._role_apis()]
        dlg = ApiFormDialog(
            "添加 API",
            [
                ("name", "AI 名称：", "例如：爱丽丝", "", False),
                ("api_key", "API Key：", "sk-...", "", True),
                # ★第 6 项 = 下拉候选项（2026-10-02 用户点：这两项改成下拉选择，方便些）。
                #   地址项的元素是 `(显示文本, 纯地址)` 二元组 —— 纯地址挂 userData，
                #   `get()` 优先取它（否则会把「DeepSeek · https://…」整串存进 config）。
                #   模型项的候选项**交给联动按地址填**（空 list = 待补），别在这儿写死 ——
                #   写死了「编辑一条方舟条目」时就会错配成 DeepSeek 的模型。
                ("base_url", "接口地址：", "", DEFAULT_BASE_URL, False, providers.address_items()),
                ("model", "模型名：", "", DEFAULT_MODEL, False, []),
                # 第 7 项 "checkbox" ⇒ 勾选项（2026-12-17 视觉方案 §3.5：不按模型名维护名单）
                ("vision", "支持看图", "", False, False, None, "checkbox"),
            ],
            self,
        )
        dlg.exec()
        if not dlg.confirmed():
            return
        name = dlg.get("name")
        key = dlg.get("api_key")
        if not name or not key:
            self._msg("名称与 API Key 不能为空。", error=True)
            return
        # ★重名只在**这个角色**的列表里查：同一个 key/名字在另一个角色下可以再录一份
        #   （用户口径「命名是分开显示的」——两边本来就该能各起各的名字）。
        if name in existing:
            self._msg(f"名称「{name}」在「{self._role_display(self._role_key)}」下已存在，请换一个。",
                      error=True)
            return
        self._role_apis().append({
            "name": name,
            "api_key": key,
            # ★再过一道 `base_url_of`（**双保险**）：`get()` 是按**文本**反查候选项拿
            #   userData 的，可用户要是**手改了**那一行（比如在
            #   「DeepSeek · https://api.deepseek.com」后头补了个 `/v1`），文本就匹配不上
            #   任何候选项 ⇒ `get()` 只能原样吐回那串**带「名 · 」前缀**的文本 ⇒ 存进
            #   config 后 `ai.py` 拿它拼 URL ⇒ **请求全挂**（而且不报错）。这里再剥一层。
            "base_url": providers.base_url_of(dlg.get("base_url")) or DEFAULT_BASE_URL,
            "model": dlg.get("model") or DEFAULT_MODEL,
            "vision": bool(dlg.get("vision")),
        })
        # 新添加的即成为**该角色**的当前 API（只影响这一个角色，另一个纹丝不动）
        set_current_api(self.cfg, name, self._role_key)
        save_config(self.cfg)
        self.refresh()
        self._msg(f"已为「{self._role_display(self._role_key)}」添加「{name}」并切换为当前 API。",
                  error=False)

    def _rebuild_list(self):
        # 记录当前展开的 API 名称，重建后恢复展开状态（编辑等操作不收起）
        expanded_names = set()
        for i in range(self._list_lay.count()):
            item = self._list_lay.itemAt(i)
            w = item.widget()
            if isinstance(w, _ApiRow) and w._expanded:
                expanded_names.add(w.entry.get("name"))
        while self._list_lay.count():
            item = self._list_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        apis = self._role_apis()
        if not apis:
            empty = QLabel("暂无 API，点击上方「添加 API」开始。")
            empty.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; padding:10px;'))
            self._list_lay.addWidget(empty)
            return
        for a in apis:
            row = self._build_row(a)
            self._list_lay.addWidget(row)
            # 恢复之前展开的行
            if a.get("name") in expanded_names:
                row._expanded = True
                row._expand.setVisible(True)
                row.setMinimumHeight(row.EXPANDED_H)
                row.setMaximumHeight(row.EXPANDED_H)
        # 底部 stretch 把额外空间推到底部，避免列表项被拉伸填满空白
        self._list_lay.addStretch(1)

    def _build_row(self, entry):
        return _ApiRow(entry, self)

    def _edit_row(self, entry, row_frame):
        # 编辑 API：名称 / 接口地址 / 模型名（API Key 保持不变，避免误改）
        old_name = entry.get("name")
        # ★地址初值给**纯地址**就行：`ApiFormDialog._select_initial` 会先按显示文本、
        #   再按候选项的 userData（就是纯地址）去找 —— 找到就高亮到那一家、并显示成
        #   「服务商名 · 地址」；不在表里（自定义地址）⇒ 原样显示原文。
        _url0 = entry.get("base_url") or DEFAULT_BASE_URL
        dlg = ApiFormDialog(
            "编辑 API",
            [
                ("name", "AI 名称：", "例如：爱丽丝", old_name or "", False),
                ("base_url", "接口地址：", "", _url0, False, providers.address_items()),
                # 模型初值 = 条目里存的原值（自定义过的模型名靠 `preserve_unknown` 留住）
                ("model", "模型名：", "", entry.get("model") or DEFAULT_MODEL, False, []),
                ("vision", "支持看图", "", bool(entry.get("vision")), False, None, "checkbox"),
            ],
            self,
        )
        dlg.exec()
        if not dlg.confirmed():
            return
        new_name = dlg.get("name")
        if not new_name:
            self._msg("名称不能为空。", error=True)
            return
        # 重名校验（排除自己；★只在**这个角色**的列表里查）
        others = [a.get("name") for a in self._role_apis() if a is not entry]
        if new_name in others:
            self._msg(f"名称「{new_name}」在「{self._role_display(self._role_key)}」下已存在。",
                      error=True)
            return
        entry["name"] = new_name
        # ★双保险，理由同 `_add_api`（用户手改那一行 ⇒ 文本匹配不上候选项 ⇒ 会漏出前缀）
        entry["base_url"] = providers.base_url_of(dlg.get("base_url")) or DEFAULT_BASE_URL
        entry["model"] = dlg.get("model") or DEFAULT_MODEL
        entry["vision"] = bool(dlg.get("vision"))
        if current_api_name(self.cfg, self._role_key) == old_name:
            set_current_api(self.cfg, new_name, self._role_key)
        save_config(self.cfg)
        self.refresh()
        self._msg(f"已保存「{new_name}」。", error=False)

    def _delete(self, entry):
        """执行删除（确认框已由 _confirm_delete 弹过，这里不再重复确认）。

        ★只从**这个角色**的列表里摘掉它 —— 同一个 key 挂在另一个角色下时，
          那边的那一份**原样保留**（这正是「独立列表」的意义）。
        """
        name = entry.get("name")
        remaining = [a for a in self._role_apis() if a is not entry]
        self.cfg["apis"][self._role_key] = remaining
        if current_api_name(self.cfg, self._role_key) == name:
            set_current_api(self.cfg, remaining[0]["name"] if remaining else "", self._role_key)
        save_config(self.cfg)
        self.refresh()
        self._msg(f"已删除「{name}」。", error=False)

class _WakeRow(_HoverRow, QFrame):
    """唤醒词行：白底圆角、hover 淡蓝渐变、词 + 删除按钮（样式同 API 行）。"""

    def __init__(self, word, panel, parent=None):
        super().__init__(parent)
        self.word = word
        self.panel = panel
        self._hover = 0.0
        self.setObjectName("wakeRow")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(44)
        hl = QHBoxLayout(self)
        hl.setContentsMargins(16, 0, 12, 0)
        hl.setSpacing(10)
        lbl = QLabel(word)
        lbl.setStyleSheet(('color:' + COLOR_BLUE_DARK + '; font-size:14px; background:transparent;'))
        hl.addWidget(lbl, 1)
        del_btn = QPushButton("删除")
        del_btn.setObjectName("dangerBtn")
        del_btn.setFixedWidth(56)
        del_btn.setCursor(Qt.PointingHandCursor)
        del_btn.clicked.connect(lambda _=False: panel._delete_word(word))
        hl.addWidget(del_btn)
        self._hover_anim = self._make_hover_anim(200)
        # layout 之后再设样式，避免构造期间 QPainter 状态异常导致警告
        self._apply_bg(0.0)

    def _apply_bg(self, t):
        self._hover = float(t)
        # 白 #FFFFFF → 淡蓝 #E6F1FB
        r = int(255 + (230 - 255) * t)
        g = int(255 + (241 - 255) * t)
        b = 255
        self._set_surface(QColor(r, g, b), COLOR_BORDER, PAGE_CARD_RADIUS)
        self.setStyleSheet(
            f"QFrame#wakeRow{{background:rgb({r},{g},{b}); border:1px solid {COLOR_BORDER}; border-radius:{PAGE_CARD_RADIUS}px;}}"
            + ('QFrame#wakeRow QLabel{background:transparent;}QPushButton#dangerBtn{background:transparent; color:' + COLOR_DANGER + '; border:1px solid ' + COLOR_DANGER + '; border-radius:8px; padding:4px 12px;}QPushButton#dangerBtn:hover{background:' + COLOR_DANGER_BG + ';}')
        )

class WakeWordPanel(_MessagePanel, QWidget):
    """嵌入右侧的唤醒词管理面板。"""

    def __init__(self, cfg, role_key, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.role_key = role_key
        self._build()
        self._apply_style()
        self._rebuild()

    def set_role(self, role_key):
        self.role_key = role_key
        # 标题与左栏导航项（MANAGE_ITEMS 的「管理唤醒词」）保持同名，避免同一页两个叫法
        self.title_label.setText(f"管理唤醒词 - {self.cfg['roles'][role_key].get('name', role_key)}")
        self._rebuild()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        # 标题
        self.title_label = QLabel()
        self.title_label.setStyleSheet(('font-size:16px; font-weight:bold; color:' + COLOR_BLUE_DARK + '; background:transparent;'))
        lay.addWidget(self.title_label)

        # 添加唤醒词按钮（蓝色镂空）
        btn_row = QHBoxLayout()
        self.add_btn = QPushButton("添加唤醒词")
        self.add_btn.setObjectName("outlineBtn")
        self.add_btn.setCursor(Qt.PointingHandCursor)
        self.add_btn.clicked.connect(self._start_add)
        btn_row.addWidget(self.add_btn)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)

        # "已有的唤醒词" 标签
        list_label = QLabel("已有的唤醒词")
        list_label.setStyleSheet(('font-weight:bold; color:' + COLOR_TEXT + ';'))
        lay.addWidget(list_label)

        # 滚动区（唤醒词行列表，胶囊形滚动条）
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea { background:transparent; border:none; }")
        self._scroll.setVerticalScrollBar(_SmoothScrollBar())
        self._rows_container = QWidget()
        self._rows_container.setStyleSheet("background:transparent;")
        self._rows_lay = QVBoxLayout(self._rows_container)
        self._rows_lay.setContentsMargins(0, 0, 8, 0)
        self._rows_lay.setSpacing(8)
        self._scroll.setWidget(self._rows_container)
        lay.addWidget(self._scroll, 1)

        # 消息
        self._msg_label = QLabel("")
        self._msg_label.setWordWrap(True)
        lay.addWidget(self._msg_label)

    def _apply_style(self):
        self.setStyleSheet(
            ('QWidget { background:' + COLOR_WHITE + '; color:' + COLOR_TEXT + '; font-size:13px; }QLineEdit { background:' + COLOR_INPUT_BG + '; border:1px solid ' + COLOR_BLUE_BORDER + '; border-radius:15px; padding:6px 12px; }QPushButton#outlineBtn { background:transparent; color:' + COLOR_BLUE + '; border:1px solid ' + COLOR_BLUE + '; border-radius:8px; padding:6px 14px; }QPushButton#outlineBtn:hover { background:' + COLOR_BLUE_LIGHT + '; }')
        )

    def _wake_words(self):
        return self.cfg["roles"][self.role_key].setdefault("wake_words", [])

    def _rebuild(self):
        while self._rows_lay.count():
            item = self._rows_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                # 删除前停止 hover 动画并断开信号，避免在已脱离布局的 widget 上触发 setStyleSheet 导致 QPainter 警告
                if isinstance(w, _WakeRow):
                    w._hover_anim.stop()
                    try:
                        w._hover_anim.valueChanged.disconnect()
                    except (TypeError, RuntimeError):
                        pass
                w.setParent(None)
                w.deleteLater()
        words = self._wake_words()
        if not words:
            empty = QLabel("暂无唤醒词，点击上方「添加唤醒词」开始。")
            empty.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; padding:14px;'))
            self._rows_lay.addWidget(empty)
        else:
            for w in words:
                self._rows_lay.addWidget(self._build_row(w))
        self._rows_lay.addStretch(1)

    def _build_row(self, word):
        return _WakeRow(word, self)

    def _start_add(self):
        # 弹窗输入新唤醒词（与 API 管理输入弹窗同款）
        word, ok = InputDialog.get_text(self, "添加唤醒词", "新唤醒词", "")
        if not ok or not word.strip():
            return
        word = word.strip()
        words = self._wake_words()
        if word in words:
            self._msg(f"唤醒词「{word}」已存在。", error=True)
            return
        words.append(word)
        save_config(self.cfg)
        self._msg(f"已添加「{word}」。", error=False)
        self._rebuild()

    def _delete_word(self, word):
        if ConfirmDialog.confirm(self, f"确定要删除唤醒词「{word}」吗？此操作不可撤销。"):
            words = self._wake_words()
            if word in words:
                words.remove(word)
                save_config(self.cfg)
                self._msg(f"已删除「{word}」。", error=False)
                self._rebuild()
