# -*- coding: utf-8 -*-
"""GUI inputs; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_BLUE_BORDER, COLOR_BLUE_DARK, COLOR_BLUE_LIGHT, COLOR_INPUT_BG, COLOR_SCROLLBAR, COLOR_TEXT, COLOR_WHITE)

from ..common import *

class HoverComboBox(QComboBox):
    """带悬停颜色渐变动画的下拉框：圆形箭头按钮直径与文本框同高。"""

    _DROPDOWN_SIZE = 30

    def __init__(self, parent=None):
        super().__init__(parent)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(300)
        self._anim.setEasingCurve(QEasingCurve.InOutCubic)
        self._anim.valueChanged.connect(self._apply_hover)
        self._hover = 0.0
        self._hovering_dropdown = False
        self._pressed = False
        self.setMouseTracking(True)
        self._apply_hover(0.0)

    @staticmethod
    def _lerp_color(c1, c2, t):
        def hx(s, i):
            return int(s[i:i + 2], 16)
        r = round(hx(c1, 1) + (hx(c2, 1) - hx(c1, 1)) * t)
        g = round(hx(c1, 3) + (hx(c2, 3) - hx(c1, 3)) * t)
        b = round(hx(c1, 5) + (hx(c2, 5) - hx(c1, 5)) * t)
        return f"#{r:02X}{g:02X}{b:02X}"

    def _apply_hover(self, t):
        self._hover = float(t)
        bg = self._lerp_color(COLOR_INPUT_BG, COLOR_SCROLLBAR, self._hover)
        # ★★右侧内边距要**按"是否可编辑"分两档**（2026-10-02，`rev50` 实测）：
        #   `QComboBox::drop-down` 自己就占了 30px，而 Qt 又按 `padding-right` 再让一次位
        #   ⇒ 两份叠加，编辑框实际只剩 **236px**（310 − 12 − 30 − 30 − 2），长地址
        #   （「千问 Qwen · https://dashscope.aliyuncs.com/compatible-mode/v1」要 400+px）
        #   被裁得更厉害。可编辑的那两个（卡片里的地址 / 模型）只留 12px ⇒ **266px**。
        #   ★非可编辑的（主界面「切换角色」/「当前 API」那些）**别动** —— 它们的文本是
        #     走 item 渲染的，右边 30px 是留给箭头不被文字压住的。
        pad_r = 12 if self.isEditable() else 30
        self.setStyleSheet(
            "QComboBox { background:transparent; border:none; "
            f"padding:6px {pad_r}px 6px 12px; }}"
            "QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right; "
            f"width:30px; height:30px; border:none; border-radius:15px; background:{bg}; margin-right:0; }}"
            f"QComboBox::down-arrow {{ image:url({_ARROW_GRAY}); width:15px; height:15px; }}"
            # ★★想让内部那个编辑框"扁平化 + 深色字"，**不要**在这里写
            #   `QComboBox QLineEdit { … }` —— 实测这类**后代选择器对 combo 内部的编辑框
            #   不生效**（2026-10-03：那条规则写着、看着像生效，其实 `color` 一点没吃上，
            #   编辑框一直在用**系统调色板**的 `Text` 色 ⇒ 深色主题下就是"浅底白字"，
            #   肉眼几乎看不见；同期靠"直接设在 lineEdit 上"的对照图才现形）。
            #   正确做法见 `setEditable()`。
            # ★下拉弹层也补一个 `color`：它是独立窗口，样式继承过来，不写就同样吃系统色。
            + ('QComboBox QAbstractItemView { background:' + COLOR_WHITE + '; border:1px solid ' + COLOR_BLUE_BORDER + '; border-radius:8px; color:' + COLOR_TEXT + '; selection-background-color:' + COLOR_BLUE_LIGHT + '; selection-color:' + COLOR_BLUE_DARK + '; }')
        )

    def paintEvent(self, event):  # noqa: N802 (Qt 命名)
        # 外框底色 / 描边走连续曲率；右侧箭头圆形按钮仍由 QSS 画（它是圆的，不参与）。
        paint_continuous_rect(
            self, QRectF(self.rect()), 15.0,
            COLOR_INPUT_BG, COLOR_BLUE_BORDER, 1.0,
        )
        super().paintEvent(event)

    def setEditable(self, editable: bool):
        super().setEditable(editable)
        # ★`padding-right` 要按"是否可编辑"分档（见 `_apply_hover` 的注释），
        #   而 `__init__` 里那次 `_apply_hover(0.0)` 跑在 `setEditable` **之前** ——
        #   不在这里补一次，可编辑的那些会一直顶着"非可编辑"的 30px 白留白。
        self._apply_hover(self._hover)
        self._style_line_edit()

    # ★内部编辑框（combo 自带那个 `QLineEdit`）的"抹平 + 上色"。
    #   `background/border/padding`：抹掉卡片样式里那条**裸的** `QLineEdit{…}`
    #   （胶囊底 + 描边，`_CARD_EDIT_QSS`）命中内部编辑框造成的「胶囊套胶囊」；
    #   `color`：不吃系统调色板 ⇒ 深色主题下不会再"浅底白字"。
    _LINE_EDIT_QSS = ('background:transparent; border:none; padding:0; color:' + COLOR_TEXT + ';')

    def _style_line_edit(self):
        """给内部编辑框抹平 + 上色。`lineEdit()` 随 editable 开关创建 / 销毁，故每次都要调。

        ★★**光在 `setEditable()` 里设不够，必须在 `showEvent()` 里再补一次** —— 实测
          （2026-10-03）：构造期设下去的 `color` 会被**弹窗级样式表**（`ApiFormDialog.__init__`
          末尾那次 `setStyleSheet(_CARD_…_QSS)`）在解析时**丢掉**，编辑框又回到**系统调色板**
          的 `Text` 色 ⇒ 深色主题下就是"浅底白字"，网址基本看不见（而同一个颜色在控件**显示
          之后**再设就生效 ⇒ 问题只在时机；同一批里"模型名"那个下拉碰巧看着正常，是因为
          它在弹窗样式表之前就被设过、没被冲掉，纯属运气）。
          ★别改用 `setPalette()` 绕 —— 实测同样被吃掉（读回仍是 `#ffffff`）。
        """
        le = self.lineEdit()
        if le is not None:
            le.setStyleSheet(self._LINE_EDIT_QSS)

    def showEvent(self, e):
        super().showEvent(e)
        self._style_line_edit()

    def _dropdown_rect(self) -> QRect:
        s = self._DROPDOWN_SIZE
        w = self.width()
        h = self.height()
        return QRect(w - s, (h - s) // 2, s, s)

    def _animate_to(self, target, duration=None):
        self._anim.stop()
        if duration is not None:
            self._anim.setDuration(duration)
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(target)
        self._anim.start()

    def _update_hover_state(self, pos):
        inside = self._dropdown_rect().contains(pos)
        if inside != self._hovering_dropdown:
            self._hovering_dropdown = inside
            self._animate_to(1.0 if inside else 0.0)

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        inside = self._dropdown_rect().contains(pos)
        if inside != self._hovering_dropdown:
            self._hovering_dropdown = inside
            if not self._pressed:
                self._animate_to(1.0 if inside else 0.0)
        super().mouseMoveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self._dropdown_rect().contains(e.position().toPoint()):
            self._pressed = True
            self._animate_to(0.0, 120)
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._pressed:
            self._pressed = False
            if self._dropdown_rect().contains(e.position().toPoint()):
                self._animate_to(1.0, 300)
        super().mouseReleaseEvent(e)

    def enterEvent(self, e):
        super().enterEvent(e)

    def leaveEvent(self, e):
        if self._hovering_dropdown:
            self._hovering_dropdown = False
            if not self._pressed:
                self._animate_to(0.0)
        self._pressed = False
        super().leaveEvent(e)

    def hidePopup(self):
        super().hidePopup()
        self._pressed = False
        self._update_hover_state(self.mapFromGlobal(QCursor.pos()))

class PrefixComboBox(HoverComboBox):
    """左侧带一段「只读前缀」的可编辑下拉（2026-10-03：「添加 / 编辑 API」的接口地址框）。

    外观：`[ DeepSeek · ][ https://api.deepseek.com            ▾ ]`
           └─只读、不可选─┘└─────── 可编辑的网址 ───────┘

    ★★**前缀是浮在编辑框里的 `QLabel`，不是「文本里受保护的一段」** —— 这是刻意的：
      若改用事件过滤器去守文本里的前缀，就得挡键盘、退格、全选删除、粘贴、拖选、
      Home/End、右键菜单……漏掉任何一条都能把它改掉，而且**不会报错**（用户报的就是
      「网址可编辑」而前缀不该动）。做成独立控件之后鼠标根本落不到那段文字上 ——
      「不可编辑」是**结构上**成立的，不依赖任何判断；点前缀区也不会把光标放进编辑框。

    ★数据口径（与 `ApiFormDialog.get()` 配套）：
      - 编辑框里的文本**只放值本身**（纯网址）⇒ `currentText()` 直接就是干净的值；
      - 下拉**候选项**照样显示 `服务商名 · 地址`（那是给人挑的），从列表里选一项后 Qt 会把
        整行塞进编辑框 ⇒ 由 `strip_fn` 当场剥成纯值（见 `_on_text_changed`）。

    prefix_fn: 值 → 前缀文字（空串 = 不显示前缀）。给地址用的是 `providers.name_for`。
    strip_fn : 文本 → 值（把「名 · 地址」剥成「地址」）。给地址用的是 `providers.base_url_of`。

    ★★**方向必须是「值 → 前缀」**（不能反过来）：用户手输网址时前缀要自动跟着变
      （输了 moonshot 的地址就该显示「Kimi ·」）⇒ 唯一真值只能是**编辑框里的值**；
      前缀永远是它的**派生显示**。用户口径：「要能自动识别右侧网址对应的模型名称」
      「左侧的…在右侧为空时自动清空」。
    """

    GAP = 6          # 前缀文字与编辑区文字之间的间距（px）

    def __init__(self, prefix_fn=None, strip_fn=None, separator=providers.SEP, parent=None):
        super().__init__(parent)
        self._prefix_fn = prefix_fn or (lambda _v: "")
        self._strip_fn = strip_fn or (lambda t: t)
        self._separator = str(separator or "")
        self._prefix_lbl = None
        self._prefix_raw = ""        # 上一次的前缀**原文**（不含分隔符）；resize / show 重排用它
        self._normalizing = False
        # ★构造期这次 `setEditable(True)` 要**跳过**下面 `setEditable` 里那段「切回来重刷前缀」
        #   —— 此刻还没有候选项、`currentText()` 是空串，走一遍只会白建一个空 label。
        #   真正需要重刷的是**运行期**再打开这个开关的那条路（见 `setEditable`）。
        self._fn_ready = False
        self.setEditable(True)
        self._fn_ready = True
        # ★与卡片里另外那个下拉同口径：不带它，「回车 = 确认」那一击会把编辑框里的字
        #   **插进候选项列表**（越用越脏、且存不下来，最难查）。
        self.setInsertPolicy(QComboBox.NoInsert)
        self.currentTextChanged.connect(self._on_text_changed)

    # ---------- 前缀 ----------

    def _ensure_label(self):
        """懒建前缀 label。★必须等 `lineEdit()` 存在（它由 Qt 随 `setEditable` 创建/销毁）。"""
        if self._prefix_lbl is not None:
            return self._prefix_lbl
        le = self.lineEdit()
        if le is None:
            return None
        lbl = QLabel(le)
        lbl.setStyleSheet(('background:transparent; color:' + COLOR_TEXT + ';'))
        lbl.setFont(le.font())          # 字号跟编辑框一致，否则两段文字会不一样高
        lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        # ★★`parent` 已经显示时，新建的子控件**默认是隐藏的** —— 不显式 `show()` 就永远看不见，
        #   而且不报任何错（2026-10-03 探针实测踩过：查 `isVisible()` 才发现）。
        lbl.show()
        self._prefix_lbl = lbl
        return lbl

    def prefix_text(self) -> str:
        """当前前缀文字（没有前缀 ⇒ 空串）。守卫 / 测试用。"""
        return self._prefix_lbl.text() if self._prefix_lbl is not None else ""

    def _apply_prefix(self, text: str):
        """把前缀设成 `text + 分隔符`（如「DeepSeek ·」），并把编辑框的文字起点让到它右边。

        ★★`text` 永远是**服务商名原文**（不含分隔符）—— **别**把 `prefix_text()` 的结果喂回来：
          那样每调一次就多叠一个「 · 」（2026-10-03 实测踩过：`resize` 与 `show` 各来一次，
          前缀变成「DeepSeek ·  ·  · 」）。重排要刷新的是**几何**，所以原文另存
          `self._prefix_raw`，由 `resizeEvent` / `showEvent` 拿它来重设。
        """
        raw = str(text or "")
        self._prefix_raw = raw
        # ★分隔符是**前缀的一部分**（用户口径里的那个「·」），没有前缀时整段消失
        label_text = f"{raw}{self._separator}" if raw else ""
        lbl = self._ensure_label()
        le = self.lineEdit()
        if lbl is None or le is None:
            return
        lbl.setText(label_text)
        w = lbl.sizeHint().width() if label_text else 0
        lbl.setGeometry(0, 0, w, le.height())       # 高度跟编辑框 ⇒ 自动垂直居中
        # ★让位：文字从 label 右边 GAP 像素处开始；**没有前缀时必须归零**，
        #   否则会白留一块空白（用户会以为输入框缩水了）。
        le.setTextMargins((w + self.GAP) if label_text else 0, 0, 0, 0)

    def _sync_prefix(self, value: str):
        self._apply_prefix(self._prefix_fn(str(value or "").strip()))

    def _on_text_changed(self, text: str):
        t = str(text)
        value = self._strip_fn(t)
        # 从列表里选 / 键盘切项 ⇒ Qt 塞进来的是「服务商名 · 地址」，这里剥成纯值。
        # ★用 `_normalizing` 防递归：`setEditText()` 会再发一次本信号，第二次进来时
        #   `value == t`，直接走下面的前缀同步即可（幂等）。
        if value != t and not self._normalizing:
            self._normalizing = True
            try:
                self.setEditText(value)
            finally:
                self._normalizing = False
        self._sync_prefix(value)

    # ---------- 几何 ----------

    def setEditable(self, editable: bool):
        super().setEditable(editable)
        # ★`lineEdit()` 是 Qt 随 editable 开关**创建 / 销毁**的 —— 旧的 label 作为它的子控件
        #   会一起消失，引用必须清掉，否则下次拿到的是一块已销毁的对象。
        self._prefix_lbl = None
        if not getattr(self, "_fn_ready", False):
            return                      # 构造期那次：函数刚就位、还没有候选项，交给后续流程
        # ★★**运行期**再打开 editable 时必须主动补一次（2026-10-03 探针实测，两件事都得补）：
        #   ① `lineEdit()` 是**新建的** ⇒ 前缀 label 得重建；不补就一直是空的（看着像前缀丢了，
        #      而且这条路径下"父控件已经显示"，新建的子控件**默认隐藏**，`_ensure_label()` 里
        #      那句 `show()` 正是为它准备的）；
        #   ② 新编辑框里躺着的是**候选项整行**（「名 · 地址」）—— Qt 重建 `lineEdit()` 时是把
        #      item 文本塞进去的，而且**不发 `currentTextChanged`** ⇒ 不在这里剥壳，界面上就
        #      留着一段带前缀的脏文本（用户一确认，"名 · 地址"整行差点原样存进配置）。
        value = self._strip_fn(self.currentText())
        if value != self.currentText():
            self.setEditText(value)
        self._sync_prefix(value)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # 编辑框高度变了 ⇒ label 的高度与"让位"都要跟着重算（`_apply_prefix` 是幂等的）。
        # ★喂**原文**（`_prefix_raw`），不要喂 `prefix_text()`（那样会越叠越长，见其文档）。
        if self._prefix_lbl is not None:
            self._apply_prefix(self._prefix_raw)

    def showEvent(self, e):
        super().showEvent(e)
        # ★首次显示时才真正完成布局、`lineEdit().height()` 才有值 —— 前缀 label 若在
        #   `addItem` 阶段就建好了（那时高度还是 0），不在这里补一次就会**高度为 0 ⇒ 看不见**。
        if self._prefix_lbl is not None:
            self._apply_prefix(self._prefix_raw)
