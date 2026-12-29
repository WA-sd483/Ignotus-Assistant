# -*- coding: utf-8 -*-
"""GUI base; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_BLUE, COLOR_BLUE_BORDER, COLOR_BLUE_DARK, COLOR_BLUE_LIGHT, COLOR_INPUT_BG, COLOR_TEXT, COLOR_TEXT_MUTED, COLOR_WHITE)

from ..common import *

class _CardDialog(QDialog):
    """卡片弹窗公共基类：窗口模态 + 「自下而上淡入」的入场动画（四款弹窗同一条）。

    子类照旧自己管窗口标志与卡片内容；`exec()` / `result()` 等 QDialog 接口沿 MRO 原样可用。

    ★★**窗口模态只锁父窗**（2026-10-01 用户报「主界面一弹窗，桌宠就点不动了」）：
      * `setModal(True)` == `Qt.ApplicationModal` ⇒ **整个应用的所有顶层窗一起被拦** ——
        桌宠窗虽然跟弹窗**没有**父子关系，也照样被 `EnableWindow(hwnd, FALSE)`。
        真机量到的印记（`tests/probe_modal_pet_input.py`，真 windows 平台看 `IsWindowEnabled`）：
        `ApplicationModal` 下主窗与桌宠窗的 HWND **双双变 False** ⇒ 左键摸头 / 右键菜单全废。
      * `Qt.WindowModal` 的判据（`QGuiApplicationPrivate::isWindowBlocked`，Qt 源码）是
        「从**被查询窗**沿 transient 父链上溯，看链上有没有窗是**模态窗的祖先**」⇒
          主窗 = 弹窗的 transient 父窗（`dlg.transientParent() is mainWin`）⇒ **被拦** ✔
          桌宠窗 `transientParent() is None` ⇒ **不在那条链上** ⇒ **不拦** ✔
        （真机量过：`WindowModal` 下主窗 False、桌宠窗 True。）
      * ★**前置条件：弹窗必须有 parent** —— parent 为 None 时模态窗没有祖先可挂，
        WindowModal **谁也拦不住**（比 ApplicationModal 还松）⇒ 兜底退回 ApplicationModal，
        宁可多拦也不静默不拦。
    ★⚠️ 别退回 `setModal(True)`：它会连桌宠一起拦掉，且**测试抓不到**
      （QTest 的合成点击**绕不过**模态，见 `tests/probe_modal_pet_input.py` 的说明）。
    """

    MODALITY = Qt.WindowModal

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowModality(
            self.MODALITY if parent is not None else Qt.ApplicationModal
        )

    def showEvent(self, event):
        super().showEvent(event)
        _animate_from_bottom(self)

class ConfirmDialog(_CardDialog):
    """PCL 风格确认弹窗：无边框、圆角白底、淡蓝确认按钮。"""

    CARD_W = 360                 # 卡片宽（★提成常量是为了让 ChoiceDialog 的「加宽」可比）

    def __init__(self, parent, message: str, confirm_text: str = "确认",
                 cancel_text: str = "取消", *, confirm_first: bool = False):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(self.CARD_W)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = SquircleFrame(COLOR_WHITE, COLOR_BLUE_LIGHT, 16.0)
        card.setObjectName("confirmCard")
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(24, 24, 24, 20)
        card_lay.setSpacing(18)

        msg = QLabel(message)
        msg.setWordWrap(True)
        msg.setStyleSheet(('color:' + COLOR_TEXT + '; font-size:14px; background:transparent;'))
        card_lay.addWidget(msg)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        cancel_btn = QPushButton(cancel_text)
        cancel_btn.setObjectName("cancelBtn")
        cancel_btn.setCursor(Qt.PointingHandCursor)
        cancel_btn.setFixedSize(88, 34)
        cancel_btn.clicked.connect(self.reject)
        confirm_btn = QPushButton(confirm_text)
        confirm_btn.setObjectName("confirmBtn")
        confirm_btn.setCursor(Qt.PointingHandCursor)
        confirm_btn.setFixedSize(88, 34)
        confirm_btn.clicked.connect(self.accept)
        if confirm_first:
            # 2026-12-17 记忆管理「停用回忆」：左侧确认、右侧取消（用户指定）。
            # 默认仍是旧的「取消在左、确认在右」靠右排，其它弹窗不受影响。
            btn_row.addWidget(confirm_btn)
            btn_row.addStretch(1)
            btn_row.addWidget(cancel_btn)
        else:
            btn_row.addStretch(1)
            btn_row.addWidget(cancel_btn)
            btn_row.addWidget(confirm_btn)
        self._btn_row = btn_row
        self._confirm_btn = confirm_btn
        self._cancel_btn = cancel_btn
        card_lay.addLayout(btn_row)
        outer.addWidget(card)

        self.setStyleSheet(_CARD_FRAME_QSS + _CARD_BTN_QSS)

    @staticmethod
    def confirm(parent, message: str, confirm_text: str = "确认", cancel_text: str = "取消",
                *, confirm_first: bool = False) -> bool:
        dlg = ConfirmDialog(parent, message, confirm_text, cancel_text,
                            confirm_first=confirm_first)
        return dlg.exec() == QDialog.Accepted

class ChoiceDialog(_CardDialog):
    """**三选一**弹窗（与 `ConfirmDialog` 同一张卡片皮肤 `#confirmCard`，只是卡片加宽、按钮三颗）。

    ★**为什么不复用 `ConfirmDialog`**：它的 `exec()` 只回「接受 / 拒绝」两值 —— 而这里两个
      「确认」的代价差 3 倍以上（仅模型 ≈1.2 GB vs 全部 ≈3.6 GB），**返回值必须能区分三档**，
      否则「用户选了哪一档」这件事在类型上就表达不出来，只能靠猜 / 靠额外状态。
    ★首用者：设置页「音色克隆模型下载 → 卸载」（`docs/01` F7、`design.md` 4.13）。

    用法：`ChoiceDialog.choose(parent, message, [("model", "仅模型卸载", "primary"), ...])`
    —— 回 `None`（取消）或某个 `key`。
    """

    CARD_W = 440                 # ★用户口径「弹窗的宽度可以适当加宽」（文案要写清两档各删什么）
    BTN_W, BTN_H = 96, 34
    BTN_GAP = 10                 # 与 ConfirmDialog 两颗按钮同一节奏

    def __init__(self, parent, message: str, choices, cancel_text: str = "取消"):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(self.CARD_W)
        self._choice = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = SquircleFrame(COLOR_WHITE, COLOR_BLUE_LIGHT, 16.0)
        card.setObjectName("confirmCard")
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(24, 24, 24, 20)
        card_lay.setSpacing(18)

        msg = QLabel(message)
        msg.setWordWrap(True)
        msg.setStyleSheet(('color:' + COLOR_TEXT + '; font-size:14px; background:transparent;'))
        card_lay.addWidget(msg)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(self.BTN_GAP)
        btn_row.addStretch(1)                 # 按钮组靠右（与 ConfirmDialog 一致）
        cancel_btn = QPushButton(cancel_text)
        cancel_btn.setObjectName("cancelBtn")
        cancel_btn.setCursor(Qt.PointingHandCursor)
        cancel_btn.setFixedSize(self.BTN_W, self.BTN_H)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)
        for key, text, style in choices:
            # ★`style` 只认 "primary"（主蓝实心）/ "danger"（红边镂空，与权限页删除同色）；
            #   别的值当作普通镂空，别让一个拼错的字符串变成「没样式」的裸按钮。
            obj = {"primary": "confirmBtn", "danger": "dangerBtn"}.get(style, "cancelBtn")
            btn = QPushButton(text)
            btn.setObjectName(obj)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFixedSize(self.BTN_W, self.BTN_H)
            # ★默认参数 `k=key` 钉住这一圈的值：闭包直接捕获 `key` 会在循环里全指向最后一个。
            btn.clicked.connect(lambda _=False, k=key: self._pick(k))
            btn_row.addWidget(btn)
        card_lay.addLayout(btn_row)
        outer.addWidget(card)

        self.setStyleSheet(_CARD_FRAME_QSS + _CARD_BTN_QSS + _CARD_DANGER_QSS)

    def _pick(self, key):
        self._choice = key
        self.accept()

    def result_key(self):
        """用户选了哪个 `key`；取消 / 关掉窗口 ⇒ `None`。"""
        return self._choice

    @staticmethod
    def choose(parent, message: str, choices, cancel_text: str = "取消"):
        dlg = ChoiceDialog(parent, message, choices, cancel_text)
        dlg.exec()
        return dlg.result_key()

class InputDialog(_CardDialog):
    """PCL 风格单行输入弹窗（与删除确认弹窗同款）。"""

    def __init__(self, parent, title: str, label: str, default: str = "", password: bool = False):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(360)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = SquircleFrame(COLOR_WHITE, COLOR_BLUE_LIGHT, 16.0)
        card.setObjectName("confirmCard")
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(24, 24, 24, 20)
        card_lay.setSpacing(14)

        title_lbl = QLabel(title)
        title_lbl.setStyleSheet(('font-size:15px; font-weight:bold; color:' + COLOR_BLUE_DARK + '; background:transparent;'))
        card_lay.addWidget(title_lbl)

        label_lbl = QLabel(label)
        label_lbl.setWordWrap(True)
        label_lbl.setStyleSheet(('color:' + COLOR_TEXT + '; font-size:13px; background:transparent;'))
        card_lay.addWidget(label_lbl)

        self.edit = QLineEdit(default)
        if password:
            self.edit.setEchoMode(QLineEdit.Password)
        self.edit.setPlaceholderText("请输入…")
        card_lay.addWidget(self.edit)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.setObjectName("cancelBtn")
        cancel_btn.setCursor(Qt.PointingHandCursor)
        cancel_btn.setFixedSize(88, 34)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)
        confirm_btn = QPushButton("确认")
        confirm_btn.setObjectName("confirmBtn")
        confirm_btn.setCursor(Qt.PointingHandCursor)
        confirm_btn.setFixedSize(88, 34)
        confirm_btn.clicked.connect(self._on_confirm)
        btn_row.addWidget(confirm_btn)
        card_lay.addLayout(btn_row)
        outer.addWidget(card)

        self.setStyleSheet(_CARD_FRAME_QSS + _CARD_EDIT_QSS + _CARD_BTN_QSS)

        self.edit.returnPressed.connect(self._on_confirm)
        self._result = ""

    def _on_confirm(self):
        self._result = self.edit.text().strip()
        self.accept()

    @staticmethod
    def get_text(parent, title: str, label: str, default: str = "", password: bool = False):
        dlg = InputDialog(parent, title, label, default, password)
        if dlg.exec() == QDialog.Accepted:
            return dlg._result, True
        return "", False

class PresetViewDialog(_CardDialog):
    """「查看」预设弹窗（**540×460**，2026-09-30 定稿）。

    用户口径：内部显示「角色背景设定 / 说话风格 / 口癖 / 称呼 / 回复语言」五项，
    **每项内容用一个文本框框住**；内容基本较长 ⇒ 弹窗可下拉（右侧给滚动条留位、下侧留位放
    「关闭」按钮）。

    - 与另外四款弹窗**共用同一张卡片皮肤**（`_CARD_FRAME_QSS` / `_CARD_BTN_QSS`，design.md 4.5），
      只是尺寸按用户口径放大到 540×460。
    - 「回复语言」由调用方算好传进来（它不在人设文件里，见 `_PRESET_FIELDS` 上方的注释）。
    - ★★**唯一的关法是底部那颗「关闭」按钮**（2026-09-30 用户拍板）。
      同日晚些时候曾做过「点弹窗外也关闭」，**已按用户要求整块删除** —— 三层机制
      （应用级 `eventFilter` + 给透明边涂 `alpha=1` + `mousePressEvent` 几何兜底）都撤了；
      连带 `OUTER` 那圈 12px 透明边也不再需要：**窗口 = 卡片**（540×460），窗口里没有"外面"。
      ⇒ **别再加回来**（`docs/02 §25.6` 记着它当时为什么不好使）。
    """

    CARD_W, CARD_H = 540, 460
    BTN_W, BTN_H = 88, 34

    def __init__(self, parent, name: str, rows):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(self.CARD_W, self.CARD_H)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = SquircleFrame(COLOR_WHITE, COLOR_BLUE_LIGHT, 16.0)
        card.setObjectName("confirmCard")        # ★沿用四款弹窗那张卡片的 objectName
        card.setFixedSize(self.CARD_W, self.CARD_H)
        self._card = card
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(24, 20, 24, 20)
        card_lay.setSpacing(14)

        # 标题 = 预设命名（看的人要能一眼确认"这是哪一套设定"）
        title = QLabel(str(name))
        title.setWordWrap(True)
        title.setStyleSheet(
            ('font-size:15px; font-weight:bold; color:' + COLOR_BLUE_DARK + '; background:transparent;')
        )
        card_lay.addWidget(title)

        # 滚动区：复用面板那套（`_SmoothScrollBar` 胶囊条 + 垂直常驻位 + body 右留 8px 呼吸位）
        _scroll, _body, body_lay = _panel_scroll(card_lay)
        body_lay.setSpacing(14)
        for label, text in rows:
            body_lay.addWidget(self._build_field(label, text))
        body_lay.addStretch(1)

        # 底部：下侧留出放「关闭」的空间（按钮右对齐，与另外四款同一条排法）
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        close_btn = QPushButton("关闭")
        close_btn.setObjectName("confirmBtn")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setFixedSize(self.BTN_W, self.BTN_H)
        close_btn.clicked.connect(self.reject)
        btn_row.addWidget(close_btn)
        card_lay.addLayout(btn_row)

        outer.addWidget(card)
        self.setStyleSheet(_CARD_FRAME_QSS + _CARD_BTN_QSS + _PRESET_BOX_QSS)

    @staticmethod
    def _build_field(label: str, text: str) -> QWidget:
        """一项 = 「小标题 + 一个框住内容的文本框」。

        ★文本框用 `QFrame` + `QLabel(wordWrap)`，**不用 `QTextEdit`**：阅读用的只读文本
          不需要自己的滚动条 / 光标，而且 `QTextEdit` 必须钉死高度 —— 内容长的要单独滚、
          短的会空一大块，跟「整页一起下拉」的口径冲突。
        ★长内容必须能换行（`setWordWrap(True)`）且**横向策略 `Ignored`**：滚动区是
          `widgetResizable` + 关掉了水平滚动条，不换行的长文本会把内容区最小宽度顶到视口之外
          —— 整块被裁掉右边一截（`_SettingRow` / `_hint_tip` 都踩过这个坑）。
          ★改策略时**基于现有 policy 改**（不要 `setSizePolicy(新对象)`）：`QLabel.setWordWrap`
            会带上 `heightForWidth`，换一个全新 policy 会把那个标志丢掉 ⇒ 多行文本只剩一行高。
        """
        wrap = QWidget()
        wrap.setStyleSheet("background:transparent;")
        v = QVBoxLayout(wrap)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)

        head = QLabel(label)
        head.setStyleSheet(('font-weight:bold; color:' + COLOR_TEXT + '; background:transparent;'))
        v.addWidget(head)

        box = SquircleFrame(COLOR_INPUT_BG, COLOR_BLUE_BORDER, 12.0)
        box.setObjectName("presetFieldBox")
        box_lay = QVBoxLayout(box)
        box_lay.setContentsMargins(12, 8, 12, 8)
        body = QLabel(text)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)   # 只读，但允许选中复制
        pol = body.sizePolicy()
        pol.setHorizontalPolicy(QSizePolicy.Ignored)
        body.setSizePolicy(pol)
        body.setStyleSheet(('color:' + COLOR_TEXT + '; font-size:13px; background:transparent;'))
        box_lay.addWidget(body)
        v.addWidget(box)
        return wrap

    @staticmethod
    def view(parent, name: str, rows):
        dlg = PresetViewDialog(parent, name, rows)
        dlg.exec()

class ApiHelpDialog(_CardDialog):
    """「管理 API」标题旁那个 **?** 的说明卡（2026-10-02 用户点一）。

    - 宽 360（design.md 4.5 的常规档）。
    - ★那个链接**必须真能点开**：`QLabel` 富文本 + `linkActivated` → `QDesktopServices.openUrl`。
      **别用 `setOpenExternalLinks(True)`** 就完事 —— 显式连接这一条在 offscreen / 无浏览器
      环境下也不会乱开窗，而且与 `UpdateDialog._open_page` 是同一个写法（一处先例）。
      更**别把链接做成一段死文本** —— 点不开就等于没给路子（用户点名要的就是"可点击打开"）。
    """

    CARD_W = 360
    HELP_URL = "https://platform.deepseek.com/"
    # ★高度按正文实际行数自己算（用户口径「弹窗高度需要与文本适配，现在有大量多余空白」）。
    #   各段与卡片布局里那几行一一对应（PAD_LR 是 card 布局的左右边距 ⇒ 正文可用宽）。
    PAD_T, PAD_B, PAD_LR, GAP = 24, 20, 24, 12
    BORDER = 1          # `_CARD_FRAME_QSS` 的 `border:1px solid` —— 它也会吃掉内容宽
    BTN_W, BTN_H = 88, 34

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(self.CARD_W)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = SquircleFrame(COLOR_WHITE, COLOR_BLUE_LIGHT, 16.0)
        card.setObjectName("confirmCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(24, 24, 24, 20)
        cl.setSpacing(12)

        # ★2026-10-02 用户点：**这张卡没有标题**（原来是「API Key 从哪里来？」），
        #   一句话说明 + 链接 + 回执就够了 —— 弹窗本来就是点标题旁那个 ? 出来的，
        #   再顶一行大标题纯属重复。
        body = QLabel(self._body_html())
        body.setWordWrap(True)
        body.setTextFormat(Qt.RichText)
        body.setOpenExternalLinks(False)      # 交给下面那条显式连接去开
        body.linkActivated.connect(self._open_link)
        pol = body.sizePolicy()
        pol.setHorizontalPolicy(QSizePolicy.Ignored)   # 别顶宽卡片（`_SettingRow` 的教训）
        body.setSizePolicy(pol)
        body.setStyleSheet(('color:' + COLOR_TEXT + '; font-size:13px; background:transparent;'))
        cl.addWidget(body)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        ok = QPushButton("知道了")
        ok.setObjectName("confirmBtn")
        ok.setCursor(Qt.PointingHandCursor)
        ok.setFixedSize(self.BTN_W, self.BTN_H)
        ok.clicked.connect(self.accept)
        btn_row.addWidget(ok)
        cl.addLayout(btn_row)

        outer.addWidget(card)
        self.setStyleSheet(_CARD_FRAME_QSS + _CARD_BTN_QSS)

        # ★★高度必须**自己按正文实际高度钉死**，不能让 Qt 自己 `adjustSize()`：
        #   正文那行是 `wordWrap` + 横向 `Ignored` 的 QLabel，布局在**还不知道最终宽度**
        #   的时候算出来的 sizeHint 是按最窄宽度（138px）算的 —— 实测 sizeHint = 138×257，
        #   而卡片宽 360 时正文其实只要 **60px**（3 行）⇒ 卡片高出一倍，多出来的空间
        #   还被布局**塞给了正文那行**（实测正文被拉到 165px：上边 25、下边 190）。
        #   `heightForWidth(内容宽)` 拿到的才是真实高度（实测 60），照它算卡片高。
        self.setFixedSize(self.CARD_W, self._card_height(body))

    @classmethod
    def _content_w(cls) -> int:
        """正文那行的**真实可用宽度**（`heightForWidth` 要用它）。

        = 卡片宽 - 左右内边距 - 左右边框。★那个 `1px` 边框最容易漏：卡片带
        `border:1px solid`，Qt 会按 frameWidth 再收一圈，正文实际只有 310px ——
        拿 312 去算会多出 2px 余量（正文宽 310 却按 312 算高），差是差不出人命的，
        但「正文高度 == heightForWidth(正文宽)」这条断言就再也立不住了。
        """
        return cls.CARD_W - cls.PAD_LR * 2 - cls.BORDER * 2

    @classmethod
    def _card_height(cls, body) -> int:
        """由正文的实际换行高度推出卡片高度（**别再改成 sizeHint/adjustSize**，理由见 `__init__`）。

        `heightForWidth` 拿不到（<=0）时才退回 `sizeHint` —— 那条路是坏的，但至少不会崩。
        """
        h = int(body.heightForWidth(cls._content_w()))
        if h <= 0:
            h = int(body.sizeHint().height())
        return cls.PAD_T + h + cls.GAP + cls.BTN_H + cls.PAD_B

    @classmethod
    def _body_html(cls) -> str:
        """正文（富文本）：★链接地址只写一次 —— 从 `HELP_URL` 生成，别在正文里再抄一遍。

        ★2026-10-02 用户点：正文逐字给定 ⇒ **原样照抄，不许顺手润色**
          （`Key需要` 中间没有空格、`Deepseek` 就是这么拼的，都是用户口径）。
        """
        return (
            ('API Key需要从各模型的开放平台获取。<br>例如Deepseek：<a href="%s" style="color:' + COLOR_BLUE + ';">%s</a><br>获取后返回该界面，自行添加即可。')
            % (cls.HELP_URL, cls.HELP_URL)
        )

    def _open_link(self, url: str):
        """★真的去开浏览器（`_dialog_start_url` 会做一次兜底解析，见 gui.py 里那个 helper）。"""
        QDesktopServices.openUrl(QUrl(str(url or self.HELP_URL)))

    @staticmethod
    def show_help(parent=None):
        dlg = ApiHelpDialog(parent)
        dlg.exec()
        return dlg

class ModelSetupDialog(_CardDialog):
    """**首启的语音模型选择卡**（2026-10-02 用户点六）。

    用户视角的问题：第一次下载、第一次打开，软件「什么都不说」—— 而它其实**不是残废**，
    只是默认不出声（没装 3.6 GB 的音色克隆模型）。与其让人以为坏了，不如**当面问一句**。

    - 宽 400（比常规档略宽：正文有四行，360 会挤成一条窄柱）。
    - 「先不安装」= 取消语义（`reject`）；「立即安装」= primary（`accept`）。
    - ★★**非阻塞**（`open()` 而不是 `exec()`）—— 与 `FirstRunDialog.show_guide` 同一条铁律：
      `main()` 末尾会调它，`exec()` 会在这里嵌一个模态事件循环 ⇒ `main()` 回不去、
      那四个「真跑一次 main()」的探针当场挂到硬超时。
    """

    CARD_W = 400
    BTN_W, BTN_H = 96, 34

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(self.CARD_W)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = SquircleFrame(COLOR_WHITE, COLOR_BLUE_LIGHT, 16.0)
        card.setObjectName("confirmCard")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(24, 24, 24, 20)
        cl.setSpacing(12)

        title = QLabel("要让她开口说话吗？（可选）")
        title.setWordWrap(True)
        title.setStyleSheet(
            ('font-size:15px; font-weight:bold; color:' + COLOR_BLUE_DARK + '; background:transparent;')
        )
        cl.addWidget(title)

        # ★文案口径（用户点六）：把「不装也能用」摆最前面，再把代价说清，最后给出退路。
        lines = [
            "不装也能用 —— 文字聊天、打开软件、查资料都不受影响。",
            "想让她真的出声，需要额外下载约 3.6 GB 的音色克隆模型；",
            "合成语音会让每条回复多等一会儿。",
            "之后也能在「设置 → 通用设置 → 语音模型」里随时下载。",
        ]
        for i, text in enumerate(lines):
            lbl = QLabel((("<span style='color:" + COLOR_TEXT_MUTED + ";'>★\u3000</span>") if i == 3 else "") + text)
            lbl.setWordWrap(True)
            lbl.setTextFormat(Qt.RichText)
            pol = lbl.sizePolicy()
            pol.setHorizontalPolicy(QSizePolicy.Ignored)
            lbl.setSizePolicy(pol)
            lbl.setStyleSheet(('color:' + COLOR_TEXT + '; font-size:13px; background:transparent;'))
            cl.addWidget(lbl)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        skip = QPushButton("先不安装")
        skip.setObjectName("cancelBtn")
        skip.setCursor(Qt.PointingHandCursor)
        skip.setFixedSize(self.BTN_W, self.BTN_H)
        skip.clicked.connect(self.reject)
        btn_row.addWidget(skip)
        install = QPushButton("立即安装")
        install.setObjectName("confirmBtn")
        install.setCursor(Qt.PointingHandCursor)
        install.setFixedSize(self.BTN_W, self.BTN_H)
        install.clicked.connect(self.accept)
        btn_row.addWidget(install)
        cl.addLayout(btn_row)

        outer.addWidget(card)
        self.setStyleSheet(_CARD_FRAME_QSS + _CARD_BTN_QSS)

    @staticmethod
    def show_setup(parent, on_install=None):
        """弹一次「要不要装模型」。**非阻塞**（见类文档）。

        `on_install`：点了「立即安装」之后要干嘛（`main.py` 接的是
        「开始下载 + 跳到通用设置页」）。返回值是那个弹窗对象 —— **不阻塞**，
        所以拿不到「点了哪个按钮」的同步结果，要结果就用 `on_install`。
        """
        dlg = ModelSetupDialog(parent)
        if on_install is not None:
            dlg.finished.connect(lambda code: on_install() if code == QDialog.Accepted else None)
        dlg.open()
        return dlg
