# -*- coding: utf-8 -*-
"""Verbatim PetWindowViewMixin methods for PetWindow."""
from .geometry import *

from .bubble import _PetBubble
from .toast import _PetToast
from .overlays import _PatPatOverlay, _ThinkingOverlay
from .menu import _MenuPopup
from ..ui.widgets.volume import _VolumeBar, _VolumeIcon

class PetWindowViewMixin:

    def set_pet_dir(self, pet_dir: Path):
        self.pet_dir = Path(pet_dir)
        self._frames = {}
        # 防遮挡贴图按角色缓存 → 换角色必须重扫
        self._ps_pixmap = None
        self._ps_scanned = False
        # patpat 那只手也在角色目录**旁边** → 换角色同样要重扫（并把手收掉，别留上一个角色的）
        self._patpat_stop()
        # 第二款气泡的台词是**按角色分表**的，而且内容池要用新角色的 key ⇒ 换角色也收掉它。
        self._thinking_dismiss()
        self._patpat_frames = ()
        self._patpat_scanned = False
        if self._ps_anim is not None:      # 变形动画途中换角色：直接停下，别让它改新角色的尺寸
            self._ps_anim.stop()
            self._ps_anim = None
        # 新角色没有防遮挡贴图（如 Ellen）→ 安静地退出防遮挡，免得卡在一张不属于它的图上
        if self._power_save and self._power_save_pixmap() is None:
            self._power_save = False
        self._label_effect.setOpacity(1.0)
        self.set_state(self._state)
        self._resize_to_frame()
        if self._power_save:
            pm = self._power_save_pixmap()
            if pm is not None:
                self._label.setPixmap(pm)

    # ---- 帧加载与播放 ----
    @staticmethod
    def _is_power_save_file(f: Path) -> bool:
        """带 `_防遮挡` 标记的贴图是**防遮挡形态专用图**，不进普通帧循环。"""
        return POWER_SAVE_MARK in f.stem

    def _files_in(self, state) -> list:
        """某个状态目录下的贴图（已剔掉防遮挡形态专用图）。"""
        d = self.pet_dir / state
        if not d.exists():
            return []
        return [
            f for f in (sorted(d.glob("*.png")) + sorted(d.glob("*.jpg")) + sorted(d.glob("*.jpeg")))
            if not self._is_power_save_file(f)
        ]

    def _frames_for(self, state):
        if state not in self._frames:
            self._frames[state] = [QPixmap(str(f)) for f in self._files_in(state)]
        return self._frames[state]

    def _speaking_groups(self) -> dict:
        """speaking 状态按文件名前缀分组（如 爱丽丝_正常对话_0.png → 爱丽丝_正常对话）。"""
        groups: dict[str, list[QPixmap]] = {}
        for f in self._files_in("speaking"):
            key = re.sub(r"_\d+$", "", f.stem)  # 去掉末尾 _数字 得到分类名
            groups.setdefault(key, []).append(QPixmap(str(f)))
        return groups

    def _random_speaking_frames(self) -> list:
        """随机选一类 speaking 表情；若全是单帧（占位图）则合并为一组循环。"""
        groups = self._speaking_groups()
        multi = [(k, v) for k, v in groups.items() if len(v) > 1]
        if multi:
            return random.choice(multi)[1]
        singles = [v[0] for v in groups.values() if v]
        return singles

    def _power_save_pixmap(self):
        """**防遮挡形态**那张贴图：先看 `idle/`，没有就扫其余状态目录；只扫一次。

        返回 `QPixmap`，该角色没有这张图时返回 `None`（此时不进防遮挡形态）。
        """
        if not self._ps_scanned:
            self._ps_scanned = True
            dirs = [self.pet_dir / "idle"] + [self.pet_dir / s for s in STATES if s != "idle"]
            for d in dirs:
                if not d.exists():
                    continue
                cand = [
                    f for f in (sorted(d.glob("*.png")) + sorted(d.glob("*.jpg"))
                                + sorted(d.glob("*.jpeg")))
                    if self._is_power_save_file(f)
                ]
                if cand:
                    self._ps_pixmap = QPixmap(str(cand[0]))
                    break
        return self._ps_pixmap

    def _normal_size(self):
        """**站姿**的显示尺寸：高度钉 `DISPLAY_HEIGHT`，宽度按原图比例。"""
        for state in STATES:
            frames = [pm for pm in self._frames_for(state) if not pm.isNull()]
            if frames:
                nat_w, nat_h = frames[0].width(), frames[0].height()
                if nat_h > 0:
                    return max(1, round(nat_w * DISPLAY_HEIGHT / nat_h)), DISPLAY_HEIGHT
                return nat_w, nat_h
        return self._fallback_w, self._fallback_h

    def _power_save_size(self):
        """**防遮挡形态**的显示尺寸：**宽度与站姿相同**，高度按它自己的比例（所以明显更扁）。

        用户要求「原贴图高度被逐渐压短至防遮挡贴图的高度」—— 防遮挡图 300×200、站姿 300×500，
        宽度不变 → 高度 250 压到 100。宽度不变也保证了横向占地不扩大（防遮挡的本意是少挡视线）。
        """
        pm = self._power_save_pixmap()
        if pm is None or pm.isNull() or pm.width() <= 0:
            return None
        w = self._normal_w or self._fallback_w
        return w, max(1, round(w * pm.height() / pm.width()))

    def _current_frame(self):
        """当前该显示的那一帧（防遮挡形态退出时用它换回去）。"""
        if self._play_frames:
            return self._play_frames[self._index % len(self._play_frames)]
        return QPixmap()

    def _resize_to_frame(self):
        """锁定显示尺寸：普通形态按站姿算；防遮挡形态用那张扁平图自己的尺寸。"""
        self._normal_w, self._normal_h = self._normal_size()
        ps = self._power_save_size()
        if self._power_save and ps is not None:
            w, h = ps
        else:
            w, h = self._normal_w, self._normal_h
        self._base_w, self._base_h = w, h
        self._label.setGeometry(0, 0, w, h)
        self._apply_window_size()

    def _apply_window_size(self):
        """窗口尺寸 == 贴图尺寸（**音量条搬进菜单后，这里只剩这一条职责**）。

        2026-09-19 前它还要在小人下方给音量条让出 10+22+6px 的高度；现在不用了 ——
        贴图以外的空间一律不占（气泡 / 状态提示都是独立顶层窗）。
        """
        self.setFixedSize(self._base_w, self._base_h)

    def set_state(self, state):
        state = state if state in STATES else "idle"
        self._state = state
        self._index = 0
        # speaking 每次进入随机选一类表情；其他状态用全部帧
        if state == "speaking":
            self._play_frames = self._random_speaking_frames()
        else:
            self._play_frames = self._frames_for(state)
        if self._power_save:
            # 防遮挡形态是**静态**的：只记住该播哪套帧（退出防遮挡时从这里恢复），
            # 贴图与帧动画一律不动 —— 否则一说话就跳回站姿，防遮挡白做。
            self._timer.stop()
            return
        if self._play_frames:
            self._label.setPixmap(self._play_frames[0])
            # 拖动期间不启动动画，等释放后恢复
            if not self._dragging:
                self._timer.start()
        else:
            self._timer.stop()
            self._label.clear()

    # ---- 防遮挡形态 ----

    def set_power_save(self, on: bool, animate: bool = True) -> bool:
        """进入 / 退出防遮挡形态。返回**是否真的发生了切换**。

        用户指定的动画（整体 `POWER_SAVE_MS`，前后各一半）：
        - **进入**：站姿高度逐渐压短到防遮挡图的高度（300×500→宽度不变→250→100），
          同时不透明度 100%→30%；降到 30% 时换成防遮挡图，再从 30% 升回 100%。
        - **退出**：反过来 —— 先淡到 30%、换回站姿，再一边拉高一边淡回 100%。
        整个过程**底边不动**（原地压扁，而不是往上缩）。
        """
        on = bool(on)
        if on == self._power_save:
            return False
        if on and self._power_save_pixmap() is None:
            return False                      # 该角色没有防遮挡贴图 → 保持原样
        # ★patpat 的形变与防遮挡变形**都改窗口几何**，同时跑会互相覆盖 ——
        # 先把它收掉（几何还原到「切防遮挡之前」），再让防遮挡动画从那儿开始。
        self._patpat_stop()
        # 进 / 出防遮挡态贴图尺寸变了，第二款气泡的缩放要重来 ⇒ 当场收掉（下次单击按新尺寸弹）。
        self._thinking_dismiss()
        self._power_save = on
        self._ps_swapped = False
        self._ps_from_w, self._ps_from_h = self._base_w, self._base_h
        ps = self._power_save_size()
        if on:
            self._ps_mid_w, self._ps_mid_h = ps
            self._ps_to_w, self._ps_to_h = ps
        else:
            self._ps_mid_w, self._ps_mid_h = self._base_w, self._base_h   # 此刻基准 = 防遮挡尺寸
            self._ps_to_w, self._ps_to_h = self._normal_w, self._normal_h
        self._ps_bottom = self.y() + self.height()
        self._timer.stop()                    # 变形期间冻结帧动画
        if self._ps_anim is not None:
            self._ps_anim.stop()
            self._ps_anim = None
        if animate:
            anim = QVariantAnimation(self)
            anim.setDuration(POWER_SAVE_MS)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.valueChanged.connect(self._ps_apply)
            anim.finished.connect(self._ps_finished)
            anim.start()
            self._ps_anim = anim              # 保持引用防 GC
        else:
            self._ps_apply(1.0)
            self._ps_finished()
        # 防遮挡的本意只是减小贴图面积；桌宠本身仍然必须在置顶带里（2026-10-20 用户口径）。
        # 进出这一形态都立刻强推一次，并把看门狗切到 / 切回对应节奏。
        self._top_band_timer.setInterval(self._top_band_interval())
        self._ensure_topmost_band(force=True)
        self._on_power_save(self._power_save)
        return True

    def toggle_power_save(self) -> bool:
        return self.set_power_save(not self._power_save)

    def _ps_apply(self, value):
        """变形动画的每一帧：压扁 / 拉高 + 淡出 / 淡入，中点换贴图。

        两个方向可以共用一套算式：交换点的高度恒为**防遮挡图的高度**（`_ps_mid_h`）——
        进入时它是「压短的终点」，退出时它就是起点（还没开始拉高）。
        """
        p = max(0.0, min(1.0, float(value)))
        swap = POWER_SAVE_SWAP_OPACITY
        if p <= 0.5:
            u = p / 0.5
            h = round(self._ps_from_h + (self._ps_mid_h - self._ps_from_h) * u)
            opacity = 1.0 + (swap - 1.0) * u
        else:
            self._ps_swap_if_needed()
            v = (p - 0.5) / 0.5
            h = round(self._ps_mid_h + (self._ps_to_h - self._ps_mid_h) * v)
            opacity = swap + (1.0 - swap) * v
        if p >= 1.0:
            self._ps_swap_if_needed()
            h = self._ps_to_h
            opacity = 1.0
        self._ps_set_geometry(self._ps_from_w, h)
        self._label_effect.setOpacity(opacity)

    def _ps_set_geometry(self, w, h):
        """按目标尺寸摆好贴图，并让窗口**底边停在原处**（原地压扁）。"""
        w, h = max(1, int(w)), max(1, int(h))
        self.setFixedSize(w, h)
        self.move(self.x(), self._ps_bottom - h)
        self._label.setGeometry(0, 0, w, h)
        # 贴图的 geometry 是**在** setFixedSize / move **之后**才写的 —— 那两个事件里同步出去的
        # 气泡位置用的还是旧图（实测：锚点会按站姿高度算，贴着 250 而不是当前的 100）。补一次。
        self._sync_bubble()

    def _ps_swap_if_needed(self):
        """不透明度降到 30% 的那一刻换贴图，并把窗口基准尺寸切到新形态。"""
        if self._ps_swapped:
            return
        self._ps_swapped = True
        self._base_w, self._base_h = self._ps_mid_w, self._ps_mid_h
        if self._power_save:
            pm = self._power_save_pixmap()
            if pm is not None:
                self._label.setPixmap(pm)
        else:
            self._label.setPixmap(self._current_frame())

    def _ps_finished(self):
        """变形结束：落到终态尺寸，恢复帧动画（防遮挡形态不播帧）。"""
        self._ps_anim = None
        self._base_w, self._base_h = self._ps_to_w, self._ps_to_h
        self._ps_set_geometry(self._base_w, self._base_h)
        self._label_effect.setOpacity(1.0)
        # 变形会改窗口尺寸 / 位置，登录期尤其容易因此掉出置顶带 ⇒ 动画收尾再兜一次。
        self._ensure_topmost_band(force=True)
        if self._power_save or not self._play_frames:
            return
        self._index = 0
        self._label.setPixmap(self._play_frames[0])
        if not self._dragging:
            self._timer.start()

    def _tick(self):
        frames = self._play_frames
        if not frames:
            return
        self._index = (self._index + 1) % len(frames)
        self._label.setPixmap(frames[self._index])

    # ---- 鼠标 ----
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            # ★「桌宠固定」时**这些照记不误** —— 锁只掐「挪位置」（见 `mouseMoveEvent`），
            #   不掐「这一次到底算点击还是拖动」；否则在锁定的贴图上拖一下，松手会被
            #   当成「点击」⇒ 莫名其妙摸一下头。
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            # 「按下」先记起点：松手时要靠它区分**点击**（patpat 抚摸）与**拖动**（只挪位置）
            self._press_pos = e.globalPosition().toPoint()
            self._press_moved = False
            # 拖动期间暂停帧动画，避免动画重绘干扰拖动。★固定着根本拖不动 ⇒ 也别把动画冻住。
            if not self._locked:
                self._dragging = True
                self._timer.stop()
            e.accept()

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            pos = e.globalPosition().toPoint()
            if self._press_pos is not None and not self._press_moved:
                d = pos - self._press_pos
                if abs(d.x()) + abs(d.y()) > PATPAT_CLICK_SLOP:
                    self._press_moved = True
            # ★★桌宠固定（2026-09-22）：**唯一**被锁住的就是这一句「挪位置」——
            #    手还按着、上面的位移判据照常算完，只是不动。★别把整块 early-return 掉：
            #    那样 `_press_moved` 永远是 False，松手就被当成「点击」⇒ 在锁定的贴图上
            #    拖一下会摸一下头（用户没要这个）。
            if not self._locked:
                self.move(pos - self._drag)
            e.accept()

    def mouseReleaseEvent(self, e):
        # **2026-09-19：单击贴图不再弹出音量条**（用户口径，那条交互已去掉）——
        # 这里只收尾拖动、恢复帧动画。
        # **2026-09-20 十七改（patpat 模式）**：没有位移的「点击」走 `_patpat_play()`；
        # 拖动过的不算 —— 否则每次挪完位置松手都会压一下。
        # ★**二十一改：这一句**无条件**调（不再先问模式）** —— 模式只管「叠不叠手 / 出不出声」，
        # 形变与模式无关（用户口径「不打开模式时也能单击让贴图形变」）。
        clicked = self._press_pos is not None and not self._press_moved
        self._press_pos = None
        self._press_moved = False
        self._drag = None
        self._dragging = False
        # 释放后恢复帧动画（若当前状态有动画；防遮挡形态是静态的，不恢复）
        if self._play_frames and not self._power_save:
            self._timer.start()
        if clicked:
            self._patpat_play()
            # ★思考气泡（第二款气泡）：**非 patpat 模式**才弹，跟在形变与音效之后。
            #   ⚠️（二十三改）顺序**仍然**必须排在这里（有断言盯着），但语义变了：
            #   `_patpat_play` 已经**不再**顺手收掉思考气泡，所以连点能把它**续**下去 ——
            #   「新一轮 / 连点」由 `_ThinkingOverlay.play()` 按**时间**判，不看点击次数。
            self._thinking_play()
            # 实时视觉的「用户有互动」：单击桌宠也算（2026-12-17）。
            try:
                self._on_click()
            except Exception:  # noqa: BLE001
                pass
        e.accept()

    def _build_switch_menu(self) -> _MenuPopup:
        """「切换」二级弹窗：**长驻一份**（`self._switch_menu`），每次开菜单重填角色项。

        为什么长驻：它的淡入淡出动画与宽限计时都挂在这一只窗口上 —— 每次开菜单新建一只的话，
        上一次的淡出就落在已经销毁的窗口上了。行表每次用 `clear_rows()` 重填。
        """
        sub = self._switch_menu
        if sub is None:
            sub = _MenuPopup(content_w=0)     # 二级弹窗按角色名自适应宽度
            self._switch_menu = sub
        sub.clear_rows()
        for name, key in self._roles:
            # ★艾莲暂不可切换（2026-09-28，用户拍板：贴图未做完）⇒ 灰掉 + 点不动。
            #   `_MenuPopup` 天生支持 `enabled=False`：`_ink_of()` 把字色降到 alpha 90、
            #   `_paint_item()` 的 selected 判据带 `and row["enabled"]`（不 hover 高亮）、
            #   点击分支 `if ... and item["enabled"]:` 直接跳过（点了没反应）。
            #   ★唯一真值 = `config.SWITCHABLE_ROLES`（不在这儿写死角色名）；见 docs/02 §24。
            sub.add_item(name, checkable=True, checked=(key == self._current_key),
                         enabled=is_role_switchable(key),
                         on_trigger=lambda k=key: self._on_switch(k))
        return sub

    def _build_menu(self) -> _MenuPopup:
        """构造右键弹窗（**只构造，不弹**）。

        与 `MainWindow._build_pencil_menu()` 同一套作法：`run()` 是模态阻塞的，拆开后冒烟测试才能
        拿到弹窗逐行断言。自上而下：**音量条 → 分隔线 → 切换 → 分隔线 → 防遮挡模式 → patpat模式 →
        桌宠固定 → 主界面 / 设置 / 退出**（十七改前是「防遮挡模式 → 显示聊天气泡」，
        2026-09-20 在防遮挡模式下面插了「patpat模式」，2026-09-22 又在它下面插了「桌宠固定」——
        三个都是「模式 / 行为」类开关，排在一起。★2026-09-28：检验用的「显示聊天气泡」**下架**
        （用户口径：实际使用时不需要，它只用来核对气泡显示与样式）—— 代码留着，要用时解注即可）。

        ⚠️ **宽度一律用 `MENU_CONTENT_W`，与本角色的贴图无关**（2026-09-19 十六改）：
        原先两处都写 `self._base_w - MENU_NARROW`，而 `_base_w` 是按贴图宽高比推的（高度钉 250）——
        爱丽丝 150 → 菜单 155，艾莲 250 → 菜单 255，于是「切角色菜单就变宽」（用户报的）。
        用户口径「将菜单尺寸统一成当前右键爱丽丝贴图弹出的菜单」⇒ 钉成常量的那一档。
        ⚠️ **别在这儿写回 `self._base_w`**：冒烟测试有 AST 反向断言盯着（写回去就红）。
        """
        menu = _MenuPopup(MENU_CONTENT_W, self)
        # 音量条**置顶**（2026-09-19）。宽度 = MENU_CONTENT_W，弹窗宽度按它适配
        # （= 音量条宽 + 两侧内边距 4px + 两侧边框 1px = 155px，所有角色一致）。
        bar = _VolumeBar(MENU_CONTENT_W, self._volume, self._on_bar_volume,
                         self._on_bar_mute, muted=self._muted)
        menu.add_volume(bar)
        self._bar = bar

        menu.add_separator()
        menu.add_item("切换", submenu=self._build_switch_menu())
        menu.add_separator()
        # 防遮挡模式：勾选项直接反映当前状态（语音入口与这里共用 pet 内部那套落地逻辑）
        menu.add_item("防遮挡模式", checkable=True, checked=self._power_save,
                      enabled=self._power_save or self._power_save_pixmap() is not None,
                      on_trigger=self.toggle_power_save)
        # patpat 模式（2026-09-20）：左键抚摸贴图。**不做素材门禁** —— 用户口径「可直接打开」，
        # 与防遮挡模式那一行的 `enabled=` 刻意不同（缺图时开着也只是点了没反应，不是不能开）。
        menu.add_item("patpat模式", checkable=True, checked=self._patpat,
                      on_trigger=self.toggle_patpat)
        # 桌宠固定（2026-09-22）：勾选项，开着 = 贴图**不能被拖动**（只锁「拖」，
        # 抚摸 / 思考气泡照旧）。与上面两个「模式」排在一起。
        menu.add_item("桌宠固定", checkable=True, checked=self._locked,
                      on_trigger=self.toggle_locked)
        # 显示聊天气泡（检验用）：★2026-09-28 起**下架**（用户口径：软件实际使用时不需要这个功能，
        # 它只是用来核对气泡的外观 / 高度 / 贴边让位）。下面的开关 / 回调 / 预览文本都还在，
        # 要恢复这一行，解注即可。
        # menu.add_item("显示聊天气泡", checkable=True, checked=self._bubble_preview,
        #               on_trigger=self.toggle_bubble_preview)
        # 「主界面」= 打开主窗口并切到聊天界面；「设置」= 打开主窗口并切到设置界面
        menu.add_item("主界面", on_trigger=self._on_home)
        menu.add_item("设置", on_trigger=self._on_settings)
        menu.add_item("退出", on_trigger=self._on_quit)
        return menu

    def _menu(self, pos):
        """弹出右键弹窗（模态）：位置按 `menu_rect()` 算，**直接上屏**。

        2026-09-19 八改：容器从 `QMenu` 换成自绘的 `_MenuPopup`（原因见那个类的 docstring）——
        位置算法（`menu_rect()`）、防重入（`_menu_open`）、关掉后清 `_bar` 都不变。
        2026-09-19 十四改：给弹窗装上 `reopen_at` —— 菜单开着时**再按右键不是把它关掉（切换状态），
        而是按新点击点重新弹一次**（`_MenuPopup.eventFilter` 收到右键就调它）。
        """
        if self._menu_open:
            return              # 弹窗已经开着 → 忽略这一次右键（防重入，别叠两张）
        menu = self._build_menu()
        size = menu.sizeHint()
        rect, side = menu_rect(self._sprite_rect(), self._avail_rect(), self.mapToGlobal(pos), size)
        # 十四改：右键重开的入口 —— 只有这里知道贴图 / 可用区，能按 `menu_rect()` 重算位置
        menu.reopen_at = lambda gp: self._reopen_menu(menu, gp)
        self._menu_open = True
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(menu)     # 点在菜单外面 → 一次单击就把整套菜单淡出关掉
        self._active_menu = menu             # 置顶扫描跳过它（菜单是 Qt.Popup，不是 TOPMOST）
        try:
            menu.pop_up(rect, side)
            menu.run()
        finally:
            # 弹窗关掉后 `menu` 就没用了：清掉 `_bar`（别让之后 `set_volume` 碰到已销毁的 C++ 对象），
            # 再把它本身排队回收 —— 它是带 parent（=本窗口）的，不回收的话每次右键都会多留一个
            # 隐藏的子弹窗 + 一条音量条，长会话里越攒越多。
            if app is not None:
                app.removeEventFilter(menu)
            self._menu_open = False
            self._active_menu = None
            self._bar = None
            menu.deleteLater()

    def _reopen_menu(self, menu, global_pos: QPoint) -> None:
        """十四改：菜单**已经开着**时又按了一次右键 → 按新点击点**重新弹一次**。

        用户口径：「若重复按右键则**重复弹出**而非起到**切换状态**的作用」。
        所以这里不是关掉它，而是用 `menu_rect()` 把位置按新的点击点重算一遍再 `repop()` ——
        和第一次弹出的位置规则完全一致（横向贴贴图那一侧、纵向底边 = 这次点击的 y）；
        `repop()` 内部会把旧底图拿来补掉重叠区，所以不会抓到自己。
        走的是非模态的 `pop_up()`（不回 `run()` 的模态循环），`_menu_open` 期间一直有效。
        """
        size = menu.sizeHint()
        rect, side = menu_rect(self._sprite_rect(), self._avail_rect(), global_pos, size)
        menu.repop(rect, side)
