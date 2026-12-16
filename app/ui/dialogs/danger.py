# -*- coding: utf-8 -*-
"""GUI danger; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_WHITE)

from ..common import *

class DangerCountdownDialog(QDialog):
    """危险操作（关机 / 重启 / 注销 / 锁屏）的**屏幕正中央**倒计时卡片（200×150）。

    - 与 `ConfirmDialog` / `InputDialog` / `ApiFormDialog` **共用同一张卡片皮肤**（design.md 4.5）；
    - 但它**不是**确认框：**非模态、不抢焦点**，一行两个按钮（左「立刻执行」/ 右「取消」）由它自己
      画出来、自己命中测试 —— 点击只是叫回调，真正执行 / 中止由 `main.py` 注册进来（GUI 不认识 `tools`）；
    - 左边那个按钮是**通用**的「立刻执行」（关机 / 重启 / 注销都用它），不随操作改文案 ——
      用户口径是「立刻执行」，这样它不必跟着排的是哪种危险操作变；
    - **自绘**的原因：入场要求「**整卡**从 50% 长到 100%」，Qt widgets 里子控件与字体都不会跟着缩
      （`setFixedSize` 还会挡住改几何）—— 只能一条 `QPainter` 链把卡片 / 文字 / 两个按钮全画出来，
      `paintEvent` 之外只剩命中测试（见 design.md 4.5 与 docs/02 §8.7）；
    - 窗口 **200×165**：多出来的 15px 全在卡片**下方**，给「自下而上 15px」的弹出位移用
      （起点正好贴窗口下沿）；卡片本体在窗口**顶部**，所以摆位按卡片高的一半算即可；
    - 每次刷新**只改数字**（`set_countdown()`），窗口的重建 / 落位 / 入场动画由
      `MainWindow.show_danger_countdown()` 一处管。
    """

    SIZE = (DLG_CARD_W, DLG_CARD_H)                        # 卡片本体（用户口径 200×150）
    WINDOW_SIZE = (DLG_CARD_W, DLG_CARD_H + DLG_POP_DY)    # 窗口：卡片高 + 弹出位移那 15px

    def __init__(self, parent=None):
        super().__init__(parent)
        # 置顶 + 不进任务栏：倒计时期间用户可能已经切到别的窗口去了
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)   # 不抢焦点：用户照常打自己的字
        self.setModal(False)
        self.setFixedSize(*self.WINDOW_SIZE)
        self.setMouseTracking(True)                      # 按钮 hover 要跟着鼠标走

        # 字体：标题 13px Bold / 秒数 34px Bold / 单位 13px / 按钮 12px（确认那个加粗）
        self._title_font = QFont(self.font())
        self._title_font.setPixelSize(13)
        self._title_font.setBold(True)
        self._num_font = QFont(self.font())
        self._num_font.setPixelSize(34)
        self._num_font.setBold(True)
        self._unit_font = QFont(self.font())
        self._unit_font.setPixelSize(13)
        self._btn_font = QFont(self.font())
        self._btn_font.setPixelSize(12)
        self._btn_font_bold = QFont(self.font())
        self._btn_font_bold.setPixelSize(12)
        self._btn_font_bold.setBold(True)

        self._label = ""
        self._remaining = 0
        self._cancelled = False
        # `_pop` 一个量同时管三样：不透明度 / 缩放 / 自下而上的位移（映射见 `_pop_frame` + `paintEvent`）
        self._pop = 1.0
        self._anim = None
        self._anim_kind = None      # "show" / "hide"：判「淡出还在不在跑」不能只看 `_pop`
        self._hover = None          # "run" / "cancel"
        self._pressed = None
        self._run_cb = None
        self._cancel_cb = None
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(DLG_CANCEL_HOLD_MS)
        self._hold_timer.timeout.connect(self.hide_with_fade)

    # ---- 只读（给测试 / 别的模块看）----
    @property
    def title_text(self) -> str:
        return f"已取消{self._label}" if self._cancelled else f"{self._label}倒计时"

    @property
    def number_text(self) -> str:
        return self.shown_text()

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    @property
    def pop(self) -> float:
        return self._pop

    @property
    def buttons(self):
        """(「立刻关机」, 「取消」) 两个按钮的矩形（卡片坐标系；自绘也要能断言 / 命中）。"""
        return self._button_rects()

    def shown_text(self) -> str:
        """画笔真正画出去的那串字 = 剩余秒数。

        **取消态也保留**（用户 2026-09-18 三改）：红态只是「停止不动」，不是「数字消失」——
        数字停在取消那一刻的读数，让人一眼看见「就是在还剩 23 秒的时候取消的」。
        `set_countdown()` 在取消态直接返回，所以这个数**冻住**了，不会跟着每秒的 tick 走。
        """
        return str(self._remaining)

    def button_at(self, pos):
        """命中测试：返回 "run" / "cancel" / None。"""
        run, cancel = self._button_rects()
        x, y = float(pos.x()), float(pos.y())
        if run.contains(x, y):
            return "run"
        if cancel.contains(x, y):
            return "cancel"
        return None

    def set_countdown(self, label: str, remaining) -> None:
        """刷新文案：标题 =「{操作}倒计时」、数字 = 剩余秒数（**只改真的变了的那个**）。"""
        if self._cancelled:
            return
        label = str(label or "").strip()
        remaining = max(0, int(remaining))
        if (label, remaining) == (self._label, self._remaining):
            return
        self._label, self._remaining = label, remaining
        self.update()

    def set_callbacks(self, run_cb, cancel_cb) -> None:
        """把两个按钮接到 `main.py`（点击 → 立刻执行 / 取消）。"""
        self._run_cb = run_cb
        self._cancel_cb = cancel_cb

    # ---- 取消态：转红 + 藏按钮（**保留读数**）+ 撑 1.5s 再淡出 ----
    def show_cancelled(self) -> None:
        """已取消：整体转红、两个按钮消失、**剩下的秒数留在原地不动**，保持 1.5s 再淡出。

        排版与倒计时态**完全一致**（标题 / 数字 / 「秒」都在原来的位置），只是把下方那行按钮去掉 ——
        所以这里不需要动布局，画的时候跳过按钮行即可（见 `paintEvent`）。
        """
        if self._cancelled or not self.isVisible():
            return
        self._cancelled = True
        self._hover = None
        self._pressed = None
        self.setCursor(Qt.ArrowCursor)
        self.update()
        self._hold_timer.start()

    def reset_cancelled(self) -> None:
        """回到蓝态（新的排程进来时用）：取消 hold 计时、按钮重新出现。"""
        self._hold_timer.stop()
        self._cancelled = False
        self._hover = None
        self._pressed = None
        self.update()

    # ---- 动画：0→1 淡入、1→0 淡出（同一套映射，方向正好相反）----
    @staticmethod
    def _pop_frame(v):
        """`v` 0→1：不透明度、自下而上的位移、缩放三件套。"""
        v = float(v)
        return (v, DLG_POP_DY * (1.0 - v), DLG_MIN_SCALE + (1.0 - DLG_MIN_SCALE) * v)

    def _set_pop(self, v) -> None:
        self._pop = float(v)
        self.update()

    def _run(self, a0, a1, on_done):
        anim = QVariantAnimation(self)
        anim.setStartValue(float(a0))
        anim.setEndValue(float(a1))
        anim.setDuration(DLG_ANIM_MS)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.valueChanged.connect(self._set_pop)
        anim.finished.connect(on_done)
        anim.start()
        return anim

    def start_show_anim(self) -> None:
        """淡入 0.5s：50% → 100% + 透明 → 不透明 + **自下而上 15px**。"""
        self._stop_anim()
        self._pop = 0.0
        self._anim_kind = "show"
        self._anim = self._run(0.0, 1.0, self._on_show_done)

    def hide_with_fade(self) -> None:
        """淡出 0.5s：与淡入**完全相反**（100% → 50%、1 → 0、**向下** 15px），归零后 hide()。"""
        if not self.isVisible():
            self._hold_timer.stop()
            self._set_pop(0.0)
            self.hide()
            return
        self._hold_timer.stop()
        self._stop_anim()
        self._anim_kind = "hide"
        self._anim = self._run(self._pop, 0.0, self._on_hide_done)

    def is_fading_out(self) -> bool:
        return self._anim_kind == "hide"

    def _on_show_done(self) -> None:
        # 先 `_stop_anim()`：这个回调平时由 `finished` 触发（那时它已经跑完，stop 是空操作），
        # 但测试 / 截图工具会**手工**叫它 —— 那时动画还在跑，只把 `_anim` 置空会让它变成
        # 脱缰的孤儿，0.5s 后回头再打一次，把后面手工摆的那一帧盖掉（在 `_PetToast` 上真踩过）。
        self._stop_anim()
        self._set_pop(1.0)

    def _on_hide_done(self) -> None:
        self._stop_anim()
        self._set_pop(0.0)
        self.hide()

    def _stop_anim(self) -> None:
        self._anim_kind = None
        if self._anim is not None:
            self._anim.stop()
            self._anim = None

    # ---- 配色（红态优先）----
    def _border_color(self) -> str:
        return DLG_CARD_BORDER_RED if self._cancelled else DLG_CARD_BORDER

    def _title_color(self) -> str:
        return DLG_TITLE_INK_RED if self._cancelled else DLG_TITLE_INK

    def _number_color(self) -> str:
        # 红态的数字**照样画**（冻在取消那一刻），只是换成红色
        return DLG_NUM_RED if self._cancelled else DLG_NUM_BLUE

    # ---- 布局（自绘：矩形只有一个来源，画与命中测试共用）----
    def _button_rects(self):
        y = float(DLG_CARD_H - DLG_CARD_PAD - DLG_BTN_H)
        x = (DLG_CARD_W - (2 * DLG_BTN_W + DLG_BTN_GAP)) / 2.0
        run = QRectF(x, y, DLG_BTN_W, DLG_BTN_H)
        cancel = QRectF(x + DLG_BTN_W + DLG_BTN_GAP, y, DLG_BTN_W, DLG_BTN_H)
        return run, cancel

    def _num_bottom(self) -> float:
        return float(DLG_CARD_H - DLG_CARD_PAD - DLG_BTN_H) - 12.0

    def _paint_button(self, p, rect: QRectF, text: str, *, primary: bool) -> None:
        key = "run" if primary else "cancel"
        active = self._hover == key or self._pressed == key
        if primary:
            ink = QColor(COLOR_WHITE)
        else:
            ink = QColor(DLG_MUTED)
        draw_continuous_rect(
            p, QRectF(rect), DLG_BTN_RADIUS,
            QColor(DLG_BTN_PRIMARY_HOVER if primary and active else
                   DLG_BTN_PRIMARY if primary else
                   DLG_BTN_GHOST_HOVER if active else COLOR_WHITE),
            None if primary else QColor(DLG_BTN_GHOST_BORDER),
            0.0 if primary else 1.0,
        )
        p.setPen(ink)
        p.setFont(self._btn_font_bold if primary else self._btn_font)
        p.drawText(rect, Qt.AlignCenter, text)

    def paintEvent(self, event):
        # 布局先算完再套绘制链（`translate`/`scale` 会改画笔坐标系，先算后画才对得上）
        w, h = float(DLG_CARD_W), float(DLG_CARD_H)
        title = self.title_text
        number = self.shown_text()
        run_rect, cancel_rect = self._button_rects()
        num_bottom = self._num_bottom()

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setOpacity(self._pop)
        # 缩放原点 = 卡片**下边中点**（卡片像是从下往上长出来），再整体自下而上平移 15px
        cx, base = w / 2.0, h
        dy = DLG_POP_DY * (1.0 - self._pop)
        k = DLG_MIN_SCALE + (1.0 - DLG_MIN_SCALE) * self._pop
        p.translate(cx, base + dy)
        p.scale(k, k)
        p.translate(-cx, -base)

        card = QRectF(0.0, 0.0, w, h)
        draw_continuous_rect(
            p, card, DLG_CARD_RADIUS, COLOR_WHITE, self._border_color(), 1.0,
        )

        p.setPen(QColor(self._title_color()))
        p.setFont(self._title_font)
        tm = QFontMetrics(self._title_font)
        p.drawText(QRectF(0.0, float(DLG_CARD_PAD), w, float(tm.height())),
                   Qt.AlignHCenter | Qt.AlignTop, title)

        if number:
            nm = QFontMetrics(self._num_font)
            um = QFontMetrics(self._unit_font)
            nw = float(nm.horizontalAdvance(number))
            uw = float(um.horizontalAdvance("秒"))
            x0 = (w - (nw + 2.0 + uw)) / 2.0
            p.setPen(QColor(self._number_color()))
            p.setFont(self._num_font)
            p.drawText(QRectF(x0, num_bottom - nm.height(), nw, float(nm.height())),
                       Qt.AlignLeft | Qt.AlignBottom, number)
            p.setPen(QColor(DLG_MUTED))
            p.setFont(self._unit_font)
            p.drawText(QRectF(x0 + nw + 2.0, num_bottom - um.height(), uw, float(um.height())),
                       Qt.AlignLeft | Qt.AlignBottom, "秒")

        if not self._cancelled:
            self._paint_button(p, run_rect, DLG_BTN_RUN_TEXT, primary=True)
            self._paint_button(p, cancel_rect, DLG_BTN_CANCEL_TEXT, primary=False)
        p.end()

    # ---- 鼠标：hover 换手型、按下 / 抬起落在同一个按钮才触发 ----
    def mouseMoveEvent(self, event):
        btn = None if self._cancelled else self.button_at(event.position().toPoint())
        if btn != self._hover:
            self._hover = btn
            self.setCursor(Qt.PointingHandCursor if btn else Qt.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        if self._hover is not None:
            self._hover = None
            self.setCursor(Qt.ArrowCursor)
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self._cancelled:
            self._pressed = self.button_at(event.position().toPoint())
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and not self._cancelled:
            btn = self.button_at(event.position().toPoint())
            pressed, self._pressed = self._pressed, None
            self.update()
            if btn is not None and btn == pressed:
                cb = self._run_cb if btn == "run" else self._cancel_cb
                if callable(cb):
                    cb()
        super().mouseReleaseEvent(event)
