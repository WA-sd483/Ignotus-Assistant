# -*- coding: utf-8 -*-
"""执行手部动作（方案 §5 / §7）：读清单、真实鼠标点击、设置输入框文字、关闭窗口，
以及「怎么判断做成了」的四样对照。

★只能在**工作线程**里调用（`main.py` 起线程 / 经 Qt 信号回主线程）。
★本模块返回的都是**普通数据**（int / str / dict），不含任何 COM 对象。
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

from ..web_guard import normalize_web_url
from . import mouse as _mouse
from . import protocol, safety
from . import snapshot as _snap
from . import uia as _uia
from . import windows as _windows

# 能读地址栏的浏览器进程名（2026-12-19 六改）。
BROWSER_PROCS = ("msedge", "chrome", "firefox", "brave", "opera", "vivaldi")

# 「第一次读到的控件太少」⇒ 隔一会再读，最多三次；低于 8 个仍算读不到（方案 §15）。
MIN_CONTROLS = 8
READ_ATTEMPTS = 3
READ_RETRY_SLEEP = 0.25
# 点击前：控件位置和清单里的相差太大 ⇒ 不点、重新读清单（物理像素）。
POSITION_TOLERANCE = 24
# 点击前：最近 1 秒内老师动过鼠标 / 键盘 ⇒ 等他停下来，最多等 30 秒。
USER_IDLE_QUIET = 1.0
USER_IDLE_WAIT = 30.0
# 关闭窗口后等它消失：最多轮询 8 次 × 0.15 秒。
CLOSE_POLLS = 8
CLOSE_POLL_SLEEP = 0.15
# ★2026-12-20（用户报「点击后截得太快、画面还没加载完」）：屏幕坐标点击完成后
#   先等 **1.2 秒**再交回主线程截「点击后的画面」—— 页面跳转 / 菜单展开 / 新窗口出现
#   都需要一点时间，立刻截只会看到点击前的旧画面。等待仍发生在工作线程里（主线程
#   不卡；这段时间 `hands_task.busy` 仍为 True，住手 / 新一轮会按原 token / seq 作废结果）。
POINT_CLICK_AFTER_S = 1.2


@dataclass
class LookOutcome:
    token: int
    gen: int
    key: str
    status: str                 # ok / not_found / ambiguous / protected / empty / error
    title: str
    notice: str
    context: str
    count: int = 0


@dataclass
class ActOutcome:
    token: int
    gen: int
    new_gen: int
    key: str
    code: str                   # ok / uncertain / failed / forbidden / moved / stale / bad_index / …
    notice: str
    context: str
    title: str = ""
    record: dict | None = None
    result: str = ""            # ok / uncertain / failed / ""（不计入失败）
    counted: bool = True        # 真的做了一个动作（记一步）
    terminal: bool = False      # 任务到此为止：模型只回答，不再接受操作
    stop_reason: str = ""       # terminal 时为什么停下
    has_snapshot: bool = True   # context 里是否带了新清单
    stop_step: int = 0
    # ★2026-12-19 六改：屏幕坐标点击成功后在 main 里自动再截一张「点击后」的画面确认。
    screen_click: bool = False
    point_px: int = 0
    point_py: int = 0


@dataclass
class SwitchOutcome:
    """切换窗口的结果（2026-12-19 三改）。"""

    token: int
    gen: int
    key: str
    status: str                 # ok / listed / not_found / ambiguous / protected / failed / error
    title: str
    notice: str
    context: str
    record: dict | None = None


class HandsActor:
    """执行者：**所有系统调用都走这里**（测试可注入三个假模块）。"""

    def __init__(self, *, uia_mod=None, mouse_mod=None, windows_mod=None,
                 sleep=time.sleep, clock=time.monotonic, self_pid=None):
        self.uia = uia_mod if uia_mod is not None else _uia
        self.mouse = mouse_mod if mouse_mod is not None else _mouse
        self.windows = windows_mod if windows_mod is not None else _windows
        self.sleep = sleep
        self.clock = clock
        self.self_pid = os.getpid() if self_pid is None else int(self_pid)
        self._snapshots = {}
        self._windows = {}

    # ---- 小工具 ----
    def _raw_read(self, hwnd: int) -> list:
        try:
            return list(self.uia.read_controls(int(hwnd)) or [])
        except Exception:  # noqa: BLE001
            return []

    def _read(self, hwnd: int, gen: int):
        """读一次当前窗口（返回 Snapshot 或 None）。"""
        try:
            info = self.windows.window_info(int(hwnd))
        except Exception:  # noqa: BLE001
            info = None
        if not info:
            return None
        raw = self._raw_read(hwnd)
        return _snap.build_snapshot(raw, window=info, gen=int(gen))

    def _empty_like(self, old_snap, gen: int):
        return _snap.Snapshot(gen=int(gen), hwnd=old_snap.hwnd, title=old_snap.title,
                              process=old_snap.process, pid=old_snap.pid,
                              minimized=False, controls=[], windows=())

    # ---- 【看窗口】 ----
    def look(self, token: int, key: str, gen: int, title: str, protected=None) -> LookOutcome:
        title = str(title or "").strip()
        if not title:
            notice = "没有说窗口标题"
            return LookOutcome(token, gen, key, "not_found", "", notice,
                               protocol.final_context(
                                   "没有给出窗口标题。",
                                   extra="请用平常的语气问老师要操作哪个窗口。"))
        try:
            found = list(self.windows.find_windows(title) or [])
        except Exception:  # noqa: BLE001
            found = []
        if not found:
            notice = protocol.not_found_notice(title)
            return LookOutcome(token, gen, key, "not_found", title, notice,
                               protocol.final_context(
                                   f"没有找到标题里带「{title}」的窗口。",
                                   extra="请用你自己的语气告诉老师你找不到这个窗口。"))
        if len(found) > 1:
            names = "、".join(f"「{w.get('title') or ''}」" for w in found[:6])
            notice = protocol.ambiguous_notice(title, len(found))
            return LookOutcome(token, gen, key, "ambiguous", title, notice,
                               protocol.final_context(
                                   f"标题里带「{title}」的窗口有 {len(found)} 个：{names}。",
                                   extra="请用你自己的语气问老师要操作哪一个窗口。"))
        w = dict(found[0])
        if safety.is_protected_window(w, protected, self_pid=self.self_pid):
            notice = protocol.protected_notice(str(w.get("title") or title))
            return LookOutcome(token, gen, key, "protected", str(w.get("title") or title),
                               notice,
                               protocol.final_context(
                                   f"「{w.get('title') or title}」这个窗口不能碰。",
                                   extra="请用你自己的语气告诉老师：这个窗口你不能碰。"))
        hwnd = int(w.get("hwnd") or 0)
        snap = None
        for attempt in range(READ_ATTEMPTS):
            raw = self._raw_read(hwnd)
            snap = _snap.build_snapshot(raw, window=w, gen=int(gen))
            if len(snap.controls) >= MIN_CONTROLS:
                break
            if attempt < READ_ATTEMPTS - 1:
                self.sleep(READ_RETRY_SLEEP)
        if snap is None or len(snap.controls) < MIN_CONTROLS:
            notice = protocol.look_failed_notice(str(w.get("title") or title))
            return LookOutcome(token, gen, key, "empty", str(w.get("title") or title),
                               notice,
                               protocol.final_context(
                                   f"「{w.get('title') or title}」这个窗口读不到控件清单。",
                                   extra="请用你自己的语气告诉老师：这扇窗户里面的东西你碰不到。"))
        self._snapshots[token] = snap
        self._windows[token] = w
        text = _snap.format_snapshot(snap)
        context = (protocol.SNAPSHOT_HEAD.format(title=snap.title) + "\n"
                   + text + "\n" + protocol.OPERATE_TAIL)
        return LookOutcome(token, int(gen), key, "ok", snap.title,
                           protocol.look_notice(snap.title, len(snap.controls)),
                           context, len(snap.controls))

    # ---- 【操作】 ----
    def act(self, token: int, key: str, gen: int, op, protected=None) -> ActOutcome:
        snap = self._snapshots.get(token)
        if snap is None or int(snap.gen) != int(gen):
            return ActOutcome(token, int(gen), int(gen), key, "stale",
                              protocol.stale_notice(), "", snap.title if snap else "",
                              result="", counted=False, has_snapshot=False)
        w = self._windows.get(token) or {
            "hwnd": snap.hwnd, "title": snap.title, "pid": snap.pid,
            "process": snap.process, "minimized": snap.minimized, "windows": snap.windows}
        if safety.is_protected_window(w, protected, self_pid=self.self_pid):
            notice = protocol.protected_notice(snap.title)
            return ActOutcome(token, int(gen), int(gen), key, "forbidden", notice,
                              protocol.final_context(
                                  f"「{snap.title}」这个窗口不能碰，没有执行。",
                                  extra="请用你自己的语气告诉老师：这个窗口你不能碰。"),
                              snap.title, result="", counted=False, terminal=True,
                              stop_reason="blocked", has_snapshot=False)
        if str(getattr(op, "verb", "")) == "close":
            return self._do_close(token, key, gen, snap, op)
        return self._do_control(token, key, gen, snap, op)

    # —— 点击 / 勾选 / 取消勾选 / 展开 / 输入 ——
    def _do_control(self, token: int, key: str, gen: int, snap, op) -> ActOutcome:
        idx = int(getattr(op, "index", 0) or 0)
        ctrl = next((c for c in snap.controls if int(c.index) == idx), None)
        if ctrl is None:
            notice = f"清单里没有第 {idx} 项，没有执行"
            return ActOutcome(token, int(gen), int(gen), key, "bad_index", notice,
                              protocol.result_context(
                                  f"{notice}（有效编号是 1~{len(snap.controls)}）。",
                                  _snap.format_snapshot(snap), title=snap.title),
                              snap.title, result="failed", counted=False)
        verdict = safety.classify_control(role=ctrl.role, name=ctrl.name,
                                          is_password=ctrl.password)
        if verdict == "forbidden" or (getattr(op, "verb", "") == "input"
                                     and safety.classify_text(ctrl.label) == "forbidden"):
            notice = protocol.forbidden_notice(ctrl.label)
            return ActOutcome(token, int(gen), int(gen), key, "forbidden", notice,
                              protocol.final_context(
                                  f"「{ctrl.label}」这个控件不能碰，没有操作。",
                                  extra="请用你自己的语气如实告诉老师，这个控件不能碰、没有操作。"),
                              snap.title, result="", counted=False, terminal=True,
                              stop_reason="blocked", has_snapshot=False)
        verb = str(getattr(op, "verb", ""))
        if verb == "input":
            return self._do_input(token, key, gen, snap, ctrl, op)

        hwnd = int(snap.hwnd)
        # ① 最小化 ⇒ 先恢复到屏幕上
        if self.windows.is_minimized(hwnd):
            self.windows.restore(hwnd)
            self.sleep(0.25)
        # ② 提到其他窗口前面（不抢键盘焦点）
        self.windows.bring_to_front(hwnd)
        self.sleep(0.05)
        cx, cy = ctrl.center
        # ③ 检查这个点上露出来的是不是目标窗口（被挡住就不点；重做②再看一次）
        if int(self.mouse.window_at_point(cx, cy) or 0) != hwnd:
            self.windows.bring_to_front(hwnd)
            self.sleep(0.12)
            if int(self.mouse.window_at_point(cx, cy) or 0) != hwnd:
                notice = protocol.covered_notice()
                return ActOutcome(token, int(gen), int(gen), key, "covered", notice,
                                  protocol.final_context(
                                      f"「{ctrl.label}」被别的窗口挡住了，没有点击。",
                                      extra="请用你自己的语气告诉老师现在点不到，并说明已经做到了哪一步。"),
                                  snap.title, result="", counted=False, terminal=True,
                                  stop_reason="covered", has_snapshot=False)
        # ④ 最近 1 秒内老师动过鼠标 / 键盘 ⇒ 等停下来，最多 30 秒
        try:
            idle_ok = bool(self.mouse.wait_for_idle(
                USER_IDLE_WAIT, USER_IDLE_QUIET, sleep=self.sleep, clock=self.clock))
        except TypeError:
            idle_ok = bool(self.mouse.wait_for_idle(USER_IDLE_WAIT, USER_IDLE_QUIET))
        if not idle_ok:
            notice = protocol.busy_notice()
            return ActOutcome(token, int(gen), int(gen), key, "user_busy", notice,
                              protocol.final_context(
                                  f"{notice}，没有点击。",
                                  extra="请用你自己的语气告诉老师：她一直在用电脑，所以先停下来了。"),
                              snap.title, result="", counted=False, terminal=True,
                              stop_reason="user_busy", has_snapshot=False)
        # ⑤ 重新读一次控件的位置：相差太大 ⇒ 不点，把新清单交回模型
        probe = self._read(hwnd, int(gen) + 1)
        now_ctrl = _snap.refind(ctrl, probe.controls) if probe is not None else None
        if probe is None or now_ctrl is None:
            probe = probe or self._empty_like(snap, int(gen) + 1)
            probe.gen = int(gen) + 1
            self._snapshots[token] = probe
            notice = protocol.moved_notice()
            return ActOutcome(token, int(gen), int(gen) + 1, key, "moved", notice,
                              protocol.result_context(notice, _snap.format_snapshot(probe),
                                                      title=probe.title),
                              probe.title, result="", counted=False, has_snapshot=True)
        ox, oy = ctrl.center
        nx, ny = now_ctrl.center
        if abs(nx - ox) + abs(ny - oy) > POSITION_TOLERANCE:
            self._snapshots[token] = probe
            notice = protocol.moved_notice()
            return ActOutcome(token, int(gen), int(gen) + 1, key, "moved", notice,
                              protocol.result_context(notice, _snap.format_snapshot(probe),
                                                      title=probe.title),
                              probe.title, result="", counted=False, has_snapshot=True)
        cx, cy = nx, ny
        # ⑥ 鼠标移到控件中心，按下，抬起（留在原地）
        self.mouse.click_at(int(cx), int(cy))
        new_gen = int(gen) + 1
        new_snap = self._read(hwnd, new_gen)
        if new_snap is None:
            new_snap = self._empty_like(snap, new_gen)
        changed, detail = _snap.outcome_changed(snap, new_snap, ctrl)
        for delay in (0.220, 0.160):          # 0 / 220 / 380 毫秒各读一次
            self.sleep(delay)
            if changed:
                break
            nxt = self._read(hwnd, new_gen)
            if nxt is None:
                break
            new_snap = nxt
            changed, detail = _snap.outcome_changed(snap, new_snap, ctrl)
        self._snapshots[token] = new_snap
        label = now_ctrl.label
        if changed:
            notice = f"已点击「{label}」，{detail}"
            result = "ok"
            code = "ok"
        elif ctrl.role in _snap.FOCUS_ONLY_ROLES:
            notice = f"已点击「{label}」，无法确认"
            result = "uncertain"
            code = "uncertain"
        else:
            notice = f"已点击「{label}」，没有确认到变化"
            result = "failed"
            code = "failed"
        what_word = {"click": "点击了", "check": "勾选了", "uncheck": "取消勾选了",
                     "expand": "展开了"}.get(verb, "点击了")
        entry = protocol.make_record_entry(
            snap.title, f"{what_word}「{label}」",
            "ok" if result == "ok" else ("uncertain" if result == "uncertain" else "failed"))
        context = protocol.result_context(notice, _snap.format_snapshot(new_snap),
                                          title=new_snap.title)
        return ActOutcome(token, int(gen), new_gen, key, code, notice, context,
                          snap.title, record=entry, result=result, counted=True,
                          has_snapshot=True)

    # —— 输入文字（调用输入框的「设置文字」接口，不走鼠标和键盘） ——
    def _do_input(self, token: int, key: str, gen: int, snap, ctrl, op) -> ActOutcome:
        text = str(getattr(op, "text", "") or "")
        target = {"role": ctrl.role, "name": ctrl.name,
                  "automation_id": ctrl.automation_id, "rect": ctrl.rect}
        try:
            ok, reason = self.uia.set_value(int(snap.hwnd), target, text)
        except Exception:  # noqa: BLE001
            ok, reason = False, "error"
        new_gen = int(gen) + 1
        new_snap = self._read(int(snap.hwnd), new_gen) or self._empty_like(snap, new_gen)
        self._snapshots[token] = new_snap
        label = ctrl.label
        if ok:
            notice = protocol.input_notice(label)
            entry = protocol.make_record_entry(
                snap.title, f"在「{label}」里输入了「{protocol._clip(text)}」", "ok",
                input_text=text)
            return ActOutcome(token, int(gen), new_gen, key, "ok", notice,
                              protocol.result_context(notice, _snap.format_snapshot(new_snap),
                                                      title=new_snap.title),
                              snap.title, record=entry, result="ok", counted=True)
        if reason in ("unsupported", "readonly"):
            notice = protocol.input_failed_notice(label)
            context_result = f"「{label}」这个输入框我填不了。"
        else:
            notice = f"「{label}」里没有输入成功"
            context_result = notice
        entry = protocol.make_record_entry(
            snap.title, f"在「{label}」里输入了「{protocol._clip(text)}」", "failed",
            input_text=text)
        return ActOutcome(token, int(gen), new_gen, key, "failed", notice,
                          protocol.result_context(context_result,
                                                  _snap.format_snapshot(new_snap),
                                                  title=new_snap.title),
                          snap.title, record=entry, result="failed", counted=True)

    # —— 点击屏幕坐标（2026-12-18 二改，与视觉配合）——
    # 坐标是**模型看到的那张截图画布**的像素；`view` = 那块屏的物理矩形 + 画布尺寸（都是普通数字）。
    # 与控件点击同一个安全口径：手不碰的窗口（含本软件自己的窗口）绝不点；点之前等你停手（最多 30 秒）；
    # 屏幕上的点击没法用 UIA 读回来确认 ⇒ 如实说「已点击屏幕 (x, y)，无法确认」（不算失败）。
    def click_point(self, token: int, key: str, gen: int, view: dict, x: int, y: int,
                    protected=None) -> ActOutcome:
        try:
            cw = int((view or {}).get("canvas_w") or 0)
            ch = int((view or {}).get("canvas_h") or 0)
            rect = (int(view.get("left") or 0), int(view.get("top") or 0),
                    int(view.get("width") or 0), int(view.get("height") or 0))
        except (TypeError, ValueError, AttributeError):
            cw, ch, rect = 0, 0, (0, 0, 0, 0)
        if not _mouse.in_canvas(x, y, cw, ch) or rect[2] <= 0 or rect[3] <= 0:
            notice = protocol.point_bad_notice()
            return ActOutcome(token, int(gen), int(gen), key, "bad_point", notice,
                              f"[操作结果] {notice}。画面尺寸是 {cw}×{ch}，坐标要满足 "
                              f"0≤x<{cw}、0≤y<{ch}；请重新给坐标，或者重新看屏幕。",
                              "屏幕", result="failed", counted=False, has_snapshot=False)
        px, py = _mouse.map_canvas_point(x, y, cw, ch, rect)

        def _protected_at(hwnd) -> bool:
            if not hwnd:
                return False
            try:
                info = self.windows.window_info(int(hwnd)) or {}
            except Exception:  # noqa: BLE001
                info = {}
            if not info:
                return False
            return safety.is_protected_window(info, protected, self_pid=self.self_pid)

        def _blocked():
            notice = protocol.point_forbidden_notice()
            return ActOutcome(
                token, int(gen), int(gen), key, "forbidden", notice,
                protocol.final_context(
                    f"{notice}。",
                    extra="请用你自己的语气告诉老师：那个位置是不能碰的窗口，没有点击。"),
                "屏幕", result="", counted=False, terminal=True,
                stop_reason="blocked", has_snapshot=False)

        hwnd0 = int(self.mouse.window_at_point(px, py) or 0)
        if _protected_at(hwnd0):
            return _blocked()
        # 你最近 1 秒动过鼠标 / 键盘 ⇒ 等停下来，最多 30 秒
        try:
            idle_ok = bool(self.mouse.wait_for_idle(
                USER_IDLE_WAIT, USER_IDLE_QUIET, sleep=self.sleep, clock=self.clock))
        except TypeError:
            idle_ok = bool(self.mouse.wait_for_idle(USER_IDLE_WAIT, USER_IDLE_QUIET))
        if not idle_ok:
            notice = protocol.busy_notice()
            return ActOutcome(token, int(gen), int(gen), key, "user_busy", notice,
                              protocol.final_context(
                                  f"{notice}，没有点击。",
                                  extra="请用你自己的语气告诉老师：她一直在用电脑，所以先停下来了。"),
                              "屏幕", result="", counted=False, terminal=True,
                              stop_reason="user_busy", has_snapshot=False)
        # 等完再看一眼：鼠标下的窗口换了 ⇒ 画面可能已经变了，不点、让她重新看屏幕
        hwnd1 = int(self.mouse.window_at_point(px, py) or 0)
        if hwnd1 != hwnd0:
            notice = protocol.screen_changed_notice()
            return ActOutcome(token, int(gen), int(gen), key, "changed", notice,
                              protocol.need_screen_context(notice), "屏幕",
                              result="", counted=False, has_snapshot=False)
        if _protected_at(hwnd1):
            return _blocked()
        # 真实鼠标点下去（留在原地）
        self.mouse.click_at(int(px), int(py))
        # 等页面 / 菜单把点击后的画面画出来，main 收到结果后再截图才能看到真正的新画面。
        self.sleep(POINT_CLICK_AFTER_S)
        notice = protocol.point_click_notice(px, py)
        entry = protocol.make_record_entry(
            "", f"在屏幕上的 ({px}, {py}) 点击了一下", "uncertain")
        return ActOutcome(token, int(gen), int(gen), key, "uncertain", notice,
                          protocol.point_result_context(px, py), "屏幕",
                          record=entry, result="uncertain", counted=True,
                          terminal=False, has_snapshot=False,
                          screen_click=True, point_px=int(px), point_py=int(py))

    # —— 读当前浏览器地址栏（2026-12-19 六改）——
    def browser_url(self) -> str:
        """从**当前浏览器窗口的地址栏**（UIA 的 Edit 控件）读当前网址；读不到返回 ""。

        ★为什么要有这个：老师说「记住这个网页」时，模型看截图抄地址栏**不可靠**
        （真机日志：它输出了占位文字「当前网页的网址」→ 账号里什么也没存下 → 之后打开失败）。
        Edge 的地址栏在 UIA 里是 `Edit` name=「地址和搜索栏」value=https://…（Chrome 英文版是 Address and search bar），
        `uia.read_controls(hwnd)` 已经能读到 → 直接用真实值，不靠模型 OCR。
        先看前台窗口（是浏览器就用它），否则按 z 序找第一个浏览器窗口。只在工作线程调用。
        """
        try:
            fg = int(self.windows.foreground_window() or 0)
        except Exception:  # noqa: BLE001
            fg = 0
        try:
            wins = list(self.windows.list_windows() or [])
        except Exception:  # noqa: BLE001
            wins = []
        order = []
        if fg:
            order.append(fg)
        for w in wins:
            p = str(w.get("process") or "").lower()
            stem = p[:-4] if p.endswith(".exe") else p
            if stem in BROWSER_PROCS:
                try:
                    order.append(int(w.get("hwnd") or 0))
                except (TypeError, ValueError):
                    pass
        seen = set()
        for hwnd in order:
            if not hwnd or hwnd in seen:
                continue
            seen.add(hwnd)
            try:
                controls = list(self.uia.read_controls(int(hwnd)) or [])
            except Exception:  # noqa: BLE001
                continue
            # 1) 地址栏：Edit 的 name 带「地址 / 搜索栏 / address / url」等字
            for c in controls:
                if str(c.get("role") or "") != "Edit":
                    continue
                nm = str(c.get("name") or "")
                low = nm.lower()
                if not ("地址" in nm or "搜索栏" in nm or "address" in low
                        or "search bar" in low or "url" in low):
                    continue
                url = normalize_web_url(str(c.get("value") or "").strip())
                if url:
                    return url
            # 2) 兜底：任意一个 Edit 的值本身就是 http(s) 地址
            for c in controls:
                if str(c.get("role") or "") != "Edit":
                    continue
                url = normalize_web_url(str(c.get("value") or "").strip())
                if url:
                    return url
        return ""

    # —— 切换窗口（2026-12-19 三改）——
    # 场景：浏览器有两个窗口（A / B），浏览器最小化了、屏幕上是桌面或其他软件 ——
    #       说一句【切换窗口】B → 按标题 / 程序名在**全部顶层窗口（含最小化的）**里找 → 恢复并调到前台。
    # 不带文字 ⇒ 只把当前窗口列表（含「已最小化」标记）交回模型，让它挑；
    # 找不到 / 多个同名 ⇒ 也把列表交回模型（不猜、不硬选）；受保护窗口不切。
    def switch_window(self, token: int, key: str, gen: int, query: str,
                      protected=None) -> SwitchOutcome:
        q = str(query or "").strip()
        try:
            all_wins = list(self.windows.list_windows() or [])
        except Exception:  # noqa: BLE001
            all_wins = []

        def _is_own(w) -> bool:
            try:
                return int(w.get("pid") or 0) == int(self.self_pid)
            except (TypeError, ValueError):
                return False

        def _is_shell(w) -> bool:
            return str(w.get("class_name") or "") in (
                "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW",
                "Windows.UI.Core.CoreWindow")

        def _is_prot(w) -> bool:
            return safety.is_protected_window(w, protected, self_pid=self.self_pid)

        visible = [w for w in all_wins if not _is_own(w) and not _is_shell(w)]
        switchable = [w for w in visible if not _is_prot(w)]
        if not q:
            return SwitchOutcome(token, gen, key, "listed", "",
                                 protocol.switch_listed_notice(),
                                 protocol.window_list_context(switchable))
        ql = q.lower()

        def _match(w) -> bool:
            return (ql in str(w.get("title") or "").lower()
                    or ql in str(w.get("process") or "").lower())

        hits = [w for w in switchable if _match(w)]
        if not hits:
            blocked = [w for w in visible if _is_prot(w) and _match(w)]
            if blocked:
                btitle = str(blocked[0].get("title") or q)
                return SwitchOutcome(
                    token, gen, key, "protected", btitle,
                    protocol.switch_protected_notice(btitle),
                    protocol.final_context(
                        f"「{btitle}」这个窗口在「禁止点击窗口」名单里，没有切换。",
                        extra="请用你自己的语气告诉老师：这个窗口你不能碰。"))
            note = (f"没有找到标题或程序名里带「{q}」的窗口。"
                    "下面列出了当前打开的窗口（包括最小化的），请从中挑一个：")
            return SwitchOutcome(token, gen, key, "not_found", "",
                                 protocol.switch_not_found_notice(q),
                                 protocol.window_list_context(switchable, note=note))
        if len(hits) > 1:
            titles = "、".join("《" + str(w.get("title") or "")[:60] + "》" for w in hits[:8])
            note = (f"标题或程序名里带「{q}」的窗口有 {len(hits)} 个：{titles}。"
                    "请用更完整的标题再输出【切换窗口】；或者从下面的列表里挑一个：")
            return SwitchOutcome(token, gen, key, "ambiguous", "",
                                 protocol.switch_ambiguous_notice(q, len(hits)),
                                 protocol.window_list_context(switchable, note=note))
        w = hits[0]
        hwnd = int(w.get("hwnd") or 0)
        title = str(w.get("title") or "")
        was_minimized = bool(w.get("minimized"))
        ok = False
        try:
            ok = bool(self.windows.activate_window(hwnd))
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            self.sleep(0.15)
            try:
                ok = bool(self.windows.activate_window(hwnd))
            except Exception:  # noqa: BLE001
                ok = False
        if not ok:
            return SwitchOutcome(
                token, gen, key, "failed", title,
                protocol.switch_failed_notice(title),
                protocol.switch_failed_context(title),
                record=protocol.make_record_entry("", f"切换到「{title}」窗口", "failed"))
        entry = protocol.make_record_entry("", f"把「{title}」窗口调到了最前面", "ok")
        return SwitchOutcome(token, gen, key, "ok", title,
                             protocol.switch_notice(title),
                             protocol.switch_result_context(title,
                                                            was_minimized=was_minimized),
                             record=entry)

    # —— 关闭窗口（方案 §7：直接关，不弹确认卡；弹出「是否保存」⇒ 停下来问老师） ——
    def _do_close(self, token: int, key: str, gen: int, snap, op) -> ActOutcome:
        hwnd = int(snap.hwnd)
        title = snap.title
        before = [int(w[0]) for w in (snap.windows or ()) if w]
        try:
            self.uia.close_window(hwnd)
        except Exception:  # noqa: BLE001
            pass
        gone = False
        new_wins = []
        for _ in range(CLOSE_POLLS):
            self.sleep(CLOSE_POLL_SLEEP)
            try:
                gone = not bool(self.windows.window_exists(hwnd))
            except Exception:  # noqa: BLE001
                gone = False
            try:
                new_wins = list(self.windows.new_windows_for_pid(int(snap.pid), before) or [])
            except Exception:  # noqa: BLE001
                new_wins = []
            if gone or new_wins:
                break
        if new_wins:
            notice = protocol.dialog_notice(title)
            entry = protocol.make_record_entry(title, f"关闭了「{title}」窗口", "failed")
            return ActOutcome(token, int(gen), int(gen), key, "dialog", notice,
                              protocol.final_context(
                                  f"「{title}」弹出了对话框（可能是问要不要保存）。{notice}。",
                                  extra="请用你自己的语气问老师这个对话框要怎么选，不要替老师选。"),
                              title, record=entry, result="failed", counted=True,
                              terminal=True, stop_reason="dialog", has_snapshot=False)
        if gone:
            notice = protocol.closed_notice(title)
            entry = protocol.make_record_entry(title, f"关闭了「{title}」窗口", "ok")
            context = (f"[操作结果] {notice}。\n"
                       "如果已经完成，就照常回答老师；还要操作别的窗口，就输出【看窗口】和窗口标题。")
            return ActOutcome(token, int(gen), int(gen), key, "ok", notice, context,
                              title, record=entry, result="ok", counted=True,
                              terminal=False, has_snapshot=False)
        new_snap = self._read(hwnd, int(gen) + 1) or self._empty_like(snap, int(gen) + 1)
        self._snapshots[token] = new_snap
        notice = protocol.close_failed_notice(title)
        entry = protocol.make_record_entry(title, f"关闭了「{title}」窗口", "failed")
        return ActOutcome(token, int(gen), int(gen) + 1, key, "failed", notice,
                          protocol.result_context(notice, _snap.format_snapshot(new_snap),
                                                  title=new_snap.title),
                          title, record=entry, result="failed", counted=True,
                          has_snapshot=True)


__all__ = ["ActOutcome", "HandsActor", "LookOutcome", "SwitchOutcome", "MIN_CONTROLS",
           "POSITION_TOLERANCE"]
