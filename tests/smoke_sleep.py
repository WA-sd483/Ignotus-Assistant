# -*- coding: utf-8 -*-
"""冒烟测试：静音模式下的「睡下」语义 —— 说了「休息吧」就不许再被叫醒去聆听/回复。

用户报的 bug（静音模式）：
    给出「休息吧」进入待机后，**她仍然会聆听下一条指令并回复**。

根因是两个条件叠加（缺一不可）：
  1. 静音模式没有音频，文字一显示就 `rearm_listening()` 把聆听接回来 —— 这是**刻意**的
     （没有声音在播，不该拖着不让用户下一条指令），副作用是用户能在「说话态」还没结束
     （`silent_hold` 窗口）时就说出「休息吧」；
  2. 此时**上一条回复的收尾还没发生**。`go_idle()` 关掉聆听之后，那份迟到的收尾走到
     `tts_done → back_to_listening()` —— 把聆听接回来、桌宠姿态也从 idle 翻回 listening，
     于是「说了休息吧，她还在听、还在答」。

修法（`app/main.py`）：
  - 新增 `asleep` 标志；`go_idle()` 置位 + 掐掉在途流水线（并顺手把用户点名的「打开类」
    动作落掉，别因为掐回复而吞掉一个已经过权限校验的指令）；
  - `rearm_listening()` / `back_to_listening()` 在 `asleep` 时**直接返回**（连桌宠姿态一起挡）；
  - 三条「显示回复」的入口（`on_speak_started` / `_reply_text_fallback` / `on_tts_ready`）
    加 `asleep` 守卫，丢掉睡下之后才到的回复；
  - `on_text()` 命中唤醒词时**解除** `asleep`，否则会「叫醒了却只答一句、之后又聋了」。

本套件分两层：
  1. 结构层（AST）：守卫必须**真的在**那四个函数里。删掉守卫不会让别的测试变红，
     所以这里钉死（本项目的一贯做法：给「已经修好的东西」补反向/正向断言）。
  2. 行为层：用 `tests/sleep_probe.py` 在子进程里真实跑 `app.main.main()`，按脚本注入
     语音识别结果，检查「睡下之后」的桌宠姿态 / 消息条数 / AI 调用次数。
     **流式主路径与非流式回退路径各跑一遍** —— 后者挂的是裸 `QTimer`，`cancel()` 管不着，
     只能靠 `back_to_listening` 的守卫挡住，不跑它就验不到。

跑法（在项目根目录）：
    .venv\\Scripts\\python.exe tests\\smoke_sleep.py
"""
import ast
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
try:  # 控制台重定向时保证中文输出可读
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

fails = []
total = [0]


def check(name, ok, detail=""):
    total[0] += 1
    print(("OK   " if ok else "FAIL ") + name + (f"   [{detail}]" if detail and not ok else ""))
    if not ok:
        fails.append(name)


# ========== 1. 结构层（AST）：守卫必须在位 ==========
print("== 1. 代码结构：asleep 守卫在位 ==")

_SRC = (BASE / "app" / "main.py").read_text(encoding="utf-8")
_TREE = ast.parse(_SRC)


def _func(name):
    for node in ast.walk(_TREE):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    return None


def _body_wo_docstring(node):
    return [s for s in node.body
            if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]


def _mentions(node, name):
    return any(isinstance(n, ast.Name) and n.id == name for n in ast.walk(node))


def _first_stmt_is_asleep_guard(node):
    body = _body_wo_docstring(node)
    if not body:
        return False
    first = body[0]
    if not isinstance(first, ast.If):
        return False
    return any(isinstance(n, ast.Name) and n.id == "asleep" for n in ast.walk(first.test))


def _sets_asleep(node, value):
    for n in ast.walk(node):
        if isinstance(n, ast.Assign) and len(n.targets) == 1:
            t = n.targets[0]
            if (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name)
                    and t.value.id == "asleep"
                    and isinstance(n.value, ast.Constant) and n.value.value is value):
                return True
    return False


def _calls_cancel(node):
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and n.func.attr == "cancel" for n in ast.walk(node))


def _sets_awake(node, value):
    """函数体里有没有 `awake["v"] = <value>`（字面量）。

    ★与 `_sets_asleep` 同款，只是换个标志 —— 「已经醒着」这件事必须留痕，
      否则「思考/说话那几秒里再喊唤醒词」就又走一遍唤醒流程（2026-09-27 的 bug）。
    """
    for n in ast.walk(node):
        if isinstance(n, ast.Assign) and len(n.targets) == 1:
            t = n.targets[0]
            if (isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name)
                    and t.value.id == "awake"
                    and isinstance(n.value, ast.Constant) and n.value.value is value):
                return True
    return False


def _if_tests_awake(node):
    """函数体里有没有一个 `if` 的**条件**用到 `awake`（唤醒流程的成立条件）。"""
    for n in ast.walk(node):
        if isinstance(n, ast.If) and _mentions(n.test, "awake"):
            return True
    return False


def _calls_func(node, name):
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            if (isinstance(f, ast.Name) and f.id == name) or \
               (isinstance(f, ast.Attribute) and f.attr == name):
                return True
    return False


for _fn in ("go_idle", "rearm_listening", "back_to_listening", "on_text",
            "on_speak_started", "_reply_text_fallback", "on_tts_ready",
            "on_tts_reveal"):        # rev63：非流式回退的开场（文字挂在声音开场回调上）

    check(f"main.py 里能找 {_fn}()", _func(_fn) is not None)

_go, _rearm, _back = _func("go_idle"), _func("rearm_listening"), _func("back_to_listening")
check("go_idle：置位 asleep（睡下的唯一入口）", _go is not None and _sets_asleep(_go, True))
check("go_idle：掐掉在途回复流水线（否则它的收尾会把聆听接回来）",
      _go is not None and _calls_cancel(_go))
check("go_idle：顺手把待执行的「打开类」动作落掉（别吞掉已过权限校验的指令）",
      _go is not None and _calls_func(_go, "_run_pending_action"))
check("rearm_listening：第一条就是 asleep 守卫（不许把聆听接回来）",
      _rearm is not None and _first_stmt_is_asleep_guard(_rearm))
check("back_to_listening：第一条就是 asleep 守卫（连桌宠姿态一起挡住）",
      _back is not None and _first_stmt_is_asleep_guard(_back))
check("on_text：唤醒时解除 asleep（否则叫醒后只答一句、之后又聋了）",
      _func("on_text") is not None and _sets_asleep(_func("on_text"), False))
for _fn in ("on_speak_started", "_reply_text_fallback", "on_tts_ready",
            "on_tts_reveal"):
    check(f"{_fn}：丢弃睡下之后才到的回复",
          _func(_fn) is not None and _mentions(_func(_fn), "asleep"))

# ---- ★「反复被唤醒」（2026-09-27 用户报：叫出角色名唤醒后，再喊唤醒词会显示反复被唤醒）----
print()
print("== 1b. 代码结构：醒着时再喊唤醒词，不许重走唤醒流程 ==")
_ot = _func("on_text")
_gi2 = _func("go_idle")
check("on_text：唤醒流程的条件用到 awake（成立条件是「还没醒」而不是「不在聆听」）",
      _ot is not None and _if_tests_awake(_ot),
      "只看 listening[\"active\"] 的话，她思考/说话那几秒里会再唤醒一遍")
check("on_text：真唤醒时置位 awake（把「已经醒了」记下来）",
      _ot is not None and _sets_awake(_ot, True))
check("go_idle：睡下时清掉 awake（否则「叫也叫不醒」—— 睡了再喊唤醒词也被这条守卫挡住）",
      _gi2 is not None and _sets_awake(_gi2, False))
_awake_writes = [n for n in ast.walk(_TREE)
                 if isinstance(n, ast.Assign) and len(n.targets) == 1
                 and isinstance(n.targets[0], ast.Subscript)
                 and isinstance(n.targets[0].value, ast.Name)
                 and n.targets[0].value.id == "awake"]
# v0.13.0：新增两处「被唤醒」—— 切到打字输入（`_text_mode_listening_ui`）与切回语音
# （`on_input_mode_changed`）。两处都不走唤醒问候，只置醒着 / 聆听中，故总数 2 → 4。
check("★awake 只在四处被写（唤醒置 True / go_idle 置 False / 打字态与切回语音置 True），没有第五处偷偷改它",
      len(_awake_writes) == 4, str(len(_awake_writes)))
check("★「纯唤醒词回声被吞掉」那段已删除（再喊唤醒词要走正常交流，用户 2026-09-27 拍板）",
      "is_pure_wake" not in _SRC, "is_pure_wake 还在")

# ---- ★v0.12.2（2026-12-26）：休眠指令 → 按角色设定回一轮 → 完整显示后睡下；期间不接新指令 ----
print()
print("== 1c. 代码结构：休眠先回一轮再睡；回复进行中不接新指令 ==")
_elc = _func("_execute_local_control")
_bsr = _func("_begin_sleep_reply")
_elc_src = ast.unparse(_elc) if _elc is not None else ""
_bsr_src = ast.unparse(_bsr) if _bsr is not None else ""
check("_execute_local_control：sleep 分支改走 `_begin_sleep_reply`（不再立刻 go_idle）",
      _bsr is not None and "_begin_sleep_reply(text, add_user_message=add_user_message)" in _elc_src
      and "go_idle" not in _elc_src, _elc_src[:300])
check("_begin_sleep_reply：置 sleep_pending → 掐掉在途旧回复 → 按人设回一轮（SLEEP_REPLY_HINT）",
      "sleep_pending['v'] = True" in _bsr_src
      and "_abort_reply_inflight()" in _bsr_src
      and "hands_context=SLEEP_REPLY_HINT" in _bsr_src
      and "look_enabled=False" in _bsr_src
      and "learn_enabled=False" in _bsr_src and "trigger_enabled=False" in _bsr_src
      and "_ask_ai(" in _bsr_src, _bsr_src[:500])
check("_begin_sleep_reply：带超时兜底（SLEEP_REPLY_TIMEOUT_MS → _finish_sleep_pending(gen)）",
      "SLEEP_REPLY_TIMEOUT_MS" in _bsr_src and "_finish_sleep_pending(g)" in _bsr_src,
      _bsr_src[:500])
_fsp = _func("_finish_sleep_pending")
_fsp_src = ast.unparse(_fsp) if _fsp is not None else ""
check("_finish_sleep_pending：睡下唯一落点是 go_idle（落「我先休息了」系统提示 + 记忆巩固）",
      _fsp is not None and "go_idle(" in _fsp_src
      and "sleep_pending['v']" in _fsp_src, _fsp_src[:300])
check("go_idle：清 sleep_pending（睡下即结束挂起态）",
      _go is not None and "sleep_pending['v'] = False" in ast.unparse(_go))
check("rearm_listening：sleep_pending 期间不接回聆听",
      _rearm is not None and "sleep_pending" in ast.unparse(_rearm))
_back_src = ast.unparse(_back) if _back is not None else ""
check("back_to_listening：sleep_pending 收尾走「气泡收完再 _finish_sleep_pending」",
      "sleep_pending" in _back_src and "_finish_sleep_pending()" in _back_src
      and "pet.hide_bubble_when_done()" in _back_src)
_pbd = _func("on_pet_bubble_done")
check("on_pet_bubble_done：气泡淡出结束 → 休眠回复收完就睡下",
      _pbd is not None and "_finish_sleep_pending()" in ast.unparse(_pbd)
      and "sleep_pending" in ast.unparse(_pbd))
_rip = _func("_reply_in_progress")
_rip_src = ast.unparse(_rip) if _rip is not None else ""
check("_reply_in_progress：判据覆盖 回复中 / 分次中 / 气泡未收 / 待回聆听",
      _rip is not None and all(k in _rip_src for k in
                               ("round_busy['v']", "split_ui['split']",
                                "bubble_ui['active']", "listen_ui_pending['v']")),
      _rip_src[:300])
_ot2 = _func("on_text")
_ot2_src = ast.unparse(_ot2) if _ot2 is not None else ""
check("on_text：sleep_pending 期间一律忽略；回复进行中（_reply_in_progress）不接收新话",
      "sleep_pending" in _ot2_src and "_reply_in_progress()" in _ot2_src
      and _ot2_src.index("sleep_pending") < _ot2_src.index("_reply_in_progress()")
      < _ot2_src.index("match_wake_word"), "")
check("on_text：回复进行中唯一例外是休眠指令（_early_ctl.intent == 'sleep' → on_command）",
      "_early_ctl.intent == 'sleep'" in _ot2_src
      and "on_command(text)" in _ot2_src, _ot2_src[-700:])

# ---- ★v0.13.0（2026-12-28）：聊天输入区「打字输入」态 —— 语音全停、保持被唤醒 / 聆听中 ----
print()
print("== 1d. 代码结构：打字输入期间停用语音、保持被唤醒 / 聆听中（v0.13.0）==")
check("text_mode 初始为 False（默认语音输入）",
      "text_mode = {\"v\": False}" in _SRC, "")
_ot3 = _func("on_text")
_ot3_src = ast.unparse(_ot3) if _ot3 is not None else ""
_fui_arg = None
_fui_def = None
if _ot3 is not None:
    for _i, _a in enumerate(_ot3.args.kwonlyargs):
        if _a.arg == "from_ui":
            _fui_arg = _a.arg
            _fui_def = _ot3.args.kw_defaults[_i]
check("on_text 接受仅限关键字参数 from_ui，默认 False",
      _fui_arg == "from_ui" and isinstance(_fui_def, ast.Constant)
      and _fui_def.value is False,
      str(_fui_def))
check("★on_text 最前面有语音门：打字态且非界面提交 ⇒ 整段丢弃（先于任何处理）",
      "if text_mode['v'] and (not from_ui):\n        return" in _ot3_src
      and _ot3_src.index("text_mode['v']") < _ot3_src.index("_note_user_interaction()")
      and _ot3_src.index("text_mode['v']") < _ot3_src.index("match_wake_word"),
      _ot3_src[:400])
_tmu = _func("_text_mode_listening_ui")
_tmu_src = ast.unparse(_tmu) if _tmu is not None else ""
check("★_text_mode_listening_ui：只切状态（醒着 / 聆听中 / 停表），不弹「已唤醒」、不问候、不调模型",
      _tmu is not None
      and all(k in _tmu_src for k in ("asleep['v'] = False", "awake['v'] = True",
                                      "listening['active'] = True", "wake_timer.stop()"))
      and "flash_toast" not in _tmu_src and "_ask_ai(" not in _tmu_src
      and "add_system_message" not in _tmu_src and "on_command(" not in _tmu_src,
      _tmu_src[:500])
check("_text_mode_listening_ui：回复中 / 休眠收尾时只记状态、不覆盖界面",
      "if sleep_pending['v'] or _reply_in_progress():\n        return" in _tmu_src
      and _tmu_src.index("_reply_in_progress()") < _tmu_src.index("set_state_toast"),
      _tmu_src[:500])
_imc = _func("on_input_mode_changed")
_imc_src = ast.unparse(_imc) if _imc is not None else ""
check("★切模式入口 on_input_mode_changed：只切主流程状态（★不再写配置 / 不改设置页「默认输入模式」）",
      _imc is not None
      and "is_text = bool(is_text)" in _imc_src
      and "_apply_input_mode_state(is_text)" in _imc_src
      and "_remember_input_mode" not in _imc_src
      and "save_config" not in _imc_src
      and "sync_input_mode" not in _imc_src,
      _imc_src[:400])
_aims = _func("_apply_input_mode_state")
_aims_src = ast.unparse(_aims) if _aims is not None else ""
check("★切到打字（_apply_input_mode_state）：置 text_mode=True → _text_mode_listening_ui（语音输入停用）",
      _aims is not None
      and "if is_text:" in _aims_src
      and "text_mode['v'] = True" in _aims_src and "_text_mode_listening_ui()" in _aims_src
      and _aims_src.index("text_mode['v'] = True") < _aims_src.index("_text_mode_listening_ui()"),
      _aims_src[:400])
check("★切回语音（_apply_input_mode_state）：置 text_mode=False；未睡 / 未休眠收尾时保持被唤醒聆听并起 1 分钟超时",
      "text_mode['v'] = False" in _aims_src
      and "if asleep['v'] or sleep_pending['v']:\n        return" in _aims_src
      and "awake['v'] = True" in _aims_src and "listening['active'] = True" in _aims_src
      and "if not _reply_in_progress():\n        wake_timer.start(WAKE_TIMEOUT_MS)" in _aims_src,
      _aims_src[:700])
check("★_remember_input_mode 已删除：当前模式切换不再写 general.input_mode / 不再同步设置页那一行",
      _func("_remember_input_mode") is None and "def _remember_input_mode" not in _SRC
      and "win.sync_input_mode" not in _SRC)
check("★on_default_input_mode_changed 已删除 + main 不再注册设置页默认输入模式回调（设置页只改下次启动默认）",
      _func("on_default_input_mode_changed") is None
      and "def on_default_input_mode_changed" not in _SRC
      and "win.set_default_input_mode_cb" not in _SRC)
check("★启动按默认输入模式初始化：默认 text ⇒ 输入条直接进打字态 + 主流程切状态；且排在 silent_boot 之前",
      "if default_input_mode(cfg) == \"text\":\n"
      "        win.set_chat_input_mode(True, notify=False)\n"
      "        _apply_input_mode_state(True)" in _SRC
      and _SRC.index("if default_input_mode(cfg) == \"text\":") < _SRC.index("if silent_boot:"),
      "")
_tts_sub = _func("on_typed_text_submit")
_tts_sub_src = ast.unparse(_tts_sub) if _tts_sub is not None else ""
check("★打字提交：空文本 / 休眠收尾 / 回复进行中 ⇒ 返回 False（界面弹「角色回复中，请稍候」）",
      _tts_sub is not None and "if not t:\n        return False" in _tts_sub_src
      and "if sleep_pending['v'] or _reply_in_progress():\n        return False" in _tts_sub_src
      and _tts_sub_src.index("_reply_in_progress()") < _tts_sub_src.index("on_text(t, from_ui=True)"),
      _tts_sub_src[:500])
check("打字提交：睡着 / 未醒时先把角色叫回被唤醒聆听中 → on_text(from_ui=True) → True",
      "if asleep['v'] or not awake['v'] or (not listening['active']):\n        _text_mode_listening_ui()" in _tts_sub_src
      and "on_text(t, from_ui=True)" in _tts_sub_src
      and _tts_sub_src.rstrip().endswith("return True"),
      _tts_sub_src[-400:])
_wto = _func("_on_wake_timeout")
_wto_src = ast.unparse(_wto) if _wto is not None else ""
check("★唤醒超时：打字态直接返回（不再 1 分钟自动待机）",
      _wto is not None and "if text_mode['v']:\n        return" in _wto_src
      and _wto_src.index("text_mode['v']") < _wto_src.index("go_idle"),
      _wto_src)
check("wake_timer.timeout 接到 _on_wake_timeout（不再是无条件 go_idle 的 lambda）",
      "wake_timer.timeout.connect(_on_wake_timeout)" in _SRC
      and "wake_timer.timeout.connect(lambda: go_idle" not in _SRC, "")
_rearm_src2 = ast.unparse(_func("rearm_listening")) if _func("rearm_listening") is not None else ""
check("rearm_listening 续时：打字态不启动 wake_timer",
      "if not text_mode['v']:\n        wake_timer.start(WAKE_TIMEOUT_MS)" in _rearm_src2,
      _rearm_src2[-300:])
_lt = _func("_live_tick")
_lt_src = ast.unparse(_lt) if _lt is not None else ""
check("_live_tick 续时：条件也排除打字态",
      "not text_mode['v']" in _lt_src
      and _lt_src.index("not text_mode['v']") < _lt_src.index("wake_timer.start(WAKE_TIMEOUT_MS)"),
      _lt_src[:500])
check("main 注册输入区两个回调（模式变化 / 打字提交）",
      "win.set_input_mode_cb(on_input_mode_changed)" in _SRC
      and "win.set_text_submit_cb(on_typed_text_submit)" in _SRC, "")
_ui_actions_src = (BASE / "app" / "ui" / "main_window_actions.py").read_text(encoding="utf-8")
check("★界面接线：ChatView.input_bar 挂到 _chat_input，模式变化 / 提交都转主窗口方法",
      "self._chat_input = self._chat_view.input_bar" in _ui_actions_src
      and "self._chat_input.on_mode_change = self._notify_input_mode" in _ui_actions_src
      and "self._chat_input.on_submit = self._submit_text_input" in _ui_actions_src, "")
# ---- v0.13.2：离开聊天页 / 切角色 / 最小化 / 隐藏 都**不再**自动收回输入模式 ----
#   用户口径：输入模式切换后只可通过指令（语音或文字）/ 按钮 / Esc 切换，切页等一律保持。
_ui_nav_src = (BASE / "app" / "ui" / "main_window_nav.py").read_text(encoding="utf-8")
_ui_state_src = (BASE / "app" / "ui" / "main_window_state.py").read_text(encoding="utf-8")
_ui_core_src = (BASE / "app" / "ui" / "main_window_core.py").read_text(encoding="utf-8")


def _method_src(src, cls_name, meth):
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == cls_name:
            for fn in node.body:
                if isinstance(fn, ast.FunctionDef) and fn.name == meth:
                    return fn, ast.unparse(fn)
    return None, ""


_m_srp, _m_srp_src = _method_src(_ui_actions_src, "MainWindowActionsMixin", "_switch_right_panel")
check("★离开聊天页不再自动收回：_switch_right_panel 里没有 leave_text_mode（切页保持当前输入模式）",
      _m_srp is not None and "leave_text_mode" not in _m_srp_src
      and "_set_left_mode" in _m_srp_src,
      _m_srp_src[:300])
_m_esm, _m_esm_src = _method_src(_ui_actions_src, "MainWindowActionsMixin", "_enter_switch_mode")
check("★切角色入口不再自动收回：_enter_switch_mode 第一条不是 leave_text_mode",
      _m_esm is not None and bool(_m_esm.body)
      and ast.unparse(_m_esm.body[0]) != "self.leave_text_mode()"
      and "leave_text_mode" not in _m_esm_src,
      _m_esm_src[:200])
check("★leave_text_mode 已整体删除（actions 里没有定义、main.py 也不再引用）",
      "def leave_text_mode" not in _ui_actions_src
      and "leave_text_mode" not in _SRC, "")
_m_scim, _m_scim_src = _method_src(_ui_actions_src, "MainWindowActionsMixin", "set_chat_input_mode")
check("★set_chat_input_mode：把聊天输入条切到指定模式，notify 默认 False（启动 / 设置页 / 指令落地不绕回调）",
      _m_scim is not None
      and "def set_chat_input_mode(self, is_text: bool, *, notify: bool=False)" in _m_scim_src
      and "bar.set_text_mode(bool(is_text), notify=bool(notify))" in _m_scim_src
      and "getattr(self, '_chat_input', None)" in _m_scim_src,
      _m_scim_src[:400])
_m_ce, _m_ce_src = _method_src(_ui_nav_src, "MainWindowNavMixin", "changeEvent")
if not _m_ce_src:
    _m_ce_src = _ui_nav_src[_ui_nav_src.index("def changeEvent"):][:600]
check("★最小化不再自动收回：changeEvent 里没有 leave_text_mode（仍会通知翻页）",
      "leave_text_mode" not in _m_ce_src and "_notify_page_change()" in _m_ce_src,
      _m_ce_src[:300])
_hide_fn = None
for _n in ast.walk(ast.parse(_ui_state_src)):
    if isinstance(_n, ast.ClassDef) and _n.name == "MainWindowStateMixin":
        for _fn in _n.body:
            if isinstance(_fn, ast.FunctionDef) and _fn.name == "hideEvent":
                _hide_fn = _fn
check("★隐藏 / 关闭到托盘不再自动收回：MainWindowStateMixin 里没有 hideEvent（原先唯一用途就是收回）",
      _hide_fn is None, ast.unparse(_hide_fn)[:200] if _hide_fn is not None else "")
check("主窗口已删掉默认输入模式回调三件套（set_default_input_mode_cb / notify_default_input_mode / sync_input_mode）",
      all(_method_src(_ui_state_src, "MainWindowStateMixin", _m)[0] is None
          for _m in ("set_default_input_mode_cb", "notify_default_input_mode",
                     "sync_input_mode")))
check("主窗口初始化：两个输入区回调属性先置 None",
      "self._on_input_mode = None" in _ui_core_src
      and "self._on_text_submit = None" in _ui_core_src, "")


# ========== 2. 行为层：真实跑 main()，脚本注入识别结果 ==========
print("== 2. 真实跑 main()：说了「休息吧」之后不再聆听 / 不再回复 ==")

tmp_dir = Path(tempfile.mkdtemp(prefix="ignotus_sleep_smoke_"))
PROBE = BASE / "tests" / "sleep_probe.py"


def run_probe(mode: str) -> dict:
    out = tmp_dir / f"sleep_{mode}.json"
    env = os.environ.copy()                 # 整份继承：缺 TEMP/SYSTEMROOT 会让子进程踩坑
    env.pop("PYTHONPATH", None)
    env["SLEEP_PROBE_OUT"] = str(out)
    env["SLEEP_PROBE_MODE"] = mode
    env["QT_QPA_PLATFORM"] = "offscreen"
    r = subprocess.run([sys.executable, str(PROBE)], cwd=str(BASE), env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not out.exists():
        return {"_error": f"rc={r.returncode}\n{(r.stderr or '')[-900:]}"}
    return json.loads(out.read_text(encoding="utf-8"))


for mode, label in (("stream", "流式主路径"), ("fallback", "非流式回退路径")):
    res = run_probe(mode)
    if "_error" in res:
        check(f"[{label}] 探针跑通", False, res["_error"])
        continue
    check(f"[{label}] 探针跑通", res["rc"] == 0, str(res["rc"]))
    check(f"[{label}] 语音识别替身把回调交出来了", res["feed_ready"] is True)
    st = res["steps"]
    during, asleep_snap, asleep2 = (st.get("during_sleep_reply"),
                                    st.get("after_sleep"), st.get("after_sleep_2"))
    if not (during and asleep_snap and asleep2):
        check(f"[{label}] 脚本快照齐全", False, str(list(st.keys())))
        continue

    check(f"[{label}] 休眠指令后：角色按人设回了一轮（1 条助手消息、气泡正在显示）",
          during["assistant"] == 1 and during["user"] == 1 and during["pet"] != "idle",
          str(during))
    check(f"[{label}] 休眠回复显示中说的话（含喊名字）被忽略（无新用户消息 / 无新 AI 调用 / 未再唤醒）",
          during["user"] == 1 and during["stream_calls"] == 1
          and during["wake_msgs"] == 1, str(during))
    check(f"[{label}] 回复完整显示后睡下（桌宠停在 idle，落了「我先休息了」提示）",
          asleep_snap["pet"] == "idle"
          and any("我先休息了" in x for x in res["messages"]),
          str(asleep_snap) + " / " + str(res["messages"])[-160:])
    check(f"[{label}] 睡下后没有冒出第二条回复 / 没再调 AI",
          asleep_snap["assistant"] == during["assistant"]
          and asleep_snap["stream_calls"] == during["stream_calls"]
          and asleep_snap["once_calls"] == during["once_calls"], str(asleep_snap))
    check(f"[{label}] 睡下后「现在几点了」被忽略（不添用户气泡、不回复、不调 AI）",
          asleep2["user"] == asleep_snap["user"]
          and asleep2["assistant"] == asleep_snap["assistant"]
          and asleep2["stream_calls"] == asleep_snap["stream_calls"]
          and asleep2["once_calls"] == asleep_snap["once_calls"], str(asleep2))
    check(f"[{label}] 没有出现「1 分钟未收到指令」的超时待机（是主动睡下的）",
          not any("超过 1 分钟" in x for x in res["messages"]),
          str(res["messages"])[-200:])

    if mode == "stream":
        wake = st.get("after_wake")
        check("[流式主路径] 快照齐全（唤醒后）", wake is not None, str(list(st.keys())))
        if wake:
            check("[流式主路径] 喊一声能重新唤醒（asleep 被解除，不是「叫醒也聋」）",
                  wake["wake_msgs"] == 2, str(wake))
            check("[流式主路径] 唤醒后她照常回复（比睡下时多一条）",
                  wake["assistant"] == asleep_snap["assistant"] + 1, str(wake))
            check("[流式主路径] 唤醒后桌宠离开 idle",
                  wake["pet"] != "idle", wake["pet"])

# ========== 3. ★行为层：醒着时再喊一次唤醒词（v0.12.2 口径：回复进行中忽略，收完后正常交流）==========
# 旧 bug：她思考 / 说话 / 气泡还在显示时用户再说话，会被接收并直接开始下一轮（打断上一轮）；
# 带唤醒词更是穿透 `listening["active"] or key` 直接进 on_command。v0.12.2 起回复进行中一律忽略。
# ★窗口靠探针里给 AI 加的人为延迟撑开（真机是 AI 延迟 + 合成耗时）；详见 `sleep_probe.py`。
print()
print("== 3. 真实跑 main()：回复进行中喊唤醒词被忽略；收完后再喊正常交流 ==")
_res_rw = run_probe("rewake")
if "_error" in _res_rw:
    check("[rewake] 探针跑通", False, _res_rw["_error"])
else:
    check("[rewake] 探针跑通", _res_rw["rc"] == 0, str(_res_rw["rc"]))
    check("[rewake] 语音识别替身把回调交出来了", _res_rw["feed_ready"] is True)
    _st = _res_rw["steps"]
    _first, _during_rw, _second, _settled = (
        _st.get("after_first_wake"), _st.get("during_reply"),
        _st.get("after_second_send"), _st.get("settled"))
    if not (_first and _during_rw and _second and _settled):
        check("[rewake] 脚本快照齐全", False, str(list(_st.keys())))
    else:
        check("[rewake] 第一次唤醒只弹一次「已唤醒」、且没有用户消息",
              _first["wake_msgs"] == 1 and _first["user"] == 0, str(_first))
        check("[rewake] ★回复显示中再喊唤醒词：被忽略（「已唤醒」仍 1 次 / 0 条用户消息 / 仍只 1 次 AI）",
              _during_rw["wake_msgs"] == 1 and _during_rw["user"] == 0
              and _during_rw["stream_calls"] == 1 and _during_rw["assistant"] == 1,
              str(_during_rw))
        check("[rewake] ★回复收完后再喊唤醒词：当普通说话正常交流（不再重复唤醒，用户消息 +1 / AI 第 2 次）",
              _second["wake_msgs"] == 1 and _second["user"] == 1
              and _second["stream_calls"] == 2 and _second["assistant"] == 2,
              str(_second))
        check("[rewake] 收尾：她一直醒着（桌宠没停在 idle）、「已唤醒」始终 1 次",
              _settled["wake_msgs"] == 1 and _settled["user"] == 1
              and _settled["stream_calls"] == 2 and _settled["pet"] != "idle",
              str(_settled))

# ★v0.12.2 用户报的 bug 回归：角色回复进行中（思考 / 说话态 / 气泡还在显示）再说话，
#   不接收、不打断、不开下一轮；等这一轮彻底收完再说话才正常接下一轮。
print()
print("== 3c. 真实跑 main()：回复进行中再说话不触发新一轮 ==")
_res_mr = run_probe("midreply")
if "_error" in _res_mr:
    check("[midreply] 探针跑通", False, _res_mr["_error"])
else:
    check("[midreply] 探针跑通", _res_mr["rc"] == 0, str(_res_mr["rc"]))
    check("[midreply] 语音识别替身把回调交出来了", _res_mr["feed_ready"] is True)
    _st_m = _res_mr["steps"]
    _during_mr, _after_mr = _st_m.get("during"), _st_m.get("after_complete")
    if not (_during_mr and _after_mr):
        check("[midreply] 脚本快照齐全", False, str(list(_st_m.keys())))
    else:
        check("[midreply] 回复进行中三次插话全被忽略（思考带唤醒词 / 说话态暂无声 / 气泡还在显示）",
              _during_mr["user"] == 1 and _during_mr["assistant"] == 1
              and _during_mr["stream_calls"] == 1 and _during_mr["wake_msgs"] == 1,
              str(_during_mr))
        check("[midreply] 这一轮彻底收完后再说话：正常接下一轮（用户消息 2 / 助手 2 / AI 2 次）",
              _after_mr["user"] == 2 and _after_mr["assistant"] == 2
              and _after_mr["stream_calls"] == 2 and _after_mr["wake_msgs"] == 1,
              str(_after_mr))

# ★2026-11-16 真机事故回归：首唤招呼还在路上（还没有任何可见文字）时，用户又喊了一声
#   「爱丽丝」。旧逻辑把它当普通聊天，另开一轮并 abort 第一轮 ⇒ 多一条用户消息、多次回复。
#   新口径：等待期内的**纯唤醒词**直接忽略，不写用户消息、不再调 AI。
print()
print("== 3b. 首唤等待期内重复唤醒词：不许另起一轮 ==")
_res_re = run_probe("rewake_early")
if "_error" in _res_re:
    check("[rewake_early] 探针跑通", False, _res_re["_error"])
else:
    check("[rewake_early] 探针跑通", _res_re["rc"] == 0, str(_res_re["rc"]))
    check("[rewake_early] 语音识别替身把回调交出来了", _res_re["feed_ready"] is True)
    _st_e = _res_re["steps"]
    _first_e, _second_e, _settled_e = (_st_e.get("after_first_wake"),
                                       _st_e.get("after_second_wake"),
                                       _st_e.get("settled"))
    if not (_first_e and _second_e and _settled_e):
        check("[rewake_early] 脚本快照齐全", False, str(list(_st_e.keys())))
    else:
        check("[rewake_early] 第一次唤醒只弹一次「已唤醒」、且没有用户消息",
              _first_e["wake_msgs"] == 1 and _first_e["user"] == 0, str(_first_e))
        check("[rewake_early] ★等待期内重复纯唤醒词被忽略：仍只有 1 次「已唤醒」/ 0 条用户消息 / 1 次 AI",
              _second_e["wake_msgs"] == 1 and _second_e["user"] == 0
              and _second_e["stream_calls"] == 1, str(_second_e))
        check("[rewake_early] 收尾仍只有一轮招呼（没有多轮回复）",
              _settled_e["stream_calls"] == 1 and _settled_e["user"] == 0
              and _settled_e["wake_msgs"] == 1, str(_settled_e))

print()
print(f"共 {total[0]} 项断言，失败 {len(fails)} 项")
print("FAILED: " + ", ".join(fails) if fails else "ALL_OK")
sys.exit(1 if fails else 0)
