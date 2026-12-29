# -*- coding: utf-8 -*-
"""视觉（2026-12-17 第三版，按《IgnotusAssistant-视觉方案-2026-12-17.md》）。

全部离线：不联网（假模型客户端）、不读写真实用户配置 / 记忆 / 截图。
覆盖方案 §9 的 22 个用例：

  1 明说要看时的识别（命中各种说法；「看看桌面」不命中）
  2 这条分支在 on_command 里排在 detect_action 之前（AST，按行号）
  3 image_tokens / fit_canvas 数值与 §1.2 表一致
  4 编码结果尺寸等于预算画布、带 data URL 前缀
  5 change_score：静止 0、切换窗口 >30、低饱和色相降权
  6 _build_messages：图片只在本轮、历史仍是字符串、防注入提示紧随其后
  7 AST：三处调用点都带 images=
  8 _norm_api_entries / load_config 能读回 vision；vision_api 唯一入口
  9 两个开关任一关闭、API 不支持、睡着：不截图，不联网（纯函数 + main AST）
 10 「视觉」关着 / look_enabled 为假时请求里没有「可以看屏幕」那段提示
 11 模型回复以「【看屏幕】」开头：不出声、不显示、不回退重试、只截屏一次
 12 第二次请求带图片且不带「可以看屏幕」提示（防循环）
 13 被中止的那次请求的用量照常记录
 14 实时循环：静止不出图；切换窗口 / 4 帧 / 15 秒封图
 15 自动停止：8 次、10 分钟、30 分钟、全黑 10 秒；停止后开关为关
 16 说话 / 思考 / 分次时 不调用模型；上一句说完 0.8s 才开下一轮
 17 关闭时本轮序号 +1，迟到结果被现有 seq 检查丢弃
 18 沉默回复「……|||……」不显示、不出声
 19 日志里没有 base64,
 20 确认卡用 open() 而不是 exec()（AST）
 21 两个开关 / 节奏 / 语音指令：核对回调，并真的调用一次（有 PySide6 时）
 22 THIRD_PARTY_NOTICES.md 存在，README 里有指向它的链接
"""
import ast
import inspect
import io
import json
import logging
import os
import shutil
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

# 记忆目录隔离（smoke_memory 之后的所有套件都按这个口径）
_ORIG_MEM_ENV = os.environ.get("IGNOTUS_MEMORY_DIR")
_ROOT = tempfile.mkdtemp(prefix="ignotus_vision_suite_")
os.environ["IGNOTUS_MEMORY_DIR"] = str(Path(_ROOT) / "memory")

from PIL import Image  # noqa: E402

from app import config as cfgmod  # noqa: E402
from app import vision as v  # noqa: E402
from app import settings_registry as sr  # noqa: E402
from app import command_registry as cr  # noqa: E402
from app import health  # noqa: E402

try:
    from app import ai  # noqa: E402
except Exception:  # noqa: BLE001
    ai = None

logging.getLogger("ignotus").handlers[:] = [logging.NullHandler()]
logging.getLogger("ignotus").propagate = False

ROOT = Path(__file__).resolve().parent.parent
MAIN_SRC = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
MAIN_TREE = ast.parse(MAIN_SRC)
AI_SRC = (ROOT / "app" / "ai.py").read_text(encoding="utf-8")
AI_TREE = ast.parse(AI_SRC)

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


def _kw(call, key):
    for k in call.keywords:
        if k.arg == key:
            return k.value
    return None


# =========================================================================
print("== 1. 明说要看时的识别 ==")
_hit = ["看看我的屏幕", "看一下显示器上是什么", "帮我看看屏幕上这段代码哪里错了",
        "瞄一眼屏幕", "瞧瞧屏幕", "看下我的显示器", "能不能帮我看看屏幕上的报错",
        "请看一下我的显示器里这段代码哪里报错了"]
for _p in _hit:
    _r = v.match_look_request(_p)
    check("明说要看命中：%s" % _p, _r is not None and _r.verb and _r.target, str(_r))
_r = v.match_look_request("帮我看看屏幕上这段代码哪里错了")
check("具体问题被摘出来：『这段代码哪里错了』",
      _r is not None and _r.question == "这段代码哪里错了", str(_r))
check("『看看桌面』不命中（仍表示列出桌面文件）", v.match_look_request("看看桌面") is None)
check("无对象词不命中（看看 / 看一下 → None）",
      v.match_look_request("帮我看看这个文件") is None
      and v.match_look_request("屏幕亮度怎么调") is None
      and v.match_look_request("打开屏幕键盘") is None)
check("『显示器』也算对象：瞄一眼显示器", v.match_look_request("瞄一眼显示器") is not None)
check("放大看（§4.4）：『放大看看』/『再放大一点看看』命中，『把字体放大』不命中",
      v.is_zoom_request("放大看看") is True
      and v.is_zoom_request("帮我再放大一点看看屏幕") is True
      and v.is_zoom_request("把字体放大") is False)
check("『看不清』触发放大重试的判据；正常回答不命中",
      v.looks_unclear("这张图太模糊了，我看不清上面的字") is True
      and v.looks_unclear("这是一段正常的回答") is False)

# =========================================================================
print("== 2. 明说要看的分支排在 detect_action 之前（AST，按行号） ==")
_on_command = _find_func(MAIN_TREE, "on_command")
_look_call_lines = [c.lineno for c in _calls(_on_command, "match_look_request")]
_detect_lines = [c.lineno for c in _calls(_on_command, "detect_action")]
check("on_command 里有 vision.match_look_request 调用", len(_look_call_lines) == 1, str(_look_call_lines))
check("明说要看的分支行号 < detect_action 行号",
      bool(_look_call_lines and _detect_lines) and min(_look_call_lines) < min(_detect_lines),
      f"{_look_call_lines} vs {_detect_lines}")
_src_on_command = ast.get_source_segment(MAIN_SRC, _on_command) or ""
_look_pos = _src_on_command.find("match_look_request")
_detect_pos = _src_on_command.find("detect_action(")
check("源码切片也确认：match_look_request 在 detect_action 之前",
      0 <= _look_pos < _detect_pos, f"{_look_pos} / {_detect_pos}")
_normal_ask_calls = _calls(_on_command, "_ask_ai")
check("★普通用户轮也带 look_enabled=True（模型才能自己要求看屏幕；漏传=只有明说才截图）",
      bool(_normal_ask_calls)
      and any(isinstance(_kw(c, "look_enabled"), ast.Constant)
              and _kw(c, "look_enabled").value is True for c in _normal_ask_calls),
      str([ast.unparse(c.keywords[-1]) for c in _normal_ask_calls if c.keywords]))

# =========================================================================
print("== 3. image_tokens / fit_canvas 数值 ==")
for _size, _tok in [((2160, 1440), 977), ((1288, 859), 674), ((1596, 1064), 1016),
                    ((714, 476), 218), ((798, 462), 222)]:
    check("image_tokens%s == %d" % (_size, _tok), v.image_tokens(*_size) == _tok,
          str(v.image_tokens(*_size)))
check("§1.2 的 1066×600=407 / 1036×583=366 也一致",
      v.image_tokens(1066, 600) == 407 and v.image_tokens(1036, 583) == 366)
check("fit_canvas(1.5, 700) == (1288, 859)", v.fit_canvas(1.5, 700) == (1288, 859),
      str(v.fit_canvas(1.5, 700)))
check("fit_canvas(1.5, 224) == (714, 476)", v.fit_canvas(1.5, 224) == (714, 476),
      str(v.fit_canvas(1.5, 224)))
check("放大看 fit_canvas(1.5, 1024, max_side=1600) == (1596, 1064)",
      v.fit_canvas(1.5, 1024, max_side=1600) == (1596, 1064),
      str(v.fit_canvas(1.5, 1024, max_side=1600)))
_w169, _h169 = v.fit_canvas(16 / 9, 224)
check("屏幕比例变了画布跟着变（16:9 不拉伸、token 仍 ≤ 预算）",
      abs(_w169 / _h169 - 16 / 9) < 0.06 and v.image_tokens(_w169, _h169) <= 224,
      f"{_w169}x{_h169} {v.image_tokens(_w169, _h169)}")
check("无效尺寸 image_tokens → 0", v.image_tokens(0, 100) == 0 and v.image_tokens(-1, 5) == 0)

# =========================================================================
print("== 4. 编码结果尺寸与 data URL 前缀 ==")


def _gradient(w, h):
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(0, h, 8):
        for x in range(0, w, 8):
            c = ((x * 7) % 256, (y * 5) % 256, ((x + y) * 3) % 256)
            for yy in range(y, min(y + 8, h)):
                for xx in range(x, min(x + 8, w)):
                    px[xx, yy] = c
    return img


_shot = _gradient(600, 400)
_url = v.encode_image(_shot)
check("编码结果带 data:image/jpeg;base64, 前缀", _url.startswith("data:image/jpeg;base64,"))
_dec = v.decode_data_url(_url)
check("按需看：编码尺寸 == fit_canvas(1.5, 700) == 1288×859",
      _dec.size == (1288, 859) == v.fit_canvas(1.5, 700), str(_dec.size))
check("编码后的估算 token ≤ 700", v.image_tokens(*_dec.size) <= 700)
_urlz = v.encode_image(_shot, v.VISION_ZOOM_MAX_TOKENS, max_side=v.VISION_ZOOM_MAX_SIDE)
check("放大看：编码尺寸 == 1596×1064", v.decode_data_url(_urlz).size == (1596, 1064),
      str(v.decode_data_url(_urlz).size))
_collage = v.build_collage([v.make_live_frame(_shot)] * 4)
_urll = v.encode_live_collage(_collage)
check("实时看拼图：714×476、218 token",
      v.decode_data_url(_urll).size == (714, 476) == _collage.size
      and v.image_tokens(714, 476) == 218)
check("空图 / 纯黑检测：纯黑 true、正常图 false",
      v.is_black(Image.new("RGB", (50, 20), (0, 0, 0)))
      and not v.is_black(_shot))

# =========================================================================
print("== 5. change_score ==")
_a = _gradient(300, 200)
_b = Image.new("RGB", (300, 200), (20, 30, 90))
_b.paste((250, 220, 30), (20, 20, 150, 120))
_b.paste((30, 220, 120), (160, 80, 280, 190))
check("静止画面 change_score == 0", v.change_score(_a, _a) == 0.0,
      str(v.change_score(_a, _a)))
_sc = v.change_score(_a, _b)
check("两张完全不同的合成图切换 > 30", _sc > 30.0, str(_sc))
check("变化分在 0..255 内", 0.0 <= _sc <= 255.0)
_g1 = Image.new("RGB", (120, 80), (128, 120, 120))
_g2 = Image.new("RGB", (120, 80), (120, 128, 120))
_low = v.change_score(_g1, _g2)
check("低饱和格子的色相被降权（≈1.8，不能是 28）", 0.0 < _low < 5.0, str(_low))
_red = Image.new("RGB", (120, 80), (240, 20, 20))
_blue = Image.new("RGB", (120, 80), (20, 40, 240))
check("高饱和的色相差仍很显著（>20）", v.change_score(_red, _blue) > 20.0,
      str(v.change_score(_red, _blue)))

# =========================================================================
print("== 6. _build_messages：图片只在本轮、历史仍是字符串、防注入紧随其后 ==")
if ai is not None:
    _persona = "【人设】爱丽丝是老师的学生。"
    _hist = [{"role": "user", "content": "上一句"},
             {"role": "assistant", "content": "日语：はい|||中文：好的"},
             {"role": "user", "content": "看看屏幕上有什么"}]
    _hist_copy = json.loads(json.dumps(_hist))
    _img = "data:image/jpeg;base64,AAAA"
    _m = ai._build_messages(_persona, _hist, "看看屏幕上有什么", split_reply=False,
                            images=[_img])
    check("入参 history 未被修改（仍是字符串、逐字相同）",
          _hist == _hist_copy and all(isinstance(x["content"], str) for x in _hist))
    _multi = [x for x in _m if isinstance(x.get("content"), list)]
    check("只有本轮的一个用户消息是「文字 + 图片」多模态", len(_multi) == 1
          and _multi[0]["role"] == "user" and len(_multi[0]["content"]) == 2
          and _multi[0]["content"][0] == {"type": "text", "text": "看看屏幕上有什么"}
          and _multi[0]["content"][1]["type"] == "image_url"
          and _multi[0]["content"][1]["image_url"]["url"] == _img, str(_m))
    _mi = _m.index(_multi[0]) if _multi else -1
    check("防注入提示紧跟在用户消息后面（下一条就是它）",
          _mi >= 0 and _mi + 1 < len(_m) and _m[_mi + 1] ==
          {"role": "system", "content": v.IMAGE_UNTRUSTED_HINT}, str(_m))
    _earlier = [x for x in _m if isinstance(x.get("content"), list)]
    check("历史里的前几条仍逐字是原字符串（最后那条本轮用户消息换成多模态）",
          _m[1:3] == _hist_copy[:2] and all(isinstance(x["content"], str) for x in _m[1:3]),
          str(_m[:5]))
    check("不传 images ⇒ 全部字符串、没有防注入提示",
          all(isinstance(x["content"], str) for x in
              ai._build_messages(_persona, _hist, "看看屏幕上有什么"))
          and not any(x.get("content") == v.IMAGE_UNTRUSTED_HINT for x in
                      ai._build_messages(_persona, _hist, "看看屏幕上有什么")))
    _m2 = ai._build_messages(_persona, [], "第一句", split_reply=False, images=[_img])
    check("历史为空（already=False）时也只有一个多模态用户消息",
          len([x for x in _m2 if isinstance(x.get("content"), list)]) == 1)
    check("三个函数签名都新增 images / look_enabled 两个可选参数",
          all("images" in inspect.signature(f).parameters
              and "look_enabled" in inspect.signature(f).parameters
              and inspect.signature(f).parameters["images"].default is None
              and inspect.signature(f).parameters["look_enabled"].default is False
              for f in (ai._build_messages, ai.chat_once, ai.chat_stream)))
else:
    print("  SKIP openai 不可用，_build_messages 行为检查跳过")

# =========================================================================
print("== 7. AST：三处调用点都带 images= ==")


def _has_kw(call, name):
    return any(k.arg == name for k in call.keywords)


_main_stream_calls = [c for c in _calls(MAIN_TREE) if isinstance(c.func, ast.Name)
                      and c.func.id == "chat_stream"]
_main_once_calls = [c for c in _calls(MAIN_TREE) if isinstance(c.func, ast.Name)
                    and c.func.id == "chat_once"]
check("main.py 里 chat_stream 调用点都带 images= / look_enabled=",
      bool(_main_stream_calls) and all(_has_kw(c, "images") and _has_kw(c, "look_enabled")
                                       for c in _main_stream_calls))
check("main.py 里 chat_once 回退调用点也带 images= / look_enabled=",
      bool(_main_once_calls) and all(_has_kw(c, "images") and _has_kw(c, "look_enabled")
                                     for c in _main_once_calls))
_ai_stream = _find_func(AI_TREE, "chat_stream")
_ai_retry = [c for c in _calls(_ai_stream, "chat_once")]
check("ai.py 里补日语调用点（chat_stream 内 chat_once）也带 images=",
      bool(_ai_retry) and all(_has_kw(c, "images") for c in _ai_retry))
check("三处调用点合计：main chat_stream + main chat_once + ai 补日语",
      len(_main_stream_calls) == 1 and len(_main_once_calls) == 1 and len(_ai_retry) == 1,
      f"{len(_main_stream_calls)}/{len(_main_once_calls)}/{len(_ai_retry)}")

# =========================================================================
print("== 8. config：vision 字段读回 / 默认值 / vision_api ==")
_entries = cfgmod._norm_api_entries([
    {"name": "A", "api_key": "k", "vision": True},
    {"name": "B", "api_key": "k"},
    {"name": "C", "api_key": "k", "vision": "yes"},
])
check("_norm_api_entries 读回 vision（True / 缺省 False / 脏值 False）",
      _entries[0]["vision"] is True and _entries[1]["vision"] is False
      and _entries[2]["vision"] is False, str(_entries))
_dg = cfgmod.DEFAULT_CONFIG["general"]
check("★视觉默认打开（开关已删、恒开 True）；实时视觉默认关闭；节奏 normal；确认标记 False",
      _dg["vision_enabled"] is True and _dg["vision_live_enabled"] is False
      and _dg["vision_live_rate"] == "normal"
      and _dg["vision_confirm_seen"] is False and _dg["vision_live_confirm_seen"] is False)
_orig_path = cfgmod.CONFIG_PATH
_tmp_cfg_dir = Path(tempfile.mkdtemp(prefix="ignotus_vision_cfg_"))
try:
    cfgmod.CONFIG_PATH = _tmp_cfg_dir / "config.json"
    cfgmod.CONFIG_PATH.write_text(json.dumps({
        "general": {"vision_enabled": True, "vision_live_enabled": True,
                    "vision_live_rate": "dense", "vision_confirm_seen": True},
        "apis": {"alice": [
            {"name": "普通", "api_key": "k", "base_url": "https://api.deepseek.com",
             "model": "deepseek-flash"},
            {"name": "能看图", "api_key": "k2", "base_url": "https://api.deepseek.com",
             "model": "deepseek-flash", "vision": True},
        ]},
        "current_api": {"alice": "普通"},
    }, ensure_ascii=False), encoding="utf-8")
    _c = cfgmod.load_config()
    check("load_config 读回 vision=True / live=True / rate=dense",
          _c["general"]["vision_enabled"] is True
          and _c["general"]["vision_live_enabled"] is True
          and _c["general"]["vision_live_rate"] == "dense"
          and _c["general"]["vision_confirm_seen"] is True)
    check("当前 API 不支持看图 ⇒ vision_api 返回 None（不偷偷换别的条目）",
          cfgmod.vision_api(_c, "alice") is None)
    cfgmod.set_current_api(_c, "能看图", "alice")
    check("当前 API 支持看图 ⇒ vision_api 返回那一条",
          (cfgmod.vision_api(_c, "alice") or {}).get("name") == "能看图")
    _c["general"]["vision_live_rate"] = "bogus"
    _c["general"]["vision_enabled"] = False
    cfgmod.CONFIG_PATH.write_text(json.dumps({
        "general": {"vision_enabled": False, "vision_live_enabled": True,
                    "vision_live_rate": "bogus"},
    }), encoding="utf-8")
    _c2 = cfgmod.load_config()
    check("★旧配置 vision_enabled=False 被归一为 True（视觉开关已删、默认打开）；实时视觉保持 True；脏节奏回退 normal",
          _c2["general"]["vision_enabled"] is True
          and _c2["general"]["vision_live_enabled"] is True
          and _c2["general"]["vision_live_rate"] == "normal")
finally:
    cfgmod.CONFIG_PATH = _orig_path
    shutil.rmtree(_tmp_cfg_dir, ignore_errors=True)

# =========================================================================
print("== 9. 两个开关任一关闭 / API 不支持 / 睡着：不截图、不联网 ==")
check("can_look：视觉关 → False", v.can_look(False, True, False) is False)
check("can_look：API 不支持 → False", v.can_look(True, False, False) is False)
check("can_look：睡着 → False", v.can_look(True, True, True) is False)
check("can_look 正对照：三项全通过 → True", v.can_look(True, True, False) is True)
check("实时采样 can_sample_live 需要视觉 + 实时视觉 + API 都开",
      v.can_sample_live(False, True, True) is False
      and v.can_sample_live(True, False, True) is False
      and v.can_sample_live(True, True, False) is False
      and v.can_sample_live(True, True, True) is True)
_ask = _find_func(MAIN_TREE, "_ask_ai")
_gate_assign = None
for n in ast.walk(_ask):
    if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "look_enabled"
                                         for t in n.targets):
        _gate_assign = n
_u = ast.unparse(_gate_assign.value) if _gate_assign is not None else ""
check("main._ask_ai 里 look_enabled 被 _vision_on / _api_sees / not asleep 三门夹住",
      bool(_u) and "_vision_on()" in _u and "_api_sees" in _u and "asleep" in _u
      and "look_enabled" in _u, _u)
_perform = _find_func(MAIN_TREE, "_perform_explicit_look")
_pf_lines = {}
for _c in _calls(_perform):
    _fn = _c.func
    _nm = _fn.id if isinstance(_fn, ast.Name) else (getattr(_fn, "attr", "") or "")
    _pf_lines.setdefault(_nm, []).append(_c.lineno)
check("明说要看：先检查 _vision_on / _vision_api_for，之后才 _capture_look_image",
      bool(_pf_lines.get("_capture_look_image"))
      and min(_pf_lines.get("_vision_on", [9999])) < min(_pf_lines["_capture_look_image"])
      and min(_pf_lines.get("_vision_api_for", [9999])) < min(_pf_lines["_capture_look_image"]),
      str(_pf_lines))
check("_vision_refuse 只走 canned 台词（不联网、不调用 chat）",
      "add_user_to_history=False, canned=reply" in (ast.get_source_segment(MAIN_SRC, _find_func(MAIN_TREE, "_vision_refuse")) or ""))

# =========================================================================
print("== 10. 「视觉」关着或 look_enabled 为假时没有「可以看屏幕」提示 ==")
if ai is not None:
    _m_off = ai._build_messages("P", [], "你好")
    _m_false = ai._build_messages("P", [], "你好", look_enabled=False)
    _m_true = ai._build_messages("P", [], "你好", look_enabled=True)
    check("默认 / look_enabled=False：请求里没有 LOOK_SCREEN_HINT",
          not any(v.LOOK_SCREEN_HINT in str(x.get("content", "")) for x in _m_off)
          and not any(v.LOOK_SCREEN_HINT in str(x.get("content", "")) for x in _m_false))
    check("look_enabled=True 正对照：带「你可以看屏幕」那段提示",
          any(v.LOOK_SCREEN_HINT in str(x.get("content", "")) for x in _m_true)
          and "只输出一行「【看屏幕】」" in v.LOOK_SCREEN_HINT)
    check("★2026-12-19 五改：LOOK_SCREEN_HINT 收紧 —— 只在真的需要看屏幕时才看，不要每句话都看；"
          "问时间 / 日期 / 算术 / 常识 / 聊天直接回答",
          "只在真的需要看清屏幕的时候才看" in v.LOOK_SCREEN_HINT
          and "不要每句话都看屏幕" in v.LOOK_SCREEN_HINT
          and "问时间" in v.LOOK_SCREEN_HINT and "直接照常回答" in v.LOOK_SCREEN_HINT)
    check("★_ask_ai：本轮有本地动作结果（action_result 非空）时不再附带 look 提示（门里加 not action_result）",
          "not action_result" in _u)
    _m_both = ai._build_messages("P", [], "你好", zh_only=True, look_enabled=True)
    _sys_both = [x["content"] for x in _m_both if x["role"] == "system"]
    check("静音模式 + 视觉开启：可以看屏幕提示排在静音提示之后（最后一条 system）",
          _sys_both[-1] == v.LOOK_SCREEN_HINT and _sys_both[-2] == ai._MUTE_MODE_HINT,
          str([s[:20] for s in _sys_both]))
else:
    print("  SKIP openai 不可用")

# =========================================================================
print("== 11. 模型回复以「【看屏幕】」开头：不出声、不显示、不回退、只截屏一次 ==")


class _User:
    def __init__(self, total=None):
        self.total_tokens = total


class _Delta:
    def __init__(self, content):
        self.content = content


class _Choice:
    def __init__(self, content=None, finish=None):
        self.delta = _Delta(content)
        self.finish_reason = finish


class _Chunk:
    def __init__(self, content=None, finish=None, usage=None):
        self.choices = [] if (content is None and finish is None) else [_Choice(content, finish)]
        self.usage = _User(usage) if usage is not None else None


class _FakeStream:
    def __init__(self, chunks):
        self._chunks = list(chunks)
        self.closed = False

    def __iter__(self):
        return iter(self._chunks)

    def close(self):
        self.closed = True


class _FakeCompletions:
    def __init__(self, plan, calls):
        self.plan = plan
        self.calls = calls

    def create(self, **kw):
        self.calls.append(kw)
        item = self.plan.pop(0) if len(self.plan) > 1 else self.plan[0]
        return item(kw) if callable(item) else item


class _FakeClient:
    def __init__(self, plan, calls):
        self.chat = types.SimpleNamespace(completions=_FakeCompletions(plan, calls))

    def __init_subclass__(cls):
        pass


_orig_make_client = ai._make_client if ai is not None else None
_orig_sink = getattr(ai, "_USAGE_SINK", None)


def _with_fake_ai(plan, fn):
    calls = []
    ai._make_client = lambda key, base: _FakeClient(plan, calls)
    try:
        return fn(calls)
    finally:
        ai._make_client = _orig_make_client


if ai is not None:
    _API = {"api_key": "test-key", "base_url": "https://api.deepseek.com",
            "model": "deepseek-flash", "name": "AR1S", "vision": True}
    _usage_seen = []
    ai.set_usage_sink(_usage_seen.append)
    _events = []

    def _run_look(calls_):
        return ai.chat_stream(_API, "PERSONA", [{"role": "user", "content": "看看屏幕"}],
                              "看看屏幕", on_event=lambda k, p=None: _events.append((k, p)),
                              look_enabled=True, split_reply=False)

    _res = _with_fake_ai([[lambda kw: _FakeStream([
        _Chunk("【看屏幕】"),
        _Chunk(usage=321),
    ])]][0], _run_look)
    check("chat_stream 返回 look=True、truncated=False",
          _res.get("look") is True and _res.get("truncated") is False and _res.get("zh") == "",
          str(_res))
    check("没有送语音 / 没有 done 事件（不出声、不显示）", _events == [], str(_events))
    check("没有走缺日语补请求 / 回退重试（只请求 1 次）", len(_usage_seen) == 1, str(_usage_seen))
    check("被中止的请求用量照常记录：321", _usage_seen == [321], str(_usage_seen))

    # 13. chat_once 的非流式路径也识别「【看屏幕】」并记录用量
    _usage_seen.clear()

    class _Resp:
        def __init__(self, content, usage):
            self.choices = [types.SimpleNamespace(
                message=types.SimpleNamespace(content=content), finish_reason="stop")]
            self.usage = _User(usage)

    _plan = [[lambda kw: _Resp("【看屏幕】", 123)]][0]

    def _run_once(calls_):
        return ai.chat_once(_API, "PERSONA", [{"role": "user", "content": "看看"}],
                            "看看", look_enabled=True, split_reply=False)

    _res2 = _with_fake_ai(_plan, _run_once)
    check("chat_once 也识别【看屏幕】并提前返回 look=True", _res2.get("look") is True
          and _res2.get("zh") == "", str(_res2))
    check("chat_once 被中止请求的用量也照常记录（123）", _usage_seen == [123],
          str(_usage_seen))
    ai.set_usage_sink(_orig_sink)

    # 11 的 main 侧：worker 检查 reply.get("look") 在 failure=... 之前，并且只截屏一次。
    _look_if = None
    for _n in ast.walk(_ask):
        if isinstance(_n, ast.If) and "look" in ast.unparse(_n.test) \
                and "reply.get('look')" in ast.unparse(_n.test):
            _look_if = _n
            break
    _failure_if = None
    for _n in ast.walk(_ask):
        if isinstance(_n, ast.If) and "failure" in ast.unparse(_n.test) \
                and "pipe.has_started" in ast.unparse(_n.test):
            _failure_if = _n
            break
    _look_body = ast.unparse(_look_if) if _look_if is not None else ""
    check("worker：先看 reply.get('look')（emit look_bridge 后 return），在回退分支之前",
          _look_if is not None and _failure_if is not None and _look_if.lineno < _failure_if.lineno
          and "look_bridge.look.emit" in _look_body and "return" in _look_body,
          f"{getattr(_look_if, 'lineno', None)}/{getattr(_failure_if, 'lineno', None)}")
    check("look 分支里没有任何 reply_done / reply_ready / 语音调用",
          "reply_done_bridge" not in _look_body and "reply_ready" not in _look_body
          and "pipe.speak" not in _look_body)
    _on_look = _find_func(MAIN_TREE, "on_look_request")
    _capture_calls = _calls(_on_look, "_capture_look_image")
    _ask_calls = _calls(_on_look, "_ask_ai")
    check("on_look_request 只截屏一次、只重发一次（_ask_ai）",
          len(_capture_calls) == 1 and len(_ask_calls) == 1,
          f"{len(_capture_calls)}/{len(_ask_calls)}")
    _pf_src = ast.unparse(_perform)
    check("放大看接线：明说 / 看不清两条路都能用 1596×1064 单帧放大重发一次",
          "_capture_look_image(bool(zoom))" in _pf_src
          and "ZOOM_REQUEST_HINT" in _pf_src
          and "_maybe_zoom_retry" in ast.unparse(_find_func(MAIN_TREE, "on_reply_done"))
          and "zoom_used=True" in ast.unparse(_find_func(MAIN_TREE, "_maybe_zoom_retry")))
    check("★明说看屏幕的记忆用户原话用原文（memory_text），不用去掉客套后的具体问题片段",
          any(_kw(c, "memory_text") is not None for c in _calls(_perform, "_ask_ai"))
          and "memory_text=text" in ast.unparse(_perform))

    # =========================================================================
    print("== 12. 第二次请求带图片且不带「可以看屏幕」提示（防循环） ==")
    _API2 = dict(_API, name="AR1S")
    _plan2 = [[lambda kw: _FakeStream([
        _Chunk("日语：はい|||中文：好的", finish="stop"),
        _Chunk(usage=55),
    ])]][0]

    def _run_second(calls_):
        return ai.chat_stream(_API2, "PERSONA", [{"role": "user", "content": "看看屏幕有什么"}],
                              "看看屏幕有什么", images=["data:image/jpeg;base64,AAAA"],
                              look_enabled=False, split_reply=False,
                              on_event=lambda k, p=None: None)

    _with_fake_ai(list(_plan2), _run_second)
    _sent = _calls_out = None
    # _with_fake_ai 内部的 calls 没返回，这里重做一次带外传
    _calls_seen2 = []

    def _run_second_capture(calls_):
        return ai.chat_stream(_API2, "PERSONA", [{"role": "user", "content": "看看屏幕有什么"}],
                              "看看屏幕有什么", images=["data:image/jpeg;base64,AAAA"],
                              look_enabled=False, split_reply=False,
                              on_event=lambda k, p=None: None)

    _with_fake_ai(list(_plan2), _run_second_capture)
    # 直接再调用一次拿到 calls 列表
    _probe_calls = []
    ai._make_client = lambda k, b: _FakeClient(list(_plan2), _probe_calls)
    try:
        ai.chat_stream(_API2, "PERSONA", [{"role": "user", "content": "看看屏幕有什么"}],
                       "看看屏幕有什么", images=["data:image/jpeg;base64,AAAA"],
                       look_enabled=False, split_reply=False,
                       on_event=lambda k, p=None: None)
    finally:
        ai._make_client = _orig_make_client
    _sent = _probe_calls[0]["messages"] if _probe_calls else []
    _sent_txt = json.dumps(_sent, ensure_ascii=False)
    check("第二次请求的用户消息是文字+图片（image_url 带 data URL）",
          any(isinstance(x.get("content"), list)
              and any(p.get("type") == "image_url" for p in x["content"]) for x in _sent)
          and "data:image/jpeg;base64,AAAA" in _sent_txt)
    check("第二次请求里没有「可以看屏幕…【看屏幕】」提示（防循环）",
          v.LOOK_SCREEN_HINT not in _sent_txt
          and "只输出一行「【看屏幕】」" not in _sent_txt)
    _on_look_kw = {c.arg: c.value for c in _ask_calls[0].keywords}
    check("on_look_request 的 _ask_ai：look_enabled=False / 带 images / 不重复用户消息 / vision_continue",
          ast.literal_eval(_on_look_kw.get("look_enabled")) is False
          and "images" in _on_look_kw and "look_enabled" in _on_look_kw
          and ast.literal_eval(_on_look_kw.get("add_user_to_history")) is False
          and ast.literal_eval(_on_look_kw.get("vision_continue")) is True,
          str(_on_look_kw))
    # 正对照：look_enabled=True 确实会带那段提示
    _probe_calls2 = []
    ai._make_client = lambda k, b: _FakeClient(list(_plan2), _probe_calls2)
    try:
        ai.chat_stream(_API2, "PERSONA", [{"role": "user", "content": "问问"}], "问问",
                       look_enabled=True, split_reply=False, on_event=lambda k, p=None: None)
    finally:
        ai._make_client = _orig_make_client
    check("正对照：look_enabled=True 的请求里确实有那段提示",
          any(v.LOOK_SCREEN_HINT in str(m.get("content") or "")
              for m in _probe_calls2[0]["messages"]))
else:
    print("  SKIP openai 不可用，11~13 的请求行为跳过")

# =========================================================================
print("== 14. 实时循环：静止不出图 / 切换窗口出一张 / 4 帧或 15 秒封图 ==")
_static = Image.new("RGB", (v.LIVE_FRAME_W, v.LIVE_FRAME_H), (35, 42, 55))
_col = v.LiveCollector()
_out = []
for _i in range(50):
    _r = _col.push(_static, _i * 0.5)
    if _r:
        _out.append(_r)
check("静止画面 25 秒不出图、不花钱", _out == [] and _col.held_frames == 0, str(_out))
_col = v.LiveCollector()
_white = Image.new("RGB", (v.LIVE_FRAME_W, v.LIVE_FRAME_H), (245, 245, 245))
_out = []
for _i in range(60):
    _img = _white if _i >= 4 else _static
    _r = _col.push(_img, _i * 0.5)
    if _r:
        _out.append(_r)
check("只切换一次窗口：最终封出一张 714×476 的拼图（至少 1 帧）",
      len(_out) == 1 and _out[0]["image"].size == (714, 476)
      and 1 <= _out[0]["frames"] <= 4, str([(o["frames"], o["seconds"]) for o in _out]))
check("封图时刻距第一帧约 15 秒（≤15.5s，不是每拍都封）",
      len(_out) == 1 and 14.0 <= _out[0]["seconds"] <= 16.0, str(_out and _out[0]["seconds"]))
_col = v.LiveCollector()
_out = []
for _i in range(12):
    _c = (250, 250, 250) if _i % 2 else (5, 5, 5)
    _r = _col.push(Image.new("RGB", (v.LIVE_FRAME_W, v.LIVE_FRAME_H), _c), _i * 0.5)
    if _r:
        _out.append(_r)
check("连续变化：最多留 4 帧就封图（4 帧封在第一张）",
      bool(_out) and _out[0]["frames"] == 4 and _out[0]["image"].size == (714, 476),
      str([(o["frames"], o["seconds"]) for o in _out]))
check("封图后状态清空，后续还能继续出下一张", len(_out) >= 2 and _out[1]["frames"] == 4,
      str(len(_out)))
_col = v.LiveCollector()
for _i in range(10):
    _col.push(Image.new("RGB", (v.LIVE_FRAME_W, v.LIVE_FRAME_H), (20 + _i * 12,) * 3), _i * 0.5)
check("积分：小变化（每次 ≥2 分）持续累积，够 24 分留帧",
      _col.held_frames >= 1, str(_col.held_frames))
_col = v.LiveCollector()
for _i in range(100):
    _v = 128 + int(2 * (_i % 2))
    _col.push(Image.new("RGB", (v.LIVE_FRAME_W, v.LIVE_FRAME_H), (_v, _v, _v)), _i * 0.5)
check("鼠标级的极小变化（<2 分 / 拍）不计入积分、不留帧",
      _col.held_frames == 0, str(_col.held_frames))

# =========================================================================
print("== 15. 自动停止 ==")
check("连续 7 次不算；8 次 ⇒ 停（连续 8 次没有回应）",
      v.auto_stop_reason(unanswered=7) is None
      and v.auto_stop_reason(unanswered=8) == "连续 8 次没有回应")
check("10 分钟无互动：599s 不停、600s 停",
      v.auto_stop_reason(idle_seconds=599) is None
      and v.auto_stop_reason(idle_seconds=600) == "已经 10 分钟没有互动")
check("单次最长 30 分钟：1799s 不停、1800s 停",
      v.auto_stop_reason(elapsed_seconds=1799) is None
      and v.auto_stop_reason(elapsed_seconds=1800) == "单次最长时长 30 分钟")
check("屏幕全黑连续 10 秒：9.9s 不停、10s 停",
      v.auto_stop_reason(black_seconds=9.9) is None
      and v.auto_stop_reason(black_seconds=10) == "屏幕全黑连续 10 秒")
_auto = _find_func(MAIN_TREE, "_live_stop_auto")
_auto_src = ast.unparse(_auto) if _auto is not None else ""
check("自动停止后把开关写回 False + save_config + 同步设置页",
      "vision_live_enabled'] = False" in _auto_src and "save_config(cfg)" in _auto_src
      and "sync_setting('vision_live_enabled', False)" in _auto_src
      and "live_stopped_notice(reason)" in _auto_src, _auto_src[:400])
_stop = _find_func(MAIN_TREE, "_live_stop")
_stop_src = ast.unparse(_stop) if _stop is not None else ""
check("停止：timer.stop() + collector.reset() + 清 pending / in_flight",
      "live['timer'].stop()" in _stop_src and "live['collector'].reset()" in _stop_src
      and "live['pending'] = None" in _stop_src and "live['in_flight'] = False" in _stop_src)
_tick = _find_func(MAIN_TREE, "_live_tick")
_tick_src = ast.unparse(_tick) if _tick is not None else ""
check("定时器每拍用 auto_stop_reason 查四种条件，命中就 _live_stop_auto(reason)",
      "auto_stop_reason" in _tick_src and "_live_stop_auto(reason)" in _tick_src
      and all(k in _tick_src for k in ("unanswered=", "idle_seconds=", "elapsed_seconds=",
                                        "black_seconds=")))
check("黑屏连续计时：屏幕全黑时记 black_since，恢复画面清 None",
      "live['black_since'] = now" in _tick_src and "live['black_since'] = None" in _tick_src)

# =========================================================================
print("== 16. 她在说话 / 思考 / 分次时不调用模型；说完 0.8s 才开下一轮 ==")
check("睡着 / 忙碌 ⇒ 不调用模型",
      v.live_should_speak(asleep=True, busy=False, last_done_age=9, last_sent_age=99,
                          interval=15) is False
      and v.live_should_speak(asleep=False, busy=True, last_done_age=9, last_sent_age=99,
                              interval=15) is False)
check("上一句刚说完 <0.8s ⇒ 不调用；0.8s 才放行",
      v.live_should_speak(asleep=False, busy=False, last_done_age=0.79, last_sent_age=99,
                          interval=15) is False
      and v.live_should_speak(asleep=False, busy=False, last_done_age=0.8, last_sent_age=99,
                              interval=15) is True)
check("距上一张不够节奏间隔 ⇒ 不调用（calm 30 / normal 15 / dense 8）",
      v.live_should_speak(asleep=False, busy=False, last_done_age=9, last_sent_age=14.9,
                          interval=15) is False
      and v.VISION_LIVE_INTERVALS == {"calm": 30.0, "normal": 15.0, "dense": 8.0}
      and v.live_should_speak(asleep=False, busy=False, last_done_age=9, last_sent_age=8.0,
                              interval=8.0) is True)
check("main 的 busy 判据包含 回复中 / 分次中 / 气泡未收 / 实时在途",
      all(k in _tick_src for k in ("round_busy['v']", "split_ui['split']",
                                   "bubble_ui['active']", "listen_ui_pending['v']",
                                   "live['in_flight']"))
      and "vision.live_should_speak" in _tick_src)
_b2l = _find_func(MAIN_TREE, "back_to_listening")
_b2l_src = ast.unparse(_b2l) if _b2l is not None else ""
check("一轮回复收尾 back_to_listening：解除忙碌并记下 last_done（0.8s 起点）",
      "round_busy['v'] = False" in _b2l_src and "live['last_done'] = time.monotonic()" in _b2l_src)

# =========================================================================
print("== 17. 关闭后迟到的结果被丢弃 ==")
_seq_inc = False
for _n in ast.walk(_stop):
    if isinstance(_n, ast.AugAssign) and ast.unparse(_n.target) == "stream_ui['seq']" \
            and isinstance(_n.op, ast.Add) and ast.literal_eval(_n.value) == 1:
        _seq_inc = True
check("_live_stop 关闭时 stream_ui['seq'] += 1（现有 seq 检查会挡掉旧序号）", _seq_inc)
for _fname in ("on_look_request", "on_reply_done", "on_ai_reply", "on_tts_ready"):
    _fn = _find_func(MAIN_TREE, _fname)
    _fsrc = ast.unparse(_fn) if _fn is not None else ""
    check("%s 开头就检查 seq != stream_ui['seq']（迟到结果丢弃）" % _fname,
          "seq != stream_ui['seq']" in _fsrc or "seq and seq != stream_ui['seq']" in _fsrc,
          _fsrc[:180])

# =========================================================================
print("== 18. 沉默回复不显示、不出声 ==")
check("is_silent_reply：……|||…… / 纯省略号 → True；正常回复 / 空 → False",
      v.is_silent_reply("……", "……") is True and v.is_silent_reply("……|||……", "") is True
      and v.is_silent_reply("你好") is False and v.is_silent_reply("", "") is False
      and v.is_silent_reply("……", "こんにちは") is False)
_handled = _find_func(MAIN_TREE, "on_reply_done")
_hsrc = ast.unparse(_handled) if _handled is not None else ""
check("on_reply_done：沉默判断在写历史 / 显示之前，且不走 add_assistant 显示",
      "is_silent_reply" in _hsrc and "live_round" in _hsrc
      and _hsrc.find("is_silent_reply") < _hsrc.find("ai_history")
      and "back_to_listening()" in _hsrc[:2000])
_ai_r = _find_func(MAIN_TREE, "on_ai_reply")
_aisrc = ast.unparse(_ai_r) if _ai_r is not None else ""
check("on_ai_reply（非流式回退）也有沉默分支", "is_silent_reply" in _aisrc)
_worker = _find_func(_ask, "worker")
_on_event = _find_func(_worker, "on_event") if _worker is not None else None
_oesrc = ast.unparse(_on_event) if _on_event is not None else ""
check("worker.on_event：实时看 + 沉默时 ja 事件不送 TTS、done 时取消流水线",
      _oesrc.count("is_silent_reply") >= 2 and "pipe.speak(payload)" in _oesrc
      and _oesrc.find("is_silent_reply(payload") < _oesrc.find("pipe.speak(payload)")
      and "pipe.cancel()" in _oesrc)
check("沉默分支里没有任何向聊天区显示 / 播报的调用（无 begin_assistant_message）",
      "begin_assistant_message" not in _hsrc.split("is_silent_reply")[1][:1200])

# =========================================================================
print("== 19. 日志里没有 base64, ==")
_buf = io.StringIO()
_h = logging.StreamHandler(_buf)
_tlog = logging.getLogger("ignotus.vision.test")
_tlog.handlers[:] = [_h]
_tlog.propagate = False
_tlog.setLevel(logging.INFO)
v.log_metrics(_tlog, _url, 2160, 1440, 0.123, "测试截图")
_logged = _buf.getvalue()
check("log_metrics 记录尺寸 / 字节数 / 耗时",
      "2160×1440" in _logged and "字节" in _logged and "0.12s" in _logged, _logged)
check("日志里没有 base64, 也没有 data URL 正文",
      "base64," not in _logged and "data:image" not in _logged
      and "iVBOR" not in _logged, _logged)
check("vision.py 里没有任何把 data URL 直接塞进日志的调用",
      not any(isinstance(c, ast.Call) and "LOG" in ast.unparse(c.func)
              and any("url" in ast.unparse(a).lower() and "metrics" not in ast.unparse(c.func)
                      for a in c.args) for c in _calls(ast.parse((ROOT / "app" / "vision.py")
                                                                 .read_text(encoding="utf-8")))))

# =========================================================================
print("== 20. 确认卡用 open() 而不是 exec()（AST） ==")
_GUI_SRC = (ROOT / "app" / "ui" / "panels" / "general.py").read_text(encoding="utf-8")
_GUI_TREE = ast.parse(_GUI_SRC)
_open_confirm = _find_func(_GUI_TREE, "_open_vision_confirm")
_open_src = ast.unparse(_open_confirm) if _open_confirm is not None else ""
check("_open_vision_confirm 创建 ConfirmDialog 后调用 dlg.open()",
      "ConfirmDialog(" in _open_src and ".open()" in _open_src and ".exec(" not in _open_src,
      _open_src[:400])
check("★「视觉」开关已删：只用实时视觉的 LIVE_CONFIRM_TEXT（VISION_CONFIRM_TEXT 不再被设置页引用）",
      "vision.LIVE_CONFIRM_TEXT" in _GUI_SRC and "vision.VISION_CONFIRM_TEXT" not in _GUI_SRC)
_vt = _find_func(_GUI_TREE, "_toggle_vision")
_vl = _find_func(_GUI_TREE, "_toggle_vision_live")
check("★设置页已没有 _toggle_vision / _vision_row / vision_confirm_seen（视觉开关删掉、恒开）",
      _vt is None and "_vision_row" not in _GUI_SRC and "vision_confirm_seen" not in _GUI_SRC)
check("实时视觉开关入口走非阻塞确认（_open_vision_confirm），没有 exec()",
      _vl is not None and "_open_vision_confirm(" in ast.unparse(_vl)
      and ".exec(" not in ast.unparse(_vl))
check("首次确认标记：_toggle_vision_live 认 vision_live_confirm_seen（未确认只弹卡；置 True 只在确认回调）",
      "vision_live_confirm_seen" in ast.unparse(_vl)
      and "vision_live_enabled'] = True" not in ast.unparse(_vl))

# =========================================================================
print("== 21. 两个开关 / 节奏 / 语音指令：核对回调，并真的调用一次 ==")
check("★settings_registry 已删除 vision_enabled（设置页「视觉」开关已删）",
      sr.get_setting("vision_enabled") is None)
for _k, _path in (("vision_live_enabled", ("general", "vision_live_enabled")),
                  ("vision_live_rate", ("general", "vision_live_rate"))):
    _spec = sr.get_setting(_k)
    check("settings_registry 登记 %s（config_path=%s）" % (_k, _path),
          _spec is not None and _spec.config_path == _path)
_rate_spec = sr.get_setting("vision_live_rate")
check("节奏选项 calm / normal / dense 齐全",
      _rate_spec is not None and [o[0] for o in _rate_spec.options] == ["calm", "normal", "dense"])
check("★v0.13.4 文案：「实时视觉节奏」→「实时视觉频率」（仅文字；选项与 config 键不变）",
      _rate_spec.title == "实时视觉频率"
      and _rate_spec.config_path == ("general", "vision_live_rate")
      and "实时视觉频率" in _rate_spec.exclude_reason)
check("语音指令 live_on：开始实时看 / 一直看着",
      all(w in cr.control_phrases("live_on") for w in ("开始实时看", "一直看着")))
check("语音指令 live_off：别看了 / 停止看",
      all(w in cr.control_phrases("live_off") for w in ("别看了", "停止看")))
for _txt, _want in (("开始实时看", "live_on"), ("一直看着", "live_on"),
                    ("别看了", "live_off"), ("停止看", "live_off")):
    _m = cr.match_control(_txt)
    check("match_control(%s) == %s" % (_txt, _want), _m is not None and _m.intent == _want,
          str(_m))
check("回调接线：win.set_vision_enabled_cb / live_cb / rate_cb / user_interaction_cb + pet.set_on_click",
      all(s in MAIN_SRC for s in ("win.set_vision_enabled_cb(on_vision_enabled_changed)",
                                  "win.set_vision_live_cb(on_vision_live_changed)",
                                  "win.set_vision_rate_cb(on_vision_rate_changed)",
                                  "win.set_user_interaction_cb(_note_user_interaction)",
                                  "pet.set_on_click(_note_user_interaction)")))
_elc_vision = ast.unparse(_find_func(MAIN_TREE, "_execute_local_control"))
check("on_command 控制分支（_execute_local_control）里有 live_on / live_off（且早于 detect_action）",
      "intent == 'live_on'" in _elc_vision
      and "intent == 'live_off'" in _elc_vision
      and "_execute_local_control(control.intent, text)" in _src_on_command
      and _src_on_command.find("_execute_local_control(control.intent, text)")
      < _src_on_command.find("detect_action("))
_ot = _find_func(MAIN_TREE, "on_text")
_ot_src = ast.unparse(_ot) if _ot is not None else ""
check("on_text 最前面（危险 / 分次 / 睡眠门之前）拦截 live_off：任何情况下都有效",
      "_early_ctl" in _ot_src and "live_off" in _ot_src
      and _ot_src.find("live_off") < _ot_src.find("pending_danger")
      and _ot_src.find("live_off") < _ot_src.find("_split_speaking"))
_hcfg = {"general": {"vision_enabled": True}, "roles": {"alice": {"name": "爱丽丝"}},
         "apis": {"alice": [{"name": "X", "api_key": "k", "vision": False}]},
         "current_api": {"alice": "X"}, "current_role": "alice"}
check("health.check_vision：视觉开着、API 未勾选支持看图 ⇒ LEVEL_WARN",
      health.check_vision(_hcfg).level == health.LEVEL_WARN
      and "支持看图" in health.check_vision(_hcfg).detail)
_hcfg2 = json.loads(json.dumps(_hcfg))
_hcfg2["apis"]["alice"][0]["vision"] = True
check("health.check_vision：支持看图后 LEVEL_OK", health.check_vision(_hcfg2).level == health.LEVEL_OK)
check("health.check_all 含 vision 项，共 8 条（2026-12-18 手新增一条）",
      len(health.check_all(cfgmod.load_config(), tts_installed=True, asr_ok=True)) == 8)
check("startup_notices 里没有把视觉提示塞进启动提示区（仍是白名单 + 语音两条）",
      [n.key for n in health.startup_notices(_hcfg, tts_installed=True)] == ["whitelist", "voice"])

# --- 有 PySide6 时：真的点一遍两个开关（用桩确认卡，不阻塞、不落真实盘）---
try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication  # noqa: E402
    import app.gui as gui  # noqa: E402
    from app.ui.panels import general as gen_mod  # noqa: E402
    _qapp = QApplication.instance() or QApplication([])
    _cfg_ui = json.loads(json.dumps(cfgmod.DEFAULT_CONFIG))
    _cfg_ui["roles"] = {k: {"name": r.get("name", k), "wake_words": r.get("wake_words", []),
                            "persona": "", "pet_dir": "", "presets": []}
                        for k, r in _cfg_ui["roles"].items()}
    for _rk in _cfg_ui["roles"]:
        _cfg_ui["apis"].setdefault(_rk, [])
    _cfg_ui["apis"]["alice"] = [{"name": "X", "api_key": "k", "base_url": "https://api.deepseek.com",
                                 "model": "deepseek-flash", "vision": False}]
    _cfg_ui["current_api"] = {"alice": "X", "ellen": ""}
    _cfg_ui["general"]["vision_enabled"] = True
    _cfg_ui["general"]["vision_live_enabled"] = False

    class _Sig:
        def __init__(self):
            self._cbs = []

        def connect(self, cb):
            self._cbs.append(cb)

        def emit(self, *a):
            for cb in list(self._cbs):
                cb(*a)

    class _StubConfirm:
        calls = []
        answer = True

        def __init__(self, parent, message, confirm_text="确认", cancel_text="取消",
                     **_kw):
            self.message = message
            self.accepted = _Sig()
            self.rejected = _Sig()
            self.opened = False
            _StubConfirm.calls.append(self)

        def open(self):
            self.opened = True
            (self.accepted if _StubConfirm.answer else self.rejected).emit()

    class _FakeWin:
        def __init__(self):
            self.events = []

        def notify_vision_enabled(self, on):
            self.events.append(("vision", on))

        def notify_vision_live_enabled(self, on):
            self.events.append(("live", on))

        def notify_vision_rate(self, value):
            self.events.append(("rate", value))

        def sync_setting(self, key, value):
            self.events.append(("sync", key, value))

        def refresh_health(self, recompute_facts=False):
            pass

    _orig_save_g = gen_mod.save_config
    _orig_cd = gen_mod.ConfirmDialog
    _orig_inst = gen_mod.voice_model.is_installed
    _orig_ais = __import__("app.autostart", fromlist=["is_enabled"]).is_enabled
    try:
        gen_mod.save_config = lambda c: None
        gen_mod.ConfirmDialog = _StubConfirm
        gen_mod.voice_model.is_installed = lambda c: True
        __import__("app.autostart", fromlist=["is_enabled"]).is_enabled = lambda: False
        _panel = gui.GeneralPanel(_cfg_ui)
        _fwin = _FakeWin()
        _panel._win = _fwin
        check("★GeneralPanel 没有「视觉」开关行；实时视觉 / 频率两行仍在，且实时视觉不再被锁（行标题=实时视觉频率）",
              getattr(_panel, "_vision_row", None) is None
              and _panel._rows_by_key.get("vision_enabled") is None
              and isinstance(getattr(_panel, "_vision_live_row", None), gui._SettingToggleRow)
              and isinstance(getattr(_panel, "_vision_rate_row", None), gui._SettingChoiceRow)
              and _panel._vision_rate_row._title_text == "实时视觉频率"
              and _panel._vision_live_row.is_locked() is False)

        # 1) 首次打开实时视觉：弹确认卡（不阻塞 open()），确认后置真并通知
        _StubConfirm.calls.clear()
        _StubConfirm.answer = True
        _panel._vision_live_row.set_enabled(True, animate=False)
        _panel._toggle_vision_live()
        check("首次打开实时视觉：弹了 1 张确认卡（open()）；文案 = LIVE_CONFIRM_TEXT",
              len(_StubConfirm.calls) == 1 and _StubConfirm.calls[0].opened
              and _StubConfirm.calls[0].message == v.LIVE_CONFIRM_TEXT,
              str([(x.opened, x.message[:20]) for x in _StubConfirm.calls]))
        check("确认后：vision_live_enabled=True / confirm_seen=True，通知主程序 start",
              _cfg_ui["general"]["vision_live_enabled"] is True
              and _cfg_ui["general"]["vision_live_confirm_seen"] is True
              and ("live", True) in _fwin.events)
        # 2) 频率：真的调用 _set_vision_rate → 写 cfg + 通知
        _panel._set_vision_rate("dense")
        check("切换频率 dense：写 cfg 并通知主程序；底部提示用新名「实时视觉频率已设为 dense…」",
              _cfg_ui["general"]["vision_live_rate"] == "dense"
              and ("rate", "dense") in _fwin.events
              and _panel._msg_label.text() == "实时视觉频率已设为 dense（至少隔 8 秒看一次）。",
              _panel._msg_label.text())
        # 3) 取消确认：不改配置
        _cfg_ui["general"]["vision_live_enabled"] = False
        _cfg_ui["general"]["vision_live_confirm_seen"] = False
        panel_ref = _panel
        panel_ref2 = gui.GeneralPanel(_cfg_ui)
        panel_ref2._win = _FakeWin()
        _panel = panel_ref2
        _StubConfirm.calls.clear()
        _StubConfirm.answer = False
        _panel._vision_live_row.set_enabled(True, animate=False)
        _panel._toggle_vision_live()
        check("确认卡点取消：实时视觉保持关闭（不改 cfg、不通知 start）",
              _cfg_ui["general"]["vision_live_enabled"] is False
              and ("live", True) not in _panel._win.events
              and _panel._vision_live_row.is_enabled() is False)
        # 4) ★视觉恒开：没有可以关掉视觉的开关（开关行 / 切换方法都已删）
        check("★视觉开关已删：面板上没有 _vision_row、没有 _toggle_vision（视觉恒开，实时视觉也不锁）",
              getattr(_panel, "_vision_row", None) is None
              and not hasattr(_panel, "_toggle_vision")
              and _panel._vision_live_row.is_locked() is False)
        for _p in (_panel, panel_ref):
            try:
                _p.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        _qapp.processEvents()
    finally:
        gen_mod.save_config = _orig_save_g
        gen_mod.ConfirmDialog = _orig_cd
        gen_mod.voice_model.is_installed = _orig_inst
        __import__("app.autostart", fromlist=["is_enabled"]).is_enabled = _orig_ais
except Exception as _e:  # noqa: BLE001
    print("  SKIP PySide6 不可用 / UI 检查跳过：%r" % (_e,))

# =========================================================================
print("== 22. THIRD_PARTY_NOTICES.md 存在，README 有链接 ==")
_notice = ROOT / "THIRD_PARTY_NOTICES.md"
check("THIRD_PARTY_NOTICES.md 在仓库根目录存在", _notice.is_file())
_nt = _notice.read_text(encoding="utf-8") if _notice.is_file() else ""
check("声明包含 dsh-see-now 名称 + Apache-2.0 + SAOS-3624",
      "dsh-see-now" in _nt and "Apache" in _nt and "2.0" in _nt and "SAOS-3624" in _nt,
      _nt[:400])
check("声明写明画面变化分 / token 估算移植自 dsh-see-now",
      ("变化分" in _nt or "change_score" in _nt) and "token" in _nt.lower())
_readme = (ROOT / "README.md").read_text(encoding="utf-8")
check("README 里有一行指向 THIRD_PARTY_NOTICES.md 的链接",
      "THIRD_PARTY_NOTICES.md" in _readme and "](" in _readme)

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
