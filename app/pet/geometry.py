# -*- coding: utf-8 -*-
"""Pet constants / geometry / pure helpers (verbatim from app/pet.py)."""
from ..ui.theme import (COLOR_BLACK, COLOR_BLUE_DARK, COLOR_BLUE_LIGHT, COLOR_BORDER, COLOR_TEXT, COLOR_WHITE)

import ctypes
import math
import random
import re
import sys
import time
from ctypes import wintypes
from pathlib import Path
from PySide6.QtCore import (
    QEasingCurve, QEvent, QEventLoop, QPoint, QPointF, QRect, QRectF, QSize,
    Qt, QTimer, QVariantAnimation,
)
from PySide6.QtGui import (
    QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QImage, QPainter, QPainterPath, QPen,
    QPixmap, QPolygonF, QRegion, QTextCharFormat, QTextCursor, QTextDocument,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsOpacityEffect,
    QLabel, QWidget,
)
from ..patpat import (
    PATPAT_CLICK_SLOP,
    PATPAT_F1_MS,
    PATPAT_F2_MS,
    PATPAT_SEQ,
    PATPAT_SQUASH_MS,
    PATPAT_TOTAL_MS,
    PatPatSound,
    patpat_frames,
    patpat_pos,
    patpat_size,
    patpat_squash_drop,
    patpat_squash_size,
)
from ..squircle import continuous_rect_path, draw_continuous_rect
from ..thinking import (
    THINKING_CANVAS,
    THINKING_FLIP_MS,
    THINKING_HOLD_MS,
    THINKING_IN_TOTAL_MS,
    THINKING_LABEL_COLOR,
    THINKING_LABEL_PX,
    THINKING_LINE_GAP,
    THINKING_MASH_MS,
    THINKING_OFFSETS,
    THINKING_OUT_MS,
    THINKING_SWITCH_MS,
    THINKING_TEXT_FADE_MS,
    THINKING_TEXT_FONT,
    THINKING_VALUE_COLOR,
    THINKING_VALUE_PX,
    pick_content,
    thinking_canvas_size,
    thinking_face,
    thinking_frame_opacity,
    thinking_frame_rect,
    thinking_frames,
    thinking_pool,
    thinking_pos,
    thinking_scale,
    thinking_side,
    thinking_text_rect,
)
from .. import stats
from ..config import is_role_switchable    # ★角色的「可切换性」唯一真值（docs/02 §24）
from ..volume import VolumeSlider
from ..logging_setup import get_logger

LOG = get_logger("pet")

STATES = ("idle", "listening", "thinking", "speaking", "working")

DISPLAY_HEIGHT = 250  # 桌宠固定显示高度（px），宽度按原图比例缩放

# ---- 防遮挡形态（桌宠「压扁」成扁平待机形态）----
# 文件名带这个标记的贴图（如 `爱丽丝_防遮挡.png`）**不参与普通帧循环** —— 否则它会和站姿
# 交替闪烁；它只在防遮挡模式下单独显示。
POWER_SAVE_MARK = "_防遮挡"

# 进入 / 退出防遮挡形态的**整体**动画时长（ms）：前半段压扁 + 变淡，后半段淡回来。
POWER_SAVE_MS = 600

# 交换贴图发生的那个不透明度（用户指定 30%）：降到 30% 时换图，再从这里升回 100%。
POWER_SAVE_SWAP_OPACITY = 0.30

# ---- 聊天气泡（静音模式 + 主界面关闭时才出现）----
# 规格见 design.md 4.16、实现说明见 docs/02 第 14 节。**出现条件不在这里判**：pet.py 只管画，
# 「静音模式开 + 主界面关」由 main.show_pet_bubble() 一处判定。
# 2026-09-17 二改：边框 4 → 2（原来的一半）、弹出 45° → 15°、新增左右 / 上下翻转（平移 500ms）。
# 2026-09-17 三改：圆角 12 → 3；尾巴改成「同款描边 + 底」的**圆角**三角，
#   并且面朝下那种朝向也翻过来（两种朝向自此互为上下镜像，尾巴尖一律朝贴图那一侧）。
# 2026-09-17 四改：超长回复**分段显示** —— 单段正文块高上限 96px（≈6 行），超出的部分进下一段；
#   段间**只淡文字**（各 200ms），本体与尾巴全程不动。
BUBBLE_W = 120               # 气泡本体固定宽（px），不随文字变宽

BUBBLE_BORDER = 2            # 边框厚度（px）

BUBBLE_RADIUS = 3            # 圆角（本体与尾巴共用；2026-09-17 三改：12 → 3）

BUBBLE_PAD = 8               # 文字距边框**内沿**（px）

BUBBLE_FONT_PX = 13          # 文字字号（与正文一致）

BUBBLE_TAIL_LEG = 15         # 尾巴：等腰直角三角形直角边长（px）

BUBBLE_TAIL_GAP = 4          # 尾巴 a 边与**下**边框的间隔（面朝下时）

BUBBLE_TAIL_GAP_UP = 5       # 尾巴 a 边与**上**边框的间隔（面朝上时）

BUBBLE_GAP_X = 5             # 尾巴 b 边与贴图的横向间隔（px）

BUBBLE_ANCHOR_RATIO = 5 / 7  # 锚点高度 = 贴图高度的 5/7（**自贴图底边往上量**）

BUBBLE_FLIP_RATIO = 2 / 7    # 上翻转后的锚点高度 = 2/7（同口径，5/7 的镜像）

BUBBLE_POP_MS = 300          # 弹出动画时长（ms）

BUBBLE_FADE_MS = 200         # 整条气泡淡出时长（ms）

BUBBLE_MAX_TEXT_H = 96       # 单段正文块高上限（px）：真机 16px 行高 → 6 行；超出的部分进下一段

BUBBLE_TEXT_FADE_MS = 200    # 分段换字：文字淡出 / 淡入各 200ms（**只淡文字**，本体尾巴不动）

BUBBLE_PAGE_MIN_MS = 1200    # 单段最短停留（与 pipeline._SILENT_MIN 同值）

BUBBLE_PAGE_PER_CHAR_MS = 220  # 单段停留 = max(下限, 220ms × 本段字数)，与说话态同一条标定

BUBBLE_PAGE_BREAK_BACK = 6   # 段边界往回让到最近句读的最大字数（让本段尽量以句读收尾）

BUBBLE_PAGE_BREAK_BACK_LONG = 14  # 切点被标点卡住（带不进本段）时的回让上限：不把「，。」甩到下一段开头

BUBBLE_PAGE_MIN_TAIL = 12    # 尾段不足这么多字时，把「本段 + 尾巴」对半分（别切出「方。」那样的碎段）

BUBBLE_FLIP_MS = 500         # 翻转（左右 / 上下让位）的平移动画时长（ms）

BUBBLE_HIDE_CAP_MS = 20000   # 收尾等待上限（`hide_when_done`）：再长也不把气泡钉在桌上超过 20s

BUBBLE_FLIP_HYST = 20        # 翻转迟滞（px）：贴边来回拖不许来回翻

BUBBLE_POP_ANGLE = 15.0      # 起始旋转（视觉**逆时针** 15 度；Qt 正角是顺时针，所以取负）

BUBBLE_POP_SCALE = 0.30      # 起始缩放

BUBBLE_COLOR_BORDER = COLOR_BLUE_DARK

BUBBLE_COLOR_FILL = COLOR_BLUE_LIGHT

BUBBLE_COLOR_TEXT = COLOR_TEXT

_BUBBLE_BBOX_STEPS = 40      # 并集包围盒的采样段数

# ---- 状态提示气泡（贴图**正上方**的那条「待机中… / 休眠中 / 已唤醒」）----
# 规格见 design.md 4.17、实现说明见 docs/02 §15。**只看状态**：不看静音模式、也不看主界面开不开
# （她是「脑袋上顶着一条状态」，任何显示场景都成立）。
# 与聊天气泡的正相反：那个是「宽钉死、高随文字」，这个是「**高钉死、宽随文字**」。
TOAST_H = 30             # 本体固定高（px）：略高于一行文字（真机 17 / 离屏 15）

TOAST_PAD_X = 9          # 文字左右各留的内边距（px）

TOAST_GAP = 5            # 气泡**下沿**距贴图**顶边**（px）

TOAST_RADIUS = 3         # 小圆角（与聊天气泡共用同一个值）

TOAST_BORDER = 2         # 边框厚度（px，与聊天气泡同款）

TOAST_HOLD_MS = 2000     # 瞬态提示（一闪事件 / `休眠中`）**淡入结束后**停留多久（ms），到点淡出

TOAST_DOT_MS = 1000      # 「待机中」点动画：1s 加一个点

TOAST_DOT_MAX = 3        # 加到 3 个点就清空重来

TOAST_POP_MS = 500       # 弹出 / 收起时长（ms，两者同长）

TOAST_POP_DY = 5         # 上下平移量（px）：弹出从下方 5px 上来、收起再往上走 5px

TOAST_MIN_SCALE = 0.5    # 缩放的起止档：弹出 50%→100%、收起 100%→50%

TOAST_FLIP_MS = 500      # 上方放不下 -> 让到贴图**下方**的平移动画（ms，与聊天气泡翻转同一个值）

TOAST_FLIP_HYST = 20     # 让位迟滞（px）：贴屏幕上沿来回拖不许来回跳

# 朝向：side = 气泡在贴图的哪一侧；face = 尾巴朝下（气泡挂在锚点上方）还是朝上（挂在下方）
SIDE_LEFT = "left"

SIDE_RIGHT = "right"

FACE_DOWN = "down"

FACE_UP = "up"

# ---- 置顶「入带」看门狗（2026-09-21 实测：`WS_EX_TOPMOST` 位在、带不在）----
# ★ 症状：**开机自启**后给「打开xxx」，桌宠被随后打开的普通窗口（Edge）盖住；
#   同进程的气泡 / 状态提示却正常。手动启动**从不**复现。
# ★ 根因（登录期记录器 + `GetWindow(GW_HWNDPREV)` 权威 z 链取证）：
#   桌宠窗口的 `WS_EX_TOPMOST` 位**全程为真、一次没掉**，但沿 z 链往上走，
#   第一个可见的外来窗口竟是**非置顶**的 Edge —— 一个 topmost 窗口不该被非置顶窗口压住。
#   ⇒ Qt 在**登录早期**只把「位」挂上了，**没把窗口放进「置顶带」**，它实际是个普通窗口，
#     任何被激活的窗口都会排到它前面。
#   ⚠️ 关键教训：`GWL_EXSTYLE & WS_EX_TOPMOST` **查不出这个 bug**（它报 True）。
#   ★ 修法（同机实测：调用后上方可见窗立刻清空、3s 后仍保持）：
#     `SetWindowPos(hwnd, HWND_TOPMOST, …)` 显式重新入带。
#   ⚠️⚠️ **拼写就是坑**：`ctypes` 里那个加载器叫 **`windll`（全小写）**，
#     **不存在 `Windll`（大写 W）**。2026-09-21 一度按 `ctypes.Windll` 写 ⇒
#     `_HAS_WIN32` **恒为 False**（真机也 False）⇒ 整套看门狗**一个字节都没执行**，
#     而离屏/真机「都 False」把这件事完全掩盖了（当时误以为只是离屏没有）。
#     教训：平台开关不能靠"记忆里的名字"，要 `hasattr` 之后**在真机上打一行日志验证**。
#   ⚠️ 非 Windows（`sys.platform`）或真没有 `windll` ⇒ `_HAS_WIN32` 为假，整套空转。
PETS_TOP_BAND_MS = 1500      # 看门狗周期（ms）：登录时序是随机漏的，一次重设不够，得盯着

PETS_TOP_BAND_PS_MS = 400    # 防遮挡态那只手亮着时的周期：手压在贴图上，掉带窗口一冒头就得抢回

_HAS_WIN32 = sys.platform == "win32" and hasattr(ctypes, "windll")

if _HAS_WIN32:
    _u32 = ctypes.windll.user32
    _k32 = ctypes.windll.kernel32
    # ⚠️⚠️ `argtypes` 仍要显式声明，但要**准确**理解它防的是什么（2026-09-21 实测对照）：
    #   64 位下 `HWND` 是 8 字节指针。**不声明 argtypes 且传裸整数 `-1`** 时，ctypes 按
    #   C `int` 传 ⇒ 实际是 `0x00000000FFFFFFFF`（**非法句柄**）⇒ `SetWindowPos`
    #   **静默返回 False、窗口一动不动** —— 实测 `-> False, exstyle=0x0`，极易误判成「这招没用」。
    #   ★但若参数已用 `wintypes.HWND(-1)` **包了一层**，ctypes 会按该类型传 ⇒ 实测
    #   `-> True, exstyle=0x8`（**不声明也对**）。本模块两处都包了，所以线上并不因此出错。
    #   声明 `argtypes` 的价值在**防以后有人改成裸整数**，以及让意图显式可读。
    _u32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    _u32.SetWindowPos.restype = wintypes.BOOL
    _u32.GetWindow.restype = ctypes.c_void_p
    _u32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]

GWL_EXSTYLE = -20

GWL_HWNDPARENT = -8

WS_EX_TOPMOST = 0x00000008

WS_EX_TOOLWINDOW = 0x00000080

GW_HWNDPREV = 3                  # 沿 z 链**往上**（前一个窗口）

HWND_TOPMOST = -1

SWP_NOSIZE = 0x0001

SWP_NOMOVE = 0x0002

SWP_NOACTIVATE = 0x0010

def _hwnd_of(widget):
    """QWidget → 原生 HWND（整数值）；取不到返回 0。"""
    try:
        return int(widget.winId())
    except Exception:                        # noqa: BLE001 —— 窗口还没创建 / 平台不支持
        return 0

def _is_visible_window(hwnd) -> bool:
    try:
        return bool(_u32.IsWindowVisible(int(hwnd)))
    except Exception:                        # noqa: BLE001
        return False

def _windows_above(hwnd, limit: int = 64):
    """沿**完整 z 链**往上逐窗产出可见窗口句柄（从最近到最远）。

    ⚠️ 只认 `GW_HWNDPREV`：`EnumWindows` 的顺序把隐藏窗口也排进去，在「带」的边界上不可靠。
    ⚠️ 必须跳过隐藏窗：隐藏窗（`Default IME` / `_q_titlebar` / 各种 message window）的
       z 位置是**残留**的，不代表视觉层级。
    ★`limit` 是防死循环的保险：正常情况下 z 链很快到顶；带里可能有任务栏 / 输入法候选 /
      其他置顶窗，必须**继续往上扫**，不能只看第一个可见窗。
    """
    w = int(hwnd)
    seen = set()
    for _ in range(max(1, int(limit))):
        try:
            w = int(_u32.GetWindow(wintypes.HWND(w), GW_HWNDPREV) or 0)
        except Exception:                    # noqa: BLE001
            return
        if not w or w in seen:
            return
        seen.add(w)
        if _is_visible_window(w):
            yield w

def _first_window_above(hwnd):
    """沿真实 z 链往上返回**第一个可见窗口**；到顶返回 `None`（兼容既有探针）。"""
    return next(_windows_above(hwnd), None)

def _win_set_topmost(hwnd) -> bool:
    """把 `hwnd` 推入置顶带（`SetWindowPos(HWND_TOPMOST, …)`）。

    ⚠️ 这里**每次现取 `_u32`**（`_u32.SetWindowPos(...)`）而**不是**把 `SetWindowPos`
    绑成模块级引用：绑了之后替身 / 重新初始化 `_u32` 都不会被看见，
    测试里注入假的 user32 会静默失效（2026-09-21 实测踩过：断言拿到「0 次调用」的假绿）。
    """
    try:
        return bool(_u32.SetWindowPos(
            wintypes.HWND(int(hwnd)), wintypes.HWND(HWND_TOPMOST), 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
        ))
    except Exception:                        # noqa: BLE001 —— 抢不回来也不该把桌宠搞崩
        return False

def _band_verdict(first_above, self_hwnds=()) -> bool:
    """置顶带判据的**纯函数**部分（好单测）：

    `first_above` 是 `(hwnd, exstyle)`；None 表示「到顶了」。

    返回「桌宠是否掉带」：
      - 到顶 / 没有可见的上方窗 → **没掉**（比所有窗口都高）；
      - 该 HWND 在 `self_hwnds`（我们自己的气泡 / 手 / 提示 / 菜单）→ **没掉**；
      - 上方窗**不是**置顶的 → **掉了**；
      - 上方窗是置顶的（任务栏 / 输入法候选 / SAO Utils…）→ **没掉**。

    ★2026-10-20：**不再**用 `WS_EX_TOOLWINDOW` 当「自己人」判据 —— 别的软件也有工具窗，
      它若排在桌宠上面且不置顶，桌宠就是被盖住了（防遮挡态尤其明显）。自己人必须按**明确
      HWND 集合**跳过，这个集合由 `PetWindow._self_window_hwnds()` 收集。
    """
    if not first_above:
        return False
    try:
        hwnd = int(first_above[0])
        ex = int(first_above[1])
    except (TypeError, ValueError, IndexError):
        return False
    try:
        own = {int(x) for x in self_hwnds if x}
    except (TypeError, ValueError):
        own = set()
    if hwnd and hwnd in own:
        return False
    return not bool(ex & WS_EX_TOPMOST)

def _window_diagnostic(hwnd) -> str:
    """失败日志用：HWND / 标题 / 类名 / exstyle（取不到的那部分留空）。"""
    hwnd = int(hwnd)
    ex = 0
    title = ""
    cls = ""
    try:
        ex = int(_u32.GetWindowLongW(wintypes.HWND(hwnd), GWL_EXSTYLE))
    except Exception:                        # noqa: BLE001
        LOG.debug("读取窗口扩展样式失败，使用默认诊断", exc_info=True)
    for attr, out_name, size in (("GetWindowTextW", "title", 256),
                                 ("GetClassNameW", "cls", 256)):
        fn = getattr(_u32, attr, None)
        if fn is None:
            continue
        buf = ctypes.create_unicode_buffer(size)
        try:
            fn(wintypes.HWND(hwnd), buf, size)
        except Exception:                    # noqa: BLE001
            continue
        if out_name == "title":
            title = buf.value
        else:
            cls = buf.value
    return (f"hwnd=0x{hwnd:X} exstyle=0x{ex:X} "
            f"title={title!r} class={cls!r}")

def topmost_out_of_band(hwnd, self_hwnds=()) -> bool:
    """桌宠是否**掉出了置顶带** —— 本模块唯一需要的置顶判据。

    ⚠️ 别改成「查 `WS_EX_TOPMOST` 位」：那位**全程为真**，查它永远查不出这个 bug
    （2026-09-21 实测，见本模块顶部注释）。

    ★2026-10-20：扫**整条** z 链（不是只看第一个可见窗）。自己的气泡 / 手 / 提示 / 菜单
      按明确 HWND 集合跳过；其余窗口只要**非置顶**地排在桌宠上方，就判掉带。
    """
    try:
        own = {int(x) for x in self_hwnds if x}
    except (TypeError, ValueError):
        own = set()
    for above in _windows_above(hwnd):
        if int(above) in own:
            continue
        try:
            ex = int(_u32.GetWindowLongW(wintypes.HWND(int(above)), GWL_EXSTYLE))
        except Exception:                    # noqa: BLE001
            continue
        if _band_verdict((above, ex), own):
            return True
    return False

def bubble_text_width() -> int:
    """气泡里文字的可用宽度（本体宽减去左右两边的边框 + 内边距）。"""
    return BUBBLE_W - 2 * (BUBBLE_BORDER + BUBBLE_PAD)

def bubble_body_h(text_h) -> int:
    """气泡本体高度 = 文字块高 + 上下各一份（边框 + 内边距）。"""
    return int(text_h) + 2 * (BUBBLE_BORDER + BUBBLE_PAD)

def bubble_sx(side) -> int:
    """本体相对锚点的横向方向：气泡在贴图左侧 → −1（本体向左展开），右侧 → +1。"""
    return -1 if side == SIDE_LEFT else 1

def bubble_anchor(x, y, w, h, *, side=SIDE_LEFT, face=FACE_DOWN):
    """贴图屏幕矩形 -> 锚点 A（尾巴的直角顶点 = 两条直角边 a / b 的交点）。

    A.x = 气泡那一侧的贴图边缘**往外 5px**；A.y 一律**自贴图底边往上量**：
    面朝下 5/7（150×250 贴图 → 距贴图顶 71px，下巴 / 胸口一带），面朝上 2/7（= 5/7 的镜像，
    落到 179px，膝盖一带）。
    """
    ax = x - BUBBLE_GAP_X if side == SIDE_LEFT else x + w + BUBBLE_GAP_X
    ratio = BUBBLE_ANCHOR_RATIO if face == FACE_DOWN else BUBBLE_FLIP_RATIO
    return (ax, y + h - round(h * ratio))

def bubble_body_rect(anchor, body_w, body_h, *, side=SIDE_LEFT, face=FACE_DOWN):
    """本体矩形 `(x, y, w, h)`（与锚点同一坐标系）。

    横向：与尾巴 **b** 边共线的那条竖边框**就在 A.x**；纵向：面朝下时**下**边框 = A.y − 19
    （= 直角边 15 + 间隔 4），面朝上时**上**边框 = A.y + 5（间隔 5）。
    """
    sx = bubble_sx(side)
    x = anchor[0] - body_w if sx < 0 else anchor[0]
    if face == FACE_DOWN:
        y = anchor[1] - (BUBBLE_TAIL_LEG + BUBBLE_TAIL_GAP) - body_h
    else:
        y = anchor[1] + BUBBLE_TAIL_GAP_UP
    return (x, y, body_w, body_h)

def bubble_page_dwell_ms(text) -> int:
    """单段正文该在桌上停留多久（ms）。

    与说话态**同一条标定**（`pipeline.silent_hold_seconds` = `max(1.2s, 0.22s/字)`，见 docs/02 §9.8）：
    静音模式下这一轮说话态的时长本来就是按文本长度这么算的，两边同源 —— 分段节奏自然贴合这一轮的长度，
    不会出现「话都说完了、字还没翻完」。
    """
    n = len(str(text or "").strip())
    return max(BUBBLE_PAGE_MIN_MS, int(round(BUBBLE_PAGE_PER_CHAR_MS * n)))

def bubble_page_dwells(pages, total_ms=None) -> list:
    """把**这一轮的总时长**摊到每一页（ms）。

    `total_ms` = 本轮「阅读时长 + 段间停顿」（由 `main._enter_speaking_ui` 按**同一份**
    `split_pause_schedule` 算出来，`rev71` 的「节拍同源」）：
    · 不给 ⇒ 逐页 `bubble_page_dwell_ms`（220ms/字、下限 1.2s，与改动前逐位一致）；
    · 比逐页总和长（有音频 / 有停顿）⇒ 把多出来的那部分**按字数**摊给各页 ——
      于是气泡总时长 = 本轮总时长，不会「字还没翻完这一轮就完了」；
    · 比逐页总和短（静音路径：段间隔 1.0s 比阅读节拍快）⇒ **不压缩**：可读优先，
      收尾交给 `hide_when_done()` 等它停够（否则 30 字一段只给 1s，越改越看不清）。
    """
    base = [bubble_page_dwell_ms(p) for p in pages]
    if not base or not total_ms:
        return base
    extra = int(total_ms) - sum(base)
    if extra <= 0:
        return base
    total_chars = sum(len(str(p).strip()) for p in pages) or 1
    out = []
    for p, b in zip(pages, base):
        n = len(str(p).strip())
        out.append(b + int(round(extra * n / total_chars)))
    return out

# 段边界往回让时认的句读（中英文 + 收尾括号）：让切点落在**标点之后**，下一段就不会以标点开头
_PAGE_BREAK_CHARS = "，。！？；：、,.;:!?）】》」』”’)]}"

def _page_break_at(text, start, best, fits=None):
    """段切点：尽量别让下一段以标点开头，其次让本段尽量以句读收尾。

    1. **切点右边紧跟标点**（下一段会以「，。」开头那种）→ 把它一并带进本段。
       带进来会让本段高一点点，所以只在 `fits(带进来那一段)` 为真时才带 ——
       「每段都量得下」这条不变量**不许**为观感破例。
    2. 否则往回让到最近一个句读之后（最多让 `BUBBLE_PAGE_BREAK_BACK` 字）。
    3. 都不成立就原样返回 `best`（硬切）。
    """
    back = BUBBLE_PAGE_BREAK_BACK
    if best < len(text) and text[best] in _PAGE_BREAK_CHARS:
        if fits is None or fits(text[start:best + 1]):
            return best + 1
        # 带不走（本段已量满）→ 只能往回找更早的句读，否则下一段就会以这个标点开头。
        # 这时允许让得更多：宁可本段吃点亏，也别让下一段从「，」开始。
        back = BUBBLE_PAGE_BREAK_BACK_LONG
    floor = max(start + 1, best - back)
    for i in range(best - 1, floor - 1, -1):
        if text[i] in _PAGE_BREAK_CHARS:
            return i + 1
    return best

def bubble_pages(text, *, max_h=BUBBLE_MAX_TEXT_H, text_w=None) -> list:
    """把一轮回复的**中文全文**切成一页页：每页正文块高都 ≤ `max_h`、拼起来 = 原文。

    2026-09-17 四改：气泡本体高原本随文字量**无上限**增长（一条长回复能长出比桌宠还高的气泡、
    顶出屏幕），现在改成**分段显示**（不是截断、也不是滚动）。

    - 量高用的是气泡**同一套** `QTextDocument`（同字号、同宽度），**不按字数估** ——
      中英混排 / 长英文单词的实际行数只能量出来；
    - 逐页「指数探测上界 + 二分」找最多能放多少字：量高只量短的子串，正常页很快就定位到；
    - 段边界往回让到最近句读（见 `_page_break_at`）；
    - **不丢字**：各段都是原文的切片，`"".join(pages) == text`（连空格都在原地）。
    """
    text = str(text or "")
    if not text.strip():
        return []
    doc = QTextDocument()
    doc.setDocumentMargin(0)
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(BUBBLE_FONT_PX)
    doc.setDefaultFont(font)
    doc.setTextWidth(bubble_text_width() if text_w is None else text_w)

    def h_of(chunk) -> int:
        doc.setPlainText(chunk)
        return int(math.ceil(doc.documentLayout().documentSize().height()))

    pages = []
    n = len(text)
    i = 0
    while i < n:
        # 不跳空白、也不 rstrip：每一段都是原文的**切片** —— 拼起来必须一字不差
        # （跳空白会把「正好落在段边界上的那个空格」吃掉，英文单词就被粘成一个了）
        step, hi = 8, min(n, i + 8)              # 指数探测：先找一个「一定放不下」的上界
        while hi < n and h_of(text[i:hi]) <= max_h:
            step *= 2
            hi = min(n, i + step)
        lo, best = i + 1, i + 1                  # 兜底：连一个字都放不下也保证有进展
        while lo <= hi:
            mid = (lo + hi) // 2
            if h_of(text[i:mid]) <= max_h:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        cut = (_page_break_at(text, i, best, lambda chunk: h_of(chunk) <= max_h)
               if best < n else best)
        # 尾巴只剩几个字时，把「本段 + 尾巴」对半分 —— 免得最后切出一个「方。」那样的碎段。
        # 两半都量一遍再决定：只有**两半都放得下**才真的对半（不拿不变量冒险）。
        if cut < n and (n - cut) < BUBBLE_PAGE_MIN_TAIL:
            half = i + (n - i) // 2
            if half < cut and h_of(text[i:half]) <= max_h and h_of(text[half:]) <= max_h:
                cut = half
        pages.append(text[i:cut])
        i = cut
    return pages

def _toast_font() -> QFont:
    """状态提示气泡的字体（13px，与正文、聊天气泡同一号）。"""
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(BUBBLE_FONT_PX)
    return font

def toast_text_w(text, font=None) -> int:
    """单行文字的自然宽。

    **单行、不折行** —— 所以这里用 `QFontMetrics.horizontalAdvance`，不是 §14.4 那套 `QTextDocument`
    （那是为「折行 + 精确量高」准备的）。
    """
    return QFontMetrics(font or _toast_font()).horizontalAdvance(str(text or ""))

def toast_body_w(text, font=None) -> int:
    """本体宽 = 文字自然宽 + 左右各一份（边框 + 内边距）——「略宽于文本」就是这么来的。"""
    return toast_text_w(text, font) + 2 * (TOAST_BORDER + TOAST_PAD_X)

def toast_rect(sprite, body_w, *, gap=TOAST_GAP, body_h=TOAST_H, below=False):
    """提示气泡在**屏幕坐标**里的矩形（返回 `(x, y, w, h)` = 窗口左上角 + 本体尺寸）。

    - 横向**以贴图中心线居中**；
    - 纵向默认**贴在贴图上方**：气泡**下沿**距贴图**顶边** `gap`；
    - `below=True` 时翻到**贴图下方**：气泡**上沿**距贴图**底边** `gap`（上下互为镜像，
      见 `toast_above()` —— 上方放不下才走这一支）。
    """
    body_w, body_h = int(body_w), int(body_h)
    x = sprite.x() + (sprite.width() - body_w) // 2
    y = (sprite.y() + sprite.height() + gap) if below else (sprite.y() - gap - body_h)
    return (x, y, body_w, body_h)

def toast_above(sprite, avail, body_h=TOAST_H, cur=True):
    """提示气泡该挂在贴图的**上方**还是**下方**：**上方放得下就挂上方**，否则让到下方。

    需要的高度 = 本体高 + 贴图间隔 5 + 弹出时窗口多留的那 5px（`TOAST_POP_DY`）。
    迟滞 `TOAST_FLIP_HYST`：已经在下方时，上方要重新多出 20px 才回去 —— 贴着屏幕上沿来回拖不会来回跳。
    下方也放不下（屏幕太矮）时**仍按上方**：往下面让同样是出屏，与聊天气泡
    「让位只在『这一侧真的装得下』时发生」同一条口径。
    """
    need = int(body_h) + TOAST_GAP + TOAST_POP_DY + (0 if cur else TOAST_FLIP_HYST)
    if sprite.y() - avail.y() >= need:
        return True
    room = avail.y() + avail.height() - (sprite.y() + sprite.height())
    if room >= TOAST_GAP + int(body_h) + TOAST_POP_DY:
        return False
    return True

def bubble_tail(anchor, *, side=SIDE_LEFT, face=FACE_DOWN):
    """尾巴三个顶点，顺序恒为 `(锚点 A, a 的远端, b 的上端)`。

    - **b**（竖直边）与气泡的左 / 右边框**共线**（x 恒 = A.x）；
    - **a**（水平边）∥ 气泡**朝向贴图那一侧**的横边框，而且**紧贴**它 ——
      面朝下时 a 就在下边框**下方 4px**，面朝上时 a 就在上边框**上方 5px**；
    - **直角顶点 = a 与 b 的交点**。

    两种朝向互为**上下镜像**（2026-09-17 三改）：面朝下时直角顶点在 A 正上方 15px、A 自己是「尾巴尖」；
    面朝上时直角顶点就是 A、尾巴尖在 A 正上方 15px。尾巴尖**一律朝着贴图那一侧**，
    看起来都是从气泡那条横边框上「长」出来、朝着角色收成一个尖。
    """
    sx = bubble_sx(side)
    if face == FACE_DOWN:
        return ((anchor[0], anchor[1]),
                (anchor[0] + BUBBLE_TAIL_LEG * sx, anchor[1] - BUBBLE_TAIL_LEG),
                (anchor[0], anchor[1] - BUBBLE_TAIL_LEG))
    return ((anchor[0], anchor[1]),
            (anchor[0] + BUBBLE_TAIL_LEG * sx, anchor[1]),
            (anchor[0], anchor[1] - BUBBLE_TAIL_LEG))

def _unit(v):
    """把 QPointF 归一化（零向量原样返回；调用方保证不会是零向量）。"""
    d = math.hypot(v.x(), v.y())
    return QPointF(v.x() / d, v.y() / d) if d else QPointF(0.0, 0.0)

def bubble_tail_path(points, radius=None):
    """三角形 -> **圆角**路径（每个顶角按 `radius` 的圆弧切掉），给描边 + 填充用。

    三个角一律用「切点 + 三次贝塞尔」近似那段圆弧（`k = 4/3·tan(α/4)`）—— **不走 `arcTo`**：
    它的角度约定是另一套，一不小心就把圆弧画到补角那边去了。
    """
    r = BUBBLE_RADIUS if radius is None else radius
    pts = [QPointF(float(x), float(y)) for (x, y) in points]
    n = len(pts)
    path = QPainterPath()
    for i in range(n):
        c, p, q = pts[i], pts[i - 1], pts[(i + 1) % n]
        u1, u2 = _unit(p - c), _unit(q - c)
        cos_t = max(-1.0, min(1.0, u1.x() * u2.x() + u1.y() * u2.y()))
        theta = math.acos(cos_t)                 # 内角
        cut = r / math.tan(theta / 2)            # 切点到顶点的距离
        t1, t2 = c + u1 * cut, c + u2 * cut
        center = c + _unit(u1 + u2) * (r / math.sin(theta / 2))
        a1 = math.atan2(t1.y() - center.y(), t1.x() - center.x())
        a2 = math.atan2(t2.y() - center.y(), t2.x() - center.x())
        sweep = a2 - a1                          # 取劣弧：凸角上就是被切掉的那段
        while sweep <= -math.pi:
            sweep += 2 * math.pi
        while sweep > math.pi:
            sweep -= 2 * math.pi
        k = 4.0 / 3.0 * math.tan(sweep / 4.0)
        c1 = t1 + QPointF(-math.sin(a1), math.cos(a1)) * (k * r)
        c2 = t2 - QPointF(-math.sin(a2), math.cos(a2)) * (k * r)
        if i == 0:
            path.moveTo(t1)
        else:
            path.lineTo(t1)
        path.cubicTo(c1, c2, t2)
    path.closeSubpath()
    return path

def bubble_content_box(body_w, body_h, *, side=SIDE_LEFT, face=FACE_DOWN):
    """未旋转时内容的包围盒 `(x0, y0, x1, y1)`（以锚点为原点，位于左上 / 右上象限）。"""
    bx, by, bw, bh = bubble_body_rect((0.0, 0.0), body_w, body_h, side=side, face=face)
    tail = bubble_tail((0.0, 0.0), side=side, face=face)
    xs = [bx, bx + bw] + [p[0] for p in tail]
    ys = [by, by + bh] + [p[1] for p in tail]
    return (min(xs), min(ys), max(xs), max(ys))

def bubble_pop_state(p):
    """弹出动画在进度 p 的（旋转角, 缩放, 不透明度）。p 已含缓动（由动画给出）。"""
    p = max(0.0, min(1.0, float(p)))
    return (-BUBBLE_POP_ANGLE * (1.0 - p),
            BUBBLE_POP_SCALE + (1.0 - BUBBLE_POP_SCALE) * p,
            p)

def bubble_pop_bbox(body_w, body_h, *, side=SIDE_LEFT, face=FACE_DOWN,
                    steps=_BUBBLE_BBOX_STEPS):
    """弹出动画**全程**的并集包围盒（相对锚点，锚点在原点）。

    必须按全程采样，不能按终态开窗口：气泡从「逆时针 15 度、缩到 0.30」转回 0 度的途中，
    横向 / 纵向占位都比终态大（旋转会把包围盒角顶出去），按终态开控件就会把自己裁掉。
    """
    x0, y0, x1, y1 = bubble_content_box(body_w, body_h, side=side, face=face)
    corners = ((x0, y0), (x1, y0), (x0, y1), (x1, y1))
    curve = QEasingCurve(QEasingCurve.OutCubic)
    xs, ys = [], []
    for i in range(steps + 1):
        angle, scale, _ = bubble_pop_state(curve.valueForProgress(i / steps))
        rad = math.radians(angle)
        cos_a, sin_a = math.cos(rad), math.sin(rad)
        for (x, y) in corners:
            sx, sy = x * scale, y * scale           # 先缩放
            xs.append(sx * cos_a - sy * sin_a)     # 再旋转（与 QTransform.rotate 同向）
            ys.append(sx * sin_a + sy * cos_a)
    left, top = int(math.floor(min(xs))) - 1, int(math.floor(min(ys))) - 1
    return QRect(left, top,
                 int(math.ceil(max(xs))) - left + 1,
                 int(math.ceil(max(ys))) - top + 1)

def bubble_side(sprite, avail, cur=SIDE_LEFT):
    """气泡该待在贴图的哪一侧：**左侧放得下就用左侧**，否则让到右侧。

    迟滞 `BUBBLE_FLIP_HYST`：已经在右侧时，左侧要重新多出 20px 才回去 —— 贴边来回拖不会来回翻。

    两侧都放不下（屏幕太窄 / 贴图已经贴在右边）时**保持左侧**：往右让只是把气泡
    推出屏幕，不如不动（与文档同一条口径：让位只在「这一侧真的装得下」时发生）。
    """
    need = BUBBLE_W + (BUBBLE_FLIP_HYST if cur == SIDE_RIGHT else 0)
    if (sprite.x() - avail.x()) >= need:
        return SIDE_LEFT
    room = avail.x() + avail.width() - (sprite.x() + sprite.width())
    return SIDE_RIGHT if room >= BUBBLE_GAP_X + BUBBLE_W else SIDE_LEFT

def bubble_face(sprite, avail, body_h, cur=FACE_DOWN):
    """尾巴朝哪边：**锚点上方放得下气泡就朝下**，否则朝上（气泡挂到 2/7 高度）。

    需要的高度 = 19（尾巴 15 + 间隔 4）+ 本体高；迟滞同 `bubble_side`。
    """
    need = BUBBLE_TAIL_LEG + BUBBLE_TAIL_GAP + int(body_h)
    if cur == FACE_UP:
        need += BUBBLE_FLIP_HYST
    above = (sprite.y() + sprite.height()
             - round(sprite.height() * BUBBLE_ANCHOR_RATIO)) - avail.y()
    return FACE_DOWN if above >= need else FACE_UP

# ---- 音量条（2026-09-19 起住在右键菜单最顶端）----
VOL_BAR_H = 22          # 音量条**图标框**高度（喇叭 20px + 上下各 1px 余量）

VOL_BAR_ICON_X = 3      # 喇叭图标距行左边（px）

VOL_BAR_SLIDER_X = 26   # 滑块起点 = 图标 3 + 20 + 间距 3（**与搬到菜单之前逐字一致**）

VOL_BAR_RIGHT_PAD = 8   # 滑块右端距行右边（px）

VOL_MENU_PAD = 4        # 右键菜单内边距（菜单宽 = 音量条宽 + 2×(4 内边距 + 1 边框)）

MENU_BORDER = COLOR_BLACK     # 右键菜单边框色（用户口径：黑色 1px）

MENU_BORDER_W = 1           # 菜单边框厚度（px）—— 算菜单宽度要用，别写成魔数

MENU_RADIUS = 3             # 右键菜单圆角（用户口径：3px）

MENU_ITEM_PAD_X = 14        # 菜单项左右内边距（八改前是 QSS 的 `padding:8px 14px`）

MENU_ITEM_PAD_Y = 8         # 菜单项上下内边距

MENU_ITEM_TEXT_X = 35       # 菜单项文字左边距（从面板左沿算；实测值，含原 QMenu 给勾选列留的宽度）

MENU_CHECK_X = 9            # 勾选标记左边距（从面板左沿算，实测）

MENU_ITEM_H = 28            # 音量条那一行的高度（与「切换」行等高由冒烟测试盯着）

MENU_BG = COLOR_WHITE         # 面板底色（与原 QSS 一致）

MENU_INK = COLOR_TEXT        # 正文色

MENU_SEL_BG = COLOR_BLUE_LIGHT     # 悬停行底色

MENU_SEL_INK = COLOR_BLUE_DARK    # 悬停行文字色

MENU_SEP = COLOR_BORDER        # 分隔线颜色

MENU_SEP_X = 6              # 分隔线左右内缩（原 QSS `margin:4px 6px`）

MENU_SEP_Y = 4              # 分隔线上下留白

MENU_NARROW = 5             # 2026-09-19 二改：音量条比**基准**贴图宽窄 5px，菜单随之窄 5px

# 2026-09-19 十六改：**菜单宽度与当前角色的贴图解耦**，一律按爱丽丝那一档来。
# 起因（用户报）：菜单宽原本 = `_base_w - MENU_NARROW`，而 `_base_w` 是按**贴图宽高比**算出来的显示宽
# （`_normal_size()`：高度统一钉 `DISPLAY_HEIGHT`=250，宽度按原图比例）——
#   爱丽丝 300×500 → 150 → 菜单 155；**艾莲 256×256 → 250 → 菜单 255**。
# 于是「切换到艾莲时菜单宽度变了」。用户口径：「将菜单尺寸统一成当前右键爱丽丝贴图弹出的菜单」
# ⇒ 钉一个基准宽，别再跟 `_base_w` 走（`_build_menu()` 里不许再出现 `_base_w`，冒烟测试有 AST 反向断言）。
MENU_REF_W = 150            # 基准贴图宽 = 爱丽丝的在屏显示宽（300×500 @ DISPLAY_HEIGHT=250）

MENU_CONTENT_W = MENU_REF_W - MENU_NARROW   # 145 = 音量条宽；菜单宽 = 145 + 2×(内边距 4 + 边框 1) = **155**（全角色一致）

MENU_GAP = 8                # 菜单靠近贴图的那条边、压住贴图 8px（三改：贴左也是压住，两侧对称）

MENU_FADE_MS = 300          # 右键弹窗**淡出**时长（0.3s，2026-09-19 十二改；一级与二级共用这一个常量）

# 2026-09-19 八改：容器从 `QMenu` 换成自绘弹窗 `_MenuPopup`（`QMenu` 缩放不了，只能整窗改不透明度）。
# 2026-09-19 十改：窗口**不再留 20px 动画余量**（窗口尺寸 == 面板尺寸）。
# 2026-09-19 十一改：撤销十改的「两段式」—— 底板与内容在同一段动画里。
# 2026-09-19 十二改：① 时长 0.5s → **0.3s**；② 淡入起点底色固定成深色（`MENU_POP_BASE`）。
# 2026-09-19 十三改：窗口 region 两个轴都跟着面板缩（修「底层的边框 / 右侧灰块」）；二级宽限改 0s。
# 2026-09-19 十四改：**彻底去掉缩放** —— 一级与二级一样**只做不透明度**（用户口径：
#   「不再进行大小上的变化，只要求右键淡入（仅不透明度提高）」）。
#   ⇒ `MENU_POP_SCALE` / `MENU_POP_BASE` / `_pop_base_color()` / `_apply_anim()` / `_progress` /
#     `_scaling` / `pop_up(scale_in=…)` **全部删除**（`smoke_pet` 有 reverse 断言钉着，别再找回来）。
#   淡入的底改成与淡出同一条路：铺**抓来的真桌面** ⇒ 合成 = `α×菜单 + (1−α)×真桌面`
#   —— 这才是字面意义的「仅不透明度提高」，也顺带把「底层」彻底去掉（十三改后它只剩面板形状，
#   十四改后它干脆就是桌面本身）。抓不到桌面（离屏 / 无权限）时兜底铺 `MENU_BG`。
MENU_POP_MS = 300           # 一级弹窗**淡入**时长（十二改 0.3s；十四改起只做不透明度、不缩放）

MENU_MASK_PAD = 0           # 十改：窗口 region 就按面板形状裁（整窗已是菜单底色，不必再外扩）

MENU_ARROW_DX = 7           # 「切换」右侧小尖的横向跨度

MENU_ARROW_DY = 5           # 「切换」右侧小尖的纵向半高

SUBMENU_FADE_MS = 300       # 二级弹窗**淡入**时长（十二改 0.3s；与一级一样只做不透明度）

SUBMENU_GRACE_MS = 0        # 十三改：鼠标一离开「切换」行 / 二级弹窗就**立刻**淡出（原 0.5s、再原 1.0s）

ASSETS = Path(__file__).resolve().parents[2] / "assets"

ICONS = ASSETS / "icon"     # 图标贴图（喇叭 / 思考三帧）—— 与 gui 同一套 assets 目录

# 喇叭图标（有音 / 静音）
_SPEAKER_AUDIO = (ICONS / "speaker_audio.png").as_posix()

_SPEAKER_MUTE = (ICONS / "speaker_mute.png").as_posix()

# ---- 右键菜单的皮肤 / 几何（2026-09-19 二改，规格见 design.md 4.10）----
def menu_rect(sprite: QRect, avail: QRect, click: QPoint, size: QSize):
    """算菜单该摆在哪儿 → `(QRect, side)`，`side` 是 `"right"` / `"left"`（弹出动画的原点角用）。

    用户口径（2026-09-19 二改）：
      * 横向：**两侧对称 —— 菜单都压住贴图 8px**（`MENU_GAP`）：默认贴右侧（菜单左边 = 贴图右边 − 8px），
        右侧放不下就改贴左侧（菜单右边 = 贴图左边 **+** 8px，同样压住 8px）。
      * 纵向：菜单**底边 = 鼠标点击的 y**（从点击处往上长）—— 所以「下方空间不足」不用判断。
      * 纵向兜底：上方实在放不下 → 菜单**上边紧贴可用区顶端**。
      * 横向兜底：两边都放不下 → 夹回可用区，至少不让整张菜单跑到屏幕外。

    `side` = 菜单在贴图的哪一侧 → 决定动画原点：贴右侧用菜单**左下角**，贴左侧用**右下角**
    （就是用户说的「点击位置（菜单整体的左下 / 右下角）」）。
    """
    w, h = size.width(), size.height()
    x = sprite.x() + sprite.width() - MENU_GAP          # 贴右侧：菜单左边 = 贴图右边 − 8（压住 8px）
    side = "right"
    if x + w > avail.x() + avail.width():               # 右侧放不下 → 改贴左侧
        x = sprite.x() + MENU_GAP - w                   # 菜单右边 = 贴图左边 + 8（**也是压住 8px**，两侧对称）
        side = "left"
    x = max(avail.x(), min(x, avail.x() + avail.width() - w))   # 兜底：夹回可用区
    y = click.y() - h                                   # 底边 = 点击位置（往上长）
    if y < avail.y():                                   # 上方放不下 → 上边贴屏幕顶端
        y = avail.y()
    return QRect(x, y, w, h), side

__all__ = [name for name in globals() if not name.startswith("__")]
