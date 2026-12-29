# -*- coding: utf-8 -*-
"""冒烟测试：声明式语音指令注册表 + VAD 碎片合并（`rev76`）。

覆盖用户报的三类真机问题：
  1. 「休息吧」被 VAD 切成两段 ⇒ 两段各走一次 AI；这里钉住「只派发一次」与 1s 去重；
  2. 「打开绝区零」里的「绝区零」难识别 ⇒ 别名 / 拼音相似度要能接住同音误识别；
  3. 绝大多数指令写死在 Python 里 ⇒ 新软件 / 新说法只改数据表即可。

跑法（项目根目录）：
    .venv\\Scripts\\python.exe tests\\smoke_commands.py
"""
import ast
import json
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
try:  # 控制台重定向时保证中文输出可读
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

from app import command_registry as cr  # noqa: E402
from app import settings_registry as sr  # noqa: E402
from app import tools as toolsmod  # noqa: E402
from app.utterance import UtteranceAssembler  # noqa: E402

fails = []
total = [0]


def check(name, cond, extra=""):
    total[0] += 1
    print(("  OK   " if cond else "  FAIL ") + name + (f"  <{extra}>" if extra else ""))
    if not cond:
        fails.append(name)


APPS = {"绝区零": "D:/Games/ZZZ.exe", "微信": "D:/Apps/WeChat.exe"}
DIRS = {"桌面": "C:/Users/Tester/Desktop", "下载": "C:/Users/Tester/Downloads"}


def _match(text, **kwargs):
    return cr.match_action(
        text,
        apps=kwargs.get("apps", APPS.items()),
        dirs=kwargs.get("dirs", DIRS),
        aliases=kwargs.get("aliases", cr.app_aliases()),
        resolve_open=kwargs.get("resolve_open", lambda s: {"type": "search", "keyword": s}),
        resolve_search=kwargs.get("resolve_search", lambda s: {"type": "search", "keyword": s}),
        resolve_web=kwargs.get("resolve_web", lambda s: None),
    )


def _intent(text):
    hit = cr.match_control(text)
    return hit.intent if hit else ""


print("== 1. 断句合并 / 去重 ==")
a = UtteranceAssembler(merge_window=0.6, dedup_window=1.0)
check("「打开」先缓存，不立刻派发", a.feed("打开", now=1.0) == [])
check("「打开」+「绝区零」合成一条完整指令",
      a.feed("绝区零", now=1.3) == ["打开绝区零"])

b = UtteranceAssembler(merge_window=0.6, dedup_window=1.0)
first = b.feed("休息", now=2.0)
second = b.feed("吧", now=2.3)
check("「休息」+「吧」最多只触发一次（「吧」是噪声，不再多派发一条）",
      len(first) + len(second) == 1 and first == ["休息"], f"{first} / {second}")

c = UtteranceAssembler(merge_window=0.6, dedup_window=1.0)
check("重复识别同一句：第一次派发、1s 内第二次丢弃",
      c.feed("你好", now=3.0) == ["你好"] and c.feed("你好", now=3.4) == [])

d = UtteranceAssembler(merge_window=0.6, dedup_window=1.0)
check("倒计时里的「取消」不等待，立即派发", d.feed("取消", now=4.0) == ["取消"])
check("「取消」之后再来半句「吧」不会变成第二条指令", d.feed("吧", now=4.2) == [])

e = UtteranceAssembler(merge_window=0.6, dedup_window=1.0)
check("「打开微信」有宾语，不再白等 merge_window", e.feed("打开微信", now=5.0) == ["打开微信"])

f = UtteranceAssembler(merge_window=0.6, dedup_window=1.0)
check("「打开 + 一个字」先等，可能是软件名刚起头", f.feed("打开绝", now=6.0) == [])
check("等够 merge_window 后冲刷出去", f.flush(now=6.7) == ["打开绝"])


print("== 2. 软件实体：别名 + 拼音同音 ==")
for text in ("打开绝区零", "打开绝区灵", "打开绝曲零", "打开绝区林", "打开觉区铃",
             "打开决区零", "打开绝驱零", "打开绝区0", "打开juequling"):
    hit = _match(text)
    check(f"「{text}」→ 已登记的「绝区零」",
          bool(hit) and hit.get("type") == "open_app" and hit.get("target") == "D:/Games/ZZZ.exe",
          str(hit))

check("「打开绝区零好玩吗」是聊天，不执行打开",
      _match("打开绝区零好玩吗") is None)
check("「打开微信吧」去掉语气词后仍能打开",
      (_match("打开微信吧") or {}).get("type") == "open_app")
check("「帮我打开绝区零」去掉礼貌前缀后能打开",
      (_match("帮我打开绝区零") or {}).get("target") == "D:/Games/ZZZ.exe")
check("「打开超级工具」保留完整软件名（不把「工具」当语气词削掉）",
      (_match("打开超级工具", apps={"超级工具": "D:/Games/SuperTool.exe"}.items()) or {})
      .get("target") == "D:/Games/SuperTool.exe")
check("「打开绝区零游戏」仍能识别（「游戏」只在实体前缀后当填充词）",
      (_match("打开绝区零游戏") or {}).get("target") == "D:/Games/ZZZ.exe")


print("== 3. 目录实体：文件夹 / 方位词 ==")
check("「打开桌面文件夹」= 打开桌面（「文件夹」是填充词）",
      (_match("打开桌面文件夹") or {}).get("target") == "C:/Users/Tester/Desktop",
      str(_match("打开桌面文件夹")))
check("「打开桌面上的报告」= 剥掉目录前缀后走通用查找",
      (_match("打开桌面上的报告") or {}).get("keyword") == "报告",
      str(_match("打开桌面上的报告")))
check("「看看桌面上有什么」= 列桌面",
      (_match("看看桌面上有什么") or {}).get("type") == "list_dir")
check("「看看桌面好玩吗」= 聊天，不列目录", _match("看看桌面好玩吗") is None)


print("== 3.5 搜索语义：默认浏览器；显式文件才走 open_path ==")
search_slots = []


def _fake_search(slot):
    search_slots.append(slot)
    return {"type": "search", "keyword": slot}


check("「搜索绝区零」→ 浏览器搜索",
      (_match("搜索绝区零", resolve_search=_fake_search) or {}).get("type") == "search")
check("「搜索B站」→ 浏览器搜索（不先查本地文件 / 收藏夹）",
      (_match("搜索B站", resolve_search=_fake_search) or {}).get("type") == "search")
check("搜索动作把完整槽位交给搜索解析器",
      _match("搜索绝区零文件", resolve_search=_fake_search)
      == {"type": "search", "keyword": "绝区零文件"} and search_slots[-1] == "绝区零文件",
      str(search_slots[-1:]))

_orig_find = toolsmod._search_local_partial_matches
try:
    toolsmod._search_local_partial_matches = lambda kw: [Path("C:/Users/Tester/Downloads/绝区零.txt")]
    _file_hit = toolsmod._resolve_search("绝区零文件")
    check("「搜索绝区零文件」命中唯一文件 → open_path",
          _file_hit.get("type") == "open_path"
          and Path(_file_hit.get("target", "")) == Path("C:/Users/Tester/Downloads/绝区零.txt"),
          str(_file_hit))

    toolsmod._search_local_partial_matches = lambda kw: []
    _missing = toolsmod._resolve_search("绝区零文件")
    check("文件不存在时保持本地语义，不降级网页搜索",
          _missing.get("type") == "search" and _missing.get("file_requested") is True
          and _missing.get("status") == "missing", str(_missing))
    check("本地文件未找到时只报告未找到，不打开浏览器",
          "没有找到" in toolsmod._run_action_now(_missing))

    toolsmod._search_local_partial_matches = lambda kw: [
        Path("C:/Users/Tester/Downloads/绝区零1.txt"),
        Path("C:/Users/Tester/Downloads/绝区零2.txt"),
    ]
    _many = toolsmod._resolve_search("绝区零文件")
    check("多个同名候选时不擅自打开其中一个",
          _many.get("file_requested") is True and _many.get("status") == "ambiguous",
          str(_many))
finally:
    toolsmod._search_local_partial_matches = _orig_find

check("「搜索绝区零」默认不扫描本地文件",
      toolsmod._resolve_search("绝区零").get("type") == "search")
check("搜索直接网址仍返回 open_url",
      (toolsmod._resolve_search("https://www.bilibili.com") or {}).get("type") == "open_url")


print("== 3.6 打开解析顺序：精确应用 → 网页意图 → 模糊应用 → 目录 → 文件/书签/搜索 ==")
_douyin_apps = {
    "抖音": "D:/Apps/Douyin.exe",
    "抖音开发者工具": "D:/DevTools/DouyinDev.exe",
}
_dy = _match("打开抖音", apps=_douyin_apps.items())
check("「打开抖音」只命中抖音本体，不会命中名称更长的开发者工具",
      (_dy or {}).get("target") == "D:/Apps/Douyin.exe", str(_dy))
check("「打开抖音开发者工具」精确命中开发者工具",
      (_match("打开抖音开发者工具", apps=_douyin_apps.items()) or {}).get("target")
      == "D:/DevTools/DouyinDev.exe")
check("「打开抖音软件」先剥类型后缀再命中抖音本体",
      (_match("打开抖音软件", apps=_douyin_apps.items()) or {}).get("target")
      == "D:/Apps/Douyin.exe")

_dup = _match("打开抖音", apps=[("抖音", "D:/A/Douyin.exe"), ("抖音", "D:/B/Douyin.exe")])
check("同名不同目标 → ambiguous，不擅自选一个",
      (_dup or {}).get("type") == "ambiguous"
      and len(_dup.get("candidates") or []) == 2, str(_dup))
_alias_dup = _match("打开短视频", apps=_douyin_apps.items(),
                    aliases={"抖音": ["短视频"], "抖音开发者工具": ["短视频"]})
check("同一个别名指向两个软件 → ambiguous",
      (_alias_dup or {}).get("type") == "ambiguous", str(_alias_dup))
check("app_id 由真实启动目标派生，显示名变化不会改变身份",
      cr.app_id("D:\\Apps\\Douyin.exe") == "app:d:/apps/douyin.exe")

_web_calls = []


def _fake_web(slot):
    _web_calls.append(slot)
    return {"type": "open_url", "label": slot, "target": "https://www.douyin.com/"}


check("「打开网页版抖音」先走网页意图，且槽位去掉「网页版」",
      (_match("打开网页版抖音", apps=_douyin_apps.items(), resolve_web=_fake_web) or {})
      .get("type") == "open_url" and _web_calls[-1] == "抖音", str(_web_calls[-1:]))
check("「打开抖音官网」同样走网页意图",
      (_match("打开抖音官网", apps=_douyin_apps.items(), resolve_web=_fake_web) or {})
      .get("type") == "open_url" and _web_calls[-1] == "抖音")
_web_miss = _match("打开网页版抖音", apps=_douyin_apps.items(), resolve_web=lambda s: None)
check("有网页意图但收藏夹没命中时，宁可搜索也不打开同名本地软件",
      _web_miss.get("type") == "search" and _web_miss.get("keyword") == "抖音", str(_web_miss))
check("「打开超级工具」优先精确应用，不会被「网页」之类修饰词误伤",
      (_match("打开超级工具", apps={"超级工具": "D:/Games/SuperTool.exe"}.items()) or {})
      .get("target") == "D:/Games/SuperTool.exe")


print("== 3.7 本地文件 / 收藏夹：只认完整同名，不做无边界包含 ==")
with tempfile.TemporaryDirectory() as _td:
    _root = Path(_td)
    (_root / "报告.docx").write_text("x", encoding="utf-8")
    (_root / "报告备份.docx").write_text("x", encoding="utf-8")
    (_root / "抖音开发者工具.lnk").write_text("x", encoding="utf-8")
    (_root / "哔哩哔哩.lnk").write_text("x", encoding="utf-8")
    (_root / "哔哩哔哩直播.lnk").write_text("x", encoding="utf-8")
    _orig_dir = toolsmod._resolve_user_dir
    _orig_books = toolsmod._bookmark_files
    toolsmod._resolve_user_dir = lambda name: _root if name == "Desktop" else _root / name
    toolsmod._bookmark_files = lambda: []
    try:
        _exact = toolsmod._search_local_matches("报告")
        check("「报告」只命中 报告.docx（按文件 stem），不命中 报告备份.docx",
              [p.name for p in _exact] == ["报告.docx"], str([p.name for p in _exact]))
        check("「报告备份」不会再被「报告」的包含匹配带走",
              [p.name for p in toolsmod._search_local_matches("报告备份")] == ["报告备份.docx"])
        check("「抖音」不会命中 抖音开发者工具.lnk",
              toolsmod._search_local_matches("抖音") == [])
        check("本地文件也按实体别名做完整同名：B站 → 哔哩哔哩.lnk",
              [p.name for p in toolsmod._search_local_matches("B站")] == ["哔哩哔哩.lnk"])
        check("实体别名不会退化成包含匹配：B站 不命中 哔哩哔哩直播.lnk",
              "哔哩哔哩直播.lnk"
              not in [p.name for p in toolsmod._search_local_matches("B站")])
        _partial = toolsmod._search_local_partial_matches("报告")
        check("显式文件搜索仍允许包含匹配（报告 → 两份报告）",
              len(_partial) == 2, str([p.name for p in _partial]))
        _open_file = toolsmod._resolve_open("报告")
        check("打开文件走完整同名匹配，部分同名不会被当成唯一结果",
              _open_file.get("type") == "open_path"
              and Path(_open_file.get("target", "")).name == "报告.docx", str(_open_file))
        _lnk_action = toolsmod._resolve_open("抖音开发者工具")
        check("本地同名 .lnk 可以被解析成路径（再由权限层拦截）",
              _lnk_action.get("type") == "open_path"
              and str(_lnk_action.get("target", "")).endswith(".lnk"), str(_lnk_action))

        toolsmod.apply_permissions({"allowed_dirs": [str(_root)]})
        _ok, _why = toolsmod.check_permission(_lnk_action, "打开抖音开发者工具")
        check("允许目录里的 .lnk 不能绕过可启动软件白名单",
              not _ok and "可启动软件" in _why, _why)
        _ok, _why = toolsmod.check_permission(
            {"type": "open_path", "label": "x", "target": str(_root / "x.exe")}, "打开x")
        check("允许目录里的 .exe 同样必须走可启动软件白名单",
              not _ok and "可启动软件" in _why, _why)

        _bm = _root / "Bookmarks"
        _bm.write_text(json.dumps({
            "roots": {"bookmark_bar": {"children": [
                {"type": "url", "name": "抖音", "url": "https://www.douyin.com/?recommend=1"},
                {"type": "url", "name": "抖音开发者工具", "url": "https://dev.douyin.com/"},
            ]}},
        }, ensure_ascii=False), encoding="utf-8")
        toolsmod._bookmark_files = lambda: [str(_bm)]
        check("收藏夹只认完整同名：抖音 → 抖音书签",
              toolsmod.find_in_bookmarks("抖音") == "https://www.douyin.com/?recommend=1")
        check("收藏夹不再做包含匹配：抖 不会命中 抖音",
              toolsmod.find_in_bookmarks("抖") is None)
        _web = toolsmod._resolve_web("抖音")
        check("网页意图解析到抖音收藏夹",
              _web.get("type") == "open_url"
              and _web.get("target") == "https://www.douyin.com/?recommend=1", str(_web))
        _open_dy = toolsmod._resolve_open("抖音")
        check("「打开抖音」在有收藏夹时打开网页，而不是桌面上的开发者工具",
              _open_dy.get("type") == "open_url"
              and "douyin.com" in _open_dy.get("target", ""), str(_open_dy))

        _bm.write_text(json.dumps({
            "roots": {"bookmark_bar": {"children": [
                {"type": "url", "name": "抖音-记录美好生活",
                 "url": "https://www.douyin.com/?recommend=1"},
                {"type": "url", "name": "开发者工具概述_小程序_抖音开放平台",
                 "url": "https://developer.open-douyin.com/docs/"},
            ]}},
        }, ensure_ascii=False), encoding="utf-8")
        check("收藏夹受控前缀：抖音 → 抖音-记录美好生活",
              toolsmod.find_in_bookmarks("抖音") == "https://www.douyin.com/?recommend=1")
        check("受控前缀不命中不带分隔符的开发者工具书签",
              toolsmod.find_in_bookmarks("抖音开发者工具") is None)
        _web_prefix = toolsmod._resolve_web("抖音")
        check("网页意图能通过受控前缀打开抖音收藏夹",
              _web_prefix.get("type") == "open_url"
              and _web_prefix.get("target") == "https://www.douyin.com/?recommend=1",
              str(_web_prefix))
        _open_prefix = toolsmod._resolve_open("抖音")
        check("打开抖音也能通过受控前缀落到抖音网址",
              _open_prefix.get("type") == "open_url"
              and "douyin.com" in _open_prefix.get("target", ""), str(_open_prefix))

        _bm.write_text(json.dumps({
            "roots": {"bookmark_bar": {"children": [
                {"type": "url", "name": "抖音", "url": "https://www.douyin.com/?recommend=1"},
                {"type": "url", "name": "抖音-直播", "url": "https://live.douyin.com/"},
            ]}},
        }, ensure_ascii=False), encoding="utf-8")
        _exact_first = toolsmod._resolve_web("抖音")
        check("完整同名优先于受控前缀，不会因为还有「抖音-直播」就报歧义",
              _exact_first.get("type") == "open_url"
              and _exact_first.get("target") == "https://www.douyin.com/?recommend=1",
              str(_exact_first))

        _bm.write_text(json.dumps({
            "roots": {"bookmark_bar": {"children": [
                {"type": "url", "name": "抖音-记录美好生活",
                 "url": "https://www.douyin.com/?recommend=1"},
                {"type": "url", "name": "抖音-直播", "url": "https://live.douyin.com/"},
            ]}},
        }, ensure_ascii=False), encoding="utf-8")
        _multi_bookmark = toolsmod._resolve_web("抖音")
        check("多个受控前缀候选 → ambiguous，不擅自打开第一个",
              _multi_bookmark.get("type") == "ambiguous"
              and len(_multi_bookmark.get("candidates") or []) == 2,
              str(_multi_bookmark))

        _bm.write_text(json.dumps({
            "roots": {"bookmark_bar": {"children": [
                {"type": "url", "name": "哔哩哔哩 (゜-゜)つロ 干杯~-bilibili",
                 "url": "https://www.bilibili.com/"},
                {"type": "url", "name": "我的B站收藏",
                 "url": "https://space.bilibili.com/"},
            ]}},
        }, ensure_ascii=False), encoding="utf-8")
        _bili_variants = cr.entity_alias_variants("B站")
        check("实体别名按精确说法展开：B站 → 哔哩哔哩 / 小破站",
              "哔哩哔哩" in _bili_variants and "小破站" in _bili_variants,
              str(_bili_variants))
        check("实体别名不做子串扩展：打开B / 打开站 不命中",
              cr.entity_alias_variants("打开B") == ()
              and cr.entity_alias_variants("打开站") == ())
        for _phrase in ("B站", "哔哩哔哩", "小破站", "bilibili"):
            _bili_web = toolsmod._resolve_web(_phrase)
            check(f"「打开{_phrase}」通过统一别名命中同一收藏夹",
                  _bili_web.get("type") == "open_url"
                  and _bili_web.get("target") == "https://www.bilibili.com/",
                  str(_bili_web))
        check("B站主站受控前缀不会误命中无分隔符的「我的B站收藏」",
              toolsmod.find_in_bookmarks("B站") == "https://www.bilibili.com/")

        _browser_apps = {
            "Microsoft Edge": "D:/Browsers/msedge.exe",
            "Google Chrome": "D:/Browsers/chrome.exe",
        }
        for _phrase in ("浏览器", "Edge", "微软Edge"):
            _hit = _match(f"打开{_phrase}", apps=_browser_apps.items())
            check(f"软件实体别名「{_phrase}」→ Microsoft Edge",
                  (_hit or {}).get("type") == "open_app"
                  and (_hit or {}).get("label") == "Microsoft Edge",
                  str(_hit))
        _hit = _match("打开msedge", apps={"msedge": "D:/Browsers/msedge.exe"}.items())
        check("以可执行文件名命名的软件也能挂上 Edge 实体别名",
              (_hit or {}).get("type") == "open_app"
              and (_hit or {}).get("label") == "msedge", str(_hit))
        for _phrase in ("Chrome", "谷歌浏览器", "谷歌"):
            _hit = _match(f"打开{_phrase}", apps=_browser_apps.items())
            check(f"软件实体别名「{_phrase}」→ Google Chrome",
                  (_hit or {}).get("type") == "open_app"
                  and (_hit or {}).get("label") == "Google Chrome",
                  str(_hit))
        _entity_dup = cr.build_entities(
            [("甲软件", "D:/A.exe"), ("乙软件", "D:/B.exe")],
            entity_alias_map={"甲软件": ["共同称呼"], "乙软件": ["共同称呼"]},
        )
        _dup_result = cr.resolve_entity("共同称呼", _entity_dup, cr.APP_THRESHOLD)
        check("实体别名同时指向两个软件 → ambiguous，不擅自选择",
              (_dup_result or {}).get("status") == "ambiguous", str(_dup_result))
        _merged_alias = cr._deep_merge(
            {"entity_aliases": {"哔哩哔哩": ["B站"]}},
            {"entity_aliases": {"哔哩哔哩": ["小破站"]}},
        )
        check("用户别名与内置实体别名是并集，后者不会覆盖前者",
              _merged_alias["entity_aliases"]["哔哩哔哩"] == ["B站", "小破站"],
              str(_merged_alias))
        _hotwords = toolsmod.asr_hotword_terms(("爱丽丝",))
        check("ASR 热词包含实体别名的各种称呼",
              "小破站" in _hotwords and "msedge" in _hotwords and "谷歌浏览器" in _hotwords,
              str(_hotwords))
    finally:
        toolsmod._resolve_user_dir = _orig_dir
        toolsmod._bookmark_files = _orig_books


print("== 4. 系统命令：只认精确词，否定 / 疑问不执行 ==")
check("「关机」→ run_command", (_match("关机") or {}).get("type") == "run_command")
check("「把电脑关机」→ run_command（前缀 + 命令词结构）",
      (_match("把电脑关机") or {}).get("type") == "run_command")
check("「重启一下电脑」→ run_command（允许语气后缀 + 对象）",
      (_match("重启一下电脑") or {}).get("type") == "run_command")
check("「别关机」不执行", _match("别关机") is None)
check("「不要重启」不执行", _match("不要重启") is None)
check("「关机吗」是疑问句，不执行", _match("关机吗") is None)
check("「关机动画」不执行（不能只要包含「关机」就关机）",
      _match("关机动画") is None)
check("「锁屏壁纸」不执行", _match("锁屏壁纸") is None)
check("「关闭电脑上的音乐」不执行（后面还有宾语）",
      _match("关闭电脑上的音乐") is None)
check("「帮我把计算器关掉算了」不误判为关机",
      _match("帮我把计算器关掉算了") is None)
check("「现在几点」仍走时间查询",
      (_match("现在几点") or {}).get("kind") == "time")
check("「你有时间吗」是闲聊，不触发时间查询", _match("你有时间吗") is None)


print("== 5. 本地控制：休眠 / 静音 / 防遮挡 ==")
for text in ("休息", "休息吧", "休息一下", "我要休息了", "该睡了", "晚安", "我睡觉了"):
    hit = cr.match_control(text)
    check(f"「{text}」→ sleep", bool(hit) and hit.intent == "sleep", str(hit))
check("「你休息了吗」是疑问句，不触发休眠", cr.match_control("你休息了吗") is None)
# ★2026-12-26（v0.12.2）：休眠判定放宽（数据表白名单：前置口语 + 核心词 + 语气 / 补语）——
#   真机报「好了，你先休息吧」这类自然说法只触发新一轮对话、不睡；现在整句按白名单拼出来即命中。
for _t in ("好了，你先休息吧", "你先休息吧", "好了，休息吧", "现在可以休息了", "快去睡觉吧",
           "早点休息", "那我们先休息吧", "你也该休息了", "晚安了", "先去睡吧", "睡个好觉吧"):
    _hit = cr.match_control(_t)
    check(f"「{_t}」→ sleep（宽松句式白名单）", bool(_hit) and _hit.intent == "sleep", str(_hit))
for _t in ("我不想休息", "别休息了", "不想睡觉", "休息一下再打开抖音", "他休息了",
           "休息区在哪", "要不要休息一下", "休息好不好", "说晚安"):
    check(f"「{_t}」不误判为休眠", cr.match_control(_t) is None, str(cr.match_control(_t)))
check("信号词：不带「休息 / 睡」的普通短句仍不命中（不误伤闲聊）",
      cr.match_control("我今天好累啊") is None and cr.match_control("我想吃火锅了") is None
      and cr.match_control("我现在想看抖音了") is None)
check("「开启静音模式」→ mute_on",
      _intent("开启静音模式") == "mute_on")
check("「关闭静音模式了吗」是疑问句，不切静音",
      cr.match_control("关闭静音模式了吗") is None)
check("「恢复原样」→ power_save_off",
      _intent("恢复原样") == "power_save_off")
check("「你恢复正常了吗」是疑问句，不切形态",
      cr.match_control("你恢复正常了吗") is None)
check("光说「静音」不算开/关指令", cr.match_control("静音") is None)
check("「打开静音模」是被截断的残片，不直接切静音",
      cr.match_control("打开静音模") is None)
check("「关闭静音模」是被截断的残片，不直接切静音",
      cr.match_control("关闭静音模") is None)
check("「打开静音」是注册表里的完整短说法，仍可切静音",
      _intent("打开静音") == "mute_on")
check("「打开静音摸式」属于同音误识别，仍可切静音",
      _intent("打开静音摸式") == "mute_on")


print("== 6. 低置信：疑似指令本地忽略，不送 AI ==")
check("「打开绝」= 疑似指令（有已知实体前缀，但没到阈值）",
      cr.uncertain_action("打开绝", apps=APPS.items(), dirs=DIRS,
                          aliases=cr.app_aliases()))
check("「打开绝区零好玩吗」不是疑似指令（它是明确的聊天）",
      not cr.uncertain_action("打开绝区零好玩吗", apps=APPS.items(), dirs=DIRS,
                              aliases=cr.app_aliases()))
check("「休息」的残片不进入疑似控制（完整词已命中）",
      cr.uncertain_control("休息") is None)
check("「静音模」这种半个开关说法会被判为疑似控制（本地忽略，不送 AI）",
      cr.uncertain_control("静音模") is not None)
check("「打开静音模」进入疑似控制 ⇒ 走角色「没听清」，不执行",
      cr.uncertain_control("打开静音模") is not None)
check("「关机」**不会**进入疑似控制（否则会被「关闭静音」的拼音相似度吞掉）",
      cr.uncertain_control("关机") is None)
check("已解析为 open_url 时，「打开B站」不会被疑似控制截走",
      cr.uncertain_control("打开B站", resolved_action={"type": "open_url"}) is None)
check("已解析为 open_app 时，「打开绝区零」不会被疑似控制截走",
      cr.uncertain_control("打开绝区零", resolved_action={"type": "open_app"}) is None)
check("只有通用 search 时才继续做疑似控制检查",
      cr.uncertain_control("静音模", resolved_action={"type": "search"}) is not None)
check("「帮我打开抖音」不会因为与「打开静音」相似 0.75 被误判为疑似控制",
      cr.uncertain_control("帮我打开抖音") is None)
check("「打开网页抖音」不会因为与「打开静音」相似 0.69 被误判为疑似控制",
      cr.uncertain_control("打开网页抖音") is None)
check("「打开网页版抖音」同样不进入疑似控制",
      cr.uncertain_control("打开网页版抖音") is None)
check("「打开B站」这类无控制锚点的软件名不再被截成「没听清」",
      cr.uncertain_control("打开B站") is None)
check("已解析成 search 的「打开抖音」仍不会被疑似控制截走",
      cr.uncertain_control("打开抖音", resolved_action={"type": "search"}) is None)
check("「打开防遮挡模」含控制锚点，仍进入疑似控制",
      cr.uncertain_control("打开防遮挡模") is not None)
_dy_action = _match("帮我打开抖音")
check("「帮我打开抖音」动作解析成功（search），不会退化成无动作",
      bool(_dy_action) and _dy_action.get("type") == "search", str(_dy_action))


print("== 6b. 通用设置：声明式语音开关 / 数值 / 选项 ==")
check("「分段回复」已固定开启，注册表不再识别开关指令",
      sr.match_setting_command("打开分段回复模式") is None
      and sr.match_setting_command("关闭分段回复") is None
      and all(spec.key != "split_reply" for spec in sr.SETTINGS))
_patpat = sr.match_setting_command("打开patpat模式")
check("「打开patpat模式」→ patpat_mode.on",
      bool(_patpat) and _patpat.key == "patpat_mode" and _patpat.value is True,
      str(_patpat))
_mute = sr.match_setting_command("关闭静音模式")
check("「关闭静音模式」也能被通用设置注册表识别（控制表仍是第一道门）",
      bool(_mute) and _mute.key == "mute_mode" and _mute.value is False,
      str(_mute))
_vol = sr.match_setting_command("把音量调到百分之五十")
check("「把音量调到百分之五十」→ volume=0.5",
      bool(_vol) and _vol.key == "volume" and abs(_vol.value - 0.5) < 1e-9,
      str(_vol))
_vol_up = sr.match_setting_command("音量调大一点")
check("「音量调大一点」→ increase 5%（「一点」不是 1%）",
      bool(_vol_up) and _vol_up.action == "increase"
      and abs(_vol_up.value - 0.05) < 1e-9, str(_vol_up))
_side = sr.match_setting_command("角色默认位置设为左边")
check("「角色默认位置设为左边」→ pet_default_side=left",
      bool(_side) and _side.key == "pet_default_side" and _side.value == "left",
      str(_side))

# ---- 默认输入模式（2026-12-28 v0.13.2）：语音指令切「语音输入 / 文字输入」----
for _phrase, _want in (
    ("切换到文字输入", "text"), ("切到文字输入", "text"), ("切到打字", "text"),
    ("切换成文字输入", "text"), ("切回打字输入", "text"), ("换成打字输入", "text"),
    ("改成文字输入", "text"), ("文字输入", "text"), ("用文字输入", "text"),
    ("切换到语音输入", "voice"), ("切回语音", "voice"), ("用语音输入", "voice"),
    ("改为语音输入", "voice"), ("语音输入", "voice"),
):
    _got_in = sr.match_setting_command(_phrase)
    check(f"「{_phrase}」→ input_mode={_want}",
          bool(_got_in) and _got_in.key == "input_mode" and _got_in.action == "set"
          and _got_in.value == _want,
          str(_got_in))
for _phrase, _want in (
    ("把输入模式改成文字", "text"), ("输入模式设为语音", "voice"),
    ("默认输入模式设为文字", "text"), ("把默认输入模式调成打字", "text"),
):
    _got_in = sr.match_setting_command(_phrase)
    check(f"「{_phrase}」→ input_mode={_want}",
          bool(_got_in) and _got_in.key == "input_mode" and _got_in.value == _want,
          str(_got_in))
for _phrase in ("我在用文字输入", "文字输入是什么意思", "切换到文字输入吗",
                "输入模式是什么", "给角色发文字消息"):
    check(f"不让「{_phrase}」误切输入模式",
          sr.match_setting_command(_phrase) is None,
          str(sr.match_setting_command(_phrase)))
check("「切换到左边」仍归 pet_default_side（新动词不抢旧设置的活）",
      (lambda r: bool(r) and r.key == "pet_default_side" and r.value == "left")(
          sr.match_setting_command("切换到左边")))

print("== 6b1. 通用设置：自然说法 ==")
_side_natural = {
    "移到左边": "left", "移到右边": "right", "挪到左边": "left",
    "放到右边": "right", "靠左": "left", "靠右": "right",
    "去左边": "left", "待左边": "left", "桌宠移到左边": "left",
    "把桌宠移到右边": "right", "让角色去右边": "right",
    "让小人待在右边": "right",
    "移到屏幕左边": "left", "移到屏幕右边": "right",
    "移到最左边": "left", "移到最右边": "right",
    "放到左下角": "left", "默认位置改到右下角": "right",
    "往右边一点": "right", "放左边": "left", "以后默认放左边": "left",
    "把桌宠移到屏幕最左边": "left", "待在最右边": "right",
    "把桌宠移到左边可以吗": "left",
}
for phrase, want in _side_natural.items():
    got = sr.match_setting_command(phrase)
    check(f"「{phrase}」→ pet_default_side={want}",
          bool(got) and got.key == "pet_default_side" and got.value == want, str(got))
check("描述句「他走到左边了」不会被当成位置设置",
      sr.match_setting_command("他走到左边了") is None)
check("描述句「我在左边」不会被当成位置设置",
      sr.match_setting_command("我在左边") is None)
check("描述句「左边有一个按钮」不会被当成位置设置",
      sr.match_setting_command("左边有一个按钮") is None)
check("描述句「他站在左边」不会被当成位置设置",
      sr.match_setting_command("他站在左边") is None)

_toggle_natural = (
    ("开机时自动启动", "auto_start", True),
    ("开机后自动启动", "auto_start", True),
    ("随系统启动", "auto_start", True),
    ("别开机自启", "auto_start", False),
    ("锁定位置", "lock_pet", True),
    ("别让桌宠乱跑", "lock_pet", True),
    ("把桌宠锁住", "lock_pet", True),
    ("锁住桌宠", "lock_pet", True),
    ("桌宠别乱跑", "lock_pet", True),
    ("让桌宠别乱跑", "lock_pet", True),
    ("解除桌宠锁定", "lock_pet", False),
    ("让桌宠可以拖动", "lock_pet", False),
    ("桌宠可以拖动了", "lock_pet", False),
    ("别让电脑开机自启", "auto_start", False),
)
for phrase, key, want in _toggle_natural:
    got = sr.match_setting_command(phrase)
    check(f"自然开关「{phrase}」→ {key}={want}",
          bool(got) and got.key == key and got.value is want, str(got))
check("旧分段回复说法不再切换任何设置（开关已删除）",
      sr.match_setting_command("把分段回复关了") is None
      and sr.match_setting_command("打开分段回复好吗") is None)

_volume_natural = (
    ("音量再大点", "increase", 0.05),
    ("声音小一些", "decrease", 0.05),
    ("音量调高", "increase", 0.05),
    ("音量调低", "decrease", 0.05),
    ("音量加十", "increase", 0.10),
    ("音量调高到百分之八十", "set", 0.80),
    ("音量调低到三十", "set", 0.30),
    ("大声点", "increase", 0.05),
    ("小声一点", "decrease", 0.05),
    ("太吵了", "decrease", 0.05),
    ("声音太大了", "decrease", 0.05),
    ("音量八十", "set", 0.80),
    ("音量百分之五十", "set", 0.50),
)
for phrase, action, value in _volume_natural:
    got = sr.match_setting_command(phrase)
    check(f"自然音量「{phrase}」→ {action} {value}",
          bool(got) and got.key == "volume" and got.action == action
          and abs(float(got.value) - value) < 1e-9, str(got))

for phrase in ("放回原位", "回到原来的位置", "把桌宠放回去", "重置一下位置",
               "把桌宠放回原位", "让桌宠回到默认位置", "把角色位置恢复一下"):
    got = sr.match_setting_command(phrase)
    check(f"自然重置「{phrase}」→ reset_pet_pos",
          bool(got) and got.key == "reset_pet_pos", str(got))
check("描述句「他放回原位了」不会被当成重置动作",
      sr.match_setting_command("他放回原位了") is None)
check("疑问句「声音大不大」不会改音量",
      sr.match_setting_command("声音大不大") is None)
check("「听不清」不会被当成音量命令",
      sr.match_setting_command("听不清") is None)

check("「重置角色位置」→ 一次性动作",
      (sr.match_setting_command("重置角色位置") or sr.SettingIntent("", "", None, 0, "")).key
      == "reset_pet_pos")
check("语音模型 / 关闭行为 / 帮助卡片明确不开放语音",
      sr.match_setting_command("打开音色克隆模型下载") is None
      and sr.match_setting_command("把关闭主界面时设为关闭软件") is None
      and sr.match_setting_command("打开使用引导") is None)
check("已删除的「分段回复」残片不再进入疑似设置",
      sr.uncertain_setting_command("打开分段回") is None)

# ★新增普通开关不写代码：只给一条 SettingSpec，短语与落地都由注册表自动生成。
_future = sr.SettingSpec(
    "future_toggle", "新功能", "测试", "toggle",
    config_path=("general", "future_toggle"),
    aliases=("未来开关",),
)
_future_cfg = {"general": {"future_toggle": False}}
_future_intent = sr.match_setting_command("打开新功能", specs=(_future,))
_future_value = (sr.generic_value(_future_cfg, _future, _future_intent)
                 if _future_intent is not None else None)
check("新增普通 toggle：只登记一条 spec 就能自动匹配并落 cfg",
      bool(_future_intent) and _future_intent.key == "future_toggle"
      and _future_value is True
      and _future_cfg["general"]["future_toggle"] is True,
      f"{_future_intent} / {_future_value}")

_future_choice = sr.SettingSpec(
    "future_choice", "新选项", "测试", "choice",
    config_path=("general", "future_choice"),
    options=(("left", ("左边", "左侧")), ("right", ("右边", "右侧"))),
    allow_bare_options=True,
)
_future_choice_intent = sr.match_setting_command("放到最右边", specs=(_future_choice,))
check("新增普通 choice：不加整句，也能命中「放到最右边」这类通俗说法",
      bool(_future_choice_intent) and _future_choice_intent.key == "future_choice"
      and _future_choice_intent.value == "right", str(_future_choice_intent))


print("== 7. 接线结构：注册表在动作识别前、合并器在主线程 ==")
src = (BASE / "app" / "main.py").read_text(encoding="utf-8")
tree = ast.parse(src)
on_command = next(n for n in ast.walk(tree)
                  if isinstance(n, ast.FunctionDef) and n.name == "on_command")
oc_src = ast.get_source_segment(src, on_command) or ""
check("on_command 用 match_control 判本地控制",
      "command_registry.match_control" in oc_src)
check("on_command 的本地控制判定在 detect_action 之前",
      oc_src.index("command_registry.match_control") < oc_src.index("detect_action("))
check("on_command 的通用设置匹配也在 detect_action 之前（设置词不会被当软件搜索）",
      oc_src.index("command_registry.match_control")
      < oc_src.index("settings_registry.match_setting_command")
      < oc_src.index("detect_action("))
check("on_command 的疑似设置拦截排在疑似控制之后（语义相近时控制优先）",
      oc_src.index("uncertain_control(") < oc_src.index("uncertain_setting_command("))
check("on_command 的疑似指令拦截在 _ask_ai 之前",
      oc_src.index("uncertain_action") < oc_src.index("_ask_ai("))
check("on_command 先解析动作，再判疑似控制",
      oc_src.index("detect_action(") < oc_src.index("uncertain_control("))
check("没听清仍走角色回复流水线（不写系统提示）",
      '_reply_not_heard("command", text)' in oc_src
      and '_reply_not_heard("action", text)' in oc_src
      and "canned=reply" in src
      and "没听清指令" not in oc_src
      and "没听清要打开什么" not in oc_src)
_reply_not_heard_fn = next(n for n in ast.walk(tree)
                           if isinstance(n, ast.FunctionDef) and n.name == "_reply_not_heard")
_rnh_src = ast.get_source_segment(src, _reply_not_heard_fn) or ""
check("没听清时把识别出的用户文本写进聊天区",
      "def _reply_not_heard(kind: str, text: str)" in _rnh_src
      and "win.add_user_message(text)" in _rnh_src
      and _rnh_src.index("win.add_user_message(text)") < _rnh_src.index("_ask_ai("))
check("同名 / 近似候选在 on_command 里直接反问，不进入疑似指令通道",
      'action.get("type") == "ambiguous"' in oc_src
      and "_reply_ambiguous(action, text)" in oc_src
      and oc_src.index('action.get("type") == "ambiguous"')
      < oc_src.index("uncertain_control("))
_reply_ambiguous_fn = next(n for n in ast.walk(tree)
                           if isinstance(n, ast.FunctionDef) and n.name == "_reply_ambiguous")
_ra_src = ast.get_source_segment(src, _reply_ambiguous_fn) or ""
check("歧义回复不执行动作、不让 AI 自选；固定台词只作离线兜底",
      "win.add_user_message(text)" in _ra_src and "canned=reply" in _ra_src
      and "execute_action(" not in _ra_src and "detect_action(" not in _ra_src)
_not_heard_src = src[src.index("NOT_HEARD_REPLY = {"):src.index("STRONG_ACTION_TYPES")]
check("爱丽丝的没听清台词符合设定", "爱丽丝没听清" in _not_heard_src and "老师" in _not_heard_src)
check("艾莲的没听清台词符合设定", "哈啊……没听清" in _not_heard_src)
check("没听清台词不滥用「邦邦卡邦」", "邦邦卡邦" not in _not_heard_src)
check("★没听清：有 API 交给模型按人设生成，无 API 才用台词池兜底",
      'get_current_api(cfg)' in _rnh_src
      and "action_result=hint" in _rnh_src
      and _rnh_src.index('if api and api.get("api_key")') < _rnh_src.index("canned=reply"))
check("★歧义：有 API 交给模型按人设反问，无 API 才用台词池兜底",
      'get_current_api(cfg)' in _ra_src
      and "action_result=hint" in _ra_src
      and _ra_src.index('if api and api.get("api_key")') < _ra_src.index("canned=reply"))
_nh_node = next(n for n in tree.body
                if isinstance(n, ast.Assign)
                and any(getattr(t, "id", "") == "NOT_HEARD_REPLY" for t in n.targets))
_nh_value = ast.literal_eval(_nh_node.value)
check("★没听清台词是多句池：每个角色每种情形至少 2 条（离线也不反复同一句）",
      all(len(_nh_value[kind][role]) >= 2
          for kind in ("command", "action") for role in ("alice", "ellen")))
_amb_node = next(n for n in tree.body
                 if isinstance(n, ast.Assign)
                 and any(getattr(t, "id", "") == "AMBIGUOUS_REPLY" for t in n.targets))
_amb_value = ast.literal_eval(_amb_node.value)
check("★歧义台词是多句池：每个角色至少 2 条",
      all(len(_amb_value[role]) >= 2 for role in ("alice", "ellen")))
check("★打开类提示要求每次换一种说法（不重复最近几轮的开头 / 句式）",
      "别重复最近几轮的开头和句式" in src)
check("main 里不再用 MUTE_ON_WORDS 做子串匹配",
      "in clean_cmd for w in MUTE_ON_WORDS" not in src)
check("ASR 回调经 _AsrInbox 收件箱进入 on_asr_chunk（主线程合并）",
      "bridge.text_ready.connect(asr_inbox.push)" in src
      and "asr_inbox.set_handler(on_asr_chunk)" in src)
check("有 100ms flush 定时器（短句不会永远缓存）",
      "asr_flush_timer.setInterval(100)" in src)


print()
print(f"共 {total[0]} 项断言，失败 {len(fails)} 项")
print("FAILED: " + ", ".join(fails) if fails else "ALL_OK")
sys.exit(1 if fails else 0)
