# -*- coding: utf-8 -*-.
"""Pet class _MenuPopup; moved verbatim from app/pet.py."""
from .geometry import *

class _MenuPopup(QWidget):
    """自绘的右键弹窗（2026-09-19 八改：用它替掉 `QMenu`）。

    为什么要换：八改时用户要的弹出效果里带「**50% → 100% 缩放**」，而 `QMenu` 是 Qt 自己管的原生弹窗，
    只能整窗改不透明度 / 挪位置，**缩放不了**；二改那版「快照替身窗」又会先冒出一张缩小、发糊的菜单
    （四改已否）。所以改成**自己画的弹窗**：面板、菜单项、勾选、小尖、分隔线全在 `paintEvent()` 里画 ——
    自绘的另一个好处是**文字按当前字号当场重画**（不是把位图拉大，任何比例都清晰）。

    ⚠️ **2026-09-19 十四改：缩放整条路去掉了** —— 用户口径「不再进行大小上的变化，只要求右键淡入
    （仅不透明度提高）」。于是 `MENU_POP_SCALE` / `MENU_POP_BASE` / `_pop_base_color()` /
    `_apply_anim()` / `_progress` / `_scaling` 全部删除，`paintEvent` 只剩 `p.setOpacity(_opacity)`
    这一个动画通道，一级与二级完全同一条路；窗口几何从 `pop_up()` 到关掉**一动不动**。
    淡入淡出共用同一层底：`paintEvent` 先把**抓来的真桌面**不透明地铺满，再按 α 叠面板 ——
    `α×菜单 + (1−α)×真桌面`，这才是字面意义的「仅不透明度提高」。

    样式与原菜单逐项对齐（规格见 design.md 4.10）：白底 `#FFFFFF`、1px 黑边、圆角 3px、内边距 4px、
    菜单项内边距 `8px 14px`、hover 浅蓝底 `#E6F1FB` + 深蓝字 `#0C447C`、分隔线 `#CBD5E1`
    （1px；左右各内缩 6px、上下各留 4px）、「切换」右侧一个小尖。

    最顶上「音量条」那一行仍然是**真的子控件** `_VolumeBar`（要能拖、能点喇叭）：静止时由它自己画，
    **动画期间**把它 `hide()`、改用 `render()` 画上去，动画一结束再显示回真控件
    （位置尺寸一模一样，看不出切换）。
"""

    TICK_MS = 100        # 二级弹窗宽限计时的检查步长
    # 2026-09-20 十七改：**二级占着鼠标时替一级自算 hover 的节拍**（≈一帧）。
    # 16ms 是为了跟手；窗口只有 155×224，一跳一次 `update()` 的开销可忽略（行没变就不重绘）。
    HOVER_MS = 16

    def __init__(self, content_w: int = MENU_CONTENT_W, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.Popup | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)          # hover 高亮：不按鼠标也要收到 mouseMoveEvent
        self._base_content_w = int(content_w)   # 内容区最小宽度（二级弹窗给 0 = 按文字自适应）
        self._content_w = int(content_w)
        self._panel_size = QSize(self._content_w + 2 * (VOL_MENU_PAD + MENU_BORDER_W), 0)
        self._rows = []                      # 行表（见 add_*）；每行都带一个 "rect"
        self._bar = None                     # 音量条子控件（"volume" 那一行）
        self._hover = -1                     # 鼠标停在哪一行（-1 = 不在任何一行上）
        self._pressed = -1                   # 按下时命中的行（松开要求同一行才触发）
        self._side = "right"                 # 贴贴图的哪一侧（十四改后只剩记录意义：不再影响几何）
        self._owner = None                   # 二级弹窗记着它是谁的二级（选中后要连一级一起关）
        self._sub = None                     # 二级弹窗（「切换」）
        self._sub_row = -1                   # 「切换」那一行的下标
        self._out_ms = 0                     # 鼠标既不在「切换」行、也不在二级弹窗内，已持续多久
        self._closing = False
        # 十四改：没有缩放了 —— `_progress` / `_scaling` 已删除，弹窗只有**不透明度**在动。
        self._opacity = 1.0                  # 整窗不透明度（淡入 0→1 / 淡出 1→0）
        self._backdrop = None                # 十改：抓来的「窗口底下那张桌面」（自制 save-bits，见 pop_up）
        # 十四改：右键重开用的回调（`PetWindow._menu()` 装）：收到新的**屏幕坐标**点击点，
        # 由它按 `menu_rect()` 重算位置再 `repop()`。为 None 时退化成「原地重新淡入」。
        self.reopen_at = None
        self._anim = None
        self._loop = None                    # `run()` 里那个事件循环
        self._poll = QTimer(self)            # 二级弹窗的宽限计时
        self._mask_key = None                # 上一帧 region 的键（一样就不必再 setMask）
        self._poll.setInterval(self.TICK_MS)
        self._poll.timeout.connect(self._tick)
        # 2026-09-20 十七改：二级一 `show()`，Qt 就把鼠标投给**二级**（`activePopupWidget()` 换人，
        # 实测），一级从此**收不到真的 `mouseMoveEvent` / press / release** —— 表现就是
        # 「二级在的时候，一级既不高亮、点了也不生效」。所以自己补一条路：
        #   * hover → 这张 16ms 的表（`_hover_tick()` 用 `QCursor.pos()` 反算）；
        #   * 点击 → `eventFilter` 里转发（`_forward_press()`：**按下即生效** + 关掉整套）。
        # 它**只在**「二级可见 && 一级不是活动 popup」时工作（`_sub_owns_mouse()`），一还权就自己停，
        # 所以不会和真的 `mouseMoveEvent` 抢 `_hover`。
        self._hover_poll = QTimer(self)
        self._hover_poll.setInterval(self.HOVER_MS)
        self._hover_poll.timeout.connect(self._hover_tick)
        self._swallow_release = False        # 转发过按下 → 把配对的抬起也吃掉，别漏给 Qt

    # ---- 内容（行）----
    def add_volume(self, bar) -> None:
        """最顶端那一行：音量条（真子控件）。"""
        bar.setParent(self)
        bar.ensurePolished()
        bar.show()
        self._bar = bar
        self._rows.append({"kind": "volume", "rect": QRect()})

    def add_separator(self) -> None:
        self._rows.append({"kind": "sep", "rect": QRect()})

    def add_item(self, text, on_trigger=None, checkable=False, checked=False,
                 enabled=True, submenu=None) -> None:
        self._rows.append({"kind": "item", "text": str(text), "trigger": on_trigger,
                           "checkable": bool(checkable), "checked": bool(checked),
                           "enabled": bool(enabled), "submenu": submenu, "rect": QRect()})
        if submenu is not None:
            if submenu.parent() is not None:
                submenu.setParent(None)      # 二级弹窗是长驻的独立顶层窗，不能跟着一级弹窗销毁
            submenu._owner = self
            self._sub = submenu
            self._sub_row = len(self._rows) - 1

    def clear_rows(self) -> None:
        """重填行（长驻的二级弹窗每次开菜单重填角色项时用）。"""
        self._rows = []
        self._bar = None
        self._sub = None
        self._sub_row = -1
        self._hover = -1
        self._pressed = -1

    def rows(self):
        """行表（只读；冒烟测试按它逐行断言）。"""
        return self._rows

    def row_text(self, index: int) -> str:
        row = self._rows[index]
        return row["text"] if row["kind"] == "item" else ""

    def row_rect(self, index: int) -> QRect:
        return QRect(self._rows[index]["rect"])

    def bar(self):
        return self._bar

    def submenu(self):
        return self._sub

    # ---- 排版 ----
    def _item_h(self) -> int:
        """菜单项行高 = 文字行高 + 上下各 8px（原 QSS `padding:8px 14px` 的效果）。"""
        return self.fontMetrics().height() + 2 * MENU_ITEM_PAD_Y

    def _width_need(self) -> int:
        """内容区宽度：至少 `_base_content_w`，再看每行文字要多宽。"""
        fm = self.fontMetrics()
        need = self._base_content_w
        for row in self._rows:
            if row["kind"] != "item":
                continue
            tail = MENU_ITEM_PAD_X
            if row["submenu"] is not None:
                tail += MENU_ARROW_DX + 4
            need = max(need, MENU_ITEM_TEXT_X + fm.horizontalAdvance(row["text"]) + tail)
        return need

    def _relayout(self) -> None:
        pad = VOL_MENU_PAD + MENU_BORDER_W
        self._content_w = self._width_need()
        y = pad
        for row in self._rows:
            if row["kind"] == "volume":
                h = MENU_ITEM_H
                if self._bar is not None:
                    self._bar.setGeometry(pad, y, self._content_w, h)
            elif row["kind"] == "sep":
                h = 2 * MENU_SEP_Y + 1
            else:
                h = self._item_h()
            row["rect"] = QRect(pad, y, self._content_w, h)
            y += h
        self._panel_size = QSize(self._content_w + 2 * pad, y + pad)
        # 十改：窗口尺寸**就是面板尺寸**（不再留 20px 动画余量）—— 用户口径「黑底高度要和菜单高度一致」。
        # 十四改：没有缩放 / 位移了，窗口 == 面板 == 终态，既不需要额外余量，也不会被窗口下沿裁掉。
        self.resize(self._panel_size)

    def sizeHint(self):  # noqa: N802 (Qt 命名)
        """**面板**尺寸（含内边距与 1px 边框；十改起 == 窗口尺寸，不再有底部动画余量）。

        上屏前就能算准 —— 版是自己排的，不靠 Qt 猜；`menu_rect()` 与冒烟测试都用这个尺寸。
        """
        self._relayout()
        return QSize(self._panel_size)

    def _panel_rect(self) -> QRect:
        """面板在窗口里的矩形 —— 命中判定用它（十改起窗口 == 面板，恒等于 `rect()`）。"""
        return QRect(0, 0, self._panel_size.width(), self._panel_size.height())

    def _panel_global_rect(self) -> QRect:
        """面板在**屏幕**上的矩形 —— 命中判定 / 宽限计时都用它（十改起窗口 == 面板）。"""
        return QRect(self.mapToGlobal(QPoint(0, 0)), self._panel_size)

    def _panel_hit(self, pos: QPoint) -> bool:
        """`pos`（屏幕坐标）落在自己或二级弹窗的**面板**上？—— 点在这块里都算「点在菜单上」。"""
        if self._panel_global_rect().contains(pos):
            return True
        sub = self._sub
        return (sub is not None and sub.isVisible()
                and sub._panel_global_rect().contains(pos))

    def _sub_hit(self, pos: QPoint) -> bool:
        """`pos` 落在「切换」那一行或二级弹窗面板上？—— 二级弹窗的宽限计时只看这两处。"""
        if 0 <= self._sub_row < len(self._rows):
            r = self._rows[self._sub_row]["rect"]
            if QRect(self.mapToGlobal(r.topLeft()), r.size()).contains(pos):
                return True
        sub = self._sub
        return (sub is not None and sub.isVisible()
                and sub._panel_global_rect().contains(pos))

    def _on_self_panel(self, pos: QPoint) -> bool:
        """`pos`（屏幕坐标）落在**一级自己**的面板上？—— 与 `_panel_hit()` 的区别是不含二级面板。

        十七改转发点击要用它：只有落在一级面板上的左键才归我们管，落在二级面板上的必须放行
        （那是二级自己的 hover / 选中）。
        """
        return self._panel_global_rect().contains(pos)

    def _sub_owns_mouse(self) -> bool:
        """二级弹窗是否正占着鼠标（= 一级收不到真的鼠标事件）。

        2026-09-20 十七改量到：一级与二级**都是 `Qt.Popup`**，而 Qt **只把鼠标投给「活动 popup」**——
        二级 `show()` 之后 `QApplication.activePopupWidget()` 就从一级切到二级，直到二级真的
        `hide()` 才还给一级（★**淡出那 `MENU_FADE_MS` 全程也算**：`closing=True`、`opacity 0.85 → 0.47`
        期间它仍是活动 popup，实测）。所以「一级收不到事件」的判据就是这一句。

        ⚠️ 这个判据同时是**自限开关**：将来 Qt 若改成「一级也能收到事件」，这里立刻返回假 →
        自算 hover 与点击转发一起失效，**不会**和真事件造成双动作。
        万一 `QApplication` 还没建（理论上不可能：菜单自己就是 Qt 应用里的窗口）就保守认为二级占着 ——
        那个方向上最坏也只是「多做一遍我们本来就要做的事」。
        """
        if self._sub is None or not self._sub.isVisible():
            return False
        app = QApplication.instance()
        if app is None:
            return True
        return app.activePopupWidget() is not self

    def _forward_press(self, pos: QPoint) -> bool:
        """十七改：二级占着鼠标时，一级面板上的左键由**我们自己**处理（用户口径：**按下即生效**）。

        为什么要转发：二级一开，一级收不到 press/release，点一级项只会走 Qt 的
        「点到活动 popup 之外」逻辑 —— **把二级关掉、那一项不触发**（用户报的「不能对一级菜单进行操作」）。

        返回 True = 把这一下吃掉（调用方还会把配对的抬起一起吃掉）。
        返回 False = 放行，交给 Qt（**只有音量条那一行**）。

        ⚠️ **音量条（`kind == "volume"`）故意不接管**：它是真子控件（`_VolumeBar`：滑块要能拖、
        喇叭要能点），接管一次按下就得把后续 move/release 也自己回灌给滑块，否则「拖音量」会坏 ——
        为这一条窄缝（≤ `TICK_MS` + `MENU_FADE_MS` ≈ 400ms）引入一套合成鼠标事件不划算。
        放行之后 Qt 会把二级收掉，用户再拖就是正常状态（见 devlog 第十七轮的「残留限制」）。
        """
        row = self._row_at(self.mapFromGlobal(pos))
        if row >= 0 and row == self._sub_row:
            # 「切换」那一行：二级本来就该开着 → 保持不动（别被这次点击关掉）
            self._show_submenu()
            return True
        item = self._rows[row] if row >= 0 else None
        if item is not None and item["kind"] == "volume":
            return False
        if item is not None and item["kind"] == "item" and item["enabled"]:
            cb = item.get("trigger")
            self.close_all()                 # 用户口径：直接生效**并关掉整套**
            if cb is not None:
                cb()
            return True
        # 分隔线 / 面板空白 / 禁用项：与「二级没开时」逐字一致 —— 什么都不做，只把这一下吃掉
        # （不放行是因为放行会落回 Qt 的 popup 逻辑，把二级提前 hide 掉、没有淡出）
        return True

    def eventFilter(self, obj, ev):  # noqa: N802 (Qt 命名)
        """`PetWindow._menu()` 开着菜单时把本窗装到 `QApplication` —— 在这里定菜单的键鼠语义。

        为什么要应用级拦：`Qt.Popup` 的默认处理是「点到外面 → 直接 hide()」—— 淡出没机会播，
        而且那一下还会被 Qt 的 popup 逻辑吞掉（用户实感就是「要在外面点两次才关得掉」）。
        这里在事件送到窗口之前先接住，把这一下**吃掉**并按下面三条规则处理（2026-09-19 十四改）：

        | 点在哪 | 什么键 | 行为 |
        |---|---|---|
        | 菜单里 / 菜单外 | **右键** | **重复弹出**（`_repop_at`：按新点击点重算位置、重新从 α=0 淡入）—— 用户口径「重复按右键则重复弹出而非起到**切换状态**的作用」 |
        | **菜单外** | 左键 | `close_all()` 整套淡出 —— 用户口径「**左键**菜单外的空间才会淡出」 |
        | 菜单里 | 左键 | **不拦**（返回 False），交给弹窗自己走 hover / 选中 |
        | 菜单外 | 其它键 | 吃掉、不动（别让它落到 Qt 的 popup 逻辑上被立刻 hide 掉） |

        ★**2026-09-20 十七改**：上表的「菜单里 | 左键 | 不拦」在**二级开着时是错的** ——
        Qt 这时把鼠标投给了二级，一级**根本收不到** press/release，那一下只会走 Qt 的
        「点到活动 popup 之外」逻辑（**把二级关掉、项不触发**）。所以二级占着鼠标
        （`_sub_owns_mouse()`）时补一张表：

        | 点在哪 | 什么键 | 行为 |
        |---|---|---|
        | **一级面板** | 左键 | **自己转发**（`_forward_press()`：**按下即生效** + `close_all()`），并把配对的抬起也吃掉 |
        | 一级的**音量条**那一行 | 左键 | **放行**（返回 False）—— 它是真子控件，要留给滑块自己拖（见 `_forward_press`） |
        | 一级面板的空白 / 分隔线 / 禁用项 | 左键 | 吃掉、什么都不做（与二级没开时逐字一致） |
        | 「切换」那一行 | 左键 | 保持二级开着（不关） |
        | 二级面板 / 菜单外 | 任意 | 与上表一致，不受影响 |

        （hover 那一路不走事件 —— 见 `_hover_tick()`：二级占着鼠标时用 16ms 的表自己算。）
        """
        if (ev.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)
                and self.isVisible()):
            pos = ev.globalPosition().toPoint() if hasattr(ev, "globalPosition") else QCursor.pos()
            btn = ev.button() if hasattr(ev, "button") else Qt.NoButton
            self._swallow_release = False      # 十七改：每次按下都重置配对标记
            if btn == Qt.RightButton:
                self._repop_at(pos)
                return True
            # 十七改：二级占着鼠标时，落在一级面板上的左键由我们自己转发 ——
            # 否则这一下只会被 Qt 的 popup 逻辑拿去「把二级关掉」，那一项不触发。
            if btn == Qt.LeftButton and self._sub_owns_mouse() and self._on_self_panel(pos):
                ate = self._forward_press(pos)
                self._swallow_release = ate     # 吃下了按下 → 抬起也一起吃掉，别漏给 Qt
                return ate
            if not self._panel_hit(pos):
                if btn == Qt.LeftButton:
                    if not self._closing:      # 正在淡出时再点一下：别重置动画，让它淡完
                        self.close_all()
                return True
        elif (ev.type() == QEvent.Type.MouseButtonRelease and self._swallow_release):
            # 十七改：只吃掉**我们转发过按下**的那一次抬起（`_swallow_release` 配对标记）——
            # 无差别吃抬起会把用户在**二级**上正常选角色那一下也吞掉。
            if (ev.button() if hasattr(ev, "button") else Qt.NoButton) == Qt.LeftButton:
                self._swallow_release = False
                return True
        return super().eventFilter(obj, ev)


    # ---- 弹出 / 收起 ----
    def _grab_backdrop(self, rect: QRect, prev_rect: QRect | None = None,
                       prev_pix=None):
        """抓一张「`rect` 处、弹窗**底下**的桌面」当底板（十改）。

        为什么要这个：`Qt.Popup` 在 Windows 上不是分层窗口，带 alpha 的像素会和**窗口自己的底色**混
        （实测 `opacity=0.5` 时面板是 `(127,127,127)` = 白混黑，而不是混桌面）。Qt 本来会给 popup 做
        save-bits（先把窗口下面那块屏幕存下来当底），这台机器上没生效，那就自己抓一张：淡入淡出混的
        就是真桌面，不会有黑，观感跟分层窗口一致。抓失败（离屏 / 权限）返回 `None` —— `paintEvent`
        里还有「整窗刷成菜单底色」的兜底，照样不会黑。

        ⚠️ **重复弹窗换位置**（十四改，右键重开）时必须传 `prev_rect` / `prev_pix`（= 我们自己现在正
        盖着的那个矩形 + **那时候抓到的干净底图**）：新矩形和旧矩形重叠的那块里，屏幕上是**我们自己**
        （菜单还开着），直接抓会把残影抓到手里 → 淡入时会看见「上一张菜单的鬼影」。所以抓完再用旧底图
        把重叠区**覆盖回去**（`CompositionMode_Source`）。抓取必须在 `setGeometry()` **之前**做 ——
        位置一挪，污染范围就变成整个新矩形、补不回来了。

        dpr 说明：`grabWindow()` 出来是**设备像素**（本机 1.5）且带 `devicePixelRatio`，`paintEvent` 里
        `drawPixmap(0, 0, …)` 正好按逻辑尺寸贴上。这里补丁要把坐标降成**纯设备像素**算（先把 dpr 置 1），
        最后再把 dpr 还原回去，否则贴出来会大 1.5 倍。
        """
        screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return None
        shot = screen.grabWindow(0, rect.x(), rect.y(), rect.width(), rect.height())
        if shot.isNull():
            return None
        if prev_pix is None or prev_rect is None or prev_rect.isEmpty():
            return shot
        inter = QRect(rect).intersected(prev_rect)
        if inter.isEmpty():
            return shot                        # 换到完全不重叠的地方 → 本来就干净
        img = shot.toImage().convertToFormat(QImage.Format_RGBA8888)
        old = prev_pix.toImage().convertToFormat(QImage.Format_RGBA8888)
        dpr = (img.width() / float(rect.width())) if rect.width() else 1.0
        sx = int(round((inter.x() - prev_rect.x()) * old.width() / float(prev_rect.width())))
        sy = int(round((inter.y() - prev_rect.y()) * old.height() / float(prev_rect.height())))
        dx = int(round((inter.x() - rect.x()) * dpr))
        dy = int(round((inter.y() - rect.y()) * dpr))
        w = int(round(inter.width() * dpr))
        h = int(round(inter.height() * dpr))
        img.setDevicePixelRatio(1.0)           # 补丁阶段一律按设备像素算，别让 dpr 掺进来
        p = QPainter(img)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.drawImage(QRect(dx, dy, w, h), old, QRect(sx, sy, w, h))
        p.end()
        out = QPixmap.fromImage(img)
        out.setDevicePixelRatio(dpr)           # 还原：`paintEvent` 里要按逻辑尺寸贴
        return out

    def pop_up(self, rect: QRect, side: str = "right", duration: int | None = None,
               prev_rect: QRect | None = None, prev_pix=None) -> None:
        """摆到 `rect`（终态）并开始**淡入**（2026-09-19 十四改：一级 / 二级同一条路）。

        用户口径（十四改）：「**不再进行大小上的变化**，只要求右键淡入（**仅不透明度提高**）」——
        所以这里只把 `_opacity` 0 → 1，`MENU_POP_MS`（一级）/ `SUBMENU_FADE_MS`（二级，由
        `duration=` 传进来）时长，painter 不加任何变换。八改～十三改那套「50% → 100% 缩放」的原点 /
        底边钉住 / `_progress` / `_apply_anim()` 全部删除（`smoke_pet` 有 reverse 断言钉着）。

        淡入的**底** = 抓来的真桌面（与淡出同一条路）→ 合成 = `α×菜单 + (1−α)×真桌面`，
        这才是字面意义的「仅不透明度提高」；抓不到时兜底铺 `MENU_BG`。

        `prev_rect` / `prev_pix` 只在**重复弹窗**（右键重开、位置变了）时传，用来把重叠区补干净
        （见 `_grab_backdrop` 的 ⚠️）。
        """
        self._side = side
        self._closing = False
        self._opacity = 0.0
        self._hover = -1
        self._pressed = -1
        self._relayout()
        # 在 show() / setGeometry() **之前**抓，别把弹窗自己（或它挪过去之后的身子）抓进去
        self._backdrop = self._grab_backdrop(rect, prev_rect, prev_pix)
        self.setGeometry(rect)                         # 十改：窗口 == 面板，不再多留 20px
        self._mask_key = None
        self._apply_mask()
        self._sync_children()
        self.show()
        self.repaint()               # 立刻按 α=0 画一帧：换位置重开时不会留「旧菜单停在新位置」的一帧
        self._animate(0.0, 1.0, self._on_in_frame, self._on_in_done,
                      MENU_POP_MS if duration is None else int(duration))

    def repop(self, rect: QRect, side: str = "right") -> None:
        """十四改：**重复弹出** —— 菜单已经开着时再按右键走这里。

        用户口径：「若重复按右键则**重复弹出**而非起到**切换状态**的作用」。所以不是把它当开关关掉，
        而是① 二级弹窗先收掉（回到初始态）、② 按新 `rect` 重新弹一次（不透明度重头 0 → 1）。
        底图沿用「旧矩形 + 旧底图」补重叠区（`pop_up` 的 `prev_*`），所以不会抓到自己。
        """
        self._hide_submenu(animated=False)
        self.pop_up(rect, side, prev_rect=QRect(self.geometry()), prev_pix=self._backdrop)

    def _repop_at(self, global_pos: QPoint) -> None:
        """右键落点 `global_pos` → 重新弹出。

        `reopen_at` 由 `PetWindow._menu()` 装上（它才有贴图 / 可用区，能按 `menu_rect()` 重算位置）；
        没装（离屏单测直接构造弹窗）就退化成「原地重新淡入」。
        """
        if self.reopen_at is not None:
            self.reopen_at(global_pos)
        else:
            self.repop(QRect(self.geometry()), self._side)

    def run(self) -> None:
        """模态地跑到弹窗关掉（替代 `QMenu.exec()`）。"""
        loop = QEventLoop(self)
        self._loop = loop
        loop.exec()
        self._loop = None

    def close_animated(self) -> None:
        """播 `MENU_FADE_MS` 的淡出，播完真的关掉（并退出 `run()` 的事件循环）。"""
        if self._closing:
            return
        self._closing = True
        self._hide_submenu(animated=False)
        self._animate(self._opacity, 0.0, self._on_in_frame, self._finish_close)
        # 兜底：万一动画没被事件循环驱动（窗口已经没了 / 被别的东西抢了），时间到了也一定关掉
        QTimer.singleShot(MENU_FADE_MS + 200, self._finish_close)

    def close_all(self) -> None:
        """把**当前这一套**菜单一起淡出关掉：二级弹窗（开着的话）先起淡出，再关自己。

        顺序要紧：`close_animated()` 里那次「立刻收二级」在 `_hide_submenu(animated=False)` 见到
        `sub._closing` 已经是 True 时会直接让开（见那里），所以得先给它起动画，别被拍灭。
        """
        sub = self._sub
        if sub is not None and sub.isVisible() and not sub._closing:
            sub.close_animated()
        self.close_animated()

    def cancel_close(self) -> None:
        """撤销一次正在播的淡出（鼠标又移回来了）—— 用户口径：回到规定范围内就不关。"""
        if not self._closing:
            return
        self._stop_anim()
        self._closing = False
        self._opacity = 1.0
        self._sync_children()
        self.update()

    def hide_now(self) -> None:
        """立刻收掉（不播淡出）：一级弹窗关掉时顺手收二级弹窗用。"""
        self._stop_anim()
        self._poll.stop()
        self._hide_submenu(animated=False)
        self._closing = False
        self._opacity = 0.0
        self._backdrop = None
        self._sync_children()
        self.hide()

    def _finish_close(self) -> None:
        if not self._closing:
            return
        self._stop_anim()
        self._poll.stop()
        self._hide_submenu(animated=False)
        self._opacity = 0.0
        self._backdrop = None
        self._sync_children()
        self.hide()
        self._closing = False                # 复位：不复位的话这一只淡出过一次就再也弹不出来
        # 十七改：一次点完之后菜单就没了，配对的抬起不一定还会来（窗口已经 hide）
        # ⇒ 把「吃掉抬起」的标记清掉，免得带到下一次开菜单。
        self._swallow_release = False
        if self._sub is not None:
            self._sub._owner = None          # 一级关了，二级别再回头找它
        loop, self._loop = self._loop, None
        if loop is not None:
            loop.quit()

    def _animate(self, a: float, b: float, on_value, on_done, duration=None) -> None:
        self._stop_anim()
        anim = QVariantAnimation(self)
        anim.setDuration(MENU_FADE_MS if duration is None else int(duration))
        anim.setStartValue(float(a))
        anim.setEndValue(float(b))
        # 淡入（b > a）用 OutQuad：0.1s 到 51%、0.2s 到 75% —— 前半程就把不透明度推上去，收尾柔和。
        # （六改起用过的 OutCubic 是 79% / 94%，一上来就太满，十一改换掉。）淡出仍用 Linear。
        anim.setEasingCurve(QEasingCurve.OutQuad if b > a else QEasingCurve.Linear)
        anim.valueChanged.connect(lambda v: on_value(float(v)))
        if on_done is not None:
            anim.finished.connect(on_done)
        self._anim = anim
        anim.start()

    def _stop_anim(self) -> None:
        anim, self._anim = self._anim, None
        if anim is not None:
            anim.stop()
            anim.deleteLater()

    def _on_in_frame(self, v: float) -> None:
        """淡入 / 淡出的**每一帧**（两个方向共用这一条）：只动不透明度。

        十四改起没有缩放，一级 / 二级、淡入 / 淡出都是同一套 —— 原先淡出还另有一份
        逐字相同的 `_on_out_frame`，已合并到这里（`_close_animated` 直接连它）。
        """
        self._opacity = v
        self._apply_mask()
        self._sync_children()
        self.update()

    def _on_in_done(self) -> None:
        """淡入收尾：不透明度到 1.0、`_animating()` 翻假 —— 顺手把**真控件**显示回来。

        ⚠️ 别省这一步。`_sync_children()` 只在动画的**帧**里被调，「动画结束」不是一个帧：末帧万一
        不是恰好 1.0（或动画被提前 `_stop_anim()` 掉），少了这一下音量条就会一直停在「动画期间」的
        `hide()` 状态，而 `paintEvent` 也不再 `render()` 它 —— 菜单弹完，最顶上那条音量条是**空白**的
        （十改时真机截图才发现；十一改合成一段后 `_on_in_frame` 的末帧通常已经覆盖了，但这一下是兜底，
        `smoke_pet` 有**结构层断言**钉着它，别删）。
        """
        self._opacity = 1.0
        self._sync_children()
        self.update()

    def _animating(self) -> bool:
        """十四改起只看**不透明度** —— 没有缩放，所以 `_progress` 这个通道连同它的判据一起删掉了。"""
        return self._opacity < 0.999

    def _sync_children(self) -> None:
        """动画期间把子控件藏起来（改由 `paintEvent` 用 `render()` 画上去），静止时再显示回真控件。"""
        if self._bar is not None:
            self._bar.setVisible(not self._animating())

    def _apply_mask(self) -> None:
        """把窗口 **region 裁成面板的圆角形状**（九改；十改后窗口 == 面板；十四改起不再逐帧变）。

        为什么非要裁：`Qt.Popup` 在 Windows 上**不是分层窗口**，`WA_TranslucentBackground` 不生效，
        凡是我们没画到的地方都会露窗口初始底色 —— 圆角外那一圈就是黑的。这里用窗口 region 顶上：
        只留面板那块，其余直接不属于本窗口。

        ⚠️ **十四改起不再逐帧变**：没有缩放了（用户口径「不再进行大小上的变化」），窗口几何从头到尾
        == 面板，所以 region 就是**面板的圆角矩形**，`pop_up()` 里算一次就够。八改～十三改那套
        「按当前缩放算 region、底边钉住、锚边跟 `side` 走」的算式随之删除 —— 十三改修的那个
        「region 只缩高度、右侧漏出一条底色」的 bug 是从根上没了的（不再有 scale 这个概念）。
        """
        w, h = self._panel_size.width(), self._panel_size.height()
        pad = MENU_MASK_PAD
        key = (w, h, pad)
        if key == self._mask_key:
            return
        self._mask_key = key
        radius = MENU_RADIUS + pad
        path = continuous_rect_path(
            QRectF(-pad, -pad, w + 2 * pad, h + 2 * pad), radius
        )
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    def hideEvent(self, e):  # noqa: N802 (Qt 命名)
        self._poll.stop()
        loop, self._loop = self._loop, None
        if loop is not None:
            loop.quit()
        super().hideEvent(e)

    # ---- 画 ----
    def paintEvent(self, e):  # noqa: N802 (Qt 命名)
        p = QPainter(self)
        # `Qt.Popup` 在 Windows 上**不是分层窗口**（八改/九改实测）：我们画上去的像素**不和桌面合成**，
        # 而是和**窗口自己的底色**（实测 #1e1e1e）合成。所以必须自己先铺一层「窗口底下那张桌面」，
        # 半透明像素混的才是真桌面 —— 观感跟分层窗口一致。
        # 十四改起**淡入淡出共用这一层底**（用户口径：「只要求右键淡入（仅不透明度提高）」）：
        # 合成 = `α×菜单 + (1−α)×真桌面` = 字面意义的「只在不透明度上变化」，
        # 也顺手把十二改以来那层「底层」（先白后深）彻底去掉了。
        # ⚠️ 这一层**不跟着 `_opacity` 淡**：一淡就露出窗口底色（深色），收尾会闪一下黑。
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), QColor(MENU_BG))        # 兜底：抓不到桌面（离屏）时也不会是黑
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        if self._backdrop is not None:
            p.drawPixmap(0, 0, self._backdrop)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing
                         | QPainter.SmoothPixmapTransform)
        p.setOpacity(self._opacity)          # 十四改：唯一的动画通道（没有缩放，`_apply_anim` 已删）
        self._paint_panel(p)
        self._paint_content(p)
        p.end()

    def _paint_panel(self, p: QPainter) -> None:
        """底板：菜单背景色 + 1px 黑边（与 `_paint_content` 同一段绘制 —— 十一改起不再是两段）。"""
        # 白底**画到面板外 1px**：窗口 region 就是面板的圆角形状，外扩这一圈保证 region 里每个像素都被
        # 不透明底色盖满（否则边缘那半像素会露窗口初始底色）；外扩部分在 region 外，看不见。
        w, h = float(self._panel_size.width()), float(self._panel_size.height())
        draw_continuous_rect(
            p, QRectF(-1.0, -1.0, w + 2.0, h + 2.0), MENU_RADIUS + 1.0,
            MENU_BG, None, 0.0,
        )
        draw_continuous_rect(
            p, QRectF(0.0, 0.0, w, h), MENU_RADIUS,
            None, MENU_BORDER, MENU_BORDER_W,
        )

    def _paint_content(self, p: QPainter) -> None:
        """内容：音量条（动画期间 `render()`）/ 分隔线 / 菜单项文字 / 勾选 / 小尖。"""
        for i, row in enumerate(self._rows):
            if row["kind"] == "volume":
                # 只有**动画期间**才替它画：那时它被 hide() 了，`render()` 走的是「当场重绘」
                # 这条路。静止时它自己画 —— 对可见控件再 `render()` 反而会去
                # 拷它的 backing store，拷出来是一块脏底色（实测是一块深灰）。
                if self._bar is not None and self._animating():
                    # ⚠️ **必须只画子控件**（`DrawChildren`）：`QWidget.render()` 默认还带
                    # `DrawWindowBackground` —— 会先按窗口调色板把整块刷成 `Window` 色，
                    # 而本弹窗调色板的 `Window` 实测是 `#1e1e1e`（深色）。于是动画期间
                    # 音量条那行是**黑底**，动画一结束改走正常绘制（`autoFillBackground=False`，
                    # 不刷背景）才变回菜单白 —— 就是用户报的「动画中音量条背景是黑的」。
                    self._bar.render(p, row["rect"].topLeft(), QRegion(),
                                     QWidget.RenderFlag.DrawChildren)
            elif row["kind"] == "sep":
                r = row["rect"]
                p.setPen(QPen(QColor(MENU_SEP), 1))
                p.drawLine(QPointF(r.x() + MENU_SEP_X, r.center().y() + 0.5),
                           QPointF(r.right() + 1 - MENU_SEP_X, r.center().y() + 0.5))
            else:
                self._paint_item(p, row, i)

    def _ink_of(self, row, selected: bool) -> QColor:
        if not row["enabled"]:
            ink = QColor(MENU_INK)
            ink.setAlpha(90)
            return ink
        return QColor(MENU_SEL_INK if selected else MENU_INK)

    def _paint_item(self, p: QPainter, row, index: int) -> None:
        r = row["rect"]
        selected = index == self._hover and row["enabled"]
        if selected:
            draw_continuous_rect(p, QRectF(r), MENU_RADIUS, MENU_SEL_BG, None, 0.0)
        ink = self._ink_of(row, selected)
        p.setPen(ink)
        p.drawText(QRectF(MENU_ITEM_TEXT_X, r.y(), r.width(), r.height()),
                   int(Qt.AlignLeft | Qt.AlignVCenter), row["text"])
        if row["checkable"] and row["checked"]:
            self._paint_check(p, r, ink)
        if row["submenu"] is not None:
            self._paint_arrow(p, r, ink)

    def _paint_check(self, p: QPainter, r: QRect, ink: QColor) -> None:
        """勾选标记：位置与大小照原 QMenu 实测（x 9.3 ~ 16）。"""
        cy = r.center().y() + 0.5
        pen = QPen(ink, 1.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        path = QPainterPath(QPointF(MENU_CHECK_X + 1.0, cy + 0.5))
        path.lineTo(QPointF(MENU_CHECK_X + 3.5, cy + 3.0))
        path.lineTo(QPointF(MENU_CHECK_X + 8.0, cy - 4.0))
        p.drawPath(path)

    def _paint_arrow(self, p: QPainter, r: QRect, ink: QColor) -> None:
        """「切换」右侧那个小尖（照原 QMenu 的样子）。"""
        tip_x = r.right() + 1 - MENU_ITEM_PAD_X
        cy = r.center().y() + 0.5
        pen = QPen(ink, 1.5)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        path = QPainterPath(QPointF(tip_x - MENU_ARROW_DX, cy - MENU_ARROW_DY))
        path.lineTo(QPointF(tip_x, cy))
        path.lineTo(QPointF(tip_x - MENU_ARROW_DX, cy + MENU_ARROW_DY))
        p.drawPath(path)

    # ---- 鼠标 / 键盘 ----
    def _row_at(self, pt: QPoint) -> int:
        for i, row in enumerate(self._rows):
            if row["rect"].contains(pt):
                return i
        return -1

    def _hover_tick(self) -> None:
        """十七改：二级占着鼠标时，**替一级自己算 hover**（一级收不到真的 `mouseMoveEvent`）。

        为什么需要：二级一 `show()`，Qt 就把鼠标投给二级（`activePopupWidget()` 换人，实测）⇒
        一级的 `mouseMoveEvent` 再也不来，`_hover` 永远停在旧值 ⇒ 用户实感「悬停没反应」。
        这条 16ms 的表用 `QCursor.pos()` 反算，`_hover` 一变就重绘（没变不重绘）。

        只在「二级可见 && 一级不是活动 popup」时工作：`_sub_owns_mouse()` 一假就**自己停表**，
        所以二级一收、或 Qt 改回真事件投递，都不会再和真的 `mouseMoveEvent` 抢 `_hover`。
        覆盖整段「二级可见」＝ 包括**淡出那 300ms**（那时它仍是活动 popup，实测），
        这正是用户最容易感知到「点了没反应」的一段。
        """
        if not self._sub_owns_mouse():
            self._hover_poll.stop()
            return
        row = self._row_at(self.mapFromGlobal(QCursor.pos()))
        if row != self._hover:
            self._hover = row
            self.update()

    def mouseMoveEvent(self, e):  # noqa: N802 (Qt 命名)
        row = self._row_at(e.position().toPoint())
        if row != self._hover:
            self._hover = row
            self.update()
        if row == self._sub_row:
            self._show_submenu()
        elif self._sub is not None and self._sub.isVisible():
            # 十三改：宽限 0 —— 光标还在一级弹窗里、但已经不在「切换」那一行 → 当场核一次、立刻淡出。
            # 不这么写就要等 `_poll` 那 100ms，而用户口径是「立刻」。
            self._check_submenu()
        super().mouseMoveEvent(e)

    def mousePressEvent(self, e):  # noqa: N802 (Qt 命名)
        if e.button() != Qt.LeftButton:
            # 十四改：**只有左键**才操作菜单项 —— 右键的语义是「重复弹出」（`eventFilter` 里已处理），
            # 落在这里的一律吃掉，免得不小心把某一项点中了。
            e.accept()
            return
        if self._closing:
            e.accept()
            return
        pt = e.position().toPoint()
        if not self._panel_rect().contains(pt):
            # 点到面板之外（十改起窗口 == 面板，面板外就是窗口外）：整套一起淡出关掉
            self.close_all()
            e.accept()
            return
        self._pressed = self._row_at(pt)
        e.accept()

    def mouseReleaseEvent(self, e):  # noqa: N802 (Qt 命名)
        if e.button() != Qt.LeftButton or self._closing:
            e.accept()
            return
        row = self._row_at(e.position().toPoint())
        if row >= 0 and row == self._pressed:
            item = self._rows[row]
            if item["kind"] == "item" and item["enabled"]:
                if item["submenu"] is not None:
                    self._show_submenu()          # 「切换」：点一下把二级弹窗叫出来
                else:
                    self._activate(row)
        self._pressed = -1
        e.accept()

    def keyPressEvent(self, e):  # noqa: N802 (Qt 命名)
        if e.key() == Qt.Key_Escape and not self._closing:
            self.close_animated()
            e.accept()
            return
        super().keyPressEvent(e)

    def _activate(self, index: int) -> None:
        cb = self._rows[index].get("trigger")
        self.close_animated()
        if cb is not None:
            cb()
        if self._owner is not None:              # 二级弹窗里选中某项 → 一级弹窗一起关
            self._owner.close_animated()

    # ---- 二级弹窗（「切换」）----
    def _show_submenu(self) -> None:
        sub = self._sub
        if sub is None:
            return
        if sub.isVisible():
            if sub._closing:                 # 正在淡出：撤销，别让「移回来」落空
                sub.cancel_close()
            self._poll.start()
            self._hover_poll.start()         # 十七改：二级占着鼠标 → 一级 hover 交给 16ms 的表
            return
        size = sub.sizeHint()
        anchor = self._rows[self._sub_row]["rect"]
        avail = self._avail_rect_for_sub()
        y = self.mapToGlobal(QPoint(0, anchor.y())).y()
        y = max(avail.y(), min(y, avail.y() + avail.height() - size.height()))
        frame = self.frameGeometry()
        x = frame.x() + frame.width()            # 紧贴一级弹窗右边框（边框挨边框，不留缝）
        side = "right"
        if x + size.width() > avail.x() + avail.width():
            x = frame.x() - size.width()         # 右边放不下 → 改贴左边，同样紧贴
            side = "left"
        x = max(avail.x(), min(x, avail.x() + avail.width() - size.width()))
        sub.pop_up(QRect(x, y, size.width(), size.height()), side, duration=SUBMENU_FADE_MS)
        self._out_ms = 0
        # 十七改起这张表跟 `_poll` 一起起落：二级一开就替一级算 hover
        # （判据仍在 `_hover_tick()` 里，二级真收掉时它自己会停）
        self._poll.start()
        self._hover_poll.start()

    def _hide_submenu(self, animated: bool = True) -> None:
        self._poll.stop()
        self._hover_poll.stop()              # 十七改：二级要收了 → 一级的 hover 表也一起停
        self._out_ms = 0
        sub = self._sub
        if sub is None or not sub.isVisible():
            return
        if not animated:
            if sub._closing:                     # 它自己正在淡出：别抢，让它播完
                return
            sub.hide_now()
            return
        sub.close_animated()

    def _avail_rect_for_sub(self) -> QRect:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        return screen.availableGeometry()

    def _check_submenu(self, tick: bool = False) -> None:
        """核一次二级弹窗该不该收：鼠标不在「切换」行、也不在二级弹窗上 → 攒够 `SUBMENU_GRACE_MS` 就淡出。

        判据用**面板**矩形（`_sub_hit`），不是窗口 `frameGeometry()` —— 九改前窗口底下还多着 20px
        透明动画余量，鼠标停在那儿看着像「已经离开菜单」，却会把计时一直清零（九改前就是这毛病）。

        `SUBMENU_GRACE_MS` **十三改起是 0** → 「一离开就淡出」。调用点三处：
        ① `_poll` 每 `TICK_MS` 一拍（`tick=True`，只是**兜底** —— 鼠标直接移出屏幕、没有事件过来时那一条）；
        ② 一级弹窗 `mouseMoveEvent` 里光标已不在「切换」那一行；③ `leaveEvent`（一级 / 二级都走它）。
        ②③ 是十三改新增的**事件路径**，让「立刻」是字面意思，不必等那 100ms。
        """
        sub = self._sub
        if sub is None or not sub.isVisible():
            self._poll.stop()
            self._out_ms = 0
            return
        if self._sub_hit(QCursor.pos()):
            self._out_ms = 0
            if sub._closing:                 # 淡出途中又移回来了 → 撤销，不关
                sub.cancel_close()
            return
        if tick:                             # 只有定时器那一路才累加；事件路径是「当场核」
            self._out_ms += self.TICK_MS
        if self._out_ms >= SUBMENU_GRACE_MS:  # 0 时第一拍（乃至事件路径的 0）就成立
            self._out_ms = 0
            self._poll.stop()
            sub.close_animated()

    def _tick(self) -> None:
        """`_poll` 的槽 —— 兜底那一路（宽限 0 时它最坏也只晚 `TICK_MS`）。"""
        self._check_submenu(tick=True)

    def leaveEvent(self, e):  # noqa: N802 (Qt 命名)
        """十三改：光标离开本窗 → **立刻**核一次（宽限 0，不靠 100ms 那一拍）。

        一级弹窗核自己的二级；二级弹窗回头叫一级核（`_owner`）。两边都只信 `_sub_hit()`：
        「移进二级弹窗」或「移回一级弹窗」时它仍为真 → 不会误关；只有真的两边都不在才关。
        """
        if self._owner is not None:
            self._owner._check_submenu()
        else:
            self._check_submenu()
        super().leaveEvent(e)
