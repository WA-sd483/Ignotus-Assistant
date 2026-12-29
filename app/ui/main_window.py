# -*- coding: utf-8 -*-
"""Composite MainWindow: class constants + cooperative mixins."""
from .common import *
from .main_window_core import MainWindowCoreMixin
from .main_window_nav import MainWindowNavMixin
from .main_window_actions import MainWindowActionsMixin
from .main_window_state import MainWindowStateMixin


class MainWindow(MainWindowCoreMixin, MainWindowNavMixin, MainWindowActionsMixin, MainWindowStateMixin, QWidget):
    """主窗口：顶部蓝色标题栏（聊天/管理/设置）+ 左栏（角色区 / 设置导航）+ 右栏内容。"""

    LEFT_WIDTH = 180

    # ---- 右栏页面索引（0~3 为主界面，4 起为设置页，顺序与 SETTINGS_ITEMS 一致）----
    PAGE_CHAT = 0
    PAGE_API = 1
    PAGE_WAKE = 2
    PAGE_PRESET = 3          # 设定卡（2026-09-30）
    SETTINGS_BASE = 4        # ★加了管理页就要跟着往后挪：设置页索引从它起算

    # 管理项：(右栏页索引, 左栏显示名) —— 与 PAGE_API / PAGE_WAKE / PAGE_PRESET 一一对应。
    # 加管理页只需在这里加一行 + 在 _build_right_panel 里补一个面板（面板顺序必须与这里一致）。
    MANAGE_ITEMS = (
        (PAGE_API, "管理 API"),
        (PAGE_WAKE, "管理唤醒词"),
        (PAGE_PRESET, "设定卡"),   # ★排在最后（用户口径）
    )

    # 设置项：(key, 左栏显示名)。新增设置页只需在这里加一行 ——
    # 左栏导航自动生成，右栏页面在 _build_right_panel 的 builders 里补一个构造函数。
    SETTINGS_ITEMS = (
        ("general", "通用设置"),
        ("permissions", "权限管理"),
        # 记忆管理（2026-12-16，按《记忆与遗忘》方案 §8 阶段 6）：查看 / 编辑 / 删除 /
        # 恢复已遗忘的记忆 / 重新打开被熔断的注入；实现在 `app/ui/panels/memory.py`。
        ("memory", "记忆管理"),
    )
    # 记忆管理页左侧下拉子菜单（2026-12-20）：三者不是三个页面，而是同一页里的三个
    # 滚动分区（由 `MemoryPanel.SECTIONS` 保持一致，顺序即页面从上到下的顺序）。
    MEMORY_SECTIONS = (
        ("memory", "记忆"),
        ("organize", "整理"),
        ("forget", "遗忘"),
    )

    # ---- 左栏三态：角色区 / 管理导航 / 设置导航（真值只有 _left_mode 一个字符串）----
    LEFT_MODE_ROLE = "role"
    LEFT_MODE_MANAGE = "manage"
    LEFT_MODE_SETTINGS = "settings"
    LEFT_MODES = (LEFT_MODE_ROLE, LEFT_MODE_MANAGE, LEFT_MODE_SETTINGS)

    # 左栏底色只有两种：角色区白底 → 导航页浅蓝 #C7E1FB（比顶部标题栏 #2F74BF 浅，做区分）
    LEFT_BG_ROLE = (255, 255, 255)
    LEFT_BG_SETTINGS = (199, 225, 251)
    LEFT_SLIDE = 20      # 左栏内容「从左向右平移」的入场距离
    RIGHT_SLIDE = 20     # 右栏内容「自上而下平移」的入场距离（全场景统一）

    # ---- 提示区（2026-10-02 改口径：白名单常显一行 + 启动时一次语音一行）----

    NOTICE_ROW_H = 30           # 每一行的高度（沿用 design.md §4.20 那一档）
    NOTICE_MIN_W = 22           # ✕ 按钮的点击框（视觉上是 16px 的字）
    NOTICE_TOP_FALLBACK = 48    # 取不到标题栏高度时的兜底（= `_build_titlebar` 的固定高）
    # ★阴影（第五批用户口径「要加点阴影」→ ★★第六批用户点「把阴影改得更淡一点」）：
    #   不给它影子的话，"浮在上面"这件事在浅蓝底 + 白底之间根本看不出来 —— 看起来就是一条
    #   普通的分隔条；但它现在**正压在下方内容上**（浮层就是这么来的），太重会像一道脏边。
    #   真机抓像素（860 宽，沿提示区底边那条竖线取第一格，背景白）：
    #     α=70 ⇒ `#C5CCD5`（ΔR 58）/ α=50 ⇒ `#D6DAE1`(41) / **α=45 ⇒ `#DADDE3`(37)** /
    #     α=40 ⇒ `#DDE1E7`(34) / α=34 ⇒ `#E2E5EA`(28)。
    #   取 45 —— 比原来淡约 1/3，仍能一眼看出「这是一层浮在上面的东西」。
    #   ⚠️别调回 70，也别一路淡到看不见（那等于把第五批那条改动白做）。
    NOTICE_SHADOW_BLUR = 16
    NOTICE_SHADOW_DY = 4
    NOTICE_SHADOW_RGBA = (15, 42, 80, 45)   # 深蓝黑、α≈18%：与主色调同族，不用纯黑的灰
    # ★重画「提示区那条」时向外多带的量（★2026-10-07 用户点二）：阴影是画在控件**几何之外**
    #   的（blur + dy），不带它，提示区收起来之后底下会留着半截影子。
    #   取 blur + dy + 8 = 28 —— 多带几像素只是多画几条线，不会画错。
    NOTICE_REPAINT_PAD = 28


# Preserve the historical class-dictionary contract: tests and callers inspect
# MainWindow.__dict__ for properties / methods that originally lived on MainWindow.
# Implementations stay in the mixins (same function objects, zero-arg super() still binds
# to the defining mixin), while the composite exposes them directly in its own namespace.
for _mixin in (MainWindowCoreMixin, MainWindowNavMixin, MainWindowActionsMixin, MainWindowStateMixin):
    for _name, _value in vars(_mixin).items():
        if not _name.startswith("__") and _name not in MainWindow.__dict__:
            setattr(MainWindow, _name, _value)
del _mixin, _name, _value
