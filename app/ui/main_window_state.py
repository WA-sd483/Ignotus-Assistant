# -*- coding: utf-8 -*-
"""Verbatim MainWindowStateMixin methods for MainWindow."""
from .common import *

class MainWindowStateMixin:

    def sync_patpat_mode(self, on: bool) -> None:
        """从别处（右键菜单）切了 patpat 模式后，把通用设置里那一行的**滑块**同步过来。

        与 `sync_mute_mode` 同一套写法：**只同步这一行、不整页重建**。面板若还没建好就跳过。
        """
        self.sync_setting("patpat_mode", bool(on))

    def set_pet_lock_cb(self, cb):
        """设置「桌宠固定被切换」的通知（通用设置里那个滑块）。

        写法与 `set_patpat_mode_cb` 一样：固定状态**在桌宠那边**（拖动行为归它管），
        所以这里注册的回调要去 `pet.set_locked()` —— 桌宠那边切完会从它自己的切换回调里
        弹提示、并回同步这一行。★与 patpat 的差别只有一点：初始值由 main.py 从 cfg 注入。
        """
        self._on_pet_lock = cb

    def notify_pet_lock(self, on: bool) -> None:
        """跑一次「桌宠固定被切换」的通知（main.py 还没接上时什么也不做）。"""
        if self._on_pet_lock is not None:
            self._on_pet_lock(bool(on))

    def sync_pet_lock(self, on: bool) -> None:
        """从别处（右键菜单）切了「桌宠固定」后，把通用设置里那一行的**滑块**同步过来。

        与 `sync_patpat_mode` 同一套写法：**只同步这一行、不整页重建**。面板若还没建好就跳过。
        """
        self.sync_setting("lock_pet", bool(on))

    def set_volume_cb(self, cb):
        """设置「通用设置 → 音量」改动后的回调（main.py 注入）。

        与 `set_mute_mode_cb` 同一个写法：设置页自己已经落过 cfg，这里注册的回调负责
        「让桌宠那条音量条与 TTS 增益跟上」—— 别重复写盘。菜单里那条音量条改音量走的是
        `PetWindow._on_volume`，两条路都收敛到 main 的同一个函数。
        """
        self._on_volume = cb

    def notify_volume(self, value: float) -> None:
        """跑一次「音量被设置页改了」的通知（main.py 还没接上时什么也不做）。"""
        if self._on_volume is not None:
            self._on_volume(float(value))

    def sync_volume(self, value: float) -> None:
        """从别处（桌宠菜单 / 语音）改了音量后，**只同步设置页那一行**。

        与 `sync_mute_mode` 同一套写法：不整页重建 —— 重建会打断正在进行的动画，
        也可能销毁别处正在用的控件。`notify=False` 保证不会回环。
        """
        self.sync_setting("volume", float(value))

    def set_pet_side_cb(self, cb):
        """设置「角色默认位置被切换」的通知（通用设置里那颗两段式切换件，2026-10-06 `rev57`）。

        与 `set_volume_cb` 同一个写法：设置页自己已经落过 cfg、也在底部提示过了，这里注册的回调
        只负责「把桌宠挪到新的默认位置」—— 别重复写盘 / 发消息。
        """
        self._on_pet_side = cb

    def notify_pet_side(self, side) -> None:
        """跑一次「桌宠默认位置被切换」的通知（main.py 还没接上时什么也不做）。"""
        if self._on_pet_side is not None:
            self._on_pet_side(str(side))

    def sync_pet_side(self, side) -> None:
        """从别处改了「角色默认位置」后，**只同步设置页那一行**（与 `sync_volume` 同一套写法）。

        ★目前唯一的入口就是设置页那颗切换件（它自己已经切过视觉，这里等于幂等兜底）；这个接口是给
          「以后右键菜单 / 语音也能改侧别」留的**同一个出口** —— 真接上第二条入口时，那一行必须
          跟着动，别再各写一份同步。
        """
        self.sync_setting("pet_default_side", str(side))

    def close_action(self):
        """关闭主界面时的行为：tray=最小化到托盘，quit=关闭软件。"""
        action = (self.cfg.get("general") or {}).get("close_action", "tray")
        return action if action in ("tray", "quit") else "tray"

    def set_current_role(self, key):
        """供 main.py switch_role 调用：更新头像/名字/聊天历史，并触发 _role_change_cb。"""
        if not key or key == self._current_role_key:
            return
        self.cfg["current_role"] = key
        save_config(self.cfg)
        self._set_role(key)
        self._load_chat_history()
        if self._role_change_cb:
            self._role_change_cb(key)

    def get_current_role(self):
        return self._current_role_key

    # ---- 聊天记录（仅内存，重启清空；切换面板/角色保留）----
    def _save_chat_message(self, role_key, role, text):
        hist = self._chat_history.setdefault(role_key, [])
        hist.append({"role": role, "text": text})
        if len(hist) > self._chat_max:
            del hist[: len(hist) - self._chat_max]

    def _load_chat_history(self):
        """从内存加载当前角色的聊天历史到右侧聊天面板。"""
        self._chat_view.clear()
        hist = self._chat_history.get(self._current_role_key, [])
        if not hist:
            return
        for m in hist:
            if m["role"] == "assistant":
                role = self.cfg["roles"].get(self._current_role_key, {})
                # ★必须走**同一个**拆显示纯函数（`display_segments`）：实时显示时怎么拆，
                #   这里就怎么还原 —— 否则切页 / 换角色后同一句话会变样（方案 §13.2 #3）。
                #   头像 / 组内间距同理：**同一个组**（`begin_reply_group` + `add_segment`，
                #   判据是 `split_reply.segment_avatar`）⇒ 重建出来与实时显示一模一样。
                _name = role.get("name", "")
                for i, seg in enumerate(display_segments(self.cfg, m["text"])):
                    if i == 0:
                        self._chat_view.begin_reply_group(
                            self._current_role_key, _name, seg, ink=False)
                    else:
                        self._chat_view.add_segment(
                            self._current_role_key, _name, seg, ink=False)
            elif m["role"] == "user":
                self._chat_view.add_bubble("user", "你", m["text"], ink=False)
            elif m["role"] == "vision":
                # 视觉留痕（2026-12-17）：每次发送屏幕画面都在聊天区留一条灰字；
                # 只在本次运行的内存聊天记录里，重启不保留（图片本来就不落盘）。
                self._chat_view.add_system(m["text"])
            elif m["role"] == "hands":
                # 手部操作留痕（2026-12-18）：每一步的灰字（已点击 / 已读取 …）；
                # 与视觉留痕同一套 —— 只在本次运行的内存聊天记录里，重启不保留。
                self._chat_view.add_system(m["text"])
            elif m["text"] in STARTUP_STATUS_TEXTS:
                self._chat_view.add_system(m["text"])

    # ---- 视觉（2026-12-17）：设置页回调 / 用户互动回调（main.py 注入）----
    def set_vision_enabled_cb(self, cb):
        self._on_vision_enabled = cb

    def notify_vision_enabled(self, on: bool) -> None:
        if self._on_vision_enabled is not None:
            self._on_vision_enabled(bool(on))

    def set_vision_live_cb(self, cb):
        self._on_vision_live = cb

    def notify_vision_live_enabled(self, on: bool) -> None:
        if self._on_vision_live is not None:
            self._on_vision_live(bool(on))

    def set_vision_rate_cb(self, cb):
        self._on_vision_rate = cb

    def notify_vision_rate(self, value) -> None:
        if self._on_vision_rate is not None:
            self._on_vision_rate(str(value))

    # ---- 手（2026-12-18）：设置页「手」开关回调（main.py 注入）----
    def set_hands_enabled_cb(self, cb):
        self._on_hands_enabled = cb

    def notify_hands_enabled(self, on: bool) -> None:
        if self._on_hands_enabled is not None:
            self._on_hands_enabled(bool(on))

    def set_user_interaction_cb(self, cb):
        self._user_interaction_cb = cb

    def mark_quitting(self):
        """标记「正在退出」。

        退出流程里 app.quit() 会让 Qt 关闭所有顶层窗口（从而再次进入 closeEvent）。
        若不标记，closeEvent 会在「关闭软件」分支再次调用退出回调，形成
        closeEvent → quit → closeEvent 的死循环（表现为只关掉了桌宠、主窗口还在且退不掉）。
        """
        self._quitting = True

    def closeEvent(self, event):
        # 关闭行为由「设置 → 通用设置」决定：tray=最小化到托盘（默认）| quit=关闭软件
        # 关键：不要在「关闭软件」分支里 event.ignore()，否则 app.quit() 触发的关闭会被拦下，
        # 再次进入本方法 → 死循环。这里必须放行事件，让窗口真正关闭，退出流程才能走完。
        if self._quitting:
            event.accept()
            return
        if self.close_action() == "quit" and self._quit_app is not None:
            self._quitting = True
            event.accept()
            self._quit_app()
            return
        if self._hide_to_tray:
            event.ignore()
            self.hide()
            self._hide_to_tray()
        else:
            event.accept()

    # ---- 窗口控制（自定义标题栏）----
    def showNormal(self):
        super().showNormal()
