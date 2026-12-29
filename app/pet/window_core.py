# -*- coding: utf-8 -*-
"""Verbatim PetWindowCoreMixin methods for PetWindow."""
from .geometry import *

from .bubble import _PetBubble
from .toast import _PetToast
from .overlays import _PatPatOverlay, _ThinkingOverlay
from .menu import _MenuPopup
from ..ui.widgets.volume import _VolumeBar, _VolumeIcon

class PetWindowCoreMixin:
    def __init__(self, pet_dir: Path, width: int = 300, height: int = 500):
        super().__init__()
        self.pet_dir = Path(pet_dir)
        self._frames = {}
        self._state = "idle"
        self._index = 0
        self._play_frames = []  # 当前正在播放的帧列表（speaking 时是随机选中的一类）
        self._roles = []  # [(显示名, key)]
        self._current_key = None
        self._on_switch = lambda key: None
        self._on_home = lambda: None
        self._on_settings = lambda: None
        self._on_quit = lambda: None
        self._on_volume = lambda v: None
        self._on_mute = lambda m: None
        self._fallback_w = width
        self._fallback_h = height
        self._base_w = width
        self._base_h = height
        self._muted = False
        self._volume_before_mute = 0.5
        # 防遮挡形态：`_power_save` = 当前是否处于防遮挡态；`_ps_pixmap` = 那张扁平贴图（懒加载）。
        self._power_save = False
        self._ps_pixmap = None
        self._ps_scanned = False
        self._ps_anim = None
        self._ps_swapped = False
        self._ps_from_w = self._ps_from_h = 0
        self._ps_mid_w = self._ps_mid_h = 0
        self._ps_to_w = self._ps_to_h = 0
        self._ps_bottom = 0
        self._normal_w = width
        self._normal_h = height
        self._on_power_save = lambda on: None
        # 聊天气泡（静音模式 + 主界面关闭时才出现）：独立顶层窗，跟随贴图位置
        self._bubble = _PetBubble()
        # 状态提示气泡（贴图**正上方**的「待机中… / 休眠中 / 已唤醒」）：同样是独立顶层窗。
        # 它只看状态，不看静音模式、也不看主界面开不开（见 design.md 4.17）。
        self._toast = _PetToast()
        # 「显示聊天气泡」的检验开关（★2026-09-28：右键菜单那一行已**下架**，开关本身保留）：
        # 开着时气泡被**钉住**（`hide_bubble()` 空操作），用来不必先开静音模式 + 关主界面
        # 就能核对外观 / 高度 / 让位（design.md 4.10）。
        self._bubble_preview = False
        self._on_bubble_preview = lambda on: None

        # ---- patpat 模式（左键抚摸）----
        # 状态 + 叠加窗 + 音效。叠加窗是**独立顶层窗**（与气泡 / 状态提示同款）——
        # 防遮挡态下那只手会高出贴图窗口的顶边，做子控件会被父窗裁掉（见 `_PatPatOverlay`）。
        self._patpat = False
        self._on_patpat = lambda on: None
        # 左键点击贴图（不是拖动）时的回调 —— 实时视觉用它记录「用户有互动」
        self._on_click = lambda: None
        self._patpat_ov = _PatPatOverlay()
        # ★★两套音效、各连一个目录、**互不影响**（二十二改）：
        #   `_patpat_audio` → `voices/patpat/`（模式**开着**用，`if with_hand` 那支）；
        #   `_normal_pet_audio` → `voices/normal_pet/`（模式**关着**用，`elif not self._patpat` 那支）。
        # 两个**独立实例**（各自一份 `_cache` / `_player`）⇒ 播一套绝不碰另一套的素材。
        # 目录都由 main.py 注入 —— pet.py 不认识项目根。
        self._patpat_audio = PatPatSound()
        self._normal_pet_audio = PatPatSound()
        self._patpat_frames = ()
        self._patpat_scanned = False
        # 「抬起 → 下压 → 抬起」与「收窗」用**实例**定时器：`QTimer.singleShot()` 返回 None，取消不掉，
        # 而连点必须能把上一轮掐掉再重播。★`_patpat_swap_timer` 一轮里要**响两次**（见 `_patpat_step`）。
        self._patpat_step = 0          # 0=没在放 / 1=已显示抬起 / 2=已显示下压 / 3=已回到抬起
        self._patpat_swap_timer = QTimer(self)
        self._patpat_swap_timer.setSingleShot(True)
        self._patpat_swap_timer.timeout.connect(self._patpat_swap)
        self._patpat_end_timer = QTimer(self)
        self._patpat_end_timer.setSingleShot(True)
        self._patpat_end_timer.timeout.connect(self._patpat_hide)
        # 角色贴图的形变（十九改；二十改起**按形态分两套量**：站姿 35/每侧12、防遮挡态 20/每侧8）：
        # 进度 0..1，由 `_patpat_sq_anim` 平滑驱动。
        # `_patpat_sq_base` = **形变前**的 (x, y, w, h)，还原时逐像素写回。
        self._patpat_sq = 0.0
        self._patpat_sq_anim = None
        self._patpat_sq_base = None
        # 左键「点击」与「拖动」的区分：按下记起点，位移超过 `PATPAT_CLICK_SLOP` 就判成拖动
        # （**拖动只挪位置、不形变** —— 少了这一条，每次拖完松手都会压一下）。
        self._press_pos = None
        self._press_moved = False

        # ---- 思考气泡（**第二款气泡**，2026-09-21）----
        # 非 patpat 模式单击贴图 → 除了形变 + `voices/normal_pet/`，旁边再依次淡入三帧
        # `assets/icon/thinking_0/1/2.png`（各 100ms）→ 停留 1s → 淡出，里面放一句随机内容。
        # 规格见 `app/thinking.py`。独立顶层窗；锚点走 `bubble_anchor`（**与聊天气泡同一个贴合点**）。
        self._thinking_ov = _ThinkingOverlay(anchor_of=self._thinking_anchor_of)
        self._thinking_pm = None          # 三帧 QPixmap（懒加载，缺素材 → `[]`）
        # 内容池（每轮随机抽一句）：由 `main.py` 用 `set_thinking_api()` 注入**当前 API**，
        # 桌宠据此判「第一类内容（余额 / 峰谷）显不显示」= 只有 deepseek 才显示。
        # ★2026-09-27 起第一类只剩 2 句：「今日 Token 用量」按用户要求**整项去掉**（显示不准）。
        self._thinking_api = None
        self._thinking_ov.set_content_provider(self._thinking_content)
        # 缩放比例（贴图显示宽 ÷ 原图宽，爱丽丝 0.5）：也用回调注入 —— 换角色 / 站姿↔防遮挡态
        # 都会改比例，气泡每次来问都是最新的（见 `_ThinkingOverlay.set_scale_provider`）。
        self._thinking_ov.set_scale_provider(self._thinking_ratio)

        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground)

        self._label = QLabel(self)
        self._label.setScaledContents(True)
        self._label.setAlignment(Qt.AlignCenter)
        # 防遮挡变形动画要改「贴图的不透明度」——挂在 label 上（而不是整个窗口），
        # 语义上就是用户说的「贴图不透明度降到 30%」。
        self._label_effect = QGraphicsOpacityEffect(self._label)
        self._label_effect.setOpacity(1.0)
        self._label.setGraphicsEffect(self._label_effect)

        self._timer = QTimer(self)
        self._timer.setInterval(160)
        self._timer.timeout.connect(self._tick)

        # ---- 置顶「入带」看门狗（见本模块顶部 PETS_TOP_BAND_MS 的取证说明）----
        # 只在**判据成立时**才 SetWindowPos —— 正常那 99.9% 的时间它是**零动作**，
        # 所以绝不会把贴图顶到自己的手 / 气泡上面（那套层级是按「谁后 show / raise_」定的）。
        self._top_band_timer = QTimer(self)
        self._top_band_timer.setInterval(PETS_TOP_BAND_MS)
        self._top_band_timer.timeout.connect(self._ensure_topmost_band)

        self._drag = None
        self._dragging = False
        # ---- 桌宠固定（2026-09-22）----
        # 开着 = **不能拖动**（`mouseMoveEvent` 直接返回）；★只锁「拖」—— 单击抚摸 / 思考气泡照旧。
        # 开关在「右键菜单」与「通用设置 → 桌宠调整」两处，两个入口都汇到 `set_locked()`。
        # ⚠️ 这里默认 **False**（= 可拖）：**真值由 main.py 按 cfg 注入**（cfg 里默认 True）。
        #   这样单测里 new 出来的 `PetWindow` 不注入也能照常拖动 —— 老用例（拖动 / 点击分界）不用动。
        self._locked = False
        self._on_lock = lambda on: None
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

        # 音量：**值存在这里**（0.0~1.0），UI 在右键菜单最顶端那条音量条上 —— 那是每次开菜单
        # 现造的（见 `_build_menu`）。2026-09-19 起单击贴图不再弹出音量条。
        self._volume = 0.5
        self._bar = None            # 当前开着的菜单里那条音量条（菜单关掉即清）
        self._switch_menu = None    # 「切换」子菜单：**长驻一份**（淡入淡出 / 宽限计时都挂在它身上）
        self._active_menu = None    # 当前开着的右键弹窗（置顶扫描时要把它当「自己人」跳过）
        self._menu_open = False    # 菜单正开着（防重入）：True 时再右键直接忽略

        self.set_state("idle")
        self._resize_to_frame()

    # ---- 置顶带（Windows） ----
    def _owned_windows(self):
        """本桌宠会显示的兄弟顶层窗（气泡 / 提示 / 手 / 思考气泡 / 菜单）。

        置顶扫描靠这份清单建「自己人 HWND 集合」；**不按 exstyle 猜**，因为别的软件的
        工具窗也带 `WS_EX_TOOLWINDOW`，猜会把真正的遮挡漏掉。
        """
        roots = (
            self,
            getattr(self, "_bubble", None),
            getattr(self, "_toast", None),
            getattr(self, "_patpat_ov", None),
            getattr(self, "_thinking_ov", None),
            getattr(self, "_switch_menu", None),
            getattr(self, "_active_menu", None),
        )
        out = []
        for root in roots:
            if root is None:
                continue
            out.append(root)
            try:
                out.extend(child for child in root.findChildren(QWidget) if child.isWindow())
            except Exception:            # noqa: BLE001 —— 窗口正销毁时取子控件可能失败
                LOG.debug("枚举销毁中的子窗口失败已忽略", exc_info=True)
        return out

    def _self_window_hwnds(self):
        """当前属于桌宠自己的原生窗口句柄集合（置顶判据唯一认可的自家人名单）。"""
        hwnds = set()
        for widget in self._owned_windows():
            hwnd = _hwnd_of(widget)
            if hwnd:
                hwnds.add(int(hwnd))
        return hwnds

    def _raise_own_windows(self):
        """把自己可见的气泡 / 手 / 提示 / 菜单重新抬回贴图之上。

        `SetWindowPos(HWND_TOPMOST)` 会把贴图推到整条置顶带的最前面；若不补这一手，
        「手盖在贴图上」「气泡贴着贴图」那套设计会在一次抢顶之后反过来。
        """
        for widget in self._owned_windows():
            if widget is self:
                continue
            try:
                if widget.isVisible():
                    widget.raise_()
            except Exception:            # noqa: BLE001 —— 同上：销毁中的窗口直接跳过
                LOG.debug("抬升正在销毁的自有窗口失败已忽略", exc_info=True)

    def _top_band_interval(self) -> int:
        """看门狗周期：防遮挡态贴图很矮、容易被盖，必须比常规更勤地抢回置顶。"""
        return PETS_TOP_BAND_PS_MS if self._power_save else PETS_TOP_BAND_MS

    def _ensure_topmost_band(self, force: bool = False) -> bool:
        """把桌宠**真正推进置顶带**；返回是否动作了。

        ⚠️ 只在**判据成立**（`topmost_out_of_band`）或 `force` 时才动：
        无条件 `SetWindowPos(HWND_TOPMOST)` 会把贴图顶到**自己的手 / 气泡上面**，
        而「手盖在贴图之上」「气泡贴着贴图」是设计（见 `_PatPatOverlay.show_at`）。
        判据只按 `_self_window_hwnds()` 给出的明确 HWND 集合排除自家兄弟窗；不能按
        `WS_EX_TOOLWINDOW` 猜，否则别的软件的工具窗会被漏判成遮挡。

        `force=True` 用于**刚 `show()` 完**的那一拍：此刻窗口可能还没入带、z 链也还没稳定，
        直接推一次最省事（同机实测：推完上方可见窗立刻清空）。

        ⚠️ `not _HAS_WIN32` 那句**读的是模块级全局**（不是常量快照）—— 这样测试注入假 user32
        时把它一并改掉，就能把「判据 + 动作」这条链在离屏下整条跑通（2026-09-21 实测：
        这句拦在前面会让所有行动层断言变成「0 次调用」的假绿）。
        """
        if not _HAS_WIN32:
            return False
        hwnd = _hwnd_of(self)
        if not hwnd:
            return False
        self_hwnds = self._self_window_hwnds()
        if not force and not topmost_out_of_band(hwnd, self_hwnds):
            return False
        ok = _win_set_topmost(hwnd)
        if ok:
            self._raise_own_windows()
        else:
            LOG.warning("置顶入带失败：%s", _window_diagnostic(hwnd))
        return ok

    def ensure_topmost_band(self, force: bool = True) -> bool:
        """对外入口：把桌宠推进置顶带（`main.py` 在 `show()` 后补一次）。

        默认 `force=True` —— 调用方（启动流程）此刻并不关心它有没有掉带，
        只在「窗口刚显示出来」这个容易漏入带的时刻推一把。
        """
        return self._ensure_topmost_band(force=force)

    def showEvent(self, e):  # noqa: N802 (Qt 命名)
        """每次「真正显出来」都启动看门狗，并立刻兜一次（登录自启那条路最容易漏入带）。"""
        super().showEvent(e)
        if _HAS_WIN32:
            self._ensure_topmost_band(force=True)
            self._top_band_timer.start()

    # ---- 对外接口 ----
    def set_roles(self, roles):
        self._roles = list(roles)

    def set_current_role(self, key):
        self._current_key = key

    def set_thinking_api_provider(self, fn):
        """注入「当前 API」的**取值回调**（主程序传 `lambda: get_current_api(cfg)`）。

        第二款气泡据此判「第一类内容（余额 / 峰谷）显不显示」——
        用户口径「仅在使用的 api 为 deepseek 模型时会显示」，判据是 `app.stats.is_deepseek`。

        ★为什么要**回调**而不是记一份快照：切 API 的入口在设置界面里有好几处，靠「每切一次
        都记得通知桌宠」迟早漏一处，气泡就会拿着旧 API 的余额不放；这里每次要用时**现读**，
        天然不会过期。
        """
        self._thinking_api = fn or (lambda: None)

    def current_api(self):
        """此刻的 API 配置（经 `set_thinking_api_provider` 注入的回调拿）；拿不到 ⇒ `None`。"""
        fn = self._thinking_api
        if not callable(fn):
            return None
        try:
            return fn()
        except Exception:  # noqa: BLE001
            # 取值出错最多让第一类内容不显示，不能把「点一下贴图」整个带崩。
            return None

    def set_on_switch(self, cb):
        self._on_switch = cb or (lambda key: None)

    def set_on_home(self, cb):
        """右键菜单「主界面」的回调：打开主窗口并切到聊天界面。"""
        self._on_home = cb or (lambda: None)

    def set_on_settings(self, cb):
        """右键菜单「设置」的回调：打开主窗口并切到设置界面。"""
        self._on_settings = cb or (lambda: None)

    def set_on_quit(self, cb):
        self._on_quit = cb or (lambda: None)

    def set_on_volume(self, cb):
        """设置音量变化回调，参数为 0.0~1.0。"""
        self._on_volume = cb or (lambda v: None)

    def set_volume(self, v, muted=None):
        """设置音量（0.0~1.0），**不触发回调**；`muted` 给定时顺带把静音态也记下来。

        音量条控件是「每次开菜单现造」的，所以值存在 `self._volume` 里、造控件时按它初始化；
        菜单正开着的话顺手把那条也拨过去（**「通用设置 → 音量」那一行改音量走的就是这条路**，
        见 `main.py::on_volume_changed` → `win.sync_volume()`）。
        """
        self._volume = max(0.0, min(1.0, float(v)))
        if muted is not None:
            self._muted = bool(muted)
        bar = self._live_bar()
        if bar is not None:
            bar.sync(self._volume, muted=muted)

    def _live_bar(self):
        """当前菜单里那条音量条；菜单已销毁（C++ 对象没了）时返回 None 并清引用。"""
        bar = self._bar
        if bar is None:
            return None
        try:
            bar.isVisible()
        except RuntimeError:
            self._bar = None
            return None
        return bar

    def set_on_mute(self, cb):
        """设置静音状态变化回调，参数为 bool。"""
        self._on_mute = cb or (lambda m: None)

    def set_on_power_save(self, cb):
        """设置防遮挡形态切换回调，参数为 bool（**真的发生切换时**才回调一次）。

        主程序用它落一条系统消息 —— 语音入口和右键菜单入口都会走到，所以提示不会漏、
        也不会重。
        """
        self._on_power_save = cb or (lambda on: None)

    def is_power_save(self) -> bool:
        """当前是否处于防遮挡形态。"""
        return self._power_save

    def set_on_bubble_preview(self, cb):
        """设置「显示聊天气泡」（检验开关）的回调，参数为 bool。

        真正把气泡叫出来 / 收起来的是主程序（它才知道要写什么预览文字），
        这里只记状态 + 回调一次 —— 与防遮挡形态同一套写法。
        """
        self._on_bubble_preview = cb or (lambda on: None)

    def set_bubble_preview(self, on: bool) -> bool:
        """把气泡钉住（检验用）：开着时 `hide_bubble()` 一律空操作。

        ⚠️ 顺序不能反：**先**置位、**后**回调 —— 关掉开关时主程序要在回调里调
        `hide_bubble()`，那一次必须能真的收起来（旗标已经是 False 了）。
        """
        on = bool(on)
        self._bubble_preview = on
        self._on_bubble_preview(on)
        return on

    def toggle_bubble_preview(self) -> bool:
        """反转检验开关（右键菜单点一下）。"""
        return self.set_bubble_preview(not self._bubble_preview)

    def is_bubble_preview(self) -> bool:
        """检验开关是否开着。"""
        return self._bubble_preview

    # ---- 桌宠固定（2026-09-22）----
    # 用户口径：① 通用设置「桌宠调整」里一个滑块，**默认打开固定**、开着时贴图**不能被拖动**，
    #   关掉后可拖（原来默认就是可拖）；② 右键菜单里也要能开关。两处都汇到 `set_locked()`。
    # ★只锁「拖动」：`mousePressEvent` 照常记起点、`mouseReleaseEvent` 照常判「点击」——
    #   抚摸（`_patpat_play`）与思考气泡一个都不受影响（用户口径只说「不会被拖动」）。

    def set_on_lock(self, cb):
        """设置「桌宠固定」切换回调，参数为 bool（**真的发生切换时**才回调一次）。

        与 `set_on_patpat` 同一套写法：主程序用它弹提示 + 同步设置页那一行 ——
        右键菜单与通用设置两个入口都会走到，所以提示不会漏、也不会重。
        """
        self._on_lock = cb or (lambda on: None)

    def is_locked(self) -> bool:
        """贴图当前是否被固定（= 不可拖动）。"""
        return self._locked

    def set_locked(self, on: bool) -> bool:
        """开 / 关「桌宠固定」。返回**是否真的发生了切换**。

        ★实现上就只是一个旗标：被锁的**只有 `mouseMoveEvent` 里那句 `self.move(...)`**。
        所以这里不用管「切换的一瞬间手正按着」—— 置位后下一次 `mouseMoveEvent` 起
        `move()` 就不走了，**连拖动中途锁上也是立刻生效**（不会拖到松手为止）。
        """
        on = bool(on)
        if on == self._locked:
            return False
        self._locked = on
        self._on_lock(on)
        return True

    def toggle_locked(self) -> bool:
        """反转「桌宠固定」（右键菜单点一下）。"""
        return self.set_locked(not self._locked)

    # ---- patpat 模式（左键摸贴图）----
    # 规格见 design.md 4.10 / docs/02 §18。**与其他模式互不冲突**（用户口径「可直接打开」）：
    # 防遮挡态、静音模式、睡下，全都能同时开着 —— 它不改角色贴图的尺寸（形变只在点的那一下、到点弹回）。
    # ★二十一改：模式开了 = 「叠那只手 + 出声」；模式关着单击**照样形变**（只是没有手、没有声音）。

    def set_on_patpat(self, cb):
        """设置 patpat 模式切换回调，参数为 bool（**真的发生切换时**才回调一次）。

        主程序用它弹提示（「patpat模式启动 / 关闭」）并同步设置页那一行 ——
        右键菜单与通用设置两个入口都会走到，所以提示不会漏、也不会重。
        """
        self._on_patpat = cb or (lambda on: None)

    def set_on_click(self, cb):
        """左键点击贴图（用位移判过：不是拖动）时的回调，无参数（2026-12-17 视觉方案）。"""
        self._on_click = cb or (lambda: None)

    def is_patpat(self) -> bool:
        """patpat 模式是否开着。"""
        return self._patpat

    def set_patpat(self, on: bool) -> bool:
        """开 / 关 patpat 模式。返回**是否真的发生了切换**。

        ⚠️ 与防遮挡形态（`set_power_save`）不同：这里**不做素材门禁** ——
        `pet/patpat/` 缺图时也照样能把模式打开（用户口径「可直接打开」）。
        ★（二十一改）缺图**不等于「点下去没反应」**：贴图照常形变，只是不叠手、不出声
        （见 `_patpat_play` 的返回值语义）。
        """
        on = bool(on)
        if on == self._patpat:
            return False
        self._patpat = on
        if not on:
            self._patpat_stop()             # 关掉时把正在播的那一轮收干净（别留一只手在屏幕上）
        # 第二款气泡只在**非 patpat 模式**出现 ⇒ 模式一开一关都把它收掉。
        # ⚠️（二十三改）这一句原先在 `_patpat_stop()` 里，但那个方法**每次单击**都会走
        #   （`_patpat_play` 第一句），会把连点该续着的气泡误收掉 ⇒ 挪到真正的出口来。
        self._thinking_dismiss()
        self._on_patpat(on)
        return True

    def toggle_patpat(self) -> bool:
        """反转 patpat 模式（右键菜单点一下）。"""
        return self.set_patpat(not self._patpat)

    def set_patpat_sound_dir(self, sound_dir):
        """摸摸音效的目录（`voices/patpat`）。路径由 main.py 注入 —— pet.py 不认识项目根。"""
        self._patpat_audio.set_dir(sound_dir)

    def set_normal_pet_sound_dir(self, sound_dir):
        """★（二十二改）非模式单击音效的目录（`voices/normal_pet`）。

        与 `set_patpat_sound_dir` **各管各的**（两个独立实例）—— 两套音效互不影响、相互独立。
        """
        self._normal_pet_audio.set_dir(sound_dir)

    def _patpat_pixmaps(self):
        """`(抬起, 下压)` 两张 QPixmap；该角色旁边没有 `patpat/` 或缺一张 → `()`。

        只扫一次（换角色时在 `set_pet_dir` 里作废重扫）。
        """
        if not self._patpat_scanned:
            self._patpat_scanned = True
            pair = patpat_frames(self.pet_dir)
            loaded = []
            for path in (pair or ()):
                pm = QPixmap(str(path))
                if not pm.isNull():
                    loaded.append(pm)
            # 两张都得在：只算一张的话「抬起 → 下压」就无从谈起（当成没有素材）
            self._patpat_frames = tuple(loaded) if len(loaded) == 2 else ()
        return self._patpat_frames

    def _patpat_scale(self) -> float:
        """叠加图的缩放系数 = **角色贴图自己那一个**（显示宽 ÷ 原图宽）。

        用户口径「两张图片的显示尺寸与角色一样要进行比例缩放」：
        爱丽丝原图 300×500 → 显示 150×250 ⇒ ×0.5 → 摸摸图 300×225 显示 **150×113**；
        艾莲原图 256×256 → 显示 250×250 ⇒ ×0.9766 → **293×220**。

        ⚠️ 用**站姿**宽（`_normal_w`）而不是当前窗口宽：防遮挡态下贴图被压扁，
        但那只手不该跟着缩小 —— 用户给防遮挡态单独指定了落点，说明手的大小是**不变的**。
        """
        for state in STATES:
            frames = [pm for pm in self._frames_for(state) if not pm.isNull()]
            if frames and frames[0].width() > 0:
                return (self._normal_w or self._fallback_w) / frames[0].width()
        return 1.0

    def _patpat_size(self):
        """叠加图的显示尺寸 `(w, h)`；没素材 → `None`。"""
        pms = self._patpat_pixmaps()
        if not pms:
            return None
        return patpat_size(pms[0].width(), pms[0].height(), self._patpat_scale())

    def _patpat_scaled(self, pm, size):
        """按算好的尺寸缩放这一帧。

        ⚠️ 用 `IgnoreAspectRatio` 是**故意**的：`size` 本来就是按原图比例算出来的，
        再让 Qt 「保持比例」反而会在取整后多留 1px 透明边（真机 `scaled()` 的取整方向与
        我们算的不一定一致）。
        """
        return pm.scaled(size[0], size[1], Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
