# -*- coding: utf-8 -*-
"""GUI onboarding; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_BLUE_DARK, COLOR_BLUE_LIGHT, COLOR_DANGER, COLOR_SUCCESS, COLOR_TEXT, COLOR_TEXT_MUTED, COLOR_WHITE)

from ..common import *
from .base import _CardDialog

class FirstRunDialog(_CardDialog):
    """**首次使用引导**（P2）：还没配过 API 时自动弹一次；之后可随时从托盘 / 设置页重开。

    用户视角的问题：装完第一次打开，软件「什么都没发生」—— 因为默认**没有 API Key、
    白名单也是空的**（README 里那「第一次要自己做的两件事」）。本卡把那两件事摆在最前面，
    每项右侧一颗「去设置」直接送到**那一项**的页面。

    - 宽度 360（design.md 4.5 的常规档）。
    - 两项的 ✓/✗ 由 `health.guide_items()` **现算** ⇒ 重新打开时显示的是**当前**进度，
      不是一张写死的说明图。
    - ★2026-10-06（`rev55`）用户口径：正文 = 前言 + 两项；每项右侧一颗**镂空**「去设置」
      （`#outlineBtn`，与设置页 `_setting_outline_button` 同一份 QSS）；卡片右下只留一颗按钮。
    - ★2026-12-04：结束语「显示✓则为配置完成。」删除；两项**全部完成**时，右下按钮文字由
      「稍后再说」改为「关闭」，按钮尺寸保持 88×34，卡片高度继续随正文自适应收紧。
    - ★点某一项的「去设置」= 先关掉本卡、再跳那一项的落点（`_go` + `_FIRST_RUN_TARGETS`）。
    """

    CARD_W = 360
    BTN_W, BTN_H = 88, 34

    def __init__(self, parent, items, on_target=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(self.CARD_W)
        # 「去设置」的去向（`MainWindow._go_health_target`）。None ⇒ 那些按钮**根本不挂**
        # （留一条纯展示的路：别处也能拿它当只读清单）。
        self._on_target = on_target

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = SquircleFrame(COLOR_WHITE, COLOR_BLUE_LIGHT, 16.0)
        card.setObjectName("confirmCard")          # ★沿用五款弹窗那张卡片
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(24, 24, 24, 20)
        card_lay.setSpacing(14)

        title = QLabel("欢迎使用 Ignotus Assistant")
        title.setWordWrap(True)
        title.setStyleSheet(
            ('font-size:15px; font-weight:bold; color:' + COLOR_BLUE_DARK + '; background:transparent;')
        )
        card_lay.addWidget(title)

        intro = QLabel("软件本体已安装，需进行配置才能正常使用：")
        intro.setWordWrap(True)
        intro.setStyleSheet(('color:' + COLOR_TEXT + '; font-size:13px; background:transparent;'))
        card_lay.addWidget(intro)

        for item in items:
            card_lay.addWidget(self._build_item(item))

        all_done = bool(items) and all(item.level == health.LEVEL_OK for item in items)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        later = QPushButton("关闭" if all_done else "稍后再说")
        later.setObjectName("cancelBtn")
        later.setCursor(Qt.PointingHandCursor)
        later.setFixedSize(self.BTN_W, self.BTN_H)
        later.clicked.connect(self.reject)
        btn_row.addWidget(later)
        card_lay.addLayout(btn_row)

        outer.addWidget(card)
        self.setStyleSheet(_CARD_FRAME_QSS + _CARD_BTN_QSS)

    def _build_item(self, item) -> QWidget:
        """一项 = 「✓/✗ + 标题（加粗）+ 一句怎么办」+ **右侧一颗镂空「去设置」**。

        ★这里的 ✓ 判据是 `item.level`（= health 里的 `LEVEL_OK`），**不是**「有没有配置」
          之类的第二套逻辑 —— 引导页和自检页必须同一口径。
        ★「去设置」直接用**设置页那个工厂** `_setting_outline_button`：`#outlineBtn` 在本项目
          一向是透明底 + `1px #378ADD` + 圆角 8px + hover `#E6F1FB`，与设置行里那些按钮
          **逐字同一份 QSS** —— 用户口径「采用镂空的样式」就是这一款。
        ★落点按 `item.key` 查 `_FIRST_RUN_TARGETS`；查不到（或没给回调）⇒ **不挂按钮**。
        """
        done = (item.level == health.LEVEL_OK)
        wrap = QWidget()
        wrap.setStyleSheet("background:transparent;")
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)

        col = QWidget()
        col.setStyleSheet("background:transparent;")
        v = QVBoxLayout(col)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        head.addWidget(_status_dot(item.level), 0, Qt.AlignVCenter)
        name = QLabel(("%s　%s" % ("✓" if done else "•", item.title)))
        name.setStyleSheet(
            "font-size:13px; font-weight:bold; color:%s; background:transparent;"
            % (COLOR_SUCCESS if done else COLOR_BLUE_DARK)
        )
        head.addWidget(name, 1)
        v.addLayout(head)

        body_text = item.detail if done else (item.fix or item.detail)
        body = QLabel("　　" + body_text)      # 缩进两格，与上面的圆点错开
        body.setWordWrap(True)
        pol = body.sizePolicy()
        pol.setHorizontalPolicy(QSizePolicy.Ignored)   # ★别顶宽卡片（见 _SettingRow 的教训）
        body.setSizePolicy(pol)
        body.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; font-size:12px; background:transparent;'))
        v.addWidget(body)
        row.addWidget(col, 1)                  # 文字占满 ⇒ 按钮被顶到那一行的最右

        page, expand = _FIRST_RUN_TARGETS.get(item.key, (None, None))
        if page and self._on_target is not None:
            go = _setting_outline_button("去设置")
            go.clicked.connect(lambda _=False, p=page, e=expand: self._go(p, e))
            row.addWidget(go, 0, Qt.AlignVCenter)
        return wrap

    def _go(self, page, expand):
        """点某一项的「去设置」：**先关掉引导卡**，再把落点交给主窗。

        ★顺序不能反：跳页会把主窗提到最前（`bring_to_front`），而本卡是 **WindowModal**
          子窗 —— 排在后面就会盖在刚跳过去的那一页上；先关掉卡片，用户落到的就是干净的目标页。
        """
        self.accept()
        if self._on_target is not None:
            self._on_target(page, expand)

    @staticmethod
    def show_guide(parent, items, on_target=None):
        """弹一次引导。**非阻塞**（`open()`，不是 `exec()`）。

        ★★为什么必须非阻塞：`main()` 在启动末尾会调它，而 `exec()` 会**嵌一个模态事件循环**
          —— `main()` 从此回不去，`app.exec()` 也永远轮不到。那些「真跑一次 main() 再收尾」的
          探针（`tests/boot_probe.py` 等，它们的 `exec` 是跑一小段就 return 的替身）会当场挂死。
        ★`on_target(page, expand)`：点了某一项的「去设置」之后的回调（`page` 是 `health.PAGE_*`；
          `expand` = 到了那一页要**顺带展开**的分组名，没有就是 `None`）。
        ★返回值是那个弹窗对象（**不阻塞**，所以拿不到「点了哪个按钮」的同步结果）——
          非阻塞是这条路的硬约束，要结果就用 `on_target`。
        """
        dlg = FirstRunDialog(parent, items, on_target)
        dlg.open()
        return dlg

class SelfCheckDialog(_CardDialog):
    """**一键自检**（P2）：把 `health.check_all()` 的清单原样列出来。

    每条 = 「圆点 + 标题（加粗）+ 当前状态一句话」，不通过的再补一行**怎么办**。
    顶部那行汇总写「通过 N · 提示 N · 失败 N」，末尾给一颗「重新检查」（现算，不缓存）。

    ★宽度 440（同 `ChoiceDialog`）：每条要放「标题 + 一句状态 + 一句修复指引」，
      360 装不下、会频繁折行；高度给到 430，一屏能看全六条。

    ★★2026-10-06（`rev56`）用户口径 —— 两件事：
      ① **六条并进一张文本框（分组卡）**：与通用设置那批行**同一张卡、同一条 hover**
         （白 `#FFFFFF` → 淡蓝 `#E6F1FB`、200ms）。以前每条各是一个 `#presetFieldBox` 小框。
      ② **自检要看得见**：开跑时六条**全灰**，再从上到下**逐条点亮**（每条 0.2s）；这段
         时间里「重新检查」**禁用**，并且文字前面转一个圈（`_SpinnerButton`）——
         以前是「啪」一下把结果全画出来，用户分不清「点没点上」。
    """

    CARD_W, CARD_H = 440, 430
    BTN_W, BTN_H = 88, 34
    ROW_MS = 200        # ★每条「点亮」的时长（用户口径 0.2s）
    TICK_MS = 16        # 推进钟的步长（与全项目动画同一档）

    def __init__(self, parent, checks, on_recheck=None, on_target=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(self.CARD_W, self.CARD_H)
        self._on_recheck = on_recheck
        # 失败项那颗「跳转」的去向（`MainWindow._go_health_target`）。None ⇒ 那些按钮**根本不挂**
        # （留一条纯展示的路：别处也能拿它当只读清单）。
        self._on_target = on_target
        self._rows = []
        self._clock = 0
        self._reveal_timer = QTimer(self)
        self._reveal_timer.setInterval(self.TICK_MS)
        self._reveal_timer.timeout.connect(self._reveal_tick)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = SquircleFrame(COLOR_WHITE, COLOR_BLUE_LIGHT, 16.0)
        card.setObjectName("confirmCard")
        card.setFixedSize(self.CARD_W, self.CARD_H)
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(24, 20, 24, 20)
        card_lay.setSpacing(12)

        title = QLabel("一键自检")
        title.setStyleSheet(
            ('font-size:15px; font-weight:bold; color:' + COLOR_BLUE_DARK + '; background:transparent;')
        )
        card_lay.addWidget(title)

        self._summary = QLabel("")
        self._summary.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; font-size:12px; background:transparent;'))
        card_lay.addWidget(self._summary)

        # 滚动区复用设置页那一套（胶囊滚动条 + 垂直常驻位 + body 右留 8px 呼吸位）
        _scroll, _body, self._body_lay = _panel_scroll(card_lay)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        self._recheck_btn = _SpinnerButton("重新检查")
        self._recheck_btn.setObjectName("cancelBtn")
        self._recheck_btn.setCursor(Qt.PointingHandCursor)
        self._recheck_btn.setFixedSize(self.BTN_W, self.BTN_H)
        self._recheck_btn.clicked.connect(self._recheck)
        btn_row.addWidget(self._recheck_btn)
        close_btn = QPushButton("关闭")
        close_btn.setObjectName("confirmBtn")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setFixedSize(self.BTN_W, self.BTN_H)
        close_btn.clicked.connect(self.reject)
        btn_row.addWidget(close_btn)
        card_lay.addLayout(btn_row)

        outer.addWidget(card)
        # ★不再拼 `_PRESET_BOX_QSS`（2026-10-06）：六条已经不住 `#presetFieldBox` 了，合并进的
        #   是 `_SettingGroupCard`（那套皮肤写在卡片自己身上）—— 那句 QSS 归「查看」弹窗用。
        self.setStyleSheet(_CARD_FRAME_QSS + _CARD_BTN_QSS)

        self.set_checks(checks)

    def set_checks(self, checks) -> None:
        """灌一份清单（`on_recheck` 回来之后也走它 —— 重新检查不重建弹窗，只换内容）。

        ★重建完**立刻开跑**那段「逐条点亮」（`_start_reveal`）—— 那就是「点了自检之后画面
          该有的变化」（用户口径）。
        """
        self._checks = list(checks)
        self._reveal_timer.stop()
        _clear_body(self._body_lay)
        self._rows = []
        # 六条 = **一张**分组卡（`_SettingGroupCard`：§4.13 那张卡；行间无缝、行 hover 变色）
        # 自检弹窗不属于管理 / 设置页：继续用调整前的 10px 外框 + 行内 9px。
        _card = _SettingGroupCard(radius=10)
        # ★`on_go` 只在**真有落点**时才给：直接传 `self._go` 等于「每行都可能挂按钮」，
        #   而 `_on_target is None` 这条路（拿它当只读清单用）要求**一颗都不挂**——
        #   挂不挂由 `_CheckRow` 再按「检查级别 == fail」+ 落点表决定。
        _go = self._go if self._on_target is not None else None
        for c in self._checks:
            self._rows.append(_card.add_row(_CheckRow(c, on_go=_go)))
        _card.finish()          # 首 / 末行补卡片内 9px 圆角
        self._body_lay.addWidget(_card)
        self._body_lay.addStretch(1)
        ok, warn, fail = health.summary(self._checks)
        self._summary.setText("通过 %d · 提示 %d · 失败 %d" % (ok, warn, fail))
        # 一条都不失败时，把汇总染成绿色（成功提示，design.md 的 #1E8E3E）
        self._summary.setStyleSheet(
            "color:%s; font-size:12px; background:transparent;"
            % (COLOR_SUCCESS if not fail else COLOR_TEXT_MUTED)
        )
        self._start_reveal()

    # ---- 「逐条点亮」（2026-10-06 用户口径）----

    def _start_reveal(self):
        """开跑：六条先**全灰** + 「重新检查」禁用并转圈，然后由 `_reveal_timer` 推进。"""
        self._clock = 0
        for row in self._rows:
            row.set_reveal(0.0)
        self._recheck_btn.setEnabled(False)
        self._recheck_btn.start_spin()
        if self._rows:
            self._reveal_timer.start()
        else:
            self._finish_reveal()      # 一条都没有：没什么可点的，直接收尾

    def _reveal_tick(self):
        """钟走一格：第 i 条在 `i × 0.2s` 起跑、各自跑 0.2s（**从上到下，逐条**）。"""
        self._clock += self.TICK_MS
        done = True
        for i, row in enumerate(self._rows):
            t = (self._clock - i * self.ROW_MS) / float(self.ROW_MS)
            if t < 1.0:
                done = False
            row.set_reveal(t)
        if done:
            self._finish_reveal()

    def _finish_reveal(self):
        """收尾：全部落到定案色、停圈、把「重新检查」放回可用。

        ★**必须**把按钮放回可用 —— 忘了这一步，这张卡从此点不动（测试与免动画路径也走它）。
        """
        self._reveal_timer.stop()
        for row in self._rows:
            row.set_reveal(1.0)
        self._recheck_btn.stop_spin()
        self._recheck_btn.setEnabled(True)

    def _recheck(self):
        """「重新检查」：向调用方**再要一份清单**（现算，不吃缓存），并重放那段点亮动画。"""
        if self._on_recheck is None:
            return
        self.set_checks(self._on_recheck())

    def _go(self, page, expand):
        """点某一行的「跳转」：**先关掉自检卡**，再把落点交给主窗。

        ★顺序不能反，与 `FirstRunDialog._go` **逐字同一条理由**：跳页会把主窗提到最前
          （`bring_to_front`），而本卡是 **WindowModal** 子窗 —— 排在后面就会盖在刚跳过去的那一页上；
          先关掉卡片，用户落到的就是干净的目标页。
        """
        self.accept()
        if self._on_target is not None:
            self._on_target(page, expand)

    @staticmethod
    def run_check(parent, checks, on_recheck=None, on_target=None):
        dlg = SelfCheckDialog(parent, checks, on_recheck=on_recheck, on_target=on_target)
        dlg.exec()

class UpdateDialog(_CardDialog):
    """**检查更新**（P2）：查 GitHub 最新 release，比 `app.__version__`。

    ★★**联网在后台线程里跑，主线程只轮询结果**：一个 HTTP 请求最长要等到超时（6s），
      直接在 UI 线程里调会把界面冻住 6 秒。线程把三态结果写进**普通 dict**、
      QTimer 每 120ms 读一次 —— 与 `GeneralPanel` 轮询下载进度**同一套写法**，
      **不发 Qt 信号**（本项目的铁律：跨线程只传 str/int）。

    ★四态由 `update.check_latest` 给出，文案在这里成形：
        update → 「发现新版本 vX」+「前往下载」
        latest → 「已是最新版本（vX）」
        none   → 「仓库还没有发布版本」（**不是错误**：新仓库的正常状态）
        error  → 「检查失败：…」（不吓人，可重试）
    """

    CARD_W, CARD_H = 400, 230
    BTN_W, BTN_H = 88, 34
    POLL_MS = 120

    def __init__(self, parent, current, checker=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(self.CARD_W, self.CARD_H)
        # ★`checker` 可注入（测试喂一个不下网的假实现）；默认走 update.check_latest
        self._checker = checker or (lambda: update.check_latest(current))
        # 线程 → 主线程的唯一通道：一个只含 str 的 dict（轮询读，不发信号）
        self._result = {"state": "", "detail": "", "url": ""}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = SquircleFrame(COLOR_WHITE, COLOR_BLUE_LIGHT, 16.0)
        card.setObjectName("confirmCard")
        card.setFixedSize(self.CARD_W, self.CARD_H)
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(24, 20, 24, 20)
        card_lay.setSpacing(12)

        title = QLabel("检查更新")
        title.setStyleSheet(
            ('font-size:15px; font-weight:bold; color:' + COLOR_BLUE_DARK + '; background:transparent;')
        )
        card_lay.addWidget(title)

        self._ver = QLabel("当前版本：v%s" % current)
        self._ver.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; font-size:12px; background:transparent;'))
        card_lay.addWidget(self._ver)

        self._msg = QLabel("正在检查…")
        self._msg.setWordWrap(True)
        pol = self._msg.sizePolicy()
        pol.setHorizontalPolicy(QSizePolicy.Ignored)
        self._msg.setSizePolicy(pol)
        self._msg.setStyleSheet(('color:' + COLOR_TEXT + '; font-size:13px; background:transparent;'))
        card_lay.addWidget(self._msg)

        self._extra = QLabel("")
        self._extra.setWordWrap(True)
        pol = self._extra.sizePolicy()
        pol.setHorizontalPolicy(QSizePolicy.Ignored)
        self._extra.setSizePolicy(pol)
        self._extra.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; font-size:12px; background:transparent;'))
        card_lay.addWidget(self._extra)

        card_lay.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        self._go = QPushButton("前往下载")
        self._go.setObjectName("confirmBtn")
        self._go.setCursor(Qt.PointingHandCursor)
        self._go.setFixedSize(self.BTN_W + 16, self.BTN_H)
        self._go.clicked.connect(self._open_page)
        self._go.setVisible(False)
        btn_row.addWidget(self._go)
        self._retry = QPushButton("重试")
        self._retry.setObjectName("cancelBtn")
        self._retry.setCursor(Qt.PointingHandCursor)
        self._retry.setFixedSize(self.BTN_W, self.BTN_H)
        self._retry.clicked.connect(self._start)
        self._retry.setVisible(False)
        btn_row.addWidget(self._retry)
        close_btn = QPushButton("关闭")
        close_btn.setObjectName("cancelBtn")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setFixedSize(self.BTN_W, self.BTN_H)
        close_btn.clicked.connect(self.reject)
        btn_row.addWidget(close_btn)
        card_lay.addLayout(btn_row)

        outer.addWidget(card)
        self.setStyleSheet(_CARD_FRAME_QSS + _CARD_BTN_QSS)

        self._timer = QTimer(self)
        self._timer.setInterval(self.POLL_MS)
        self._timer.timeout.connect(self._poll)

    # ---- 开始 / 轮询 ----
    def start(self):
        """弹窗显示之后由调用方（或 `show_check`）调一次。"""
        self._start()
        return self.exec()

    def _start(self):
        """起一个后台线程跑检查（**已有线程在跑就不重复起**）。"""
        if self._result.get("state"):
            self._result = {"state": "", "detail": "", "url": ""}
        self._msg.setText("正在检查…")
        self._extra.setText("")
        self._go.setVisible(False)
        self._retry.setVisible(False)

        def work():
            try:
                state, detail, url = self._checker()
            except Exception as e:  # noqa: BLE001  线程里绝不许漏异常（会静默死）
                state, detail, url = update.STATE_ERROR, "检查更新失败：%s" % e, update.RELEASES_PAGE
            # ★只写字符串（跨线程铁律）；主线程在 `_poll` 里取
            self._result["state"] = str(state)
            self._result["detail"] = str(detail)
            self._result["url"] = str(url)

        threading.Thread(target=work, daemon=True).start()
        self._timer.start()

    def _poll(self):
        state = self._result.get("state") or ""
        if not state:
            return
        self._timer.stop()
        detail = self._result.get("detail") or ""
        if state == update.STATE_UPDATE:
            self._msg.setText("发现新版本：%s" % detail)
            self._msg.setStyleSheet(('color:' + COLOR_SUCCESS + '; font-size:13px; background:transparent;'))
            self._extra.setText("可到 GitHub Releases 下载新的成品包（解压覆盖即可）。")
            self._go.setVisible(True)
        elif state == update.STATE_LATEST:
            self._msg.setText("已是最新版本（%s）。" % detail)
            self._msg.setStyleSheet(('color:' + COLOR_SUCCESS + '; font-size:13px; background:transparent;'))
        elif state == update.STATE_NONE:
            self._msg.setText(detail)
            self._msg.setStyleSheet(('color:' + COLOR_TEXT + '; font-size:13px; background:transparent;'))
            self._extra.setText("等作者发布第一个版本后，这里就能检查到更新了。")
        else:
            self._msg.setText(detail)
            self._msg.setStyleSheet(('color:' + COLOR_DANGER + '; font-size:13px; background:transparent;'))
            self._retry.setVisible(True)

    def _open_page(self):
        url = self._result.get("url") or update.RELEASES_PAGE
        QDesktopServices.openUrl(QUrl(url))

    def closeEvent(self, event):
        self._timer.stop()          # 关窗就停表（线程是 daemon，自己会退出）
        super().closeEvent(event)

    @staticmethod
    def show_check(parent, current, checker=None):
        dlg = UpdateDialog(parent, current, checker=checker)
        dlg.start()
        return dlg
