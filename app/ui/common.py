# -*- coding: utf-8 -*-
"""Shared GUI imports / constants / small helpers (verbatim from the old gui.py)."""

from ..logging_setup import get_logger
LOG = get_logger("ui")

from .theme import (COLOR_BLUE, COLOR_BLUE_BORDER, COLOR_BLUE_DARK, COLOR_BLUE_HOVER, COLOR_BLUE_LIGHT, COLOR_BORDER, COLOR_CANCEL_HOVER, COLOR_DANGER, COLOR_DANGER_BG, COLOR_DANGER_BORDER, COLOR_DANGER_DARK, COLOR_DANGER_STRONG, COLOR_INPUT_BG, COLOR_SUCCESS, COLOR_TEXT, COLOR_TEXT_MUTED, COLOR_TEXT_SUBTLE, COLOR_WHITE)

import html
import math
import os
import random
import threading
from pathlib import Path
from PySide6.QtCore import (
    QEasingCurve, QElapsedTimer, QEvent, QPoint, QPointF, QPropertyAnimation, QRect, QRectF,
    QSize, Qt,
    QTimer, QUrl, QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QCursor, QColor, QDesktopServices, QFont, QFontMetrics, QGuiApplication, QIcon, QImage,
    QLinearGradient,
    QPainter, QPainterPath, QPen, QPixmap, QRegion, QTextLayout, QTextOption, QTransform,
)
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGraphicsBlurEffect,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QGraphicsScene,
    QHBoxLayout,
    QLabel,
    QPushButton as _QPushButton,
    QScrollArea,
    QScrollBar,
    QSizePolicy,
    QStyle,
    QVBoxLayout,
    QWidget,
)
from ..squircle import (
    SquircleFrame,
    SquircleLabel,
    SquircleLineEdit,
    SquircleMenu,
    continuous_rect_path,
    draw_continuous_rect,
    paint_continuous_rect,
)
from ..split_reply import display_segments as _split_display_segments
from ..split_reply import segment_avatar as _segment_avatar
from ..config import (DEFAULT_BASE_URL, DEFAULT_MODEL, INPUT_MODES, PET_SIDES, apis_for,
                     current_api_name, default_input_mode, get_current_api, is_role_switchable,
                     pet_default_side, resolve_persona_text, role_keys, save_config, set_current_api)
from ..volume import VolumeSlider, VolumeStepButton
from ..state import State
from .. import providers
from .. import voice_model
from .. import voice_download
from .. import health
from .. import update
from .. import __version__ as APP_VERSION
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # wired into every implementation module globals by app.ui; avoids cycles
    from .widgets.buttons import QPushButton
    from .widgets.navigation import _SmoothScrollBar
    from .widgets.permissions import _CollapsibleGroup, _PermRow, _PermToggleRow
    from .widgets.settings_rows import _SettingRow
del TYPE_CHECKING

def display_segments(cfg, text):
    """一条回复 ⇒ 界面要显示的若干条气泡文案（**唯一入口**，2026-10-08 第十七批 `rev61`）。

    - 2026-12-04 起**固定分段**（开关已删除）：**按句子**分段（句数达阈值；`。` `？` `！` `？！` `……` 处断，以关联词
      开头的那句并进上一句）＋ 口癖切出独立一条，段数上限 3。
    （★2026-10-08 第十八批 `rev62`：原先是「按换行分段」。）

    ★实时显示（`main.py`）与历史重建（`MainWindow._load_chat_history`）**都必须走它** ——
    两边各写一份读法，切页 / 换角色后同一句话就会变样。
    """
    return _split_display_segments(text, split_on=True)

# Qt 的 QWIDGETSIZE_MAX（PySide6 未导出该常量）：setMaximumHeight 用它表示「不限制」
MAX_WIDGET_H = 16777215

# 全项目统一控件别名：QLineEdit / QMenu 直接换成连续曲率实现；QPushButton
# 保留类名（测试 / 业务代码里的 isinstance 与 findChildren 仍按 QPushButton 找），
# 但绘制改走超椭圆底色。
QLineEdit = SquircleLineEdit

QMenu = SquircleMenu

# 危险操作倒计时弹窗（DangerCountdownDialog）：尺寸 / 配色 / 节奏。
# **这张卡片是自绘的**（要整卡缩放，QSS + 子控件做不到 —— 见 design.md 4.5 与 docs/02 §8.7），
# 所以色值提成常量；它们与 ConfirmDialog / InputDialog / ApiFormDialog 的 QSS **逐条对齐**，
# 并有断言盯着「这里的常量 == 那三款 QSS 里的字面值」，防止两边漂移。
DLG_CARD_W, DLG_CARD_H = 200, 150      # 卡片本体（用户口径 200×150）

DLG_CARD_RADIUS = 16                    # 与另外三款弹窗同一条圆角

DLG_CARD_PAD = 14                       # 卡片内边距

DLG_POP_DY = 15                         # 淡入时自下而上平移的像素数 = 窗口比卡片高出来的那一截

DLG_ANIM_MS = 500                       # 淡入 / 淡出时长

DLG_MIN_SCALE = 0.5                     # 淡入起点 = 原本大小的 50%

DLG_CANCEL_HOLD_MS = 1500               # 取消态（红色）保持多久再淡出

DLG_BTN_W, DLG_BTN_H = 80, 30           # 一行两个按钮（卡片只有 200 宽，88×34 那两个放不下）

DLG_BTN_GAP, DLG_BTN_RADIUS = 8, 8

DLG_CARD_BORDER = COLOR_BLUE_LIGHT             # 蓝态边框（= ConfirmDialog 的 QSS 值）

DLG_TITLE_INK = COLOR_BLUE_DARK               # 蓝态标题（= 那三款的标题色）

DLG_NUM_BLUE = COLOR_BLUE                # 蓝态大号秒数（= 主蓝）

DLG_MUTED = COLOR_TEXT_MUTED                   # 「秒」/ 灰字（= 那三款取消按钮的字色）

DLG_CARD_BORDER_RED = COLOR_DANGER_BORDER         # 红态边框（已取消）

DLG_TITLE_INK_RED = COLOR_DANGER_DARK           # 红态标题

DLG_NUM_RED = COLOR_DANGER_STRONG                 # 红态大号字

DLG_BTN_PRIMARY = COLOR_BLUE             # 「立刻执行」= 蓝底白字（= 那三款确认按钮）

DLG_BTN_PRIMARY_HOVER = COLOR_BLUE_HOVER

DLG_BTN_GHOST_BORDER = COLOR_BORDER        # 「取消」= 透明底灰边（= 那三款取消按钮）

DLG_BTN_GHOST_HOVER = COLOR_CANCEL_HOVER

DLG_BTN_RUN_TEXT = "立刻执行"       # 通用文案：关机 / 重启 / 注销…都用它

DLG_BTN_CANCEL_TEXT = "取消"

# ---- 管理 / 设置页卡片：连续曲率半径（2026-11-21）----
# 调整前记录（要恢复原观感时改回这两个数）：
#   卡片外框 = 10px；卡片内行 / 标题内圆角 = 9px。
# 连续曲率（n=4）在相同半径下比普通圆弧「收得更快」，观感偏小 / 偏方；
# 外框与内行各 +2px，让管理（API / 唤醒词 / 预设 / 权限）与设置页更接近
# 改造前 10px 圆角的圆润度，同时仍走连续曲率。
# ★管理 API「当前 API」表单卡 / 信息框原本就是 12px，本次保持 12px，不在 10/9→12/11 范围内。
PAGE_CARD_RADIUS = 12

PAGE_CARD_INNER_RADIUS = 11

BASE = Path(__file__).resolve().parents[2]

ASSETS = BASE / "assets"

ICONS = ASSETS / "icon"        # 图标贴图（下拉箭头 / 垃圾桶 / 铅笔 / 窗口按钮…）

AVATARS = ASSETS / "avatar"    # 角色头像

# 图标路径
_ARROW_GRAY = (ICONS / "arrow_down_gray.png").as_posix()

_TRASH_RED = (ICONS / "trash_red.png").as_posix()

_PENCIL = (ICONS / "icon_pencil.png").as_posix()

_SWITCH = (ICONS / "icon_switch.png").as_posix()

_MINIMIZE = (ICONS / "icon_minimize.png").as_posix()

_CLOSE = (ICONS / "icon_close.png").as_posix()

_DEFAULT_AVATAR = (AVATARS / "default_avatar.png").as_posix()

STATUS_TEXT = {
    State.IDLE: "待机",
    State.LISTENING: "聆听中…",
    State.THINKING: "思考中…",
    State.SPEAKING: "说话中…",
    State.WORKING: "执行操作中…",
}

def mask_key(key: str) -> str:
    """脱敏 API key：DeepSeek 官方格式 sk-前五位*****末尾四位。"""
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 9:
        return key
    prefix = ""
    body = key
    if key.lower().startswith("sk-"):
        prefix = key[:3]
        body = key[3:]
    if len(body) <= 9:
        return key
    return f"{prefix}{body[:5]}*****{body[-4:]}"

# 随机头像池：角色 → 文件名前缀（`assets/avatar/<前缀>*` 里的图片全进池）。
# ★往文件夹里加头像（前缀 + 任意名字）即自动进池，**不用改代码**。
AVATAR_POOL_PREFIX = {"alice": "avatar_aris_"}

_AVATAR_EXTS = (".png", ".jpg", ".jpeg")

# 本会话固定的选图：角色 → 文件名（空串 = 该角色没有池 → 回退默认灰色头像）
_avatar_picks: dict[str, str] = {}

def _avatar_pool(role_key: str) -> list[str]:
    """角色的随机头像池：`assets/avatar/` 下 `<前缀>*` 里的图片，按文件名排序；没有池就给 []。"""
    prefix = AVATAR_POOL_PREFIX.get(role_key)
    if not prefix:
        return []
    return sorted(p.name for p in AVATARS.glob(f"{prefix}*")
                  if p.is_file() and p.suffix.lower() in _AVATAR_EXTS)

def _avatar_pick(role_key: str) -> str:
    """本会话固定的随机头像**文件名**（每次启动随机一次，会话内固定）；没有池就给空串。"""
    if role_key not in _avatar_picks:
        pool = _avatar_pool(role_key)
        _avatar_picks[role_key] = random.choice(pool) if pool else ""
    return _avatar_picks[role_key]

def _circular_crop(pixmap: QPixmap, size: int) -> QPixmap:
    """中心裁剪：缩放到短边=size（保持比例），裁正中央 size×size，再裁成圆形。"""
    if pixmap.isNull() or size <= 0:
        return pixmap
    w, h = pixmap.width(), pixmap.height()
    scale = max(size / w, size / h)  # 短边对齐 size（横图=高度对齐、竖图=宽度对齐）
    sw = max(size, int(w * scale))
    sh = max(size, int(h * scale))
    scaled = pixmap.scaled(sw, sh, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    x = (sw - size) // 2
    y = (sh - size) // 2
    cropped = scaled.copy(x, y, size, size)
    # 圆形遮罩
    result = QPixmap(size, size)
    result.fill(Qt.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addEllipse(0, 0, size, size)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, cropped)
    painter.end()
    return result

def _load_avatar(role_key: str, size: int | None = None) -> QPixmap:
    """加载角色头像。有随机池的角色（爱丽丝）随机选一张，其余用 `avatar/{key}.png`，
    都没有则默认灰色头像。size 非空时中心裁剪成 size×size 圆形。"""
    pick = _avatar_pick(role_key)
    p = AVATARS / (pick or f"{role_key}.png")
    pm = QPixmap(str(p)) if p.is_file() else QPixmap(_DEFAULT_AVATAR)
    if size and not pm.isNull():
        return _circular_crop(pm, size)
    return pm

# ========== 嵌入面板 ==========

def _animate_from_bottom(widget):
    """弹窗出现时：从目标位置向下 10px 处，自下而上移动 10px 到目标位置（200ms）。"""
    def apply():
        target = widget.pos()
        widget.move(target.x(), target.y() + 10)
        anim = QPropertyAnimation(widget, b"pos", widget)
        anim.setDuration(200)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.setStartValue(QPoint(target.x(), target.y() + 10))
        anim.setEndValue(target)
        anim.start()
        widget._popup_anim = anim  # 保持引用防被 GC
    QTimer.singleShot(0, apply)

def _animate_message(label, text, color):
    """消息提示动画：上移 5px + 透明度 0.5→1 出现，3s 后下移 5px + 淡出消失。"""
    label.setStyleSheet(f"color:{color}; font-weight:500;")
    # 先停掉旧动画与定时器，避免旧 effect 动画仍在运行时被移除（导致 QPainter 警告）
    if getattr(label, "_msg_timer", None) is not None:
        label._msg_timer.stop()
    for a in list(getattr(label, "_msg_anims", [])):
        try:
            a.stop()
        except Exception:  # noqa: BLE001
            LOG.debug("停止消息动画异常已忽略", exc_info=True)
    label._msg_anims = []
    label.setGraphicsEffect(None)
    label.setText(text)
    label.adjustSize()
    target = label.pos()
    effect = QGraphicsOpacityEffect(label)
    effect.setOpacity(0.5)
    label.setGraphicsEffect(effect)
    label.move(target.x(), target.y() + 5)
    in_pos = QPropertyAnimation(label, b"pos", label)
    in_pos.setDuration(200)
    in_pos.setStartValue(QPoint(target.x(), target.y() + 5))
    in_pos.setEndValue(target)
    in_op = QPropertyAnimation(effect, b"opacity", label)
    in_op.setDuration(200)
    in_op.setStartValue(0.5)
    in_op.setEndValue(1.0)
    in_pos.start()
    in_op.start()
    label._msg_anims = [in_pos, in_op]

    def fade_out():
        out_pos = QPropertyAnimation(label, b"pos", label)
        out_pos.setDuration(200)
        out_pos.setStartValue(target)
        out_pos.setEndValue(QPoint(target.x(), target.y() + 5))
        out_op = QPropertyAnimation(effect, b"opacity", label)
        out_op.setDuration(200)
        out_op.setStartValue(1.0)
        out_op.setEndValue(0.0)

        def clear():
            label.clear()
            label.setGraphicsEffect(None)
        out_op.finished.connect(clear)
        out_pos.start()
        out_op.start()
        label._msg_anims = [out_pos, out_op]

    label._msg_timer = QTimer(label)
    label._msg_timer.setSingleShot(True)
    label._msg_timer.timeout.connect(fade_out)
    label._msg_timer.start(3000)

# ---- 管理/设置面板的公共结构（标题 → 说明 → 滚动区 → 底部 → 消息行）----

_CHEVRON_CACHE = {}

def _chevron_pixmap(collapsed: bool) -> QPixmap:
    """分组标题的展开指示箭头：复用下拉框箭头图，收起态旋转 −90° 指向右。

    缓存两份（收起 / 展开），避免每次 rebuild 都重新做变换。
    """
    key = bool(collapsed)
    if key not in _CHEVRON_CACHE:
        pm = QPixmap(_ARROW_GRAY)
        if not pm.isNull():
            if collapsed:
                pm = pm.transformed(QTransform().rotate(-90))
            pm = pm.scaled(14, 14, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        _CHEVRON_CACHE[key] = pm
    return _CHEVRON_CACHE[key]

def _panel_scroll(parent_lay):
    """给面板挂一个滚动区，返回 (scroll, body, body_lay)。

    **垂直滚动条恒常驻位**（`ScrollBarAlwaysOn`，2026-09-18）：滚动条出现 / 消失会让
    `widgetResizable=True` 的视口在 8px 之间跳变，body 跟着变宽变窄 → 带边框的卡片
    「可操作目录/文件夹」等的右边框一进一出（用户报的 bug）。策略固定之后视口宽度恒定，
    body 的右内边距 8px 就是「卡片右边框 → 滑块」的固定呼吸位。
    代价是短页面右侧也留着 8px 空道 —— 滑块本身由 `_SmoothScrollBar.paintEvent`
    在没有滚动量时**不画**，所以只是一条空道，不会出现一根常驻灰柱。
    """
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
    scroll.setStyleSheet("QScrollArea { background:transparent; border:none; }")
    scroll.setVerticalScrollBar(_SmoothScrollBar())
    body = QWidget()
    body.setStyleSheet("background:transparent;")
    body_lay = QVBoxLayout(body)
    body_lay.setContentsMargins(0, 0, 8, 0)
    body_lay.setSpacing(8)
    scroll.setWidget(body)
    parent_lay.addWidget(scroll, 1)
    return scroll, body, body_lay

# 设置页 / 管理面板底部「消息行区」的高度：= 滚动条到窗口最右侧的间距（24px）。
# 此前底部是 20(面板底边距)+14(间距)+16(消息行) = 50px，白空一整块把内容挡住；
# 现改为 4 + 16 + 4 = 24px —— 与右侧留白完全一致，底部不再多出一块。
MSG_ROW_H = 16      # 消息行单行高度（钉住，保证底部区高度确定）

TAIL_GAP = 4        # 滚动区与消息行之间的间距

TAIL_BOTTOM = 4     # 面板底边距（消息行下方）

TAIL_H = MSG_ROW_H + TAIL_GAP + TAIL_BOTTOM     # 24px

# 聊天区仅保留的两条**启动状态**灰字（2026-12-04 用户口径）。
# 其余由开关 / 错误 / 指令反馈产生的系统灰字全部下线；桌宠贴图上方的状态提示不走这里。
STARTUP_STATUS_TEXTS = ("语音识别已就绪", "语音模型已就绪")

def _panel_bottom(parent_lay):
    """底部「滚动区 + 消息行」区：返回 `(scroll, body, body_lay, msg_label)`。

    **单独起一层 `spacing=TAIL_GAP(4px)` 的子布局**：直接挂在面板 layout 上会带上它的
    14px 行距，底部就压不到 24px（面板 layout 的 14px 行距是给「标题 → 说明 → 滚动区」
    用的）。底部整块 = TAIL_GAP(4) + 消息行 16 + TAIL_BOTTOM(4) = **24px**，与「滚动条
    到窗口最右侧的间距」相等 —— 此前是 50px，白空一整块把内容挡住。
    消息行钉住单行高 16px（否则字体度量差 1px 就对不上 24），多行提示会自己撑高。
    """
    tail = QVBoxLayout()
    tail.setContentsMargins(0, 0, 0, 0)
    tail.setSpacing(TAIL_GAP)
    scroll, body, body_lay = _panel_scroll(tail)
    msg_label = QLabel("")
    msg_label.setWordWrap(True)
    msg_label.setMinimumHeight(MSG_ROW_H)
    tail.addWidget(msg_label)
    parent_lay.addLayout(tail, 1)
    return scroll, body, body_lay, msg_label

def _scroll_to_top(widget):
    """把面板的滚动区复位到顶端（重新进入该页面时调用）。

    QScrollArea 在内容高度不变时会**保留原滚动值**，所以「在权限管理里下拉 →
    切到别的页 → 再切回来」仍停在半截位置。设置页一律以顶端为默认视图。
    """
    scroll = getattr(widget, "_scroll", None)
    if isinstance(scroll, QScrollArea):
        bar = scroll.verticalScrollBar()
        bar.setValue(bar.minimum())

# 「计算机」（此电脑）是 Windows 的**虚拟文件夹**，没有盘符路径。Qt 认的是 `clsid:` 方案的
# URL，而且它内部调的是 SHGetKnownFolderIDList() —— 只认 **KNOWNFOLDERID**。
# ⚠️ 网上流传的 `::{20D04FE0-3AEA-1069-A2D8-08002B30309D}`（"我的电脑"经典 CLSID）**不是**
# KNOWNFOLDERID：实测该函数返回 0x80070002，Qt 只打一行 warning，**对话框静默退回当前目录**
# （看不出报错，只是开在了错的地方）。正确值是 FOLDERID_ComputerFolder。
# 也不能写成 setDirectory("::{CLSID}") —— setDirectory 走本地路径分支，同样落进当前目录。
COMPUTER_FOLDER_ID = "0AC0837C-BBF8-452A-850D-79D08E667CA7"   # FOLDERID_ComputerFolder

def _dialog_start_url() -> QUrl:
    """文件 / 文件夹选择对话框的默认起始位置：「计算机」。

    只能通过 `QFileDialog.setDirectoryUrl` 传（`setDirectory` 会把它当本地路径）。
    非 Windows 返回空 URL，交给系统默认行为。
    """
    return QUrl(f"clsid:{COMPUTER_FOLDER_ID}") if os.name == "nt" else QUrl()

def _panel_title(parent_lay, text, desc=None):
    """面板标题 16px Bold #0C447C + 可选说明 12px #64748B。"""
    title = QLabel(text)
    title.setStyleSheet(('font-size:16px; font-weight:bold; color:' + COLOR_BLUE_DARK + '; background:transparent;'))
    parent_lay.addWidget(title)
    if desc:
        lbl = QLabel(desc)
        lbl.setWordWrap(True)
        lbl.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; font-size:12px; background:transparent;'))
        parent_lay.addWidget(lbl)

def _group_header(body_lay, name, hint=None, add_text=None, on_add=None):
    """分组小标题（+ 可选蓝色镂空添加按钮）+ 说明行。"""
    head = QHBoxLayout()
    lbl = QLabel(name)
    lbl.setStyleSheet(('font-weight:bold; color:' + COLOR_TEXT + '; background:transparent;'))
    head.addWidget(lbl)
    head.addStretch(1)
    if add_text:
        btn = QPushButton(add_text)
        btn.setObjectName("outlineBtn")
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(lambda _=False: on_add())
        head.addWidget(btn)
    body_lay.addLayout(head)
    if hint:
        tip = QLabel(hint)
        tip.setWordWrap(True)
        tip.setStyleSheet(('color:' + COLOR_TEXT_MUTED + '; font-size:12px; background:transparent;'))
        body_lay.addWidget(tip)
    # 返回标题 QLabel：小标题本身也是页内锚点（记忆管理页按它算滑动的落点），
    # 其余调用方不看返回值，多返回一个对象不改变任何既有行为。
    return lbl

def _hint_tip(body_lay, text):
    """滚动区内的空列表提示行（也用作带边框卡片内的空态，故左内边距与行文本对齐）。

    **必须 `setWordWrap(True)`**：滚动区是 `widgetResizable=True` 且**关掉了水平滚动条**，
    不换行的长提示会把内容区的最小宽度顶到视口之外 —— 整个分组（含右侧行内按钮 /
    开关）会一起被裁掉右边一截（实测：一句 60 字的说明把行宽顶到 871 > 视口 860）。
    """
    tip = QLabel(text)
    tip.setWordWrap(True)
    tip.setStyleSheet(
        ('color:' + COLOR_TEXT_MUTED + '; font-size:12px; padding:8px 10px 10px 10px; background:transparent;')
    )
    body_lay.addWidget(tip)

def _clear_body(body_lay):
    """清空滚动区内容：先 setParent(None) 立即脱离层级，再 deleteLater。

    分组标题行是子布局（QHBoxLayout），也要把里面的控件一并销毁，
    否则每次 rebuild 都会泄漏一组标题/按钮。

    **重建前先把「落在待拆控件里的焦点」收掉**（关键）：行内按钮 / 分组添加按钮都是
    `QPushButton`，点一下就会拿到焦点；rebuild 会把它连同内容一起销毁，Qt 随即把焦点
    转交给别的控件，而 `QScrollArea` 会 `ensureWidgetVisible` 去追这个新焦点 ——
    表现就是「删一行 / 改个名，画面自己滚到别处」（实测：滚到 559 后删一行 → 直接跳到底部）。
    在这里统一收掉，所有走 `_clear_body` 的面板（权限 / API / 唤醒词）一次性修好。
    """
    fw = None
    host = body_lay.parentWidget()
    if host is not None:
        win = host.window()
        fw = win.focusWidget() if win is not None else None
    if fw is not None and host is not None and (fw is host or host.isAncestorOf(fw)):
        fw.clearFocus()
    while body_lay.count():
        item = body_lay.takeAt(0)
        w = item.widget()
        if w is None:
            sub = item.layout()
            if sub is not None:
                while sub.count():
                    child = sub.takeAt(0)
                    cw = child.widget()
                    if cw is not None:
                        cw.setParent(None)
                        cw.deleteLater()
                sub.deleteLater()
            continue
        if isinstance(w, (_PermRow, _PermToggleRow, _SettingRow, _CollapsibleGroup)):
            # 停掉 hover 渐变动画与高度动画，避免销毁后回调仍在跑
            anim = getattr(w, "_hover_anim", None)
            if anim is not None:
                try:
                    anim.stop()
                    anim.valueChanged.disconnect()
                except (AttributeError, TypeError, RuntimeError):
                    pass
            for name in ("_head_anim", "_h_anim_timer", "_add_anim"):
                obj = getattr(w, name, None)
                if obj is not None:
                    try:
                        obj.stop()
                    except (AttributeError, RuntimeError):
                        pass
        w.setParent(None)
        w.deleteLater()

# 四款「卡片弹窗」（ConfirmDialog / ChoiceDialog / InputDialog / ApiFormDialog）**共用同一张皮肤**：
# 卡片底 + 圆角边框 + 两颗按钮的常态 / hover 色逐字相同。原先四个类各抄一份（改一处就漂移，
# `tests/smoke_api.py` 有「三个弹窗共用同一张卡片皮肤」的断言盯着），这里拆成四块、按各弹窗
# **原来的拼接顺序**取用 —— 拼出来的样式表与重构前逐字一致。
_CARD_FRAME_QSS = (
    ('QFrame#confirmCard { background:' + COLOR_WHITE + '; border:1px solid ' + COLOR_BLUE_LIGHT + '; border-radius:16px; }')
)

_CARD_EDIT_QSS = (
    ('QLineEdit { background:' + COLOR_INPUT_BG + '; border:1px solid ' + COLOR_BLUE_BORDER + '; border-radius:15px; padding:6px 12px; color:' + COLOR_TEXT + '; }')
)

_CARD_BTN_QSS = (
    ('QPushButton#cancelBtn { background:transparent; color:' + COLOR_TEXT_MUTED + '; border:1px solid ' + COLOR_BORDER + '; border-radius:8px; }QPushButton#cancelBtn:hover { background:' + COLOR_CANCEL_HOVER + '; }QPushButton#confirmBtn { background:' + COLOR_BLUE + '; color:white; border:none; border-radius:8px; font-weight:bold; }QPushButton#confirmBtn:hover { background:' + COLOR_BLUE_HOVER + '; }')
)

_CARD_DANGER_QSS = (
    ('QPushButton#dangerBtn { background:transparent; color:' + COLOR_DANGER + '; border:1px solid ' + COLOR_DANGER + '; border-radius:8px; }QPushButton#dangerBtn:hover { background:' + COLOR_DANGER_BG + '; }')
)

# 「查看」预设弹窗里的内容框（2026-09-30）：输入框那套「`#F6FAFF` 底 + `#7DD3FC` 描边」
# 用在**多行**文本框上的样子。★圆角取 **12px**（design.md 4.2 卡片那一档）而不是输入框的
# 15px 胶囊 —— 15px 圆角套在几百像素高的大框上，两端会鼓出来。
_PRESET_BOX_QSS = (
    ('QFrame#presetFieldBox { background:' + COLOR_INPUT_BG + '; border:1px solid ' + COLOR_BLUE_BORDER + '; border-radius:12px; }QFrame#presetFieldBox QLabel { background:transparent; }')
)

# ========== P2 体验三件套：首次引导 / 一键自检 / 检查更新（2026-10-02）==========
#
# ★三张卡片都继承 `_CardDialog`，走 design.md 4.5 那条共用皮肤
#   （圆角 16px / 标题 15px Bold #0C447C / 正文 13px #334155 / 底部按钮右对齐 88×34）。
# ★★**判据一个字都不在这里** —— 全在 `app/health.py`（三处 UI 用同一份结论，
#   各写各的迟早漂移成「自检说没问题、提示区说没配 key」）。这里只负责**呈现**。
# ★`level` 三档的配色**只用 design.md §1 已有的三个语义色**（不新增颜色）：
#     ok   → 成功绿 #1E8E3E
#     warn → 主蓝  #378ADD   （「你可能是故意的」，是信息不是错误）
#     fail → 错误红 #C0392B
_HL_COLORS = {"ok": COLOR_SUCCESS, "warn": COLOR_BLUE, "fail": COLOR_DANGER}

def _status_dot(level: str) -> QLabel:
    """状态小圆点（8px）。★颜色表在上面 —— 想加第四档之前先往 design.md 里加色。"""
    dot = QLabel()
    dot.setFixedSize(8, 8)
    dot.setStyleSheet(
        "background:%s; border-radius:4px;" % _HL_COLORS.get(level, COLOR_TEXT_MUTED)
    )
    return dot

def _blend_hex(c1: str, c2: str, t: float) -> str:
    """两色按 `t` 插值（0 → `c1`，1 → `c2`）成 `#RRGGBB`。

    ★自检卡那条「灰 → 定案色」的逐条点亮用的就是它（`_CheckRow.set_reveal`）；`t` 会先夹到
      [0,1]，调用方不必自己防越界。
    """
    t = 0.0 if t < 0 else (1.0 if t > 1 else float(t))
    a, b = QColor(c1), QColor(c2)
    return "#%02X%02X%02X" % (
        round(a.red() + (b.red() - a.red()) * t),
        round(a.green() + (b.green() - a.green()) * t),
        round(a.blue() + (b.blue() - a.blue()) * t),
    )

def _wrap_ignored(lbl: QLabel) -> QLabel:
    """把一个多行 `QLabel` 设成「换行 + 横向策略 `Ignored`」（**不顶宽容器**）。

    ★不换行的长文本会把滚动区的 body 最小宽度顶到视口之外，右边一截被裁掉
      （`_SettingRow` / `presetFieldBox` 都踩过）；★改策略时**基于现有 policy 改** ——
      `setWordWrap` 带上的 `heightForWidth` 标志不能丢，别 `setSizePolicy(新对象)`。
    """
    lbl.setWordWrap(True)
    pol = lbl.sizePolicy()
    pol.setHorizontalPolicy(QSizePolicy.Ignored)
    lbl.setSizePolicy(pol)
    return lbl

# 引导卡里那两件事各「去哪设置」——`health.Check.key` → (落点页, 顺带要展开的分组名)。
# ★这张表落在 gui 里、**不进 `health.py`**：页索引（`MainWindow.PAGE_*`）与分组 key
#   （`PermPanel._collapsible_group(key)`）都是**界面约定**，诊断内核只管判据（§32.1）。
_FIRST_RUN_TARGETS = {
    "api": (health.PAGE_API, None),
    "whitelist": (health.PAGE_PERMISSIONS, "dirs"),
}

# 自检卡里**失败项**那颗「跳转」的去向（2026-10-06 第十四批 `rev57`）——
# `health.Check.key` → (落点页, 顺带要展开的分组名)，与上面的 `_FIRST_RUN_TARGETS` 并列同源：
#   api       ⇒ 管理 API 页
#   whitelist ⇒ 权限管理页 + 展开「可操作目录/文件夹」（与引导卡那条**同一个落点**）
#   tts       ⇒ 通用设置（「语音模型」那一组）
# ★表里**没有的 key 一律不挂按钮**：当前只有 `asr`（麦克风初始化失败）—— 它没有对应的设置开关，
#   「跳到一个没有相关控件的页面」比不给按钮更误导。★`health.Check` **不加** `page` 字段：
#   页索引是界面约定，诊断内核只管判据（docs/02 §32.1 / §35.1）。
_CHECK_TARGETS = {
    "api": (health.PAGE_API, None),
    "whitelist": (health.PAGE_PERMISSIONS, "dirs"),
    "tts": (health.PAGE_GENERAL, None),
}

# ---- 顶部导航 / 两段式切换件的「液态」滑块（2026-11-21）----

LIQUID_LAG = 0.18       # 后缘比前缘晚多少比例的时间出发（越大拉得越长）

def _clamp01(t: float) -> float:
    return 0.0 if t < 0.0 else (1.0 if t > 1.0 else float(t))

def _smoothstep01(t: float) -> float:
    t = _clamp01(t)
    return t * t * (3.0 - 2.0 * t)

def _liquid_rect(src: QRectF, dst: QRectF, t: float, *, lag: float = LIQUID_LAG) -> QRectF:
    """滑块从 `src` 移到 `dst` 的中间帧：**前缘先走、后缘后跟**。

    ⇒ 移动途中横向拉长，`t=1` 时回到原宽并精确落在 `dst`。两端都走 smoothstep，
    调用方不用再叠一层缓动。只处理水平伸缩；纵向按 `t` 线性插值。
    """
    t = _clamp01(t)
    lag = min(0.8, max(0.0, float(lag)))
    span = 1.0 - lag
    lead = _smoothstep01(min(1.0, t / span)) if span > 0 else t
    trail = _smoothstep01(max(0.0, (t - lag) / span)) if span > 0 else t
    moving_right = dst.center().x() >= src.center().x()
    if moving_right:
        x0 = src.left() + (dst.left() - src.left()) * trail
        x1 = src.right() + (dst.right() - src.right()) * lead
    else:
        x0 = src.left() + (dst.left() - src.left()) * lead
        x1 = src.right() + (dst.right() - src.right()) * trail
    y0 = src.top() + (dst.top() - src.top()) * t
    h = src.height() + (dst.height() - src.height()) * t
    return QRectF(x0, y0, x1 - x0, h)

def _bounce_offset(p: float, px: float, direction: int = 1) -> float:
    """弹动偏移：0 → 沿目标方向多走 `px` → 0（正弦半波，两端都精确归零）。"""
    p = _clamp01(p)
    if p <= 0.0 or p >= 1.0:
        return 0.0
    return math.sin(math.pi * p) * float(px) * (1 if direction >= 0 else -1)

# ========== 设定卡（管理区第 3 页，2026-09-30）==========
#
# 页面口径（用户 2026-09-30 口述整理）：
# - 左栏管理导航新增「设定卡」，**排在最后**（管理 API → 管理唤醒词 → 设定卡）。
# - 右栏内容 = **只有「预设」一个区块**（五个展示项不铺在页面上，点「查看」才看）。
#   将来会加「自定义」区块，**接在预设下面**；★被选中的那张预设卡**不挪位置**
#   （不能因为"当前项要排前面"而重排 —— 顺序恒等于配置里的列表顺序）。
# - 预设卡：最左单选框 / 中间预设命名 / 最右蓝底白字「查看」。
#   ★★**整张卡点得动 = 切到这张预设**（2026-09-30 晚用户口径：「点整张卡或圆点都可以切换，
#     但点击右侧的按钮不会切换」）—— 卡片仍是**不可编辑、不可删除**的（编辑随"自定义"一起做）。
#     ★页面标题右上角那颗圆点只是"当前选中"的显示，点击由卡片统一处理（圆点不吃鼠标）。
# - 「查看」弹窗 540×460（2026-09-30 二次改版：高度再 −20）：五个展示项各用一个文本框框住；
#   内容较长 ⇒ 可下拉（右侧留滚动条位、下侧留位放「关闭」按钮）。
#   ★★**唯一的关法就是那颗「关闭」**（用户 2026-09-30 拍板）：「点弹窗外关闭」那三层机制
#     **做过、已整块删除**，`PresetViewDialog` 上不再有 `eventFilter` / `paintEvent` / `OUTER`
#     之类的东西 —— **别再加回来**（为什么那三层不成立见 docs/02 §25.6 / §25.14）。
# - **跟随当前角色**（与「管理唤醒词」同一套做法）：切到艾莲就显示艾莲的预设。
# - 「回复语言」指的是**合成语音**说的语言（聊天界面恒为中文），当前固定日语、**只读**：
#   编辑能力随自定义功能一起做（用户口径）。

# ★2026-09-30 晚：卡片自带**人设全文**（`presets[*].persona`），`persona/*.md` 退化成
#   「首次播种用的素材」—— 详见 docs/02 §25.17。取值一律走 `config.resolve_persona_text`，
#   **不许在 gui 里拼路径、也不许自己读文件**（那正是"看着是 A、实际用的是 B"的来源）。

# 「查看」弹窗里的五个展示项。前四项从人设全文按 `## 小节` 取；第五项（回复语言）
# **不在人设文件里** —— 它是合成语音的语言，唯一真值在 `tts.DEFAULT_TEXT_LANGUAGE`，见下。
_PRESET_FIELDS = (
    ("background", "角色背景设定", "设定"),
    ("style", "说话风格", "说话风格"),
    ("verbal_tics", "口癖", "口癖"),
    ("address", "称呼", "称呼"),
)

# 人设文件里没有这一条时的显示占位（**照实留空，不替角色编内容**）
PRESET_EMPTY = "（未设置）"

def _clean_preset_text(lines) -> str:
    """把人设文件里的一个小节转成适合放进文本框的纯文本。

    只做两件**无损的显示层**处理：行首 `- ` → `• `（**统一顶格**）、去掉 `**` 与反引号。
    ★不改写任何字句：这一页展示的就是「当前真正在用的设定」，措辞必须原样保留。
    ★★**子级缩进一律拍平**（2026-09-30 二次改版，用户口径「口癖里有几条的 · 和其他没对齐」）：
      人设文件用 `  - ` 表示子项，但正文字体是**比例字体**，两个半角空格的缩进既不像"缩进"
      也不像"没缩进"，看起来就是几个 `•` 没对齐。层级信息由人设的措辞承担
      （「在以下两类场合」），显示层只保证**所有 `•` 落在同一条竖线上**。
    """
    out = []
    for raw in lines:
        stripped = raw.strip()
        # 条目行：丢掉原有缩进，统一顶格；非条目行（如缩进的对齐示例）原样保留
        line = "• " + stripped[2:] if stripped.startswith("- ") else raw.rstrip()
        out.append(line.replace("**", "").replace("`", ""))
    return "\n".join(out).strip("\n")

def persona_sections_from_text(text) -> dict:
    """把**人设全文**按 `## 小节` 拆出 `_PRESET_FIELDS` 里的四项（缺的给空串）。

    ★2026-09-30 晚：「设定卡」可切换 + 卡片自带人设全文 ⇒ 本函数从"读文件"改成"吃文本"，
      **调用方拿到的就是 `presets[*].persona` 那份全文本身**（取值走 `config.resolve_persona_text`）。
      好处是「页面上显示的」与「实际喂给模型的」**是同一串字符**，不可能各说各话；
      也不再需要在 `gui` 里拼路径（那只会在人设载体变化时静默失效）。

    - **只认 `##` 标题**：`# 爱丽丝（《蔚蓝档案》）` 是文件大标题不是小节（遇到它即结束当前小节）。
    - 空文本 → 四项全空串（**不抛异常**：人设是可被用户替换的素材）。
    - ★艾莲那份**故意缺「口癖 / 称呼」**（她的人设里本来就没这两条）⇒ 解析层照实返回空串，
      占位由调用方补 —— **别在这儿替角色编一段**，那会让"页面上显示的"与"实际喂给模型的"不一致。
    """
    out = {key: "" for key, _title, _head in _PRESET_FIELDS}
    heads = {head: key for key, _title, head in _PRESET_FIELDS}
    cur, buf = None, []
    for line in str(text or "").splitlines():
        if line.startswith("#"):
            if cur is not None:
                out[cur] = _clean_preset_text(buf)
            cur, buf = heads.get(line.lstrip("#").strip()), []
            continue
        if cur is not None:
            buf.append(line)
    if cur is not None:
        out[cur] = _clean_preset_text(buf)
    return out

def preset_language_name() -> str:
    """「回复语言」的显示名。★唯一真值 = `tts.DEFAULT_TEXT_LANGUAGE`（不在本文件里另写一份）。

    ★局部 import：`tts` 会拉起 `sounddevice` / `numpy`，gui 模块顶层不该为了一个显示名去背它
      （本文件其它用到 tts 的地方也都是函数内 import）。
    """
    from .tts import DEFAULT_TEXT_LANGUAGE, TEXT_LANGUAGE_NAMES

    return TEXT_LANGUAGE_NAMES.get(DEFAULT_TEXT_LANGUAGE, DEFAULT_TEXT_LANGUAGE)

# ========== 权限管理面板 ==========

# 操作类型 → 中文名（权限面板显示用）
_ACTION_NAMES = {
    "query_info": "查询信息（时间 / 日期 / IP / 位置）",
    "list_dir": "查看目录内容",
    "open_path": "打开文件 / 文件夹",
    "open_url": "打开收藏的网址",
    "open_app": "打开软件",
    "search": "浏览器搜索",
    "run_command": "系统操作（关机 / 重启 / 注销 / 锁屏）",
}

def _elide_middle(text: str, limit: int = 44) -> str:
    """中间省略过长文本（长路径在窄行里会顶掉按钮）。"""
    if len(text) <= limit:
        return text
    head = (limit - 3) // 2
    tail = limit - 3 - head
    return f"{text[:head]}...{text[-tail:]}"

# ========== 通用设置面板 ==========

def _setting_outline_button(text):
    """设置行右侧的**蓝色镂空按钮**（`#outlineBtn`，高 28px）。

    `outlineBtn` 在本项目一向是**分面板各写一份** QSS 的（见 `_SettingActionRow` 的注释）；
    但设置页这几行属于**同一页同一个视觉规格**，所以从 2026-09-22 起收敛到这一个工厂函数里
    —— 多了 `:disabled` 态（灰字 `#94A3B8` + 灰边 `#CBD5E1`），给「下载 / 卸载」用。
    """
    btn = QPushButton(text)
    btn.setObjectName("outlineBtn")
    btn.setCursor(Qt.PointingHandCursor)
    btn.setFixedHeight(28)
    btn.setStyleSheet(
        ('QPushButton#outlineBtn{background:transparent; color:' + COLOR_BLUE + '; border:none; border-radius:8px; padding:4px 12px; font-size:12px;}QPushButton#outlineBtn:disabled{color:' + COLOR_TEXT_SUBTLE + '; background:transparent;}')
    )
    return btn

# ---- 自绘小控件的颜色插值（`_PresetDot` 用；`_RadioDot` 已于 2026-10-01 整块删除）----

def _mix_color(c1, c2, t):
    """两个颜色按 t 插值（t=0 → c1，t=1 → c2）。"""
    a, z = QColor(c1), QColor(c2)
    return QColor(round(a.red() + (z.red() - a.red()) * t),
                  round(a.green() + (z.green() - a.green()) * t),
                  round(a.blue() + (z.blue() - a.blue()) * t))

def _fade_color(c, t):
    """同色，整体不透明度 = t（超出 0~1 会被夹住）。"""
    col = QColor(c)
    col.setAlphaF(max(0.0, min(1.0, float(t))))
    return col

# ========== 聊天气泡 ==========

# ---- 聊天区角色文字的逐字水墨动画（2026-11-21）----

INK_STAGGER_MS = 30       # 相邻两个字开始显影的间隔（2026-12-04 四改）

INK_FOCUS_MS = 150        # 单个字从高斯模糊到完全清晰的对焦时长（同上）

INK_BLUR_RADIUS = 4.0     # 高斯模糊半径（像素）

INK_TICK_MS = 16          # 动画刷新节拍

INK_HALO_ALPHA = 0.82     # 晕染层最高不透明度

INK_HALO_SPREAD = 2.5     # 晕染层初始外扩（像素）

def _ink_total_ms(count: int) -> int:
    """`count` 个可见字全部完成对焦所需的总时长。"""
    count = max(0, int(count))
    return 0 if count == 0 else (count - 1) * INK_STAGGER_MS + INK_FOCUS_MS

def _ink_layers_at(index: int, elapsed_ms: float) -> tuple[float, float, float]:
    """第 `index` 个可见字的 (晕染层不透明度, 清晰层不透明度, 晕染外扩量)。

    每个字独立从 0 开始；清晰层用 cubic-out 快速对焦，晕染层在开头短暂增强、
    随后随清晰层出现而衰减 —— 视觉上就是「先散开、再瞬间收紧」。
    """
    start = max(0, int(index)) * INK_STAGGER_MS
    q = (float(elapsed_ms) - start) / INK_FOCUS_MS
    if q <= 0.0:
        return 0.0, 0.0, INK_HALO_SPREAD
    if q >= 1.0:
        return 0.0, 1.0, 0.0
    sharp = 1.0 - (1.0 - q) ** 3.0
    halo = INK_HALO_ALPHA * min(1.0, q / 0.18) * (1.0 - q) ** 2
    return halo, sharp, INK_HALO_SPREAD * (1.0 - q)

# ========== API 表单对话框（添加 / 编辑共用，可配接口地址与模型名） ==========

def _park_cursor(combo) -> None:
    """把下拉编辑框里的光标停到**最前面**。

    ★为什么：编辑区（~254px）放不下长地址，光标停在**末尾**时 Qt 会滚动显示**尾部**，
      开头那截「服务商名」就被整段切掉，看着像少了个字。停到 0 ⇒ 优先露出服务商名。
    ★**只有可编辑的 combo 才有编辑框**（`lineEdit()` 对非可编辑的返回 `None`）——
      这里必须判空，否则一旦有人把这个下拉改成"只能选"，`__init__` 里当场 `AttributeError`。
    """
    le = combo.lineEdit()
    if le is not None:
        le.setCursorPosition(0)

def _select_initial(combo, text: str) -> None:
    """把下拉的初值落到正确位置上（**只有下拉才用**，文本框不用）。

    ★★必须先 `findText`、再 `findData`，**最后**才退回 `setCurrentText` —— 三个都不能省：

    - **按文本找**：候选项就是 `(显示文本, userData)` 时，调用点手上往往是显示文本；
    - **按 userData 找**：调用点手上也可能只有**纯值**（地址字段的 userData 就是纯地址，
      例如 `DEFAULT_BASE_URL`）—— 少了这一路，"默认 DeepSeek"会显示成一串裸地址、
      而且**不高亮到对应项**（拉下拉看不见当前选的是谁）；
    - ★★**绝不能只靠 `setCurrentText`**：Qt 对**可编辑** combo 的 `setCurrentText()` 是
      「只把文本塞进编辑框」，**不动 `currentIndex`** ⇒ 当前项不高亮、且 `currentData()`
      还停在上一个选中项上（`get()` 若信它就会**存错地址**，见 `get()` 的注释）。
    """
    i = combo.findText(text)
    if i < 0:
        i = combo.findData(text)
    if i >= 0:
        combo.setCurrentIndex(i)      # ★这才真正把 index（= 高亮 + userData）挪过去
    else:
        combo.setCurrentText(text)    # editable：任意文本都显示得出来（自定义地址/模型）
    # ★初值也一样把光标停到最前面（理由见 `_park_cursor`）
    _park_cursor(combo)

__all__ = [name for name in globals() if not name.startswith("__")]
