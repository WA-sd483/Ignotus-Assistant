# -*- coding: utf-8 -*-
"""GUI api_form; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_BLUE_DARK, COLOR_BLUE_LIGHT, COLOR_TEXT, COLOR_WHITE)

from ..common import *
from .base import _CardDialog

class ApiFormDialog(_CardDialog):
    """API 表单弹窗（添加 / 编辑共用）—— 与 `ConfirmDialog` / `InputDialog` 同一张卡片皮肤。

    fields: `[(attr, 标签, 占位提示, 初始值, 是否密码框[, 候选项]), …]`
      - 第 5 项 `is_password`：True ⇒ 密码框（只对文本框有效）。
      - 第 6 项 `choices`（可省）：
          * **不写 / None** ⇒ 普通文本框（`QLineEdit`）；
          * **list**       ⇒ **可编辑下拉框**（`HoverComboBox` + `setEditable(True)`），
                             元素可以是 `"文本"`，也可以是 `(显示文本, userData)` 二元组
                             （userData 会被 `get()` 优先取用，见下）。
                             ★空 list = 「候选项稍后由联动补」。

    ★★两个下拉框都**可编辑**（2026-10-02 用户拍板「需要能通过下拉条选择，这样更方便
      用户使用」，同批也确认了要**保留手输**）：豆包方舟的接入点 ID（`ep-xxxx`）、
      第三方中转站、公司内网地址都还能手输 ⇒ 这个下拉**不是"只能选"**，别拿它当校验。
      另外 `NoInsert` 必须设 —— 否则用户敲回车（= 确认）时，Qt 会把编辑框里的字**插进
      候选项列表**，越用越脏（而且这个脏是**存不下来**的，下次开又没了，最难查）。

    link: `(源字段, 目标字段)` —— 源（接口地址）一变，目标（模型名）的候选项跟着换。
      ★只认「源文本能查到一家」的情形；**查不到（自定义地址）⇒ 目标原样不动**
        （用户手填的模型名不能被清掉）。规则见 `app/providers.py::models_for`。

    prefix_attr: 哪个字段用**带只读前缀**的下拉（`PrefixComboBox`）—— 默认 `"base_url"`。
      ★2026-10-03 用户口径：「要求接口地址的"·"以及这之前的内容不可编辑，仅"·"右侧网址
        可编辑……并且要能自动识别右侧网址对应的模型名称」。⇒ 那一行的「服务商名 ·」是浮在
        编辑框里的 `QLabel`（点不到、改不了），编辑框里**只有网址**；网址一变，前缀按
        `providers.name_for` 自动反查刷新；网址清空 ⇒ 前缀也清空。传 `None` 可关掉。
      ★★另外这两个下拉**一律不挂 `setToolTip`**（2026-10-03 用户报「悬停出现纯黑色弹窗，
        需要移除」）—— 本机原生 tooltip 会被渲染成黑条，见 `_ToolTip` 类文档，别再加回来。

    判定用户是否点了「确认」用 `confirmed()`（`exec()` 返回 `Accepted`）。

    ⚠️ **不要退回 `QMessageBox`**（2026-09-17 用户报「不符合规范」）：它自带系统标题栏、
    图标列与自己的按钮布局，QSS 也管不到它的按钮 —— 实测「取消」会跟着「确认」一起变成
    蓝底、卡片没有 16px 圆角、宽度也不受 `setFixedWidth` 摆布。规范见 design.md §4.5。
    """

    # 与 ConfirmDialog / InputDialog 的按钮同尺寸
    BTN_SIZE = (88, 34)

    def __init__(self, title, fields, parent=None, link=("base_url", "model"),
                 prefix_attr="base_url"):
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

        # 字段区：每个字段两行（标签 + 控件），字段之间 12px
        self.edits = {}
        fields_box = QVBoxLayout()
        fields_box.setSpacing(12)
        for field in fields:
            # ★按**下标**取，不做 5 元组解包：第 6 项（候选项）是可省的 —— 老调用点
            #   （`tools/render_shots.py::shoot_api_dialogs`）仍是 5 元组，别改成必填。
            attr, label, placeholder, initial = field[0], field[1], field[2], field[3]
            is_password = bool(field[4]) if len(field) > 4 else False
            choices = field[5] if len(field) > 5 else None
            # 第 7 项（可省）="checkbox" ⇒ 勾选项（2026-12-17 视觉方案：API 弹窗「支持看图」）
            kind = field[6] if len(field) > 6 else ""
            if kind == "checkbox":
                from PySide6.QtWidgets import QCheckBox
                edit = QCheckBox(str(label).rstrip("：:"))
                edit.setChecked(bool(initial))
                edit.setCursor(Qt.PointingHandCursor)
                # 勾选态除了蓝底方块，文字前再补一个「✓」，一眼能看出已勾上
                edit.setText(("✓ " + str(label).rstrip("：:")) if edit.isChecked()
                             else str(label).rstrip("：:"))
                edit.toggled.connect(
                    lambda on, w=edit, t=str(label).rstrip("："): w.setText(
                        ("✓ " + t) if on else t))
                edit.setStyleSheet(
                    'QCheckBox{color:' + COLOR_TEXT + '; font-size:13px; background:transparent;'
                    ' spacing:8px;}'
                    'QCheckBox::indicator{width:16px; height:16px; border:1px solid ' + COLOR_BORDER + ';'
                    ' border-radius:4px; background:' + COLOR_INPUT_BG + ';}'
                    'QCheckBox::indicator:hover{border-color:' + COLOR_BLUE + ';}'
                    'QCheckBox::indicator:checked{background:' + COLOR_BLUE + ';'
                    ' border:1px solid ' + COLOR_BLUE + ';}')
                fields_box.addWidget(edit)
                self.edits[attr] = edit
                continue
            # 旧标签写成「AI 名称：」是为了和输入框同行；现在标签独占一行，冒号去掉
            lbl = QLabel(str(label).rstrip("：:"))
            lbl.setStyleSheet(('color:' + COLOR_TEXT + '; font-size:13px; background:transparent;'))
            fields_box.addWidget(lbl)
            if choices is None:
                edit = QLineEdit()
                edit.setPlaceholderText(placeholder)
                if initial:
                    edit.setText(str(initial))
                if is_password:
                    edit.setEchoMode(QLineEdit.Password)
            else:
                # 可编辑下拉（**不是"只能选"**，见类文档）。样式走 HoverComboBox 自带的
                # 那一套：`#F6FAFF` 底 + `#7DD3FC` 描边 + 15px 胶囊，与 design.md §4.3 一致。
                if attr == prefix_attr:
                    # ★「接口地址」那一行：左侧「服务商名 ·」是**只读前缀**，右侧网址可编辑。
                    #   前缀随值自动反查（空值 ⇒ 前缀也空，见 `PrefixComboBox`）。
                    edit = PrefixComboBox(prefix_fn=providers.name_for,
                                          strip_fn=providers.base_url_of)
                else:
                    edit = HoverComboBox()
                    edit.setEditable(True)
                    # ★★必须 `NoInsert`：否则「回车 = 确认」的那一击会顺手把编辑框里的字
                    #   **插进候选项列表**（Qt 的默认 InsertAtBottom）—— 越用越脏，而且这个脏
                    #   存不下来、下次开又没了，是最难查的那种。
                    edit.setInsertPolicy(QComboBox.NoInsert)
                for c in choices:
                    if isinstance(c, (tuple, list)) and len(c) == 2:
                        edit.addItem(str(c[0]), c[1])      # (显示文本, userData)
                    else:
                        edit.addItem(str(c))
                if placeholder:
                    edit.lineEdit().setPlaceholderText(str(placeholder))
                # ★★**这两个下拉一律不挂 tooltip**（2026-10-03 用户报「鼠标悬停在文本框里会
                #   出现纯黑色弹窗提示，需要移除」）：卡片里用的是**原生** `setToolTip`，而本机
                #   Qt 默认 tooltip 会被渲染成一条黑条（项目里早有自绘的 `_ToolTip` 兜这个，
                #   见其类文档）。⇒ 这里一行都不留，长网址看不全的问题由「前缀独立成控件」缓解。
                # ★**从下拉里"选"一项之后**把光标停回最前面 —— 光标停在末尾时编辑框会
                #   滚动显示**尾部**，开头那截就被切掉了（看着像少了个字）。
                #   ⚠️只连 `activated`（用户真的从列表里点了），**别连 `currentTextChanged`**
                #   —— 那个在手输时也发，动光标会把用户打字位置打断。
                edit.activated.connect(lambda _i, c=edit: _park_cursor(c))
                if initial:
                    _select_initial(edit, str(initial))
            # 宽度由卡片 360px − 左右各 24px 内边距决定，**不要**写 min-width
            fields_box.addWidget(edit)
            self.edits[attr] = edit
        card_lay.addLayout(fields_box)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        cancel_btn = QPushButton("取消")
        cancel_btn.setObjectName("cancelBtn")
        cancel_btn.setCursor(Qt.PointingHandCursor)
        cancel_btn.setFixedSize(*self.BTN_SIZE)
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)
        self.confirm_btn = QPushButton("确认")
        self.confirm_btn.setObjectName("confirmBtn")
        self.confirm_btn.setCursor(Qt.PointingHandCursor)
        self.confirm_btn.setFixedSize(*self.BTN_SIZE)
        self.confirm_btn.clicked.connect(self.accept)
        btn_row.addWidget(self.confirm_btn)
        card_lay.addLayout(btn_row)
        outer.addWidget(card)

        self.setStyleSheet(_CARD_FRAME_QSS + _CARD_EDIT_QSS + _CARD_BTN_QSS)

        # 回车 = 确认（与 InputDialog 一致）。★下拉框自己没有 `returnPressed`，
        #   要从它内部那个编辑框上连（可编辑 combo 才有）。
        for edit in self.edits.values():
            if isinstance(edit, QComboBox):
                edit.lineEdit().returnPressed.connect(self.accept)
            elif hasattr(edit, "returnPressed"):
                edit.returnPressed.connect(self.accept)

        # ★联动放在**最后**：这时所有控件与初值都已就位，铺候选项才不会把初值冲掉。
        self._link_combos(link)

    def _link_combos(self, link):
        """把「接口地址 → 模型名」两个下拉接起来（规则见 `app/providers.py`）。"""
        if not link:
            return
        src = self.edits.get(link[0])
        dst = self.edits.get(link[1])
        if not isinstance(src, QComboBox) or not isinstance(dst, QComboBox):
            return
        # ★顺序：**先**按地址的初值铺一遍模型候选项、**再**连信号。
        #   铺的时候 `preserve_unknown=True` —— 编辑老条目时，用户自定义过的模型名
        #   （比如方舟的接入点 `ep-xxxx`）要原样留住，不能因为"不在清单里"就被换掉。
        self._refill_models(src, dst, preserve_unknown=True)
        # 用户**主动换地址**时：换到新家 ⇒ 原模型名多半不属于新家 ⇒ 自动落到新家第一个
        #   （用户口径「模型的下拉条…根据接口地址的不同选择来进行匹配替换」）。
        src.currentTextChanged.connect(
            lambda _t: self._refill_models(src, dst, preserve_unknown=False))

    def _refill_models(self, src, dst, preserve_unknown: bool):
        """按源（地址）重填目标（模型）的候选项。

        ★源文本查不到一家（自定义地址）⇒ **什么都不做**：用户手填的模型名不能被清掉。
        """
        models = providers.models_for(providers.base_url_of(src.currentText()))
        if not models:
            return
        keep = dst.currentText().strip()
        dst.blockSignals(True)
        dst.clear()
        dst.addItems(models)
        i = dst.findText(keep) if keep else -1
        if i >= 0:
            dst.setCurrentIndex(i)                       # ★在清单里 ⇒ 正正经经选中它
        elif keep and preserve_unknown:
            dst.setCurrentText(keep)                     # ★editable：自定义值也留得住
        else:
            dst.setCurrentIndex(0)                       # 换供应商 ⇒ 落到新家第一个
        dst.blockSignals(False)

    def get(self, attr: str) -> str:
        w = self.edits[attr]
        if hasattr(w, "isChecked") and not isinstance(w, (QComboBox, QLineEdit)):
            return bool(w.isChecked())
        if isinstance(w, QComboBox):
            # ★下拉的显示文本是「服务商名 · 地址」（给人看的），而**存进 config 的必须是
            #   纯地址**（`ai.py` 拿它直接拼 `/chat/completions`）。纯地址挂在候选项的
            #   userData 上，这里按**文本**反查候选项再取它。
            #   ⚠️⚠️**不要**改用 `currentData()`：它跟着 `currentIndex` 走，而可编辑 combo
            #   在用户**手输**时 `lineEdit().setText()` **根本不更新 `currentIndex`**
            #   ⇒ `currentData()` 还停在上一个选中项的旧值 ⇒ 用户明明改了地址、存进配置的
            #   却是旧地址（不报错、不抛异常）。用户手输的文本匹配不到候选项（`findText`
            #   返回 -1）时，正好退回文本原文 —— 自定义地址要的就是这个。
            i = w.findText(w.currentText())
            if i >= 0:
                data = w.itemData(i)
                if isinstance(data, str) and data.strip():
                    return data.strip()
            return w.currentText().strip()
        return w.text().strip()

    def confirmed(self) -> bool:
        return self.result() == QDialog.Accepted
