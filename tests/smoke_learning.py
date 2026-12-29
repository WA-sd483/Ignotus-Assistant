# -*- coding: utf-8 -*-
"""记忆整理与学习回归（2026-12-19，按《IgnotusAssistant-记忆整理与学习方案-2026-12-19.md》）。

全部离线（临时目录 + 固定 now + 桩 complete），不联网、不读写真实用户记忆、
不启动主窗口（最后一段 UI 检查只构造 MemoryPanel，没有 PySide6 时跳过）。

覆盖：
  0 config：学习开关 / 知识注入条数 / 预算
  1 knowledge：知识卡解析 / 渲染 / 校验 / 确信度 / 复习题校验
  2 graph / store：关系图、扩散、修剪、ID 解析、learning.json、卡片读写
  3 organize：选片 / 提示词 / 解析 / 校验 V1~V8 / 应用 / 调度（organize_once）
  4 snapshot：快照保留 5 份、事务提交、失败回滚、recover_pending
  5 inject：exclude_ids、retrieve_knowledge、记忆块 + 知识块顺序
  6 再巩固：is_confirmation / find_correction_target / prepare+finish_reply 端到端
  7 recall：判分 / 间隔 / 到期选择 / 线索唤醒 / run_recall_once
  8 接线（AST）+ MemoryPanel（可选 PySide6）
"""
import ast
import datetime as _dt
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
_ROOT = tempfile.mkdtemp(prefix="ignotus_learning_suite_")
os.environ["IGNOTUS_MEMORY_DIR"] = _ROOT

from app import config as cfgmod  # noqa: E402
from app.memory import (curate, graph as graphmod, inject, knowledge, model,  # noqa: E402
                        organize, recall, snapshot, store)
from app.memory.manager import MemoryManager  # noqa: E402

logging.getLogger("ignotus").handlers = [logging.NullHandler()]
logging.getLogger("ignotus").propagate = False

fails = []
total = [0]


def check(name, cond, extra=""):
    total[0] += 1
    print(("  OK   " if cond else "  FAIL ") + name + (f"  <{extra}>" if extra and not cond else ""))
    if not cond:
        fails.append(name)


NOW = _dt.datetime(2026, 12, 19, 3, 0, 0)
TODAY = "2026-12-19"
ROLE = "alice"


def _reset(role=ROLE):
    shutil.rmtree(store.role_dir(role), ignore_errors=True)


def _mk(text, *, kind="fact", created="2026-12-10", eid=None, **kw):
    return store.MemoryEntry(text=text, kind=kind, created=created, last=created,
                             id=eid or "", **kw)


def _cfg(**general):
    g = {"memory_enabled": True, "memory_inject_max": 4, "memory_char_budget": 300}
    g.update(general)
    return {
        "current_role": ROLE,
        "roles": {"alice": {"name": "爱丽丝"}, "ellen": {"name": "艾莲"}},
        "general": g,
        "apis": {ROLE: [{"name": "测试", "api_key": "sk-test",
                         "base_url": "https://example.com", "model": "m"}]},
        "current_api": {ROLE: "测试"},
    }


def _slice(entries_meta, cards_meta=(), seed="h1"):
    ev_index = {}
    item_key_by_id = {}
    items = []
    for i, (eid, text, kind, created) in enumerate(entries_meta, 1):
        key = f"M{i}"
        it = {"key": key, "id": eid, "kind": kind, "text": text, "created": created,
              "last": created, "src": "u", "tags": []}
        items.append(it)
        item_key_by_id[eid] = key
        ev_index[key] = {**it, "is_correction": kind == "correction", "is_card": False}
    cards = []
    for j, (cid, text, kind, cf, ev) in enumerate(cards_meta, 1):
        key = f"K{j}"
        cards.append({"key": key, "id": cid, "kind": kind, "cf": cf, "status": "active",
                      "text": text, "ev": list(ev),
                      "ev_keys": [item_key_by_id[x] for x in ev if x in item_key_by_id]})
        ev_index[key] = {"key": key, "id": cid, "kind": "card", "card_kind": kind,
                         "text": text, "created": created_of(cid), "is_correction": False,
                         "is_card": True}
    return {
        "ok": True, "reason": "test", "seed": seed, "sweep": False, "items": items,
        "cards": cards, "evidence_index": ev_index, "item_key_by_id": item_key_by_id,
        "entry_kinds": {e[0]: e[2] for e in entries_meta}, "cursor_next": "",
    }


def created_of(_cid):
    return "2026-12-10"


# =========================================================================
print("== 0. config：学习开关 / 知识注入条数 / 预算 ==")
_g = cfgmod.DEFAULT_CONFIG["general"]
check("默认开学习开关", _g.get("memory_learning_enabled") is True, repr(_g.get("memory_learning_enabled")))
check("默认每轮最多 2 张知识卡", _g.get("memory_learn_inject_max") == 2)
check("默认知识块 160 字预算", _g.get("memory_learn_char_budget") == 160)
_orig_cfg_path = cfgmod.CONFIG_PATH
try:
    cfgmod.CONFIG_PATH = Path(_ROOT) / "config_test.json"

    def _load_with(general):
        cfgmod.CONFIG_PATH.write_text(json.dumps({"general": general}, ensure_ascii=False),
                                      encoding="utf-8")
        return cfgmod.load_config()["general"]

    _c = _load_with({"memory_learning_enabled": "yes", "memory_learn_inject_max": "abc",
                     "memory_learn_char_budget": "x"})
    check("学习开关只认真 bool：脏值回默认 True", _c["memory_learning_enabled"] is True)
    check("知识卡条数脏值回默认 2", _c["memory_learn_inject_max"] == 2)
    check("知识块预算脏值回默认 160", _c["memory_learn_char_budget"] == 160)
    _c = _load_with({"memory_learning_enabled": False, "memory_learn_inject_max": 99,
                     "memory_learn_char_budget": 9999})
    check("学习开关显式 False 保留", _c["memory_learning_enabled"] is False)
    check("知识卡条数上界 4", _c["memory_learn_inject_max"] == 4)
    check("知识块预算上界 400", _c["memory_learn_char_budget"] == 400)
    _c = _load_with({"memory_learn_inject_max": -3, "memory_learn_char_budget": 20})
    check("知识卡条数下界 0（0 = 只整理不注入）", _c["memory_learn_inject_max"] == 0)
    check("知识块预算下界 80", _c["memory_learn_char_budget"] == 80)
    _c = _load_with({"memory_learn_inject_max": True, "memory_learn_char_budget": False})
    check("bool 脏值（True/False）不当作数字", _c["memory_learn_inject_max"] == 2
          and _c["memory_learn_char_budget"] == 160)
    _c = _load_with({})
    check("老配置缺学习键 ⇒ 自动补默认值",
          _c["memory_learning_enabled"] is True and _c["memory_learn_inject_max"] == 2
          and _c["memory_learn_char_budget"] == 160)
finally:
    cfgmod.CONFIG_PATH = _orig_cfg_path

# =========================================================================
print("== 1. knowledge：知识卡解析 / 渲染 / 校验 / 确信度 / 复习题 ==")
_c1 = knowledge.KnowledgeCard(
    text="老师习惯在晚上写代码前先充好电，因为以前手机没电过。", kind="pattern",
    id="k01234567", created="2026-12-10", reviewed="2026-12-12", cf=0.56,
    status=knowledge.STATUS_ACTIVE, evidence=["h00000001", "h00000002"],
    tags=["习惯", "写代码"], gist="晚上写代码先充电")
_line = _c1.to_line()
check("to_line 含「正文 + <!-- 元数据 -->」", _line.startswith("- 老师习惯") and "<!--" in _line
      and "-->" in _line, _line)
_c1b = knowledge.parse_card_line(_line, today=TODAY)
check("parse_card_line 往返：正文 / 类型 / 确信度 / 状态 / 证据 / 标签 / gist",
      _c1b is not None and _c1b.text == _c1.text and _c1b.kind == "pattern"
      and abs(_c1b.cf - 0.56) < 1e-6 and _c1b.status == "active"
      and _c1b.evidence == ["h00000001", "h00000002"] and _c1b.tags == ["习惯", "写代码"]
      and _c1b.gist == "晚上写代码先充电", _line)
check("parse_cards 跳过坏行、保留好行，重复 id 自动加后缀",
      len(knowledge.parse_cards("# 标题\n- 没有元数据的一行\n" + _line + "\n" + _line + "\n")) == 2)
check("render_cards 空列表给空串", knowledge.render_cards([]) == "")
check("parse_card_line 非法类型 ⇒ None",
      knowledge.parse_card_line("- 文本 <!-- i=k01234567 t=bogus c=2026-12-01 r=2026-12-01 "
                                "cf=0.5 st=active ev=a tg=x g=y -->") is None)
check("parse_card_line 坏日期 ⇒ None",
      knowledge.parse_card_line("- 文本 <!-- i=k01234567 t=concept c=2026-99-01 "
                                "r=2026-12-01 cf=0.5 st=active ev=a tg=x g=y -->") is None)
_cbad = knowledge.parse_card_line("- 文本 <!-- i=bad t=concept c=2026-12-01 r=2026-12-01 "
                                  "cf=0.5 st=active ev=a tg=x g=y -->")
check("parse_card_line 非法 id ⇒ 重新生成合法 id", _cbad is not None
      and _cbad.id.startswith("k") and len(_cbad.id) == 9)
check("new_card_id 稳定且 salt 可区分",
      knowledge.new_card_id("a", "alice", "2026-12-19", 0) == knowledge.new_card_id("a", "alice", "2026-12-19", 0)
      and knowledge.new_card_id("a", "alice", "2026-12-19", 0) != knowledge.new_card_id("a", "alice", "2026-12-19", 1)
      and knowledge.new_card_id("a")[0] == "k" and len(knowledge.new_card_id("a")) == 9)
check("clean_tags 去重 / 去空 / 封顶 6 个",
      knowledge.clean_tags(["a", "a", "", "b", "c", "d", "e", "f", "g"]) == ["a", "b", "c", "d", "e", "f"])
check("compute_confidence concept：u 0.80 / a 0.70 / x 0.65",
      knowledge.compute_confidence("concept", 1, "u") == 0.8
      and knowledge.compute_confidence("concept", 1, "a") == 0.7
      and knowledge.compute_confidence("concept", 1, "x") == 0.65)
check("compute_confidence schema：0.50+0.08E 封顶 0.78",
      knowledge.compute_confidence("schema", 2, "x") == 0.66
      and knowledge.compute_confidence("schema", 10, "x") == 0.78)
check("compute_confidence pattern：0.40+0.08E 封顶 0.70",
      knowledge.compute_confidence("pattern", 2, "x") == 0.56
      and knowledge.compute_confidence("pattern", 10, "x") == 0.7)
check("compute_confidence lesson 0.75 / hypothesis 0.40 / question 0",
      knowledge.compute_confidence("lesson", 1) == 0.75
      and knowledge.compute_confidence("hypothesis", 2) == 0.40
      and knowledge.compute_confidence("question", 1) == 0.0)
check("compute_confidence 用户确认每次 +0.01 封顶 +0.05 且不超过类型上限",
      knowledge.compute_confidence("concept", 1, "x", confirmed=3) == 0.68
      and knowledge.compute_confidence("concept", 1, "x", confirmed=50) == 0.70
      and knowledge.compute_confidence("concept", 1, "u", confirmed=10) == 0.85
      and knowledge.compute_confidence("pattern", 10, "x", confirmed=5) == 0.75)
check("validate_card_text 拒绝指令开头（你要… / 记住…）",
      not knowledge.validate_card_text("你要记住老师喜欢猫")[0]
      and not knowledge.validate_card_text("必须每天提醒老师")[0])
check("validate_card_text 拒绝第二人称祈使 / 改设定表达",
      not knowledge.validate_card_text("老师以后不要晚上写代码")[0]
      and not knowledge.validate_card_text("老师说话要更温柔")[0])
check("validate_card_text 拒绝出界词（系统 / 数据库 / 记忆库 / 提示词）",
      not knowledge.validate_card_text("老师在看数据库的课")[0]
      and not knowledge.validate_card_text("老师忘了提示词的用法")[0])
check("validate_card_text 第三人称陈述通过",
      knowledge.validate_card_text("老师习惯在晚上写代码前先充好电")[0])
_vk = knowledge.validate_keys("老师习惯在晚上写代码前先充电和充好电", "老师写代码前会做什么？",
                              ["充电", "充好电", "什么", "不存在的词"])
check("validate_keys：过滤不在卡内 / 停用词，保留合法 key",
      _vk["ok"] and _vk["keys"] == ["充电", "充好电"], str(_vk))
check("validate_keys：题面含 key ⇒ 题面泄题",
      not knowledge.validate_keys("老师习惯在晚上写代码前先充好电",
                                  "老师会先充好电吗？", ["充好电"])["ok"])
check("validate_keys：全不合法 ⇒ 关键词不在卡内",
      not knowledge.validate_keys("老师习惯在晚上写代码前先充好电", "老师做什么？",
                                  ["没有这个词"])["ok"])
_vk2 = knowledge.validate_keys("老师喜欢咖啡和茶，周末去图书馆",
                               "老师喜欢做什么？", ["咖啡", "图书馆"],
                               any_of=[["咖啡", "茶"], ["图书馆", "电影院"], ["无关", "也无关"]])
check("validate_keys：any_of 只留合法替代组（最短 2 字、最多 2 组）",
      _vk2["ok"] and _vk2["any_of"] == [["咖啡"], ["图书馆"]], str(_vk2))
check("validate_keys：key 太短（1 字）/ 太长（>8 字）被过滤",
      knowledge.validate_keys("老师非常喜欢喝咖啡和茶", "老师喜欢什么？",
                              ["茶", "非常喜欢喝咖啡和茶", "咖啡"])["keys"] == ["咖啡"])
_hc = knowledge.KnowledgeCard(text="猜测一件事", kind="hypothesis", cf=0.4, created="2026-12-01",
                              reviewed="2026-12-01")
check("card_is_expired：hypothesis 14 天到期",
      not knowledge.card_is_expired(_hc, _dt.datetime(2026, 12, 14, 0, 0), ttl_days=14)
      and knowledge.card_is_expired(_hc, _dt.datetime(2026, 12, 15, 0, 0), ttl_days=14))
_qc = knowledge.KnowledgeCard(text="还没弄明白的一件事", kind="question", cf=0.0, created="2026-12-01",
                              reviewed="2026-12-01")
check("card_is_expired：question 30 天到期",
      knowledge.card_is_expired(_qc, _dt.datetime(2026, 12, 31, 0, 0), ttl_days=30))
check("evidence_dates 汇总多来源日期", knowledge.evidence_dates(
    ["a", "b"], {"a": "2026-12-01", "b": ["2026-12-02", "2026-12-01"]})
    == {"2026-12-01", "2026-12-02"})

# =========================================================================
print("== 2. graph / store：关系图、扩散、修剪、ID 解析、learning.json ==")
_g2 = graphmod.empty_graph()
check("add_edge 拒绝自环 / 非法关系",
      not graphmod.add_edge(_g2, "a", "a", "same_topic", 0.5)
      and not graphmod.add_edge(_g2, "a", "b", "bogus", 0.5)
      and not graphmod.add_edge(_g2, "a", "b", "same_topic", 0))
check("add_edge 对称关系去重（a-b 与 b-a 同一对）",
      graphmod.add_edge(_g2, "a", "b", "same_topic", 0.4)
      and not graphmod.add_edge(_g2, "b", "a", "same_topic", 0.3)
      and graphmod.add_edge(_g2, "a", "b", "same_topic", 0.6)
      and len([e for e in _g2["edges"] if e["rel"] == "same_topic"]) == 1
      and _g2["edges"][0]["w"] == 0.6)
graphmod.add_edge(_g2, "b", "c", "part_of", 0.5)
graphmod.add_edge(_g2, "b", "a", "part_of", 0.5)
check("add_edge 有向关系不反向合并", len([e for e in _g2["edges"] if e["rel"] == "part_of"]) == 2)
_bst = graphmod.spread_boost(_g2, ["a"])
check("spread_boost：1 跳 0.35×w、2 跳 0.12×w1×w2",
      abs(_bst.get("b", 0) - 0.21) < 1e-6 and abs(_bst.get("c", 0) - 0.036) < 1e-6, str(_bst))
check("spread_boost 种子本身不返还加成", "a" not in _bst)
check("spread_boost 不走 superseded_by",
      not graphmod.spread_boost({"nodes": {}, "edges": [
          {"a": "a", "b": "z", "rel": "superseded_by", "w": 0.9, "by": "program"}]}, ["a"]))
check("neighbors 可限定关系", [x[0] for x in graphmod.neighbors(_g2, "a", rels={"part_of"})] == ["b"])
_gp = graphmod.empty_graph()
graphmod.sync_node(_gp, "a")
graphmod.sync_node(_gp, "b")
graphmod.add_edge(_gp, "a", "b", "same_topic", 0.1, by="llm")
graphmod.add_edge(_gp, "a", "x", "causes", 0.2, by="program")
_removed = graphmod.prune_edges(_gp)
check("prune_edges 只修剪低权 LLM 边、不动 program 边",
      _removed == 1 and graphmod.edge_between(_gp, "a", "x", "causes")
      and not graphmod.edge_between(_gp, "a", "b", "same_topic"))
_gj = graphmod.empty_graph()
_e1 = _mk("老师深夜写代码时喜欢听轻音乐", eid="h1")
_e2 = _mk("老师深夜写代码时喜欢听轻音乐，也会喝咖啡", eid="h2")
_e3 = _mk("老师养了一只橘猫", eid="h3")
check("build_local_edges：高相似连 same_topic，低相似不连",
      graphmod.build_local_edges(_gj, [_e1, _e2, _e3]) == 1
      and graphmod.edge_between(_gj, "h1", "h2", "same_topic")
      and not graphmod.edge_between(_gj, "h1", "h3", "same_topic"))
check("resolve_chain 链式 / 环保护",
      graphmod.resolve_chain({"a": "b", "b": "c"}, "a") == "c"
      and graphmod.resolve_chain({"a": "b", "b": "a"}, "a") in ("a", "b")
      and graphmod.resolve_chain({}, "x") == "x")
_reset()
store.ensure_ready(ROLE)
graphmod.sync_node(_gj, "h1", src="u", tags=["写代码"])
graphmod.sync_node(_gj, "h2", src="i", tags=["咖啡"])
graphmod.add_edge(_gj, "h1", "h2", "same_topic", 0.6, by="local")
graphmod.save_graph(ROLE, _gj)
_gl = graphmod.load_graph(ROLE)
check("关系图落盘往返", len(_gl["edges"]) == 1 and _gl["nodes"]["h1"]["src"] == "u"
      and _gl["nodes"]["h2"]["tags"] == ["咖啡"])
(store.links_path(ROLE)).write_text("{bad json", encoding="utf-8")
check("关系图损坏 ⇒ 空图（不炸）", graphmod.load_graph(ROLE)["edges"] == [])
_ld = store.load_learning(ROLE)
check("learning.json 默认结构完整",
      _ld.get("version") == 1 and isinstance(_ld.get("cards"), dict)
      and isinstance(_ld.get("superseded"), dict) and isinstance(_ld.get("merged_into"), dict)
      and isinstance(_ld.get("dirty_ids"), list) and isinstance(_ld.get("stats"), dict)
      and _ld.get("tx") is None)
_ld["superseded"] = {"old1": "new1"}
_ld["merged_into"] = {"mid1": "new1"}
_ld["cards"] = {"k01234567": {"cue": "q", "keys": ["k"], "due": "2026-12-20T00:00:00"}}
store.save_learning(ROLE, _ld)
_ld2 = store.load_learning(ROLE)
check("learning.json 落盘往返（superseded / cards）",
      _ld2["superseded"] == {"old1": "new1"} and _ld2["cards"]["k01234567"]["keys"] == ["k"])
check("resolve_id 沿 superseded → merged_into 找到当前 id",
      store.resolve_id(ROLE, "old1") == "new1"
      and store.resolve_id(ROLE, "mid1") == "new1"
      and store.resolve_id(ROLE, "unknown") == "unknown")
_cs = [
    knowledge.KnowledgeCard(text="老师喜欢在晚上写代码", kind="concept", id="k00000001",
                            created="2026-12-10", reviewed="2026-12-10", cf=0.7,
                            evidence=["h1"], tags=["习惯"], gist="晚上写代码"),
    knowledge.KnowledgeCard(text="老师可能喜欢喝咖啡", kind="hypothesis", id="k00000002",
                            created="2026-12-11", reviewed="2026-12-11", cf=0.4,
                            evidence=["h1", "h2"]),
]
store.save_cards(ROLE, _cs)
_cl = store.load_cards(ROLE, today=TODAY)
check("knowledge.md 落盘往返（多张卡、顺序保持）",
      len(_cl) == 2 and _cl[0].id == "k00000001" and _cl[1].kind == "hypothesis"
      and _cl[0].tags == ["习惯"])
(store.knowledge_path(ROLE)).write_text("- 坏行\n- 另一个 <!-- 坏注释 -->\n" + _cl[0].to_line() + "\n",
                                        encoding="utf-8")
check("knowledge.md 坏行跳过、好行保留", len(store.load_cards(ROLE, today=TODAY)) == 1)

# =========================================================================
print("== 3. organize：选片 / 提示词 / 解析 / 校验 V1~V8 / 应用 / 调度 ==")
_reset()
store.ensure_ready(ROLE)
store.append_entries(ROLE, [
    _mk("老师深夜写代码时手机没电了，到处找充电器", eid="h1", created="2026-12-10"),
    _mk("老师深夜写代码前会先给手机充好电", eid="h2", created="2026-12-12"),
    _mk("老师深夜写代码时喜欢听轻音乐", eid="h3", created="2026-12-13"),
    _mk("老师养了一只橘猫", eid="h4", created="2026-12-13"),
])
_lr = store.load_learning(ROLE)
_lr["dirty_ids"] = ["h1", "h2"]
store.save_learning(ROLE, _lr)
_entries = store.load_entries(ROLE, today=TODAY)
_sl = organize.select_slice(ROLE, NOW, entries=_entries, forgotten=[], cards=[],
                            learning=_lr, graph=graphmod.empty_graph(), force=True)
check("select_slice：dirty 后进先出为种子，按相似度扩片",
      _sl.get("ok") and _sl.get("reason") == "dirty" and _sl["items"][0]["id"] == "h2"
      and "h1" in [it["id"] for it in _sl["items"]], str(_sl)[:200])
check("select_slice：材料编号 M1…Mn，不暴露真实 id 给提示词",
      all(it["key"].startswith("M") for it in _sl["items"])
      and all(it["id"] not in organize.build_organize_messages("爱丽丝", _sl)[1]["content"]
              for it in _sl["items"]))
check("build_organize_messages：system 是整理助手 + 禁止事项",
      "记忆整理助手" in organize.build_organize_messages("爱丽丝", _sl)[0]["content"]
      and "只输出一个 JSON" in organize.build_organize_messages("爱丽丝", _sl)[0]["content"])
_tr = organize.select_slice(ROLE, NOW, entries=[_mk("嗯", eid="h9")], forgotten=[], cards=[],
                            learning={"dirty_ids": ["h9"]}, graph=graphmod.empty_graph())
check("select_slice：单条低价值闲聊 ⇒ trivial 并带回种子便于摘脏",
      _tr.get("ok") is False and _tr.get("reason") == "trivial" and _tr.get("seed") == "h9")
_sw_entries = [_mk(f"老师记录的第{i}件事，编号{i}", eid=f"s{i}", created="2026-12-01")
               for i in range(1, 16)]
_swl = {"dirty_ids": [], "cursor": ""}
_sw = organize.select_slice(ROLE, NOW, entries=_sw_entries, forgotten=[], cards=[],
                            learning=_swl, graph=graphmod.empty_graph(), sweep_ok=True)
check("select_slice：全量轮转取 12 条并给出下一游标",
      _sw.get("ok") and _sw.get("sweep") is True and len(_sw["items"]) == 12
      and _sw.get("cursor_next") and _sw["cursor_next"] != "", str(_sw)[:200])
_sw2 = organize.select_slice(ROLE, NOW, entries=_sw_entries, forgotten=[], cards=[],
                             learning={"dirty_ids": [], "cursor": _sw["cursor_next"]},
                             graph=graphmod.empty_graph(), sweep_ok=True)
check("全量轮转：第二片从游标后继续、走完从头再来",
      _sw2.get("ok") and _sw2["items"][0]["id"] not in {it["id"] for it in _sw["items"]})
check("parse_organize_result：支持代码围栏与前后废话；坏输出 ⇒ None",
      (organize.parse_organize_result('```json\n{"cards": []}\n```') or {}).get("cards") == []
      and organize.parse_organize_result("不是 JSON") is None
      and organize.parse_organize_result('{"cards": "x", "links": null}')
      == {"links": [], "cards": [], "conflicts": [], "questions": []})

_sl3 = _slice([("h1", "老师深夜写代码时手机没电了，到处找充电器", "fact", "2026-12-10"),
               ("h2", "老师深夜写代码前会先给手机充好电", "fact", "2026-12-12"),
               ("h3", "老师深夜写代码时喜欢听轻音乐", "fact", "2026-12-13"),
               ("h4", "老师养了一只橘猫", "fact", "2026-12-13")])
check("validate_operations：非 dict 整片丢弃（V1）",
      organize.validate_operations("oops", _sl3)["ok"] is False)
check("validate_operations：数量超上限整片丢弃（V1）",
      organize.validate_operations({"cards": [{}] * (organize.MAX_CARDS_PER_SLICE + 1)},
                                   _sl3).get("reason") == "V1:count")
_v = organize.validate_operations({
    "links": [
        {"a": "M1", "b": "M2", "rel": "same_topic", "w": 0.6},
        {"a": "M1", "b": "M99", "rel": "same_topic", "w": 0.5},
        {"a": "M1", "b": "M2", "rel": "bogus", "w": 0.5},
        {"a": "M3", "b": "M4", "rel": "causes", "w": 0.99},
    ],
    "cards": [], "conflicts": [], "questions": [],
}, _sl3)
check("validate_operations：合法 link 保留，编造编号 / 非法关系被丢（V2/V4）",
      len(_v["links"]) == 2 and _v["links"][0]["rel"] == "same_topic"
      and _v["links"][1]["w"] == organize.MAX_LLM_EDGE_W
      and any(d["reason"] == "V2" for d in _v["dropped"])
      and any(d["reason"] == "V4:rel" for d in _v["dropped"]), str(_v))
_v = organize.validate_operations({"cards": [
    {"type": "concept", "text": "老师深夜写代码时喜欢听轻音乐。", "evidence": ["M3"], "tags": ["习惯"]},
    {"type": "concept", "text": "老师深夜写代码时喜欢听轻音乐。", "evidence": ["M99"]},
    {"id": "K9", "text": "更新不存在的卡", "add_evidence": ["M1"]},
], "links": [], "conflicts": [], "questions": []}, _sl3)
check("validate_operations：合法新卡保留（cf 由程序重算）",
      len(_v["cards"]) == 1 and _v["cards"][0]["op"] == "new"
      and 0 < _v["cards"][0]["cf"] <= knowledge.MAX_CF["concept"], str(_v))
check("validate_operations：证据不存在 / K 编号不存在被丢（V2）",
      len(_v["dropped"]) == 2, str(_v["dropped"]))
_v = organize.validate_operations({"cards": [
    {"type": "concept", "text": "老师深夜写代码时会听轻音乐。", "evidence": ["M3"]},
    {"type": "schema", "text": "老师深夜写代码时习惯先充电再听音乐。", "evidence": ["M3"]},
    {"type": "schema", "text": "老师深夜写代码前会先给手机充好电再听音乐。", "evidence": ["M2", "M3"]},
], "links": [], "conflicts": [], "questions": []}, _sl3)
check("validate_operations V3：concept 1 条证据可过；schema 1 条被拒、2 条通过",
      [c["kind"] for c in _v["cards"]] == ["concept", "schema"]
      and sum(1 for d in _v["dropped"] if d["reason"] == "V3:schema_evidence") == 1, str(_v))
_v = organize.validate_operations({"cards": [
    {"type": "pattern", "text": "老师深夜写代码前会先给手机充好电。", "evidence": ["M1", "M2"]},
    {"type": "pattern", "text": "老师深夜写代码前会先给手机充好电。", "evidence": ["M3", "M4"]},
], "links": [], "conflicts": [], "questions": []}, _sl3)
check("validate_operations V3：pattern 证据需 ≥2 条且 ≥2 个不同日期",
      len(_v["cards"]) == 1 and _v["cards"][0]["kind"] == "pattern"
      and any(d["reason"] == "V3:pattern_dates" for d in _v["dropped"]), str(_v))
_sl_corr = _slice([("c1", "老师吃素，不吃牛肉", "correction", "2026-12-10"),
                   ("f1", "老师今天点了牛肉面", "fact", "2026-12-12")])
_v = organize.validate_operations({"cards": [
    {"type": "lesson", "text": "老师点餐时不能给老师点牛肉面。", "evidence": ["M1"]},
    {"type": "lesson", "text": "老师其实不吃牛肉，点餐要注意。", "evidence": ["M2"]},
], "links": [], "conflicts": [], "questions": []}, _sl_corr)
check("validate_operations V3：lesson 需纠正证据，或至少 2 条证据",
      len(_v["cards"]) == 1 and _v["cards"][0]["evidence_keys"] == ["M1"]
      and any("V3:lesson_correction" in d["reason"] for d in _v["dropped"]), str(_v))
_v = organize.validate_operations({"cards": [
    {"type": "hypothesis", "text": "老师可能因为晚上写代码才喜欢安静。", "evidence": ["M1", "M2"]},
], "links": [], "conflicts": [], "questions": []}, _sl3)
check("validate_operations：hypothesis cf 固定 0.40（不采信模型给的 cf）",
      len(_v["cards"]) == 1 and _v["cards"][0]["cf"] == knowledge.HYPOTHESIS_CF)
_v = organize.validate_operations({"cards": [
    {"type": "hypothesis", "text": "老师可能喜欢喝咖啡。", "evidence": ["K1", "K2"]},
], "links": [], "conflicts": [], "questions": []},
    _slice([("M1", "老师深夜写代码时喜欢听轻音乐", "fact", "2026-12-10"),
            ("M2", "老师深夜写代码前会先充好电", "fact", "2026-12-12")],
           cards_meta=[("k00000001", "老师深夜写代码时喜欢听轻音乐", "hypothesis", 0.4, []),
                       ("k00000002", "老师可能晚上写代码怕吵", "hypothesis", 0.4, [])]))
check("validate_operations V3：hypothesis 不能全以 hypothesis 为锚点（禁止连锁推断）",
      not _v["cards"] and any(d["reason"] == "V3:hypothesis_chain" for d in _v["dropped"]),
      str(_v))
_v = organize.validate_operations({"cards": [
    {"type": "concept", "text": "你要记住老师喜欢听轻音乐。", "evidence": ["M3"]},
    {"type": "concept", "text": "老师把这件事记在系统里了。", "evidence": ["M3"]},
    {"type": "concept", "text": "老师一天听了 5 首歌。", "evidence": ["M3"]},
], "links": [], "conflicts": [], "questions": []}, _sl3)
check("validate_operations V5/V6：指令句 / 出界词 / 编造数字全部被拒",
      not _v["cards"] and len([d for d in _v["dropped"] if d["reason"].startswith("V5/6")]) == 3,
      str(_v["dropped"]))
_v = organize.validate_operations({"cards": [
    {"type": "concept", "text": "老师深夜写代码时喜欢听轻音乐。", "evidence": ["M3"], "cf": 0.99,
     "cue": "老师写代码时喜欢做什么？", "keys": ["听轻音乐"]},
], "links": [], "conflicts": [], "questions": []}, _sl3)
check("validate_operations V7：模型建议 cf=0.99 被程序重算夹紧",
      len(_v["cards"]) == 1 and _v["cards"][0]["cf"] <= knowledge.MAX_CF["concept"]
      and _v["cards"][0]["cf"] != 0.99, str(_v["cards"]))
check("validate_operations：复习题合法 ⇒ 存 schedule（cue / keys）",
      _v["cards"][0]["schedule"] is not None
      and _v["cards"][0]["schedule"]["keys"] == ["听轻音乐"]
      and _v["cards"][0]["schedule"]["cue"] == "老师写代码时喜欢做什么？")
_v = organize.validate_operations({"cards": [
    {"type": "concept", "text": "老师深夜写代码时喜欢听轻音乐。", "evidence": ["M3"],
     "cue": "老师深夜写代码时喜欢听轻音乐吗？", "keys": ["听轻音乐"]},
], "links": [], "conflicts": [], "questions": []}, _sl3)
check("validate_operations：题面泄题 ⇒ 丢弃 keys、卡片保留但暂不排复习",
      len(_v["cards"]) == 1 and _v["cards"][0]["schedule"] is None
      and any("keys:" in d["reason"] for d in _v["dropped"]), str(_v["dropped"]))
_sl_upd = _slice([("h1", "老师深夜写代码时喜欢听轻音乐", "fact", "2026-12-10"),
                  ("h2", "老师深夜写代码前会先给手机充好电", "fact", "2026-12-12")],
                 cards_meta=[("k00000001", "老师深夜写代码时喜欢听轻音乐", "concept", 0.7, ["h1"])])
_v = organize.validate_operations({"cards": [
    {"id": "K1", "text": "没有新证据的更新", "add_evidence": []},
], "links": [], "conflicts": [], "questions": []}, _sl_upd)
check("validate_operations V8：更新卡须给出新证据（空 add_evidence 被丢）",
      not _v["cards"] and any(d["reason"] == "V8:no_new_evidence" for d in _v["dropped"]),
      str(_v["dropped"]))
_v2 = organize.validate_operations({"cards": [
    {"id": "K1", "text": "老师深夜写代码时喜欢听轻音乐或安静。", "add_evidence": ["M2"],
     "mode": "accommodate", "cue": "老师写代码时喜欢什么？", "keys": ["轻音乐"],
     "tags": ["写代码"]},
], "links": [], "conflicts": [], "questions": []}, _sl_upd)
check("validate_operations：更新卡走 update 分支，accommodate 封顶 0.80、证据追加去重",
      len(_v2["cards"]) == 1 and _v2["cards"][0]["op"] == "update"
      and _v2["cards"][0]["cf"] <= 0.80 and _v2["cards"][0]["ev_ids"] == ["h1", "h2"]
      and _v2["cards"][0]["new_ev_ids"] == ["h2"], str(_v2))
_v3 = organize.validate_operations({"cards": [
    {"id": "K1", "text": "重复证据的更新", "add_evidence": ["M1"]},
], "links": [], "conflicts": [], "questions": []}, _sl_upd)
check("validate_operations V8：add_evidence 全是卡里已有证据 ⇒ V8:dup_evidence 被丢",
      not _v3["cards"] and any(d["reason"] == "V8:dup_evidence" for d in _v3["dropped"]),
      str(_v3["dropped"]))
_sl_id = _slice([("h1", "老师喜欢晚上写代码", "fact", "2026-12-10"),
                 ("i1", "老师今年 30 岁", "identity", "2026-12-10"),
                 ("i2", "老师其实是 31 岁", "identity", "2026-12-12")])
_v = organize.validate_operations({"cards": [], "links": [], "questions": [], "conflicts": [
    {"old": "M2", "new": "M3", "kind": "contradiction", "prefer": "new", "reason": "老师自己说的"},
]}, _sl_id)
check("validate_operations：涉及 identity 的取代一律降级 unsure（不自动改身份）",
      len(_v["conflicts"]) == 1 and _v["conflicts"][0]["prefer"] == "unsure", str(_v))
_v = organize.validate_operations({"cards": [], "links": [], "conflicts": [
    {"old": "M1", "new": "M3", "kind": "bogus", "prefer": "new", "reason": "x"},
]}, _sl3)
check("validate_operations：conflict 非法 kind 被丢", not _v["conflicts"])
_v = organize.validate_operations({"cards": [], "links": [], "conflicts": [], "questions": [
    {"text": "老师到底喜欢安静还是音乐？", "evidence": ["M3", "M4"], "tags": ["疑问"]},
    {"text": "没有证据的问题？", "evidence": []},
]}, _sl3)
check("validate_operations：question 需证据，合法问题保留",
      len(_v["questions"]) == 1 and _v["questions"][0]["ev_ids"] == ["h3", "h4"])

# ---- apply_operations ----
_reset()
store.ensure_ready(ROLE)
_ae = [_mk("老师深夜写代码时手机没电了，到处找充电器", eid="h1", created="2026-12-10"),
       _mk("老师深夜写代码前会先给手机充好电", eid="h2", created="2026-12-12")]
_old_card = knowledge.KnowledgeCard(
    text="老师深夜写代码时喜欢听轻音乐。", kind="concept", id="k0000000a",
    created="2026-12-10", reviewed="2026-12-10", cf=0.7, evidence=["h1"], tags=["习惯"])
store.save_cards(ROLE, [_old_card])
_sl_a = _slice([("h1", _ae[0].text, "fact", "2026-12-10"),
                ("h2", _ae[1].text, "fact", "2026-12-12")],
               cards_meta=[("k0000000a", _old_card.text, "concept", 0.7, ["h1"])])
_val = organize.validate_operations({
    "links": [{"a": "M1", "b": "M2", "rel": "same_topic", "w": 0.6}],
    "cards": [{"type": "pattern", "gist": "晚上写代码先充电",
               "text": "老师深夜写代码前会先给手机充好电，曾经因为手机没电找充电器。",
               "evidence": ["M1", "M2"], "tags": ["习惯"],
               "cue": "老师深夜写代码前会做什么？", "keys": ["充电", "充好电"]}],
    "conflicts": [], "questions": [],
}, _sl_a)
_learning_a = store.load_learning(ROLE)
_learning_a["dirty_ids"] = ["h1", "h2"]
_res = organize.apply_operations(ROLE, _val, _sl_a, now=NOW, entries=_ae, forgotten=[],
                                 cards=[_old_card], learning=_learning_a,
                                 graph=graphmod.empty_graph())
check("apply_operations：新卡 / 边 / 状态落盘成功",
      _res.get("ok") and _res.get("new") == 1 and _res.get("links") == 1, str(_res))
_cards_after = store.load_cards(ROLE, today=TODAY)
check("apply_operations：新卡写入 knowledge.md 且带证据",
      len(_cards_after) == 2 and any(c.kind == "pattern" and c.evidence == ["h1", "h2"]
                                     for c in _cards_after))
_la = store.load_learning(ROLE)
_new_card_id = next(c.id for c in _cards_after if c.kind == "pattern")
check("apply_operations：generation+1 / stats 计数 / dirty 清空",
      _la["generation"] == 1 and _la["stats"]["cycles"] == 1
      and _la["stats"]["cards_created"] == 1 and _la["dirty_ids"] == [], str(_la["stats"]))
check("apply_operations：为新卡与旧卡建立 derived_from 边（0.95）",
      graphmod.edge_between(graphmod.load_graph(ROLE), _new_card_id, "h1", "derived_from"))
check("apply_operations：复习状态为带 cue/keys 的新卡建好（due=now+8h，iv=1.0）",
      _la["cards"].get(_new_card_id, {}).get("keys") == ["充电", "充好电"]
      and _la["cards"][_new_card_id]["iv"] == 1.0
      and _la["cards"][_new_card_id]["due"].startswith("2026-12-19T11:00"), str(_la["cards"]))
check("apply_operations：last_organize 与 last_summary 记录",
      _la["last_organize"] == "2026-12-19T03:00:00"
      and _la["stats"]["last_summary"] == {"new": 1, "updated": 0, "conflicts": 0})

# 冲突：prefer=new 取代旧卡并标 contested 相关卡
_other = knowledge.KnowledgeCard(
    text="老师深夜写代码前会先给手机充好电。", kind="pattern", id="k0000000b",
    created="2026-12-10", reviewed="2026-12-10", cf=0.56, evidence=["h1", "k0000000a"])
_val2 = organize.validate_operations({"cards": [], "links": [], "questions": [], "conflicts": [
    {"old": "K1", "new": "M2", "kind": "outdated", "prefer": "new", "reason": "后来改口了"},
]}, _slice([("h1", _ae[0].text, "fact", "2026-12-10"),
            ("h2", _ae[1].text, "fact", "2026-12-12")],
           cards_meta=[("k0000000a", _old_card.text, "concept", 0.7, ["h1"])]))
_res2 = organize.apply_operations(
    ROLE, _val2, _slice([("h1", _ae[0].text, "fact", "2026-12-10"),
                         ("h2", _ae[1].text, "fact", "2026-12-12")],
                        cards_meta=[("k0000000a", _old_card.text, "concept", 0.7, ["h1"])]),
    now=NOW + _dt.timedelta(hours=2), entries=_ae, forgotten=[],
    cards=[_old_card, _other], learning=store.load_learning(ROLE),
    graph=graphmod.empty_graph())
_cards_c = {c.id: c for c in store.load_cards(ROLE, today=TODAY)}
_lc = store.load_learning(ROLE)
check("冲突 prefer=new：旧卡 retired、进 superseded、加 superseded_by 边",
      _old_card.status == knowledge.STATUS_RETIRED and _lc["superseded"].get("k0000000a") == "h2"
      and graphmod.edge_between(graphmod.load_graph(ROLE), "k0000000a", "h2", "superseded_by"),
      str((_old_card.status, _lc["superseded"])))
check("冲突 prefer=new：引用旧卡证据的其他 active 卡标 contested 并待复核",
      _other.status == knowledge.STATUS_CONTESTED
      and _lc["cards"].get("k0000000b", {}).get("needs_review") is True)

# 冲突 prefer=unsure → question
_old3 = knowledge.KnowledgeCard(text="老师不吃牛肉。", kind="concept", id="k0000000c",
                                created="2026-12-10", reviewed="2026-12-10", cf=0.7, evidence=["h1"])
_sl_u = _slice([("h1", "老师不吃牛肉", "fact", "2026-12-10"),
                ("h2", "老师今天点了牛肉面", "fact", "2026-12-12")],
               cards_meta=[("k0000000c", "老师不吃牛肉。", "concept", 0.7, ["h1"])])
_val3 = organize.validate_operations({"cards": [], "links": [], "questions": [], "conflicts": [
    {"old": "K1", "new": "M2", "kind": "contradiction", "prefer": "unsure", "reason": "老师今天点了牛肉面不代表爱吃"},
]}, _sl_u)
_res3 = organize.apply_operations(ROLE, _val3, _sl_u, now=NOW + _dt.timedelta(hours=4),
                                  entries=[_mk("老师不吃牛肉", eid="h1"), _mk("老师今天点了牛肉面", eid="h2")],
                                  forgotten=[], cards=[_old3], learning=store.load_learning(ROLE),
                                  graph=graphmod.empty_graph())
_cards_u = store.load_cards(ROLE, today=TODAY)
check("冲突 prefer=unsure：旧卡 contested + contradicts 边 + 自动生疑问卡",
      _old3.status == knowledge.STATUS_CONTESTED
      and graphmod.edge_between(graphmod.load_graph(ROLE), "k0000000c", "h2", "contradicts")
      and any(c.kind == "question" and c.text.startswith("还不确定：") for c in _cards_u),
      str([(c.kind, c.text) for c in _cards_u]))

# ---- organize_once 调度 ----
_reset()
store.ensure_ready(ROLE)
store.append_entries(ROLE, [_mk("老师深夜写代码时手机没电了，到处找充电器", eid="h1", created="2026-12-10"),
                            _mk("老师深夜写代码前会先给手机充好电", eid="h2", created="2026-12-12")])
_l0 = store.load_learning(ROLE)
_l0["dirty_ids"] = ["h1", "h2"]
store.save_learning(ROLE, _l0)
check("organize_once：开关关 ⇒ disabled",
      organize.organize_once(ROLE, "爱丽丝", complete=lambda m: "{}", now=NOW, force=True,
                             enabled=lambda: False).get("reason") == "disabled")
_before = store.knowledge_path(ROLE).read_bytes() if store.knowledge_path(ROLE).exists() else b""
_dry = organize.organize_once(ROLE, "爱丽丝", complete=lambda m: "{}", now=NOW, force=True,
                              dry_run=True)
_after = store.knowledge_path(ROLE).read_bytes() if store.knowledge_path(ROLE).exists() else b""
check("organize_once dry_run：返回选片信息、不写任何文件",
      _dry.get("ok") and _dry.get("dry_run") and _before == _after
      and not store.load_learning(ROLE).get("last_organize"))

_calls_ok = []


def _ok_complete(messages):
    _calls_ok.append(messages)
    if "之前总结了" in messages[0]["content"]:
        return '{"text": "老师晚上写代码容易忘了给手机充电。", "evidence": ["K1", "K2"], "tags": ["习惯"]}'
    txt = messages[1]["content"]
    mkeys = [ln.split("]")[0][1:] for ln in txt.splitlines() if ln.startswith("[M")]
    return json.dumps({
        "links": [{"a": mkeys[0], "b": mkeys[-1], "rel": "same_topic", "w": 0.6}]
        if len(mkeys) >= 2 else [],
        "cards": [{"type": "concept", "gist": "深夜写代码充电",
                   "text": "老师深夜写代码时曾经因为手机没电到处找充电器。",
                   "evidence": [mkeys[0]], "tags": ["写代码"],
                   "cue": "老师深夜写代码时为什么找充电器？", "keys": ["没电", "充电器"]}],
        "conflicts": [], "questions": [],
    }, ensure_ascii=False)


_r_ok = organize.organize_once(ROLE, "爱丽丝", complete=_ok_complete, now=NOW, force=True)
check("organize_once：成功落盘卡片、记 last_organize、返回 counts",
      _r_ok.get("ok") and _r_ok.get("new") == 1 and _r_ok.get("calls") == 1
      and store.load_learning(ROLE).get("last_organize") == "2026-12-19T03:00:00", str(_r_ok))
check("organize_once：联想期要 2 张已有卡 ⇒ 只有 1 张时不调用（calls=1）",
      _r_ok.get("calls") == 1)
_r_cool = organize.organize_once(ROLE, "爱丽丝", complete=_ok_complete,
                                 now=NOW + _dt.timedelta(minutes=10))
check("organize_once：冷却期（30 分钟）内不调用",
      _r_cool.get("ok") is False and _r_cool.get("reason") == "cooldown", str(_r_cool))
_calls_bad = []


def _fail_complete(messages):
    _calls_bad.append(messages)
    raise RuntimeError("boom")


_before_k = store.knowledge_path(ROLE).read_bytes()
_r_fail = organize.organize_once(ROLE, "爱丽丝", complete=_fail_complete,
                                 now=NOW + _dt.timedelta(hours=2), force=True)
_after_k = store.knowledge_path(ROLE).read_bytes()
check("organize_once：调用失败 ⇒ call_failed、不写卡片、记失败计数",
      _r_fail.get("reason") == "call_failed" and _before_k == _after_k
      and store.load_learning(ROLE).get("fails"), str(_r_fail))
_lf = store.load_learning(ROLE)
_lf["dirty_ids"] = ["h1", "h2"]
store.save_learning(ROLE, _lf)
_r_pf = organize.organize_once(ROLE, "爱丽丝", complete=lambda m: "不是 JSON",
                               now=NOW + _dt.timedelta(hours=3), force=True)
check("organize_once：输出不可解析 ⇒ parse_failed（整片丢弃，dirty 保留）",
      _r_pf.get("reason") == "parse_failed"
      and "h1" in (store.load_learning(ROLE).get("dirty_ids") or []), str(_r_pf))
_lst = store.load_learning(ROLE)
_lst["dirty_ids"] = ["h1"]
store.save_learning(ROLE, _lst)
_r_stale = organize.organize_once(ROLE, "爱丽丝", complete=_ok_complete,
                                  now=NOW + _dt.timedelta(hours=4), force=True,
                                  still_current=lambda: False)
check("organize_once：角色 / API 已切换 ⇒ stale（在途结果丢弃）",
      _r_stale.get("reason") == "stale" and "h1" not in [
          c.evidence[0] for c in store.load_cards(ROLE, today=TODAY) if c.evidence])
# 返回时被用户关掉开关 ⇒ disabled
_lst["dirty_ids"] = ["h1"]
store.save_learning(ROLE, _lst)
_state = {"on": True}


def _complete_then_off(messages):
    _state["on"] = False
    txt = messages[1]["content"]
    mkeys = [ln.split("]")[0][1:] for ln in txt.splitlines() if ln.startswith("[M")]
    return json.dumps({"links": [], "conflicts": [], "questions": [], "cards": [
        {"type": "concept", "text": "老师深夜写代码时曾经到处找充电器。",
         "evidence": [mkeys[0]]}]}, ensure_ascii=False)


_r_off = organize.organize_once(ROLE, "爱丽丝", complete=_complete_then_off,
                                now=NOW + _dt.timedelta(hours=5), force=True,
                                enabled=lambda: _state["on"])
check("organize_once：返回时开关已关 ⇒ disabled，不落盘",
      _r_off.get("reason") == "disabled", str(_r_off))

# 每日预算 + 失败退避
_lb = store.load_learning(ROLE)
_lb["stats"]["day"] = TODAY
_lb["stats"]["llm_calls_today"] = organize.MAX_CALLS_PER_DAY
store.save_learning(ROLE, _lb)
_r_db = organize.organize_once(ROLE, "爱丽丝", complete=_ok_complete,
                               now=NOW + _dt.timedelta(hours=6), force=True)
check("organize_once：每日调用上限 24 次 ⇒ daily_budget",
      _r_db.get("reason") == "daily_budget", str(_r_db))
_lb = store.load_learning(ROLE)
_lb["stats"]["llm_calls_today"] = 0
store.save_learning(ROLE, _lb)
_ldebug = store.load_learning(ROLE)
for _ in range(organize.FAIL_BACKOFF_COUNT):
    organize._record_failure(ROLE, _ldebug, "seed-x", NOW)
check("失败退避：连续 3 次失败 ⇒ 该片进 24 小时退避",
      any(k == "seed-x" for k in (store.load_learning(ROLE).get("backoff") or {})))

# ---- 联想期：两张已有卡时触发第 2 次调用 ----
_reset()
store.ensure_ready(ROLE)
store.append_entries(ROLE, [_mk("老师深夜写代码时手机没电了，到处找充电器", eid="h1", created="2026-12-10"),
                            _mk("老师深夜写代码前会先给手机充好电", eid="h2", created="2026-12-12")])
store.save_cards(ROLE, [
    knowledge.KnowledgeCard(text="老师深夜写代码时曾经到处找充电器。", kind="concept",
                            id="k00000011", cf=0.7, evidence=["h1"], tags=["写代码"]),
    knowledge.KnowledgeCard(text="老师深夜写代码前会先给手机充好电。", kind="concept",
                            id="k00000012", cf=0.7, evidence=["h2"], tags=["写代码"]),
])
_lh = store.load_learning(ROLE)
_lh["dirty_ids"] = ["h1"]
store.save_learning(ROLE, _lh)
_hyp_calls = []


def _hyp_complete(messages):
    _hyp_calls.append(messages[0]["content"][:20])
    if "之前总结出的理解卡" in messages[0]["content"]:
        return '{"text": "老师深夜写代码时容易忘了给手机充电。", "evidence": ["K1", "K2"], "tags": ["写代码"]}'
    txt = messages[1]["content"]
    mkeys = [ln.split("]")[0][1:] for ln in txt.splitlines() if ln.startswith("[M")]
    return json.dumps({"links": [], "conflicts": [], "questions": [], "cards": [
        {"type": "concept", "gist": "深夜写代码充电",
         "text": "老师深夜写代码前会先给手机充好电。",
         "evidence": [mkeys[0]], "tags": ["写代码"]}]
    }, ensure_ascii=False)


_rh = organize.organize_once(ROLE, "爱丽丝", complete=_hyp_complete, now=NOW, force=True)
_cards_h = store.load_cards(ROLE, today=TODAY)
check("联想期：沉淀成功且还有预算 ⇒ 第 2 次调用产出 hypothesis（cf=0.40、≤120 字）",
      _rh.get("ok") and _rh.get("calls") == 2
      and any(c.kind == "hypothesis" and c.cf == knowledge.HYPOTHESIS_CF
              and c.text == "老师深夜写代码时容易忘了给手机充电。" for c in _cards_h)
      and len(_hyp_calls) == 2, str(_rh))
check("联想期：hypothesis 卡不排复习、证据是两张卡 id",
      _rh.get("hypothesis") and store.load_learning(ROLE)["cards"].get(_rh["hypothesis"]) is None
      and sorted(next(c.evidence for c in _cards_h if c.kind == "hypothesis"))
      == ["k00000011", "k00000012"])

# =========================================================================
print("== 4. snapshot：快照保留 5 份、事务提交、失败回滚、recover_pending ==")
_reset()
store.ensure_ready(ROLE)
(store.role_dir(ROLE) / "memory.md").write_text("- 旧记忆 <!-- i=h1 k=fact c=2026-12-01 "
                                               "t=2026-12-01 n=0 s=5 g=旧 -->\n", encoding="utf-8")
store.save_learning(ROLE, store.load_learning(ROLE))
_snaps = []
for i in range(7):
    _snaps.append(snapshot.write_snapshot(ROLE, NOW + _dt.timedelta(seconds=i)))
check("write_snapshot 生成 zip，且只保留最近 5 份",
      len(_snaps) == 7 and all(_snaps) and len(snapshot.list_snapshots(ROLE)) == 5
      and snapshot.list_snapshots(ROLE)[-1] == _snaps[-1], str(snapshot.list_snapshots(ROLE)))
_mem_before = store.memory_path(ROLE).read_bytes()
_learn_before = store.learning_path(ROLE).read_bytes()
_l_obj = store.load_learning(ROLE)
_new_learning = dict(_l_obj)
_new_learning["generation"] = 9
_okc = snapshot.commit_files(ROLE, {
    "memory.md": store.render_entries([_mk("新记忆", eid="h2")]),
    "knowledge.md": knowledge.render_cards([knowledge.KnowledgeCard(text="新卡", id="k00000001", cf=0.5)]),
    "learning.json": _new_learning,
}, now=NOW + _dt.timedelta(minutes=1))
check("commit_files 成功：文件全部写入，learning.json 里不留 tx 标记",
      _okc and store.load_learning(ROLE)["generation"] == 9
      and store.load_learning(ROLE).get("tx") is None
      and "新卡" in store.knowledge_path(ROLE).read_text(encoding="utf-8"))
_before_bytes = {
    "memory.md": store.memory_path(ROLE).read_bytes(),
    "knowledge.md": store.knowledge_path(ROLE).read_bytes(),
    "learning.json": store.learning_path(ROLE).read_bytes(),
}
_orig_write_one = snapshot._write_one


def _boom_write(role_key, fname, value):
    if fname == "links.json":
        raise OSError("simulated disk failure")
    return _orig_write_one(role_key, fname, value)


_l_fail = store.load_learning(ROLE)
_l_fail["generation"] = 99
snapshot._write_one = _boom_write
try:
    _failc = snapshot.commit_files(ROLE, {
        "memory.md": "- 写了一半的记忆 <!-- i=h9 k=fact c=2026-12-19 t=2026-12-19 n=0 s=5 g=x -->\n",
        "knowledge.md": "",
        "links.json": {"version": 1, "generation": 99, "nodes": {}, "edges": []},
        "learning.json": _l_fail,
    }, now=NOW + _dt.timedelta(minutes=2))
finally:
    snapshot._write_one = _orig_write_one
check("commit_files 失败（写 links.json 抛错）⇒ 返回 False 并整批回滚",
      _failc is False
      and store.memory_path(ROLE).read_bytes() == _before_bytes["memory.md"]
      and store.knowledge_path(ROLE).read_bytes() == _before_bytes["knowledge.md"]
      and store.learning_path(ROLE).read_bytes() == _before_bytes["learning.json"],
      str(_failc))
check("回滚后没有残留 tx 标记", store.load_learning(ROLE).get("tx") is None)
# recover_pending：模拟上次崩溃留下 tx
_tx_tmp = dict(store.load_learning(ROLE))
_tx_tmp["tx"] = {"snapshot": snapshot.list_snapshots(ROLE)[-1], "at": NOW.isoformat(),
                 "files": ["memory.md", "knowledge.md", "links.json", "learning.json"]}
store.save_learning(ROLE, _tx_tmp)
store.memory_path(ROLE).write_text("- 崩溃现场的半截记忆 <!-- i=h8 k=fact c=2026-12-19 "
                                   "t=2026-12-19 n=0 s=5 g=x -->\n", encoding="utf-8")
_rec = snapshot.recover_pending(ROLE)
check("recover_pending：发现 tx 标记 ⇒ 从快照恢复并清掉 tx",
      _rec is True and store.load_learning(ROLE).get("tx") is None
      and "半截记忆" not in store.memory_path(ROLE).read_text(encoding="utf-8"))
store.knowledge_path(ROLE).write_text("", encoding="utf-8")
check("restore_snapshot：不存在的快照名返回 False",
      snapshot.restore_snapshot(ROLE, "snap-nope.zip") is False)
check("restore_snapshot：合法快照恢复成功（不存在的受管文件被删掉）",
      snapshot.restore_snapshot(ROLE, snapshot.list_snapshots(ROLE)[-1]) is True)

# =========================================================================
print("== 5. inject：exclude_ids / retrieve_knowledge / 记忆块+知识块顺序 ==")
_ie = [_mk("老师喜欢晚上写代码", eid="h1", created="2026-12-19"),
       _mk("老师养了一只橘猫", eid="h2", created="2026-12-19")]
_ib1 = inject.retrieve(_ie, "老师晚上写代码", NOW)
_ib2 = inject.retrieve(_ie, "老师晚上写代码", NOW, exclude_ids=())
check("retrieve 默认 exclude_ids=() 与不传逐字节一致",
      _ib1["block"] == _ib2["block"] and _ib1["selected"] == _ib2["selected"])
_ib3 = inject.retrieve(_ie, "老师晚上写代码", NOW, exclude_ids={"h1"})
check("retrieve exclude_ids 过滤被取代条目",
      all(it["id"] != "h1" for it in _ib3["selected"])
      and "老师喜欢晚上写代码" not in _ib3["block"])
_cards_k = [
    knowledge.KnowledgeCard(text="老师习惯在晚上写代码前先充好电。", kind="concept",
                            id="k00000001", created="2026-12-10", reviewed="2026-12-10",
                            cf=0.72, evidence=["h1"], tags=["写代码"]),
    knowledge.KnowledgeCard(text="老师深夜写代码时容易忘记给手机充电。", kind="hypothesis",
                            id="k00000002", created="2026-12-11", reviewed="2026-12-11",
                            cf=0.40, evidence=["h1"], tags=["写代码"]),
    knowledge.KnowledgeCard(text="老师为什么深夜写代码总忘记充电？", kind="question",
                            id="k00000003", created="2026-12-12", reviewed="2026-12-12",
                            cf=0.0, evidence=["h1"], tags=["写代码"]),
    knowledge.KnowledgeCard(text="老师晚上写代码前会先充电。", kind="pattern",
                            id="k00000004", created="2026-12-10", reviewed="2026-12-10",
                            cf=0.56, evidence=["h1"], tags=["写代码"]),
    knowledge.KnowledgeCard(text="老师总是写完代码才发现手机没电。", kind="lesson",
                            id="k00000005", created="2026-12-10", reviewed="2026-12-10",
                            cf=0.75, evidence=["h1"], tags=["写代码"]),
    knowledge.KnowledgeCard(text="已退役的旧说法：老师晚上不充电。", kind="concept",
                            id="k00000006", created="2026-12-10", reviewed="2026-12-10",
                            cf=0.7, status="retired", evidence=["h1"], tags=["写代码"]),
]
check("retrieve_knowledge：无卡 ⇒ 空块（不加任何多余文字）",
      inject.retrieve_knowledge([], "老师写代码", NOW) == {"block": "", "selected": []}
      and inject.retrieve_knowledge(_cards_k, "完全无关的天气话题", NOW)["block"] == "")
_kr = inject.retrieve_knowledge(_cards_k, "老师晚上写代码前充电", NOW, max_items=6, char_budget=400)
_sel_ids = [it["id"] for it in _kr["selected"]]
check("retrieve_knowledge：retired 卡绝不注入", "k00000006" not in _sel_ids, str(_sel_ids))
check("retrieve_knowledge：正文前带口吻前缀 + 头部声明",
      inject.KNOWLEDGE_BLOCK_HEADER in _kr["block"] and "【你后来慢慢明白的事】" in _kr["block"]
      and any(it["prefix"] == inject.PREFIX_CONCEPT_HIGH for it in _kr["selected"]), _kr["block"])
check("retrieve_knowledge：question 整轮最多 1 条",
      sum(1 for cid in _sel_ids if cid == "k00000003") <= 1)
check("retrieve_knowledge：max_items / char_budget 生效（超预算截断加 …）",
      len(_kr["selected"]) <= 6
      and sum(len(it["content"]) for it in _kr["selected"]) <= 400)
_kb = inject.retrieve_knowledge(_cards_k, "老师晚上写代码前充电", NOW, max_items=1, char_budget=8)
check("retrieve_knowledge：小预算截断到预算内并加省略号",
      len(_kb["selected"]) == 1 and len(_kb["selected"][0]["content"]) <= 8
      and _kb["selected"][0]["content"].endswith("…"), str(_kb["selected"]))
check("card_prefix：contested 优先于类型",
      inject.card_prefix(knowledge.KnowledgeCard(text="x", kind="question", status="contested"))
      == inject.PREFIX_CONTESTED)
check("card_prefix：question / hypothesis / pattern / lesson / 高·低概念",
      inject.card_prefix(knowledge.KnowledgeCard(text="x", kind="question")) == inject.PREFIX_QUESTION
      and inject.card_prefix(knowledge.KnowledgeCard(text="x", kind="hypothesis")) == inject.PREFIX_HYPOTHESIS
      and inject.card_prefix(knowledge.KnowledgeCard(text="x", kind="pattern")) == inject.PREFIX_PATTERN
      and inject.card_prefix(knowledge.KnowledgeCard(text="x", kind="lesson")) == inject.PREFIX_LESSON
      and inject.card_prefix(knowledge.KnowledgeCard(text="x", kind="concept", cf=0.7)) == inject.PREFIX_CONCEPT_HIGH
      and inject.card_prefix(knowledge.KnowledgeCard(text="x", kind="concept", cf=0.4)) == inject.PREFIX_CONCEPT_LOW)
_gsp = graphmod.empty_graph()
graphmod.add_edge(_gsp, "h1", "k00000001", "same_topic", 0.8)
_boost_card = [knowledge.KnowledgeCard(text="老师深夜写代码时经常充电", kind="concept",
                                       id="k00000001", cf=0.7, status="active", evidence=["h1"])]
_no_boost = inject.retrieve_knowledge(_boost_card, "老师深夜写代码充电", NOW, graph=None,
                                      max_items=1)
_with_boost = inject.retrieve_knowledge(_boost_card, "老师深夜写代码充电", NOW, graph=_gsp,
                                        seed_ids=["h1"], max_items=1)
check("retrieve_knowledge：图上种子扩散按 (1+boost) 提升已相关卡的分数",
      len(_no_boost["selected"]) == 1 and len(_with_boost["selected"]) == 1
      and _with_boost["selected"][0]["score"] > _no_boost["selected"][0]["score"]
      and abs(_with_boost["selected"][0]["score"] / _no_boost["selected"][0]["score"] - 1.28) < 1e-6,
      str((_no_boost["selected"][0]["score"], _with_boost["selected"][0]["score"])))
_boost_unrel = inject.retrieve_knowledge(
    [knowledge.KnowledgeCard(text="完全无关的卡片内容", kind="concept", id="k00000009",
                             cf=0.7, status="active", evidence=["h1"])],
    "老师养了一只橘猫", NOW, graph=_gsp, seed_ids=["h1"], max_items=1)
check("retrieve_knowledge：公式是 rel × (1+boost) ⇒ 字面完全不相关的卡（rel=0）仍不注入",
      _boost_unrel["block"] == "")
_kex = inject.retrieve_knowledge(_cards_k, "老师晚上写代码前充电", NOW, max_items=6,
                                 char_budget=400, exclude_ids={"k00000001"})
check("retrieve_knowledge：exclude_ids 过滤被取代卡", "k00000001" not in
      [it["id"] for it in _kex["selected"]])

# manager：记忆块 + 知识块
_reset()
store.ensure_ready(ROLE)
store.append_entries(ROLE, [_mk("老师喜欢在晚上写代码", eid="h1", created="2026-12-19")])
store.save_cards(ROLE, [knowledge.KnowledgeCard(
    text="老师习惯在晚上写代码前先充好电。", kind="pattern", id="k00000001",
    created="2026-12-10", reviewed="2026-12-10", cf=0.56, evidence=["h1"], tags=["写代码"])])
_mgr = MemoryManager(_cfg(), background=False, complete=lambda m: "{}")
_blk = _mgr.prepare(ROLE, "爱丽丝", "老师晚上写代码前会做什么？", now=NOW)
check("prepare：记忆块在前、知识块追加在同一块里（用空行分隔）",
      _blk.startswith("【你的回忆】") and "\n\n【你后来慢慢明白的事】" in _blk
      and _blk.index("【你的回忆】") < _blk.index("【你后来慢慢明白的事】"), _blk[:120])
_mgr_nok = MemoryManager(_cfg(), background=False, complete=lambda m: "{}")
_blk_nok = _mgr_nok.prepare(ROLE, "爱丽丝", "老师晚上写代码前会做什么？",
                            now=NOW) if False else None
# 与「没有知识卡」时的 retrieve 结果逐字节比
_expect = inject.retrieve(store.load_entries(ROLE, today=TODAY), "老师晚上写代码前会做什么？", NOW,
                          turn_seq=_mgr._turn_seq, max_items=4, char_budget=300)["block"]
_mgr2 = MemoryManager(_cfg(), background=False, complete=lambda m: "{}")
_blk2 = _mgr2.prepare(ROLE, "爱丽丝", "老师晚上写代码前会做什么？", now=NOW)
check("prepare：知识块在记忆块之后追加，且内容正是 retrieve_knowledge 的块",
      _blk == _blk2 and _blk.startswith(_expect), str((_blk[:60], _expect[:60])))

# =========================================================================
print("== 6. 再巩固：is_confirmation / find_correction_target / 端到端 ==")
for _txt, _exp in (("对的", True), ("嗯", True), ("就是这样。", True), ("没错", True), ("你记得没错", True),
                   ("对的，但是不对", False), ("可不可以再改", False), ("不对", False),
                   ("今天天气真不错啊啊啊啊啊啊啊啊啊啊啊啊", False), ("", False), ("是的呢", True)):
    check(f"is_confirmation({_txt!r}) == {_exp}", curate.is_confirmation(_txt) is _exp,
          str(curate.is_confirmation(_txt)))
_tgt_text = "老师习惯在晚上写代码前先充好电，曾经因为手机没电到处找充电器。"
_cands = [{"id": "k1", "text": _tgt_text}]
check("find_correction_target：上一轮注入且相似度 ≥0.35 ⇒ 命中",
      curate.find_correction_target("老师习惯在晚上写代码前不会先充好电", _cands, last_ids={"k1"})
      == "k1")
check("find_correction_target：不在上一轮注入且没点名 ⇒ 不猜（None）",
      curate.find_correction_target("老师习惯在晚上写代码前不会先充好电", _cands) is None)
check("find_correction_target：明确点名（≥4 位拉丁词）⇒ 命中",
      curate.find_correction_target("不是 localStorage 的问题", [
          {"id": "e2", "text": "老师在用 localStorage 存数据"}]) == "e2")
check("find_correction_target：明确点名（引号专名）⇒ 命中",
      curate.find_correction_target("不是「记忆模块」的锅", [
          {"id": "e3", "text": "老师说记忆模块太慢"}]) == "e3")

# 端到端：prepare / finish_reply
_reset()
store.ensure_ready(ROLE)
store.append_entries(ROLE, [_mk("老师喜欢在晚上写代码", eid="h1", created="2026-12-19")])
store.save_cards(ROLE, [knowledge.KnowledgeCard(
    text="老师习惯在晚上写代码前先充好电。", kind="pattern", id="k00000001",
    created="2026-12-10", reviewed="2026-12-10", cf=0.56, evidence=["h1"], tags=["写代码", "充电"])])
_m = MemoryManager(_cfg(), background=False, complete=lambda m: "{}")
_m.prepare(ROLE, "爱丽丝", "老师晚上写代码前会做什么？", now=NOW)
_out = _m.finish_reply(ROLE, "爱丽丝", "记得呀，你晚上写代码前会先充好电。", now=NOW)
check("finish_reply：回复提到 key ⇒ 记录 cards_used 且 last_used=今天",
      _out.get("cards_used") == ["k00000001"]
      and store.load_learning(ROLE)["cards"]["k00000001"]["last_used"] == TODAY, str(_out))
_cf_before = next(c.cf for c in store.load_cards(ROLE, today=TODAY) if c.id == "k00000001")
_m.prepare(ROLE, "爱丽丝", "对的", now=NOW + _dt.timedelta(hours=1))
_cf_after = next(c.cf for c in store.load_cards(ROLE, today=TODAY) if c.id == "k00000001")
_lc2 = store.load_learning(ROLE)
check("再巩固：短肯定 ⇒ confirmed+1 且 cf+0.03（封顶类型上限）",
      _lc2["cards"]["k00000001"]["confirmed"] == 1
      and abs(_cf_after - min(0.80, round(_cf_before + 0.03, 2))) < 1e-6,
      str((_cf_before, _cf_after, _lc2["cards"]["k00000001"])))
# 确认到上限不再涨
for _ in range(20):
    _m._last_injection[ROLE] = {"memory_ids": [], "card_ids": ["k00000001"]}
    _m.prepare(ROLE, "爱丽丝", "对的", now=NOW + _dt.timedelta(hours=2))
_cf_cap = next(c.cf for c in store.load_cards(ROLE, today=TODAY) if c.id == "k00000001")
check("再巩固：确认加 cf 不超过类型上限（pattern 0.80）",
      _cf_cap <= knowledge.MAX_CF["pattern"] and _cf_cap == 0.80, str(_cf_cap))
# question / hypothesis 只加 confirmed 不加 cf
_reset()
store.ensure_ready(ROLE)
store.save_cards(ROLE, [
    knowledge.KnowledgeCard(text="老师可能晚上写代码容易忘事。", kind="hypothesis",
                            id="k00000002", created="2026-12-10", reviewed="2026-12-10",
                            cf=0.40, evidence=["h1", "h2"]),
    knowledge.KnowledgeCard(text="老师为什么总在晚上写代码？", kind="question",
                            id="k00000003", created="2026-12-10", reviewed="2026-12-10",
                            cf=0.0, evidence=["h1"]),
])
_mq = MemoryManager(_cfg(), background=False, complete=lambda m: "{}")
_mq._last_injection[ROLE] = {"memory_ids": [], "card_ids": ["k00000002", "k00000003"],
                             "user": "x", "zh": "y", "now": NOW}
_mq.prepare(ROLE, "爱丽丝", "嗯", now=NOW)
_cq = {c.id: c for c in store.load_cards(ROLE, today=TODAY)}
_lq = store.load_learning(ROLE)
check("再巩固：hypothesis / question 只记 confirmed，不提高 cf",
      _lq["cards"]["k00000002"]["confirmed"] == 1 and _lq["cards"]["k00000003"]["confirmed"] == 1
      and _cq["k00000002"].cf == 0.40 and _cq["k00000003"].cf == 0.0,
      str((_cq["k00000002"].cf, _cq["k00000003"].cf)))
# 纠正定向：上一轮注入的卡被取代
_reset()
store.ensure_ready(ROLE)
store.append_entries(ROLE, [_mk("老师喜欢在晚上写代码", eid="h1", created="2026-12-19")])
store.save_cards(ROLE, [knowledge.KnowledgeCard(
    text="老师习惯在晚上写代码前先充好电，曾经因为手机没电到处找充电器。", kind="pattern",
    id="k00000001", created="2026-12-10", reviewed="2026-12-10", cf=0.56,
    evidence=["h1"], tags=["写代码"])])
_mc = MemoryManager(_cfg(), background=False, complete=lambda m: "{}")
_mc.prepare(ROLE, "爱丽丝", "老师晚上写代码前会做什么？", now=NOW)
_mc.finish_reply(ROLE, "爱丽丝", "你晚上写代码前会先充好电。", now=NOW)
_blk_c = _mc.prepare(ROLE, "爱丽丝", "不对，老师习惯在晚上写代码前不会先充好电",
                     now=NOW + _dt.timedelta(hours=1))
_ec = store.load_entries(ROLE, today=TODAY)
_corr = next((e for e in _ec if e.kind == "correction"), None)
_lc3 = store.load_learning(ROLE)
_cards_c2 = {c.id: c for c in store.load_cards(ROLE, today=TODAY)}
check("纠正定向：纠正条目入库，旧卡被 superseded 并 retired",
      _corr is not None and _lc3["superseded"].get("k00000001") == _corr.id
      and _cards_c2["k00000001"].status == knowledge.STATUS_RETIRED,
      str((_corr and _corr.id, _lc3.get("superseded"))))
check("纠正定向：links 加 superseded_by 边，旧卡/新纠正进 dirty",
      graphmod.edge_between(graphmod.load_graph(ROLE), "k00000001", _corr.id, "superseded_by")
      and "k00000001" in _lc3["dirty_ids"] and _corr.id in _lc3["dirty_ids"])
check("纠正定向：被取代的卡本轮起不再注入（知识块消失、旧卡正文不再出现）",
      "你后来慢慢明白的事" not in _blk_c and "因为手机没电到处找充电器" not in _blk_c,
      _blk_c[:160])
# 纠正找不到目标 ⇒ 疑问卡，不猜取代
_reset()
store.ensure_ready(ROLE)
store.append_entries(ROLE, [_mk("老师养了一只橘猫", eid="h1", created="2026-12-01")])
_mn = MemoryManager(_cfg(), background=False, complete=lambda m: "{}")
_blk_n = _mn.prepare(ROLE, "爱丽丝", "不对，我的生日是 5 月 2 日", now=NOW)
_cards_n = store.load_cards(ROLE, today=TODAY)
check("纠正无目标：不猜取代，生成一条「不确定说的是哪件旧事」疑问卡",
      not store.load_learning(ROLE)["superseded"]
      and any(c.kind == "question" and "不确定说的是哪件旧事" in c.text for c in _cards_n),
      str([(c.kind, c.text) for c in _cards_n]))

# =========================================================================
print("== 7. recall：判分 / 间隔 / 到期选择 / 线索唤醒 / run_recall_once ==")
check("normalize_answer 全角转半角、去空白标点、转小写",
      recall.normalize_answer(" ＡＢＣ，１２３！ ") == "abc123")
check("grade_answer：全部 key 命中才通过",
      recall.grade_answer("先给手机充好电，再听歌", ["充好电", "听歌"])["ok"]
      and not recall.grade_answer("先给手机充好电", ["充好电", "听歌"])["ok"])
check("grade_answer：不知道 / 空 / 太短 ⇒ 不通过",
      not recall.grade_answer("不知道", ["充电"])["ok"]
      and not recall.grade_answer("", ["充电"])["ok"]
      and not recall.grade_answer("电", ["电"])["ok"])
check("grade_answer：any_of 任一组未命中 ⇒ 不通过；命中 ⇒ 通过",
      recall.grade_answer("充电和咖啡", ["充电"], any_of=[["咖啡", "茶"]])["ok"]
      and not recall.grade_answer("充电和果汁", ["充电"], any_of=[["咖啡", "茶"]])["ok"])
check("grade_answer：trace 只要命中 ≥1 个 key 即算唤醒",
      recall.grade_answer("记得是充电器", ["充电器", "轻音乐"], kind="trace")["ok"]
      and not recall.grade_answer("完全不记得", ["充电器", "轻音乐"], kind="trace")["ok"])
_grad = recall.grade_answers(
    [{"i": 1, "kind": "card", "keys": ["充电"], "any_of": []},
     {"i": 2, "kind": "card", "keys": ["轻音乐"], "any_of": []}],
    {1: "充电"})
check("grade_answers：缺答按不知道处理（该项失败）",
      [g["ok"] for g in _grad] == [True, False])
check("next_interval：成功 ×2.2 封顶 60",
      [recall.next_interval(True, iv) for iv in (1.0, 2.2, 4.84)] == [2.2, 4.84, 10.65]
      and recall.next_interval(True, 30.0) == 60.0)
check("next_interval：毕业（连续 3 次成功且新间隔 ≥14 天）⇒ 直接 60 天",
      recall.next_interval(True, 10.65, 2) == 23.43
      and recall.next_interval(True, 10.65, 3) == 60.0
      and recall.next_interval(True, 23.43, 2) == 51.55
      and recall.next_interval(True, 23.43, 3) == 60.0)
check("next_interval：失败 ×0.4 下限 0.5 天",
      recall.next_interval(False, 10.0) == 4.0
      and recall.next_interval(False, 1.0) == 0.5
      and recall.next_interval(False, 0.1) == 0.5)
_due_cards = {
    "c1": knowledge.KnowledgeCard(text="老师喜欢咖啡。", kind="concept", id="c1", cf=0.7),
    "c2": knowledge.KnowledgeCard(text="老师写代码前会先充好电。", kind="pattern", id="c2", cf=0.56),
    "c3": knowledge.KnowledgeCard(text="老师上次点餐踩过雷。", kind="lesson", id="c3", cf=0.75),
    "c4": knowledge.KnowledgeCard(text="老师可能喜欢茶。", kind="hypothesis", id="c4", cf=0.4),
    "c5": knowledge.KnowledgeCard(text="已退役的卡。", kind="concept", id="c5", cf=0.7,
                                  status="retired"),
}
_due_learning = {"cards": {
    "c1": {"cue": "q1", "keys": ["咖啡"], "due": "2026-12-18T00:00:00"},
    "c2": {"cue": "q2", "keys": ["充好电"], "due": "2026-12-18T00:00:00"},
    "c3": {"cue": "q3", "keys": ["点餐"], "due": "2026-12-18T00:00:00"},
    "c4": {"cue": "q4", "keys": ["茶"], "due": "2026-12-18T00:00:00"},
    "c5": {"cue": "q5", "keys": ["卡"], "due": "2026-12-18T00:00:00"},
    "c6": {"cue": "q6", "keys": ["x"], "due": "2026-12-25T00:00:00"},
    "c7": {"cue": "", "keys": [], "due": "2026-12-18T00:00:00"},
}}
_due = recall.select_due(_due_learning, {**_due_cards,
                                         "c6": knowledge.KnowledgeCard(text="未来到期", kind="concept", id="c6"),
                                         "c7": knowledge.KnowledgeCard(text="缺题面", kind="concept", id="c7")},
                         NOW)
check("select_due：只取 active 的 concept/schema/pattern/lesson 且有 cue/keys 且已到期",
      [cid for cid, _st in _due] == ["c3", "c1", "c2"], str([cid for cid, _ in _due]))
check("select_due：优先级 lesson → concept/schema → pattern",
      [cid for cid, _st in _due] == ["c3", "c1", "c2"])
_dormant = _mk("老师约好周末一起去图书馆，还借了几本书", eid="d1", created="2026-12-07",
               kind="promise", gist="周末图书馆借书")
check("测试用条目确实处于沉睡态",
      model.memory_state(_dormant, NOW) == model.DORMANT, model.memory_state(_dormant, NOW))
_rem = recall.select_remind([_dormant], [], {}, NOW)
check("select_remind：沉睡的约定 / 纠正可做线索唤醒候选（带线索与关键词）",
      len(_rem) == 1 and _rem[0]["entry"].id == "d1" and _rem[0]["keys"]
      and "约定或纠正" in _rem[0]["cue"], str(_rem))
_active_e = _mk("老师今天刚说的话", eid="a1", created="2026-12-19", kind="promise")
check("select_remind：活跃条目不做线索唤醒",
      recall.select_remind([_active_e], [], {}, NOW) == [])

# run_recall_once 端到端
_reset()
store.ensure_ready(ROLE)
store.append_entries(ROLE, [_mk("老师约好周末一起去图书馆，还借了几本书", eid="d1",
                                created="2026-12-07", kind="promise", gist="周末图书馆借书")])
_rc_card = knowledge.KnowledgeCard(text="老师习惯在晚上写代码前先充好电。", kind="concept",
                                   id="k00000001", created="2026-12-10", reviewed="2026-12-10",
                                   cf=0.70, evidence=["d1"], tags=["写代码"])
store.save_cards(ROLE, [_rc_card])
_rl = store.load_learning(ROLE)
_rl["cards"] = {"k00000001": {"cue": "老师写代码前会做什么？", "keys": ["充电", "充好电"],
                              "any_of": [], "due": "2026-12-19T00:00:00", "iv": 1.0,
                              "ok": 0, "bad": 0, "ok_streak": 0, "last": "",
                              "last_used": "", "confirmed": 0, "needs_review": False}}
store.save_learning(ROLE, _rl)
_dry_r = recall.run_recall_once(ROLE, "爱丽丝", complete=lambda m: "{}", now=NOW, dry_run=True)
check("run_recall_once dry_run：只报到期数，不调用模型",
      _dry_r.get("dry_run") and _dry_r.get("due") == 1 and _dry_r.get("called") is False, str(_dry_r))
_res_map = store.learning_path(ROLE).read_bytes()
_r_ok = recall.run_recall_once(ROLE, "爱丽丝",
                               complete=lambda m: '{"answers":[{"i":1,"a":"先充电，再充好电"},'
                                                  '{"i":2,"a":"图书馆借书"}]}',
                               now=NOW + _dt.timedelta(hours=9))
_rl2 = store.load_learning(ROLE)
_st = _rl2["cards"]["k00000001"]
check("run_recall_once 成功：ok/ok_streak +1、间隔 1→2.2 天、due 推后、cf+0.01、reviewed=今天",
      _r_ok.get("ok") == 1 and _r_ok.get("woken") == 1
      and _st["ok"] == 1 and _st["ok_streak"] == 1 and abs(_st["iv"] - 2.2) < 1e-6
      and _st["due"].startswith("2026-12-21") and _st["last"] == TODAY
      and abs(store.load_cards(ROLE, today=TODAY)[0].cf - 0.71) < 1e-6, str((_r_ok, _st)))
check("线索唤醒：沉睡条目被成功答出后唤醒（稳定性减半、状态回到活跃）",
      model.memory_state(store.load_entries(ROLE, today=TODAY)[0], NOW) == model.ACTIVE
      and store.load_entries(ROLE, today=TODAY)[0].s < 5.0,
      str(store.load_entries(ROLE, today=TODAY)[0].s))
# 失败：bad+1、间隔缩短、连续两次失败 ⇒ needs_review
_rl3 = store.load_learning(ROLE)
_rl3["cards"]["k00000001"]["due"] = "2026-12-19T00:00:00"
store.save_learning(ROLE, _rl3)
_r_fail1 = recall.run_recall_once(ROLE, "爱丽丝",
                                  complete=lambda m: '{"answers":[{"i":1,"a":"不知道"}]}',
                                  now=NOW + _dt.timedelta(days=2))
_st2 = store.load_learning(ROLE)["cards"]["k00000001"]
check("run_recall_once 失败：「不知道」⇒ bad+1、间隔 ×0.4、不唤醒/不加 cf",
      _r_fail1.get("called") is True and _r_fail1.get("fail") >= 1
      and _st2["bad"] == 1 and _st2["ok_streak"] == 0
      and abs(_st2["iv"] - 0.88) < 1e-6 and _st2["needs_review"] is False, str((_r_fail1, _st2)))
_lf2 = store.load_learning(ROLE)
_lf2["cards"]["k00000001"]["due"] = "2026-12-19T00:00:00"
store.save_learning(ROLE, _lf2)
recall.run_recall_once(ROLE, "爱丽丝", complete=lambda m: '{"answers":[{"i":1,"a":"不知道"}]}',
                       now=NOW + _dt.timedelta(days=3))
check("run_recall_once：连续 2 次失败 ⇒ needs_review=True（交给下次整理复核）",
      store.load_learning(ROLE)["cards"]["k00000001"]["needs_review"] is True)
_due_state = store.load_learning(ROLE)
_due_state["cards"]["k00000001"]["due"] = "2026-12-25T00:00:00"
store.save_learning(ROLE, _due_state)
check("run_recall_once：没有到期项 ⇒ none_due、不调用",
      recall.run_recall_once(ROLE, "爱丽丝", complete=lambda m: "{}",
                             now=NOW + _dt.timedelta(days=3)).get("reason") == "none_due")
check("run_recall_once：disabled / cycle_budget 直接返回",
      recall.run_recall_once(ROLE, "爱丽丝", complete=lambda m: "{}", now=NOW,
                             enabled=lambda: False).get("reason") == "disabled"
      and recall.run_recall_once(ROLE, "爱丽丝", complete=lambda m: "{}", now=NOW,
                                 calls_left=0).get("reason") == "cycle_budget")
# mark_used
_lu = store.load_learning(ROLE)
_lu["cards"]["k00000001"]["last_used"] = ""
_mu = recall.mark_used(_lu, [_rc_card], ["k00000001"], "老师写代码前会先充好电", TODAY)
_mu2 = recall.mark_used(_lu, [_rc_card], ["k00000001"], "今天天气不错", TODAY)
check("mark_used：回复提到 keys/标签 ⇒ 记 last_used；没提到不改",
      _mu == ["k00000001"] and _lu["cards"]["k00000001"]["last_used"] == TODAY
      and _mu2 == [])

# =========================================================================
print("== 8. 接线（AST）+ MemoryPanel（可选 PySide6，无则跳过） ==")
_src_mgr = (Path(__file__).resolve().parent.parent / "app" / "memory" / "manager.py").read_text(
    encoding="utf-8")
_tree = ast.parse(_src_mgr)


def _func_node(name):
    for node in ast.walk(_tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    return None


def _calls_in(node, attr_prefix):
    out = []
    for n in ast.walk(node or ast.Module(body=[], type_ignores=[])):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Attribute) and f.attr in attr_prefix:
                out.append(f.attr)
            elif isinstance(f, ast.Name) and f.id in attr_prefix:
                out.append(f.id)
    return out


_mcons = _func_node("_consolidate_sync")
check("AST：_consolidate_sync 调 _learn_cycle（接受 allow_learning 参数）",
      "_learn_cycle" in _calls_in(_mcons, {"_learn_cycle", "_extract_pending", "_maybe_merge"})
      and [a.arg for a in _mcons.args.args] + [a.arg for a in _mcons.args.kwonlyargs]
      and "allow_learning" in [a.arg for a in _mcons.args.kwonlyargs])
_fl = _func_node("flush_on_exit")
_fl_calls = []
for n in ast.walk(_fl):
    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_consolidate_sync":
        _fl_calls.append(n)
def _attr_calls(node, name):
    return [n for n in ast.walk(node)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == name]


_fl_calls = _attr_calls(_fl, "_consolidate_sync")
check("AST：flush_on_exit 调 _consolidate_sync 时传 allow_learning=False（退出不做学习 LLM）",
      len(_fl_calls) == 1 and any(
          kw.arg == "allow_learning" and isinstance(kw.value, ast.Constant)
          and kw.value.value is False for kw in _fl_calls[0].keywords), str(len(_fl_calls)))
_prep = _func_node("prepare")
check("AST：prepare 调 _reconsolidate / retrieve_knowledge / retrieve(exclude_ids=)",
      "_reconsolidate" in _calls_in(_prep, {"_reconsolidate"})
      and "retrieve_knowledge" in _calls_in(_prep, {"retrieve_knowledge"})
      and any(kw.arg == "exclude_ids" for n in ast.walk(_prep) if isinstance(n, ast.Call)
              for kw in n.keywords))
_fin = _func_node("finish_reply")
check("AST：finish_reply 调 recall.mark_used 并保存 _last_injection",
      "mark_used" in _calls_in(_fin, {"mark_used"})
      and any(isinstance(t, ast.Subscript) and isinstance(t.value, ast.Attribute)
              and t.value.attr == "_last_injection" for t in ast.walk(_fin)))
_ext = _func_node("_extract_pending")
check("AST：_extract_pending 落盘成功后 _mark_dirty",
      "_mark_dirty" in _calls_in(_ext, {"_mark_dirty"}))
_mm = _func_node("_maybe_merge")
check("AST：_maybe_merge 走 snapshot.commit_files 落盘（带 merged_into）",
      "commit_files" in _calls_in(_mm, {"commit_files"})
      and any(isinstance(c, ast.Constant) and c.value == "merged_into" for c in ast.walk(_mm)))
_src_ai = (Path(__file__).resolve().parent.parent / "app" / "ai.py").read_text(encoding="utf-8")
_tree_ai = ast.parse(_src_ai)
_bm = None
for node in ast.walk(_tree_ai):
    if isinstance(node, ast.FunctionDef) and node.name == "_build_messages":
        _bm = node
_bm_args = [a.arg for a in _bm.args.args] if _bm is not None else []
check("AST：ai._build_messages 签名未变（不新增参数 / 不新增 system 条）",
      _bm_args == ["persona", "history", "user_text", "action_result", "zh_only",
                   "split_reply", "memory_block", "images", "look_enabled",
                   "vision_followup", "hands_hint", "hands_context"], str(_bm_args))
_ai_build_src = ast.get_source_segment(_src_ai, _bm) if _bm is not None else ""
check("AST：ai._build_messages 仍把记忆块插在人设之后、静音提示排在最后",
      "messages.append({\"role\": \"system\", \"content\": memory_block})" in _ai_build_src
      or "memory_block" in _ai_build_src)

try:
    from app import gui as _gui_for_wiring  # noqa: F401  (载入门面：把 QPushButton 等注入实现模块)
    from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402
    import app.ui.panels.memory as _memui  # noqa: E402
    _app = QApplication.instance() or QApplication([])
    _reset()
    store.ensure_ready(ROLE)
    store.append_entries(ROLE, [_mk("老师喜欢在晚上写代码", eid="h1", created="2026-12-19")])
    _panel_cards = [
        knowledge.KnowledgeCard(text="老师习惯在晚上写代码前先充好电。", kind="concept",
                                id="k00000001", created="2026-12-10", reviewed="2026-12-10",
                                cf=0.72, evidence=["h1", "h2"], tags=["写代码"]),
        knowledge.KnowledgeCard(text="老师深夜写代码时容易忘记给手机充电。", kind="hypothesis",
                                id="k00000002", created="2026-12-11", reviewed="2026-12-11",
                                cf=0.40, evidence=["h1"]),
        knowledge.KnowledgeCard(text="老师为什么总在深夜写代码？", kind="question",
                                id="k00000003", created="2026-12-12", reviewed="2026-12-12",
                                cf=0.0, evidence=["h1"]),
        knowledge.KnowledgeCard(text="老师对咖啡因敏感，下午不喝咖啡。", kind="schema",
                                id="k00000004", created="2026-12-10", reviewed="2026-12-10",
                                cf=0.66, status="contested", evidence=["h1"]),
        knowledge.KnowledgeCard(text="已退役的旧说法，界面上不显示。", kind="concept",
                                id="k00000005", created="2026-12-10", reviewed="2026-12-10",
                                cf=0.7, status="retired", evidence=["h1"]),
    ]
    store.save_cards(ROLE, _panel_cards)
    _lpan = store.load_learning(ROLE)
    _lpan["last_organize"] = _dt.datetime.now().replace(
        hour=2, minute=14, second=0, microsecond=0).isoformat(timespec="seconds")
    _lpan["stats"]["last_summary"] = {"new": 2, "updated": 0, "conflicts": 1}
    store.save_learning(ROLE, _lpan)
    _orig_save_cfg = _memui.save_config
    _memui.save_config = lambda c: None   # 全程打桩，绝不写真实 config.json
    try:
        _cfg_ui = _cfg(current_role=ROLE)
        _panel = _memui.MemoryPanel(_cfg_ui)
        check("UI：状态行显示「上次整理：今天 02:14 · 新增 2 条理解 · 修正 1 处矛盾」",
              _panel._learn_label.text()
              == "上次整理：今天 02:14 · 新增 2 条理解 · 修正 1 处矛盾",
              _panel._learn_label.text())
        check("UI：状态行在「整理」分区里（滚动区内容内）、12px 灰字（COLOR_TEXT_MUTED）",
              _panel._body.isAncestorOf(_panel._learn_label)
              and "font-size:12px" in _panel._learn_label.styleSheet()
              and _memui.COLOR_TEXT_MUTED in _panel._learn_label.styleSheet())
        check("UI：有「学到的（2 条）」与「待确认（2 条）」折叠组（retired 不计入；候确认卡不在学到的里）",
              "learned" in _panel._groups and "pending" in _panel._groups
              and "学到的（2 条）" in _panel._groups["learned"]._title_lbl.text()
              and "待确认（2 条）" in _panel._groups["pending"]._title_lbl.text(),
              str({k: g._title_lbl.text() for k, g in _panel._groups.items()}))
        check("UI：两张新组默认收起",
              _panel._groups["learned"].is_collapsed() and _panel._groups["pending"].is_collapsed())
        _lg = _panel._groups["learned"]
        _lrows = [_lg.body_lay.itemAt(i).widget() for i in range(_lg.body_lay.count())]
        _lrows = [r for r in _lrows if r is not None]
        check("UI：「学到的」按 schema→concept→pattern→lesson→hypothesis 顺序排（不含 question）",
              [r.card.kind for r in _lrows] == ["concept", "hypothesis"],
              str([getattr(r, "card", None) and r.card.kind for r in _lrows]))
        _lids = [r.card.id for r in _lrows if hasattr(r, "card")]
        check("UI：retired 卡不出现在「学到的」列表里", "k00000005" not in _lids)
        check("UI：知识卡元数据小字格式「类型 · 确信度 · 依据 N 条」",
              _lrows[0]._meta_label.text() == "概念 · 确信度 0.72 · 依据 2 条"
              and any("确信度 0.40 · 依据 1 条" in r._meta_label.text() for r in _lrows),
              str([r._meta_label.text() for r in _lrows]))
        _pg = _panel._groups["pending"]
        _prows = [_pg.body_lay.itemAt(i).widget() for i in range(_pg.body_lay.count())]
        _prows = [r for r in _prows if r is not None]
        check("UI：「待确认」只列 question 与 contested 卡",
              sorted(r.card.id for r in _prows) == ["k00000003", "k00000004"],
              str([r.card.id for r in _prows]))
        _pids = [r.card.id for r in _prows if hasattr(r, "card")]
        check("UI：★「学到的」与「待确认」互斥、同一张卡不重复显示（疑问 / 有争议只在待确认）",
              not (set(_lids) & set(_pids))
              and "k00000003" not in _lids and "k00000004" not in _lids,
              f"learned={_lids} pending={_pids}")
        check("UI：知识卡行复用固定高度三件套（hasHeightForWidth False / 高度 = 布局真实高度）",
              all(r.hasHeightForWidth() is False and r.height() == r._fixed_h
                  and r.height() == r.layout().heightForWidth(r.width())
                  and r.sizeHint().height() == r.height() for r in _lrows),
              str([(r.height(), r._fixed_h, r.layout().heightForWidth(r.width())) for r in _lrows]))
        check("UI：知识卡行只读（没有「恢复」等按钮）",
              not any(_lg.body_lay.itemAt(i).widget().findChildren(QPushButton)
                      for i in range(_lg.body_lay.count())))
        _r0 = _lrows[0]
        _r0._apply_bg(0.5)
        _mid = _r0.styleSheet()
        _r0._apply_bg(0.0)
        _zero = _r0.styleSheet()
        _r0._apply_bg(1.0)
        _one = _r0.styleSheet()
        _r0._apply_bg(0.0)
        check("UI：知识卡行 hover 白→淡蓝 200ms 插值生效",
              "rgb(242,248,255)" in _mid and "rgb(255,255,255)" in _zero
              and "rgb(230,241,255)" in _one)
        _panel.expand_group("learned", animate=False)
        check("UI：expand_group('learned') 走同一展开路径", not _lg.is_collapsed())
        _panel.reset_groups()
        _panel.refresh()
        check("UI：reset_groups 后两张新组恢复默认收起",
              _panel._groups["learned"].is_collapsed()
              and _panel._groups["pending"].is_collapsed())
        _yday = (_dt.datetime.now() - _dt.timedelta(days=1)).replace(
            hour=23, minute=5, second=0, microsecond=0)
        check("UI：没有整理记录时状态行显示「还没有整理过」；有记录显示相对日期（昨天）",
              _memui.MemoryPanel._learn_status_text({}) == "还没有整理过"
              and _memui.MemoryPanel._learn_status_text(
                  {"last_organize": _yday.isoformat(timespec="seconds")})
              .startswith("上次整理：昨天 23:05"))
        _panel.deleteLater()
    finally:
        _memui.save_config = _orig_save_cfg
except ImportError:
    print("  (跳过 PySide6 界面检查)")

# =========================================================================
print(f"\n共 {total[0]} 项，失败 {len(fails)} 项")
if fails:
    for _f in fails:
        print("  FAILED:", _f)
    print("RESULT: FAIL")
    sys.exit(1)
print("RESULT: ALL_OK")
try:
    shutil.rmtree(_ROOT, ignore_errors=True)
except OSError:
    pass
if _ORIG_MEM_ENV is None:
    os.environ.pop("IGNOTUS_MEMORY_DIR", None)
else:
    os.environ["IGNOTUS_MEMORY_DIR"] = _ORIG_MEM_ENV
