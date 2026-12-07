"""冒烟测试：多 API 管理（添加/编辑/切换）+ 每 API 可配接口地址与模型 + 配置归一化。

跑法（在项目根目录）：
    .venv\\Scripts\\python.exe tests\\smoke_api.py

全部在 offscreen 平台运行，不弹窗；配置读写重定向到临时文件，不动项目里的 config.json。
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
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


# ========== 1. 配置层：apis 归一化 ==========
print("== 1. 配置层 apis 归一化 ==")
import app.config as cfgmod  # noqa: E402

tmp_dir = Path(tempfile.mkdtemp(prefix="ignotus_api_smoke_"))
tmp_cfg = tmp_dir / "config.json"
cfgmod.CONFIG_PATH = tmp_cfg

check("默认模型名为 deepseek-flash", cfgmod.DEFAULT_MODEL == "deepseek-flash", cfgmod.DEFAULT_MODEL)

cfg = cfgmod.load_config()
# ★★2026-10-02：API 改成**每个角色一份独立列表** —— 结构与默认值都变了。
check("默认 apis 每个角色各一份空列表",
      cfg["apis"] == {"alice": [], "ellen": []}, str(cfg["apis"]))
check("默认 current_api 每个角色各一个空串",
      cfg["current_api"] == {"alice": "", "ellen": ""}, repr(cfg["current_api"]))
check("角色清单来自 cfg[roles]（role_keys 是唯一入口）",
      cfgmod.role_keys(cfg) == ["alice", "ellen"], str(cfgmod.role_keys(cfg)))

# 旧配置（只有 name + api_key）应自动补全 base_url / model
tmp_cfg.write_text(json.dumps({
    "apis": [
        {"name": "旧配置", "api_key": "sk-old"},
        {"name": "自定义", "api_key": "sk-custom",
         "base_url": "https://api.moonshot.cn/v1", "model": "moonshot-v1-8k"},
        {"name": "  ", "api_key": "sk-noname"},      # 空名应被丢弃
        "not-a-dict",                                 # 非 dict 应被丢弃
    ],
    "current_api": "旧配置",
}), encoding="utf-8")
cfg = cfgmod.load_config()
# ★旧结构（扁平列表）⇒ 一律搬进 alice（见 `config._normalize_apis` 的理由）
_alice = cfg["apis"]["alice"]
check("无名/非 dict 条目被丢弃", [a["name"] for a in _alice] == ["旧配置", "自定义"],
      str(cfg["apis"]))
check("缺 base_url 自动补默认值", _alice[0]["base_url"] == cfgmod.DEFAULT_BASE_URL,
      _alice[0]["base_url"])
check("缺 model 自动补默认值", _alice[0]["model"] == "deepseek-flash",
      _alice[0]["model"])
check("已有 base_url/model 不被覆盖",
      _alice[1]["base_url"] == "https://api.moonshot.cn/v1"
      and _alice[1]["model"] == "moonshot-v1-8k")
check("★迁移只落 alice：ellen 留空（不按 current_role 落 —— 她当前根本切不过去）",
      cfg["apis"]["ellen"] == [], str(cfg["apis"]["ellen"]))

# 迁移：旧版单 key 结构
tmp_cfg.write_text(json.dumps({"api_key": "sk-legacy"}), encoding="utf-8")
cfg = cfgmod.load_config()
_legacy = cfg["apis"]["alice"]
check("旧版 api_key 迁移为该角色的 apis 列表",
      len(_legacy) == 1 and _legacy[0]["api_key"] == "sk-legacy",
      str(cfg["apis"]))
check("迁移条目也补全 model", _legacy[0]["model"] == "deepseek-flash")

# current_api 无效时回落到第一个
tmp_cfg.write_text(json.dumps({
    "apis": [{"name": "A", "api_key": "sk-a"}, {"name": "B", "api_key": "sk-b"}],
    "current_api": "不存在",
}), encoding="utf-8")
cfg = cfgmod.load_config()
check("current_api 无效时回落到该角色的第一个",
      cfg["current_api"]["alice"] == "A", str(cfg["current_api"]))

# ---- ★每角色独立：一个角色改了当前 API，另一个必须纹丝不动 ----
tmp_cfg.write_text(json.dumps({
    "apis": {"alice": [{"name": "A1", "api_key": "sk-a1"}],
             "ellen": [{"name": "E1", "api_key": "sk-e1"}]},
    "current_api": {"alice": "A1", "ellen": "E1"},
}), encoding="utf-8")
cfg = cfgmod.load_config()
check("★两个角色各自记住自己的当前 API",
      (cfgmod.current_api_name(cfg, "alice"), cfgmod.current_api_name(cfg, "ellen"))
      == ("A1", "E1"))
check("★get_current_api 带角色取的是那一份（默认取当前角色）",
      cfgmod.get_current_api(cfg, "ellen")["api_key"] == "sk-e1"
      and cfgmod.get_current_api(cfg)["api_key"] == "sk-a1",
      str(cfgmod.get_current_api(cfg)))
cfgmod.set_current_api(cfg, "A1", "ellen")
check("★改一个角色的当前 API 不影响另一个（就地改，不重写整个 dict）",
      (cfgmod.current_api_name(cfg, "alice"), cfgmod.current_api_name(cfg, "ellen"))
      == ("A1", "A1"))
check("has_any_api：任一角色配过就算配过", cfgmod.has_any_api(cfg) is True)
check("has_any_api：全空才算没配过",
      cfgmod.has_any_api({"apis": {"alice": [], "ellen": []}}) is False)


# ========== 2. ai.resolve_endpoint / 模型名 ==========
print("== 2. ai 端点解析 ==")
from app import ai  # noqa: E402

check("ai.DEFAULT_MODEL == deepseek-flash", ai.DEFAULT_MODEL == "deepseek-flash", ai.DEFAULT_MODEL)
check("ai.MODEL 兼容别名指向新模型", ai.MODEL == "deepseek-flash", ai.MODEL)

k, b, m = ai.resolve_endpoint({"name": "X", "api_key": "sk-1",
                               "base_url": "https://example.com/v1", "model": "my-model"})
check("dict 条目解析正确", (k, b, m) == ("sk-1", "https://example.com/v1", "my-model"),
      str((k, b, m)))

k, b, m = ai.resolve_endpoint({"name": "X", "api_key": "sk-2"})
check("缺 base_url/model 回退默认",
      (k, b, m) == ("sk-2", ai.DEFAULT_BASE_URL, ai.DEFAULT_MODEL), str((k, b, m)))

k, b, m = ai.resolve_endpoint("sk-plain")
check("字符串 api_key 向后兼容",
      (k, b, m) == ("sk-plain", ai.DEFAULT_BASE_URL, ai.DEFAULT_MODEL), str((k, b, m)))

# 输出预算必须同时覆盖「思考 token + 中文 + 日语」：太小会导致日语（排末尾）被截断
check("MAX_TOKENS 足够覆盖思考+双语（≥1024）", ai.MAX_TOKENS >= 1024, str(ai.MAX_TOKENS))
check("DeepSeek 端点关闭思考模式（避免思考吃光输出预算）",
      ai._thinking_disabled_kwargs("https://api.deepseek.com")
      == {"extra_body": {"thinking": {"type": "disabled"}}},
      str(ai._thinking_disabled_kwargs("https://api.deepseek.com")))
check("非 DeepSeek 端点不注入 thinking 参数（保持第三方兼容）",
      ai._thinking_disabled_kwargs("https://api.moonshot.cn/v1") == {},
      str(ai._thinking_disabled_kwargs("https://api.moonshot.cn/v1")))


# ========== 2b. 双语解析（中文 + 间隔符 ||| + 日语） ==========
print("== 2b. 双语解析 ===")

zh, ja = ai._parse_zh_ja("中文：老师早上好|||日语：先生、おはようございます")
check("标准格式按 ||| 拆分出中日双语",
      (zh, ja) == ("老师早上好", "先生、おはようございます"), str((zh, ja)))

zh, ja = ai._parse_zh_ja("中文：你好|||日语：こんにちは")
check("去掉「中文：/日语：」前缀", (zh, ja) == ("你好", "こんにちは"), str((zh, ja)))

zh, ja = ai._parse_zh_ja("中文：你好 日语：こんにちは")
check("兼容旧的无间隔符格式", (zh, ja) == ("你好", "こんにちは"), str((zh, ja)))

zh, ja = ai._parse_zh_ja("只有一句中文")
check("无日语时整体当中文、日语留空（宁缺毋滥，不把混排送进 TTS）",
      (zh, ja) == ("只有一句中文", ""), str((zh, ja)))

# ---- chat_once 全链路（用假 OpenAI 客户端，不联网）----
_FAKE_CONTENT = "中文：早上好|||日语：おはようございます"


class _FakeMsg:
    def __init__(self, c):
        self.content = c


class _FakeChoice:
    def __init__(self, c):
        self.message = _FakeMsg(c)


class _FakeResp:
    def __init__(self, c):
        self.choices = [_FakeChoice(c)]


class _FakeCompletions:
    def __init__(self, c, sink):
        self._c, self._sink = c, sink

    def create(self, **kw):
        self._sink.append(kw)
        return _FakeResp(self._c)


class _FakeChat:
    def __init__(self, c, sink):
        self.completions = _FakeCompletions(c, sink)


class _FakeClient:
    def __init__(self, c, sink):
        self.chat = _FakeChat(c, sink)


_client_kw = {}
_create_kw = []


def _fake_openai(**kw):
    _client_kw.update(kw)
    return _FakeClient(_FAKE_CONTENT, _create_kw)


_orig_openai = ai.OpenAI
ai.OpenAI = _fake_openai
try:
    out = ai.chat_once(
        {"api_key": "sk-x", "base_url": "https://example.com/v1", "model": "my-model"},
        "persona", [], "你好",
    )
finally:
    ai.OpenAI = _orig_openai

check("chat_once 返回中文+日语（界面出中文、日语拿去合成）",
      out == {"zh": "早上好", "ja": "おはようございます"}, str(out))
check("chat_once 把条目 base_url 传给客户端",
      _client_kw.get("base_url") == "https://example.com/v1", str(_client_kw))
check("chat_once 把条目 model 传给请求",
      bool(_create_kw) and _create_kw[0].get("model") == "my-model", str(_create_kw[:1]))

# DeepSeek 端点：请求必须带 thinking disabled
_create_kw.clear()
_orig_openai2 = ai.OpenAI
ai.OpenAI = _fake_openai
try:
    ai.chat_once({"api_key": "sk-x", "base_url": "https://api.deepseek.com",
                  "model": "deepseek-flash"}, "p", [], "hi")
finally:
    ai.OpenAI = _orig_openai2
check("chat_once 对 DeepSeek 端点关闭思考（extra_body.thinking.disabled）",
      bool(_create_kw) and _create_kw[0].get("extra_body") == {"thinking": {"type": "disabled"}},
      str(_create_kw[:1]))

# ---- 静音模式（zh_only）：只要中文，且**绝不因「缺日语」重试** ----
# 提示词层：人设要求双语、历史里也全是双语样例，所以只能靠**最后一条 system** 压住。
_msgs_mute = ai._build_messages("PERSONA", [], "你好", zh_only=True)
check("zh_only：追加「只输出中文」的 system 提示",
      any(m["role"] == "system" and "只输出中文" in m["content"] for m in _msgs_mute),
      str(_msgs_mute))
check("zh_only：该提示紧挨用户消息（最近的指令才压得住双语人设）",
      _msgs_mute[-1]["role"] == "user" and "静音模式" in _msgs_mute[-2].get("content", ""),
      str([m["role"] for m in _msgs_mute]))
_msgs_plain = ai._build_messages("PERSONA", [], "你好")
check("未开静音模式时不加该提示（默认行为不变）",
      not any("静音模式" in m.get("content", "") for m in _msgs_plain))

# 篇幅：只写「只输出中文」是不够的 —— 平时中文的长度是被**日语那一句**锚住的，
# 锚一撤模型就会自由展开（实测 21.5 字 → 53.5 字，最坏 105 字，约 2.5 倍）。
# 所以提示里必须同时给出「先在心里按平时格式想好 + 只输出中文那一半 + 字数区间」。
check("zh_only：提示要求「先按平时格式组织、只输出中文那一半」（补回被撤掉的长度锚）",
      "只输出它的中文翻译" in ai._MUTE_MODE_HINT, ai._MUTE_MODE_HINT)
check("zh_only：提示带字数区间（20~40 字，与平时的 21.5 字量级一致）",
      "20 字上下" in ai._MUTE_MODE_HINT and "最多 40 字" in ai._MUTE_MODE_HINT,
      ai._MUTE_MODE_HINT)
check("zh_only：提示显式禁止「因为省了日语就展开/罗列」",
      "不要因为省掉日语就把内容展开" in ai._MUTE_MODE_HINT, ai._MUTE_MODE_HINT)
check("zh_only：人设里**没有**字数上限（长度口径只活在**临时 system 提示**里）",
      "字以内" not in ai._MUTE_MODE_HINT and "字以内" not in ai._build_messages(
          "PERSONA", [], "你好")[0]["content"],
      ai._MUTE_MODE_HINT)

# ---- 分段回复（`split_reply`，2026-10-08 第十七批 `rev61`）----
# ★与静音提示同类：**临时 system、绝不进人设**；2026-12-04 起固定开启。
# ★为什么「分不分 / 分几段」交给模型：截点虽只落在句子边界，但「该选哪几个边界」是语用判断
#   （`愛麗絲要出發了。請祝愛麗絲好運` 不切、`那個，其實` 却独立成条），程序判不出来。
_msgs_split = ai._build_messages("PERSONA", [], "你好", split_reply=True)
check("split_reply：追加「允许分几步说」的 system 提示",
      any(m["role"] == "system" and "[分段回复]" in m["content"] for m in _msgs_split),
      str(_msgs_split))
check("split_reply：提示要求「按换行分成 1~3 段」且两种语言**段数与顺序一一对应**",
      "按换行分成 1~3 段" in ai._SPLIT_REPLY_HINT
      and "一一对应" in ai._SPLIT_REPLY_HINT, ai._SPLIT_REPLY_HINT)
check("split_reply：提示带「不要为了分条而分条」的克制口径（否则每句都变成一条）",
      "不要为了分条而分条" in ai._SPLIT_REPLY_HINT, ai._SPLIT_REPLY_HINT)
check("★split_reply **默认开**：普通请求追加该提示；显式 False 仅保留给底层测试",
      any("[分段回复]" in m.get("content", "") for m in _msgs_plain)
      and not any("[分段回复]" in m.get("content", "")
                  for m in ai._build_messages("PERSONA", [], "你好", split_reply=False)))
# ★★2026-10-08 第二十批 `rev64`：用户真机报「开了分段回复后，输出的中文总字数明显超出 40 字」
# ⇒ 这条提示**必须**带总长度约束（与静音提示同一档：平时 20 字上下、最多 40 字）；而
# 「人设不限长」这条不变式没变 —— 长度口径只活在**临时 system 提示**里，persona 一个字不加。
check("★★split_reply：提示带**总长度**约束（分段不改变长度：中文整轮 ≤ 40 字）",
      "不超过 40 字" in ai._SPLIT_REPLY_HINT and "总长度不变" in ai._SPLIT_REPLY_HINT,
      ai._SPLIT_REPLY_HINT)
check("★★split_reply：显式禁止「因为能分几段就把话变多」",
      "不要因为能分几段就把话变多" in ai._SPLIT_REPLY_HINT, ai._SPLIT_REPLY_HINT)
check("★split_reply 与人设解耦：长度口径**不进人设**（persona 一个字不加）",
      "40" not in ai._build_messages("PERSONA", [], "你好")[0]["content"]
      and "字以内" not in ai._build_messages("PERSONA", [], "你好")[0]["content"])
check("★两个开关各自独立：静音 + 分段都开时，两条 system **都在**（顺序：分段在前）",
      [(("静音模式" in m["content"]), ("[分段回复]" in m["content"]))
       for m in ai._build_messages("PERSONA", [], "你好", zh_only=True, split_reply=True)
       if m["role"] == "system"] == [(False, False), (False, True), (True, False)],
      str(ai._build_messages("PERSONA", [], "你好", zh_only=True, split_reply=True)))

# 请求层：只回中文的模型回复要被正常接受，且**只请求一次**（重试会白烧两次 API）
_mute_calls = {"n": 0}


class _MuteCompletions(_FakeCompletions):
    def create(self, **kw):
        _mute_calls["n"] += 1
        self._sink.append(kw)
        return _FakeResp("老师，早上好呀！")      # 只有中文，没有日语


class _MuteChat(_FakeChat):
    def __init__(self, c, sink):
        self.completions = _MuteCompletions(c, sink)


class _MuteClient(_FakeClient):
    def __init__(self, c, sink):
        self.chat = _MuteChat(c, sink)


_mute_kw = []
_orig_openai3 = ai.OpenAI
ai.OpenAI = lambda **kw: _MuteClient(None, _mute_kw)
try:
    out_mute = ai.chat_once({"api_key": "sk-x"}, "p", [], "你好", zh_only=True)
finally:
    ai.OpenAI = _orig_openai3
check("zh_only：中文-only 回复被接受，ja 恒为空串",
      out_mute == {"zh": "老师，早上好呀！", "ja": ""}, str(out_mute))
check("zh_only：不因「缺日语」重试（只请求 1 次 —— 静音模式本来就是为了快）",
      _mute_calls["n"] == 1, f"create 调用了 {_mute_calls['n']} 次")


# ========== 2c. 双语解析：顺序不固定（日语在前 / 中文在前都能吃下） ==========
print("== 2c. 解析顺序容错 ==")

zh, ja = ai._parse_zh_ja("日语：おはよう。|||中文：早上好。")
check("新格式「日语在前」解析正确", (zh, ja) == ("早上好。", "おはよう。"), str((zh, ja)))

zh, ja = ai._parse_zh_ja("中文：你好。|||日语：こんにちは。")
check("旧格式「中文在前」仍然解析正确（向后兼容）",
      (zh, ja) == ("你好。", "こんにちは。"), str((zh, ja)))

zh, ja = ai._parse_zh_ja("こんにちは。|||你好。")
check("两侧都没标签时按假名判断语言（日语那侧含假名）",
      (zh, ja) == ("你好。", "こんにちは。"), str((zh, ja)))

zh, ja = ai._parse_zh_ja("你好。|||こんにちは。")
check("无标签且顺序反了也能纠正", (zh, ja) == ("你好。", "こんにちは。"), str((zh, ja)))

zh, ja = ai._parse_zh_ja("日语：おはよう。")
check("只有日语一段：不能当中文返回（否则界面会把日语显示出来）",
      (zh, ja) == ("", "おはよう。"), str((zh, ja)))

zh, ja = ai._parse_zh_ja("中文：只有中文。")
check("只有中文一段：剥掉标签、日语留空", (zh, ja) == ("只有中文。", ""), str((zh, ja)))

# ★★2026-09-30 新增（用户报「让爱丽丝打开B站时出现『无中文输出』、她没有输出」）：
#   人设要求**专有名词用日文写法**，所以中文回复里会正经出现片假名站名（ビリビリ / ピクシブ…）。
#   而语言兜底判据原来用的是「含不含**假名**」（片假名也认）⇒ 整句中文被误判成"只有日语一段"
#   ⇒ 中文被丢掉（界面弹「（本次回复缺少中文版本，已跳过文字显示）」＝用户看到的「无中文输出」），
#   静音模式下更会把中文当日语送去合成。判据已细化为「含不含**平假名**」（中文不会有平假名）。
_ZH_SITE = "好的老师！爱丽丝这就帮你打开ビリビリ，请稍等哦！"
check("★片假名站名不再把中文误判成日语（否则中文整段丢）",
      ai._parse_zh_ja(_ZH_SITE) == (_ZH_SITE, ""), str(ai._parse_zh_ja(_ZH_SITE)))
check("★无标签双语：中文侧含片假名时不会左右颠倒",
      ai._parse_zh_ja("ビリビリを開きます。|||好的，帮你打开ビリビリ！")
      == ("好的，帮你打开ビリビリ！", "ビリビリを開きます。"),
      str(ai._parse_zh_ja("ビリビリを開きます。|||好的，帮你打开ビリビリ！")))
check("判据细化：平假名算日语、片假名不算（`_has_kana` 保留旧语义）",
      ai._has_hiragana("こんにちは") and not ai._has_hiragana("ビリビリ")
      and ai._has_kana("ビリビリ"))
check("回归：只有日语一段仍不被当中文返回（别把日语摆到界面上）",
      ai._parse_zh_ja("日语：ビリビリを開きますね。") == ("", "ビリビリを開きますね。"),
      str(ai._parse_zh_ja("日语：ビリビリを開きますね。")))

check("分句保留句末标点（TTS 靠标点定停顿）",
      ai.split_sentences("喂。你好！在吗？") == ["喂。", "你好！", "在吗？"],
      str(ai.split_sentences("喂。你好！在吗？")))
check("空文本分句安全", ai.split_sentences("") == [], str(ai.split_sentences("")))

check("detect_order：日语标签在前 → ja_first",
      ai.detect_order("日语：おはよう。|||中文：早。") == "ja_first",
      ai.detect_order("日语：おはよう。|||中文：早。"))
check("detect_order：中文标签在前 → zh_first",
      ai.detect_order("中文：早。|||日语：おはよう。") == "zh_first",
      ai.detect_order("中文：早。|||日语：おはよう。"))

# 流式分段必须容忍半截文本：标签只打到「日」时不能把「日」当成台词
_ja, _zh, _closed = ai._stream_regions("日", "ja_first")
check("标签还没打完时日语段为空（半个标签不会被当成台词）", (_ja, _zh) == ("", ""), str((_ja, _zh)))
_ja, _zh, _closed = ai._stream_regions("日语：こんにちは。|", "ja_first")
check("间隔符只到一半时不会被显示出来",
      (_ja, _zh, _closed) == ("こんにちは。", "", False), str((_ja, _zh, _closed)))


# ========== 2d. chat_stream：事件顺序 + 流式边界 ==========
print("== 2d. chat_stream 流式 ==")


class _SDelta:
    def __init__(self, c):
        self.content = c


class _SChoice:
    def __init__(self, c, fr=None):
        self.delta = _SDelta(c)
        self.finish_reason = fr


class _SChunk:
    def __init__(self, c, fr=None):
        self.choices = [_SChoice(c, fr)]


class _FakeStream:
    """逐字吐的假流（真流式是按 token 来的，逐字最苛刻）。

    可选 `on_char(i, ch)`：在「吐出第 i 个字**之前**」回调，用来探到「事件发得有多早」。
    """

    def __init__(self, text, finish="stop", on_char=None):
        self._text, self._finish, self._on_char = text, finish, on_char

    def __iter__(self):
        for i, ch in enumerate(self._text):
            if self._on_char:
                self._on_char(i, ch)
            fr = self._finish if i == len(self._text) - 1 else None
            yield _SChunk(ch, fr)


class _StreamCompletions:
    def __init__(self, text, finish, sink, on_char):
        self._text, self._finish, self._sink, self._on_char = text, finish, sink, on_char

    def create(self, **kw):
        self._sink.append(kw)
        return _FakeStream(self._text, self._finish, self._on_char)


class _StreamClient:
    def __init__(self, text, finish, sink, on_char):
        self.chat = type("C", (), {})()
        self.chat.completions = _StreamCompletions(text, finish, sink, on_char)


def run_stream(text, finish="stop", events=None, on_char=None, zh_only=False,
               split_reply=False, should_stop=None, ja_retry_limit=None):
    """跑一遍 chat_stream，返回 (结果, 事件列表, 请求参数)。events 可外部传入以便边跑边看。"""
    sink = []
    if events is None:
        events = []
    orig = ai.OpenAI
    ai.OpenAI = lambda **kw: _StreamClient(text, finish, sink, on_char)
    try:
        out = ai.chat_stream({"api_key": "k", "base_url": "https://example.com/v1",
                              "model": "m"}, "p", [], "hi",
                             on_event=lambda k, p: events.append((k, p)),
                             zh_only=zh_only, split_reply=split_reply,
                             should_stop=should_stop,
                             ja_retry_limit=ja_retry_limit)
    finally:
        ai.OpenAI = orig
    return out, events, sink


out, ev, sink = run_stream("日语：おはよう。元気？|||中文：早上好。还好吗？")
kinds = [k for k, _ in ev]
check("chat_stream 开了流式（stream=True）", bool(sink) and sink[0].get("stream") is True, str(sink[:1]))
check("日语**整段一次**送出（不再按句拆）",
      [p for k, p in ev if k == "ja"] == ["おはよう。元気？"], str(ev))
check("不再有中文分句事件（界面只在开场时一次拿到完整中文）",
      all(k != "zh" for k in kinds), str(kinds))
check("结尾必发一次 done（写聊天记录 + 放行播放用）", kinds[-1] == "done", str(kinds))
check("done 里带权威双语",
      ev[-1][1] == {"zh": "早上好。还好吗？", "ja": "おはよう。元気？"}, str(ev[-1]))
check("返回值与非流式路径同构（zh/ja）",
      (out["zh"], out["ja"]) == ("早上好。还好吗？", "おはよう。元気？"), str(out))
check("未截断时 truncated 为 False", out.get("truncated") is False, str(out))

out, ev, sink = run_stream("日语：おはよう。|||中文：早上好。", should_stop=lambda: True)
check("should_stop：作废的流**当场关掉**（只发 1 次请求、零事件、不补日语）",
      len(sink) == 1 and out.get("truncated") is True and not ev, str((sink, out, ev)))
_stop_state = {"n": 0}


def _stop_before_retry():
    _stop_state["n"] += 1
    return _stop_state["n"] > len("今天天气不错呢。")   # 流内全 False；收尾那次才 True


out, ev, sink = run_stream("今天天气不错呢。", should_stop=_stop_before_retry)
check("should_stop：取消后**不再补发日语请求**（整条流没有日语也不重试）",
      len(sink) == 1 and out.get("ja") == "" and "今天天气不错呢" in out.get("zh", ""),
      str((len(sink), out)))

# 静音模式下的流式：整段都是中文 → 既不该发 ja 事件（没有日语可合成），也不该少发 done
out, ev, sink = run_stream("老师，早上好呀！", zh_only=True)
check("zh_only：不发 ja 事件（不把中文送去日语合成）",
      [k for k, _ in ev if k == "ja"] == [], str(ev))
check("zh_only：整段当中文返回、ja 为空串",
      (out["zh"], out["ja"]) == ("老师，早上好呀！", ""), str(out))
check("zh_only：done 仍照发（界面靠它放行出字与写聊天记录）",
      [k for k, _ in ev][-1:] == ["done"], str([k for k, _ in ev]))
check("zh_only：请求里带上了「只输出中文」的 system 提示",
      any(m.get("role") == "system" and "只输出中文" in m.get("content", "")
          for m in sink[0].get("messages", [])), str(sink[:1]))

# 分段回复开关在**流式**这条路上也必须把提示带进请求（否则「能分次」只是界面层的空话）
out, ev, sink = run_stream("日语：おはよう。\n元気？|||中文：早上好。\n还好吗？",
                           split_reply=True)
check("split_reply：流式请求里带上了「允许分几步说」的 system 提示",
      any(m.get("role") == "system" and "[分段回复]" in m.get("content", "")
          for m in sink[0].get("messages", [])), str(sink[:1]))
check("split_reply：带换行的日语段仍**整段一次**送出（不对着换行再切开）",
      [p for k, p in ev if k == "ja"] == ["おはよう。\n元気？"], str(ev))
check("split_reply：中文按原文整段交给界面（拆几条是界面层的事）",
      ev[-1][1] == {"zh": "早上好。\n还好吗？", "ja": "おはよう。\n元気？"}, str(ev[-1]))
check("★split_reply 默认关：流式请求里**没有**这条提示（默认路径逐位不变）",
      not any("[分段回复]" in m.get("content", "")
              for m in run_stream("日语：おはよう。|||中文：早上好。")[2][0]
              .get("messages", [])))

# 日语必须**一吐完就送**：日语段只占整条回复的前半，事件必须在那之前发出来，
# 否则「合成与中文生成并行」就是空的（等于退回整段串行）。
TEXT2 = "日语：おはよう。元気？|||中文：早上好。还好吗？"
ev2 = []
probe = {"n": 0, "ja_at": None}


def _on_char(i, _ch):
    probe["n"] = i + 1
    if probe["ja_at"] is None and any(k == "ja" for k, _ in ev2):
        probe["ja_at"] = probe["n"]


run_stream(TEXT2, events=ev2, on_char=_on_char)
# ★2026-10-08 第二十批 `rev64`：**流式**下「裸 `|||`」不再是分界判据（半截文本上判不准 ——
# 那正是「初次唤醒只合成第一句」的成因，见 §2e 的逐字流式守卫）⇒ 送出时刻从「`|||` 那一格」
# 挪到**紧随其后的「中文：」标签收齐那一刻**（人设格式里标签就贴着 `|||`，实际只晚几个字符；
# 此后仍与中文段的生成**并行**合成）。⇒ 「早」按**标签刚收齐**那一格钉。
_JA_AT_MAX = TEXT2.index("中文：") + 4      # 「中文：」最后一个字符的那次回调 + 1
check("★rev64：日语在「`|||` + 紧随的『中文：』标签」收齐那一刻送出（不是等整段回复写完）",
      probe["ja_at"] is not None and probe["ja_at"] <= _JA_AT_MAX,
      f"{probe} len={len(TEXT2)} max={_JA_AT_MAX}")
check("★rev64：送出时刻仍在整条回复的前 80%（合成与中文生成**并行**这条没丢）",
      probe["ja_at"] is not None and probe["ja_at"] < len(TEXT2) * 0.8,
      f"{probe} len={len(TEXT2)}")

# 模型没按人设、把中文写在前面：顺序要自动纠正，别把中文送进日语语音
out, ev, _ = run_stream("中文：早上好。还好吗？|||日语：おはよう。元気？")
check("中文在前时也能切出正确的日语（整段一次）",
      [p for k, p in ev if k == "ja"] == ["おはよう。元気？"], str(ev))
check("中文在前时界面拿到的是纯中文（不含日语）", out["zh"] == "早上好。还好吗？", str(out))

# 漏写间隔符：用「中文：」标签兜底，否则中文会被当成日语合成
out, ev, _ = run_stream("日语：おはよう。中文：早上好。")
check("漏写 ||| 时用「中文：」兜底切分",
      (out["zh"], out["ja"]) == ("早上好。", "おはよう。"), str(out))
check("兜底切分时日语同样整段一次送出",
      [p for k, p in ev if k == "ja"] == ["おはよう。"], str(ev))

# 只有日语：不能把整串当中文（也不该当日语）；由调用方决定兜底
out, ev, _ = run_stream("日语：おはよう。")
check("只有日语时 zh 为空（调用方据此提示，而不是把日语摆到界面上）",
      (out["zh"], out["ja"]) == ("", "おはよう。"), str(out))
check("只有日语时仍把日语整段送去合成",
      [p for k, p in ev if k == "ja"] == ["おはよう。"], str(ev))

# 模型完全没按人设、只输出中文：**别把中文当日语念**，交给调用方用中文兜底
out, ev, _ = run_stream("今天天气不错，出去走走吧。")
check("只输出中文时 ja 为空（不把中文送进日语语音模型）",
      out["ja"] == "" and out["zh"] == "今天天气不错，出去走走吧。", str(out))
check("只输出中文时不发 ja 事件（由调用方改用中文兜底合成）",
      all(k != "ja" for k, _ in ev), str([k for k, _ in ev]))

# 被 max_tokens 截断：不发 done，标记 truncated 交给调用方决定是否回退
out, ev, _ = run_stream("日语：おはよう。|||中文：早上好", finish="length")
check("截断时不发 done（避免先写了记录、又回退重来）",
      all(k != "done" for k, _ in ev), str([k for k, _ in ev]))
check("截断时 truncated 为 True", out.get("truncated") is True, str(out))


# ========== 2e. ★rev63：模型把 ||| 写进**同一语言各段之间**，日语不许只剩前半句 ==========
# 真机 bug「日语语音输出不完整」：`_SPLIT_REPLY_HINT` 让模型把同语言也分段写，模型实测会把
# `|||` 写在**日语各段之间**；旧写法「第一个 `|||` 就是语言分界」会把后半句日语整段丢掉
# （它还会漏进中文侧显示出来）。分界改看「**另一种语言的标签** / `|||` 后面是谁」。
_JA2 = "おはよう。\n今日は何をしましょうか？"
_ZH2 = "早上好。\n今天做点什么呢？"
_SPLIT_SHAPES = {
    "pipe_between_ja_lines":
        "日语：おはよう。|||今日は何をしましょうか？|||中文：早上好。|||今天做点什么呢？",
    "label_repeated_each_line":
        "日语：おはよう。\n日语：今日は何をしましょうか？|||中文：早上好。\n中文：今天做点什么呢？",
    "interleaved":
        "日语：おはよう。|||中文：早上好。|||日语：今日は何をしましょうか？|||中文：今天做点什么呢？",
    "zh_first_pipes":
        "中文：早上好。|||今天做点什么呢？|||日语：おはよう。|||今日は何をしましょうか？",
}
for _name, _raw in _SPLIT_SHAPES.items():
    _j2, _z2, _c2 = ai._stream_regions(_raw, ai.detect_order(_raw))
    check(f"★rev63/{_name}：两段日语**都在**（不再只剩前半句）",
          (_j2, _z2) == (_JA2, _ZH2), str((_j2, _z2)))
    check(f"★rev63/{_name}：非流式解析与流式**同一条口径**",
          ai._parse_zh_ja(_raw) == (_ZH2, _JA2), str(ai._parse_zh_ja(_raw)))
_leftover = [(ai._stream_regions(_r, ai.detect_order(_r))[0],
              ai._stream_regions(_r, ai.detect_order(_r))[1])
             for _r in _SPLIT_SHAPES.values()]
check("★rev63：`|||` 折成换行后**不留**竖线（竖线会显示到气泡里、也会被送进 TTS）",
      not [x for x in _leftover if "|" in x[0] or "|" in x[1]], str(_leftover))
check("★rev63：分段提示写死「||| 全篇只能出现一次」（模型照做的前提）",
      "只能出现一次" in ai._SPLIT_REPLY_HINT, ai._SPLIT_REPLY_HINT)

# ★★2026-10-08 第二十批 `rev64`：真机「**每次打开软件后的初次唤醒**，合成的语音只念了第一句」
# —— 首次那轮的 history 是**空的**，模型最容易把 `|||` 写在**同一语言各段之间**；而逐字流式
# （真机就是 1~4 字的小分块）下 `_lang_boundary` 那句「后面没有假名 ⇒ 这就是语言分界」是
# **否定判据**，`after` 只到第一个汉字（`今`）时就被认成界 ⇒ 日语只剩前半句（界面却是对的）。
# ⇒ 逐字喂进去，ja 事件也必须是**整段日语**。`interleaved` 形状**不在**这里测：交替写只有
# 收尾的 `_reclaim_labeled_lines` 才认得出来，本批只留一条 WARNING（见 `main.py` / docs/02 §40）。
for _name4, _raw4 in _SPLIT_SHAPES.items():
    if _name4 == "interleaved":
        continue
    _o4, _e4, _ = run_stream(_raw4, split_reply=True)
    _ja4 = [p for k, p in _e4 if k == "ja"]
    check(f"★★rev64/逐字流式/{_name4}：ja 事件是**整段日语**（不只第一句）",
          _ja4 == [_JA2], str(_ja4))
    check(f"★★rev64/逐字流式/{_name4}：返回值与收尾解析同口径",
          (_o4["zh"], _o4["ja"]) == (_ZH2, _JA2), str((_o4["zh"], _o4["ja"])))


# ========== 2f. ★rev63：整条流没有日语 ⇒ 补一次非流式请求 ==========
# 真机 bug「唤醒后输出的语音是中文」：模型没按人设吐日语时，旧代码直接改用**中文兜底
# 合成**（用户听到的就是「角色用中文说话」）。现在改成先补一次非流式请求（`chat_once`
# 自带「缺日语 ⇒ 附加格式要求重试」），补不到才落回中文兜底。
_ONCE_OK = "日语：きょうはいいてんきですね。|||中文：今天天气不错呢。"
_ONCE_CALL = {"n": 0, "calls": []}


class _OnceMsg:
    def __init__(self, c):
        self.content = c
        self.finish_reason = "stop"


class _OnceResp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _OnceMsg(c)})()]
        self.usage = None


class _TwoShapeClient:
    """流式那条吐**中文**（模型违规）；非流式那条吐正确的双语。"""

    def __init__(self, stream_text, once_text, sink):
        self._stream_text, self._once_text, self._sink = stream_text, once_text, sink
        self.chat = type("C", (), {"completions": self})()

    def create(self, **kw):
        self._sink.append(kw)
        if kw.get("stream"):
            return _FakeStream(self._stream_text, "stop", None)
        return _OnceResp(self._once_text)


def _run_two_shape(stream_text, once_text, **kw):
    calls, events = [], []
    orig = ai.OpenAI
    ai.OpenAI = lambda **kw2: _TwoShapeClient(stream_text, once_text, calls)
    try:
        out = ai.chat_stream({"api_key": "k", "base_url": "https://example.com/v1",
                              "model": "m"}, "p", [], "hi",
                             on_event=lambda k, p: events.append((k, p)), **kw)
    finally:
        ai.OpenAI = orig
    return out, events, calls


out, ev, calls = _run_two_shape("今天天气不错呢。", _ONCE_OK)
check("★rev63：整条流没有日语时，**补一次**请求（共 2 次，第二次不是流式）",
      len(calls) == 2 and calls[0].get("stream") is True
      and not calls[1].get("stream"), str([c.get("stream") for c in calls]))
check("★rev63：补回来以后本轮**仍然有日语**（语音不会是中文），ja 事件在 done 之前",
      out["ja"] == "きょうはいいてんきですね。"
      and [k for k, _ in ev] == ["ja", "done"], str((out, ev)))
check("★rev63：补请求时带的是**同一份**上下文（messages 与会话历史同源）",
      calls[1].get("messages") == calls[0].get("messages"), "两次请求的上下文不一致")
out, ev, calls = _run_two_shape("今天天气不错呢。", _ONCE_OK, zh_only=True)
check("★rev63：静音模式（zh_only）**不**补请求（本来就只要中文，别白烧 API）",
      len(calls) == 1 and out["ja"] == "" and out["zh"] == "今天天气不错呢。",
      str((len(calls), out)))
out, ev, calls = _run_two_shape("日语：おはよう。|||中文：早上好。", _ONCE_OK)
check("★rev63：**本来就有日语**时不补请求（默认路径逐位不变）",
      len(calls) == 1 and out["ja"] == "おはよう。", str((len(calls), out)))
out, ev, calls = _run_two_shape("今天天气不错呢。", _ONCE_OK, ja_retry_limit=0)
check("★首唤醒 ja_retry_limit=0：缺日语时**一次补请求都不发**，立即用中文收尾",
      len(calls) == 1 and out["zh"] == "今天天气不错呢。" and out["ja"] == ""
      and [k for k, _ in ev] == ["done"], str((len(calls), out, ev)))


# ========== 2g. ★rev65：日语语言闸门 + 最多补两次（共三次输出） ==========
# 真机 bug「合成出的语音没有实际意义（不是日语）」：模型把**中文**写进「日语：」那一槽，
# 而旧放行判据是「有平假名 **或** 段首写着『日语：』」—— 标签是模型自己写的 ⇒ 写了就一定
# 放行 ⇒ 整句中文被送进日语克隆 TTS（只合成出 1.18s 怪音）。
# `rev65` 把放行判据收成**只看文本本身**（`ai.ja_usable`）；拦下后补请求
# （`_JA_RETRY_LIMIT` 次 ⇒ 加上最初那次共 **三次输出**），三次仍拿不到合规日语就
# `ja=""`（**不出声**，界面提示由 `main.py` 给）。详见 `docs/02` §41。

# ---- 2g.1 `ja_usable`：三处共用的唯一判据（ai / main / tts）----
check("★rev65：`_JA_SHORT_EXEMPT_CHARS` = 4（用户口径：短句豁免 ≤4 字）",
      ai._JA_SHORT_EXEMPT_CHARS == 4, str(ai._JA_SHORT_EXEMPT_CHARS))
check("★rev65：有平假名 ⇒ 合规日语（正常路径一位不变）",
      ai.ja_usable("おはよう。") and ai.ja_usable("はい、そうです！"),
      "有平假名却被判不合规")
check("★rev65：≤4 字豁免（「はい！」「アリス」这种短到不可能是一句中文的）",
      all(ai.ja_usable(x) for x in ("はい！", "アリス", "え？", "アイス")),
      "短句豁免失效")
check("★rev65：5 字以上、无平假名的一律拒（整句中文 / 长片假名都拒）",
      not any(ai.ja_usable(x) for x in (
          "爱丽丝喜欢和老师一起玩的游戏哦。",   # 真机被误送进 TTS 的就是这种
          "今天天气不错呢。",
          "ビリビリピクシブ")),   # 长片假名（无平假名）同样拒
      "长中文被误放行")
check("★rev65：空串 / 纯空白 ⇒ 不合规（别把空串当短句放过）",
      not ai.ja_usable("") and not ai.ja_usable("  \n  "), "空串被放行")

_ZH_IN_JA_SLOT = ("日语：爱丽丝喜欢和老师一起玩的游戏哦。今天也很开心呢。"
                  "|||中文：爱丽丝喜欢和老师一起玩的游戏哦。今天也很开心呢。")
_out_g, _ev_g, _ = run_stream(_ZH_IN_JA_SLOT)
check("★rev65：**中文写进日语槽** ⇒ 流体不发 ja 事件（中文到不了日语 TTS）",
      [k for k, _ in _ev_g if k == "ja"] == [], str(_ev_g))
check("★rev65：拿不到合规日语 ⇒ 本轮 `ja` 置空（只显示中文，不出声）",
      _out_g["ja"] == "" and _ev_g[-1][1]["ja"] == "" and bool(_ev_g[-1][1]["zh"]),
      str((_out_g, _ev_g[-1])))

# ---- 2g.2 `_JA_RETRY_LIMIT`：最初 1 次 + 补 2 次 = 共三次输出 ----
check("★rev65：`_JA_RETRY_LIMIT` = 2", ai._JA_RETRY_LIMIT == 2, str(ai._JA_RETRY_LIMIT))

import logging as _logging  # noqa: E402

_once8 = {"calls": [], "logs": []}


def _stub_ok(_api, _persona, _history, _user_text, **kw):
    _once8["calls"].append(1)
    return {"zh": "今天天气不错呢。", "ja": "きょうはいいてんきですね。"}


def _stub_second(_api, _persona, _history, _user_text, **kw):
    _once8["calls"].append(1)
    if len(_once8["calls"]) < 2:
        return {"zh": "今天天气不错呢。", "ja": ""}
    return {"zh": "今天天气不错呢。", "ja": "きょうはいいてんきですね。"}


def _stub_never(_api, _persona, _history, _user_text, **kw):
    _once8["calls"].append(1)
    return {"zh": "今天天气不错呢。", "ja": ""}


def _stub_boom(_api, _persona, _history, _user_text, **kw):
    _once8["calls"].append(1)
    raise RuntimeError("网络断了")


class _Cap8(_logging.Handler):
    def emit(self, rec):
        _once8["logs"].append(rec.getMessage())


_cap8 = _Cap8()
_o_once8 = ai.chat_once
ai.LOG.addHandler(_cap8)
try:
    ai.chat_once = _stub_ok
    _o1, _e1, _ = run_stream("今天天气不错呢。")
    _n1 = len(_once8["calls"])

    _once8["calls"].clear()
    ai.chat_once = _stub_second
    _o2, _e2, _ = run_stream("今天天气不错呢。")
    _n2 = len(_once8["calls"])

    _once8["calls"].clear()
    _once8["logs"].clear()
    ai.chat_once = _stub_never
    _o3, _e3, _ = run_stream("今天天气不错呢。")
    _n3 = len(_once8["calls"])
    _log3 = list(_once8["logs"])

    _once8["calls"].clear()
    _once8["logs"].clear()
    ai.chat_once = _stub_boom
    _o4, _e4, _ = run_stream("今天天气不错呢。")
    _n4 = len(_once8["calls"])
    _log4 = list(_once8["logs"])
finally:
    ai.chat_once = _o_once8
    ai.LOG.removeHandler(_cap8)

check("★rev65：第一次补请求就拿回日语 ⇒ 采纳成对结果、发 ja 事件（只补一次）",
      _n1 == 1 and _o1["ja"] == "きょうはいいてんきですね。"
      and [k for k, _ in _e1] == ["ja", "done"], str((_n1, _o1, _e1)))
check("★rev65：第二次补请求才拿回日语 ⇒ 仍然出声（「最多两次」是上限，不是只补一次）",
      _n2 == 2 and _o2["ja"] == "きょうはいいてんきですね。"
      and [k for k, _ in _e2] == ["ja", "done"], str((_n2, _o2, _e2)))
check("★rev65：两次都拿不到 ⇒ 恰好补 `_JA_RETRY_LIMIT`(=2) 次就停、ja 置空、中文照常出",
      _n3 == ai._JA_RETRY_LIMIT == 2 and _o3["ja"] == ""
      and _o3["zh"] == "今天天气不错呢。" and [k for k, _ in _e3] == ["done"],
      str((_n3, _o3, _e3)))
check("★rev65：三次都失败要留一条 WARNING（真机可查）",
      any("三次输出都没有合规日语" in m for m in _log3), str(_log3))
check("★rev65：补请求抛异常（网络 / 额度）不吞掉中文，也照样补满两次",
      _n4 == 2 and _o4["zh"] == "今天天气不错呢。" and _o4["ja"] == "",
      str((_n4, _o4)))
check("★rev65：补请求失败也要留痕（别静默）",
      any("补请求失败" in m for m in _log4), str(_log4))


# ========== 3. ApiPanel：添加 / 编辑 / 切换 ==========
print("== 3. ApiPanel 添加/编辑/切换 ==")
from PySide6.QtWidgets import QApplication  # noqa: E402

from app import gui  # noqa: E402

qapp = QApplication.instance() or QApplication(sys.argv)

tmp_cfg.write_text(json.dumps({"apis": [], "current_api": ""}), encoding="utf-8")
cfg = cfgmod.load_config()
panel = gui.ApiPanel(cfg)
check("空列表时下拉菜单无项", panel.api_combo.count() == 0, str(panel.api_combo.count()))
check("★本页操作的就是「当前角色」那一份（_role_key 固定在进来时的角色）",
      panel._role_key == "alice", panel._role_key)
check("★★「配置哪个角色」那行已删（2026-10-02 用户点二：页内不切角色）",
      not hasattr(panel, "role_combo")
      and all("配置哪个角色" != w.text() for w in panel.findChildren(gui.QLabel)))
check("★「当前 API」标题在（2026-10-02 用户口径：原来的「当前使用的 API」改短），"
      "且背景**显式透明**（面板级 `QWidget{background:#FFFFFF}` 会把它染成一条白带，"
      "卡片其实是 #F6FAFF）",
      panel._cur_head.text() == "当前 API"
      and "background:transparent" in panel._cur_head.styleSheet().replace(" ", ""),
      "%r / %r" % (panel._cur_head.text(), panel._cur_head.styleSheet()))
check("★「管理 API」标题旁有问号说明按钮（圆圈框住问号）",
      panel.help_btn.text() == "?" and panel.help_btn.width() == panel.help_btn.height()
      and panel.help_btn.width() == gui.ApiPanel.HELP_D, str(panel.help_btn.size()))
_current_card = panel.findChild(gui.SquircleFrame, "card")
check("管理 API『当前 API』表单卡 / 信息框连续曲率记录值仍为 12px（不随列表 / 分组卡放大）",
      _current_card is not None and float(_current_card._surface_radius) == 12.0
      and float(panel.api_info_label._surface_radius) == 12.0,
      str((getattr(_current_card, "_surface_radius", None),
           panel.api_info_label._surface_radius)))


def _inside_page(w):
    """w 是不是「整页」内容容器（`_scroll.widget()`）的后代。"""
    page = panel._scroll.widget()
    while w is not None:
        if w is page:
            return True
        w = w.parent()
    return False


check("★★整页滚动（2026-10-02 用户点三）：页面里只有一个滚动区，标题 / 当前 API 卡片 / "
      "列表 / 提示全在它里面（原来只有「已有 API」那一段能滑）",
      len(panel.findChildren(gui.QScrollArea)) == 1
      and _inside_page(panel.help_btn) and _inside_page(panel._cur_head)
      and _inside_page(panel._list_container) and _inside_page(panel._msg_label))


# ---- ★★像素级回归守卫（2026-10-02 用户报「当前 API 那条底色不统一」+ 按钮看不见）----
# 这一条**必须抓像素**，样式表断言兜不住：真因是 `page` 上那句
# `setStyleSheet("background:transparent;")` —— Qt 的规矩是「样式表设在某个控件上 ⇒ 对
# 它自己、以及**它的全部子孙**生效」，于是卡片 `QFrame#card{#F6FAFF}` 被压成白的、
# 主按钮 `QPushButton{#378ADD}` 成了「白底白字」（**整个按钮看不见**）。
# ★★而 `_apply_style` 里那条 `QFrame#card { background:#F6FAFF; ... }` **还好端端写着**
#   —— 它只是**不生效**而已 ⇒ 任何"样式表里有这句吗"的断言都会绿。唯一能守住的是像素。
def _px(w, x, y):
    """抓控件上某个**设备无关坐标**的 RGB 名字（离屏也能抓：`grab()` 不要求控件真的显示）。

    ★`devicePixelRatio` 在 offscreen 平台是 1，但真机上可能是 2 —— 老实乘上去，
      不然采样点会落在控件外（拿到的是一坨背景色，表现为"偶发红"）。
    """
    pm = w.grab()
    dpr = float(pm.devicePixelRatio() or 1.0)
    img = pm.toImage()
    x = min(max(int(x * dpr), 0), img.width() - 1)
    y = min(max(int(y * dpr), 0), img.height() - 1)
    return img.pixelColor(x, y).name().upper()


panel.resize(860, 620)          # 给个真尺寸：`grab()` 抓的是控件的实际渲染
panel.show()
for _ in range(3):
    qapp.processEvents()

_cur_card = panel.findChild(gui.QFrame, "card")
check("★★`page` 上**没有**样式表（那句 `background:transparent` 会把整棵子树的底色压平，"
      "是本批「卡片变白 + 按钮隐形」的唯一真因；重设面板样式 / 挪到最后 / 改写成 "
      "`QWidget{background:transparent}` **都无效**）",
      panel._scroll.widget().styleSheet() == "", repr(panel._scroll.widget().styleSheet()))
check("★★卡片留白真的是 #F6FAFF（**H213S4B100**，design.md §1 的输入框淡蓝）"
      "—— 被压成 transparent 时它抓出来是 **#000000**（离屏抓图里透明区就是黑的），"
      "而样式表断言照样绿",
      _px(_cur_card, 6, _cur_card.height() // 2) == "#F6FAFF",
      _px(_cur_card, 6, _cur_card.height() // 2))
check("★★「添加 API」主按钮真的是 #378ADD —— 被压成 transparent 时它是 **#000000**"
      "（离屏抓图里透明区是黑的；真机上则是「白底 + 白字」= **整个按钮看不见**），"
      "而且不报错",
      _px(panel.add_api_btn, 5, panel.add_api_btn.height() // 2) == "#378ADD",
      _px(panel.add_api_btn, 5, panel.add_api_btn.height() // 2))
check("★面板底色仍是白（卡片能看出淡蓝的对照）",
      _px(panel, 2, 2) == "#FFFFFF", _px(panel, 2, 2))
panel.hide()


class FakeForm:
    """替身：绕过真实弹窗，只验证 ApiPanel 的数据流。"""
    next_values = {}
    next_confirm = True
    last_title = None
    last_fields = None

    def __init__(self, title, fields, parent=None):
        FakeForm.last_title = title
        FakeForm.last_fields = fields
        self.fields = fields
        self.confirm_btn = object()          # 模拟按钮对象

    def exec(self):
        return 1

    def confirmed(self):
        return FakeForm.next_confirm

    def get(self, attr):
        return FakeForm.next_values.get(attr, "")


_gui_form = gui.ApiFormDialog
gui.ApiFormDialog = FakeForm

# --- 添加 1：DeepSeek 默认 ---
FakeForm.next_confirm = True
FakeForm.next_values = {"name": "爱丽丝", "api_key": "sk-alice",
                        "base_url": "", "model": ""}
panel._add_api()
check("添加成功（不再 AttributeError）",
      len(cfg["apis"]["alice"]) == 1 and cfg["apis"]["alice"][0]["name"] == "爱丽丝",
      str(cfg["apis"]))
check("★只加进了当前编辑的那个角色，另一个角色一份都没有",
      cfg["apis"]["ellen"] == [], str(cfg["apis"]["ellen"]))
check("添加对话框标题为「添加 API」", FakeForm.last_title == "添加 API", str(FakeForm.last_title))
check("空白 base_url/model 回退默认",
      cfg["apis"]["alice"][0]["base_url"] == cfgmod.DEFAULT_BASE_URL
      and cfg["apis"]["alice"][0]["model"] == "deepseek-flash", str(cfg["apis"]["alice"][0]))
check("新添加的成为**该角色**的当前 API",
      cfg["current_api"]["alice"] == "爱丽丝", str(cfg["current_api"]))
check("★ellen 的「当前 API」没被顺手改掉（独立列表的底线）",
      cfg["current_api"]["ellen"] == "", str(cfg["current_api"]))
check("下拉菜单同步 1 项", panel.api_combo.count() == 1, str(panel.api_combo.count()))

# --- 添加 2：自定义服务与模型 ---
FakeForm.next_values = {"name": "Kimi", "api_key": "sk-kimi",
                        "base_url": "https://api.moonshot.cn/v1", "model": "moonshot-v1-8k"}
panel._add_api()
check("可添加第二个 API", len(cfg["apis"]["alice"]) == 2, str(cfg["apis"]))
check("第二个 API 保留自定义端点",
      cfg["apis"]["alice"][1]["base_url"] == "https://api.moonshot.cn/v1"
      and cfg["apis"]["alice"][1]["model"] == "moonshot-v1-8k", str(cfg["apis"]["alice"][1]))
check("当前 API 切到新添加的", cfg["current_api"]["alice"] == "Kimi", str(cfg["current_api"]))

# --- 重名：应被拒绝 ---
FakeForm.next_values = {"name": "Kimi", "api_key": "sk-dup",
                        "base_url": "", "model": ""}
panel._add_api()
check("重名被拒绝", len(cfg["apis"]["alice"]) == 2, str(cfg["apis"]))

# --- 缺 key：应被拒绝 ---
FakeForm.next_values = {"name": "缺key", "api_key": "", "base_url": "", "model": ""}
panel._add_api()
check("缺 API Key 被拒绝", len(cfg["apis"]["alice"]) == 2, str(cfg["apis"]))

# --- 取消：不应新增 ---
FakeForm.next_confirm = False
FakeForm.next_values = {"name": "取消的", "api_key": "sk-x", "base_url": "", "model": ""}
panel._add_api()
check("取消添加不产生新条目", len(cfg["apis"]["alice"]) == 2, str(cfg["apis"]))
FakeForm.next_confirm = True

# --- 下拉切换：切走旧 API，当前 API 立即变为新选中的 ---
panel.api_combo.setCurrentIndex(0)          # 0 → 爱丽丝
qapp.processEvents()
check("下拉切换后 current_api[alice] == 爱丽丝",
      cfg["current_api"]["alice"] == "爱丽丝", str(cfg["current_api"]))
check("被切走的 API 仍保留在列表（仅停用不删除）",
      [a["name"] for a in cfg["apis"]["alice"]] == ["爱丽丝", "Kimi"], str(cfg["apis"]))
check("切换已持久化到磁盘",
      json.loads(tmp_cfg.read_text(encoding="utf-8"))["current_api"]["alice"] == "爱丽丝")

# --- 编辑：改模型名 ---
entry = cfg["apis"]["alice"][1]
FakeForm.next_values = {"name": "Kimi", "base_url": "https://api.moonshot.cn/v1",
                        "model": "moonshot-v1-32k"}
panel._edit_row(entry, None)
check("编辑对话框标题为「编辑 API」", FakeForm.last_title == "编辑 API", str(FakeForm.last_title))
check("编辑改掉模型名", entry["model"] == "moonshot-v1-32k", entry["model"])
check("编辑不丢失 base_url", entry["base_url"] == "https://api.moonshot.cn/v1", entry["base_url"])

# --- 编辑改名：若改的是当前 API，current_api 跟随 ---
cur = cfg["current_api"]["alice"]
cur_entry = next(a for a in cfg["apis"]["alice"] if a["name"] == cur)
FakeForm.next_values = {"name": cur + "改", "base_url": cur_entry["base_url"],
                        "model": cur_entry["model"]}
panel._edit_row(cur_entry, None)
check("改名后 current_api 跟随",
      cfg["current_api"]["alice"] == cur + "改", str(cfg["current_api"]))

# --- 编辑重名：应被拒绝 ---
names_before = [a["name"] for a in cfg["apis"]["alice"]]
FakeForm.next_values = {"name": names_before[0], "base_url": "", "model": "x"}
panel._edit_row(cfg["apis"]["alice"][1], None)
check("编辑重名被拒绝",
      [a["name"] for a in cfg["apis"]["alice"]] == names_before, str(cfg["apis"]))

gui.ApiFormDialog = _gui_form

# --- ★每个角色的列表互相独立（2026-10-02 用户点一）---
#   页内已经没有「配置哪个角色」了 ⇒ 另一位角色由**另一个面板实例**来验
#   （`_role_key` 固定在构造时；等艾莲能切了，打开这一页的人会换成她）。
FakeForm.next_confirm = True
FakeForm.next_values = {"name": "艾莲的key", "api_key": "sk-alice-again",
                        "base_url": "", "model": ""}
gui.ApiFormDialog = FakeForm
panel_e = gui.ApiPanel(cfg)
panel_e._role_key = "ellen"                  # 等价于「打开这一页时当前角色是艾莲」
panel_e.refresh()
check("★切到艾莲后列表是空的下拉（说明换的是另一份列表）",
      panel_e.api_combo.count() == 0, str(panel_e.api_combo.count()))
panel_e._add_api()
check("★给艾莲加 API：落在 ellen 名下",
      [a["name"] for a in cfg["apis"]["ellen"]] == ["艾莲的key"], str(cfg["apis"]))
check("★爱丽丝那一份一个字节都没动",
      [a["name"] for a in cfg["apis"]["alice"]] == ["爱丽丝改", "Kimi"],
      str(cfg["apis"]["alice"]))
check("★同一个 key 值可以在两个角色下各存一份（命名各自独立）",
      cfg["apis"]["ellen"][0]["api_key"] == "sk-alice-again")

# --- ★删掉艾莲的那份，爱丽丝的不受影响 ---
_e_entry = cfg["apis"]["ellen"][0]
panel_e._delete(_e_entry)
check("★删掉艾莲的 API ⇒ 爱丽丝那一份仍然原样",
      cfg["apis"]["ellen"] == []
      and [a["name"] for a in cfg["apis"]["alice"]] == ["爱丽丝改", "Kimi"],
      str(cfg["apis"]))
check("★删除后「当前 API」回落到该角色列表里的第一个（这里是空串）",
      cfg["current_api"]["ellen"] == "", str(cfg["current_api"]))
check("★爱丽丝的当前 API 仍指着她自己那一个",
      cfg["current_api"]["alice"] == "爱丽丝改", str(cfg["current_api"]))
panel_e.deleteLater()
gui.ApiFormDialog = _gui_form                # ★用完全部替身，还回去（第 4 段要用真弹窗）

# --- ★行为：内容超出窗口高度时**整页**可滑（2026-10-02 用户点三）---
from PySide6.QtCore import QCoreApplication, QEvent  # noqa: E402

panel.resize(460, 240)
panel.show()
for _ in range(3):
    qapp.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
_bar = panel._scroll.verticalScrollBar()
check("★内容超出窗口高度时出现滚动区间", _bar.maximum() > 0, str(_bar.maximum()))
_bar.setValue(_bar.maximum())
qapp.processEvents()
check("★拉到底时页面**顶部**（标题旁那个 ?）确实滚出了视野 —— 滚的是整页，不只是列表",
      panel.help_btn.mapTo(panel._scroll.viewport(),
                           panel.help_btn.rect().topLeft()).y() < 0,
      str(panel.help_btn.mapTo(panel._scroll.viewport(),
                               panel.help_btn.rect().topLeft()).y()))
panel.resize(460, 900)                       # 还回去，别影响后面的段落
for _ in range(2):
    qapp.processEvents()
check("★窗口够高时不需要滚动（区间归零）",
      panel._scroll.verticalScrollBar().maximum() == 0,
      str(panel._scroll.verticalScrollBar().maximum()))
panel.hide()


# ========== 4. 真实对话框结构（防回归） ==========
# 2026-09-17：用户报「添加 / 编辑 API 的弹窗不符合规范」—— 旧实现是 QMessageBox（系统标题栏 +
# 自带按钮布局，QSS 管不到，取消按钮跟着确认一起变蓝底）。这里把「必须是自绘卡片弹窗」钉死。
print("== 4. ApiFormDialog 结构 ==")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QFrame, QMessageBox, QPushButton  # noqa: E402

dlg = gui.ApiFormDialog("测试", [
    ("name", "名称：", "ph", "初值", False),
    ("api_key", "Key：", "sk-...", "", True),
])
check("有 confirm_btn 属性", hasattr(dlg, "confirm_btn"))
check("未点击时 confirmed() 为 False", dlg.confirmed() is False)
check("get() 读回初始值", dlg.get("name") == "初值", dlg.get("name"))
check("不是 QMessageBox（没有 clickedButton / addButton 那套旧 API）",
      not isinstance(dlg, QMessageBox) and not hasattr(dlg, "clickedButton"))
check("是 QDialog（与确认 / 输入弹窗同族）", isinstance(dlg, gui.QDialog))
check("无边框 + 透明底（自绘卡片的前提）",
      bool(dlg.windowFlags() & Qt.FramelessWindowHint) and dlg.testAttribute(Qt.WA_TranslucentBackground),
      str(dlg.windowFlags()))
check("宽度固定 360px", dlg.width() == 360, str(dlg.width()))
check("卡片是 #confirmCard（16px 圆角 + 淡蓝边框）",
      dlg.findChild(QFrame, "confirmCard") is not None
      and "QFrame#confirmCard { background:#FFFFFF; border:1px solid #E6F1FB; border-radius:16px; }"
      in dlg.styleSheet())
_cancel = dlg.findChild(QPushButton, "cancelBtn")
_confirm = dlg.findChild(QPushButton, "confirmBtn")
check("取消 / 确认两个按钮都在，且各自 88×34",
      _cancel is not None and _confirm is not None
      and (_cancel.width(), _cancel.height()) == gui.ApiFormDialog.BTN_SIZE
      and (_confirm.width(), _confirm.height()) == gui.ApiFormDialog.BTN_SIZE,
      f"{_cancel} {_confirm}")
check("confirm_btn 就是卡片里的确认按钮", dlg.confirm_btn is _confirm)
check("取消是灰边、确认是蓝底（不再两个都是蓝底）",
      "color:#64748B" in dlg.styleSheet() and "border:1px solid #CBD5E1" in dlg.styleSheet()
      and "background:#378ADD" in dlg.styleSheet())
check("输入框不写死最小宽（旧 bug：min-width 把 360px 卡片撑破）",
      "min-width" not in dlg.styleSheet(), dlg.styleSheet())
check("密码字段走 Password 回显", dlg.edits["api_key"].echoMode() == gui.QLineEdit.Password)
check("标签独占一行时去掉尾冒号",
      dlg.findChildren(gui.QLabel)[1].text() == "名称",
      dlg.findChildren(gui.QLabel)[1].text())
check("字段数与 fields 数一致", len(dlg.edits) == 2, str(list(dlg.edits)))
dlg.accept()
check("accept 后 confirmed() 为 True", dlg.confirmed() is True)
dlg.deleteLater()

# 回车 = 确认（不弹真窗口，用 QTest 往输入框发一个 Return）
dlg_ret = gui.ApiFormDialog("回车", [("name", "名称：", "ph", "初值", False)])
dlg_ret.show()
qapp.processEvents()
QTest.keyClick(dlg_ret.edits["name"], Qt.Key_Return)
qapp.processEvents()
check("输入框回车 = 确认", dlg_ret.confirmed() is True, str(dlg_ret.result()))
dlg_ret.deleteLater()


# 三个弹窗必须共用同一张皮肤（防有人只改其中一个，慢慢分叉）
def _rule(sheet, selector):
    """从样式表里取出某个选择器的声明体（按片段匹配，够用且不依赖 QSS 解析）。"""
    for chunk in sheet.split("}"):
        if selector in chunk:
            return chunk.split("{", 1)[1].strip()
    return ""


_dialogs = [
    gui.ConfirmDialog(None, "x"),
    gui.InputDialog(None, "标题", "标签", ""),
    gui.ApiFormDialog("标题", [("name", "名称：", "ph", "", False)]),
]
_cards = {_rule(d.styleSheet(), "QFrame#confirmCard") for d in _dialogs}
_cancels = {_rule(d.styleSheet(), "QPushButton#cancelBtn {") for d in _dialogs}
_confirms = {_rule(d.styleSheet(), "QPushButton#confirmBtn {") for d in _dialogs}
check("三个弹窗共用同一张卡片皮肤",
      len(_cards) == 1 and "border-radius:16px" in sorted(_cards)[0], str(sorted(_cards)))
check("三个弹窗的「取消」同为灰边",
      len(_cancels) == 1 and "#CBD5E1" in sorted(_cancels)[0], str(sorted(_cancels)))
check("三个弹窗的「确认」同为蓝底",
      len(_confirms) == 1 and "#378ADD" in sorted(_confirms)[0], str(sorted(_confirms)))
for _d in _dialogs:
    _d.deleteLater()


# ========== 4b. 「接口地址 / 模型名」可编辑下拉 + 联动（rev50）==========
# 用户口径（2026-10-02）：「添加API里的接口地址和模型这两项需要能通过下拉条选择」，
# 并明确「**保留手输**」（下拉可编辑）、「接口地址默认为 deepseek」、
# 「模型的下拉条…根据接口地址的不同选择来进行匹配替换」。
print("== 4b. 接口地址 / 模型名 下拉 ==")
from app import providers  # noqa: E402

check("★第一家就是 DeepSeek，地址 = `config.DEFAULT_BASE_URL`（两处各写一份 ⇒ 改一处漏一处）",
      providers.PROVIDERS[0]["name"] == "DeepSeek"
      and providers.PROVIDERS[0]["base_url"] == cfgmod.DEFAULT_BASE_URL,
      str(providers.PROVIDERS[0]))
check("★`config.DEFAULT_MODEL` 就是 DeepSeek 清单的第一个（= 什么地址都不改时的默认选中）",
      providers.PROVIDERS[0]["models"][0] == cfgmod.DEFAULT_MODEL,
      f"{providers.PROVIDERS[0]['models']} vs {cfgmod.DEFAULT_MODEL}")
check("六家都在，且顺序就是用户口径的写法",
      [p["name"] for p in providers.PROVIDERS]
      == ["DeepSeek", "千问 Qwen", "豆包 Doubao", "GLM", "Kimi", "OpenAI"],
      str([p["name"] for p in providers.PROVIDERS]))
check("每家都有 http 地址 + 非空模型清单（空清单 ⇒ 点开下拉是一片空白）",
      all(p["base_url"].startswith("http") and p["models"] for p in providers.PROVIDERS),
      str([(p["name"], len(p["models"])) for p in providers.PROVIDERS]))
check("★已下线的旧模型名不许出现（deepseek-chat / -reasoner 2026-07-24 已停用，放进去=一点就报错）",
      not [m for p in providers.PROVIDERS for m in p["models"]
           if m in ("deepseek-chat", "deepseek-reasoner")],
      str([m for p in providers.PROVIDERS for m in p["models"]]))
check("★地址剥壳：显示文本能还原成纯地址；手输的原文原样返回",
      providers.base_url_of("DeepSeek · https://api.deepseek.com") == "https://api.deepseek.com"
      and providers.base_url_of("http://10.0.0.5:8000/v1") == "http://10.0.0.5:8000/v1")
check("★★自定义地址查不到一家 ⇒ 返回**空**（调用方据此「什么都不做」，绝不能清掉用户的模型名）",
      providers.models_for("http://10.0.0.5:8000/v1") == []
      and providers.models_for("https://api.deepseek.com/") == ["deepseek-flash", "deepseek-v4-pro"],
      str(providers.models_for("http://10.0.0.5:8000/v1")))
check("★`name_for`（rev51 前缀用）：表里 ⇒ 服务商名；表外 / 空 ⇒ **空串**"
      "（空串 ⇒ 前缀整段消失，**不能**退回成地址本身，那看着像输入框坏了）",
      providers.name_for("https://api.deepseek.com/") == "DeepSeek"
      and providers.name_for("https://api.moonshot.cn/v1") == "Kimi"
      and providers.name_for("http://10.0.0.5:8000/v1") == ""
      and providers.name_for("") == "",
      f"{providers.name_for('https://api.deepseek.com/')!r} / "
      f"{providers.name_for('http://10.0.0.5:8000/v1')!r} / {providers.name_for('')!r}")

_dlg5 = gui.ApiFormDialog("添加 API", [
    ("name", "AI 名称：", "例如：爱丽丝", "", False),
    ("api_key", "API Key：", "sk-...", "", True),
    ("base_url", "接口地址：", "", cfgmod.DEFAULT_BASE_URL, False, providers.address_items()),
    ("model", "模型名：", "", cfgmod.DEFAULT_MODEL, False, []),
])
_dlg5.show()
qapp.processEvents()
_b5, _m5 = _dlg5.edits["base_url"], _dlg5.edits["model"]
check("接口地址 / 模型名 都成了**可编辑下拉**（能选，也能手输 —— 用户明确要保留手输）",
      isinstance(_b5, gui.QComboBox) and _b5.isEditable()
      and isinstance(_m5, gui.QComboBox) and _m5.isEditable())
check("★地址下拉 6 家、**候选项**显示成「服务商名 · 地址」（那是给人挑的）、默认落到 DeepSeek",
      _b5.count() == 6
      and _b5.itemText(0) == "DeepSeek · https://api.deepseek.com"
      and _b5.currentText() == "https://api.deepseek.com",
      f"{_b5.count()} 项 / item0={_b5.itemText(0)!r} / cur={_b5.currentText()!r}")
check("★★可编辑下拉的**编辑区够宽** —— `QComboBox::drop-down` 自己就占 30px，"
      "`padding-right` 若再留 30px 就是**叠加占两份**（实测只剩 236px），长地址被裁得更狠",
      _b5.lineEdit().width() >= _b5.width() - 60,
      f"lineEdit={_b5.lineEdit().width()} / combo={_b5.width()}")
check("★初值把光标停在**最前面**（光标停末尾时编辑框会滚去显示尾部，服务商名整段被切）",
      _b5.lineEdit().cursorPosition() == 0, str(_b5.lineEdit().cursorPosition()))
check("★★**两个下拉都不许挂 tooltip**（2026-10-03 用户报「鼠标悬停在文本框内会出现纯黑色弹窗，"
      "需要移除」—— 本机原生 tooltip 会被渲染成一条黑条，见 `_ToolTip` 类文档）",
      _b5.toolTip() == "" and _m5.toolTip() == "",
      f"base_url={_b5.toolTip()!r} / model={_m5.toolTip()!r}")

# ---- rev51：接口地址那一行的「只读前缀」（2026-10-03 用户口径）----
check("★★接口地址那一行是 `PrefixComboBox`（不是普通下拉）—— 用户口径是「·」及其之前的内容不可编辑",
      isinstance(_b5, gui.PrefixComboBox) and not isinstance(_m5, gui.PrefixComboBox),
      f"{type(_b5).__name__} / {type(_m5).__name__}")
check("★★前缀 label 挂在**编辑框内**（`parent` 就是 `lineEdit`）⇒ 鼠标落不到那段文字上，"
      "「不可编辑」是**结构上**成立的，不靠事件过滤器去挡键盘 / 退格 / 全选 / 粘贴 / 拖选",
      _b5._prefix_lbl is not None and _b5._prefix_lbl.parent() is _b5.lineEdit(),
      str(type(_b5._prefix_lbl.parent()).__name__ if _b5._prefix_lbl is not None else None))
check("★前缀内容 = 「服务商名 ·」（含那个中点），**不是**塞在编辑框文本里的",
      _b5.prefix_text() == "DeepSeek · " and "·" not in _b5.currentText(),
      f"{_b5.prefix_text()!r} / {_b5.currentText()!r}")
check("★前缀**真的看得见** —— `parent` **已显示**时新建的子控件默认是**隐藏**的，不显式"
      "`show()` 就永远看不见（不报错、只能查 `isVisible()`；★构造那条路径下 label 建得早、"
      "父控件显出来时会把它一并带出来，所以它单独证不了 `show()` —— 真正非它不可的是下面"
      "「运行期切 editable」那条路径）",
      _b5._prefix_lbl.isVisible() and _b5._prefix_lbl.width() > 0,
      f"{_b5._prefix_lbl.isVisible()} / {_b5._prefix_lbl.size()}")
check("★★编辑框要按前缀宽度**让位**（`textMargins().left` ≥ label 宽）—— 少了它网址会压在字上",
      _b5.lineEdit().textMargins().left() >= _b5._prefix_lbl.width() > 0,
      f"margins={_b5.lineEdit().textMargins().left()} / lbl={_b5._prefix_lbl.width()}")
check("★前缀 label 默认就**吃鼠标事件**（别设成穿透 —— 那样点击会落回编辑框、光标跑进前缀区）",
      not _b5._prefix_lbl.testAttribute(gui.Qt.WA_TransparentForMouseEvents))
_b5.resize(_b5.width() + 1, _b5.height())       # ★强制走一次 resizeEvent（当初把前缀叠三次的那条路）
qapp.processEvents()
check("★★前缀**只在值变时刷一次** —— resize / show 重排只能刷新几何，"
      "若把 `prefix_text()` 的结果喂回 `_apply_prefix` 就会越叠越长（实测「DeepSeek ·  ·  · 」）",
      _b5.prefix_text() == "DeepSeek · " and _b5.prefix_text().count("·") == 1,
      repr(_b5.prefix_text()))
# ★★样式表断言会**假绿**（被祖先样式压平的规则"还写着、只是不生效"）⇒ 这类改动必须抓像素。
#   本坑（编辑框文字色）正是"QSS 写着 color、实际吃系统调色板"⇒ 深色主题下浅底白字。
#   ★★★**必须抓「整张弹窗」`_dlg5.grab()`，不能抓编辑框自己** —— 编辑框是
#   `background:transparent`，单独 `grab()` 时背景在 offscreen 下渲染成**深色**，底色噪声
#   盖过文字（实测真样子 `#334155`→1856、显式白字 `#FFFFFF`→**1586**，阈值 20 ⇒ **两个都过**
#   = 假绿）；抓弹窗才会把文字合成到真实的浅色卡片底上（实测 **270 / 0** ⇒ 分得开）。
_le5 = _b5.lineEdit()
_tl5 = _le5.mapTo(_dlg5, gui.QPoint(0, 0))
_x05 = _tl5.x() + _le5.textMargins().left()
_img = _dlg5.grab().toImage()
_dark = sum(1 for _x in range(_x05, min(_x05 + 160, _tl5.x() + _le5.width()))
            for _y in range(_tl5.y(), _tl5.y() + _le5.height())
            if (_c := _img.pixelColor(_x, _y)).red() < 170
            and _c.green() < 180 and _c.blue() < 190)
check("★★文字**真的画出来了**（抓像素：弹窗里这段网址的深色笔画数 > 0）—— 只查 `color` 断言"
      "挡不住「浅底白字」，这条才挡得住（2026-10-03 实测：构造期设的色会被弹窗样式表吃掉）",
      _dark > 20, f"深色像素 = {_dark}")

# ★★`lineEdit()` 是 Qt 随 editable 开关**新建 / 销毁**的 ⇒ 运行期关掉再打开时：
#   ① 前缀 label 挂在**旧**编辑框下、会跟着消失 ⇒ 不补一次 `_apply_prefix` 前缀就一直空着；
#   ② Qt 重建 `lineEdit()` 时会把**候选项整行**（「名 · 地址」）塞进去，而且**不发
#      `currentTextChanged`** ⇒ 不主动剥壳，界面上就留着带前缀的脏文本（用户在地址行手改过
#      再确认时，"名 · 地址"整行差点原样存进配置）。
#   ★这条路径同时是 `_ensure_label()` 里那句 `show()` **非有不可**的唯一入口 —— 此刻父控件
#     **已经显示**，新建的子控件默认隐藏，不 `show()` 就永远看不见（探针实测）。
_b5.setEditable(False)
_b5.setEditable(True)
qapp.processEvents()
check("★★运行期切一次 editable（关掉再打开）⇒ 编辑框里仍是**纯网址**、前缀当场重建且可见",
      _b5.currentText() == cfgmod.DEFAULT_BASE_URL
      and _dlg5.get("base_url") == cfgmod.DEFAULT_BASE_URL
      and _b5.prefix_text() == "DeepSeek · "
      and _b5._prefix_lbl is not None and _b5._prefix_lbl.isVisible(),
      f"cur={_b5.currentText()!r} / {_b5.prefix_text()!r} / "
      f"{None if _b5._prefix_lbl is None else _b5._prefix_lbl.isVisible()}")
check("★★`get('base_url')` 必须吐**纯地址** —— 显示文本带「名 · 」前缀，"
      "存进 config 后 `ai.py` 直接拿它拼 `/chat/completions` ⇒ 请求全挂（且不报错）",
      _dlg5.get("base_url") == cfgmod.DEFAULT_BASE_URL, repr(_dlg5.get("base_url")))
check("★默认模型 = deepseek-flash，清单就是 DeepSeek 那两个",
      _m5.currentText() == "deepseek-flash"
      and [_m5.itemText(i) for i in range(_m5.count())] == ["deepseek-flash", "deepseek-v4-pro"],
      f"{_m5.currentText()!r} / {[_m5.itemText(i) for i in range(_m5.count())]}")
check("★★下拉设了 `NoInsert` —— 否则「回车 = 确认」那一击会把编辑框里的字**插进候选项**"
      "（越用越脏，而且存不下来、下次开又没了，最难查）",
      _b5.insertPolicy() == gui.QComboBox.NoInsert, str(_b5.insertPolicy()))
check("api_key 仍是普通文本框（只有地址/模型两项变下拉）",
      isinstance(_dlg5.edits["api_key"], gui.QLineEdit)
      and isinstance(_dlg5.edits["name"], gui.QLineEdit))

_b5.setCurrentIndex(_b5.findText(providers.label_for("https://api.moonshot.cn/v1")))
qapp.processEvents()
check("★★换地址 ⇒ 模型清单**当场换掉**（用户口径「根据接口地址的不同选择来进行匹配替换」）",
      [_m5.itemText(i) for i in range(_m5.count())]
      == ["kimi-k2.5", "kimi-k2-0905-preview", "moonshot-v1-128k"]
      and _m5.currentText() == "kimi-k2.5",
      f"{[_m5.itemText(i) for i in range(_m5.count())]} / {_m5.currentText()!r}")
check("★换地址后 `get()` 跟着走（不是还吐旧地址）",
      _dlg5.get("base_url") == "https://api.moonshot.cn/v1", repr(_dlg5.get("base_url")))

_m5.setCurrentText("my-own-model")
_items5 = [_m5.itemText(i) for i in range(_m5.count())]
_b5.lineEdit().setText("http://10.0.0.5:8000/v1")     # 走真实的手输路径（编辑框直接改字）
qapp.processEvents()
check("★手输自定义地址 ⇒ 模型候选项**原样不动**（不能把用户自己那份清单清空）",
      [_m5.itemText(i) for i in range(_m5.count())] == _items5, str(_items5))
check("★★手输地址后 `get('base_url')` 必须是**手输的那串** —— Qt 的可编辑下拉在手输时"
      "**不更新 currentIndex**（实测 `currentData()` 还停在上一个选中项上），"
      "所以取值只能按文本反查候选项；信 `currentData()` 就会把旧地址存进去（静默）",
      _dlg5.get("base_url") == "http://10.0.0.5:8000/v1", repr(_dlg5.get("base_url")))
check("★模型名也跟着是手输的那个", _dlg5.get("model") == "my-own-model", repr(_dlg5.get("model")))
check("★手输一个**表外**地址 ⇒ 前缀**空**（既不显示「·」，也不退回成地址本身）",
      _b5.prefix_text() == "" and _b5.lineEdit().textMargins().left() == 0,
      f"{_b5.prefix_text()!r} / margins={_b5.lineEdit().textMargins().left()}")

_b5.lineEdit().setText("https://dashscope.aliyuncs.com/compatible-mode/v1")   # 手输一家**表里**的
qapp.processEvents()
check("★★手输（或粘贴）一家表里的地址 ⇒ 前缀**自动认出来**（用户口径「要能自动识别右侧网址"
      "对应的模型名称」⇒ 前缀与模型清单都跟着走）",
      _b5.prefix_text() == "千问 Qwen · "
      and _dlg5.get("base_url") == "https://dashscope.aliyuncs.com/compatible-mode/v1"
      and _m5.currentText() == "qwen3.8-max",
      f"{_b5.prefix_text()!r} / {_dlg5.get('base_url')!r} / {_m5.currentText()!r}")

_b5.lineEdit().setText("")                                                   # 清空
qapp.processEvents()
check("★★网址清空 ⇒ 「·」左边那段**也自动清空**（用户口径），且不留白（textMargins 归零）",
      _b5.prefix_text() == "" and _b5.lineEdit().textMargins().left() == 0
      and _dlg5.get("base_url") == "",
      f"{_b5.prefix_text()!r} / margins={_b5.lineEdit().textMargins().left()}")
_dlg5.close()
_dlg5.deleteLater()

_dlg6 = gui.ApiFormDialog("编辑 API", [
    ("name", "AI 名称：", "例如：爱丽丝", "AR1S", False),
    ("base_url", "接口地址：", "", "https://ark.cn-beijing.volces.com/api/v3", False,
     providers.address_items()),
    ("model", "模型名：", "", "ep-20261002-abcdef", False, []),
])
_dlg6.show()
qapp.processEvents()
_d6b = _dlg6.edits["base_url"]
check("★编辑一条方舟条目：前缀回显「豆包 Doubao ·」、编辑框里是**纯地址**（不再是带前缀的整行）",
      _d6b.prefix_text() == "豆包 Doubao · "
      and _d6b.currentText() == "https://ark.cn-beijing.volces.com/api/v3",
      f"{_d6b.prefix_text()!r} / {_d6b.currentText()!r}")
check("★**自定义的接入点 ID 模型名被原样留住**（说明「不在清单里」也不许换掉它）"
      "，且 get() 两值都干净",
      _dlg6.get("model") == "ep-20261002-abcdef"
      and _dlg6.get("base_url") == "https://ark.cn-beijing.volces.com/api/v3",
      f"{_dlg6.get('model')!r} / {_dlg6.get('base_url')!r}")
_dlg6.close()
_dlg6.deleteLater()

# ★★光弹窗支持下拉还不够 —— 调用点**必须真的把候选项传进去**，否则界面看着"没改"。
#   这里用替身抓 `_add_api` 实际传的 fields（`next_confirm=False` ⇒ 提前 return，不落库）。
gui.ApiFormDialog = FakeForm
FakeForm.next_confirm = False
FakeForm.next_values = {}
FakeForm.last_fields = None
panel._add_api()
gui.ApiFormDialog = _gui_form
_f5 = {f[0]: f for f in (FakeForm.last_fields or [])}
check("★★「添加 API」真的把候选项传进了弹窗（base_url 6 项 / model 待联动补）",
      len(_f5.get("base_url", ())) > 5 and len(_f5["base_url"][5]) == 6
      and len(_f5.get("model", ())) > 5 and _f5["model"][5] == [],
      str({k: (len(v[5]) if len(v) > 5 and isinstance(v[5], list) else None)
           for k, v in _f5.items()}))

# ★★用户**手改**了地址那一行（在「DeepSeek · https://api.deepseek.com」后头补了个 `/v1`）
#   ⇒ 这串文本就匹配不上任何候选项了 ⇒ `get()` 只能原样吐回**带「名 · 」前缀**的串。
#   存进 config 之前**必须**再剥一层，否则 `ai.py` 拿它拼 `/chat/completions` ⇒ 请求全挂。
gui.ApiFormDialog = FakeForm
FakeForm.next_confirm = True
FakeForm.next_values = {"name": "手改地址", "api_key": "sk-edit",
                        "base_url": "DeepSeek · https://api.deepseek.com/v1",
                        "model": "deepseek-flash"}
_cur_before = cfgmod.current_api_name(cfg, "alice")
_n_before = len(cfg["apis"]["alice"])
panel._add_api()
gui.ApiFormDialog = _gui_form
_new7 = [a for a in cfg["apis"]["alice"] if a.get("name") == "手改地址"]
check("★★用户在地址那一行**手改**过（文本里带上「名 · 」前缀）⇒ 存进 config 的仍必须是"
      "**纯地址**（不然拼出来的 URL 是坏的，而且不报错）",
      len(cfg["apis"]["alice"]) == _n_before + 1 and bool(_new7)
      and _new7[0]["base_url"] == "https://api.deepseek.com/v1",
      str(_new7))
# 收尾：把这条测试条目摘掉并恢复「当前 API」，别影响后面几段
cfg["apis"]["alice"] = [a for a in cfg["apis"]["alice"] if a.get("name") != "手改地址"]
cfgmod.set_current_api(cfg, _cur_before, "alice")


# ========== 5. 关闭行为回归：api.quit 不会死循环 ==========
print("== 5. 关闭行为（quit 分支放行） ==")
from PySide6.QtGui import QCloseEvent  # noqa: E402

cfg["general"] = {"close_action": "quit"}
hit = {"n": 0}
win = gui.MainWindow(cfg)
win.set_quit_app(lambda: hit.__setitem__("n", hit["n"] + 1))
win.set_hide_to_tray(lambda: None)
win.show()
ev = QCloseEvent()
win.closeEvent(ev)
check("quit 模式：放行事件 + 回调一次", ev.isAccepted() and hit["n"] == 1,
      f"accepted={ev.isAccepted()} n={hit['n']}")
ev2 = QCloseEvent()
win.closeEvent(ev2)
check("quit 过程中的再次关闭仍放行且不重复回调", ev2.isAccepted() and hit["n"] == 1,
      f"accepted={ev2.isAccepted()} n={hit['n']}")
win.mark_quitting()
win.deleteLater()


# ========== 6. AI 回复回传桥：参数个数必须与 emit 一致 ==========
# 历史 bug：_ReplyBridge 仍是 Signal(str,str,str) 而 worker emit 了 4 个参数
# → worker 线程抛 TypeError 直接死掉 → 聊天界面不出中文、也没有日语可合成（看起来像"AI 没回复"）。
print("== 6. AI 回复回传桥 ==")
import ast  # noqa: E402

from app import main as appmain  # noqa: E402

rb = appmain._ReplyBridge()
got = []
rb.reply_ready.connect(lambda *a: got.append(a))
try:
    rb.reply_ready.emit(7, "alice", "中文", "日语", "爱丽丝")
    qapp.processEvents()
    emit_err = ""
except TypeError as e:  # noqa: BLE001
    emit_err = str(e)
check("_ReplyBridge 能接收 5 个参数（seq + 与 worker 的 emit 一致）",
      not emit_err and got == [(7, "alice", "中文", "日语", "爱丽丝")], emit_err or str(got))

# 静态校验：main.py 里所有 xxx.emit(...) 的实参个数，都必须等于对应 Signal(...) 的声明个数
_main_src = (Path(__file__).resolve().parent.parent / "app" / "main.py").read_text(encoding="utf-8")
_tree = ast.parse(_main_src)
# 信号声明按「类名.信号名」记 —— `done` 这个名字在多个桥里都有，
# 只按信号名做键会互相串味，把合法的 emit 判成不匹配。
sig_arity = {}
class_names = {n.name for n in ast.walk(_tree) if isinstance(n, ast.ClassDef)}
for _node in ast.walk(_tree):
    if isinstance(_node, ast.ClassDef):
        for _stmt in _node.body:
            if isinstance(_stmt, ast.Assign) and isinstance(_stmt.value, ast.Call) \
                    and isinstance(_stmt.value.func, ast.Name) and _stmt.value.func.id == "Signal":
                for _t in _stmt.targets:
                    if isinstance(_t, ast.Name):
                        sig_arity[f"{_node.name}.{_t.id}"] = len(_stmt.value.args)
# 桥实例变量 → 类名
var_class = {}
for _node in ast.walk(_tree):
    if isinstance(_node, ast.Assign) and isinstance(_node.value, ast.Call) \
            and isinstance(_node.value.func, ast.Name) and _node.value.func.id in class_names:
        for _t in _node.targets:
            if isinstance(_t, ast.Name):
                var_class[_t.id] = _node.value.func.id
mismatch = []
for _node in ast.walk(_tree):
    if isinstance(_node, ast.Call) and isinstance(_node.func, ast.Attribute) \
            and _node.func.attr == "emit" \
            and isinstance(_node.func.value, ast.Attribute) \
            and isinstance(_node.func.value.value, ast.Name):
        cls = var_class.get(_node.func.value.value.id)
        if cls is None:
            continue
        key = f"{cls}.{_node.func.value.attr}"
        if key not in sig_arity:
            continue
        if len(_node.args) != sig_arity[key]:
            mismatch.append(f"{key}: emit {len(_node.args)} 个 vs Signal {sig_arity[key]} 个")
check("main.py 中所有 emit 的参数个数与 Signal 声明一致", not mismatch, str(mismatch))
check("_ReplyBridge.reply_ready 声明为 5 个参数（seq 打头）",
      sig_arity.get("_ReplyBridge.reply_ready") == 5,
      str(sig_arity.get("_ReplyBridge.reply_ready")))
check("整段回复两桥的参数个数（started 3 / done 5）",
      (sig_arity.get("_SpeakStartBridge.started"),
       sig_arity.get("_ReplyDoneBridge.done")) == (3, 5), str(sig_arity))
rb.deleteLater()


# ========== 人设：日语**不设长度上限**（docs/01 F3/F4）==========
# 沿革：09-16 一度试行「限 30 字 → 放宽 50 字」，同日**撤销**、回到不限长；
# 提速改由「静音模式」承担（见上面 zh_only 那组断言）。
# 这条需求同样**没有代码实现**，完全靠人设文本承载 —— 所以这里**反向**钉住：
# 一旦有人把长度规则写回人设，就报红，免得它在没人察觉的情况下削掉角色的话。
PERSONA_DIR = Path(__file__).resolve().parent.parent / "persona"
_LENRULE_RE = re.compile(r"日语版本.{0,10}?控制|\d+\s*字以内")
for _role in ("alice", "ellen"):
    _txt = (PERSONA_DIR / f"{_role}.md").read_text(encoding="utf-8")
    _hit = _LENRULE_RE.search(_txt)
    check(f"人设 {_role}：没有日语长度上限（限长已撤销，提速改由静音模式承担）",
          _hit is None, f"命中了长度规则：{_hit.group(0) if _hit else ''}")


print()
print(f"共 {total[0]} 项断言，失败 {len(fails)} 项")
print("FAILED: " + ", ".join(fails) if fails else "ALL_OK")
sys.exit(1 if fails else 0)
