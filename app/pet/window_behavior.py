# -*- coding: utf-8 -*-
"""Verbatim PetWindowBehaviorMixin methods for PetWindow."""
from .geometry import *

from .bubble import _PetBubble
from .toast import _PetToast
from .overlays import _PatPatOverlay, _ThinkingOverlay
from .menu import _MenuPopup
from ..ui.widgets.volume import _VolumeBar, _VolumeIcon

class PetWindowBehaviorMixin:

    def _patpat_play(self):
        """左键「点一下」贴图：抬起 50ms → 下压 150ms → 抬起 100ms → 收手；贴图形变**全程都跑**。

        返回值 = 这一轮**有没有叠那只手**：

        - patpat 模式**开着**且找得到手图 → `True`（额外叠手 + 随机播一段 `voices/patpat/`）；
        - patpat 模式**开着**但缺手图 → `False`（**只有贴图形变**，不叠手、**一声不出**）；
        - patpat 模式**关着** → `False`（**只有贴图形变**，不叠手，但 ★二十二改起播
          `voices/normal_pet/`）。

        ★★（二十一改）**各情形共用同一条时间线**：三帧时长、形变量、80ms 平滑、底边基准、
        还原精度**完全一致** —— 「模式」这一档开关只管「有没有那只手 + **出哪一套声**」，
        **不管形变**（用户口径见 design.md 4.10 / docs/02 §18.8）。

        ★★（二十二改）**一次点击只响一套、两套互不影响**：
        - `if with_hand:` → 播 `_patpat_audio`（`voices/patpat/`）；
        - `elif not self._patpat:` → 播 `_normal_pet_audio`（`voices/normal_pet/`）。
        ⚠️★必须是 **`elif not self._patpat`** 而**不是 `else`**：模式**开着但缺手图**时
        （`with_hand=False` 且 `self._patpat=True`）要**两套都不播**（用户口径「缺手图时不播」）。
        两个分支互斥，所以永远不可能一次响两套；两套是**两个独立实例**，也不会互相顶班。

        ★**连点 = 截断重播**（二十改明确成硬承诺）：第一句就是 `_patpat_stop()` ——
        它把上一轮的**两个定时器、贴图形变、那只手、以及正在播的那一套音效**一起掐掉，然后才
        重新显示第 0 帧、重新定位、重新播音效、重新起表。所以连点既**不会叠加**，
        也不会残留「上一轮的影子」或「上一段音效还在响」；**不开模式时同样截断**
        （形变不会叠起来、也不会残留半途几何）。

        ⚠️★**这里不许加「模式没开就早退」的门**（二十改那版是 `if not self._patpat: return False`）——
        加了就等于把「不开模式也要形变」这条需求整个吞掉。`smoke_pet` 有反向断言盯着。
        ⚠️★（二十二改）下面那处 `elif not self._patpat:` 只是**选音效**、**里面没有 `return`**，
        跟上面那条反向断言（查的是「以 `_patpat` 为条件的**提前返回**」）不冲突。
        """
        self._patpat_stop()
        hand = self._patpat_pixmaps() if self._patpat else []
        size = self._patpat_size() if hand else None
        with_hand = size is not None
        if with_hand:
            self._patpat_ov.set_pixmap(self._patpat_scaled(hand[PATPAT_SEQ[0]], size),
                                       index=PATPAT_SEQ[0])
            self._patpat_ov.show_at(
                patpat_pos(self._sprite_rect(), size[0], size[1], power_save=self._power_save)
            )
            self._patpat_audio.play()
            # 手亮着这几百毫秒里贴图被它压着，掉带的窗口随便一激活就把「手+贴图」一起盖住 ——
            # 这段时间把置顶看门狗调快一点（收手后再调回去）。
            self._top_band_timer.setInterval(PETS_TOP_BAND_PS_MS)
        elif not self._patpat:
            # ★二十二改：非模式单击 → 只响 `voices/normal_pet/` 那一套（没有素材时 play() 自己空转）。
            #   模式**开着但缺手图**这里不会进（`self._patpat` 为真）⇒ 那一档**一声不出**。
            self._normal_pet_audio.play()
        # ⚠️ 两个定时器**必须无条件起表**（形变靠它们推；被 `if` 包起来就没形变了）——
        #    结构层有「必须在函数体顶层」的断言钉着。
        self._patpat_step = 1
        self._patpat_swap_timer.start(PATPAT_F1_MS)
        self._patpat_end_timer.start(PATPAT_TOTAL_MS)
        return with_hand

    def _patpat_frame(self, idx: int):
        """把那只手切到第 `idx` 张图；**没有手在显示时是空操作**。

        ★（二十一改）为什么单独抽出来：换帧原本和形变推进挤在 `_patpat_swap()` 里，
        而那一版开头有一道 `not self._patpat_ov.is_shown()` 的守卫 —— 它会把
        「不开模式单击」的形变**一并挡掉**。现在守卫只留在这个「只管换帧」的小函数里，
        形变推进在 `_patpat_swap()` 里无条件执行。
        """
        if not self._patpat_ov.is_shown():
            return
        pms = self._patpat_pixmaps()
        size = self._patpat_size()
        if len(pms) < 2 or size is None:
            return
        self._patpat_ov.set_pixmap(self._patpat_scaled(pms[idx], size), index=idx)

    def _patpat_swap(self):
        """到点换帧（一轮里要响**两次**，靠 `_patpat_step` 认第几次）。

        - 第一次（`PATPAT_F1_MS`）：抬起 → 下压，**同时角色贴图开始压扁**；
        - 第二次（再过 `PATPAT_F2_MS`）：下压 → 抬起（第 3 帧还是第 1 张图），形变弹回原形。

        ⚠️★（二十一改）**两道推进在这里无条件执行**，换帧才走 `_patpat_frame()` ——
        这个函数里**不许**出现 `is_shown`（否则「不开模式单击」没有形变）。
        """
        if self._patpat_step == 1:
            self._patpat_frame(PATPAT_SEQ[1])
            self._patpat_squash_to(1.0)          # 压下去 —— 只在「下压」这一帧
            self._patpat_step = 2
            self._patpat_swap_timer.start(PATPAT_F2_MS)
        else:
            self._patpat_frame(PATPAT_SEQ[2])
            self._patpat_squash_to(0.0)          # 抬起来 → 弹回原形
            self._patpat_step = 3

    def _patpat_hide(self):
        """到点收手：收掉那只手，并把贴图的形变**兜底还原**一次。

        正常时序里形变在「抬起」帧（t=200 起 80ms）就弹完了；这里再还一次是兜底 ——
        万一以后把帧时长调得比形变还短，也不会留下一个永久被压扁的贴图。
        """
        self._patpat_step = 0
        self._patpat_squash_restore()
        self._patpat_ov.hide_now()
        # 手收了回到常规节奏；防遮挡态仍开着时保持 400ms（矮贴图更容易被盖）。
        self._top_band_timer.setInterval(
            PETS_TOP_BAND_PS_MS if self._power_save else PETS_TOP_BAND_MS)

    def _patpat_stop(self):
        """掐掉正在播的那一轮：停两个定时器 + **还原形变** + 收手 + **停音效（两套都停）**。

        ★（二十二改）这里把 **`_patpat_audio` 与 `_normal_pet_audio` 都 `stop()`** —— 它不是
        「择一停」，而是「停下时**把声音全收干净**」，保证任何时刻**最多只有一套在响**
        （连点 / 关模式 / 换角色 / 关窗 / 切防遮挡全走这一条）。
        """
        self._patpat_swap_timer.stop()
        self._patpat_end_timer.stop()
        self._patpat_step = 0
        self._patpat_squash_restore()
        self._patpat_ov.hide_now()
        # 同上：只有防遮挡态没开时才回 1500ms；开着仍用 400ms。
        self._top_band_timer.setInterval(
            PETS_TOP_BAND_PS_MS if self._power_save else PETS_TOP_BAND_MS)
        self._patpat_audio.stop()
        self._normal_pet_audio.stop()
        # ⚠️★**这里不再收思考气泡**（二十三改）：本方法在**每次单击**时都会被
        #   `_patpat_play()` 第一句调到，而思考气泡在连点时要**续着**（每 2s 换一句、
        #   不重放淡入）—— 在这儿收掉会让它闪一下、还逼着下一句立刻重新淡入。
        #   真正要收的四个出口（关模式 / 换角色 / 切防遮挡 / 关窗）各自显式调
        #   `_thinking_dismiss()`，安全网没丢。

    def _thinking_dismiss(self):
        """收掉思考气泡 —— **只在真正的出口**调（单击那条链路故意不调，见 `_patpat_stop`）。"""
        thinking = getattr(self, "_thinking_ov", None)
        if thinking is not None:
            thinking.hide_now()

    # ---- 思考气泡（**第二款气泡**，2026-09-21）----

    def _thinking_anchor_of(self, side, face):
        """思考气泡的锚点 —— **直接复用聊天气泡那一个** `bubble_anchor`。

        用户口径「整体位置与第一款一样」：`_ThinkingOverlay` 只认这个回调，
        所以「同一个贴合点」是**构造上就成立**的，不是在 `app/thinking.py` 里再抄一遍 5/7。
        """
        r = self._sprite_rect()
        return bubble_anchor(r.x(), r.y(), r.width(), r.height(), side=side, face=face)

    def _thinking_pixmaps(self):
        """三帧思考气泡图（`assets/icon/thinking_0/1/2.png`）—— 懒加载，只扫一次。

        缺任何一张 → `[]`（这一击只当没这回事，形变与音效照旧 —— 与「缺手图就不叠手」同口径）。
        """
        if self._thinking_pm is None:
            loaded = []
            for path in thinking_frames(ICONS):
                pm = QPixmap(str(path))
                if not pm.isNull():
                    loaded.append(pm)
            # 三张都得在：少一张就没法「依次淡入」了（当成没有素材）。
            self._thinking_pm = loaded if len(loaded) == len(THINKING_OFFSETS) else []
        return self._thinking_pm

    def _thinking_play(self):
        """非 patpat 模式单击贴图 → 叫出思考气泡；返回这一轮**有没有真的弹**。

        ⚠️★**守卫是「patpat 模式开着就整个不弹」**（用户口径「在**非 patpat 模式**时单击角色贴图」）——
        模式开着那一支由那只手负责，两者不叠。
        ⚠️★**缺素材也返回 `False`**，但**不**影响形变与音效（它们在 `_patpat_play` 里，各管各的）。
        ★是「新一轮」还是「连点续命」由 `_ThinkingOverlay.play()` 按**时间**判 —— 这里不判
        （单击链路上 `_patpat_play()` 并不再收气泡了，但判据仍是时间，见那边的说明）。
        """
        if self._patpat:
            return False
        pms = self._thinking_pixmaps()
        if not pms:
            return False
        # 顺手后台刷一次余额：缓存（60s）没过期时什么都不做，所以连点也不会反复打网络。
        stats.prefetch_balance(self.current_api())
        return self._thinking_ov.play(pms, self._sprite_rect(), self._avail_rect())

    def _thinking_content(self):
        """第二款气泡的内容池（每轮随机抽一句）。

        池子 = **第一类**（余额 / 峰谷倒计时；★只有当前 API 是 deepseek 才进）
             + **第二类**（本角色台词）。组装口径全在 `app/thinking.py::thinking_pool`。

        ★2026-09-27（用户要求「今日 token 用量显示不准确 ⇒ 直接去掉这项显示」）：
        这里**不再**取 `stats.today_tokens()`、也**不再**往 `thinking_pool` 传 `tokens`
        （那个形参已随「今日 Token 用量」整项删除）。
        ⚠️ 底层累计**照旧在跑**（`ai.py` 的用量出口 → `stats.record_tokens`，`main.py` 接线没动），
        删的只是**显示**。
        """
        api = self.current_api()
        deep = stats.is_deepseek(api)
        balance = state = left = None
        if deep:
            balance = stats.cached_balance(api)
            state, left = stats.peak_state()
        return thinking_pool(deepseek=deep, balance=balance,
                             state=state, seconds_left=left, role_key=self._current_key)

    def _sprite_natural_w(self):
        """当前形态贴图的**原图宽**（像素）—— 即素材文件里那张图的宽。

        ⚠️ 走「当前形态」：站姿取状态目录里第一张的原宽，防遮挡态取那张扁平图的原宽。
        ★**不用 `_sprite_rect().width()`**（那是在屏显示宽，是分子不是分母）。
        """
        if self._power_save:
            pm = self._power_save_pixmap()
            if pm is not None and not pm.isNull() and pm.width() > 0:
                return pm.width()
        for state in STATES:
            frames = [pm for pm in self._frames_for(state) if not pm.isNull()]
            if frames and frames[0].width() > 0:
                return frames[0].width()
        return 0

    def _sprite_display_w(self):
        """当前形态贴图在屏幕上的**显示宽**（像素）—— 缩放比例的分子。

        ★用 `_normal_size()` / `_power_save_size()` 这两个**标称**尺寸，而**不是** `_sprite_rect()`：
        拍贴图（patpat 形变）会让窗口实时宽高乱跳，拿实时值当分母的话气泡会跟着抖。
        """
        if self._power_save:
            ps = self._power_save_size()
            if ps is not None:
                return ps[0]
        return self._normal_size()[0]

    def _thinking_ratio(self):
        """思考气泡的等比缩放系数 = **贴图显示宽 ÷ 贴图原图宽**。

        用户口径（2026-09-21 二轮）「贴图在文件夹内的原图尺寸为 300×500，但实际贴图在桌面的
        显示尺寸是按一定比例缩放后再显示的，所以我要求新添加的第二款聊天气泡也要按相同的比例
        进行尺寸的缩小后显示」⇒ 爱丽丝 150/300 = **0.5**（站姿与防遮挡态同值：防遮挡图 300×200、
        显示宽仍是 150）。取不到原宽（0）⇒ 回 1.0，绝不 0。
        """
        nat = self._sprite_natural_w()
        if nat <= 0:
            return 1.0
        return self._sprite_display_w() / float(nat)

    def _thinking_follow(self):
        """贴图动了：思考气泡跟着走（空间不够会翻到另一侧）。"""
        thinking = getattr(self, "_thinking_ov", None)
        if thinking is None or not thinking.is_shown():
            return
        thinking.follow(self._sprite_rect(), self._avail_rect())

    # ---- 思考气泡的探针（冒烟测试用）----

    def is_thinking_shown(self) -> bool:
        """此刻思考气泡是不是正显示着。"""
        return self._thinking_ov.is_shown()

    def thinking_side(self):
        """思考气泡当前朝向（`left` / `right`）。"""
        return self._thinking_ov.side()

    def thinking_face(self):
        """思考气泡当前的尾巴朝向（`down` = 挂在她上边 / `up` = 挂在下边）。"""
        return self._thinking_ov.face()

    def thinking_frame_opacities(self):
        """三帧各自的不透明度（逐帧淡入看这个）。"""
        return self._thinking_ov.frame_opacities()

    def thinking_opacity(self) -> float:
        """整条气泡的不透明度（只有最后的整体淡出会动它）。"""
        return self._thinking_ov.opacity()

    def thinking_scale(self) -> float:
        """气泡当前的等比缩放系数 = 贴图显示宽 ÷ 原图宽（爱丽丝 0.5）。"""
        return self._thinking_ov.scale()

    def thinking_text_opacity(self) -> float:
        """思考气泡里**文字自己**的不透明度（0 = 字还看不见；气泡淡出时它不动）。"""
        return self._thinking_ov.text_opacity()

    def thinking_text_fading(self) -> bool:
        """文字的 100ms 淡入此刻在不在跑（探针）。"""
        return self._thinking_ov.text_fading()

    def thinking_content(self):
        """气泡里此刻那一句 `(kind, 标签, 数值)`；没弹 / 不显示文字 ⇒ `None`。"""
        return self._thinking_ov.content()

    def thinking_switch_running(self) -> bool:
        """连点换句定时器在不在跑（2s 节拍那条）。"""
        return self._thinking_ov.switch_running()

    # ---- 角色贴图的形变（十九改；二十改起分两套量）----

    def _patpat_squash_to(self, target):
        """把贴图的形变进度**平滑**推到 `target`（0 = 原形 / 1 = 压到底）。

        `duration = PATPAT_SQUASH_MS × |目标 − 当前|` —— 半途反向时用的也是「还差多远」，
        所以「压下去」和「弹回来」两段手感一致。
        """
        target = 1.0 if target else 0.0
        span = abs(target - self._patpat_sq)
        if span <= 0:
            return
        if self._patpat_sq_base is None:
            # 第一次形变：把**当时**的几何存下来（还原时逐像素写回）
            self._patpat_sq_base = (self.x(), self.y(), self._base_w, self._base_h)
        if self._patpat_sq_anim is not None:
            self._patpat_sq_anim.stop()
            self._patpat_sq_anim = None
        anim = QVariantAnimation(self)
        anim.setStartValue(float(self._patpat_sq))
        anim.setEndValue(target)
        anim.setDuration(max(1, int(round(PATPAT_SQUASH_MS * span))))
        anim.setEasingCurve(QEasingCurve.OutQuad)
        anim.valueChanged.connect(lambda v: self._patpat_apply_squash(float(v)))
        anim.finished.connect(self._patpat_squash_done)
        self._patpat_sq_anim = anim
        anim.start()

    def _patpat_apply_squash(self, progress):
        """把形变进度画到窗口上：**底边不动**、水平中心不动，只把高度压短、宽度撑宽。

        ⚠️ 靠 `QLabel.setScaledContents(True)` 拉伸 —— 所以**只要改窗口 + 标签的几何**，图就跟着变形
        （防遮挡态的「原地压扁」走的是同一条路，见 `_ps_set_geometry()`）。
        """
        base = self._patpat_sq_base
        if base is None:
            return
        bx, by, bw, bh = base
        # ★按形态取量（二十改）：站姿 35/每侧12、防遮挡态 20/每侧8。`_patpat_sq_base` 记的是**当前形态**的几何，
        # 所以这里必须用**同一个形态**去算 —— 否则「压下去多少」和「顶边下沉多少」会对不上，手会跳。
        w, h = patpat_squash_size(bw, bh, progress, power_save=self._power_save)
        self._patpat_sq = float(progress)
        self.setFixedSize(w, h)
        self.move(bx - (w - bw) // 2, by + bh - h)      # 水平中心不动 + 底边钉住
        self._label.setGeometry(0, 0, w, h)
        self._sync_bubble()

    def _patpat_squash_done(self):
        """形变动画跑完：清掉动画句柄；已经弹回原形的话连基准也一起清掉。"""
        self._patpat_sq_anim = None
        if self._patpat_sq <= 0.0:
            self._patpat_sq_base = None

    def _patpat_squash_restore(self):
        """立刻把形变收干净（停动画 + 逐像素还原几何）。

        连点重播 / 关模式 / 换角色 / 关窗 / 到点收手都走这里 —— 少还一次，贴图就永久变形了。
        """
        if self._patpat_sq_anim is not None:
            self._patpat_sq_anim.stop()
            self._patpat_sq_anim = None
        base = self._patpat_sq_base
        self._patpat_sq = 0.0
        self._patpat_sq_base = None
        if base is None:
            return
        bx, by, bw, bh = base
        self.setFixedSize(bw, bh)
        self.move(bx, by)
        self._label.setGeometry(0, 0, bw, bh)
        self._sync_bubble()

    def _patpat_follow(self):
        """贴图动了 / 变形了：那只手跟着走（只看模式与当前贴图矩形，与别的模式无关）。

        ⚠️ 形变期间**用「无形变」的贴图矩形算落点**，再单独给 y 加上下沉量 —— 否则
        `sprite.x()` 会跟着窗口左边界左移（站姿 12px / 防遮挡态 8px），手就**横着挪一下**了（用户口径
        「除高度随着下层贴图往下降之外不要有其他改变」）。
        """
        if not self._patpat_ov.is_shown():
            return
        size = self._patpat_size()
        if size is None:
            return
        rect = self._sprite_rect()
        drop = 0
        if self._patpat_sq > 0 and self._patpat_sq_base is not None:
            bx, by, bw, bh = self._patpat_sq_base
            rect = QRect(bx, by, bw, bh)
            drop = patpat_squash_drop(self._patpat_sq, power_save=self._power_save)
        pos = patpat_pos(rect, size[0], size[1], power_save=self._power_save)
        self._patpat_ov.move_to((pos[0], pos[1] + drop))

    def is_patpat_playing(self) -> bool:
        """此刻**那只手**是不是正显示着（冒烟测试用）。

        ⚠️（二十一改）**它只回答「有没有手」**：不开模式单击时形变照跑，但这里恒 `False`。
        要问「此刻是不是正被点着」请看 `patpat_step()` / `patpat_squash_progress()`。
        """
        return self._patpat_ov.is_shown()

    def patpat_overlay_pixmap(self) -> QPixmap:
        """此刻那只手画的是哪一帧（抬起 / 下压），冒烟测试用。"""
        return self._patpat_ov.pixmap()

    def patpat_overlay_index(self) -> int:
        """此刻是第几帧（`0` = 抬起、`1` = 下压、`-1` = 还没放过）—— 冒烟测试用。"""
        return self._patpat_ov.frame_index()

    def patpat_step(self) -> int:
        """一轮走到第几步（0=没在放 / 1=抬起 / 2=下压 / 3=又回到抬起）。

        ⚠️ 帧序号认不出第 1 帧和第 3 帧（**同一张图**），要区分这一步只能看它。
        ★（二十一改）它**与模式无关**：不开模式单击时照样置位 —— 所以
        `patpat_step() != 0` 就是「**此刻正在被点 / 被摸**」，第二款聊天气泡将来用这个联动。
        """
        return self._patpat_step

    def patpat_squash_progress(self) -> float:
        """当前形变进度（0=原形 / 1=压到底）—— 冒烟测试用，也是气泡联动的口子。"""
        return float(self._patpat_sq)

    # ---- 聊天气泡（出现条件由 main.show_pet_bubble 判定，这里只管画）----

    def show_bubble(self, text, segments=None, total_ms=None) -> bool:
        """在这一轮回复开始时把气泡叫出来，内容是这句中文全文。空文本不显示。

        `segments`：可选的「分次输出」分段（见 `_PetBubble.show_text`）——
        给了它，气泡就按这些段分页（口癖会单独占一页）。
        `total_ms`：本轮总时长（阅读节拍 + 段间停顿，见 `bubble_page_dwells`）——
        给了它，气泡的**总时长**就与本轮同源（`rev71`）。
        """
        text = str(text or "").strip()
        if not text:
            return False
        self._bubble.show_text(text, self._sprite_rect(), self._avail_rect(),
                               segments=segments, total_ms=total_ms)
        return True

    def hide_bubble_when_done(self):
        """「这一轮说完了」→ 等气泡把**这一页（以及后面没翻到的页）**停够再淡出。

        分工（用户 2026-10-17 口径）：
        · 这一轮自然说完 ⇒ 用这里（最后一页不许刚露头就消失）；
        · 强制收起（睡下 / 新一轮 / 预览关掉）⇒ 仍用 `hide_bubble()`（立即淡出）；
          **切回聊天界面不是强制收起**（2026-11-16）：已显示的这一轮保留到自然结束。
        **检验开关开着时同样是空操作**（与 `hide_bubble()` 一致）。
        """
        if self._bubble_preview:
            return
        self._bubble.hide_when_done()

    def hide_bubble(self):
        """淡出气泡（当前没显示时是空操作）。

        **检验开关开着时这里是空操作** —— 那个开关的语义就是「把气泡钉住」：
        main.py 里的自动收起点全都调它，拦在这一道就不用逐处改、也不会漏改一处。
        """
        if self._bubble_preview:
            return
        self._bubble.hide_animated()

    def is_bubble_visible(self) -> bool:
        """气泡是否正在显示（淡出过程中仍算显示）。"""
        return self._bubble.is_shown()

    def set_bubble_done_cb(self, cb):
        """气泡**真正收完**（淡出结束）时回调 —— main 用它把「切回聆听」延后。"""
        self._bubble.set_done_cb(cb)

    # ---- 状态提示气泡（贴图正上方：待机中… / 休眠中 / 已唤醒 …）----

    def set_state_toast(self, text, *, dots: bool = False):
        """挂一条状态提示：`待机中`（**带点 = 常驻**，一直挂着）/ `休眠中`（**瞬态**，2s 后淡出）；
        `text` 为空 = 收起。

        「待机中」之所以常驻：关掉主界面、又是防遮挡形态（贴图不换帧）时，抬眼就能看出她在等你下指令；
        `休眠中` 只是一次状态播报，报完就走（design.md 4.17）。
        """
        self._toast.set_state(text, dots=dots)
        self._toast.follow(self._sprite_rect(), self._avail_rect())   # 第一次挂上时贴图位置还没告诉过它

    def clear_state_toast(self):
        """收起常驻状态提示（她开始答话 / 离开「等待指令」时）。"""
        self._toast.clear_state()

    def flash_toast(self, text, ms=None):
        """弹一条**事件**提示（`已唤醒` / `已进入静音模式` …）：**淡入结束后**停留 ms 再淡出。

        事件是**盖在**状态提示上的那一层 —— 淡出后自动露出底下的「待机中…」（不需要排队）。
        """
        self._toast.follow(self._sprite_rect(), self._avail_rect())
        self._toast.flash(text, ms)

    def is_toast_visible(self) -> bool:
        """状态提示是否正在显示（淡出过程中仍算显示）。"""
        return self._toast.is_shown()

    @property
    def toast_text(self) -> str:
        """当前**画出来**的那条文本（事件优先于状态）。"""
        return self._toast.shown_text

    @property
    def toast_state_text(self) -> str:
        return self._toast.state_text

    @property
    def toast_flash_text(self) -> str:
        return self._toast.flash_text

    @property
    def toast_dots(self) -> int:
        """常驻状态后面现在挂着几个点（0~3）。"""
        return self._toast.dots_n

    def _sprite_rect(self) -> QRect:
        """贴图在屏幕上的矩形。

        取 `_label` 的 geometry，而不是 `_base_w/_base_h`：防遮挡变形期间窗口每帧都在变高，
        `_base_*` 要到动画中点才更新，只有 `_label` 的 geometry 每一帧都是当前值。
        """
        g = self._label.geometry()
        return QRect(self.x() + g.x(), self.y() + g.y(), g.width(), g.height())

    def _avail_rect(self) -> QRect:
        """桌宠所在屏幕的可用区域（气泡左右 / 上下翻转的判定依据）。"""
        scr = self.screen()
        return scr.availableGeometry() if scr is not None else QRect()

    def _sync_bubble(self):
        """贴图动了 -> 气泡 / 状态提示 / patpat 那只手 / 思考气泡都跟着动（空间不够还会翻到另一侧）。

        `__init__` 早期就会收到 resize/move，那时它们还没建（也可能还没接上屏幕）。
        """
        bubble = getattr(self, "_bubble", None)
        if bubble is not None:
            bubble.follow(self._sprite_rect(), self._avail_rect())
        toast = getattr(self, "_toast", None)
        if toast is not None:
            toast.follow(self._sprite_rect(), self._avail_rect())
        patpat = getattr(self, "_patpat_ov", None)
        if patpat is not None and patpat.is_shown():
            self._patpat_follow()
        thinking = getattr(self, "_thinking_ov", None)
        if thinking is not None and thinking.is_shown():
            self._thinking_follow()

    def moveEvent(self, e):
        super().moveEvent(e)
        self._sync_bubble()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._sync_bubble()

    def closeEvent(self, e):
        self._top_band_timer.stop()        # 关掉就别再抢置顶了（它只会白白早唤醒一个正被销毁的窗口）
        # 气泡 / 状态提示 / patpat 那只手 / 思考气泡都是**独立顶层窗**：实测它们不会跟着桌宠一起关
        # （父窗 close / deleteLater 都不带走），所以退出流程里必须显式收掉，
        # 否则会在桌面上留一个孤儿窗。
        self._patpat_stop()
        self._thinking_ov.hide_now()
        self._patpat_ov.close()
        self._bubble.close()
        self._toast.close()
        self._thinking_ov.close()
        super().closeEvent(e)

    # ---- 音量 / 静音（2026-09-19：UI 在右键菜单里，值在 `self._volume`）----
    def _on_bar_volume(self, value):
        """菜单里那条音量条被拖动 → 记下新值并回调主程序（**音量变化的唯一出口**）。"""
        self._volume = max(0.0, min(1.0, float(value)))
        self._on_volume(self._volume)

    def _on_bar_mute(self, muted: bool):
        """菜单里点了喇叭 / 拖动滑块自动解除静音 → 记下状态并回调主程序。

        旧实现里「拖动滑块自动解除静音」是 pet 自己接的（`_on_slider_changed`）；
        现在这条由 `_VolumeBar` 自己完成配色恢复，再把结果报回来 —— 状态仍只有一份（`self._muted`）。
        """
        self._muted = bool(muted)
        self._on_mute(self._muted)
