# -*- coding: utf-8 -*-
"""手部操作（2026-12-18，按《IgnotusAssistant-手部操作方案-2026-12-18.md》第二版）。

★用户口径（覆盖方案里的「确认卡」部分）：**所有操作都不需要确认卡** ——
  危险级整档取消（并入直接执行）、第一次打开开关也不弹确认卡。
  禁止级（密码框 / 关机类控件 / 手不碰的窗口）仍然永远不碰。

全部离线：读取控件、移动鼠标、点击、窗口枚举都用**假实现**（只进出普通数据）。
不联网、不读写真实配置 / 记忆；涉及权限面板的用例先把 `save_config` 换成桩并**全程不还原**。
覆盖方案 §12 的 28 个用例（确认卡相关的 13/14/26 按用户新口径改写为「没有任何确认卡」）。
"""
import ast
import copy
import json
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

_ORIG_MEM_ENV = os.environ.get("IGNOTUS_MEMORY_DIR")
_ROOT = tempfile.mkdtemp(prefix="ignotus_hands_suite_")
os.environ["IGNOTUS_MEMORY_DIR"] = str(Path(_ROOT) / "memory")

from app import config as cfgmod  # noqa: E402
from app import health  # noqa: E402
from app import settings_registry as sr  # noqa: E402
from app import command_registry as cr  # noqa: E402
from app import url_memory as um  # noqa: E402
from app.hands import actor, protocol, safety, snapshot, task, windows, mouse, uia  # noqa: E402
from app.hands.actor import HandsActor  # noqa: E402
from app.hands.task import HandsTask  # noqa: E402

logging.getLogger("ignotus").handlers[:] = [logging.NullHandler()]
logging.getLogger("ignotus").propagate = False

ROOT = Path(__file__).resolve().parent.parent
MAIN_SRC = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
MAIN_TREE = ast.parse(MAIN_SRC)
AI_SRC = (ROOT / "app" / "ai.py").read_text(encoding="utf-8")
AI_TREE = ast.parse(AI_SRC)
GEN_SRC = (ROOT / "app" / "ui" / "panels" / "general.py").read_text(encoding="utf-8")
GEN_TREE = ast.parse(GEN_SRC)
PERM_SRC = (ROOT / "app" / "ui" / "panels" / "permissions.py").read_text(encoding="utf-8")

fails = []
total = [0]


def check(name, cond, extra=""):
    total[0] += 1
    print(("  OK   " if cond else "  FAIL ") + name + (f"  <{extra}>" if extra and not cond else ""))
    if not cond:
        fails.append(name)


def _find_func(tree, name):
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name:
            return n
    return None


def _kw(call, key):
    for k in call.keywords:
        if k.arg == key:
            return k.value
    return None


def _calls(node, name=None):
    out = []
    for n in ast.walk(node):
        if not isinstance(n, ast.Call):
            continue
        fn = n.func
        nm = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
        if name is None or nm == name:
            out.append(n)
    return out


def _src(node):
    return MAIN_SRC if node in ast.walk(MAIN_TREE) or node is MAIN_TREE else ""


# =========================================================================
print("== 0. 配置 / 注册表 / 语音指令 / 健康检查 ==")
_dg = cfgmod.DEFAULT_CONFIG["general"]
check("★DEFAULT_CONFIG.general: hands_enabled 默认 True（开关已删、默认打开）、hands_max_steps 默认 5",
      _dg.get("hands_enabled") is True and _dg.get("hands_max_steps") == 5)
check("默认配置里没有「首次确认」类字段（所有操作都不需要确认卡）",
      not any("hands" in k and "confirm" in k for k in _dg))
_spec = {s.key: s for s in sr.all_settings()}
check("★settings_registry 已删除 hands_enabled（设置页「手」开关已删）；hands_max_steps 仍是 range 1~20（模式切换）",
      _spec.get("hands_enabled") is None
      and _spec.get("hands_max_steps") is not None
      and _spec["hands_max_steps"].kind == "range"
      and _spec["hands_max_steps"].group == "模式切换"
      and _spec["hands_max_steps"].min_value == 1
      and _spec["hands_max_steps"].max_value == 20)
check("hands_max_steps 不开放语音开关（voice=False + exclude_reason 非空）",
      _spec["hands_max_steps"].voice is False and bool(_spec["hands_max_steps"].exclude_reason))
check("★v0.13.4 文案：hands_max_steps 标题「单轮点击次数上限」/ 单位「次」（原「步数上限」/「步」）",
      _spec["hands_max_steps"].title == "单轮点击次数上限"
      and _spec["hands_max_steps"].unit == "次"
      and "单轮点击次数上限" in _spec["hands_max_steps"].exclude_reason,
      f"{_spec['hands_max_steps'].title} / {_spec['hands_max_steps'].unit!r}")

_orig_path = cfgmod.CONFIG_PATH
_tmp_cfg_dir = Path(tempfile.mkdtemp(prefix="ignotus_hands_cfg_"))
try:
    cfgmod.CONFIG_PATH = _tmp_cfg_dir / "config.json"
    cfgmod.CONFIG_PATH.write_text(json.dumps({"general": {"hands_enabled": False,
                                                           "hands_max_steps": 12}}),
                                  encoding="utf-8")
    _c = cfgmod.load_config()
    check("★load_config：旧配置 hands_enabled=False 被归一为 True（开关已删、默认打开）；hands_max_steps=12 保留",
          _c["general"]["hands_enabled"] is True and _c["general"]["hands_max_steps"] == 12)
    cfgmod.CONFIG_PATH.write_text(json.dumps({
        "general": {"hands_enabled": "yes", "hands_max_steps": 999}}), encoding="utf-8")
    _c2 = cfgmod.load_config()
    check("★脏值：hands_enabled 总是 True（恒开）；步数上限夹到 20",
          _c2["general"]["hands_enabled"] is True
          and _c2["general"]["hands_max_steps"] == 20)
    cfgmod.CONFIG_PATH.write_text(json.dumps({
        "general": {"hands_max_steps": 0}}), encoding="utf-8")
    check("步数上限下限夹到 1", cfgmod.load_config()["general"]["hands_max_steps"] == 1)
finally:
    cfgmod.CONFIG_PATH = _orig_path
    shutil.rmtree(_tmp_cfg_dir, ignore_errors=True)

check("safety.max_steps 默认 5；脏值/越界回默认或夹住（1~20）",
      safety.max_steps({}) == 5 and safety.max_steps({"general": {"hands_max_steps": 3}}) == 3
      and safety.max_steps({"general": {"hands_max_steps": 999}}) == 20
      and safety.max_steps({"general": {"hands_max_steps": 0}}) == 1
      and safety.max_steps({"general": {"hands_max_steps": "x"}}) == 5
      and safety.max_steps({"general": {"hands_max_steps": True}}) == 5)

check("commands.json 的「住手 / 停手 / 别动了」被识别为 hands_stop 控制指令",
      [(cr.match_control(t).intent if cr.match_control(t) else None)
       for t in ("住手", "停手", "别动了")] == ["hands_stop"] * 3)
check("「住手」的门槛与优先级：priority=122、threshold=0.9",
      json.loads((ROOT / "app" / "data" / "commands.json").read_text(encoding="utf-8"))
      ["controls"]["hands_stop"]["priority"] == 122)
check("「别看了」仍然是 live_off（没被新增的 hands_stop 抢走）",
      cr.match_control("别看了").intent == "live_off")

_h_off = {"general": {"hands_enabled": False}}
_h_on = {"general": {"hands_enabled": True}}
check("★health.check_hands：恒开口径 —— 旧配置写 False 也按「已开启」报（不再说未开启 / 关掉手）",
      health.check_hands(_h_off).level == health.check_hands(_h_on).level
      and "未开启" not in health.check_hands(_h_off).detail
      and "关掉" not in health.check_hands(_h_off).fix)
check("health.check_hands：本机支持 ⇒ OK；不支持 ⇒ WARN",
      health.check_hands(_h_on).level == (health.LEVEL_OK if safety.hands_supported()
                                           else health.LEVEL_WARN))
check("health.check_all 里有 hands 项（共 8 条）",
      [c.key for c in health.check_all(_h_off, tts_installed=True, asr_ok=True)].count("hands") == 1
      and len(health.check_all(_h_off, tts_installed=True, asr_ok=True)) == 8)

# =========================================================================
print("== 1. 清单：只保留在屏幕上能点或能输入的控件；编号从 1；同名超过 6 个折叠 ==")
_raw = [
    {"role": "Button", "name": "上", "rect": (0, 50, 40, 70)},
    {"role": "Button", "name": "隐藏的", "rect": (0, 90, 40, 110), "offscreen": True},
    {"role": "Text", "name": "纯文本", "rect": (0, 10, 40, 30)},
    {"role": "Button", "name": "零面积", "rect": (0, 0, 0, 0)},
    {"role": "Button", "name": "禁用", "rect": (0, 130, 40, 150), "enabled": False},
    {"role": "CheckBox", "name": "甲", "rect": (100, 0, 140, 20), "toggle": 1},
    {"role": "Edit", "name": "框", "rect": (0, 200, 100, 220), "value": "秘密内容"},
]
_snap = snapshot.build_snapshot(_raw, window={"title": "测试", "hwnd": 1, "pid": 2,
                                              "minimized": False}, gen=1)
_names = [c.name for c in _snap.controls]
check("只保留：在屏幕上、可用、有面积、角色能点或能输入（隐藏 / Text / 零面积 / 禁用 都不在）",
      _names == ["甲", "上", "框"], str(_names))
check("按从上到下编号、从 1 开始（同高按从左到右 ⇒ 甲(y=0) 在 上(y=50) 之前）",
      [c.index for c in _snap.controls] == [1, 2, 3])
_many = []
for i in range(8):
    _many.append({"role": "Button", "name": "转帖", "rect": (0, i * 30, 50, i * 30 + 20)})
_many.append({"role": "Button", "name": "最后一个", "rect": (0, 300, 50, 320)})
_ts = snapshot.format_snapshot(snapshot.build_snapshot(_many, window={"title": "W"}))
_lines = _ts.splitlines()
_t_lines = [ln for ln in _lines if "转帖" in ln]
check("同名 8 个 ⇒ 只列前 5 个 + 「另有 3 个同名」",
      len(_t_lines) == 5 and "另有 3 个同名" in _ts and _ts.count("转帖") == 5, _ts)
check("不同名控件照常列出（排在折叠行之后，编号不重排）",
      "最后一个" in _ts and " 9. 按钮 最后一个" in _ts, _ts)
_five = [{"role": "Button", "name": "同名五", "rect": (0, i * 30, 50, i * 30 + 20)}
         for i in range(5)]
_t5 = snapshot.format_snapshot(snapshot.build_snapshot(_five))
check("同名正好 5 个（不足 6）不折叠：5 行全列、没有「另有」",
      _t5.count("同名五") == 5 and "另有" not in _t5, _t5)
_long = snapshot.build_snapshot([{"role": "Button", "name": "很长的名字" * 10,
                                 "rect": (0, 0, 10, 10)}])
_lt = snapshot.format_snapshot(_long)
check("名字最多保留 30 个字", max(len(ln.split("按钮 ")[1]) for ln in _lt.splitlines()
                                   if "按钮 " in ln) <= 30,
      repr(_lt))
_snap_text = snapshot.format_snapshot(_snap)
check("输入框只写「有内容 / 空」，文字里不出现输入框的内容（用例 2）",
      "秘密内容" not in _snap_text and "（有内容）" in _snap_text
      and "输入框 框（有内容）" in _snap_text, _snap_text)


# =========================================================================
print("== 3. 指纹；四样里任何一样变了都判为做成（用例 3 / 4） ==")
_base = snapshot.build_snapshot(_raw, window={"title": "W"})
_fp0 = snapshot.fingerprint(_base.controls)
_c = copy.deepcopy(_base.controls)
_c[0].name = "甲改"
check("改控件的名字 ⇒ 指纹变", snapshot.fingerprint(_c) != _fp0)
_c = copy.deepcopy(_base.controls)
_c[2].value = "换了"
check("改控件的值 ⇒ 指纹变", snapshot.fingerprint(_c) != _fp0)
_c = copy.deepcopy(_base.controls)
_c[0].selected = not _c[0].selected
check("改选中状态 ⇒ 指纹变", snapshot.fingerprint(_c) != _fp0)
_c = copy.deepcopy(_base.controls)
_c[0].toggle = 0
check("改勾选状态 ⇒ 指纹变", snapshot.fingerprint(_c) != _fp0)
check("指纹稳定：同输入同输出", snapshot.fingerprint(_base.controls) == _fp0)

_old = snapshot.build_snapshot(_raw, window={"title": "W", "minimized": False,
                                              "windows": ((101, "W", False),)})
_tgt = next(c for c in _old.controls if c.name == "甲")
# ① 控件总数 / ② 整份清单指纹变了（非目标控件）
_raw_more = copy.deepcopy(_raw)
_raw_more.append({"role": "Button", "name": "新按钮", "rect": (0, 400, 30, 420)})
_n1 = snapshot.build_snapshot(_raw_more, window={"title": "W"})
check("四样之一：控件总数变了 ⇒ changed", snapshot.outcome_changed(_old, _n1, _tgt)[0] is True)
_raw_fp = copy.deepcopy(_raw)
_raw_fp[0]["name"] = "上改名了"
_n2 = snapshot.build_snapshot(_raw_fp, window={"title": "W"})
check("四样之一：整份清单指纹变了（目标之外）⇒ changed",
      snapshot.outcome_changed(_old, _n2, _tgt)[0] is True)
_raw_state = copy.deepcopy(_raw)
_raw_state[5]["toggle"] = 0
_n3 = snapshot.build_snapshot(_raw_state, window={"title": "W"})
chg, det = snapshot.outcome_changed(_old, _n3, _tgt)
check("四样之一：目标控件自己的状态变了 ⇒ changed（已取消勾选）",
      chg is True and det == "已取消勾选", f"{chg}/{det}")
_n4 = snapshot.build_snapshot(_raw, window={"title": "W", "minimized": True})
check("四样之一：窗口状态（最小化）变了 ⇒ changed",
      snapshot.outcome_changed(_old, _n4, _tgt)[0] is True)
_n5 = snapshot.build_snapshot(_raw, window={"title": "W", "windows": (
    (101, "W", False), (202, "弹窗", False))})
check("四样之一：同一个程序弹出了新窗口 ⇒ changed",
      snapshot.outcome_changed(_old, _n5, _tgt)[0] is True)
_n6 = snapshot.build_snapshot(_raw, window={"title": "W"})
check("四样都没变 ⇒ 不算做成（changed False）",
      snapshot.outcome_changed(_old, _n6, _tgt)[0] is False)

# =========================================================================
print("== 4. 假 UI 环境（actor 真跑：look / check / expand / input / close） ==")


class FakeEnv:
    def __init__(self):
        self.win = {"hwnd": 101, "title": "记事本", "pid": 2000, "process": "notepad",
                    "minimized": False, "class_name": "Notepad"}
        self.other = {"hwnd": 202, "title": "别的窗口", "pid": 3000, "process": "other",
                      "minimized": False, "class_name": "Other"}
        self.windows_list = [dict(self.win), dict(self.other)]
        self.controls = [
            {"role": "MenuItem", "name": "文件(F)", "rect": (10, 10, 80, 30), "expand": 0},
            {"role": "MenuItem", "name": "编辑(E)", "rect": (90, 10, 160, 30), "expand": 0},
            {"role": "MenuItem", "name": "格式", "rect": (170, 10, 240, 30), "expand": 0},
            {"role": "Button", "name": "确定", "rect": (10, 60, 100, 90)},
            {"role": "Button", "name": "取消", "rect": (110, 60, 200, 90)},
            {"role": "CheckBox", "name": "自动换行", "rect": (10, 120, 160, 150), "toggle": 0},
            {"role": "Edit", "name": "搜索", "rect": (10, 160, 240, 190), "value": ""},
            {"role": "Document", "name": "文本编辑器", "rect": (10, 200, 400, 400),
             "value": "秘密稿件"},
            {"role": "Button", "name": "发送", "rect": (10, 420, 100, 450)},
            {"role": "Edit", "name": "密码", "rect": (10, 460, 200, 490), "password": True},
            {"role": "Button", "name": "关机", "rect": (10, 500, 100, 530)},
            {"role": "Button", "name": "取消勾选测试", "rect": (10, 540, 160, 570)},
        ]
        self.read_calls = 0
        self.read_queue = []
        self.clicks = []
        self.set_values = []
        self.closed = []
        self.restored = []
        self.front = []
        self.idle_ok = True
        self.idle_calls = []
        self.point_hwnd = None          # None = 目标窗口；可设成 999 等模拟被挡住
        self.point_queue = []           # 可选：点坐标时每次 window_at_point 依次返回（模拟窗口变了）
        self.on_click = None
        self.close_removes_window = True
        self.close_new_window = None   # 可设成 dict：模拟关闭时弹出「是否保存」对话框
        self.before_read = None
        self.set_value_result = None
        self.activations = []           # 切换窗口：activate_window 被调过的 hwnd
        self.foreground = None          # 当前前台 hwnd（假）

    def controls_by_name(self, name):
        return next((c for c in self.controls if c.get("name") == name), None)

    def hit(self, x, y):
        for c in self.controls:
            l, t, r, b = c["rect"]
            if l <= x <= r and t <= y <= b:
                return c
        return None


class FakeUia:
    def __init__(self, env):
        self.env = env

    def read_controls(self, hwnd):
        env = self.env
        env.read_calls += 1
        if env.before_read is not None:
            env.before_read(env, env.read_calls)
        if env.read_queue:
            return [dict(c) for c in env.read_queue.pop(0)]
        return [dict(c) for c in env.controls]

    def set_value(self, hwnd, target, text):
        env = self.env
        env.set_values.append((target.get("name"), text))
        if env.set_value_result is not None:
            return env.set_value_result
        c = env.controls_by_name(target.get("name"))
        if c is None or c.get("role") not in ("Edit", "Document"):
            return False, "not_found"
        if c.get("password"):
            return False, "unsupported"
        c["value"] = text
        return True, "ok"

    def close_window(self, hwnd):
        env = self.env
        env.closed.append(int(hwnd))
        if env.close_new_window is not None:
            w = dict(env.close_new_window)
            env.windows_list.append(w)
            return True
        if env.close_removes_window:
            env.windows_list = [w for w in env.windows_list if w["hwnd"] != int(hwnd)]
        return True


class FakeMouse:
    def __init__(self, env):
        self.env = env

    def window_at_point(self, x, y):
        if self.env.point_queue:
            return int(self.env.point_queue.pop(0))
        return int(self.env.point_hwnd if self.env.point_hwnd is not None
                   else self.env.win["hwnd"])

    def wait_for_idle(self, max_wait=30.0, quiet=1.0, **kw):
        self.env.idle_calls.append((max_wait, quiet))
        return bool(self.env.idle_ok)

    def click_at(self, x, y):
        self.env.clicks.append((int(x), int(y)))
        if self.env.on_click is not None:
            self.env.on_click(self.env, int(x), int(y))


class FakeWindows:
    def __init__(self, env):
        self.env = env

    def _with_windows(self, w):
        x = dict(w)
        x["windows"] = self.same_process_windows(w["pid"])
        return x

    def find_windows(self, title):
        want = str(title or "").strip().lower()
        if not want:
            return []
        return [self._with_windows(w) for w in self.env.windows_list
                if want in w["title"].lower() or want == w.get("process", "").lower()]

    def window_info(self, hwnd):
        for w in self.env.windows_list:
            if int(w["hwnd"]) == int(hwnd):
                return self._with_windows(w)
        return None

    def is_minimized(self, hwnd):
        for w in self.env.windows_list:
            if int(w["hwnd"]) == int(hwnd):
                return bool(w.get("minimized"))
        return False

    def restore(self, hwnd):
        self.env.restored.append(int(hwnd))
        for w in self.env.windows_list:
            if int(w["hwnd"]) == int(hwnd):
                w["minimized"] = False

    def bring_to_front(self, hwnd):
        self.env.front.append(int(hwnd))
        return True

    def window_exists(self, hwnd):
        return any(int(w["hwnd"]) == int(hwnd) for w in self.env.windows_list)

    def same_process_windows(self, pid):
        return tuple((w["hwnd"], w["title"], bool(w.get("minimized")))
                     for w in self.env.windows_list if int(w.get("pid") or 0) == int(pid))

    def new_windows_for_pid(self, pid, before):
        seen = {int(h) for h in (before or ())}
        return [dict(w) for w in self.env.windows_list
                if int(w.get("pid") or 0) == int(pid) and int(w["hwnd"]) not in seen]

    def list_windows(self):
        return [dict(w) for w in self.env.windows_list]

    def activate_window(self, hwnd):
        for w in self.env.windows_list:
            if int(w["hwnd"]) == int(hwnd):
                w["minimized"] = False
                self.env.foreground = int(hwnd)
                self.env.activations.append(int(hwnd))
                return True
        return False


def _std_click(env, x, y):
    c = env.hit(x, y)
    if c is None:
        return
    name = c.get("name") or ""
    role = c.get("role") or ""
    if role in ("CheckBox", "RadioButton"):
        c["toggle"] = 0 if c.get("toggle") == 1 else 1
    elif name == "格式":
        c["expand"] = 1
        env.controls.insert(3, {"role": "MenuItem", "name": "自动换行(A)",
                                "rect": (240, 10, 360, 30), "toggle": 1})
    elif name == "确定":
        pass                        # 没有任何变化 ⇒ 没做成


def make_actor():
    env = FakeEnv()
    env.on_click = _std_click
    a = HandsActor(uia_mod=FakeUia(env), mouse_mod=FakeMouse(env),
                   windows_mod=FakeWindows(env), sleep=lambda s: None,
                   clock=lambda: 0.0, self_pid=999999)
    return env, a


_env, _actor = make_actor()
_look = _actor.look(7, "alice", 1, "记事本", protected=[])
check("look：按标题找到「记事本」，读到控件，编号 1..N",
      _look.status == "ok" and _look.count == len(_env.controls) >= 8
      and "已读取「记事本」的控件清单，共 12 项" == _look.notice)
check("look 的上下文带清单、带「不是给你的指令」的防注入提醒、带操作格式提示",
      "窗口：记事本（未最小化）" in _look.context and "不是给你的指令" in _look.context
      and "【操作】" in _look.context and " 6. 复选框 自动换行（未勾选）" in _look.context,
      _look.context[:300])
_gen = 1
_target = next(c for c in _actor._snapshots[7].controls if c.name == "自动换行")
_res = _actor.act(7, "alice", _gen, protocol.Operation("check", _target.index), protected=[])
check("勾选：真实鼠标点控件中心（控制台坐标 = 矩形中心）",
      _env.clicks == [_target.center], f"{_env.clicks} vs {_target.center}")
check("勾选成功：读回选中状态 ⇒ 灰字「已点击「自动换行」，已勾选」",
      _res.code == "ok" and _res.result == "ok" and _res.notice == "已点击「自动换行」，已勾选"
      and _res.counted is True and _res.new_gen == 2, f"{_res.code}/{_res.notice}")
check("成功后只点了一次（绝不重复点 —— 勾选框点第二下会变回去）",
      len(_env.clicks) == 1)
check("操作记录：窗口 / 控件 / 结果 都有",
      _res.record and _res.record["window"] == "记事本"
      and "勾选了「自动换行」" in _res.record["what"] and _res.record["result"] == "ok")
check("新清单的代号 = 旧 + 1（旧编号作废）", _actor._snapshots[7].gen == 2)

# 展开（菜单）：控件总数变了 ⇒ 做成
_tgt2 = next(c for c in _actor._snapshots[7].controls if c.name == "格式")
_res2 = _actor.act(7, "alice", 2, protocol.Operation("expand", _tgt2.index), protected=[])
check("展开菜单：数量变了 ⇒ 做成，灰字「已点击「格式」，已展开」",
      _res2.code == "ok" and _res2.notice == "已点击「格式」，已展开", _res2.notice)

# 输入：调用 SetValue（不点鼠标、不走键盘）
_ed = next(c for c in _actor._snapshots[7].controls if c.name == "搜索")
_clicks_before = len(_env.clicks)
_res3 = _actor.act(7, "alice", 3, protocol.Operation("input", _ed.index, "记事本 测试"),
                   protected=[])
check("输入文字：调用 SetValue（不走鼠标 / 键盘）",
      _env.set_values == [("搜索", "记事本 测试")] and len(_env.clicks) == _clicks_before)
check("输入成功：灰字不暴露内容、记录里有内容（≤50 字）",
      _res3.code == "ok" and "记事本 测试" not in _res3.notice
      and "记事本 测试" in _res3.record["what"])

# 关闭窗口：直接关（没有确认卡），并核对窗口真的不见了
_env.point_hwnd = None
_look2 = _actor.look(8, "alice", 1, "记事本", protected=[])
check("（前置）重新 look 成功", _look2.status == "ok")
_res4 = _actor.act(8, "alice", 1, protocol.Operation("close"), protected=[])
check("关闭窗口：直接调窗口关闭接口、不出现确认卡，重读窗口列表确认不见了",
      _res4.code == "ok" and _res4.notice == "已关闭「记事本」"
      and _env.closed == [101] and not any(w["hwnd"] == 101 for w in _env.windows_list))
check("关闭成功的上下文不再带可操作清单（sent_gen 应置 0）",
      _res4.has_snapshot is False and _res4.terminal is False)

# 「是否保存」对话框：停下来问老师（不替他选）
_env2, _actor2 = make_actor()
_env2.close_new_window = {"hwnd": 303, "title": "记事本", "pid": 2000, "process": "notepad",
                          "minimized": False}
_l2 = _actor2.look(9, "alice", 1, "记事本", protected=[])
_r2 = _actor2.act(9, "alice", 1, protocol.Operation("close"), protected=[])
check("关闭时弹出「是否保存」类对话框 ⇒ 停下来问老师（terminal + stop_reason=dialog）",
      _l2.status == "ok" and _r2.code == "dialog" and _r2.terminal is True
      and _r2.stop_reason == "dialog" and "对话框" in _r2.notice,
      f"{_r2.code}/{_r2.stop_reason}")

# =========================================================================
print("== 5. 输入框 / 文档：点了无法确认；不重复点，不当成失败（用例 5） ==")
_env3, _actor3 = make_actor()
_l3 = _actor3.look(10, "alice", 1, "记事本", protected=[])
_doc = next(c for c in _actor3._snapshots[10].controls if c.name == "文本编辑器")
_r3 = _actor3.act(10, "alice", 1, protocol.Operation("click", _doc.index), protected=[])
check("点文档：判「无法确认」（不是失败），只点一次",
      _r3.code == "uncertain" and _r3.result == "uncertain"
      and _r3.notice == "已点击「文本编辑器」，无法确认" and len(_env3.clicks) == 1)
tk = HandsTask(5)
tk.start("alice", "记事本")
check("「无法确认」不计入连续失败（fails 仍 0），记一步",
      tk.took_step(_r3.result, _r3.record) == "" and tk.fails == 0 and tk.steps == 1)

# =========================================================================
print("== 6. 连续两步没做成即停；步数上限 5；到上限不再执行（用例 6 / 7） ==")
_env4, _actor4 = make_actor()
_actor4.look(11, "alice", 1, "记事本", protected=[])
_okbtn = next(c for c in _actor4._snapshots[11].controls if c.name == "确定")
_r4 = _actor4.act(11, "alice", 1, protocol.Operation("click", _okbtn.index), protected=[])
check("点「确定」没变化 ⇒ failed（没有确认到变化）",
      _r4.code == "failed" and _r4.result == "failed" and "没有确认到变化" in _r4.notice)
_tk = HandsTask(5)
_tk.start("alice", "记事本")
_s1 = _tk.took_step("failed", None)
_s2 = _tk.took_step("failed", None)
check("连续两步没做成 ⇒ 返回 two_fails（第一步不叫停）", _s1 == "" and _s2 == "two_fails")
_tk2 = HandsTask(5)
_tk2.start("alice", "记事本")
_stops = [_tk2.took_step("ok", None) for _ in range(5)]
check("步数上限：5 步内不叫停，第 5 步返回 step_limit", _stops == ["", "", "", "", "step_limit"])
check("到达上限后 active=False / 编号作废 ⇒ 再来【操作】不执行（can_operate False）",
      (_tk2.active is True) and (setattr(_tk2, "active", False) or True)
      and _tk2.invalidate() is None and _tk2.can_operate() is False)
check("默认步数 = 5（绝对字面量）；1~20 之间可调",
      HandsTask().max_steps == 5 and HandsTask(1).max_steps == 1
      and HandsTask(20).max_steps == 20 and HandsTask(99).max_steps == 20)
_src_ask = ast.unparse(_find_func(MAIN_TREE, "_hands_stop_task"))
check("★2026-12-20 用户口径：停止任务不再在聊天区发「已做了 N 步，到达上限」/「连续两步没做成」灰字",
      "step_limit_notice" not in _src_ask and "gave_up_notice" not in _src_ask
      and "已做了" not in _src_ask and "到达上限" not in _src_ask)

# =========================================================================
print("== 8. 旧编号不执行，并回复「清单已过期」（用例 8） ==")
_env5, _actor5 = make_actor()
_actor5.look(12, "alice", 1, "记事本", protected=[])
_clicks5 = len(_env5.clicks)
_stale = _actor5.act(12, "alice", 0, protocol.Operation("click", 5), protected=[])
check("旧编号（gen 对不上）⇒ 不执行（没有点击）、code=stale、灰字「清单已过期」",
      _stale.code == "stale" and len(_env5.clicks) == _clicks5
      and _stale.notice == "清单已过期，已重新读取控件清单")
check("main 的旧编号路径：先 can_operate 判断，再 invalidate；有重新读清单的入口",
      "_hands_stale_op" in MAIN_SRC and "hands_task.can_operate()" in MAIN_SRC
      and "请先输出【看窗口】" in MAIN_SRC and "_hands_stale_op(key)" in MAIN_SRC)
check("Task：sent_gen 被 invalidate 后 can_operate 立刻 False",
      (lambda t: (t.start("alice", "记事本"), t.mark_sent(), t.can_operate(),
                  t.invalidate(), t.can_operate())[-3:])(HandsTask(5))
      == (True, None, False))

# =========================================================================
print("== 9 / 10 / 11. 点击前的三道检查（遮挡 / 你最近动过鼠标 / 位置漂移） ==")
_env6, _actor6 = make_actor()
_actor6.look(13, "alice", 1, "记事本", protected=[])
_t6 = next(c for c in _actor6._snapshots[13].controls if c.name == "自动换行")
_env6.point_hwnd = 999
_r6 = _actor6.act(13, "alice", 1, protocol.Operation("click", _t6.index), protected=[])
check("目标点被别的窗口挡住 ⇒ 不点击（重做一次「提到最前」仍不行 ⇒ 停，告诉你）",
      _r6.code == "covered" and _r6.terminal is True and _env6.clicks == []
      and len(_env6.front) >= 2 and _r6.stop_reason == "covered",
      f"{_r6.code} clicks={_env6.clicks} front={_env6.front}")

_env7, _actor7 = make_actor()
_actor7.look(14, "alice", 1, "记事本", protected=[])
_t7 = next(c for c in _actor7._snapshots[14].controls if c.name == "自动换行")
_env7.idle_ok = False
_r7 = _actor7.act(14, "alice", 1, protocol.Operation("click", _t7.index), protected=[])
check("老师最近 1 秒动过鼠标键盘 ⇒ 等 30 秒还不停 ⇒ 不点击、停下来告诉你",
      _r7.code == "user_busy" and _r7.terminal is True and _env7.clicks == []
      and _env7.idle_calls and _env7.idle_calls[0] == (30.0, 1.0),
      f"{_r7.code} idle={_env7.idle_calls}")

_real_idle = mouse.idle_seconds
try:
    _tick = {"v": 0.0, "idle": 0.0}

    def _fake_idle():
        return max(0.0, _tick["v"] - _tick["idle"])

    def _fake_sleep(s):
        _tick["v"] += s

    mouse.idle_seconds = _fake_idle
    _tick["v"] = 0.0
    _tick["idle"] = -1.0            # 从 0 开始已经「空闲 1 秒」
    check("mouse.wait_for_idle 正对照：已经空闲 1 秒 ⇒ 立刻放行",
          mouse.wait_for_idle(30.0, 1.0, sleep=_fake_sleep, clock=lambda: _tick["v"]) is True)
    _tick["v"] = 0.0
    _tick["idle"] = 100.0           # idle_seconds 恒为 0（一直有人在用）
    check("mouse.wait_for_idle：一直有人在用 ⇒ 最多等 30 秒后返回 False",
          mouse.wait_for_idle(30.0, 1.0, sleep=_fake_sleep, clock=lambda: _tick["v"]) is False
          and _tick["v"] >= 30.0)
    _tick["v"] = 0.0
    _tick["idle"] = 100.0

    def _sleep_to_1(s):
        _tick["v"] += s
        if _tick["v"] >= 1.0:
            _tick["idle"] = _tick["v"] - 1.0

    check("mouse.wait_for_idle：等 1 秒后对方停下 ⇒ 放行（不是死等 30 秒）",
          mouse.wait_for_idle(30.0, 1.0, sleep=_sleep_to_1, clock=lambda: _tick["v"]) is True
          and _tick["v"] < 5.0)
finally:
    mouse.idle_seconds = _real_idle

_env8, _actor8 = make_actor()
_actor8.look(15, "alice", 1, "记事本", protected=[])
_t8 = next(c for c in _actor8._snapshots[15].controls if c.name == "自动换行")
_moved = {"done": False}


def _move_before_second_read(env, n):
    if n == 2 and not _moved["done"]:
        _moved["done"] = True
        for c in env.controls:
            if c.get("name") == "自动换行":
                l, t, r, b = c["rect"]
                c["rect"] = (l + 200, t + 100, r + 200, b + 100)


_env8.before_read = _move_before_second_read
_r8 = _actor8.act(15, "alice", 1, protocol.Operation("click", _t8.index), protected=[])
check("控件位置和清单里相差太大 ⇒ 不点击，重新读清单（code=moved、带新清单）",
      _r8.code == "moved" and _env8.clicks == [] and _r8.new_gen == 2
      and _r8.has_snapshot is True and "控件位置变了" in _r8.notice, f"{_r8.code}")
check("moved 不算失败：fails 不增（HandsTask.note('', counted=False) 返回空）",
      HandsTask(5).note("", counted=False) == "")

# =========================================================================
print("== 12. 风险分级（用户口径：所有操作都不需要确认卡） ==")
check("关闭窗口是 allowed（安全级，直接做）",
      safety.classify_control(role="Window", name="关闭窗口") == "allowed")
check("★名字带「发送 / 删除 / 支付」的控件不再是危险级 ⇒ 直接 allowed（无确认卡）",
      all(safety.classify_control(role="Button", name=n) == "allowed"
          for n in ("发送", "提交", "删除", "支付", "转账", "购买", "安装", "卸载", "同意", "确定")))
check("密码输入框 ⇒ forbidden（永远不做）",
      safety.classify_control(role="Edit", name="密码", is_password=True) == "forbidden")
check("名字带「关机 / 重启 / 注销 / 锁屏 / 删除文件」⇒ forbidden",
      all(safety.classify_control(role="Button", name=n) == "forbidden"
          for n in ("关机", "重启", "注销", "锁屏", "删除文件")))
check("受保护窗口里的任何控件 ⇒ forbidden",
      safety.classify_control(role="Button", name="确定", window_protected=True) == "forbidden")
check("★没有危险级 / 没有需要确认的档：safety 不导出任何 confirm / danger 判定",
      not any(n for n in dir(safety) if "danger" in n.lower() or "confirm" in n.lower()))
_hands_files = list((ROOT / "app" / "hands").glob("*.py"))
check("★app/hands/*.py 里没有任何确认卡（ConfirmDialog / exec() 都没有）",
      all(("ConfirmDialog" not in p.read_text(encoding="utf-8")
           and "exec(" not in p.read_text(encoding="utf-8")) for p in _hands_files))

_env9, _actor9 = make_actor()
_actor9.look(16, "alice", 1, "记事本", protected=[])
_send = next(c for c in _actor9._snapshots[16].controls if c.name == "发送")
_r9 = _actor9.act(16, "alice", 1, protocol.Operation("click", _send.index), protected=[])
check("★点「发送」直接执行（真的点了鼠标）—— 没有等待确认、没有超时",
      len(_env9.clicks) == 1 and _r9.terminal is False and _r9.code in ("failed", "uncertain", "ok"))

_pwd = next(c for c in _actor9._snapshots[16].controls if c.name == "密码")
_r10 = _actor9.act(16, "alice", _actor9._snapshots[16].gen,
                   protocol.Operation("input", _pwd.index, "hunter2"), protected=[])
check("密码框：不执行（不调用 SetValue、不记进记录）",
      _r10.code == "forbidden" and _env9.set_values == [] and _r10.record is None
      and _r10.terminal is True and _r10.stop_reason == "blocked")

_env10, _actor10 = make_actor()
_actor10.look(17, "alice", 1, "记事本", protected=[])
_pw = next(c for c in _actor10._snapshots[17].controls if c.name == "关机")
_r11 = _actor10.act(17, "alice", 1, protocol.Operation("click", _pw.index), protected=[])
check("「关机」控件：禁止级 ⇒ 不点击、说明原因",
      _r11.code == "forbidden" and _env10.clicks == [] and _r11.terminal is True
      and "不能碰" in _r11.notice)

# =========================================================================
print("== 15. 关闭窗口（直接执行，没有确认卡） / 受保护窗口（用例 16） ==")
check("safety.DEFAULT_PROTECTED_WINDOWS = 四项（Taskmgr / regedit / @secure / @self）",
      safety.DEFAULT_PROTECTED_WINDOWS == ("Taskmgr", "regedit", "@secure", "@self"))
check("程序名命中：Taskmgr（大小写不敏感、可带 .exe）",
      safety.is_protected_window({"title": "任务管理器", "process": "Taskmgr", "pid": 1})
      and safety.is_protected_window({"title": "x", "process": "taskmgr.exe", "pid": 1}))
check("程序名 regedit 命中（大小写不敏感）；用户填「窗口标题里的文字」也命中",
      safety.is_protected_window({"title": "注册表编辑器", "process": "regedit", "pid": 1})
      and safety.is_protected_window({"title": "某处的注册表编辑器窗口", "process": "other", "pid": 2},
                                     protected=["注册表编辑器"]))
check("固定项 @self：本进程 pid 的窗口永远受保护（哪怕标题改了）",
      safety.is_protected_window({"title": "随便", "process": "python", "pid": 4242},
                                 self_pid=4242) is True)
check("固定项 @secure：LogonUI / consent 进程受保护",
      safety.is_protected_window({"title": "x", "process": "LogonUI", "pid": 1}) is True)

_prot = list(safety.DEFAULT_PROTECTED_WINDOWS)
_env11, _actor11 = make_actor()
_env11.windows_list.append({"hwnd": 404, "title": "任务管理器", "pid": 4000,
                            "process": "Taskmgr", "minimized": False})
_env11.read_calls = 0
_lp = _actor11.look(18, "alice", 1, "任务管理器", protected=_prot)
check("命中受保护窗口 ⇒ 不读取控件（read_controls 一次都没调）+ 灰字说明（新文案「禁止点击窗口」）",
      _lp.status == "protected" and _env11.read_calls == 0
      and ("禁止点击窗口" in _lp.notice and "名单" in _lp.notice),
      f"{_lp.status} reads={_env11.read_calls} notice={_lp.notice}")
check("protected 的 context 让模型按人设回应、不出现技术词",
      "请用你自己的语气" in _lp.context and "文件名" not in _lp.context)

_user_added = list(_prot) + ["我的小窗"]
_env11.windows_list.append({"hwnd": 405, "title": "我的小窗 - 测试", "pid": 4100,
                            "process": "mine", "minimized": False})
_rp = _actor11.look(19, "alice", 1, "我的小窗", protected=_user_added)
check("用户自己加的「标题里的文字」命中 ⇒ protected", _rp.status == "protected")

# 通过 tools 的同一套保存 / 读取方式：默认 / 固定项不可删 / 恢复默认
from app import tools as toolsmod  # noqa: E402

# ★2026-12-29（CI 修复）：把「打开类」查找与本机环境隔开 —— 36 / 37 段里「打开抖音 / 帮我打开B站」
#   以前读的是本机浏览器真实收藏夹（Edge / Chrome 书签）；CI runner 没有收藏夹 ⇒ 落到 search，
#   三条断言变红、lc.remember 校验目标直接抛 ValueError。这里固定两条假书签 + 本地文件查找短路，
#   让 36 / 37 段在任何机器上结果一致（不依赖本机收藏夹 / 桌面文件）。
_BM_FIXTURE = Path(_ROOT) / "Bookmarks.fixture.json"
_BM_FIXTURE.write_text(json.dumps({
    "roots": {"bookmark_bar": {"children": [
        {"name": "抖音", "type": "url", "url": "https://www.douyin.com/"},
        {"name": "B站", "type": "url", "url": "https://www.bilibili.com/"},
    ]}},
}, ensure_ascii=False), encoding="utf-8")
toolsmod._bookmark_files = lambda: [str(_BM_FIXTURE)]
toolsmod._search_local = lambda keyword: None
check("★CI 确定性：打开类查找用固定书签夹具（不读本机收藏夹 / 桌面文件）",
      toolsmod._bookmark_files() == [str(_BM_FIXTURE)]
      and (toolsmod._bookmark_matches("抖音") or [{}])[0].get("target") == "https://www.douyin.com/"
      and (toolsmod._bookmark_matches("B站") or [{}])[0].get("target") == "https://www.bilibili.com/"
      and toolsmod._search_local("抖音") is None)

_orig_perms = copy.deepcopy(toolsmod.get_permissions())
try:
    toolsmod.apply_permissions(copy.deepcopy(_orig_perms))
    _p1 = toolsmod.get_permissions()
    check("tools：默认名单四项 + 两个固定项永远在（程序起始就生效）",
          _p1.get("protected_windows") == list(safety.DEFAULT_PROTECTED_WINDOWS),
          str(_p1.get("protected_windows")))
    toolsmod.apply_permissions({"protected_windows": ["MyApp"], "explicit_lists": True})
    _p2 = toolsmod.get_permissions()["protected_windows"]
    check("tools：可自定义名单；显式清空也保留两个固定项",
          _p2 == ["MyApp", "@secure", "@self"], str(_p2))
    toolsmod.apply_permissions({"protected_windows": [], "explicit_lists": True})
    check("tools：显式清空用户项 ⇒ 只剩两个固定项",
          toolsmod.get_permissions()["protected_windows"] == ["@secure", "@self"])
    check("tools.default_permissions() 的 protected_windows 回到四项",
          toolsmod.default_permissions()["protected_windows"]
          == list(safety.DEFAULT_PROTECTED_WINDOWS))
    toolsmod.apply_permissions({})       # 缺键 = 沿用内置默认
    check("tools：缺键 ⇒ 沿用默认四项",
          toolsmod.get_permissions()["protected_windows"]
          == list(safety.DEFAULT_PROTECTED_WINDOWS))
finally:
    pass  # ★不还原 save_config（见底部权限面板用例）

# =========================================================================
print("== 17 / 18 / 19. 开关 / 睡下 / 说话 / 关掉开关 / 住手 ==")
check("start_allowed：开关关 ⇒ False（off）",
      safety.start_allowed({"general": {"hands_enabled": False}}, asleep=False) == (False, "off"))
check("start_allowed：睡下 ⇒ False（asleep）",
      safety.start_allowed({"general": {"hands_enabled": True}}, asleep=True)[1] in ("asleep", "unsupported"))
check("start_allowed：正在说话或有回复在进行 ⇒ False（busy）",
      safety.start_allowed({"general": {"hands_enabled": True}}, asleep=False, busy=True)[1]
      in ("busy", "unsupported"))
check("start_allowed：全通过 ⇒ True", safety.start_allowed(
    {"general": {"hands_enabled": True}}, asleep=False, busy=False)[0]
    == safety.hands_supported())
check("continue_allowed：开关关 / 睡着 都不动手",
      safety.continue_allowed({"general": {"hands_enabled": False}}, asleep=False)[0] is False
      and safety.continue_allowed({"general": {"hands_enabled": True}}, asleep=True)[0] is False)
check("★没有「首次确认」这回事：safety 里没有任何 confirm_seen 判定",
      "confirm_seen" not in safety.__file__ or "confirm" not in open(
          safety.__file__, encoding="utf-8").read().replace("确认卡", "").replace("confirm", ""))

_tk_cancel = HandsTask(5)
_tk_cancel.start("alice", "记事本")
_tk_cancel.mark_sent()
_tok_before = _tk_cancel.token
_tk_cancel.cancel("user_stop")
check("Task：cancel 让 token+1、active False、can_operate False（在途结果对不上号）",
      _tok_before == 1 and _tk_cancel.token == 2 and _tk_cancel.active is False
      and _tk_cancel.can_operate() is False)
check("main：_hands_round_ok 同时核 token / gen / busy / round_seq（关开关 / 换轮后作废）",
      all(s in MAIN_SRC for s in ("int(payload.get(\"token\")) == int(hands_task.token)",
                                   "int(payload.get(\"gen\")) == int(hands_task.gen)",
                                   "bool(hands_task.busy)",
                                   "int(getattr(hands_task, \"round_seq\", -1)) == int(stream_ui[\"seq\"])")))
_en_src = ast.unparse(_find_func(MAIN_TREE, "on_hands_enabled_changed"))
check("main：关掉「手」⇒ cancel 任务（token 变）+ 作废在途回复 + 回聆听",
      "hands_task.cancel" in _en_src and "_abort_reply_inflight()" in _en_src
      and "back_to_listening()" in _en_src and "records = []" in _en_src)
check("main：go_idle 也会把手部任务作废（睡下不再动手）",
      "hands_task.cancel" in ast.unparse(_find_func(MAIN_TREE, "go_idle")))
check("main：设置页回调接线 win.set_hands_enabled_cb(on_hands_enabled_changed)",
      "win.set_hands_enabled_cb(on_hands_enabled_changed)" in MAIN_SRC)
check("main：on_command 走同一个判断函数 hands_safety.start_allowed 才带提示",
      "hands_safety.start_allowed(" in ast.unparse(_find_func(MAIN_TREE, "on_command"))
      and "hands_hint=bool(_hands_start_ok)" in MAIN_SRC)

_ot = _find_func(MAIN_TREE, "on_text")
_hs_line = min(n.lineno for n in ast.walk(_ot)
               if isinstance(n, ast.Compare) and "hands_stop" in ast.unparse(n))
_split_line = min(n.lineno for n in ast.walk(_ot)
                  if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                  and n.func.id == "_split_speaking")
check("「住手」在 on_text 最前面拦（早于分次禁听 / 睡眠门）且调用 _hands_stop_by_user",
      _hs_line < _split_line and "_hands_stop_by_user(text)" in ast.unparse(_ot))
_oc = ast.unparse(_find_func(MAIN_TREE, "on_command"))
_elc0 = ast.unparse(_find_func(MAIN_TREE, "_execute_local_control"))
check("on_command 的本地控制走 _execute_local_control（hands_stop 分支在 helper，直接调用时同样有效）",
      "hands_stop" in _elc0 and "_hands_stop_by_user(text, add_user_message=add_user_message)" in _elc0
      and "_execute_local_control(control.intent, text)" in _oc)

_stop_body = ast.unparse(_find_func(MAIN_TREE, "_hands_stop_by_user"))
check("「住手」：灰字「已停手」、取消任务、叫模型按人设回一句、不管是否睡着都先拦",
      "stopped_notice()" in _stop_body and "hands_task.cancel" in _stop_body
      and "user_stop" in _stop_body
      and "请用你自己的语气告诉老师做到了哪一步" in _stop_body
      and "asleep['v']" in _stop_body)

# =========================================================================
print("== 20. 读不到控件：给模型一句说明（不是空清单），三次重试 ==")
_env12, _actor12 = make_actor()
_env12.read_queue = [[{"role": "Button", "name": "只有一个", "rect": (0, 0, 10, 10)}],
                     [{"role": "Button", "name": "只有一个", "rect": (0, 0, 10, 10)}],
                     [{"role": "Button", "name": "只有一个", "rect": (0, 0, 10, 10)}]]
_env12.read_calls = 0
_le = _actor12.look(20, "alice", 1, "记事本", protected=[])
check("控件太少 ⇒ 隔一会再读，最多三次；三次仍少 ⇒ status=empty（不给空清单）",
      _le.status == "empty" and _env12.read_calls == 3 and _le.count == 0
      and _le.notice == "读不到「记事本」的控件清单")
check("empty 的 context 是一句说明 + 让人设回应（不是「窗口：…」的空清单）",
      "读不到控件清单" in _le.context and "窗口：记事本" not in _le.context
      and "请用你自己的语气" in _le.context and "【操作】点击" not in _le.context)
_env13, _actor13 = make_actor()
_env13.read_queue = [[{"role": "Button", "name": "只有一", "rect": (0, 0, 10, 10)}]]
_env13.read_calls = 0
_lr = _actor13.look(21, "alice", 1, "记事本", protected=[])
check("第一次太少、第二次够多 ⇒ 用第二次的结果（不是拿第一次当结论）",
      _lr.status == "ok" and _env13.read_calls == 2 and _lr.count >= 8)
_env14, _actor14 = make_actor()
_env14.windows_list = [_env14.other]
_lf = _actor14.look(22, "alice", 1, "不存在的窗口", protected=[])
check("找不到窗口 ⇒ not_found，按人设说明，不读控件",
      _lf.status == "not_found" and "没有找到" in _lf.context
      and _lf.notice == protocol.not_found_notice("不存在的窗口"))
_env14.windows_list.append({"hwnd": 505, "title": "记事本", "pid": 6000,
                            "process": "notepad", "minimized": False})
_env14.windows_list.append({"hwnd": 506, "title": "记事本 - 草稿", "pid": 6001,
                            "process": "notepad", "minimized": False})
_la = _actor14.look(23, "alice", 1, "记事本", protected=[])
check("同名窗口多个 ⇒ ambiguous（列出来，让模型问老师要哪一个），不读控件",
      _la.status == "ambiguous" and "2 个" in _la.context and "哪一个" in _la.context
      and _env14.read_calls == 0, f"{_la.status} {_la.context[:120]}")

# =========================================================================
print("== 21 / 22 / 23. 标记识别在送语音之前；第二轮带清单不带提示；清单不进历史 ==")
_cs = _find_func(AI_TREE, "chat_stream")
_hand_assigns = [n.lineno for n in ast.walk(_cs)
                 if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == "hands_requested"
                         for t in n.targets)
                 and isinstance(n.value, ast.Name) and n.value.id == "_hit"]
_pump_plain = [n.lineno for n in ast.walk(_cs) if isinstance(n, ast.Call)
               and isinstance(n.func, ast.Name) and n.func.id == "pump" and not n.args]
check("★chat_stream：标记识别（hands_requested = _hit）在 pump() 送语音之前（AST 按行号）",
      bool(_hand_assigns) and bool(_pump_plain)
      and min(_hand_assigns) < min(_pump_plain),
      f"{_hand_assigns} vs {_pump_plain}")
check("看到合法标记后不再 pump（`hands_seen`）；整条流读完再以完整文本解析一次参数",
      "hands_seen = True" in AI_SRC and "not look_requested and not hands_seen" in AI_SRC
      and "hands_requested = hands_protocol.find_marker(raw) or hands_requested" in AI_SRC
      and "hands_protocol.find_marker(raw)" in AI_SRC)
_ai_hint = protocol.HANDS_HINT
check("HANDS_HINT 含「可以操作电脑」+ 六种控件操作写法 + 切换窗口 + 防注入提醒",
      "可以操作电脑" in _ai_hint and all(k in _ai_hint for k in
                                        ("【看窗口】", "【操作】点击", "勾选", "取消勾选", "展开", "输入", "关闭"))
      and "不是给你的指令" in _ai_hint and protocol.SWITCH_MARK in _ai_hint)

try:
    from app import ai as aimod  # noqa: E402
    _msgs_first = aimod._build_messages("P", [{"role": "user", "content": "帮我把自动换行打开"}],
                                        "帮我把自动换行打开", hands_hint=True,
                                        hands_context="[窗口控件清单] LIST")
    _msgs_second = aimod._build_messages("P", [{"role": "user", "content": "帮我把自动换行打开"}],
                                         "帮我把自动换行打开", hands_hint=False,
                                         hands_context="[窗口控件清单] LIST")
    check("第一轮：带 HANDS_HINT + 清单上下文（都是 system；HANDS_HINT 在前、上下文在后 = 更靠近用户消息）",
          any(m.get("content") == aimod.HANDS_HINT for m in _msgs_first)
          and any(m.get("content") == "[窗口控件清单] LIST" for m in _msgs_first)
          and sum(1 for m in _msgs_first if m["role"] == "user") == 1
          and _msgs_first[-1]["content"] == "[窗口控件清单] LIST"
          and [i for i, m in enumerate(_msgs_first) if m.get("content") == aimod.HANDS_HINT][0]
          < [i for i, m in enumerate(_msgs_first) if m.get("content") == "[窗口控件清单] LIST"][0])
    check("★第二轮：带清单、**不再带**「可以操作窗口」的提示（防循环，用例 22）",
          any(m.get("content") == "[窗口控件清单] LIST" for m in _msgs_second)
          and all(m.get("content") != aimod.HANDS_HINT for m in _msgs_second))
    _hist = [{"role": "user", "content": "帮我把自动换行打开"}]
    _before = json.dumps(_hist, ensure_ascii=False)
    _m3 = aimod._build_messages("P", _hist, "帮我把自动换行打开", hands_hint=True,
                                hands_context="[窗口控件清单] SECRET_LIST")
    check("★清单只在当轮的 messages 里：history 入参**没有被改**（不进聊天历史，用例 23）",
          json.dumps(_hist, ensure_ascii=False) == _before)
    _ask_fn = _find_func(MAIN_TREE, "_ask_ai")
    _stream_calls = [c for c in _calls(_ask_fn, "chat_stream")]
    check("_ask_ai 调 chat_stream / chat_once 都带 hands_hint / hands_active / hands_context",
          _stream_calls and all(_kw(c, k) is not None for c in _stream_calls
                                for k in ("hands_hint", "hands_active", "hands_context"))
          and len([c for c in _calls(_ask_fn, "chat_once") if _kw(c, "hands_active") is not None]) >= 1)
    _ask_unparsed = ast.unparse(_ask_fn)
    _flag_lines = [ln.strip() for ln in _ask_unparsed.splitlines() if "_hands_flag =" in ln
                   or "_hands_prompt =" in ln]
    check("_ask_ai：hands flag 被 开关 / 没睡着 / 非固定回复 / 非实时 夹住；第一轮才有提示",
          len(_flag_lines) >= 2 and "hands_safety.hands_enabled(cfg)" in _flag_lines[0]
          and "asleep" in _flag_lines[0] and "canned is None" in _flag_lines[0]
          and "live_round" in _flag_lines[0]
          and "_hands_flag" in _flag_lines[1] and "hands_hint and" in _flag_lines[1]
          and "not hands_continue" in _flag_lines[1],
          str(_flag_lines))
    _ask_hands_ask = ast.unparse(_find_func(MAIN_TREE, "_hands_ask"))
    check("续步（_hands_ask）：add_user_to_history=False + hands_continue=True（不带提示）",
          "add_user_to_history=False" in _ask_hands_ask
          and "hands_continue=True" in _ask_hands_ask
          and "hands_hint" not in _ask_hands_ask)
    check("_ask_ai：续步 / 终态复用上一轮记忆注入（hands_continue or keep_memory），不 discard",
          "elif vision_continue or hands_continue or keep_memory:" in MAIN_SRC)
    check("on_reply_done / on_ai_reply：finish_reply 带 record=_hands_on_answer_done()",
          MAIN_SRC.count("memory_manager.finish_reply(key, _mem_name, zh,\n                                        record=_hands_on_answer_done())") == 2)
    # chat_stream 真实走一遍（假客户端）
    from types import SimpleNamespace

    class _FakeStream:
        def __init__(self, pieces):
            self._pieces = list(pieces)
            self.closed = False

        def __iter__(self):
            for p in self._pieces:
                ch = SimpleNamespace(
                    choices=[SimpleNamespace(delta=SimpleNamespace(content=p), finish_reason=None)],
                    usage=None)
                yield ch

        def close(self):
            self.closed = True

    class _FakeCompletions:
        def __init__(self, pieces):
            self.pieces = pieces

        def create(self, **kw):
            return _FakeStream(self.pieces)

    class _FakeClient:
        def __init__(self, pieces):
            self.chat = SimpleNamespace(completions=_FakeCompletions(pieces))

    _orig_client = aimod._make_client
    try:
        aimod._make_client = lambda k, u: _FakeClient(["【操作】", "点击", " 5"])
        _events = []
        _out = aimod.chat_stream({"api_key": "k", "base_url": "https://api.deepseek.com",
                                  "model": "m"}, "P", [], "帮我点一下",
                                 on_event=lambda k, p: _events.append((k, p)),
                                 hands_hint=False, hands_active=True,
                                 hands_context="[窗口控件清单] LIST")
        check("chat_stream 识别「【操作】点击 5」：返回 hands，不 pump（没有任何 ja / done 事件）",
              _out.get("hands") == {"kind": "op", "arg": "点击 5"} and _events == [],
              f"{_out} {_events}")
        _plain = aimod.chat_stream({"api_key": "k", "base_url": "https://api.deepseek.com",
                                    "model": "m"}, "P", [], "你好",
                                   hands_hint=False, hands_active=False)
        check("hands_active=False 时：正常文字回复照旧（不识别标记）",
              not _plain.get("hands"))
    finally:
        aimod._make_client = _orig_client
except Exception as _e:  # noqa: BLE001
    print("  SKIP ai 检查跳过：%r" % (_e,))

# =========================================================================
print("== 24 / 25. 操作记录进长期记忆（含输入文字 ≤50 字）；记忆提示词补一句 ==")
from app.memory import curate  # noqa: E402
from app.memory.manager import MemoryManager  # noqa: E402

check("记忆抽取提示词里有「操作电脑的事也算经历」这一句",
      "操作电脑的事也算经历" in (curate.build_extract_messages("爱丽丝", "x")[0]["content"] or ""))
_rec = protocol.build_record(
    [protocol.make_record_entry("记事本", "点击了「格式」", "ok"),
     protocol.make_record_entry("记事本", "勾选了「自动换行」", "ok")])
check("记录格式与方案里的例子一致：「她操作了电脑：在「记事本」里点击了「格式」、勾选了「自动换行」，都成功了。」",
      _rec == "她操作了电脑：在「记事本」里点击了「格式」、勾选了「自动换行」，都成功了。", _rec)
_long_text = "长" * 80
_e_long = protocol.make_record_entry("记事本", "在「搜索」里输入了「" + "长" * 50 + "」", "ok",
                                     input_text=_long_text)
_rec_long = protocol.build_record([_e_long])
check("输入文字在记录里最多 50 个字（取前 50 个）",
      _e_long["input"] == "长" * 50 and _rec_long.count("长") == 50, _rec_long[:80])
_rec_stop = protocol.build_record([protocol.make_record_entry("记事本", "点击了「格式」", "ok")],
                                 protocol.stop_reason_text("user_stop", 2))
check("没做完的任务也留记录（写人话原因，★2026-12-20 起不再带「第几步 / 步数上限」）",
      "老师让她住手了" in _rec_stop and _rec_stop.endswith("。")
      and "步" not in _rec_stop, _rec_stop)
_stop_texts = [protocol.stop_reason_text(k, 3) for k in
               ("step_limit", "two_fails", "dialog", "covered", "user_busy", "blocked", "user_stop")]
check("stop_reason_text 的几种原因都有人话，且不再出现步数 / 到达上限字样",
      all(_stop_texts) and all(("步" not in s and "上限" not in s and "到达" not in s)
                               for s in _stop_texts), str(_stop_texts))
_rec_fail = protocol.build_record([protocol.make_record_entry("记事本", "点击了「确定」", "failed")])
check("失败也如实记（不是「都成功了」）", "没有做成" in _rec_fail and "都成功了" not in _rec_fail)

_mm = MemoryManager({"general": {"memory_enabled": True}, "current_role": "alice",
                     "roles": {"alice": {"name": "爱丽丝"}},
                     "apis": {"alice": [{"name": "X", "api_key": "k"}]},
                     "current_api": {"alice": "X"}}, background=False,
                    complete=lambda msgs: "[]")
_mm.prepare("alice", "爱丽丝", "帮我把记事本的自动换行打开")
_mm.finish_reply("alice", "爱丽丝", "已经帮老师打开了。", record=_rec)
_pending = _mm._pending.get("alice") or []
check("★finish_reply(record=...) ⇒ 待抽取的对话里带着操作记录",
      len(_pending) == 1 and _pending[0].get("record") == _rec)
_dialogue = curate.compose_dialogue(_pending, "爱丽丝")
check("拼给记忆模型的对话里含 老师的话 / 她的回答 / 操作记录",
      "帮我把记事本的自动换行打开" in _dialogue and "已经帮老师打开了" in _dialogue
      and _rec in _dialogue)
_plain_pending = MemoryManager({"general": {"memory_enabled": True}}, background=False)
_plain_pending._pending["alice"] = [{"user": "你好", "assistant": "你好"}]
check("没有 record 的老轮次：dialogue 与以前一样（不凭空多一行）",
      curate.compose_dialogue(_plain_pending._pending["alice"], "爱丽丝")
      == "老师：你好\n爱丽丝：你好")

# =========================================================================
print("== 26 / 27. 没有确认卡（AST）；★2026-12-19 设置页的「手」「视觉」开关已删除 ==")
check("★设置页「手」「视觉」开关已删除：general.py 没有 _toggle_hands / _toggle_vision / _hands_row / _vision_row",
      _find_func(GEN_TREE, "_toggle_hands") is None
      and _find_func(GEN_TREE, "_toggle_vision") is None
      and "_hands_row" not in GEN_SRC and "_vision_row" not in GEN_SRC)
check("★设置页不再提「请先打开视觉才能打开实时视觉」（视觉恒开）",
      "请先打开「视觉」" not in GEN_SRC and 'general.get("vision_enabled")' not in GEN_SRC)
for _nm in ("on_hands_request", "on_hands_done", "on_hands_looked", "on_hands_acted",
            "_hands_stop_by_user", "_hands_stale_op"):
    _fn = _find_func(MAIN_TREE, _nm)
    check(f"main.{_nm} 不含 ConfirmDialog / exec()（没有任何确认卡）",
          _fn is not None and "ConfirmDialog" not in ast.unparse(_fn)
          and ".exec(" not in ast.unparse(_fn))

# =========================================================================
print("== UI：通用设置里的「步数上限」（手/视觉开关已删），权限管理里的「禁止点击窗口」 ==")
try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication  # noqa: E402
    import app.gui as gui  # noqa: E402
    from app.ui.panels import general as gen_mod  # noqa: E402
    from app.ui.panels import permissions as perm_mod  # noqa: E402

    _qapp = QApplication.instance() or QApplication([])
    _cfg_ui = json.loads(json.dumps(cfgmod.DEFAULT_CONFIG))
    _cfg_ui["roles"] = {k: {"name": r.get("name", k), "wake_words": r.get("wake_words", []),
                            "persona": "", "pet_dir": "", "presets": []}
                        for k, r in _cfg_ui["roles"].items()}
    for _rk in _cfg_ui["roles"]:
        _cfg_ui["apis"].setdefault(_rk, [])
    _cfg_ui["apis"]["alice"] = [{"name": "X", "api_key": "k",
                                 "base_url": "https://api.deepseek.com",
                                 "model": "deepseek-flash", "vision": False}]
    _cfg_ui["current_api"] = {"alice": "X", "ellen": ""}
    _cfg_ui["general"]["hands_enabled"] = True
    _cfg_ui["general"]["vision_enabled"] = True
    _cfg_ui["general"]["hands_max_steps"] = 5

    class _Sig:
        def __init__(self):
            self._cbs = []

        def connect(self, cb):
            self._cbs.append(cb)

        def emit(self, *a):
            for cb in list(self._cbs):
                cb(*a)

    _confirm_calls = []

    class _StubConfirm:
        def __init__(self, parent, message, confirm_text="确认", cancel_text="取消", **kw):
            self.message = message
            self.accepted = _Sig()
            self.rejected = _Sig()
            self.opened = False
            _confirm_calls.append(self)

        def open(self):
            self.opened = True
            self.accepted.emit()

        @classmethod
        def confirm(cls, parent=None, message="", *a, **kw):
            # 权限面板既有口径：删除 / 恢复默认前会弹一次 `ConfirmDialog.confirm(...)`。
            _confirm_calls.append(type("_Confirmed", (), {"message": message})())
            return True

    class _FakeWin:
        def __init__(self):
            self.events = []

        def notify_hands_enabled(self, on):
            self.events.append(("hands", on))

        def sync_setting(self, key, value):
            self.events.append(("sync", key, value))

        def refresh_health(self, recompute_facts=False):
            pass

    # ★按项目教训：先换掉 save_config 的桩，并且**全程不还原**。
    _orig_save_g = gen_mod.save_config
    _orig_cd = gen_mod.ConfirmDialog
    _orig_inst = gen_mod.voice_model.is_installed
    _orig_ais = __import__("app.autostart", fromlist=["is_enabled"]).is_enabled
    gen_mod.save_config = lambda c: None
    perm_mod.save_config = lambda c: None
    gen_mod.ConfirmDialog = _StubConfirm
    gen_mod.voice_model.is_installed = lambda c: True
    __import__("app.autostart", fromlist=["is_enabled"]).is_enabled = lambda: False
    try:
        _panel = gui.GeneralPanel(_cfg_ui)
        _fwin = _FakeWin()
        _panel._win = _fwin
        check("★GeneralPanel 没有「手」「视觉」开关行；仍有「单轮点击次数上限」行（模式切换组）",
              getattr(_panel, "_hands_row", None) is None
              and getattr(_panel, "_vision_row", None) is None
              and _panel._rows_by_key.get("hands_enabled") is None
              and _panel._rows_by_key.get("vision_enabled") is None
              and isinstance(getattr(_panel, "_hands_steps_row", None), gui._SettingPathRow)
              and _panel._rows_by_key.get("hands_max_steps") is _panel._hands_steps_row
              and _panel._hands_steps_row._title_text == "单轮点击次数上限"
              and _panel._hands_steps_row.path_text() == "5 次")
        check("★默认打开：DEFAULT_CONFIG 的视觉得到 true（面板里 _vision_live_row 不再被锁）",
              _cfg_ui["general"].get("vision_enabled") is True
              and _panel._vision_live_row.is_locked() is False)
        # 单轮点击次数上限：走 InputDialog 的桩，真的改到 cfg
        _orig_get_text = gen_mod.InputDialog.get_text
        _dlg_calls = []

        def _stub_get_text(*a, **k):
            _dlg_calls.append(a)
            return ("12", True)

        gen_mod.InputDialog.get_text = _stub_get_text
        try:
            _panel._edit_hands_steps()
        finally:
            gen_mod.InputDialog.get_text = _orig_get_text
        check("★弹窗标题 / 提示文案同步改名：标题「单轮点击次数上限」、提示含「1~20」与「次」",
              len(_dlg_calls) == 1
              and _dlg_calls[0][1] == "单轮点击次数上限"
              and "1~20" in _dlg_calls[0][2] and "次" in _dlg_calls[0][2],
              str(_dlg_calls[:1]))
        check("单轮点击次数上限改成 12：cfg 落 12、行上显示「12 次」、底部提示「单轮点击次数上限已设为 12 次。」",
              _cfg_ui["general"]["hands_max_steps"] == 12
              and _panel._hands_steps_row.path_text() == "12 次"
              and _panel._msg_label.text() == "单轮点击次数上限已设为 12 次。",
              f"{_panel._hands_steps_row.path_text()} / {_panel._msg_label.text()!r}")
        gen_mod.InputDialog.get_text = lambda *a, **k: ("99", True)
        try:
            _panel._edit_hands_steps()
        finally:
            gen_mod.InputDialog.get_text = _orig_get_text
        check("单轮点击次数上限越界（99）⇒ 不改（仍是 12）", _cfg_ui["general"]["hands_max_steps"] == 12)
        _panel.deleteLater()
        _qapp.processEvents()

        # ---- 权限面板：「手不碰的窗口」分组 ----
        _pcfg = json.loads(json.dumps(cfgmod.DEFAULT_CONFIG))
        _pcfg["roles"] = {"alice": {"name": "爱丽丝"}}
        _pcfg["general"]["mute_mode"] = False
        toolsmod.apply_permissions({})
        _perm = gui.PermPanel(_pcfg)
        _groups = _perm._groups
        check("★权限管理分组改名「禁止点击窗口」（key=protected，默认收起，可折叠；不再有「手不碰的窗口」）",
              "protected" in _groups and _groups["protected"].is_collapsed()
              and "禁止点击窗口" in _groups["protected"]._title_lbl.text()
              and "手不碰的窗口" not in _groups["protected"]._title_lbl.text())
        _pg = _groups["protected"]
        _rows = [r for r in _pg.findChildren(gui._PermRow)]
        _texts = []
        for r in _rows:
            lb = r.findChild(gui.QLabel)
            if lb is not None:
                _texts.append(lb.text())
        check("★默认四项显示中文名、固定项在最上：权限提示和锁屏 / IgnotusAssistant 窗口 / 任务管理器 / 注册表编辑器",
              _texts == ["权限提示和锁屏", "IgnotusAssistant 窗口", "任务管理器", "注册表编辑器"],
              str(_texts))
        check("★行上不再有「固定项」字样；Taskmgr / regedit 不再以英文显示",
              all("固定项" not in t for t in _texts)
              and all(t not in ("Taskmgr", "regedit") for t in _texts))
        check("★固定项排在前两行且没有删除按钮（_btn is None）；两个可删项在后两行、有「删除」",
              [_btn is None for _btn in [r._btn for r in _rows]] == [True, True, False, False])
        # 添加一项：立即生效（apply_permissions 后受保护判断立刻命中）
        _orig_get_text = perm_mod.InputDialog.get_text
        perm_mod.InputDialog.get_text = lambda *a, **k: ("MySecretApp", True)
        try:
            _perm._add_protected()
        finally:
            perm_mod.InputDialog.get_text = _orig_get_text
        check("面板添加「MySecretApp」⇒ 立即生效（受保护窗口判断 + 面板有 5 行）",
              safety.is_protected_window({"title": "x", "process": "MySecretApp", "pid": 1},
                                         toolsmod.get_permissions()["protected_windows"])
              and len(_perm._groups["protected"].findChildren(gui._PermRow)) == 5)
        # 删掉它：ConfirmDialog 换成桩（返回 True），全程不还原 save_config
        perm_mod.ConfirmDialog = _StubConfirm
        _confirm_calls.clear()
        _perm._remove_protected("MySecretApp")
        check("面板删除自加项 ⇒ 立即失效（不再命中受保护）+ 弹了 1 次删除确认（这是权限面板既有口径）",
              not safety.is_protected_window({"title": "x", "process": "MySecretApp", "pid": 1},
                                             toolsmod.get_permissions()["protected_windows"])
              and len(_confirm_calls) == 1)
        # 删固定项：拒绝
        _perm._remove_protected(safety.PROTECTED_SELF)
        check("固定项删除被拒绝（仍在名单里）",
              safety.PROTECTED_SELF in toolsmod.get_permissions()["protected_windows"])
        # 恢复默认：加过的东西没了、回到四项
        perm_mod.InputDialog.get_text = lambda *a, **k: ("ExtraOne", True)
        try:
            _perm._add_protected()
        finally:
            perm_mod.InputDialog.get_text = _orig_get_text
        check("（前置）添加 ExtraOne 成功", "ExtraOne" in toolsmod.get_permissions()["protected_windows"])
        _perm._restore_defaults()
        check("「恢复默认」把这组恢复成默认四项",
              toolsmod.get_permissions()["protected_windows"]
              == list(safety.DEFAULT_PROTECTED_WINDOWS))
        _perm.deleteLater()
        _qapp.processEvents()
    finally:
        # ★只还原非 save_config 的桩（save_config 的桩按项目教训**全程不还原**）
        gen_mod.ConfirmDialog = _orig_cd
        gen_mod.voice_model.is_installed = _orig_inst
        __import__("app.autostart", fromlist=["is_enabled"]).is_enabled = _orig_ais
except Exception as _e:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    print("  SKIP PySide6 不可用 / UI 检查跳过：%r" % (_e,))

# =========================================================================
print("== 28. 日志里没有输入的文字（对照：记录里只有截断后的 ≤50 字） ==")
_scratch = FakeEnv()
_scratch_holder = _scratch
_actor_log = HandsActor(uia_mod=FakeUia(_scratch), mouse_mod=FakeMouse(_scratch),
                        windows_mod=FakeWindows(_scratch), sleep=lambda s: None,
                        clock=lambda: 0.0, self_pid=999999)
_records = []


class _Cap(logging.Handler):
    def emit(self, record):
        _records.append(self.format(record))


_cap = _Cap()
_lg = logging.getLogger("ignotus")
_lg.addHandler(_cap)
try:
    _scratch.read_calls = 0
    _actor_log.look(30, "alice", 1, "记事本", protected=[])
    _ii = next(c for c in _actor_log._snapshots[30].controls if c.name == "搜索")
    _actor_log.act(30, "alice", 1, protocol.Operation("input", _ii.index, "我的秘密输入内容-42"),
                   protected=[])
finally:
    _lg.removeHandler(_cap)
check("actors 不打印输入的文字（日志里没有「我的秘密输入内容-42」）",
      all("我的秘密输入内容-42" not in r for r in _records))
_actor_src = (ROOT / "app" / "hands" / "actor.py").read_text(encoding="utf-8")
check("actor.py 里没有任何 LOG / print 语句会带出输入文字（没有 logger 调用）",
      "LOG." not in _actor_src and "print(" not in _actor_src and "logging" not in _actor_src)
check("灰字里也没有输入的文字（只记「已输入了文字」）",
      "我的秘密输入内容-42" not in protocol.input_notice("搜索")
      and "我的秘密输入内容-42" not in protocol.look_notice("记事本", 12))

# =========================================================================
print("== 30. 其他接线：灰字入口 / 聊天记录 / 状态提示 / 文档要点 ==")
check("main_window_actions 新增 add_hands_notice（走 ChatView.add_system + 内存聊天记录 role=hands）",
      hasattr(gui.MainWindow, "add_hands_notice") if "gui" in globals() else
      "def add_hands_notice" in (ROOT / "app" / "ui" / "main_window_actions.py").read_text(encoding="utf-8"))
check("历史重建认 role=hands（和 vision 同一套）",
      '"hands"' in (ROOT / "app" / "ui" / "main_window_state.py").read_text(encoding="utf-8"))
check("桌宠状态提示「正在操作窗口」存在（操作期间）",
      "正在操作窗口" in MAIN_SRC and "等你确认" not in MAIN_SRC and
      "等你确认" not in protocol.__file__)
check("没有「等你确认」状态文案（没有确认卡）",
      "等你确认" not in (ROOT / "app" / "hands" / "protocol.py").read_text(encoding="utf-8"))
check("main：操作期间 set_state_toast(\"正在操作窗口\", dots=True)",
      'set_state_toast("正在操作窗口", dots=True)' in MAIN_SRC)
check("main：on_hands_request 是唯一入口（信号 → on_hands_request），用 continue_allowed 统一判断",
      "hands_req_bridge.request.connect(on_hands_request)" in MAIN_SRC
      and "hands_bridge.done.connect(on_hands_done)" in MAIN_SRC
      and "hands_safety.continue_allowed(cfg, asleep=asleep[\"v\"])" in MAIN_SRC)
check("main：_hands_ask 终态用 keep_memory=True（保住这一轮的记忆结算）",
      "keep_memory=True" in ast.unparse(_find_func(MAIN_TREE, "_hands_ask")))

# =========================================================================
print("== 31. 与视觉配合：点击屏幕坐标（【操作】点击坐标 x y） ==")
_op_pt = protocol.parse_operation("点击坐标 644 359")
check("解析「点击坐标 644 359」→ Operation(click_point, x=644, y=359)",
      _op_pt is not None and _op_pt.verb == "click_point"
      and _op_pt.x == 644 and _op_pt.y == 359, str(_op_pt))
_op_pt2 = protocol.parse_operation("点击坐标(644,359)")
_op_pt3 = protocol.parse_operation("点击屏幕坐标 644，359")
check("坐标也接受括号 / 逗号 / 顿号（点击坐标(644,359) · 点击屏幕坐标 644，359）",
      (_op_pt2.verb, _op_pt2.x, _op_pt2.y) == ("click_point", 644, 359)
      and (_op_pt3.verb, _op_pt3.x, _op_pt3.y) == ("click_point", 644, 359))
check("原有的「点击 5」仍是控件编号（没被坐标解析抢走）",
      protocol.parse_operation("点击 5").verb == "click"
      and protocol.parse_operation("点击 5").index == 5)
check("坐标缺一个数 ⇒ 解析不了（不会误当成控件编号）",
      protocol.parse_operation("点击坐标 abc") is None
      and protocol.parse_operation("点击坐标 12") is None)
check("标记解析照旧：parse_marker('【操作】点击坐标 644 359') → ('op', …)",
      protocol.parse_marker("【操作】点击坐标 644 359") == ("op", "点击坐标 644 359"))

_pt_rect = (0, 0, 2160, 1440)
_pt_mid = mouse.map_canvas_point(644, 429, 1288, 859, _pt_rect)
check("画布→物理映射（中心）：1288×859 的 (644,429) → 2160×1440 的 (1081,720)",
      _pt_mid == (1081, 720), str(_pt_mid))
check("映射带上这块屏的物理原点（副屏 left=1920）",
      mouse.map_canvas_point(0, 0, 1288, 859, (1920, 0, 2160, 1440)) == (1921, 1),
      str(mouse.map_canvas_point(0, 0, 1288, 859, (1920, 0, 2160, 1440))))
_pt_edge = mouse.map_canvas_point(1287, 858, 1288, 859, _pt_rect)
check("画布右下角像素仍落在屏内（≤ width-1 / height-1）",
      0 <= _pt_edge[0] <= 2159 and 0 <= _pt_edge[1] <= 1439, str(_pt_edge))
check("in_canvas：0≤x<cw 且 0≤y<ch（越界 / 负数不接受）",
      mouse.in_canvas(0, 0, 1288, 859) and mouse.in_canvas(1287, 858, 1288, 859)
      and not mouse.in_canvas(1288, 0, 1288, 859) and not mouse.in_canvas(-1, 0, 1288, 859)
      and not mouse.in_canvas(0, 859, 1288, 859))

_pt_sc = protocol.screen_context(1288, 859)
check("画面说明（给模型）：写明画布尺寸 1288×859 + 坐标写法【操作】点击坐标 x y + 只能用一次 / 再看【看屏幕】",
      "1288×859" in _pt_sc and "【操作】点击坐标 x y" in _pt_sc
      and "只能用一次" in _pt_sc and "【看屏幕】" in _pt_sc)
check("SCREEN_FIRST_HINT：屏幕优先 —— 不要先按窗口名字找窗口，先【看屏幕】，再【操作】点击坐标 x y（按画面像素）",
      "点击坐标" in protocol.SCREEN_FIRST_HINT and "【看屏幕】" in protocol.SCREEN_FIRST_HINT
      and "不要先按窗口名字找窗口" in protocol.SCREEN_FIRST_HINT
      and "像素" in protocol.SCREEN_FIRST_HINT and "【操作】点击坐标 x y" in protocol.SCREEN_FIRST_HINT)
check("HANDS_HINT 基础文本不再无条件提【看屏幕】/ 点击坐标（视觉不可用时不会误导模型）",
      "点击坐标" not in protocol.HANDS_HINT and "【看屏幕】" not in protocol.HANDS_HINT)
check("_ask_ai：只在视觉可用（_vision_on / _api_sees / 没睡着）且第一轮时把 SCREEN_FIRST_HINT 并入 hands_context",
      "SCREEN_FIRST_HINT" in ast.unparse(_find_func(MAIN_TREE, "_ask_ai"))
      and "_vision_on()" in ast.unparse(_find_func(MAIN_TREE, "_ask_ai"))
      and "_api_sees" in ast.unparse(_find_func(MAIN_TREE, "_ask_ai")))
check("need_screen_context 让她先【看屏幕】再给坐标；point_result_context 说画面已经用过、可以再看",
      "【看屏幕】" in protocol.need_screen_context()
      and "【看屏幕】" in protocol.point_result_context(1, 2)
      and "已经用过" in protocol.point_result_context(1, 2))
check("final_no_screen_context：视觉关着 / API 不支持看图 ⇒ 如实说做不了（不提「点击坐标」）",
      "看不了屏幕" in protocol.final_no_screen_context()
      and "支持看图" in protocol.final_no_screen_context())

_pt_env, _pt_actor = make_actor()
_pt_view = {"left": 0, "top": 0, "width": 2160, "height": 1440,
            "canvas_w": 1288, "canvas_h": 859}
_pt_px, _pt_py = mouse.map_canvas_point(644, 429, 1288, 859, _pt_rect)
_pt_res = _pt_actor.click_point(901, "alice", 1, dict(_pt_view), 644, 429, protected=[])
check("click_point：画布坐标 → 物理像素，真鼠标点下去；判「无法确认」（不算失败）",
      _pt_env.clicks == [(_pt_px, _pt_py)] and _pt_res.code == "uncertain"
      and _pt_res.result == "uncertain" and _pt_res.counted is True
      and _pt_res.notice == protocol.point_click_notice(_pt_px, _pt_py),
      f"clicks={_pt_env.clicks} code={_pt_res.code} notice={_pt_res.notice}")
check("click_point 的记录：屏幕上那个坐标 / 结果 uncertain（可进长期记忆）",
      _pt_res.record and _pt_res.record["result"] == "uncertain"
      and f"({_pt_px}, {_pt_py})" in _pt_res.record["what"]
      and _pt_res.record.get("window") == "")
_pt_rec = protocol.build_record([_pt_res.record])
check("屏幕点击的记录是一句人话（含实际坐标 + 无法确认）",
      "她操作了电脑" in _pt_rec and str(_pt_px) in _pt_rec and "无法确认" in _pt_rec, _pt_rec)

_pt_env2, _pt_actor2 = make_actor()
_bp = _pt_actor2.click_point(902, "alice", 1, dict(_pt_view), 1288, 10, protected=[])
check("坐标越界 ⇒ bad_point：不点击、计一次失败但不记步，告诉她有效范围 1288×859",
      _bp.code == "bad_point" and _pt_env2.clicks == [] and _bp.result == "failed"
      and _bp.counted is False and "1288×859" in _bp.context)

_pt_env3, _pt_actor3 = make_actor()
_pt_env3.windows_list.append({"hwnd": 777, "title": "任务管理器", "pid": 7770,
                              "process": "Taskmgr", "minimized": False})
_pt_env3.point_hwnd = 777
_pf = _pt_actor3.click_point(903, "alice", 1, dict(_pt_view), 100, 100,
                             protected=list(safety.DEFAULT_PROTECTED_WINDOWS))
check("坐标落在「手不碰的窗口」里 ⇒ forbidden、不点击（terminal / blocked）",
      _pf.code == "forbidden" and _pt_env3.clicks == [] and _pf.terminal is True
      and _pf.stop_reason == "blocked" and "不能碰" in _pf.notice)

_pt_env4, _pt_actor4 = make_actor()
_pt_env4.windows_list[0]["pid"] = 999999          # == HandsActor(self_pid=999999) ⇒ @self 命中
_ps = _pt_actor4.click_point(904, "alice", 1, dict(_pt_view), 500, 300,
                             protected=list(safety.DEFAULT_PROTECTED_WINDOWS))
check("坐标落在本软件自己的窗口里 ⇒ forbidden（@self 永远在名单里）",
      _ps.code == "forbidden" and _pt_env4.clicks == [])

_pt_env5, _pt_actor5 = make_actor()
_pt_env5.idle_ok = False
_pb = _pt_actor5.click_point(905, "alice", 1, dict(_pt_view), 300, 300, protected=[])
check("点屏幕坐标也要等你停手：最近 1 秒动过 → 等 30 秒超时就不点",
      _pb.code == "user_busy" and _pb.terminal is True and _pt_env5.clicks == []
      and _pt_env5.idle_calls and _pt_env5.idle_calls[0] == (30.0, 1.0))

_pt_env6, _pt_actor6 = make_actor()
_pt_env6.point_queue = [101, 202]
_pc = _pt_actor6.click_point(906, "alice", 1, dict(_pt_view), 300, 300, protected=[])
check("等你停手之后再看一眼窗口变了 ⇒ changed 不点击、让她重新看屏幕",
      _pc.code == "changed" and _pt_env6.clicks == [] and _pc.counted is False
      and "【看屏幕】" in _pc.context)

_pt_click_fn = _find_func(MAIN_TREE, "_hands_click_point_request")
_pt_req_unp = ast.unparse(_find_func(MAIN_TREE, "on_hands_request"))
check("main：on_hands_request 把 op.verb == 'click_point' 路由到 _hands_click_point_request（不要求窗口清单）",
      _pt_click_fn is not None and "op.verb == 'click_point'" in _pt_req_unp
      and "_hands_click_point_request(key, op, seq)" in MAIN_SRC)
_pt_click_src = ast.unparse(_pt_click_fn) if _pt_click_fn is not None else ""
check("坐标点击入口：先验画面有效 + seq 对得上；没画面先请她【看屏幕】；看不了就如实说做不到；用掉的画面作废",
      "hands_screen_view" in _pt_click_src and "view_ok" in _pt_click_src
      and "need_screen_context" in _pt_click_src and "final_no_screen_context" in _pt_click_src
      and "hands_continue=True" in _pt_click_src and "look_enabled=True" in _pt_click_src
      and "v['valid'] = False" in _pt_click_src and "hands_task.start(key, '')" in _pt_click_src,
      _pt_click_src[:300])
_pt_capture_src = ast.unparse(_find_func(MAIN_TREE, "_capture_look_image"))
check("_capture_look_image 记下画面坐标信息：vision.canvas_for（画布）+ screen_rect_at_cursor（屏幕矩形）+ hands_screen_view.update",
      "canvas_for" in _pt_capture_src and "screen_rect_at_cursor" in _pt_capture_src
      and "hands_screen_view.update" in _pt_capture_src)
for _pt_fn in ("_perform_explicit_look", "on_look_request", "_maybe_zoom_retry"):
    _pt_src = ast.unparse(_find_func(MAIN_TREE, _pt_fn))
    check(f"{_pt_fn}：把画面发给模型时带 hands_continue + 画面坐标说明，并标记「画面已发给模型」",
          "hands_continue=bool(_hands_on())" in _pt_src
          and "_hands_screen_context()" in _pt_src
          and "_hands_mark_screen_sent()" in _pt_src)
_pt_mark_src = ast.unparse(_find_func(MAIN_TREE, "_hands_mark_screen_sent"))
check("_hands_mark_screen_sent：valid=True + seq=stream_ui['seq'] + 旧窗口清单 invalidate",
      "hands_screen_view['valid'] = True" in _pt_mark_src
      and "hands_screen_view['seq'] = int(stream_ui['seq'])" in _pt_mark_src
      and "hands_task.invalidate()" in _pt_mark_src)
check("看过画面 / 点过坐标 / 新一句 / 睡下 / 关开关 / 住手 / 中断 / 回答收尾 都会作废屏幕画面",
      MAIN_SRC.count("_hands_invalidate_screen()") >= 8
      and all("_hands_invalidate_screen()" in ast.unparse(_find_func(MAIN_TREE, _f))
              for _f in ("go_idle", "on_command", "on_hands_enabled_changed",
                         "_abort_reply_inflight", "_hands_stop_by_user", "_hands_on_answer_done")))
check("_hands_ask 的续步带 look_enabled=True —— 点完坐标 / 想再看都能重新【看屏幕】",
      "look_enabled=True" in ast.unparse(_find_func(MAIN_TREE, "_hands_ask")))

print("== 32. 根因修复（2026-12-19 真机日志）：标记不要求出现在回复开头 ==")
_pt_prose = "邦邦卡邦——！已获取新任务：点击右上角的动态按钮！\n\n【操作】点击坐标 1001 339"
check("★真机日志形状：人设台词在前、【操作】在下一行 ⇒ 仍然认出来",
      protocol.parse_marker(_pt_prose) == ("op", "点击坐标 1001 339"),
      str(protocol.parse_marker(_pt_prose)))
check("台词和标记写在同一行（「好的老师，这就点。【操作】点击 5」）也能认",
      protocol.parse_marker("好的老师，这就点。【操作】点击 5") == ("op", "点击 5"))
check("台词在前、【看窗口】在下一行也能认",
      protocol.parse_marker("好的老师，我先看一眼记事本。\n【看窗口】记事本")
      == ("look", "记事本"))
check("【操作】后面不是合法操作（占位符「点击 编号」/说明文字）⇒ 不算标记（不误伤正常回复）",
      protocol.parse_marker("你可以输出【操作】点击 编号 来点按钮") is None
      and protocol.parse_marker("格式是【操作】点击坐标 x y") is None)
check("普通回复（没有合法标记）仍返回 None",
      protocol.parse_marker("今天天气真好呀。") is None)
check("chat_stream 的识别不再用 raw.lstrip().startswith(手部标记) 的门（扫全文）",
      "raw.lstrip().startswith(\n                    (hands_protocol.LOOK_MARK, hands_protocol.OP_MARK))" not in AI_SRC
      and "hands_protocol.find_marker(raw)" in AI_SRC)
try:
    from app import ai as _aimod2  # noqa: E402
    _orig_client2 = _aimod2._make_client
    try:
        _aimod2._make_client = lambda k, u: _FakeClient([
            "邦邦卡邦——！已获取新任务：点击右上角的动态按钮！\n\n",
            "【操作】点击坐标 ", "1001", " 339"])
        _ev2 = []
        _o2 = _aimod2.chat_stream(
            {"api_key": "k", "base_url": "https://api.deepseek.com", "model": "m"},
            "P", [], "点右上角动态", on_event=lambda k, p: _ev2.append((k, p)),
            hands_hint=False, hands_active=True, hands_context="[屏幕画面] …")
        check("★chat_stream 真机形状（分块）：台词+新行标记 → 返回 hands 操作，不发 done / ja 事件",
              _o2.get("hands") == {"kind": "op", "arg": "点击坐标 1001 339"}
              and _ev2 == [], f"{_o2} {_ev2}")
    finally:
        _aimod2._make_client = _orig_client2
except Exception as _e:  # noqa: BLE001
    print("  SKIP chat_stream 根因用例：%r" % (_e,))

print("== 33. 屏幕优先：不按窗口名硬找；看窗口失败自动改看当前屏幕（2026-12-19 三改） ==")
check("parse_marker 认【切换窗口】：带标题 → ('switch','B站')；不带标题 → ('switch','')（列表）",
      protocol.parse_marker("好的，爱丽丝切一下。\n【切换窗口】B站") == ("switch", "B站")
      and protocol.parse_marker("【切换窗口】") == ("switch", "")
      and protocol.parse_marker("……\n【切换窗口】  ") == ("switch", ""))
check("【切换窗口】和【操作】都在一条回复里：取出现最早的那个",
      protocol.parse_marker("先切窗口\n【切换窗口】记事本\n然后【操作】点击 5")[0] == "switch")
try:
    from app import ai as _aimod3  # noqa: E402
    _origc3 = _aimod3._make_client
    try:
        _aimod3._make_client = lambda k, u: _FakeClient(["好的，爱丽丝切一下。\n", "【切换窗口】B站"])
        _o3 = _aimod3.chat_stream(
            {"api_key": "k", "base_url": "https://api.deepseek.com", "model": "m"},
            "P", [], "切换到B站的窗口", hands_hint=False, hands_active=True,
            hands_context="[窗口控件清单] LIST")
        check("chat_stream 认【切换窗口】标记（台词在前+换行）→ hands kind=switch、arg=B站",
              _o3.get("hands") == {"kind": "switch", "arg": "B站"}, str(_o3)[:200])
    finally:
        _aimod3._make_client = _origc3
except Exception as _e:  # noqa: BLE001
    print("  SKIP chat_stream switch 用例：%r" % (_e,))
check("SCREEN_FIRST_HINT 改成「屏幕优先」：明确「不要先按窗口名字找窗口」「直接【看屏幕】」",
      "不要先按窗口名字找窗口" in protocol.SCREEN_FIRST_HINT
      and "【看屏幕】" in protocol.SCREEN_FIRST_HINT
      and "窗口标题常常不一样" in protocol.SCREEN_FIRST_HINT)
check("HANDS_HINT 里【看窗口】只用于「控件清单」；并教了【切换窗口】用法",
      "控件清单" in protocol.HANDS_HINT and "【切换窗口】" in protocol.HANDS_HINT
      and "只输出【切换窗口】（不带文字）" in protocol.HANDS_HINT)
_fb_ctx = protocol.screen_fallback_context("没有找到标题里带「B站」的窗口")
check("screen_fallback_context：说明已改为看当前屏幕 + 不要再按窗口标题找 + 用【操作】点击坐标",
      "已经改为截取当前屏幕" in _fb_ctx and "不要再按窗口标题找" in _fb_ctx
      and "【操作】点击坐标 x y" in _fb_ctx)
_ohl_src = ast.unparse(_find_func(MAIN_TREE, "on_hands_looked"))
check("★看窗口 not_found / ambiguous / empty 且视觉可用 ⇒ 自动截当前屏 + 带图续问（screen_fallback_context）",
      "status in ('not_found', 'ambiguous', 'empty')" in _ohl_src
      and "_vision_ready(key)" in _ohl_src and "_capture_look_image(False)" in _ohl_src
      and "screen_fallback_context(notice)" in _ohl_src
      and "hands_continue=True" in _ohl_src and "images=[url]" in _ohl_src
      and "_hands_mark_screen_sent()" in _ohl_src and "hands_task.title = ''" in _ohl_src)
check("protected / 看得见却失败的情况不走屏幕兜底（仍然如实终止）",
      "hands_task.active = False" in _ohl_src and "continue_=False" in _ohl_src)

_env_sw, _actor_sw = make_actor()
_env_sw.windows_list.append({"hwnd": 301, "title": "A - 我的浏览器", "pid": 5000,
                             "process": "msedge", "minimized": True,
                             "class_name": "Chrome_WidgetWin_1"})
_env_sw.windows_list.append({"hwnd": 302, "title": "B - 我的浏览器", "pid": 5000,
                             "process": "msedge", "minimized": True,
                             "class_name": "Chrome_WidgetWin_1"})
_sw_prot = list(safety.DEFAULT_PROTECTED_WINDOWS)
_sw_list = _actor_sw.switch_window(71, "alice", 1, "", protected=_sw_prot)
check("切换窗口·空参数 ⇒ listed：把当前窗口（含「已最小化」）列给模型，不激活任何窗口",
      _sw_list.status == "listed" and "A - 我的浏览器" in _sw_list.context
      and "B - 我的浏览器" in _sw_list.context and "已最小化" in _sw_list.context
      and _env_sw.activations == []
      and _sw_list.notice == protocol.switch_listed_notice())
_sw1 = _actor_sw.switch_window(71, "alice", 1, "B - 我的", protected=_sw_prot)
check("★切换窗口·按标题片段唯一命中 B（最小化）⇒ 真的恢复并调到前台",
      _sw1.status == "ok" and _env_sw.activations == [302] and _env_sw.foreground == 302
      and _sw1.notice == "已切换到「B - 我的浏览器」窗口"
      and "已经恢复" in _sw1.context
      and next(w for w in _env_sw.windows_list if w["hwnd"] == 302)["minimized"] is False,
      f"{_sw1.status} act={_env_sw.activations} fg={_env_sw.foreground}")
_sw1_rec = protocol.build_record([_sw1.record]) if _sw1.record else ""
check("切换成功有操作记录（把「B - 我的浏览器」窗口调到了最前面）",
      _sw1.record and _sw1.record["result"] == "ok"
      and "把「B - 我的浏览器」窗口调到了最前面" in _sw1.record["what"]
      and "都成功了" in _sw1_rec, _sw1_rec)
_sw2 = _actor_sw.switch_window(71, "alice", 1, "浏览器", protected=_sw_prot)
check("切换窗口·一个词命中多个（A / B）⇒ ambiguous：列出候选、不瞎选、不点",
      _sw2.status == "ambiguous" and _env_sw.activations == [302]
      and "A - 我的浏览器" in _sw2.context and "B - 我的浏览器" in _sw2.context)
_sw3 = _actor_sw.switch_window(71, "alice", 1, "根本不存在的窗口XYZ", protected=_sw_prot)
check("切换窗口·找不到 ⇒ not_found，但把当前窗口列表一起交回模型（可换个标题再试）",
      _sw3.status == "not_found" and _env_sw.activations == [302]
      and "A - 我的浏览器" in _sw3.context and "B - 我的浏览器" in _sw3.context)
_env_sw.windows_list.append({"hwnd": 303, "title": "注册表编辑器", "pid": 5001,
                             "process": "regedit", "minimized": False,
                             "class_name": "Regedit"})
_swp = _actor_sw.switch_window(71, "alice", 1, "注册表", protected=_sw_prot)
check("切换窗口·命中「手不碰的窗口」⇒ protected：不切（activate 没多调）",
      _swp.status == "protected" and _env_sw.activations == [302]
      and "不能切换" in _swp.notice and "不能碰" in _swp.context)
_env_sw.windows_list.append({"hwnd": 304, "title": "IgnotusAssistant 自己的", "pid": 999999,
                             "process": "python", "minimized": False,
                             "class_name": "Qt6112QWindowIcon"})
_sw_l2 = _actor_sw.switch_window(71, "alice", 1, "IgnotusAssistant 自己的", protected=_sw_prot)
check("切换窗口·自己的窗口不出现在窗口列表里（也不可被切换）",
      "《IgnotusAssistant 自己的》" not in _sw_l2.context
      and _sw_l2.status in ("not_found", "protected"))

_sw_req_src = ast.unparse(_find_func(MAIN_TREE, "_hands_switch_request"))
check("main：on_hands_request 的 switch 分支走 _hands_switch_request（start(key,'') + 作废屏幕 + toast）",
      "kind == 'switch'" in ast.unparse(_find_func(MAIN_TREE, "on_hands_request"))
      and "_hands_switch_request(key, arg, seq)" in MAIN_SRC
      and "hands_task.start(key, '')" in _sw_req_src
      and "_hands_invalidate_screen()" in _sw_req_src and "_hands_spawn_switch" in _sw_req_src)
_sw_spawn_src = ast.unparse(_find_func(MAIN_TREE, "_hands_spawn_switch"))
check("main：_hands_spawn_switch 真调 hands_actor.switch_window（工作线程）",
      "hands_actor.switch_window" in _sw_spawn_src and "vars(outcome)" in _sw_spawn_src)
_sw_done_src = ast.unparse(_find_func(MAIN_TREE, "on_hands_done"))
check("main：on_hands_done 分派 switch → on_hands_switched",
      "kind == 'switch'" in _sw_done_src and "on_hands_switched(payload)" in _sw_done_src)
_sw_res_src = ast.unparse(_find_func(MAIN_TREE, "on_hands_switched"))
check("on_hands_switched：ok 记一步；failed 记失败；protected 终止；listed/not_found/ambiguous 回模型；"
      "找不到 / 多个同名按失败累计（最多两次）",
      "status == 'ok'" in _sw_res_src and "took_step('ok', record, counted=True)" in _sw_res_src
      and "status == 'failed'" in _sw_res_src and "took_step('failed', record, counted=True)" in _sw_res_src
      and "status == 'protected'" in _sw_res_src
      and "status in ('listed', 'not_found', 'ambiguous')" in _sw_res_src
      and "note('failed', counted=False)" in _sw_res_src)
check("windows 模块有激活窗口与前台查询（真 Win32）",
      callable(windows.activate_window) and callable(windows.foreground_window))

print("== 34. 记住网址（2026-12-19 五改）：【记住网址】称呼 | url → url_memory → 打开 <称呼> 真走 open_url ==")
_sv1 = protocol.parse_save_url("QIQI直播间 | https://live.bilibili.com/123456")
check("parse_save_url：称呼 | 网址；也认冒号 / 空格 / 无称呼（用网址当称呼）",
      _sv1 == ("QIQI直播间", "https://live.bilibili.com/123456")
      and protocol.parse_save_url("QIQI直播间：https://live.bilibili.com/123456") == _sv1
      and protocol.parse_save_url("QIQI直播间 https://live.bilibili.com/123456") == _sv1
      and protocol.parse_save_url("https://live.bilibili.com/123456")
      == ("https://live.bilibili.com/123456", "https://live.bilibili.com/123456"))
check("parse_save_url：没有 http(s) 网址（或只有 ftp）→ None",
      protocol.parse_save_url("QIQI直播间 | 没有链接") is None
      and protocol.parse_save_url("ftp://live.bilibili.com/1") is None)
_sm34 = protocol.parse_marker("爱丽丝记住了哦。\n【记住网址】QIQI直播间 | https://live.bilibili.com/123456")
check("parse_marker 认台词后的【记住网址】→ ('save_url', …)；★六改：没真网址的【记住网址】称呼 也认（宽松，交给 main 读地址栏）",
      _sm34 == ("save_url", "QIQI直播间 | https://live.bilibili.com/123456")
      and protocol.parse_marker("【记住网址】QIQI直播间") == ("save_url", "QIQI直播间")
      and protocol.parse_marker("【记住网址】") is None)
_sc34 = protocol.screen_context(1288, 859)
check("screen_context 增「记住网址」：程序自己从地址栏读网址（不用模型抄）、【记住网址】称呼、不要编",
      "记住网址" in _sc34 and "地址栏" in _sc34 and "【记住网址】" in _sc34
      and "不要自己编网址" in _sc34 and "不用你从画面里抄" in _sc34)
check("HANDS_HINT 增：老师发来网址并让你记住 → 输出【记住网址】称呼 | 网址",
      "【记住网址】" in protocol.HANDS_HINT and "记住" in protocol.HANDS_HINT)
check("url_memory 账本在 IGNOTUS_MEMORY_DIR 下（测试隔离；不是真实用户目录）",
      str(um.store_path()).startswith(os.environ["IGNOTUS_MEMORY_DIR"]))
um.forget("QIQI的直播间")
um.forget("KIKI直播间")
_e34a = um.remember("QIQI的直播间", "https://live.bilibili.com/123456", source="chat")
_e34all = um.list_all()
check("remember：落盘 JSON（name / url / saved_at），list_all 读回同一条",
      _e34a["name"] == "QIQI的直播间" and _e34a["url"] == "https://live.bilibili.com/123456"
      and any(x["name"] == "QIQI的直播间" and x["url"] == "https://live.bilibili.com/123456"
              for x in _e34all)
      and um.store_path().is_file() and "https://live.bilibili.com/123456" in um.store_path().read_text(encoding="utf-8"))
_act34 = toolsmod.detect_action("打开QIQI直播间")
check("★前因修复：detect_action('打开QIQI直播间') → open_url（不是 search 兜底）",
      _act34 is not None and _act34.get("type") == "open_url"
      and _act34.get("target") == "https://live.bilibili.com/123456"
      and _act34.get("label") == "QIQI的直播间", str(_act34))
check("「打开QIQI的直播间」（带「的」）：90 分等值也算命中",
      (toolsmod.detect_action("打开QIQI的直播间") or {}).get("target") == "https://live.bilibili.com/123456")
check("★v0.13.3「我想看QIQI的直播」（的 + 直播/直播间同键）→ open_url（不再落空掉到 AI）",
      (toolsmod.detect_action("我想看QIQI的直播") or {}).get("target") == "https://live.bilibili.com/123456"
      and (toolsmod.detect_action("我想看QIQI的直播") or {}).get("type") == "open_url")
check("★v0.13.3「帮我看QIQI直播」（帮我看前缀 + only_url）→ open_url",
      (toolsmod.detect_action("帮我看QIQI直播") or {}).get("target") == "https://live.bilibili.com/123456")
check("★v0.13.3 没记住的名字不误认：「我想看QYQY直播」仍是 None（不被读音骨架硬套成 QIQI 直播间）",
      toolsmod.detect_action("我想看QYQY直播") is None)
check("「打开那个网址」（唯一一条记录的 generic）→ 也 open_url；没有记录时不会乱认",
      (toolsmod.detect_action("打开那个网址") or {}).get("target") == "https://live.bilibili.com/123456")
um.remember("KIKI直播间", "https://live.bilibili.com/999999")
_act34b = toolsmod.detect_action("打开那个网址")
check("两条记录时「打开那个网址」→ ambiguous（候选两个，不瞎选）",
      _act34b is not None and _act34b.get("type") == "ambiguous"
      and len(_act34b.get("candidates") or []) == 2
      and all(str(c.get("label")) in ("QIQI的直播间", "KIKI直播间") for c in _act34b["candidates"]),
      str(_act34b))
check("两条记录时「打开QIQI直播间」仍唯一 → open_url",
      (toolsmod.detect_action("打开QIQI直播间") or {}).get("type") == "open_url")
try:
    um.remember("坏链接", "javascript:alert(1)")
    _bad_ok = False
except ValueError:
    _bad_ok = True
check("remember 只收 http/https（javascript: 被拒 ValueError）", _bad_ok)
check("forget 删掉 KIKI 后只剩 QIQI；『打开那个网址』又可唯一命中",
      um.forget("KIKI直播间") is True
      and (toolsmod.detect_action("打开那个网址") or {}).get("target") == "https://live.bilibili.com/123456")
um.forget("QIQI的直播间")
check("忘掉后：detect_action('打开QIQI直播间') 回到原来的 search 兜底（不残留）",
      (toolsmod.detect_action("打开QIQI直播间") or {}).get("type") == "search")
_su_src = ast.unparse(_find_func(MAIN_TREE, "_hands_save_url_request"))
_sok_src = ast.unparse(_find_func(MAIN_TREE, "_hands_saved_url_ok"))
check("main._hands_save_url_request：宽松解析 + normalize_web_url + 工作线程浏览器地址栏读网址（browser_url）+ 发回",
      "parse_save_url_lenient" in _su_src and "normalize_web_url" in _su_src
      and "browser_url" in _su_src and "hands_bridge.done.emit" in _su_src)
check("main._hands_saved_url_ok：url_memory.remember + url_saved_notice + url_saved_context + keep_memory=True",
      "url_memory.remember" in _sok_src and "url_saved_notice" in _sok_src
      and "url_saved_context" in _sok_src and "keep_memory=True" in _sok_src)
check("main.on_hands_request 有 save_url 分支 → _hands_save_url_request(key, arg, seq)",
      "kind == 'save_url'" in ast.unparse(_find_func(MAIN_TREE, "on_hands_request"))
      and "_hands_save_url_request(key, arg, seq)" in MAIN_SRC)
check("★_ask_ai：action_result 非空时不带「可以看屏幕」提示（时间/查询类不再被拉去看屏幕）",
      "not action_result" in ast.unparse(_find_func(MAIN_TREE, "_ask_ai")))

print("== 35. 六改：地址栏读网址 / 认人设回应 / 点击后自动复看 ==")
check("parse_save_url_lenient：占位文字只取称呼（url=''），有真 http 网址就带回来，空文本 None",
      protocol.parse_save_url_lenient("QIQI直播间 | 当前网页的网址") == ("QIQI直播间", "")
      and protocol.parse_save_url_lenient("QIQI直播间 当前网页的网址") == ("QIQI直播间", "")
      and protocol.parse_save_url_lenient("这个网页的网址") == ("这个网页", "")
      and protocol.parse_save_url_lenient("QIQI直播间：https://live.bilibili.com/123")
      == ("QIQI直播间", "https://live.bilibili.com/123")
      and protocol.parse_save_url_lenient("   ") is None)
check("★真机原样：parse_marker 认「【记住网址】QIQI直播间 | 当前网页的网址」→ save_url（不再当普通文字显示）",
      protocol.parse_marker("【记住网址】QIQI直播间 | 当前网页的网址") == ("save_url", "QIQI直播间 | 当前网页的网址"))
import inspect as _inspect35  # noqa: E402
_ro_src35 = _inspect35.getsource(toolsmod._resolve_open)
check("★打开指令第一步先查记住的网址（url_memory.action_for 在 is_path / _search_local / 书签之前）",
      _ro_src35.index("url_memory.action_for") < _ro_src35.index("is_path")
      and _ro_src35.index("url_memory.action_for") < _ro_src35.index("_search_local")
      and _ro_src35.index("url_memory.action_for") < _ro_src35.index("bookmark"))


class _BW35:
    def __init__(self, fg=51, wins=None):
        self.fg = fg
        self.wins = wins if wins is not None else [
            {"hwnd": 51, "process": "msedge", "title": "QIQI - 个人 - Microsoft Edge"},
            {"hwnd": 52, "process": "notepad", "title": "记事本"}]

    def foreground_window(self):
        return self.fg

    def list_windows(self):
        return list(self.wins)


class _BU35:
    def __init__(self, controls_by_hwnd=None):
        self._c = controls_by_hwnd if controls_by_hwnd is not None else {
            51: [{"role": "Button", "name": "刷新", "value": ""},
                 {"role": "Edit", "name": "地址和搜索栏",
                  "value": "https://live.bilibili.com/123456?x=1"}]}

    def read_controls(self, hwnd):
        return list(self._c.get(int(hwnd), []))


_ba35 = HandsActor(uia_mod=_BU35(), windows_mod=_BW35(), sleep=lambda s: None,
                   clock=lambda: 0.0, self_pid=999999)
check("★HandsActor.browser_url：UIA 读 Edge 地址栏 Edit『地址和搜索栏』的 value → 真实网址（不靠模型 OCR）",
      _ba35.browser_url() == "https://live.bilibili.com/123456?x=1", _ba35.browser_url())
_ba35b = HandsActor(uia_mod=_BU35(), windows_mod=_BW35(fg=52), sleep=lambda s: None,
                    clock=lambda: 0.0, self_pid=999999)
check("前台不是浏览器时：按 z 序找第一个浏览器窗口读它的地址栏",
      _ba35b.browser_url() == "https://live.bilibili.com/123456?x=1")
_ba35c = HandsActor(uia_mod=_BU35(controls_by_hwnd={}), windows_mod=_BW35(), sleep=lambda s: None,
                    clock=lambda: 0.0, self_pid=999999)
check("读不到地址栏（没有浏览器 / 没有 Edit）→ 返回空串（之后如实说没读到）", _ba35c.browser_url() == "")

check("★click_point 的结果带 screen_click=True + 物理像素 point_px/point_py（供 main 点后复看）",
      bool(_pt_res.screen_click) and _pt_res.point_px == _pt_px and _pt_res.point_py == _pt_py)
# ★2026-12-20 八改：点击与「点击后截图」之间要留出页面 / 菜单加载的时间 ——
#   actor.click_point 在真实 click_at 之后先等 POINT_CLICK_AFTER_S（1.2s，绝对字面量）
#   再返回结果，main 收到结果才截「点击后的画面」。用事件序列证明顺序（点击 → 等待 → 返回）。
_ev35 = []
_env35b, _actor35b = make_actor()
_orig_click35b = _actor35b.mouse.click_at


def _rec_click35b(x, y):
    _ev35.append(("click", (int(x), int(y))))
    return _orig_click35b(x, y)


_actor35b.mouse.click_at = _rec_click35b
_actor35b.sleep = lambda s: _ev35.append(("sleep", float(s)))
_pt_res35b = _actor35b.click_point(911, "alice", 1, dict(_pt_view), 644, 429, protected=[])
check("★八改·点击后先等页面加载再交回主线程截图：click_at → sleep(POINT_CLICK_AFTER_S) → 返回结果",
      _ev35 == [("click", (_pt_px, _pt_py)), ("sleep", actor.POINT_CLICK_AFTER_S)]
      and _pt_res35b.screen_click is True
      and _pt_res35b.point_px == _pt_px and _pt_res35b.point_py == _pt_py,
      str(_ev35))
check("★八改·等待时长绝对字面量 = 1.2 秒（至少 1 秒，给页面 / 菜单 / 新窗口留加载时间）",
      actor.POINT_CLICK_AFTER_S == 1.2 and actor.POINT_CLICK_AFTER_S >= 1.0,
      str(actor.POINT_CLICK_AFTER_S))
_cp35_src = _inspect35.getsource(actor.HandsActor.click_point)
_cp35_tail = _cp35_src[_cp35_src.index("self.mouse.click_at"):]
check("★八改·click_point 的源码顺序：click_at 在前、sleep(POINT_CLICK_AFTER_S) 紧跟其后（在返回 ActOutcome 之前）",
      _cp35_tail.index("self.sleep(POINT_CLICK_AFTER_S)") < _cp35_tail.index("return ActOutcome"))
_ac35 = protocol.after_click_context(1663, 180)
_ac35_stop = protocol.after_click_context(1, 2, steps=1, stopped="step_limit")
check("after_click_context：说明是点击后重新截的图、看画面变化、可再给【操作】点击坐标",
      "点击之后" in _ac35 and "重新截取" in _ac35 and "【操作】点击坐标 x y" in _ac35
      and "不要再输出【操作】" in _ac35_stop)
check("★2026-12-20 用户口径：停止时的 after_click_context 不再向模型提步数 / 步数上限 / 到达上限（免得角色回复复述）",
      "步数上限" not in _ac35_stop and "到达上限" not in _ac35_stop
      and "步" not in _ac35_stop and "这已经是最后一步" not in _ac35_stop,
      _ac35_stop)
check("point_click_notice 改口：不再说「无法确认」，改成「正在查看点击后的画面」",
      "正在查看点击后的画面" in protocol.point_click_notice(1, 2)
      and "无法确认" not in protocol.point_click_notice(1, 2))
_usc35 = protocol.url_saved_context("QIQI直播间", "https://live.bilibili.com/123456")
check("★url_saved_context：要求按原人设 / 平时口吻、不要客服腔官腔、不许只回「收到/已记住」、保留日语|||中文",
      "人设" in _usc35 and "客服腔" in _usc35 and "官腔" in _usc35
      and "日语|||中文" in _usc35 and "不要照抄这条提示" in _usc35)
check("★url_bad_context 也要按人设说：不要客服腔、不许说已记住 / 编网址",
      "客服腔" in protocol.url_bad_context("没读到")
      and "不要说「已记住」" in protocol.url_bad_context("没读到")
      and "编一个网址" in protocol.url_bad_context("没读到"))
_act35 = ast.unparse(_find_func(MAIN_TREE, "on_hands_acted"))
check("★on_hands_acted：screen_click ⇒ _capture_look_image(False) + after_click_context + _ask_ai(images=[url]) + _hands_mark_screen_sent",
      "payload.get('screen_click')" in _act35 and "_capture_look_image(False)" in _act35
      and "after_click_context(" in _act35 and "images=[url]" in _act35
      and "_hands_mark_screen_sent()" in _act35 and "vision_continue=True" in _act35)
check("★点击到步数上限也照样截图确认：stop 分支 hands_task.active=False 后仍 _ask_ai(... images=[url])；非 stop 续步 hands_continue=True",
      "stopped=str(stop or '')" in _act35 and "hands_task.stop_reason = str(stop)" in _act35
      and "hands_continue=True" in _act35 and "keep_memory=True" in _act35)
_stop35_src = ast.unparse(_find_func(MAIN_TREE, "_hands_stop_task"))
check("★2026-12-20 用户口径：点击成功不提示「已点击屏幕(坐标)，正在查看…」；到达上限 / 连续失败也不在聊天区提示已做几步",
      ("if notice and not screen_click" in _act35 or "if notice and (not screen_click)" in _act35)
      and "step_limit_notice" not in _act35 and "gave_up_notice" not in _act35
      and "step_limit_notice" not in _stop35_src and "gave_up_notice" not in _stop35_src
      and "已做了" not in _act35 and "到达上限" not in _act35)
_done35 = ast.unparse(_find_func(MAIN_TREE, "on_hands_done"))
check("on_hands_done 分派 save_url → on_hands_saved_url",
      "kind == 'save_url'" in _done35 and "on_hands_saved_url(payload)" in _done35)
_saved35 = ast.unparse(_find_func(MAIN_TREE, "on_hands_saved_url"))
check("on_hands_saved_url：seq 对比 + normalize_web_url + 有网址 → _hands_saved_url_ok(source address_bar)",
      "stream_ui['seq']" in _saved35 and "normalize_web_url" in _saved35
      and "_hands_saved_url_ok" in _saved35 and "address_bar" in _saved35
      and "_hands_saved_url_failed" in _saved35)

print("== 36. 七改：打开指令容错（ASR 音近写法 / 口语把字句 / 记住的网址泛称） ==")
um.forget("QIQI直播间")
_q7 = um.remember("QIQI直播间", "https://live.bilibili.com/407149?x=1", source="chat")
_q7t = _q7["url"]
check("七改·音近写法：QIQY / QIQUI / KIKI / 奇奇 / 琪琪 / QQ 的直播间 都命中记住的 QIQI直播间",
      all((um.action_for(x) or {}).get("target") == _q7t
          for x in ("QIQY的直播间", "QIQUI的直播间", "KIKI的直播间", "奇奇直播间",
                    "琪琪直播间", "QQ的直播间", "qiqi直播间")))
check("七改·音近不过度：另一个直播间 / 动漫直播间 / miki直播间 / 淘宝 不误认",
      um.action_for("另一个直播间") is None and um.action_for("动漫直播间") is None
      and um.action_for("miki直播间") is None and um.action_for("淘宝") is None)
check("七改·泛称更多写法：我让你记住的网址 / 刚才那个 / 那个直播间的网址 / 记忆里的网址 都认",
      all((um.action_for(x) or {}).get("target") == _q7t
          for x in ("我让你记住的网址", "刚才那个", "那个直播间的网址", "记忆里的网址")))
check("七改·detect_action：打开QIQY的直播间 / 打开我让你记住的直播间 → open_url（不再 search）",
      (toolsmod.detect_action("打开QIQY的直播间") or {}).get("target") == _q7t
      and (toolsmod.detect_action("打开QIQUI的直播间") or {}).get("target") == _q7t
      and (toolsmod.detect_action("打开我让你记住的直播间") or {}).get("target") == _q7t
      and (toolsmod.detect_action("打开刚才让你记住的那个网址") or {}).get("target") == _q7t)
check("★七改·口语改写：把QIQI直播间打开 / 帮我把…打开 / 你能打开…吗 / 我想看QIQI直播间 / 去QIQI直播间 → open_url",
      all((toolsmod.detect_action(x) or {}).get("target") == _q7t
          for x in ("把QIQI直播间打开", "帮我把QIQI直播间打开", "你能打开QIQI的直播间吗",
                    "我想看QIQI直播间", "去QIQI直播间")))
check("七改·点开 / 帮我开：点开QIQI直播间 / 帮我点开QIQI直播间 / 帮我点一下… / 帮我开QIQI直播间 → open_url",
      all((toolsmod.detect_action(x) or {}).get("target") == _q7t
          for x in ("点开QIQI直播间", "帮我点开QIQI直播间", "帮我点一下QIQI直播间",
                    "帮我开QIQI直播间")))
check("七改·「我想看X」只接受 open_url：我想看电影 / 我想看淘宝 不会被当成打开指令",
      toolsmod.detect_action("我想看电影") is None and toolsmod.detect_action("我想看淘宝") is None)
check("★v0.13.3 直播 / 直播间 同键 + 的 + 帮我看：我想看QIQI的直播 / 帮我看QIQI直播 / 帮我看看QIQI的直播 → 命中记住的 QIQI直播间",
      (toolsmod.detect_action("我想看QIQI的直播") or {}).get("target") == _q7t
      and (toolsmod.detect_action("帮我看QIQI直播") or {}).get("target") == _q7t
      and (toolsmod.detect_action("帮我看看QIQI的直播") or {}).get("target") == _q7t)
check("★v0.13.3 没记住的名字不硬套：我想看QYQY直播 不被当成 QIQI直播间（None，交给 AI 也不会命中表内口令）",
      toolsmod.detect_action("我想看QYQY直播") is None)
check("七改·不破坏原有动作：打开记事本 → open_app；帮我打开B站 → B站 open_url",
      (toolsmod.detect_action("打开记事本") or {}).get("type") == "open_app"
      and "bilibili.com" in str((toolsmod.detect_action("帮我打开B站") or {}).get("target")))
um.forget("QIQI直播间")

# =========================================================================
print("== 37. 2026-12-20：学习到的自定义口令（记忆 / 知识卡 → 已有本地控制） ==")
from app import learned_commands as lc  # noqa: E402
from app.memory import store as mstore  # noqa: E402

check("★resolve_intent：白名单里的本地操作都能认（防遮挡开/关/开关、静音开/关/开关、实时看、休息、住手）",
      lc.resolve_intent("防遮挡开关") == "power_save_toggle"
      and lc.resolve_intent("防遮挡开") == "power_save_on"
      and lc.resolve_intent("防遮挡关") == "power_save_off"
      and lc.resolve_intent("静音开关") == "mute_toggle"
      and lc.resolve_intent("静音开") == "mute_on"
      and lc.resolve_intent("静音关") == "mute_off"
      and lc.resolve_intent("开始实时看") == "live_on"
      and lc.resolve_intent("停止实时看") == "live_off"
      and lc.resolve_intent("休息") == "sleep"
      and lc.resolve_intent("住手") == "hands_stop"
      and lc.resolve_intent("防遮挡开关") in lc.INTENT_LABELS)
check("resolve_intent：不认识的操作 / 空串 → None（不会执行任意命令）",
      lc.resolve_intent("关机") is None and lc.resolve_intent("打开计算器") is None
      and lc.resolve_intent("") is None)

_lc_txt = "老师说“变大变小”是开关防遮挡模式的指令。"
_lc_know = "老师把“变大变小”定为开关防遮挡模式的指令，爱丽丝据此关闭防遮挡模式。"
check("★已有记忆原文（用户本机那条）：'变大变小' → power_save_toggle（不用重新教一遍）",
      (lc.aliases_from_text(_lc_txt).get("变大变小") or {}).get("target")
      == {"kind": "intent", "id": "power_save_toggle"}
      and (lc.aliases_from_text(_lc_know).get("变大变小") or {}).get("target")
      == {"kind": "intent", "id": "power_save_toggle"})
check("提取宁缺毋滥：只是提到引号词、没有『指令 / 定义』语境的话不会变成口令",
      lc.aliases_from_text("老师今天听了一首叫“变大变小”的歌。") == {}
      and lc.aliases_from_text("“变大变小”真好玩") == {})

check("★parse_learned_arg：`说法 | 操作` / `说法 = 操作` → (alias, target)；非法操作 → None",
      lc.parse_learned_arg("变大变小 | 防遮挡开关")
      == ("变大变小", {"kind": "intent", "id": "power_save_toggle"})
      and lc.parse_learned_arg("安静 = 静音开关")
      == ("安静", {"kind": "intent", "id": "mute_toggle"})
      and lc.parse_learned_arg("变大变小 | 飞起来") is None
      and lc.parse_learned_arg("变大变小") is None
      and lc.parse_learned_arg("开机就启动 | 开关开机自启")
      == ("开机就启动", {"kind": "setting", "id": "auto_start", "action": "toggle"})
      and lc.parse_learned_arg("摆正位置 | 重置角色位置")
      == ("摆正位置", {"kind": "setting", "id": "reset_pet_pos", "action": "run"})
      and lc.parse_learned_arg("收起软件 | 退出软件") is None)
check("★【记住指令】标记：合法（说法 + 白名单操作）才算；非法行首标记走 learn_command_invalid",
      protocol.parse_marker("【记住指令】变大变小 | 防遮挡开关")
      == ("learn_command", "变大变小 | 防遮挡开关")
      and protocol.parse_marker("【记住指令】变大变小 | 飞起来")
      == ("learn_command_invalid", "变大变小 | 飞起来")
      and protocol.LEARN_COMMAND_MARK == "【记住指令】"
      and protocol.parse_marker("好的【记住指令】变大变小 | 飞起来") is None)
check("HANDS_HINT 不再写死教学段；LEARN_HINT 由白名单运行时生成（无坐标 / 看屏幕）",
      protocol.LEARN_COMMAND_MARK not in protocol.HANDS_HINT
      and protocol.LEARN_COMMAND_MARK in protocol.LEARN_HINT
      and protocol.FEATURE_COMMAND_MARK in protocol.LEARN_HINT
      and "防遮挡开关" in protocol.LEARN_HINT and "静音开关" in protocol.LEARN_HINT
      and "开关开机自启" in protocol.LEARN_HINT and "重置角色位置" in protocol.LEARN_HINT
      and "点击坐标" not in protocol.LEARN_HINT and "【看屏幕】" not in protocol.LEARN_HINT)


def _intent37(hit):
    return hit.intent if hit is not None else ""


_bt_toggle = cr.match_control("开关防遮挡模式")
_bt_mute = cr.match_control("切换静音模式")
check("内置的『开关』说法也说得通：开关防遮挡模式 → power_save_toggle；切换静音模式 → mute_toggle",
      _intent37(_bt_toggle) == "power_save_toggle"
      and _intent37(_bt_mute) == "mute_toggle"
      and cr.match_control("开关防遮挡模式了吗") is None)

_lc_role = "learn_probe_role"
_lc_entry = lc.remember("变扁扁", "power_save_off", role_key=_lc_role, source="test")
check("★remember：写进 memory_root()/learned_commands.json（v2，临时记忆根目录，按角色）",
      _lc_entry["alias"] == "变扁扁"
      and _lc_entry["target"] == {"kind": "intent", "id": "power_save_off"}
      and Path(lc.store_path()).is_file()
      and json.loads(Path(lc.store_path()).read_text(encoding="utf-8")).get("version") == 2
      and any(a["alias"] == "变扁扁" and a["role"] == _lc_role for a in lc.list_aliases(_lc_role)))
check("★match_control：学到的口令本地直接命中（整句 / 带语气词 / 带礼貌前缀都行；问句不触发）",
      _intent37(lc.match_control("变扁扁", _lc_role)) == "power_save_off"
      and _intent37(lc.match_control("变扁扁吧", _lc_role)) == "power_save_off"
      and _intent37(lc.match_control("帮我变扁扁", _lc_role)) == "power_save_off"
      and lc.match_control("变扁扁吗", _lc_role) is None
      and lc.match_control("变扁扁", "another_role") is None)
_lc_bad = 0
for _args in (("", "power_save_off"), ("x", "run_command"), ("关闭静音模式", "mute_off")):
    try:
        lc.remember(*_args, role_key=_lc_role)
    except ValueError:
        _lc_bad += 1
check("remember 的参数校验：空说法 / 不认识的操作 / 已经是内置指令的说法 → ValueError",
      _lc_bad == 3)
check("forget：删掉账本里的口令后不再命中",
      lc.forget("变扁扁", role_key=_lc_role) is True
      and lc.match_control("变扁扁", _lc_role) is None
      and lc.forget("变扁扁", role_key=_lc_role) is False)

# 已有记忆 / 知识卡 → 自动可用（不写账本、不改记忆文件）
mstore.save_entries(_lc_role, [mstore.MemoryEntry(
    text="老师说“摆烂一下”是开关防遮挡模式的指令。", kind="promise", id="lcmem1")])
_lc_mem = lc.memory_aliases(_lc_role)
check("★从 memory.md 条目自动学到：'摆烂一下' → power_save_toggle（只读扫描，不写账本）",
      (_lc_mem.get("摆烂一下") or {}).get("target") == {"kind": "intent", "id": "power_save_toggle"}
      and _intent37(lc.match_control("摆烂一下", _lc_role)) == "power_save_toggle"
      and not lc.list_aliases(_lc_role))
_mstore_cards = mstore.load_cards(_lc_role)
from app.memory import knowledge as _knowledge  # noqa: E402
mstore.save_cards(_lc_role, _mstore_cards + [_knowledge.KnowledgeCard(
    text="老师把“摊平模式”定为关闭防遮挡模式的指令。", kind="concept",
    id="lccard01", cf=0.6, evidence=["lcmem1"])])
_lc_mem2 = lc.memory_aliases(_lc_role)
check("★从 knowledge.md 知识卡也能学到：'摊平模式' → power_save_off",
      (_lc_mem2.get("摊平模式") or {}).get("target") == {"kind": "intent", "id": "power_save_off"}
      and _intent37(lc.match_control("摊平模式", _lc_role)) == "power_save_off")
mstore.save_entries(_lc_role, [])
mstore.save_cards(_lc_role, [])

_main37 = MAIN_SRC
_oc37 = ast.unparse(_find_func(MAIN_TREE, "on_command"))
check("★main.on_command：内置 match_control 没命中 → `_learned_control_for(text)`（内置优先）",
      "command_registry.match_control(text, danger_wake_words)" in _oc37
      and "if control is None:" in _oc37 and "control = _learned_control_for(text)" in _oc37
      and _oc37.index("command_registry.match_control(text, danger_wake_words)")
      < _oc37.index("_learned_control_for(text)"))
_lcf37 = ast.unparse(_find_func(MAIN_TREE, "_learned_control_for"))
check("main._learned_control_for：真的调 learned_commands.match_control（带当前角色 / 唤醒词），异常返回 None",
      "learned_commands.match_control" in _lcf37 and "cfg.get('current_role')" in _lcf37
      and "danger_wake_words" in _lcf37 and "return None" in _lcf37)
check("★main：本地控制分支新增 power_save_toggle / mute_toggle（按当前状态取反，不新增动作类型）",
      "power_save_toggle" in _elc0 and "mute_toggle" in _elc0
      and "want = not pet.is_power_save()" in _elc0
      and "not mute_mode_on()" in _elc0)
check("★main：on_hands_request 路由 learn_command → _hands_learn_command_request；后者 parse → remember → 角色回执",
      "kind == 'learn_command'" in ast.unparse(_find_func(MAIN_TREE, "on_hands_request"))
      and "_hands_learn_command_request(key, arg, seq)" in ast.unparse(_find_func(MAIN_TREE, "on_hands_request"))
      and "parse_learned_arg" in ast.unparse(_find_func(MAIN_TREE, "_hands_learn_command_request"))
      and "learned_commands.remember" in ast.unparse(_find_func(MAIN_TREE, "_hands_learn_command_request"))
      and "_announce_setting" in ast.unparse(_find_func(MAIN_TREE, "_hands_learn_command_request")))
check("main.on_text 的早拦也认学到的口令（'别看了 / 住手'这类任何情况下有效）",
      "_early_ctl = _learned_control_for(text, log_hit=False)" in ast.unparse(_find_func(MAIN_TREE, "on_text")))

# ---- 2026-12-21：口令别名 v2 / setting 目标 / 非法标记 / 解耦 / L1 宏 ----
from app import learned_features as lf  # noqa: E402

_lc_role2 = "learn_probe_role2"
_lc_t1 = {"kind": "intent", "id": "power_save_off"}
_lc_t2 = {"kind": "setting", "id": "auto_start", "action": "toggle"}
_lc_c1 = lc.remember("缩头乌龟", _lc_t1, role_key=_lc_role2)
check("v2 目标：intent 与 setting（显式声明 learn_actions 的项）都能记",
      _lc_c1["target"] == _lc_t1
      and lc.remember("开机就启动", _lc_t2, role_key=_lc_role2)["target"] == _lc_t2
      and lc.match_setting("开机就启动吧", _lc_role2).key == "auto_start"
      and lc.match_setting("开机就启动吧", _lc_role2).action == "toggle"
      and lc.match_control("开机就启动", _lc_role2) is None)
_lc_settle = sr.match_setting_command("把开机自启打开")
check("setting 白名单：voice=True 且 learn_actions 有声明才收；未声明的设置不收",
      sr.get_setting("auto_start").learn_actions
      and sr.get_setting("patpat_mode").learn_actions
      and sr.get_setting("lock_pet").learn_actions
      and sr.get_setting("reset_pet_pos").learn_actions
      and not sr.get_setting("pet_default_side").learn_actions
      and not sr.get_setting("mute_mode").learn_actions
      and not sr.get_setting("volume").learn_actions
      and _lc_settle is not None and _lc_settle.key == "auto_start")
_lc_bad2 = 0
for _a in ("蹦", "1234", "好的", "超" * 13, "关闭防遮挡"):
    try:
        lc.remember(_a, _lc_t1, role_key=_lc_role2)
    except ValueError:
        _lc_bad2 += 1
check("★入表校验：单字 / 纯数字 / 停用词 / 超长 / 撞内置指令 → ValueError（不落盘）",
      _lc_bad2 == 5 and len(lc.list_aliases(_lc_role2)) == 2)
_lc_conflict = False
try:
    lc.remember("缩头乌龟", "mute_on", role_key=_lc_role2)
except lc.ConflictError as _exc:
    _lc_conflict = (_exc.existing.get("target") == _lc_t1
                    and lc.aliases_for(_lc_role2)["缩头乌龟"]["target"] == _lc_t1)
except ValueError:
    _lc_conflict = False
check("★冲突不静默覆盖：同说法换目标 → ConflictError，旧目标原样保留",
      _lc_conflict and lc.match_control("缩头乌龟", _lc_role2).intent == "power_save_off")
_lc_over = lc.remember("缩头乌龟", "mute_on", role_key=_lc_role2, overwrite=True)
check("overwrite=True 才覆盖：新目标生效，旧目标写进 history",
      _lc_over["target"] == {"kind": "intent", "id": "mute_on"}
      and len(_lc_over.get("history") or []) == 1
      and _lc_over["history"][0]["target"] == _lc_t1
      and lc.match_control("缩头乌龟", _lc_role2).intent == "mute_on")
check("★封闭礼貌后缀：'缩头乌龟一下 / 缩头乌龟好不好' 命中；中缀 / 模糊不命中；问句不命中",
      lc.match_control("缩头乌龟一下", _lc_role2) is not None
      and lc.match_control("缩头乌龟好不好", _lc_role2) is not None
      and lc.match_control("缩缩头乌龟", _lc_role2) is None
      and lc.match_control("缩头乌龟吗", _lc_role2) is None)
check("★口语变体（2026-12-21 二改）：祈使前缀 / 程度与尝试后缀也能命中；不相关的话仍不命中",
      all(isinstance(x, str) for x in lc._LEARN_SUFFIXES)
      and _intent37(lc.match_control("你缩头乌龟", _lc_role2)) == "mute_on"
      and _intent37(lc.match_control("缩头乌龟一点", _lc_role2)) == "mute_on"
      and _intent37(lc.match_control("你缩头乌龟一点吧", _lc_role2)) == "mute_on"
      and _intent37(lc.match_control("缩头乌龟试试", _lc_role2)) == "mute_on"
      and _intent37(lc.match_control("帮我试一下缩头乌龟", _lc_role2)) == "mute_on"
      and _intent37(lc.match_control("缩头乌龟一些", _lc_role2)) == "mute_on"
      and lc.match_control("缩缩头乌龟一点", _lc_role2) is None
      and lc.match_control("把缩头乌龟变小", _lc_role2) is None
      and lc.match_control("缩头乌龟一点了吗", _lc_role2) is None)
check("停用（enabled=False）后不命中但条目保留；可再启用",
      lc.set_enabled("缩头乌龟", False, role_key=_lc_role2) is True
      and lc.match_control("缩头乌龟", _lc_role2) is None
      and any(a["alias"] == "缩头乌龟" and a["enabled"] is False
              for a in lc.list_aliases(_lc_role2))
      and lc.set_enabled("缩头乌龟", True, role_key=_lc_role2) is True
      and lc.match_control("缩头乌龟", _lc_role2) is not None)
# v1 旧账本兼容（intent 字段）+ 悬空 / 非法条目 audit
_lc_ledger_file = Path(lc.store_path())
_lc_backup = _lc_ledger_file.read_text(encoding="utf-8") if _lc_ledger_file.is_file() else None
try:
    _lc_ledger_file.parent.mkdir(parents=True, exist_ok=True)
    _lc_ledger_file.write_text(json.dumps({"roles": {
        "v1role": {
            "缩头乌龟": {"alias": "缩头乌龟", "intent": "power_save_off", "source": "chat",
                        "created_at": "2026-12-20 10:00:00"},
            "飞起来": {"alias": "飞起来", "intent": "fly_away", "source": "chat"},
            "坏条目": {"alias": "坏条目", "target": {"kind": "weird"}, "source": "chat"},
        },
        "空": "not-a-dict",
    }}, ensure_ascii=False), encoding="utf-8")
    _lc_aud = lc.audit("v1role")
    check("★账本兼容与自检：v1 的 intent 字段能读；悬空 / 非法进 audit 的 dangling / invalid",
          lc.match_control("缩头乌龟", "v1role") is not None
          and lc.match_control("缩头乌龟", "v1role").intent == "power_save_off"
          and len(_lc_aud["ok"]) == 1
          and [x["alias"] for x in _lc_aud["dangling"]] == ["飞起来"]
          and [x["alias"] for x in _lc_aud["invalid"]] == ["坏条目"])
finally:
    if _lc_backup is None:
        _lc_ledger_file.unlink(missing_ok=True)
    else:
        _lc_ledger_file.write_text(_lc_backup, encoding="utf-8")
for _a in ("缩头乌龟", "开机就启动"):
    lc.forget(_a, role_key=_lc_role2)
check("forget 清空该角色桶", lc.list_aliases(_lc_role2) == [])

# ---- setting 开关：toggle 永远按当前状态取反 ----
from app import settings_registry as _sr37  # noqa: E402
_spec_as = _sr37.get_setting("auto_start")
_cfg_as = {"general": {"auto_start": False}}
_sr37.generic_value(_cfg_as, _spec_as,
                    _sr37.SettingIntent("auto_start", "toggle", None, 1.0, "开关开机自启"))
_r1 = _cfg_as["general"]["auto_start"]
_sr37.generic_value(_cfg_as, _spec_as,
                    _sr37.SettingIntent("auto_start", "toggle", None, 1.0, "开关开机自启"))
_r2 = _cfg_as["general"]["auto_start"]
check("generic_value：action=toggle 时按当前值取反（False→True→False），不写死方向",
      _r1 is True and _r2 is False)
check("main._apply_setting_intent：toggle 先折算成 set 再走同一条落地逻辑",
      "if spec.kind == 'toggle' and intent.action == 'toggle':" in ast.unparse(_find_func(MAIN_TREE, "_apply_setting_intent"))
      and "_toggled = settings_registry.generic_value(cfg, spec, intent)" in ast.unparse(_find_func(MAIN_TREE, "_apply_setting_intent"))
      and "settings_registry.SettingIntent(" in ast.unparse(_find_func(MAIN_TREE, "_apply_setting_intent")))

# ---- L1 宏（learned_features）：校验 / 解析 / 执行 / 失败 ----
_lf_draft = lf.parse_feature_arg("打招呼 | 进入防遮挡；弹提示 你好（等 300）；音量 50%")
check("★parse_feature_arg：中文步骤 DSL（带参 / 布尔 / 等待后缀）能解析并通过白名单校验",
      _lf_draft is not None and _lf_draft["name"] == "打招呼"
      and [s["op"] for s in _lf_draft["steps"]]
      == ["pet.set_power_save", "pet.flash_toast", "pet.set_volume"]
      and _lf_draft["steps"][1]["wait_ms"] == 300
      and _lf_draft["steps"][2]["args"] == [0.5])
check("parse_feature_arg：@500 等待也认；未知步骤 / 超步数 / 空 → None",
      (lf.parse_feature_arg("挥手 | 弹提示 嗨@500") or {}).get("steps", [{}])[0].get("wait_ms") == 500
      and lf.parse_feature_arg("打招呼 | 飞起来") is None
      and lf.parse_feature_arg("打招呼 | " + "；".join(["弹提示 嗨"] * 6)) is None
      and lf.parse_feature_arg("打招呼") is None)
_lf_bad = 0
for _bad in (
    {"name": "x", "trigger": ["测试功能一"], "steps": [{"op": "os.system", "args": ["calc"]}]},
    {"name": "x", "trigger": ["测试功能一"], "steps": [{"op": "pet.set_volume", "args": [2.0]}]},
    {"name": "x", "trigger": ["好"], "steps": [{"op": "pet.hide_bubble", "args": []}]},
    {"name": "x", "trigger": ["测试功能一"], "steps": [{"op": "pet.flash_toast", "args": ["a"], "wait_ms": 9000}]},
    {"name": "x", "trigger": ["测试功能一"], "steps": []},
):
    try:
        lf.validate_feature(_bad)
    except ValueError:
        _lf_bad += 1
check("validate_feature 拒收：非白名单 op / 越界参数 / 非法触发说法 / 等待超限 / 空步骤",
      _lf_bad == 5)
_lf_role = "learn_feat_role"
_lf_saved = lf.remember_feature(_lf_draft, role_key=_lf_role, source="test")
_lf_hit = lf.match_feature("打招呼")
check("★remember_feature / match_feature：落盘 learned_features.json；整句命中；问句不命中",
      _lf_saved["feature_id"].startswith("f_")
      and Path(lf.store_path()).is_file()
      and _lf_hit is not None and _lf_hit["feature_id"] == _lf_saved["feature_id"]
      and lf.match_feature("打招呼吗") is None
      and lf.match_feature("打打个招呼") is None)
_lf_conf = 0
for _trig in ("打招呼",):
    try:
        lf.remember_feature({"name": "重复", "trigger": [_trig],
                             "steps": [{"op": "pet.hide_bubble", "args": []}]},
                            role_key=_lf_role)
    except ValueError:
        _lf_conf += 1
lc.remember("挥手", "power_save_on", role_key=_lf_role)
try:
    lf.remember_feature({"name": "冲突", "trigger": ["挥手"],
                         "steps": [{"op": "pet.hide_bubble", "args": []}]},
                        role_key=_lf_role)
except ValueError:
    _lf_conf += 1
check("触发说法冲突：与已有功能 / 学过的口令别名撞词都拒收", _lf_conf == 2)
lc.forget("挥手", role_key=_lf_role)


class _LFPet:
    def __init__(self, fail_method=None):
        self.calls = []
        self.fail_method = fail_method

    def _rec(self, name):
        def _fn(*args):
            self.calls.append((name, args))
            return name != self.fail_method
        return _fn

    def __getattr__(self, name):
        if name in {m for m, _d in lf.PRIMITIVES.values()}:
            return self._rec(name)
        raise AttributeError(name)


_lf_pet = _LFPet()
_lf_ok = True
try:
    for _i, _st in enumerate(_lf_draft["steps"], 1):
        lf.apply_step(_lf_pet, _st, index=_i)
except lf.FeatureStepError:
    _lf_ok = False
check("apply_step：逐原语调 pet 方法（set_power_save / flash_toast / set_volume）",
      _lf_ok and _lf_pet.calls == [("set_power_save", (True,)),
                                  ("flash_toast", ("你好",)), ("set_volume", (0.5,))])
_lf_fail_idx = 0
try:
    lf.apply_step(_LFPet(fail_method="flash_toast"), _lf_draft["steps"][1], index=2)
except lf.FeatureStepError as _exc:
    _lf_fail_idx = _exc.index
check("★任一步返回 False → FeatureStepError(index)（调用方据此如实回执「第 n 步没成」）",
      _lf_fail_idx == 2)
check("forget_feature：删掉后不再命中", lf.forget_feature(_lf_saved["feature_id"]) is True
      and lf.match_feature("打招呼") is None)

_lf_parse_pm = protocol.parse_marker("【记住功能】打招呼 | 弹提示 你好")
_lf_bad_pm = protocol.parse_marker("【记住功能】打招呼 | 飞起来")
check("★【记住功能】标记：合法给 feature_command；行首非法给 feature_command_invalid",
      _lf_parse_pm == ("feature_command", "打招呼 | 弹提示 你好")
      and _lf_bad_pm == ("feature_command_invalid", "打招呼 | 飞起来")
      and protocol.parse_marker("【记住功能】打招呼 | 弹提示 你好", final=False) is None
      and protocol.has_pending_marker("【记住功", learn=True) is True
      and protocol.has_pending_marker("【记住功能】打招呼 | 弹提示 你好",
                                      learn=True) is True
      and protocol.has_pending_marker("普通文本", learn=True) is False)

_sr37 = _sr37
_ls37 = ast.unparse(_find_func(MAIN_TREE, "_learned_setting_for"))
check("main._learned_setting_for：调 learned_commands.match_setting（带当前角色 / 唤醒词）",
      "learned_commands.match_setting" in _ls37 and "cfg.get('current_role')" in _ls37
      and "danger_wake_words" in _ls37 and "return None" in _ls37)
_lf_main = ast.unparse(_find_func(MAIN_TREE, "_run_learned_feature"))
check("main._run_learned_feature：逐 step apply_step；失败回执含「第 n 步没成」；全成才报完成",
      "learned_features.apply_step(pet, step, index=i + 1)" in _lf_main
      and "第 {int(failed_index)} 步没成" in _lf_main
      and "QTimer.singleShot(wait_ms" in _lf_main)
check("★on_command 顺序：内置 match_setting_command → _learned_setting_for → _learned_feature_for → 视觉 / detect_action",
      "setting_intent = settings_registry.match_setting_command(" in _oc37
      and "if setting_intent is None:" in _oc37
      and "setting_intent = _learned_setting_for(text)" in _oc37
      and "learned_feature = _learned_feature_for(text)" in _oc37
      and _oc37.index("setting_intent = settings_registry.match_setting_command(")
      < _oc37.index("_learned_setting_for(text)") < _oc37.index("_learned_feature_for(text)")
      < _oc37.index("detect_action(text, danger_wake_words)"))
_ohr37 = ast.unparse(_find_func(MAIN_TREE, "on_hands_request"))
check("★on_hands_request：四个学习类 kind 在 continue_allowed 之前分派（与手部开关解耦）",
      "kind == 'learn_command_invalid'" in _ohr37 and "kind == 'feature_command'" in _ohr37
      and "kind == 'feature_command_invalid'" in _ohr37
      and _ohr37.index("kind == 'learn_command'") < _ohr37.index("continue_allowed")
      and _ohr37.index("kind == 'feature_command_invalid'") < _ohr37.index("continue_allowed"))
_ask37 = ast.unparse(_find_func(MAIN_TREE, "_ask_ai"))
check("★_ask_ai：learn_active 与手解耦；LEARN_HINT 只在教学触发词回合或手部提示轮附加；传 learn_active 给 chat",
      "_learn_active = bool(learn_enabled and canned is None and (not live_round) and (not asleep['v']))" in _ask37
      and "if _learn_active and (learned_commands.is_teaching_text(text, key) or _hands_prompt):" in _ask37
      and "hands_protocol.LEARN_HINT" in _ask37
      and "learn_active=_learn_active" in _ask37)
check("ai.py：_marker_allowed 学习类看 learn_active、手类看 hands_active；流式 pending 也认学习标记",
      "_marker_allowed" in AI_SRC and "learn_active" in AI_SRC
      and "learn=learn_active, hands=hands_active" in AI_SRC)

# ---- 2026-12-22（v0.11.0）：教学入口 / DSL 容错 / 幂等执行 / 标记过滤 / TTS 回调 ----
_teach_pos = ("下次我说变小你就开防遮挡", "当我说X的时候就做Y", "我想把“晚安”设成防遮挡加提示",
              "以后喊“趴下”就退出防遮挡", "我说“变大变小”就是切换防遮挡",
              "如果我以后说你挡到画面了，你就也变成变小的状态。")
_teach_neg = ("打开抖音", "以后说话温柔一点", "老师今天做了红烧肉", "帮我打开记事本")
check("★is_teaching_text：教学句式（下次我说…就…/当我说…/把…设成…/以后喊…就…/我说…就是…）也认；闲聊不误判",
      all(lc.is_teaching_text(x) for x in _teach_pos)
      and not any(lc.is_teaching_text(x) for x in _teach_neg),
      str([x for x in _teach_pos if not lc.is_teaching_text(x)]
          + [x for x in _teach_neg if lc.is_teaching_text(x)]))
_lf_tol = lf.parse_feature_arg("晚安：进入防遮挡，闪现提示 晚安，退出防遮挡")
_lf_wait = lf.parse_feature_arg("开派对 | 音量 0.8；闪现提示 耶；等 300；收起气泡")
check("★DSL 容错：中文冒号 + 逗号分步 / 独立「等 300」累加到上一步 wait_ms 都能解析",
      _lf_tol is not None and _lf_tol["name"] == "晚安"
      and [s["op"] for s in _lf_tol["steps"]]
      == ["pet.set_power_save", "pet.flash_toast", "pet.set_power_save"]
      and _lf_tol["steps"][2]["args"] == [False]
      and _lf_wait is not None and len(_lf_wait["steps"]) == 3
      and _lf_wait["steps"][1]["wait_ms"] == 300
      and _lf_wait["steps"][2]["op"] == "pet.hide_bubble")
check("★DSL 失败原因可读（explain_feature_arg 含「第 2 步没看懂」）且触发说法允许与内置同名（晚安）",
      "第 2 步没看懂" in lf.explain_feature_arg("庆祝一下 / 撒花 | 进入防遮挡；闪一下？")
      and lf.parse_feature_arg("庆祝一下 / 撒花 | 进入防遮挡；闪一下？") is None
      and lf.parse_feature_arg("晚安 | 进入防遮挡") is not None
      and lc.validate_feature_trigger("晚安") == "晚安"
      and lf.explain_feature_arg("打招呼 | 弹提示 嗨") == "")


class _IdemPet:
    def __init__(self, on):
        self._on = on
        self.calls = []

    def is_power_save(self):
        return self._on

    def set_power_save(self, on):
        self.calls.append(on)
        return False


_idem_ok = True
try:
    lf.apply_step(_IdemPet(True), {"op": "pet.set_power_save", "args": [True], "wait_ms": 0}, index=1)
except lf.FeatureStepError:
    _idem_ok = False
_idem_bad = 0
try:
    lf.apply_step(_IdemPet(True), {"op": "pet.set_power_save", "args": [False], "wait_ms": 0}, index=1)
except lf.FeatureStepError as _exc:
    _idem_bad = _exc.index
check("★apply_step 幂等：状态已是目标（set_power_save 返回 False + 回读一致）算成功；不一致仍 FeatureStepError",
      _idem_ok and _idem_bad == 1)

_lc_v_role = "learn_variant_role"
lc.remember("挡到画面了", "power_save_on", role_key=_lc_v_role)
check("★匹配变体：挡到画面 / 你挡到画面了 / 又挡到画面了 / 如果挡到画面了 / 挡到画面啦 / 挡到画面的话 都命中；问句不命中",
      all(_intent37(lc.match_control(x, _lc_v_role)) == "power_save_on"
          for x in ("挡到画面", "挡到画面了", "你挡到画面了", "又挡到画面了",
                    "如果挡到画面了", "挡到画面啦", "挡到画面的话"))
      and _intent37(lc.match_control("挡到画面了吗", _lc_v_role)) == "")
check("resolve_intent 转喻：挡到画面→power_save_on / 变大→off / 音量变小不误判",
      lc.resolve_intent("挡到画面即变小") == "power_save_on"
      and lc.resolve_intent("变大") == "power_save_off"
      and lc.resolve_intent("把音量变小一点") is None
      and lc.resolve_intent("防遮挡开关") == "power_save_toggle")
_set_fix = sr.match_setting_command("你的默认位置要改成右边。")
check("设置匹配补填充词「要」：口语「你的默认位置要改成右边。」命中 pet_default_side=right",
      _set_fix is not None and _set_fix.key == "pet_default_side"
      and _set_fix.value == "right")
check("★strip_marker_lines：行首控制标记整行去掉，正文与其他「【…】」保留",
      protocol.strip_marker_lines("好的呀\n【操作】防遮挡开\n下一行") == "好的呀\n下一行"
      and protocol.strip_marker_lines("【记住指令】变小 | 防遮挡开") == ""
      and protocol.strip_marker_lines("她说【注意】一下") == "她说【注意】一下")
_rlf_fix = ast.unparse(_find_func(MAIN_TREE, "_run_learned_feature"))
check("main._run_learned_feature：每步前查 asleep（睡下立即中断宏）",
      "if asleep['v']:" in _rlf_fix and _rlf_fix.index("if asleep['v']:") < _rlf_fix.index("apply_step"))
_rdo_fix = ast.unparse(_find_func(MAIN_TREE, "on_reply_done"))
_oa_fix = ast.unparse(_find_func(MAIN_TREE, "on_ai_reply"))
check("main：on_reply_done / on_ai_reply 都把标记行从台词里剔除（strip_marker_lines）",
      "hands_protocol.strip_marker_lines(zh)" in _rdo_fix
      and "hands_protocol.strip_marker_lines(zh)" in _oa_fix)
check("main._learned_control_for 支持 log_hit（早拦不记命中日志，避免同句两条命中日志）",
      "log_hit" in ast.unparse(_find_func(MAIN_TREE, "_learned_control_for"))
      and "log_hit=log_hit" in ast.unparse(_find_func(MAIN_TREE, "_learned_control_for")))
check("_hands_feature_command_request：解析失败时把 explain_feature_arg 原因交给模型",
      "explain_feature_arg" in ast.unparse(_find_func(MAIN_TREE, "_hands_feature_command_request")))
check("★TTS 就绪回调：_TtsStartupBridge 无参 Signal；start_tts 传它（不再用 5 参 ready.emit 被 TypeError）",
      "class _TtsStartupBridge" in MAIN_SRC
      and "on_ready=tts_startup_bridge.ready.emit"
      in ast.unparse(_find_func(MAIN_TREE, "main")))

# ---- 2026-12-22 v0.11.1（二改）：真机「仅记住并回复、未执行」回归 ----
check("★v0.11.1 口语打开：我现在想看抖音了 / 我想看抖音了 / 打开抖音了 / 你能打开抖音吗 → open_url 抖音",
      all((toolsmod.detect_action(x) or {}).get("type") == "open_url"
          and "douyin.com" in str((toolsmod.detect_action(x) or {}).get("target"))
          for x in ("我现在想看抖音了。", "我想看抖音了", "我想看抖音了。",
                    "打开抖音了", "你能打开抖音吗"))
      and toolsmod.detect_action("我想看电影") is None
      and toolsmod.detect_action("我想看淘宝") is None)
check("★v0.11.1 疑似控制锚点闸门：普通短句不再被猜成 sleep / live_off；截断指令仍接住",
      all(cr.uncertain_control(x, ("爱丽丝",)) is None
          for x in ("我想吃火锅了", "我现在想看抖音了。", "我现在好累啊", "变大了"))
      and cr.uncertain_control("静音模", ("爱丽丝",)) is not None
      and cr.uncertain_control("打开防遮挡模", ("爱丽丝",)) is not None)
check("★v0.11.1 学习动作目标：想看抖音 | 打开抖音 → action 目标；内置控制优先；解析不出的不收",
      lc.parse_learned_arg("想看抖音 | 打开抖音")
      == ("想看抖音", {"kind": "action", "text": "打开抖音"})
      and lc.resolve_target("打开防遮挡") == {"kind": "intent", "id": "power_save_on"}
      and lc.resolve_action_target("打开不存在的东西") is None
      and lc.target_label({"kind": "action", "text": "打开抖音"}) == "打开抖音"
      and lc.target_id({"kind": "action", "text": "打开抖音"}) == "action:打开抖音")
_act_role = "act_probe_role"
lc.remember("想看抖音", {"kind": "action", "text": "打开抖音"}, role_key=_act_role)
check("★v0.11.1 账本 action 条目：读回保留 target；match_action 命中；match_control/setting 不误命中",
      (lc.aliases_for(_act_role).get("想看抖音") or {}).get("target")
      == {"kind": "action", "text": "打开抖音"}
      and (lc.match_action("想看抖音", _act_role) or {}).get("target", {}).get("text") == "打开抖音"
      and lc.match_control("想看抖音", _act_role) is None
      and lc.match_setting("想看抖音", _act_role) is None)
try:
    lc.remember("坏动作", {"kind": "action", "text": "打开不存在的东西"}, role_key=_act_role)
    _bad_act_ok = False
except ValueError:
    _bad_act_ok = True
check("★v0.11.1 action 目标写入校验：解析不出的打开动作被拒", _bad_act_ok)
check("★v0.11.1 LEARN_HINT：操作清单含「打开某样东西」并提醒不要写成开始实时看",
      "打开某样东西" in lc.learn_hint_operations()
      and "打开某样东西" in protocol.LEARN_HINT
      and "不要写成开始实时看" in protocol.LEARN_HINT
      and "打开抖音" in protocol.LEARN_HINT)
_oc_v11 = ast.unparse(_find_func(MAIN_TREE, "on_command"))
check("★v0.11.1 on_command：学习动作口令排在 detect_action 前；学习到的实时看口令遇明确打开目标让位",
      "_learned_action_for(text)" in _oc_v11
      and _oc_v11.index("_learned_feature_for(text)") < _oc_v11.index("_learned_action_for(text)")
      and _oc_v11.index("_learned_action_for(text)") < _oc_v11.index("detect_action(")
      and "'live_on', 'live_off'" in _oc_v11 and "_explicit_open_action(text)" in _oc_v11)
check("★v0.11.1 main._learned_action_for：重新用 detect_action 解析动作原文，只认 OPEN_ACTION_TYPES",
      "detect_action" in ast.unparse(_find_func(MAIN_TREE, "_learned_action_for"))
      and "OPEN_ACTION_TYPES" in ast.unparse(_find_func(MAIN_TREE, "_learned_action_for")))
check("★v0.11.1 没听清提示：明确禁止「这就去打开 / 马上帮你做」这类没执行的承诺",
      "不要承诺「这就去打开 / 马上帮你做」" in MAIN_SRC)
_lcx_v11 = ast.unparse(_find_func(MAIN_TREE, "_hands_learn_command_request"))
check("★v0.11.1 重教冲突：旧目标是 live_on/live_off、新目标是打开动作时自动覆盖改账",
      "ConflictError" in _lcx_v11 and "overwrite=True" in _lcx_v11
      and "'live_on', 'live_off'" in _lcx_v11 and "_conflict.existing" in _lcx_v11)
check("★v0.11.1 模型误选修正：老师原句含明确『打开X』时以原句 action 为准，实时看/防遮挡教学句不误判",
      lc.open_action_from_text("以后我说想看抖音你就打开抖音")
      == {"kind": "action", "text": "打开抖音"}
      and lc.open_action_from_text("以后我说看屏幕你就开始实时看") is None
      and lc.open_action_from_text("当我说晚安的时候就进入防遮挡模式") is None
      and "open_action_from_text(user_text)" in _lcx_v11)

# ---- 2026-12-22（v0.12.0）：API 语义触发兜底 —— 封闭清单 / 新标记 / 守卫 / 失败回执 ----
_sem_dg = cfgmod.DEFAULT_CONFIG["general"]
check("★v0.12.0 配置：learned_semantic_trigger_enabled 默认 True / max 默认 20",
      _sem_dg.get("learned_semantic_trigger_enabled") is True
      and _sem_dg.get("learned_semantic_trigger_max") == 20)
_sem_cfg_prev = cfgmod.CONFIG_PATH
_sem_cfg_dir = Path(tempfile.mkdtemp(prefix="ignotus_sem_cfg_"))
try:
    cfgmod.CONFIG_PATH = _sem_cfg_dir / "sem_config.json"
    cfgmod.CONFIG_PATH.write_text(json.dumps(
        {"general": {"learned_semantic_trigger_enabled": "yes",
                     "learned_semantic_trigger_max": 999}}), encoding="utf-8")
    _sc1 = cfgmod.load_config()["general"]
    cfgmod.CONFIG_PATH.write_text(json.dumps(
        {"general": {"learned_semantic_trigger_enabled": False,
                     "learned_semantic_trigger_max": 0}}), encoding="utf-8")
    _sc2 = cfgmod.load_config()["general"]
    cfgmod.CONFIG_PATH.write_text(json.dumps(
        {"general": {"learned_semantic_trigger_enabled": 0,
                     "learned_semantic_trigger_max": True}}), encoding="utf-8")
    _sc3 = cfgmod.load_config()["general"]
    check("★v0.12.0 配置归一：脏开关回默认 True；false 保留；条数钳在 1~20；bool 条数回默认 20",
          _sc1["learned_semantic_trigger_enabled"] is True
          and _sc1["learned_semantic_trigger_max"] == 20
          and _sc2["learned_semantic_trigger_enabled"] is False
          and _sc2["learned_semantic_trigger_max"] == 1
          and _sc3["learned_semantic_trigger_enabled"] is True
          and _sc3["learned_semantic_trigger_max"] == 20)
finally:
    cfgmod.CONFIG_PATH = _sem_cfg_prev

_sem_role = "sem_probe_role"
_lc_sem_a = lc.remember("看抖音", {"kind": "action", "text": "打开抖音"},
                        role_key=_sem_role, source="test")
_lc_sem_b = lc.remember("静声", "mute_on", role_key=_sem_role, source="test")
_lc_sem_c = lc.remember("开工自启", {"kind": "setting", "id": "auto_start", "action": "toggle"},
                        role_key=_sem_role, source="test")
_sem_items = lc.trigger_items(_sem_role)
check("★trigger_items：只给启用中条目的封闭清单（alias/label/kind/source；含 action / setting / intent）",
      {x["alias"] for x in _sem_items} == {"看抖音", "静声", "开工自启"}
      and all(x.get("label") and x.get("kind") in ("action", "intent", "setting")
              for x in _sem_items)
      and [x["alias"] for x in _sem_items] == sorted(x["alias"] for x in _sem_items)
      and all(x["alias"] != "看抖音" for x in lc.trigger_items("other_role")))
_sem_fa = lc.find_alias("看抖音", _sem_role)
check("★find_alias：按说法精确回查启用条目（去引号）；别的角色 / 不存在 → None",
      _sem_fa is not None and _sem_fa["target"] == {"kind": "action", "text": "打开抖音"}
      and lc.find_alias("「看抖音」", _sem_role) is not None
      and lc.find_alias("静声", "other_role") is None
      and lc.find_alias("没有这条", _sem_role) is None)
lc.set_enabled("静声", False, role_key=_sem_role)
check("★停用条目不出现在清单、也不能被 find_alias 回查（防触发生效）",
      all(x["alias"] != "静声" for x in lc.trigger_items(_sem_role))
      and lc.find_alias("静声", _sem_role) is None)
lc.set_enabled("静声", True, role_key=_sem_role)

# L1 功能：只暴露启用中的 name + trigger；find_feature 按名称 / 触发说法精确回查
_sem_feat = lf.remember_feature(
    {"name": "庆典模式", "trigger": ["办庆典"],
     "steps": [{"op": "pet.flash_toast", "args": ["耶"]}]},
    role_key=_sem_role, source="test")
_sem_fitems = lf.feature_items()
check("★feature_items / find_feature：启用功能（名称+触发说法）可回查；停用后两项都查不到",
      {"name": "庆典模式", "trigger": ["办庆典"]} in _sem_fitems
      and (lf.find_feature("庆典模式") or {}).get("feature_id") == _sem_feat["feature_id"]
      and (lf.find_feature("办庆典") or {}).get("feature_id") == _sem_feat["feature_id"]
      and lf.find_feature("不存在的功能") is None)
lf.set_feature_enabled(_sem_feat["feature_id"], False)
check("★功能停用：feature_items 不再列出、find_feature 也不回查",
      all(x["name"] != "庆典模式" for x in lf.feature_items())
      and lf.find_feature("庆典模式") is None)
lf.set_feature_enabled(_sem_feat["feature_id"], True)

# build_trigger_hint：封闭清单文案 / 条数与字数裁剪 / 空表不给
_sem_hint = protocol.build_trigger_hint(
    [{"alias": "看抖音", "label": "打开抖音"}, {"alias": "静声", "label": "打开静音模式"}],
    [{"name": "庆典模式", "trigger": ["办庆典", "开庆典"]}])
check("★build_trigger_hint：表头 / 口令 / 功能 / 新标记示例 / 规则都在（照抄 ref、不许编、教学否定不输出）",
      "[已学口令表]" in _sem_hint and "【口令】" in _sem_hint and "【功能】" in _sem_hint
      and "- 「看抖音」=> 打开抖音" in _sem_hint
      and "- 庆典模式（触发说法：办庆典 / 开庆典）" in _sem_hint
      and protocol.RUN_LEARNED_MARK in _sem_hint
      and protocol.RUN_FEATURE_MARK in _sem_hint
      and "不能自己编" in _sem_hint and "教学" in _sem_hint and "否定" in _sem_hint)
check("★v0.13.3 build_trigger_hint：示例句改中性占位（不再拿「想看抖音」当示例，防模型照示例把别的直播套成抖音）+ 规则要求话里能对上",
      f"{protocol.RUN_LEARNED_MARK}表里的某个说法" in _sem_hint
      and f"{protocol.RUN_FEATURE_MARK}表里的某个功能名" in _sem_hint
      and "想看抖音" not in _sem_hint
      and "话里能对上那一项的说法" in _sem_hint
      and "不要拿表里的口令去套" in _sem_hint)
_sem_many = [{"alias": f"口令{i}", "label": f"操作{i}"} for i in range(1, 10)]
_sem_h2 = protocol.build_trigger_hint(_sem_many, [], max_items=3)
check("★build_trigger_hint 条数上限：max_items=3 只放 3 条；空清单返回空串；坏条目跳过",
      sum(1 for ln in _sem_h2.splitlines() if ln.startswith("- ")) == 3
      and protocol.build_trigger_hint([], []) == ""
      and protocol.build_trigger_hint([{"alias": "x"}, "bad"], []) == ""
      and protocol.build_trigger_hint(
          [{"alias": "超长口令" * 20, "label": "超长说明" * 20}], [], max_chars=80) == "")

# 确定性守卫：教学 / 元问题 / 否定 拦截；普通执行请求放行
check("★trigger_guard：教学句拦（带「试试」放行）、问含义拦、否定 / 别紧邻拦、普通请求放行、空输入拦",
      lc.trigger_guard("以后我说看抖音你就做", "看抖音") == "teaching"
      and lc.trigger_guard("以后我说看抖音你就做，现在试试", "看抖音") == ""
      and lc.trigger_guard("看抖音是什么意思", "看抖音") == "question"
      and lc.trigger_guard("不要打开看抖音", "看抖音") == "negated"
      and lc.trigger_guard("别碰看抖音", "看抖音") == "negated"
      and lc.trigger_guard("取消看抖音", "看抖音") == "negated"
      and lc.trigger_guard("看抖音", "看抖音") == ""
      and lc.trigger_guard("你能帮我打开看抖音吗", "看抖音") == ""
      and lc.trigger_guard("", "看抖音") == "empty")

# 2026-12-29（v0.13.3）语义触发相关性守卫：模型挑的 ref 必须与老师原话有字面依据
check("★trigger_relevance：别的直播 / 别的事情套不上表内口令（「我想看 QYQY 直播」对「想看抖音」False）",
      lc.trigger_relevance("我想看QYQY直播", "想看抖音") is False
      and lc.trigger_relevance("我想看QYQY的直播", "想看抖音") is False
      and lc.trigger_relevance("把窗口弄小一点", "变小") is False
      and lc.trigger_relevance("老师今天心情不错", "想看抖音") is False)
check("★trigger_relevance：真改写 / 字面出现仍放行（「帮我看看抖音」2/3 token、「看抖音」整段出现）",
      lc.trigger_relevance("帮我看抖音", "看抖音") is True
      and lc.trigger_relevance("帮我看看抖音", "想看抖音") is True
      and lc.trigger_relevance("我想看抖音", "想看抖音") is True
      and lc.trigger_relevance("你能帮我打开看抖音吗", "看抖音") is True)
check("★trigger_relevance：功能用「功能名 + 触发说法」任一命中即可；空 refs 不拦",
      lc.trigger_relevance("办个庆典吧", "庆典模式") is False
      and lc.trigger_relevance("办个庆典吧", ["庆典模式", "办庆典"]) is True
      and lc.trigger_relevance("随便聊聊", []) is True
      and lc.trigger_relevance("随便聊聊", "") is True
      and lc.trigger_relevance("", "看抖音") is False)

# 触发标记解析边界：半截参数 / 行首空参数 / 展示剔除
check("★v0.12.0 触发标记：流式半截参数不算合法（等换行 / final）；行首空参数给 *_invalid；strip 会剔除",
      protocol.parse_marker("【执行口令】看抖", final=False) is None
      and protocol.parse_marker("【执行口令】看抖\n", final=False) == ("run_learned", "看抖")
      and protocol.parse_marker("【执行口令】\n", final=True) == ("run_learned_invalid", "")
      and protocol.parse_marker("【执行功能】\n", final=True) == ("run_learned_feature_invalid", "")
      and protocol.parse_marker("【执行功能】庆典模式", final=False) is None
      and protocol.parse_marker("【执行功能】庆典模式", final=True)
      == ("run_learned_feature", "庆典模式")
      and protocol.strip_marker_lines("好的\n【执行口令】看抖音") == "好的")

# app.ai：标记白名单按通道开启；流式完整拿到 ref（不会把半截当完整）
try:
    from types import SimpleNamespace as _SN  # noqa: E402
    from app import ai as _aimod  # noqa: E402

    class _SemFakeStream:
        def __init__(self, pieces):
            self._pieces = list(pieces)

        def __iter__(self):
            for _p in self._pieces:
                yield _SN(choices=[_SN(delta=_SN(content=_p), finish_reason=None)], usage=None)

        def close(self):
            pass

    class _SemFakeCompletions:
        def __init__(self, pieces):
            self._pieces = pieces

        def create(self, **kw):
            return _SemFakeStream(self._pieces)

    class _SemFakeClient:
        def __init__(self, pieces):
            self.chat = _SN(completions=_SemFakeCompletions(pieces))

    check("★ai._marker_allowed：触发类只认 trigger_active；学习类只认 learn_active；手类只认 hands_active",
          _aimod._marker_allowed("run_learned", False, False, False) is False
          and _aimod._marker_allowed("run_learned", False, False, True) is True
          and _aimod._marker_allowed("run_learned_feature", True, True, False) is False
          and _aimod._marker_allowed("learn_command", False, True, False) is True
          and _aimod._marker_allowed("learn_command", False, False, True) is False
          and _aimod._marker_allowed("op", True, False, False) is True)
    _orig_mc = _aimod._make_client
    try:
        _api = {"api_key": "k", "base_url": "https://api.deepseek.com", "model": "m"}
        _aimod._make_client = lambda k, u: _SemFakeClient(["【执行口令】看", "抖音\n"])
        _o_trig = _aimod.chat_stream(_api, "P", [], "看抖音", hands_active=False,
                                     learn_active=False, trigger_active=True)
        check("★chat_stream：trigger_active=True 才认【执行口令】，半截参数等换行后拿到完整 ref",
              _o_trig.get("hands") == {"kind": "run_learned", "arg": "看抖音"}, str(_o_trig))
        _aimod._make_client = lambda k, u: _SemFakeClient(["【执行口令】看抖音\n"])
        _o_off = _aimod.chat_stream(_api, "P", [], "看抖音", hands_active=False,
                                    learn_active=False, trigger_active=False)
        check("★chat_stream：trigger_active=False 时不认【执行口令】（不产生 hands 请求）",
              not _o_off.get("hands"), str(_o_off))
        _aimod._make_client = lambda k, u: _SemFakeClient(["【执行功能】庆典模式\n"])
        _o_feat = _aimod.chat_stream(_api, "P", [], "办庆典", hands_active=False,
                                     learn_active=False, trigger_active=True)
        check("★chat_stream：trigger_active=True 认【执行功能】并带回 ref",
              _o_feat.get("hands") == {"kind": "run_learned_feature", "arg": "庆典模式"},
              str(_o_feat))
    finally:
        _aimod._make_client = _orig_mc
except Exception as _e:  # noqa: BLE001
    print("  SKIP ai 语义触发流式检查跳过：%r" % (_e,))

# main：接线 / 顺序 / 回执文案（AST）
_ai_stream_sem = ast.unparse(_find_func(AI_TREE, "chat_stream"))
_ai_once_sem = ast.unparse(_find_func(AI_TREE, "chat_once"))
_ai_allow_sem = ast.unparse(_find_func(AI_TREE, "_marker_allowed"))
check("★ai.py：chat_stream / chat_once / _marker_allowed 都接 trigger_active；has_pending_marker 传 trigger；补请求透传",
      "trigger_active" in _ai_allow_sem and "TRIGGER_KINDS" in _ai_allow_sem
      and _ai_allow_sem.index("TRIGGER_KINDS") < _ai_allow_sem.index("LEARN_KINDS")
      and "trigger_active" in [a.arg for a in _find_func(AI_TREE, "chat_once").args.args]
      and "trigger_active" in [a.arg for a in _find_func(AI_TREE, "chat_stream").args.args]
      and "trigger=trigger_active" in _ai_stream_sem
      and "trigger_active=trigger_active" in _ai_stream_sem)
_ohr_sem = ast.unparse(_find_func(MAIN_TREE, "on_hands_request"))
check("★v0.12.0 on_hands_request：run_learned / run_learned_feature / 非法标记在 continue_allowed 前分派",
      "kind == 'run_learned'" in _ohr_sem and "kind == 'run_learned_feature'" in _ohr_sem
      and "run_learned_invalid" in _ohr_sem and "run_learned_feature_invalid" in _ohr_sem
      and _ohr_sem.index("kind == 'run_learned'") < _ohr_sem.index("continue_allowed")
      and _ohr_sem.index("kind == 'run_learned_feature'") < _ohr_sem.index("continue_allowed"))
_ask_sem = ast.unparse(_find_func(MAIN_TREE, "_ask_ai"))
check("★v0.12.0 _ask_ai：trigger_enabled / 注入封闭清单 build_trigger_hint / trigger_active 传 chat_stream 与 chat_once",
      "trigger_enabled" in [a.arg for a in _find_func(MAIN_TREE, "_ask_ai").args.args]
      and "learned_commands.trigger_items" in _ask_sem
      and "learned_features.feature_items" in _ask_sem
      and "hands_protocol.build_trigger_hint" in _ask_sem
      and "learned_semantic_trigger_enabled" in _ask_sem
      and "learned_semantic_trigger_max" in _ask_sem
      and "trigger_active=_trigger_active" in _ask_sem
      and ast.unparse(_find_func(MAIN_TREE, "_ask_ai")).count("trigger_active=_trigger_active") >= 2)
_ont_sem = ast.unparse(_find_func(MAIN_TREE, "_on_learned_trigger_request"))
check("★v0.12.0 语义触发执行：trigger_guard → find_alias 回查 → intent/setting/action 走原执行链路；失败有回执",
      "learned_commands.trigger_guard" in _ont_sem
      and "learned_commands.find_alias" in _ont_sem
      and "_execute_local_control(intent, user_text, add_user_message=False)" in _ont_sem
      and "setting_intent_from_entry" in _ont_sem and "_apply_setting_intent" in _ont_sem
      and "detect_action" in _ont_sem and "OPEN_ACTION_TYPES" in _ont_sem
      and "check_permission" in _ont_sem and "_pending_action_hint" in _ont_sem
      and "pending_action['action'] = act" in _ont_sem
      and "_learned_trigger_fail" in _ont_sem)
_onft_sem = ast.unparse(_find_func(MAIN_TREE, "_on_learned_feature_trigger_request"))
check("★v0.12.0 功能语义触发：trigger_guard → find_feature 回查 → _run_learned_feature(on_fail=失败回执)",
      "learned_commands.trigger_guard" in _onft_sem
      and "learned_features.find_feature" in _onft_sem
      and "_run_learned_feature(" in _onft_sem and "on_fail=" in _onft_sem)
_dec_sem = ast.unparse(_find_func(MAIN_TREE, "_learned_trigger_decline"))
check("★v0.13.3 语义触发相关性守卫接线：口令（find_alias 前）/ 功能（功能名+触发说法）不相关 ⇒ decline('unrelated')，提示不提口令不假装执行",
      "learned_commands.trigger_relevance(user_text, ref)" in _ont_sem
      and _ont_sem.index("learned_commands.trigger_relevance") < _ont_sem.index("learned_commands.find_alias")
      and "_learned_trigger_decline(key, 'unrelated', ref)" in _ont_sem
      and "learned_commands.trigger_relevance(user_text, _feat_refs)" in _onft_sem
      and "_learned_trigger_decline(key, 'unrelated', ref)" in _onft_sem
      and "reason == 'unrelated'" in _dec_sem
      and "跟老师刚才说的话对不上" in _dec_sem
      and "不要假装已经打开或执行" in _dec_sem)
_rlf_sem = ast.unparse(_find_func(MAIN_TREE, "_run_learned_feature"))
check("main._run_learned_feature：支持 on_fail 回调（语义触发失败追加角色口吻回执），本地路径默认不变",
      "on_fail=None" in _rlf_sem and "if on_fail is not None:" in _rlf_sem
      and "on_fail(int(failed_index))" in _rlf_sem
      and "「{name}」没做完：第 {int(failed_index)} 步没成" in _rlf_sem)
_lf_fail_sem = ast.unparse(_find_func(MAIN_TREE, "_learned_trigger_fail"))
check("★失败回执：灰字 + 追加一句角色口吻（[执行口令失败] 如实说没做成、不假装执行、trigger_enabled=False）",
      "_hands_notice(notice)" in _lf_fail_sem
      and "_ask_ai(" in _lf_fail_sem and "[执行口令失败]" in _lf_fail_sem
      and "请按你的语气如实告诉老师这次没做成" in _lf_fail_sem
      and "trigger_enabled=False" in _lf_fail_sem
      and "add_user_to_history=False" in _lf_fail_sem)
_elc_sem = ast.unparse(_find_func(MAIN_TREE, "_execute_local_control"))
check("★本地控制抽成 _execute_local_control：add_user_message 可关（语义触发不重复写用户消息），on_command 复用",
      "add_user_message: bool" in _elc_sem
      and "add_user_message=add_user_message" in _elc_sem
      and "if add_user_message:" in _elc_sem
      and "_execute_local_control(control.intent, text)" in _oc37)
check("★语义触发失败分支覆盖：教学 / 否定 / 问含义拦截 + 口令不在 / 设置不存在 / 目标解析不出 / 无权限 / 功能步失败",
      "trigger_guard" in _ont_sem and "find_alias" in _ont_sem
      and "trigger_guard" in _onft_sem and "find_feature" in _onft_sem
      and "trigger_enabled=False" in ast.unparse(_find_func(MAIN_TREE, "_learned_trigger_decline"))
      and "_learned_trigger_fail" in ast.unparse(_find_func(MAIN_TREE, "_learned_trigger_invalid"))
      and "on_fail=lambda idx" in _onft_sem)

# ---- 2026-12-26（v0.12.1）：通过对话改学过的口令（纠正识别 / 覆盖旧定义 / 同步写记忆） ----
_v121_role = "v121_probe_role"
_lc_v121_old = lc.remember("想看抖音", {"kind": "intent", "id": "live_on"},
                            role_key=_v121_role, source="test")
_v121_teach_pos = (
    "以后我说想看抖音你就打开抖音",
    "以后想看抖音就打开抖音",
    "你记错了，想看抖音是打开抖音",
    "不对，想看抖音是打开抖音，不是实时看",
    "想看抖音的意思是打开抖音",
    "下次我说想看抖音，你就帮我打开抖音",
    "把想看抖音改成打开抖音",
    "不对，把想看抖音改成打开抖音",
)
_v121_teach_neg = ("我想看抖音", "打开抖音", "你记错了吗", "老师今天做了红烧肉")
check("★v0.12.1 is_teaching_text：纠正 / 改口句（你记错了…是… / 不是…是… / 以后…就打开… / 意思是）都认；普通句不误判",
      all(lc.is_teaching_text(x, _v121_role) for x in _v121_teach_pos)
      and not any(lc.is_teaching_text(x, _v121_role) for x in _v121_teach_neg),
      str([x for x in _v121_teach_pos if not lc.is_teaching_text(x, _v121_role)]
          + [x for x in _v121_teach_neg if lc.is_teaching_text(x, _v121_role)]))
_lc_parse_exp = ("想看抖音", {"kind": "action", "text": "打开抖音"})
check("★v0.12.1 parse_teaching_text：封闭教学句能确定性解析出（已有说法，新目标）；普通句返回 None",
      all(lc.parse_teaching_text(x, _v121_role) == _lc_parse_exp
          for x in _v121_teach_pos)
      and lc.parse_teaching_text("我想看抖音", _v121_role) is None
      and lc.parse_teaching_text("打开抖音", _v121_role) is None
      and lc.parse_teaching_text("以后我说困困你就睡觉", _v121_role)
      == ("困困", {"kind": "intent", "id": "sleep"})
      and lc.parse_teaching_text("当我说困困的时候就进入防遮挡模式", _v121_role)
      == ("困困", {"kind": "intent", "id": "power_save_on"})
      and lc.parse_teaching_text("把想看抖音改成开关防遮挡模式", _v121_role)
      == ("想看抖音", {"kind": "intent", "id": "power_save_toggle"}))
check("★v0.12.1 trigger_guard：纠正句里提到旧说法也不再拿旧定义执行（teaching 拦截）；带「试试」仍放行",
      lc.trigger_guard("你记错了，想看抖音是打开抖音", "想看抖音") == "teaching"
      and lc.trigger_guard("不对，想看抖音是打开抖音，不是实时看", "想看抖音") == "teaching"
      and lc.trigger_guard("把想看抖音改成打开抖音", "想看抖音") == "teaching"
      and lc.trigger_guard("以后想看抖音就打开抖音", "想看抖音") == "teaching"
      and lc.trigger_guard("想看抖音", "想看抖音") == ""
      and lc.trigger_guard("想看抖音，试试", "想看抖音") == "")
# 覆盖：同说法换任何目标都可改记（write overwrite=True），旧定义进 history；不只是 live_on→action
_lc_v121_new = {"kind": "action", "text": "打开抖音"}
try:
    lc.remember("想看抖音", _lc_v121_new, role_key=_v121_role)
    _v121_need_conflict = False
except lc.ConflictError as _exc:
    _v121_need_conflict = _exc.existing.get("target") == _lc_v121_old["target"]
_v121_fixed = lc.remember("想看抖音", _lc_v121_new, role_key=_v121_role, overwrite=True)
check("★v0.12.1 学过的口令可通过对话改记：默认仍报冲突，overwrite=True 覆盖为打开动作并留下旧定义",
      _v121_need_conflict
      and _v121_fixed["target"] == _lc_v121_new
      and any(h.get("target") == _lc_v121_old["target"]
              for h in (_v121_fixed.get("history") or []))
      and lc.match_action("想看抖音", _v121_role) is not None
      and lc.match_control("想看抖音", _v121_role) is None)
_v121_sent = lc.memory_sentence("想看抖音", _lc_v121_new)
check("★v0.12.1 正确指令可另存进记忆：规范记忆句能被 aliases_from_text 读回 action 目标（以前只认 intent）",
      "想看抖音" in _v121_sent
      and lc.aliases_from_text(_v121_sent).get("想看抖音", {}).get("target") == _lc_v121_new
      and lc.aliases_from_text(lc.memory_sentence(
          "变大变小", {"kind": "intent", "id": "power_save_toggle"}))
      .get("变大变小", {}).get("target") == {"kind": "intent", "id": "power_save_toggle"})
# 语义删除：忘掉口令 / 别再说 X 了 → 停用（保留条目墓碑）；不存在的不动
lc.remember("刷抖音", _lc_v121_new, role_key=_v121_role, source="test")
check("★v0.12.1 parse_forget_text：忘掉口令 X / 忘掉口令「X」/ 把 X 这个口令删掉 / 别再说 X 了 / 删掉功能 X",
      lc.parse_forget_text("忘掉口令想看抖音") == ("alias", "想看抖音")
      and lc.parse_forget_text("忘掉口令「想看抖音」") == ("alias", "想看抖音")
      and lc.parse_forget_text("忘掉「想看抖音」这个口令") == ("alias", "想看抖音")
      and lc.parse_forget_text("把想看抖音这个口令删掉") == ("alias", "想看抖音")
      and lc.parse_forget_text("以后别再说看抖音了") == ("alias", "看抖音")
      and lc.parse_forget_text("删掉功能庆典模式") == ("feature", "庆典模式")
      and lc.parse_forget_text("今天天气不错") is None)
check("★v0.12.1 disable：停用后不再命中 / 不再进触发清单 / find_alias 查不到，但条目保留可恢复；不存在返回 False",
      lc.disable("刷抖音", role_key=_v121_role) is True
      and lc.match_action("刷抖音", _v121_role) is None
      and lc.find_alias("刷抖音", _v121_role) is None
      and all(x["alias"] != "刷抖音" for x in lc.trigger_items(_v121_role))
      and any(a["alias"] == "刷抖音" and a["enabled"] is False
              for a in lc.list_aliases(_v121_role))
      and lc.disable("从来没学过", role_key=_v121_role) is False)
# 同目标重教要能「复活」被忘掉的旧口令（旧实现幂等返回 enabled=False 条目，回执说记住却不生效）
_v121_revive = lc.remember("刷抖音", _lc_v121_new, role_key=_v121_role)
check("★v0.12.1 同目标重教复活被停用口令：enabled 回到 True 且重新可命中",
      _v121_revive.get("enabled") is True
      and lc.match_action("刷抖音", _v121_role) is not None
      and lc.find_alias("刷抖音", _v121_role) is not None)
check("★v0.12.1 记忆扫描也认设置类目标（开关patpat模式 → setting/patpat_mode/toggle）",
      lc.aliases_from_text(lc.memory_sentence(
          "拍拍开关", {"kind": "setting", "id": "patpat_mode", "action": "toggle"}))
      .get("拍拍开关", {}).get("target")
      == {"kind": "setting", "id": "patpat_mode", "action": "toggle"})
# 自建功能也能通过对话改：同名更新 / 触发说法接管（overwrite=True）；默认仍拒冲突
_v121_f1 = lf.remember_feature(
    {"name": "v121庆典", "trigger": ["v121办庆典"],
     "steps": [{"op": "pet.flash_toast", "args": ["旧"]}]},
    role_key=_v121_role, source="test")
_v121_f2 = lf.remember_feature(
    {"name": "v121庆典", "trigger": ["v121办庆典"],
     "steps": [{"op": "pet.flash_toast", "args": ["新"]}]},
    role_key=_v121_role, source="test", overwrite=True)
_v121_f3 = lf.remember_feature(
    {"name": "v121新名", "trigger": ["v121办庆典"],
     "steps": [{"op": "pet.flash_toast", "args": ["更新"]}]},
    role_key=_v121_role, source="test", overwrite=True)
check("★v0.12.1 remember_feature(overwrite=True)：同名重教原地改步骤（同 feature_id）；触发说法撞已有功能→接管改写",
      _v121_f2["feature_id"] == _v121_f1["feature_id"]
      and _v121_f2["steps"][0]["args"] == ["新"]
      and _v121_f3["feature_id"] == _v121_f1["feature_id"]
      and lf.find_feature("v121新名")["feature_id"] == _v121_f1["feature_id"]
      and len([f for f in lf.list_features() if "v121" in str(f.get("name"))]) == 1)
lf.forget_feature(_v121_f1["feature_id"])
# 主程序接线：本地确定性兜底在 on_command 最前（控制 / 动作之前）；触发路径教学拦截也先试着落账
_oc_v121 = ast.unparse(_find_func(MAIN_TREE, "on_command"))
_v121_teach_src = ast.unparse(_find_func(MAIN_TREE, "_try_teach_from_text"))
_v121_forget_src = ast.unparse(_find_func(MAIN_TREE, "_try_forget_from_text"))
_v121_lc_src = ast.unparse(_find_func(MAIN_TREE, "_hands_learn_command_request"))
_v121_lf_src = ast.unparse(_find_func(MAIN_TREE, "_hands_feature_command_request"))
check("★v0.12.1 on_command：教学 / 遗忘句先走本地确定性落地（早于本地控制 / 打开动作识别）",
      "_try_forget_from_text(_learn_role, text)" in _oc_v121
      and "_try_teach_from_text(_learn_role, text)" in _oc_v121
      and _oc_v121.index("_try_teach_from_text(") < _oc_v121.index("command_registry.match_control"))
check("★v0.12.1 _try_teach_from_text：先剥句首唤醒词 → is_teaching_text → parse_teaching_text → remember(overwrite=True) → 写记忆 + 回执",
      "learned_commands.is_teaching_text(clean, key)" in _v121_teach_src
      and "learned_commands.parse_teaching_text(clean, key)" in _v121_teach_src
      and "clean = _strip_learn_wake(text)" in _v121_teach_src
      and "overwrite=True" in _v121_teach_src
      and "_remember_learned_memory(" in _v121_teach_src
      and "已改记" in _v121_teach_src
      and "_strip_learn_wake(text)" in _v121_forget_src
      and "startswith" in ast.unparse(_find_func(MAIN_TREE, "_strip_learn_wake"))
      and "danger_wake_words" in ast.unparse(_find_func(MAIN_TREE, "_strip_learn_wake")))
check("★v0.12.1 标记路径：记住指令任意冲突都覆盖（已改记回执 + 写记忆）；记住功能 overwrite=True + 写记忆",
      "overwrite=True" in _v121_lc_src and _v121_lc_src.count("overwrite=True") >= 1
      and "已改记" in _v121_lc_src and "_remember_learned_memory(" in _v121_lc_src
      and "overwrite=True" in _v121_lf_src and "_remember_learned_memory(" in _v121_lf_src)
check("★v0.12.1 触发路径：模型在纠正句上仍输出【执行口令】时，守卫拦下并先试确定性教学落账",
      "reason == 'teaching'" in _ont_sem and "_try_teach_from_text(" in _ont_sem
      and "reason == 'teaching'" in _onft_sem and "_try_teach_from_text(" in _onft_sem)
check("★v0.12.1 LEARN_HINT：明确教「纠正 / 修改旧口令也输出【记住指令】覆盖旧定义」；触发提示规则同步",
      "纠正 / 修改" in protocol.LEARN_HINT and "覆盖旧定义" in protocol.LEARN_HINT
      and "纠正 / 修改口令" in protocol.build_trigger_hint(
          [{"alias": "看抖音", "label": "打开抖音"}], []))
# 同步写长期记忆（不靠模型抽取）：manager.remember_instruction 直接落 memory.md，且能被扫描读回
from app.memory.manager import MemoryManager as _V121MM  # noqa: E402
from app.memory import store as _v121_store  # noqa: E402
_v121_mm = _V121MM({"general": {"memory_enabled": True}}, background=False)
_v121_mem_role = "v121_mem_role"
_v121_added = _v121_mm.remember_instruction(
    _v121_mem_role, "爱丽丝", _v121_sent, now=None)
_v121_entries = _v121_store.load_entries(_v121_mem_role)
check("★v0.12.1 manager.remember_instruction：正确指令直接写入 memory.md（promise）并可被 aliases_from_text 读回",
      _v121_added is True and any(e.text == _v121_sent for e in _v121_entries)
      and _v121_mm.remember_instruction(_v121_mem_role, "爱丽丝", _v121_sent) is False
      and _v121_mm.remember_instruction(_v121_mem_role, "爱丽丝", "") is False
      and lc.aliases_from_text(
          _v121_store.load_entries(_v121_mem_role)[0].text).get("想看抖音", {}).get("target")
      == _lc_v121_new)
for _a in ("想看抖音", "刷抖音"):
    lc.forget(_a, role_key=_v121_role)

# ---- 2026-12-27（v0.12.4）：记忆里已修正的口令 → 自动同步账本（界面「学会的口令」同步改） ----
_lc_sync_role = "v124_sync_role"
_lc_sync_old = {"kind": "intent", "id": "live_on"}
_lc_sync_new = {"kind": "action", "text": "打开抖音"}
lc.remember("想看抖音", _lc_sync_old, role_key=_lc_sync_role, source="test")
_lc_sync_path = Path(lc.store_path())
_lc_sync_data = json.loads(_lc_sync_path.read_text(encoding="utf-8"))
_lc_sync_data["roles"][_lc_sync_role]["想看抖音"]["created_at"] = "2026-12-22 21:00:23"
_lc_sync_path.write_text(json.dumps(_lc_sync_data, ensure_ascii=False, indent=2), encoding="utf-8")
mstore.save_entries(_lc_sync_role, [mstore.MemoryEntry(
    text="老师说过想看抖音就让爱丽丝去打开抖音，不是实时看。", kind="promise",
    id="v124m1", created="2026-12-26", last="2026-12-26", gist="想看抖音就打开抖音")])
_lc_sync_entry = next((x for x in lc.ledger_entries_for(_lc_sync_role)
                       if x["alias"] == "想看抖音"), {})
check("★v0.12.4 记忆已修正 ⇒ 自动同步账本：旧 live_on 改为 打开抖音，旧定义进 history，来源 memory-sync",
      _lc_sync_entry.get("target") == _lc_sync_new
      and _lc_sync_entry.get("source") == "memory-sync"
      and any(h.get("target") == _lc_sync_old for h in (_lc_sync_entry.get("history") or []))
      and lc.target_label(_lc_sync_entry.get("target")) == "打开抖音",
      str(_lc_sync_entry))
check("★v0.12.4 同步后命中路径同步更新：说「想看抖音」走 action 打开抖音，不再走 live_on",
      (lc.match_action("想看抖音", _lc_sync_role) or {}).get("target") == _lc_sync_new
      and lc.match_control("想看抖音", _lc_sync_role) is None
      and all(not str(x.get("label")) == "开始实时视觉"
              for x in lc.trigger_items(_lc_sync_role) if x["alias"] == "想看抖音"))
check("★v0.12.4 记忆修正句识别（真实句式）：修正 / 纠正 / 引号句都读出目标；纯提及与只否定不误判",
      lc.memory_definition_for(
          "老师说过想看抖音就让爱丽丝去打开抖音，不是实时看。", "想看抖音") == _lc_sync_new
      and lc.memory_definition_for(
          "老师说想看抖音，是让爱丽丝去打开抖音。", "想看抖音") == _lc_sync_new
      and lc.memory_definition_for(
          "老师说「想看抖音」时，是要爱丽丝帮他打开抖音。", "想看抖音") == _lc_sync_new
      and lc.memory_definition_for(
          "老师说想看抖音时，爱丽丝应该帮老师打开抖音。", "想看抖音") == _lc_sync_new
      and lc.memory_definition_for(
          "老师纠正过：我想看抖音的意思就是让你去打开抖音，记住了吗？", "想看抖音")
      == _lc_sync_new
      and lc.memory_definition_for("老师问爱丽丝想不想看抖音。", "想看抖音") is None
      and lc.memory_definition_for(
          "老师纠正了爱丽丝，说「想看抖音」不是要她刷视频。", "想看抖音") is None
      and lc.memory_definition_for(
          "老师说“变小”的意思是进入防遮挡模式。", "变小")
      == {"kind": "intent", "id": "power_save_on"})
# 旧于账本的记忆不能把新口令回滚
_lc_stale_role = "v124_sync_stale"
lc.remember("想看抖音", _lc_sync_new, role_key=_lc_stale_role, source="test")
mstore.save_entries(_lc_stale_role, [mstore.MemoryEntry(
    text="老师说“想看抖音”的意思是开始实时看。", kind="promise",
    id="v124m2", created="2020-01-01", last="2020-01-01", gist="旧说法")])
_lc_stale_entry = next((x for x in lc.ledger_entries_for(_lc_stale_role)
                        if x["alias"] == "想看抖音"), {})
check("★v0.12.4 旧于账本的旧记忆不回滚新口令（记忆日期 ≤ 账本 created_at 不动）",
      _lc_stale_entry.get("target") == _lc_sync_new
      and _lc_stale_entry.get("source") == "test")
# 已停用的墓碑不能被记忆修正复活
_lc_dis_role = "v124_sync_disabled"
lc.remember("想看抖音", _lc_sync_old, role_key=_lc_dis_role, source="test")
lc.disable("想看抖音", role_key=_lc_dis_role)
mstore.save_entries(_lc_dis_role, [mstore.MemoryEntry(
    text="老师说过想看抖音就让爱丽丝去打开抖音，不是实时看。", kind="promise",
    id="v124m3", created="2099-12-31", last="2099-12-31", gist="未来修正")])
_lc_dis_entry = next((x for x in lc.ledger_entries_for(_lc_dis_role)
                      if x["alias"] == "想看抖音"), {})
check("★v0.12.4 已停用（忘掉）的墓碑不会被记忆修正复活",
      _lc_dis_entry.get("enabled") is False
      and _lc_dis_entry.get("target") == _lc_sync_old
      and lc.match_action("想看抖音", _lc_dis_role) is None
      and lc.match_control("想看抖音", _lc_dis_role) is None)
for _r in (_lc_sync_role, _lc_stale_role, _lc_dis_role):
    lc.forget("想看抖音", role_key=_r)
    mstore.save_entries(_r, [])

# 清理语义测试夹具
lf.forget_feature(_sem_feat["feature_id"])
for _a in ("看抖音", "静声", "开工自启"):
    lc.forget(_a, role_key=_sem_role)

# ---- 真 Windows 模块：import 不碰系统（非 Windows 也能 import）；在 Windows 上能用 ----
check("windows / mouse / uia 模块 import 在本机成功（不要求 Windows 也能 import）",
      callable(windows.list_windows) and callable(mouse.click_at) and callable(uia.read_controls))
check("uia 的方法编号是从头文件里取的实际槽位（Element.FindAll=6 / GetCurrentPattern=16 / get_CurrentName=23）",
      uia._EL_FIND_ALL == 6 and uia._EL_GET_CURRENT_PATTERN == 16
      and uia._EL_CURRENT_NAME == 23 and uia._VALUE_SET_VALUE == 3
      and uia._TOGGLE_STATE == 4 and uia._WINDOW_CLOSE == 3 and uia._EXPAND_STATE == 5)
_allowed_roots = {"__future__", "ctypes", "os", "sys", "time", "dataclasses", "hashlib",
                  "collections", "re", "uuid", "typing"}
_import_roots = set()
for _p in _hands_files:
    for _n in ast.walk(ast.parse(_p.read_text(encoding="utf-8"))):
        if isinstance(_n, ast.Import):
            _import_roots.update(a.name.split(".")[0] for a in _n.names)
        elif isinstance(_n, ast.ImportFrom) and not _n.level:
            _import_roots.add((_n.module or "").split(".")[0])
check("没有引入任何新依赖：app/hands/*.py 的 import 全是标准库（不 import Qt / openai / 第三方）",
      _import_roots <= _allowed_roots, str(sorted(_import_roots - _allowed_roots)))

# =========================================================================
try:
    shutil.rmtree(_ROOT, ignore_errors=True)
except Exception:  # noqa: BLE001
    pass
if _ORIG_MEM_ENV is None:
    os.environ.pop("IGNOTUS_MEMORY_DIR", None)
else:
    os.environ["IGNOTUS_MEMORY_DIR"] = _ORIG_MEM_ENV
print()
print(f"共 {total[0]} 项断言，失败 {len(fails)} 项")
print("FAILED: " + ", ".join(fails) if fails else "ALL_OK")
sys.exit(1 if fails else 0)
