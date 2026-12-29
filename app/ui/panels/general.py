# -*- coding: utf-8 -*-
"""GUI general; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_TEXT, COLOR_WHITE)

from ..common import *
from .api import _MessagePanel
from ... import vision
from ...hands import safety as hands_safety

class GeneralPanel(_MessagePanel, QWidget):
    """通用设置：启动（开机自启）、语音模型（下载 / 安装位置）、静音模式、关闭行为、桌宠。

    ★**下载进度靠主动拉取**（二期，2026-09-22）：`voice_download.snapshot()` 只含 str / int，
    所以这里用一个 200ms 的 `QTimer` 去拿，而不是让下载线程发 Qt 信号 —— 下载模块要能脱离 Qt
    单独跑，而且「跨线程只传 str/int」本来就是本项目的铁律。
    """

    DOWNLOAD_POLL_MS = 200      # 进度刷新间隔（再快只是白刷，下载本身的粒度比这粗）
    # ★2026-11-16 用户口径：小标题到它下方卡片仍保持原来的 8px；**不同分组之间**拉大到 30px。
    #   滚动区本身 spacing=8，所以这里只补差额（`addSpacing` 与相邻项之间只会再叠一次
    #   布局 spacing，不是两次 —— 实测见 devlog）。
    SECTION_GAP = 30
    BODY_SPACING = 8

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        # 主窗口：**构造时就记住** —— 面板会被放进 QStackedWidget，那以后 parent() 就不再是主窗口了。
        # 「重置角色位置」要请主窗口去命令桌宠（桌宠不归设置面板管）。
        self._win = parent
        # setting_key → 行。语音 / 右键菜单改完设置后，主窗口按这个表只同步对应那一行。
        self._rows_by_key = {}
        self._dl_timer = QTimer(self)
        self._dl_timer.setInterval(self.DOWNLOAD_POLL_MS)
        self._dl_timer.timeout.connect(self._poll_download)
        self._build()
        self._apply_style()
        self.refresh()

    # ---- 数据 ----

    def _general(self):
        if not isinstance(self.cfg.get("general"), dict):
            self.cfg["general"] = {}
        return self.cfg["general"]

    # ---- 界面 ----

    def _build(self):
        lay = QVBoxLayout(self)
        # 与 4.11 同一套底部尺寸：底边距 4 + 消息行前间距 4 + 消息行 16 = 24px
        lay.setContentsMargins(24, 20, 24, TAIL_BOTTOM)
        lay.setSpacing(14)

        # 标题下**不写说明小字**（2026-09-18 用户口径）：这一页本身就短，说明堆在标题下 /
        # 每一行下面只会显得拥挤，四行设置本身的标题已经说清了各自是干什么的。
        _panel_title(lay, "通用设置")

        self._scroll, self._body, self._body_lay, self._msg_label = _panel_bottom(lay)

    def _apply_style(self):
        self.setStyleSheet(('QWidget { background:' + COLOR_WHITE + '; color:' + COLOR_TEXT + '; font-size:13px; }'))

    def _add_group_card(self):
        """新建一张分组卡并挂进滚动区（行加完后记得 `finish()` 补首 / 末行圆角）。"""
        card = _SettingGroupCard()
        self._body_lay.addWidget(card)
        return card

    def _section_header(self, name):
        """通用设置的分组小标题：第一组贴顶，后续组之间补到 `SECTION_GAP`。"""
        if self._section_count:
            self._body_lay.addSpacing(self.SECTION_GAP - self.BODY_SPACING)
        self._section_count += 1
        _group_header(self._body_lay, name)

    def setting_row(self, key):
        """按 `settings_registry` 的主键取当前页面里的那一行（没建 / 不存在 ⇒ None）。"""
        return self._rows_by_key.get(str(key or ""))

    def refresh(self):
        """按注册表实际状态重建（配置里的 auto_start 只作缓存）。"""
        from .autostart import is_enabled

        actual = is_enabled()
        self._general()["auto_start"] = actual

        _clear_body(self._body_lay)
        self._rows_by_key = {}
        self._section_count = 0

        # 每个小标题下的行**合并进一张分组卡**（2026-10-06 用户口径）：卡内行间无缝，
        # 鼠标悬停时该行底色白 → 淡蓝渐变（与 API / 权限 / 设定卡同一套变色）。
        # 所有 `hint=""` = 这一行**不要**说明小字（见 `_SettingRow` 文档）。
        self._section_header("启动")
        card = self._add_group_card()
        self._autostart_row = card.add_row(_SettingToggleRow(
            "开机自启",
            hint="",
            enabled=actual,
            on_toggle=self._toggle_autostart,
            flat=True,
        ), "auto_start")
        card.finish()

        # 「语音模型」分组（2026-09-22）：这一行**紧贴**它要锁死的「静音模式」（就在下一个分组），
        # 用户才看得出因果。
        self._section_header("语音模型")
        card = self._add_group_card()
        self._model_row = card.add_row(_SettingDownloadRow(
            "音色克隆模型下载",
            hint="",
            state_text="未下载",
            on_download=self._download_model,
            on_uninstall=self._uninstall_model,
            flat=True,
        ), "voice_model_download")
        self._model_dir_row = card.add_row(_SettingPathRow(
            "安装位置",
            hint="",
            path_text=self._model_dir_display(),
            button_text="更改",
            on_click=self._change_model_dir,
            flat=True,
        ), "voice_model_dir")
        card.finish()

        self._section_header("模式切换")
        card = self._add_group_card()
        self._mute_row = card.add_row(_SettingToggleRow(
            "静音模式",
            hint="",
            enabled=bool(self._general().get("mute_mode", False)),
            on_toggle=self._toggle_mute_mode,
            flat=True,
        ), "mute_mode")
        # patpat 模式（2026-09-20）：左键点贴图摸一下她。与静音模式同一套写法（只同步这一行、
        # 不整页重建），但★**不是同一份记忆**：静音已在 2026-09-29 改成落盘，patpat 仍是纯运行时。
        # **不做素材门禁**：`pet/patpat/` 缺图时也允许打开（用户口径「可直接打开」）。
        self._patpat_row = card.add_row(_SettingToggleRow(
            "patpat模式",
            hint="",
            enabled=bool(self._general().get("patpat_mode", False)),
            on_toggle=self._toggle_patpat_mode,
            flat=True,
        ), "patpat_mode")
        # 「默认输入模式」（2026-12-28 v0.13.2；★v0.13.4 起与「当前输入模式」解耦）：
        # 与「角色默认位置」同一套设计（两段式切换件），左「语音」右「文字」。
        # 改这里 = 只改**每次打开软件时**的输入模式（落 cfg["general"]["input_mode"]），
        # **不**影响当前的聊天输入区；当前输入模式的变化（按钮 / Esc / 指令）也**不**改这一项。
        self._input_mode_row = card.add_row(_SettingSideRow(
            "默认输入模式",
            hint="",
            value=default_input_mode(self.cfg),
            on_pick=self._set_input_mode,
            flat=True,
            values=INPUT_MODES,
            labels=("语音", "文字"),
        ), "input_mode")
        # 视觉（2026-12-17，第三版视觉方案 §5.1 / §8）：★2026-12-19 用户要求删掉「视觉」开关
        # （默认打开、恒开 —— 设置页不再有这一行）。「实时视觉」开关仍在（默认关），
        # 视觉恒开 ⇒ 不再需要「先打开视觉」的锁。
        _vision_on = True
        self._vision_live_row = card.add_row(_SettingToggleRow(
            "实时视觉",
            hint="",
            enabled=bool(self._general().get("vision_live_enabled", False)),
            on_toggle=self._toggle_vision_live,
            flat=True,
        ), "vision_live_enabled")
        self._vision_live_row.set_locked(not _vision_on)
        self._vision_rate_row = card.add_row(_SettingChoiceRow(
            "实时视觉频率",
            hint="",
            options=(("calm", "平静 30 秒"), ("normal", "普通 15 秒"), ("dense", "高频 8 秒")),
            current=str(self._general().get("vision_live_rate", "normal") or "normal"),
            on_pick=self._set_vision_rate,
            flat=True,
        ), "vision_live_rate")
        # 手（2026-12-18，手部操作方案第二版 §6.1）：★2026-12-19 用户要求删掉「手」开关
        # （默认打开、恒开 —— 设置页不再有这一行）。「单轮点击次数上限」（§6.5）那一行仍在：
        # 同一轮最多点几次，默认 5、可调 1~20（★2026-12-29 v0.13.4 仅改文案：原「步数上限」/「X 步」→
        # 「单轮点击次数上限」/「X 次」）。
        self._hands_steps_row = card.add_row(_SettingPathRow(
            "单轮点击次数上限",
            hint="",
            path_text=f"{hands_safety.max_steps(self.cfg)} 次",
            button_text="修改",
            on_click=self._edit_hands_steps,
            flat=True,
        ), "hands_max_steps")
        card.finish()

        self._section_header("关闭行为")
        card = self._add_group_card()
        card.add_row(_SettingChoiceRow(
            "关闭主界面时",
            hint="",
            options=(("tray", "最小化到托盘"), ("quit", "关闭软件")),
            current=self._general().get("close_action", "tray"),
            on_pick=self._set_close_action,
            flat=True,
        ), "close_action")
        card.finish()

        self._section_header("桌宠调整")
        # 桌宠固定（2026-09-22）：开着 = 角色贴图**不能被拖动**（只锁「拖」，单击抚摸 / 思考气泡照旧）。
        # ★与静音 / patpat 那两行**不同**：这一项是**落盘的偏好**（用户口径「记住选择」），
        #   所以 `refresh()` 里按 cfg 初始化就行，不用像它们那样每次启动强制回「关」。
        card = self._add_group_card()
        self._lock_row = card.add_row(_SettingToggleRow(
            "桌宠固定",
            hint="",
            enabled=bool(self._general().get("lock_pet", True)),
            on_toggle=self._toggle_pet_lock,
            flat=True,
        ), "lock_pet")
        # 「音量」排在「重置角色位置」之上：常驻设置在前、一次性动作在后。
        self._volume_row = card.add_row(_SettingVolumeRow(
            "音量",
            hint="",
            value=float(self.cfg.get("volume", 0.5)),
            on_change=self._set_volume,
            flat=True,
        ), "volume")
        self._reset_pos_row = card.add_row(_SettingActionRow(
            "重置角色位置",
            hint="",
            button_text="重置位置",
            on_click=self._reset_pet_pos,
            flat=True,
        ), "reset_pet_pos")
        # 「角色默认位置」（2026-10-06 第十四批 `rev57`）：★排在**一次性动作之下** —— 先定「默认在
        # 哪一边」，再给一颗「重置位置」立刻回去看效果。★与「桌宠固定」同类：**落盘的偏好**，
        # `refresh()` 里按 cfg 初始化即可（不像静音 / patpat 那样每次启动强制回某个值）。
        self._side_row = card.add_row(_SettingSideRow(
            "角色默认位置",
            hint="",
            value=pet_default_side(self.cfg),
            on_pick=self._set_pet_side,
            flat=True,
        ), "pet_default_side")
        card.finish()

        # 「帮助」分组（P2，2026-10-02）：三件都是**点一下就走**的一次性动作，所以都用
        # `_SettingActionRow`（右侧一颗蓝色镂空按钮，无状态）。★三行各自弹的卡片都在
        # gui.py 里（首引 / 自检 / 更新），判据在 app/health.py 与 app/update.py。
        self._section_header("帮助")
        card = self._add_group_card()
        card.add_row(_SettingActionRow("使用引导", hint="", button_text="打开引导",
                                       on_click=self._open_guide, flat=True), "help_guide")
        card.add_row(_SettingActionRow("一键自检", hint="", button_text="开始自检",
                                       on_click=self._run_self_check, flat=True), "help_self_check")
        # ★2026-10-06（第十四批 `rev57`）用户口径：这一行**左侧**改叫「版本更新」，右侧动作按钮
        #   仍是「检查更新」—— 左侧说的是**这一栏管什么**，右侧说的是**点一下做什么**。
        card.add_row(_SettingActionRow("版本更新", hint="", button_text="检查更新",
                                       on_click=self._check_update, flat=True), "help_update")
        card.finish()

        # 行全部建好之后，再按**模型是否就位**刷新「下载行」与「静音滑块」的锁死状态。
        # 必须放在这里而不是各行新建时：锁死要动 `_mute_row`，它得先存在。
        self._rows_by_key = {
            row.setting_key: row
            for card in self._body.findChildren(_SettingGroupCard)
            for row in card._rows
            if getattr(row, "setting_key", "")
        }
        self._apply_model_state()
        self._body_lay.addStretch(1)

    # `_autostart_hint()` / `_mute_hint()` 已删：通用设置不再有任何说明小字（2026-09-18 用户口径）。
    # ⚠️旧注释「静音模式只对本次运行有效」**已作废**（2026-09-29 用户要求「重开要保留开关状态」
    # ⇒ 它现在真的落盘，`app/config.py::_RUNTIME_ONLY_GENERAL` 里只剩 patpat_mode）。
    # ★但「不再用一行灰字去讲」这条**仍然成立** —— 两件事别混：口径变了，灰字还是不许加。

    # ---- 交互 ----

    def _toggle_autostart(self):
        from .autostart import disable, enable, is_enabled
        ok, msg = disable() if is_enabled() else enable()
        actual = is_enabled()
        if ok:
            self._general()["auto_start"] = actual
            save_config(self.cfg)
        # 只同步这一行、不整页重建：滑块此刻正在处理自己的 mousePressEvent，
        # 销毁它（`_clear_body` 会 setParent(None)）不必要且有风险；写失败时
        # 也正好靠这一步把滑块拨回注册表的真实状态。
        row = getattr(self, "_autostart_row", None)
        if row is not None:
            row.set_enabled(actual, animate=True)
        self._msg(msg, error=not ok)

    def _toggle_mute_mode(self):
        """静音模式开关（滑块已经先切了视觉状态，这里只把它落到配置里）。

        与自启行同样的写法：**只同步这一行、不整页重建** —— 滑块此刻正在处理自己的
        `mousePressEvent`，销毁它没必要且有风险；写盘失败也不会让它停在错的视觉上
        （它是纯本地配置，没有「真实状态」需要回拨）。
        ★★这里的 `save_config(self.cfg)` 从 2026-09-29 起**真的写进文件**了（在那之前
        `mute_mode` 躺在 `_RUNTIME_ONLY_GENERAL` 里被剔掉，这一行等于空转）。语音那条路
        （`main.py::set_mute_mode`）本次也补了写盘 —— **两条路都要落盘**，只补一边就会
        变成「用语音开的静音重启就丢、用滑块开的记得住」。
        """
        row = getattr(self, "_mute_row", None)
        if row is None:
            return
        # 锁死时不该走到这里（滑块自己会拦住点击），这里只是防别处误调。
        if row.is_locked():
            return
        on = bool(row.is_enabled())
        self._general()["mute_mode"] = on
        save_config(self.cfg)
        # 通知主程序（**只负责弹一下桌宠的提示气泡**）：cfg 与页面提示本页已经落过了，
        # 回调里别再重复一遍。语音那条路（「开启静音模式」）走 main.set_mute_mode，
        # 不经过这里 —— 两条路各弹各的、不会重叠。
        if self._win is not None:
            self._win.notify_mute_mode(on)
        self._refresh_health(False)     # 静音开关也影响顶上那条「静音模式」提示
        self._msg("已开启静音模式：回复只输出中文，不再合成语音（已记住，重启后仍是开启）。"
                  if on else "已关闭静音模式：恢复日语语音。（已记住，重启后仍是关闭）")

    def _toggle_patpat_mode(self):
        """patpat 模式开关（滑块已经先切了视觉状态，这里只把它落到配置里）。

        与静音模式同一套写法（**只同步这一行、不整页重建**），但**记忆规则不同**：
        本条**刻意不落盘**（纯运行时状态，重启即关 —— ★这一条只对 patpat 成立，
        静音已在 2026-09-29 改成落盘）。与静音模式那条路的区别还有一点：patpat 模式的
        **状态在桌宠那边**（点击行为归它管），所以这里只发个通知，由 main.py 去
        `pet.set_patpat()` —— 桌宠切完会从它自己的切换回调里弹提示并回同步这一行。
        """
        row = getattr(self, "_patpat_row", None)
        if row is None:
            return
        on = bool(row.is_enabled())
        self._general()["patpat_mode"] = on
        save_config(self.cfg)
        if self._win is not None:
            self._win.notify_patpat_mode(on)
        self._msg("已开启 patpat 模式：左键点击角色贴图，她会摸摸头（本次运行有效，重启后自动关闭）。"
                  if on else "已关闭 patpat 模式（关着时单击贴图仍会形变，只是没有那只手、也没有声音）。")

    def _toggle_pet_lock(self):
        """「桌宠固定」开关（滑块已经先切了视觉状态，这里只把它落到配置里）。

        与 patpat 模式同一套写法：**只同步这一行、不整页重建** —— 滑块此刻正在处理自己的
        `mousePressEvent`，销毁它没必要且有风险。区别有两点：
        ① 这一项**要落盘**（用户口径「记住选择」）—— patpat 那种纯运行时状态不落盘
           （★2026-09-29 起静音模式也落盘了，别再把这句写成「静音 / patpat 都不落盘」）；
        ② 状态**在桌宠那边**（拖动行为归它管），所以这里只发通知，由 main.py 去
           `pet.set_locked()` —— 桌宠切完会从它自己的切换回调里弹提示、并回同步这一行。
        """
        row = getattr(self, "_lock_row", None)
        if row is None:
            return
        on = bool(row.is_enabled())
        self._general()["lock_pet"] = on
        save_config(self.cfg)
        if self._win is not None:
            self._win.notify_pet_lock(on)
        self._msg("已固定桌宠：角色贴图不会被拖动（单击抚摸 / 思考气泡不受影响）。"
                  if on else "已取消固定：角色贴图可以拖动。")

    # ---- 视觉（2026-12-17，第三版视觉方案 §5.1 / §8）----
    # 两个开关首次开启各弹一次确认卡；确认卡一律 `open()`（非阻塞），不用 `exec()` ——
    # exec() 会在这里嵌一个模态事件循环。确认只在 accepted 后落盘并通知主程序。
    def _open_vision_confirm(self, message, on_accept, on_reject):
        dlg = ConfirmDialog(self, message, confirm_text="确认", cancel_text="取消")
        dlg.accepted.connect(on_accept)
        dlg.rejected.connect(on_reject)
        self._vision_confirm_dlg = dlg
        dlg.open()

    # ★2026-12-19：「视觉」开关已从设置页删除（默认打开、恒开）⇒ 原来的 _toggle_vision /
    #   _commit_vision_on / _reject_vision_on 一并删除（不再有首次确认卡的入口）。

    def _commit_vision_live_on(self, row):
        general = self._general()
        general["vision_live_enabled"] = True
        general["vision_live_confirm_seen"] = True
        save_config(self.cfg)
        if self._win is not None:
            self._win.notify_vision_live_enabled(True)
        self._refresh_health(False)
        self._msg("已开启实时视觉：画面有变化时才会截图并发送给当前 API 服务商。")

    def _toggle_vision_live(self):
        row = getattr(self, "_vision_live_row", None)
        if row is None:
            return
        on = bool(row.is_enabled())
        general = self._general()
        if on and not general.get("vision_live_confirm_seen"):
            self._open_vision_confirm(
                vision.LIVE_CONFIRM_TEXT,
                lambda: self._commit_vision_live_on(row),
                lambda: self._reject_vision_live_on(row),
            )
            return
        if on:
            self._commit_vision_live_on(row)
            return
        general["vision_live_enabled"] = False
        save_config(self.cfg)
        if self._win is not None:
            self._win.notify_vision_live_enabled(False)
        self._refresh_health(False)
        self._msg("已关闭实时视觉。")

    def _reject_vision_live_on(self, row):
        row.set_enabled(False, animate=True)
        self._msg("已取消，实时视觉保持关闭。")

    def _set_vision_rate(self, value):
        value = value if value in vision.VISION_LIVE_RATES else "normal"
        self._general()["vision_live_rate"] = value
        save_config(self.cfg)
        if self._win is not None:
            self._win.notify_vision_rate(value)
        secs = vision.VISION_LIVE_INTERVALS.get(value, 15.0)
        self._msg("实时视觉频率已设为 %s（至少隔 %d 秒看一次）。" % (value, int(secs)))

    # ---- 手（2026-12-18，手部操作方案第二版 §6.1 / §6.5）----
    # ★2026-12-19：「手」开关已从设置页删除（默认打开、恒开）⇒ 原来的 _toggle_hands 删除。
    def _edit_hands_steps(self):
        cur = hands_safety.max_steps(self.cfg)
        text, ok = InputDialog.get_text(self, "单轮点击次数上限", "单轮最多点击几次（1~20）", str(cur))
        if not ok or not str(text or "").strip():
            return
        try:
            val = int(float(str(text).strip()))
        except ValueError:
            self._msg("请输入 1~20 之间的整数。", error=True)
            return
        if not 1 <= val <= 20:
            self._msg("请输入 1~20 之间的整数。", error=True)
            return
        self._general()["hands_max_steps"] = val
        save_config(self.cfg)
        row = getattr(self, "_hands_steps_row", None)
        if row is not None:
            row.set_path(f"{val} 次")
        self._msg(f"单轮点击次数上限已设为 {val} 次。")

    def _set_close_action(self, value):
        self._general()["close_action"] = value
        save_config(self.cfg)
        self._msg(
            "关闭主界面后将最小化到托盘（桌宠继续陪伴）。"
            if value == "tray"
            else "关闭主界面后将直接退出软件。"
        )

    def _set_volume(self, value):
        """音量行改了 → 落 cfg + 交给 main（同步桌宠那条音量条与 TTS 增益）。

        与别的设置行同一个写法：**只动这一行、不整页重建** —— 滑块此刻正在处理自己的
        `valueChanged`。也**不往底部消息行写字**：音量条本身就是反馈，拖一次写一行字只会刷屏。
        """
        v = round(max(0.0, min(1.0, float(value))), 2)
        self.cfg["volume"] = v
        save_config(self.cfg)
        if self._win is not None:
            self._win.notify_volume(v)

    def _reset_pet_pos(self):
        """「重置角色位置」：真正的落位动作在 main.py（桌宠不归设置面板管），
        这里只负责把结果说给用户（反馈走面板底部那一行，与别的设置行一致）。
        """
        win = self._win
        ok = bool(win is not None and win.reset_pet_pos())
        place = "左下角" if pet_default_side(self.cfg) == "left" else "右下角"
        self._msg("桌宠已回到默认位置（屏幕%s）。" % place if ok
                  else "角色还没就位，稍后再试。", error=not ok)

    def _set_pet_side(self, value):
        """「角色默认位置」改了 → 落 cfg + 通知主程序（桌宠**立刻**挪过去）。

        ★与「音量」那条同一套：**只动这一行、不整页重建**（此刻这颗自绘件正在处理自己的
          `mousePressEvent`，销毁它没必要且有风险）。真正「把桌宠挪过去」的动作在 main.py
          （`on_pet_side_changed`）—— 桌宠不归设置面板管；这里顺手在底部消息行给一句反馈。
        """
        side = value if value in PET_SIDES else "right"
        self._general()["pet_default_side"] = side
        save_config(self.cfg)
        if self._win is not None:
            self._win.notify_pet_side(side)
        self._msg("已把桌宠默认位置设为左侧：启动与「重置位置」都会落在屏幕左下角。"
                  if side == "left" else
                  "已把桌宠默认位置设为右侧：启动与「重置位置」都会落在屏幕右下角。")

    def _set_input_mode(self, value):
        """「默认输入模式」改了 → 只落 cfg（`general.input_mode`），**不**切换当前输入模式。

        ★v0.13.4 用户口径：这一项**仅作用于每次打开软件时**的输入模式；修改它不影响
        当前的聊天输入区（不通知主程序），当前输入模式的变化也不会回写这一项。
        与「角色默认位置」同一套写法：**只动这一行、不整页重建**。
        """
        mode = value if value in INPUT_MODES else "voice"
        self._general()["input_mode"] = mode
        save_config(self.cfg)
        self._msg("已将默认输入模式设为文字输入：下次打开软件时生效。"
                  if mode == "text" else
                  "已将默认输入模式设为语音输入：下次打开软件时生效。")

    # ---- 帮助（P2：使用引导 / 一键自检 / 检查更新，2026-10-02）----

    def _refresh_health(self, recompute=False):
        """设置页改了东西之后，顺手把顶上那条提示重算一次（2026-10-02）。

        ★必须做：提示区讲的与这一页改的是**同一件事**（白名单 —— 静音 / 模型那两条
          是"启动时一次性"的，不跟这里走），一个变了另一个还写着旧的，比不显示更误导。
        ★`recompute=True` 只在**真的可能改变外部事实**的地方用（换安装位置 / 下载完成 /
          卸载）—— 它会去 stat 模型目录；滑块回调那种场景只重跑 cfg 判据就够。
        """
        win = self._win
        if win is not None and hasattr(win, "refresh_health"):
            win.refresh_health(recompute_facts=recompute)

    def _open_guide(self):
        """「打开引导」：与首次启动弹的是**同一张卡**（判据现算 ⇒ 会显示当前进度）。"""
        if self._win is not None:
            self._win.show_first_run()

    def _run_self_check(self):
        """「开始自检」：弹自检清单（现算，不吃缓存）。"""
        if self._win is not None:
            self._win.self_check()

    def _check_update(self):
        """「检查更新」：弹更新卡（后台线程查 GitHub，主界面不冻）。"""
        if self._win is not None:
            self._win.check_update()

    # ---- 语音模型（音色克隆模型下载 / 安装位置，2026-09-22）----

    def _model_dir_display(self):
        """「安装位置」显示什么：**永远是 `voice_model.install_root(cfg)`**。

        它是下载 / 卸载 / 运行时三方共用的**唯一真值**（`docs/02` §22.10），所以这一行显示的
        就是「点下载会装到哪、点卸载会删哪、运行时从哪拉起服务」——三者必须与显示一致。

        ★**不要再用 `resolve_install_dir()`**（那条要求「模型完整」）：模型一卸载它就返回 `None`
          ⇒ 界面回落到「项目内默认」，用户看到的就是「**卸载后安装位置变成了桌面\\…**」，
          可下载其实还会装回同一个地方 —— **显示与实际不符**正是 2026-09-27 那次目录混乱的起点
          （用户因此手动把位置改成了子目录，然后炸出三层嵌套，见 `docs/02` §22.10.2）。
        """
        return str(voice_model.install_root(self.cfg))

    def _apply_model_state(self):
        """按**模型是否就位**刷新「下载行」与「静音滑块」的锁死状态，返回是否已安装。

        ★状态**现算**、不存行里（`refresh()` 会把行全部销毁重建），见 `docs/02` §22.1。
        ★没有模型 ⇒ 静音滑块**锁死在「开」**：没有模型就一声都出不来，还留着可关只会让人
          以为软件坏了（`docs/01` F7）。模型就位后**解锁但值不动** —— 不突然出声，由用户自己关。
        ★**下载中**由 `voice_download.snapshot()` 说了算（它跨线程、只含 str/int）：
          下载期间不显示「已下载」，也不解锁静音（模型还没落地）。
        """
        snap = voice_download.snapshot()
        if snap["running"]:
            # 切页面回来时定时器可能已经停了（面板还在，表却停着）⇒ 补启动
            if not self._dl_timer.isActive():
                self._dl_timer.start()
            self._apply_download_state(snap)
            return False

        installed = voice_model.is_installed(self.cfg)

        row = getattr(self, "_model_row", None)
        if row is not None:
            row.set_state("已下载" if installed else "未下载")
            row.set_download_text("下载")
            row.set_buttons(download=not installed, uninstall=installed)
            row.set_hint("")

        prow = getattr(self, "_model_dir_row", None)
        if prow is not None:
            prow.set_path(self._model_dir_display())

        mrow = getattr(self, "_mute_row", None)
        if mrow is not None:
            if installed:
                mrow.set_locked(False)
            else:
                mrow.set_enabled(True, animate=False)   # 强制拨到「开」
                mrow.set_locked(True)
                self._general()["mute_mode"] = True
        return installed

    # ---- 下载中（二期）----

    def _apply_download_state(self, snap):
        """把 `voice_download` 的快照灌到行上。**只 setText / setEnabled / setHint，不碰 QSS。**

        下载期间：状态文字 `下载中　42%`、「下载」那颗按钮变「取消」且**保持可用**（3.5 GB
        下不动就太糟了）、「卸载」禁用、hint 显示当前阶段；静音**照样锁死在开**。
        """
        row = getattr(self, "_model_row", None)
        if row is not None:
            row.set_state(voice_download.progress_text(snap))
            row.set_download_text("取消")
            row.set_buttons(download=True, uninstall=False)
            row.set_hint(snap.get("message") or "")
        prow = getattr(self, "_model_dir_row", None)
        if prow is not None:
            prow.set_path(self._model_dir_display())
        mrow = getattr(self, "_mute_row", None)
        if mrow is not None:
            mrow.set_enabled(True, animate=False)
            mrow.set_locked(True)
            self._general()["mute_mode"] = True

    def _poll_download(self):
        """定时器回调：拉快照 → 刷新行；跑完就停表并把结果说出来。"""
        snap = voice_download.snapshot()
        if snap["running"]:
            self._apply_download_state(snap)
            return
        self._dl_timer.stop()
        self._apply_model_state()
        self._refresh_health(True)      # P2：下载收尾（下完 / 取消 / 报错）⇒ 重探事实
        if snap.get("done"):
            self._msg("音色克隆模型下载完成 —— 静音模式已解锁，但仍保持「开」（要出声请自己关掉静音）。",
                      error=False)
        elif snap.get("cancelled"):
            self._msg("已取消下载。已下好的部分会保留，下次点「下载」接着走。", error=False)
        elif snap.get("error"):
            self._msg(snap["error"], error=True)

    def _cancel_download(self):
        """点「取消」：只置标志，真正的收尾由下载线程做（下一拍 `_poll_download` 报结果）。"""
        if not voice_download.is_running():
            self._apply_model_state()
            return
        voice_download.cancel()
        self._msg("正在取消下载…（已下好的文件会保留）", error=False)

    def set_model_dir(self, path):
        """落盘新的安装位置并刷新状态（「更改」按钮选中目录后调它；测试可直接调，不用弹窗）。

        ★提示必须按**用户指定的那个目录**判断（`is_model_dir_ok`），**不能**拿
          `_apply_model_state()` 的返回值来说事 —— 探测顺序里有兜底路径（项目内 →
          `D:\\GPT-SoVITS`），指定目录不存在时会被兜底命中、界面照旧「已下载」，
          这时说「该目录下模型已就位」就是骗人。
        """
        path = str(path or "").strip()
        if not path:
            return None
        self._general()["model_dir"] = path
        save_config(self.cfg)
        self._apply_model_state()
        self._refresh_health(True)      # P2：安装位置变了 ⇒ 重探「模型就位没」

        if voice_model.is_model_dir_ok(Path(path) / voice_model.MODEL_SUBDIR):
            self._msg("安装位置已改为 %s（模型已就位）。" % path)
            return True
        cur = voice_model.resolve_install_dir(self.cfg)
        if cur is not None:
            self._msg("安装位置已改为 %s，但该目录下没有完整模型；当前仍在使用 %s。"
                      % (path, cur), error=True)
            return False
        self._msg("安装位置已改为 %s，该目录下没有完整模型，静音模式已锁死在开。" % path,
                  error=True)
        return False

    def _change_model_dir(self):
        """「更改」：选目录 → `set_model_dir()`。"""
        chosen = QFileDialog.getExistingDirectory(
            self, "选择 GPT-SoVITS 安装目录", self._model_dir_display())
        if chosen:
            self.set_model_dir(chosen)

    def _download_model(self):
        """「下载」那颗按钮的回调：交给 `start_download()`（确认框是它的事）。

        ★顺序（用户口径 2026-09-27「点击确认后才正式开始下载」）：
          **分流取消 → 弹确认框 → 磁盘预检 → 起线程**。确认框是**第一道**，预检在 `start()`
          内部（同步、只看 stat）：先问再预检，预检不过就等确认之后立刻报错。
        ★确认框只拦「真正要开始下载」这一支 —— 下载中那颗按钮已经是「取消」，**不许弹**
          （否则点「取消」反被问「是否下载？」，听起来像要再下一次）。⇒ 分流写在 `start_download` 里。
        """
        self.start_download()

    def start_download(self, confirm: bool = True) -> bool:
        """真正开始下载（**首启那张卡也走它**，2026-10-02）。返回是否真的起了下载。

        ★`confirm=False`：跳过「确认下载？」弹窗。**只有首启卡用它** —— 用户刚在那边按过
          「立即安装」，再问一遍是多余的一道门。
        ★文案与判据仍全在 `voice_download` / `voice_model` 里（见下面被搬走的原注释）：
          - 确认框文案由 `voice_download.confirm_message(is_full)` 生成，不是写死的常量串；
            「要不要全量」用的是**流水线实际跳不跳段的同一个判据**（`is_full_install`），
            不许在这里另算一套 —— 两套判据迟早漂移，弹窗就会对用户说假话。
          - 磁盘预检在 `voice_download.start()` 里**同步**做完（只看 stat，毫秒级）：不足就
            **根本不启动**并直接说要多少 —— 别让人等十分钟才失败。
          - 装到 `voice_model.install_root(self.cfg)`（**安装根 = 唯一真值**）：用户指定目录 →
            本机已有安装（项目内 → `D:\\GPT-SoVITS`）→ 全新装到项目内。**不再用
            `default_install_dir()`** —— 那条不含历史路径，会出现「`D:\\GPT-SoVITS` 明明能用、
            点下载却在项目内又造一套」。
        """
        if voice_download.is_running():
            self._cancel_download()
            return False
        root = voice_model.install_root(self.cfg)
        if confirm and not ConfirmDialog.confirm(
            self,
            voice_download.confirm_message(voice_download.is_full_install(self.cfg, root)),
            confirm_text="确认", cancel_text="取消",
        ):
            return False
        ok, msg = voice_download.start(self.cfg, root=root)
        if not ok:
            self._msg(msg, error=True)
            return False
        self._dl_timer.start()
        self._apply_download_state(voice_download.snapshot())
        self._msg("%s已开始下载到 %s。" % (msg, root), error=False)
        return True

    def _uninstall_model(self):
        """「卸载」：**三选一**弹窗 → `仅模型卸载` / `全部卸载`（送回收站）→ 回「未下载」态并锁死静音。

        两档的口径（`docs/01` F7 / `docs/02` §22.4）：

        - **仅模型卸载**（推荐档，弹窗里那颗主蓝实心按钮）：只删**探测到的模型目录**
          （`<安装根>/GPT_SoVITS/pretrained_models`，≈1.15 GB）。代码体 / venv / 依赖 /
          `refs/` 一概不动 ⇒ 重装只需重下 1.15 GB 而不是 15~40 分钟。
        - **全部卸载**（红边镂空）：按 `voice_model.PURGE_TARGETS` 删「代码体 + venv + 依赖 + 模型」
          （≈3.6 GB），**保留** `refs/`、`ffmpeg.exe`、`.git/` 等**非下载所得**的用户资产
          —— 清单与理由见 `docs/02` §22.11。

        ★文案由 `voice_model.uninstall_message(cfg)` 生成（纯函数，可离线断言），
          **不许在这里拼字符串** —— 否则「两档各删什么」这件事就没法在测试里钉住。
        ★三按钮的 `key` **直接就用** `voice_model.UNINSTALL_MODEL / UNINSTALL_ALL`
          （不写 `"model"` / `"all"` 字面量）：弹窗回来的值可以**原样**转交给 `uninstall()`，
          gui 里也就不存在「一份字符串 key + 一份常量」两套说法。
        ★守卫必须先于一切：下载中不许卸载（否则可能删到正在写入的目录）。
        """
        if voice_download.is_running():
            # 按钮虽然禁用着，但这条入口也可能被别处调到（语音指令 / 测试），守卫必须有
            self._msg("正在下载，先点「取消」再卸载。", error=True)
            return
        md = voice_model.model_dir(self.cfg)
        if md is None:
            self._apply_model_state()
            self._msg("没有找到可卸载的模型（当前就是「未下载」）。", error=True)
            return
        chosen = ChoiceDialog.choose(
            self, voice_model.uninstall_message(self.cfg),
            [(voice_model.UNINSTALL_MODEL, "仅模型卸载", "primary"),
             (voice_model.UNINSTALL_ALL, "全部卸载", "danger")],
        )
        # ★`None`（取消 / 关掉窗口）与任何非预期值走同一条路：**一个字都不动**。
        #   按钮的 key 直接就是 `voice_model` 的档位常量 ⇒ 这里不必再把字符串翻译成常量，
        #   也就不会出现「gui 里写死 'model' 字面量、常量改了它不知道」那种漂移。
        if chosen not in (voice_model.UNINSTALL_MODEL, voice_model.UNINSTALL_ALL):
            self._msg("已取消卸载。")
            return
        done = voice_model.uninstall(self.cfg, chosen)
        self._apply_model_state()
        self._refresh_health(True)      # P2：卸载完 ⇒ 重探「模型就位没」
        if not done:
            self._msg("卸载没有完成：还有文件没删掉（可能被别的程序占用），可稍后重试。", error=True)
            return
        if chosen == voice_model.UNINSTALL_MODEL:
            self._msg("模型已卸载（已送进回收站，可还原）。静音模式已锁死在开 —— 没有模型就出不了声。")
        else:
            self._msg("已全部卸载（已送进回收站，可还原）。refs（角色参考音频）、ffmpeg.exe 与 .git "
                      "都保留着；静音模式已锁死在开 —— 没有模型就出不了声。")
