"""整理：睡眠式巩固周期（沉淀期 + 联想期）—— 选片、提示词、校验、事务应用、调度。

2026-12-19 按《IgnotusAssistant-记忆整理与学习方案-2026-12-19.md》§6 / §11 落地。

纯标准库；不 import ``openai`` / Qt；模型调用由调用方传入 ``complete(messages) -> str``
（运行期是 ``manager`` 走 ``app.ai.aux_complete``；测试里是固定桩）。
"""
from __future__ import annotations

import datetime as _dt
import json
import re

from ..logging_setup import get_logger
from . import graph as graphmod
from . import inject, knowledge, model, scan, snapshot, store
from .recall import RECALL_FIRST_DELAY_H, RECALL_IV_FIRST
from .scan import clean_gist, clean_memory_text, scan_memory_text

LOG = get_logger("memory.organize")

# ---- 默认参数（方案附录 C；全部集中在这里）----
DIRTY_MIN = 6                     # 脏条目达到这个数触发增量整理
ORGANIZE_COOLDOWN_MIN = 30        # 自动整理冷却（分钟）
FULL_SWEEP_STEP_H = 12            # 两次全量轮转片的最小间隔（小时）
SWEEP_SLICE = 12                  # 每个全量片取多少条
INCREMENTAL_AFTER_H = 24          # 距上次整理超过这个小时数 ⇒ 允许增量整理
SLICE_MAX_ITEMS = 12              # 整理片最大材料条数（记忆）
SLICE_MAX_CARDS = 4               # 随片给模型看的已有卡上限
MAX_CARDS_PER_SLICE = 3           # 单次输出新卡 / 更新卡上限
MAX_LINKS_PER_SLICE = 10          # 单次输出边上限
MAX_CONFLICTS_PER_SLICE = 3       # 单次输出冲突上限
MAX_QUESTIONS_PER_SLICE = 2       # 单次输出疑问上限
MAX_CALLS_PER_CYCLE = 2           # 每周期模型调用上限（沉淀 + 复习 / 联想占用则复习顺延）
MAX_CALLS_PER_DAY = 24            # 每角色每日调用上限
ALLOW_HYPOTHESIS = True           # 是否开启联想期（§15 第 3 条：默认开启）
HYPOTHESIS_DAILY_MAX = 2          # 联想期每天最多几条
HYPOTHESIS_TTL_D = knowledge.HYPOTHESIS_TTL_D
QUESTION_TTL_D = knowledge.QUESTION_TTL_D
MAX_LLM_EDGE_W = 0.75             # LLM 边权重上限（程序按双方证据再夹紧）
MIN_LLM_EDGE_W = 0.05
FAIL_BACKOFF_COUNT = 3            # 连续失败几次后跳过该片 24 小时
FAIL_BACKOFF_H = 24

ALLOWED_RELS = graphmod.LLM_RELS
ALLOWED_MODES = ("assimilate", "accommodate")
ALLOWED_CONFLICT_KINDS = ("outdated", "contradiction", "scope")
ALLOWED_PREFERS = ("old", "new", "both", "unsure")

_DIGIT_RE = re.compile(r"\d+(?:\.\d+)?")
_QUOTE_RE = re.compile(r"[「『“\"]([^」』”\"]{1,})[」』”\"]")


def _iso(now=None) -> str:
    return model.as_datetime(now).isoformat(timespec="seconds")


def _parse_dt(value) -> _dt.datetime | None:
    s = str(value or "").strip()
    if not s:
        return None
    try:
        if len(s) <= 10:
            return _dt.datetime.combine(_dt.date.fromisoformat(s[:10]), _dt.time.min)
        return _dt.datetime.fromisoformat(s)
    except ValueError:
        return None


def _day_rollover(learning: dict, now) -> None:
    """跨日就把当日调用计数清零（只存计数，不存内容）。"""
    today = model.today_str(now)
    stats = learning.setdefault("stats", {})
    if stats.get("day") != today:
        stats["day"] = today
        stats["llm_calls_today"] = 0
        stats["hyp_today"] = 0


def _calls_today(learning: dict, now) -> int:
    _day_rollover(learning, now)
    return max(0, int(learning.get("stats", {}).get("llm_calls_today") or 0))


def _all_entries(role_key, today):
    entries = store.load_entries(role_key, today=today)
    forgotten = store.load_entries(role_key, kind="forgotten", today=today)
    return entries, forgotten


# ===========================================================================
# 一、选片
# ===========================================================================

def _in_backoff(learning: dict, seed: str, now_dt) -> bool:
    until = _parse_dt((learning.get("backoff") or {}).get(seed))
    return bool(until and now_dt < until)


def _node_tags(graph: dict, node_id: str) -> list[str]:
    node = (graph.get("nodes") or {}).get(str(node_id))
    return list(node.get("tags") or []) if isinstance(node, dict) else []


def _node_src(graph: dict, node_id: str) -> str:
    node = (graph.get("nodes") or {}).get(str(node_id))
    return str(node.get("src") or "x") if isinstance(node, dict) else "x"


def _sweep_order(entries, cards) -> list[str]:
    order = [e.id for e in entries]
    for c in cards:
        if c.status != knowledge.STATUS_RETIRED and c.id not in order:
            order.append(c.id)
    return order


def _sweep_ids(order: list[str], cursor: str) -> tuple[list[str], str]:
    if not order:
        return [], ""
    start = order.index(cursor) if cursor in order else 0
    part = order[start:start + SWEEP_SLICE]
    end = start + len(part)
    cursor_next = order[end] if end < len(order) else ""
    return part, cursor_next


def _pending_review_card(cards, learning, now_dt, learning_cards_state) -> str | None:
    for c in cards:
        if c.status == knowledge.STATUS_CONTESTED:
            return c.id
        st = learning_cards_state.get(c.id) if isinstance(learning_cards_state, dict) else None
        if isinstance(st, dict) and st.get("needs_review"):
            return c.id
    for c in cards:
        if c.kind == "hypothesis" and knowledge.card_is_expired(c, now_dt, ttl_days=HYPOTHESIS_TTL_D):
            return c.id
        if c.kind == "question" and knowledge.card_is_expired(c, now_dt, ttl_days=QUESTION_TTL_D):
            return c.id
    return None


def select_slice(role_key: str, now, *, entries, forgotten, cards, learning: dict,
                 graph: dict, force: bool = False, sweep_ok: bool = True) -> dict:
    """选出这一轮要看的片（方案 §6.2）。返回片字典；没有可做的返回 ``{"ok": False, "reason": …}``。"""
    now_dt = model.as_datetime(now)
    entry_map = {e.id: e for e in list(entries or []) + list(forgotten or [])}
    cards_by_id = {c.id: c for c in cards or []}
    dirty = list(learning.get("dirty_ids") or [])
    learning_cards = learning.get("cards") or {}

    seed = None
    reason = ""
    # 1) contested / 待复核卡
    cid = _pending_review_card(cards or [], learning, now_dt, learning_cards)
    if cid and not _in_backoff(learning, cid, now_dt):
        seed, reason = cid, "contested"
    # 2) dirty（最近的后进先出）
    if seed is None:
        for did in reversed(dirty):
            rid = store.resolve_id(role_key, did, learning)
            if rid in entry_map or rid in cards_by_id:
                if not _in_backoff(learning, rid, now_dt):
                    seed, reason = rid, "dirty"
                    break
    # 3) 全量轮转片
    sweep = False
    sweep_ids: list[str] = []
    cursor_next = ""
    if seed is None and sweep_ok:
        order = _sweep_order(entries or [], cards or [])
        sweep_ids, cursor_next = _sweep_ids(order, str(learning.get("cursor") or ""))
        if sweep_ids:
            sweep, reason = True, "sweep"
    if seed is None and not sweep:
        return {"ok": False, "reason": "idle"}

    chosen_items: list = []
    chosen_cards: list = []
    chosen_item_ids: set[str] = set()
    chosen_card_ids: set[str] = set()

    def add_entry(e):
        if e is None or len(chosen_items) >= SLICE_MAX_ITEMS:
            return
        if e.id in chosen_item_ids:
            return
        chosen_item_ids.add(e.id)
        chosen_items.append(e)

    def add_card(c):
        if c is None or len(chosen_cards) >= SLICE_MAX_CARDS:
            return
        if c.id in chosen_card_ids:
            return
        chosen_card_ids.add(c.id)
        chosen_cards.append(c)

    if sweep:
        for sid in sweep_ids:
            if sid in entry_map:
                add_entry(entry_map[sid])
            elif sid in cards_by_id:
                add_card(cards_by_id[sid])
    else:
        seed_card = cards_by_id.get(seed)
        seed_entry = entry_map.get(seed)
        if seed_card is not None:
            add_card(seed_card)
            for ev in seed_card.evidence:
                add_entry(entry_map.get(store.resolve_id(role_key, ev, learning)))
        elif seed_entry is not None:
            add_entry(seed_entry)

    # 关系扩片：图上 1 跳邻居 + 同证据卡
    frontier = list(chosen_item_ids | chosen_card_ids)
    for nid in frontier:
        for other, rel, _w in graphmod.neighbors(graph, nid, rels=graphmod.SPREAD_RELS):
            if other in chosen_item_ids or other in chosen_card_ids:
                continue
            if other in cards_by_id:
                add_card(cards_by_id[other])
            elif other in entry_map:
                add_entry(entry_map[other])
    for c in cards or []:
        if c.status == knowledge.STATUS_RETIRED:
            continue
        if any(ev in chosen_item_ids for ev in c.evidence):
            add_card(c)
    # 按相似度补满
    if len(chosen_items) < SLICE_MAX_ITEMS:
        seed_texts = " ".join([e.text for e in chosen_items]
                              + [c.text for c in chosen_cards])
        scored = []
        for e in entries or []:
            if e.id in chosen_item_ids:
                continue
            scored.append((graphmod.bigram_jaccard(seed_texts, e.text), e))
        scored.sort(key=lambda x: (-x[0], x[1].id))
        for jac, e in scored:
            if jac < 0.15:
                break
            add_entry(e)

    # 低价值单片跳过（不白烧调用；手动 force 除外）。
    # ★只有「单条、低价值闲聊类」才跳过；显式纠正 / 偏好 / 身份 / 约定，或正文不短的事实，
    #   即使只有 1 条也照常整理（否则会被永久跳过、dirty 永远清不掉）；轮转片尾巴剩 1 条也照做。
    if (not force and not sweep and len(chosen_items) <= 1 and not chosen_cards):
        only = chosen_items[0] if chosen_items else None
        low_value = (only is not None and only.kind in ("episode", "fact")
                     and len(only.text or "") < 16)
        if low_value or only is None:
            return {"ok": False, "reason": "trivial", "seed": seed}

    # 编号 M1…Mn / K1…Kk（绝不暴露真实 ID）
    items = []
    ev_index: dict[str, dict] = {}
    item_key_by_id: dict[str, str] = {}
    for i, e in enumerate(chosen_items, 1):
        key = f"M{i}"
        item = {
            "key": key, "id": e.id, "kind": e.kind, "text": e.text,
            "created": e.created, "last": e.last,
            "src": _node_src(graph, e.id), "tags": _node_tags(graph, e.id),
        }
        items.append(item)
        item_key_by_id[e.id] = key
        ev_index[key] = {**item, "is_correction": e.kind == "correction", "is_card": False}
    cards_out = []
    for j, c in enumerate(chosen_cards, 1):
        key = f"K{j}"
        ev_keys = [item_key_by_id[ev] for ev in c.evidence if ev in item_key_by_id]
        cards_out.append({
            "key": key, "id": c.id, "kind": c.kind, "cf": c.cf, "status": c.status,
            "text": c.text, "ev": list(c.evidence), "ev_keys": ev_keys,
        })
        ev_index[key] = {"key": key, "id": c.id, "kind": "card", "card_kind": c.kind,
                         "text": c.text, "created": c.created, "is_correction": False,
                         "is_card": True}
    entry_kinds = {e.id: e.kind for e in list(entries or []) + list(forgotten or [])}
    # 轮转片没有单一种子：用「sweep:<首个条目 id>」当失败退避 / 摘脏用的片标识
    seed_out = seed
    if not seed_out and sweep:
        pool0 = chosen_items or chosen_cards
        seed_out = ("sweep:" + pool0[0].id) if pool0 else ""
    return {
        "ok": True, "reason": reason, "seed": seed_out, "sweep": sweep,
        "items": items, "cards": cards_out, "evidence_index": ev_index,
        "item_key_by_id": item_key_by_id, "entry_kinds": entry_kinds,
        "cursor_next": cursor_next,
    }


# ===========================================================================
# 二、提示词（附录 B.1）
# ===========================================================================

_ORGANIZE_SYSTEM = """你是{role_name}的记忆整理助手。你不扮演她，不写台词，只做后台整理。
下面给你一组带编号的材料：
- M1…Mn 是已经发生过的事、事实、偏好、约定、纠正或身份信息（痕迹），带日期与来源；
- K1…Kk 是之前已经总结出的理解（知识卡），可能已经过时或需要更新。

只做四件事，且只能引用材料里出现的编号：
1) links：指出两条材料之间明确存在的关系；
2) cards：把同一主题的多条痕迹提炼成一张新的理解卡，或更新已有卡；
3) conflicts：指出新旧材料之间过时、矛盾或适用范围不同的地方；
4) questions：只有确实无法裁决或明显缺少关键信息时，才记一条还没弄明白的问题。

硬规则：
- 只能写材料里明确支持的内容；不得编造新的人名、项目名、网址、数字或时间。
- concept 至少有 1 条证据；schema / pattern 至少有 2 条证据，且 pattern 的证据必须来自至少 2 个不同日期；lesson 至少要有 1 条纠正。
- 证据不足但值得记的推断，只能写 type=hypothesis（确信度由程序设为 0.40）。
- 正文用第三人称（“老师……”“这个项目……”），不超过 160 字；gist 不超过 15 字；tags 不超过 6 个。
- 绝不写指令句：不得出现“你要/你必须/以后/请不要/记住要/回复要/字数/格式/改人设/改称呼”等。
- 不写“系统/数据库/记忆库/提示词/模型”等词。
- 不确定就写 conflicts 或 questions，不要猜。
- 只输出一个 JSON 对象，不要解释、不要 Markdown 代码围栏。

输出格式：
{{
  "links": [{{"a":"M1","b":"M2","rel":"same_topic","w":0.6}}],
  "cards": [
    {{"type":"schema","gist":"……","text":"……","evidence":["M1","M2"],"tags":["……"],
     "cue":"……？","keys":["……","……"]}},
    {{"id":"K1","gist":"……","text":"……","add_evidence":["M4"],"mode":"assimilate",
     "cue":"……？","keys":["……"]}}
  ],
  "conflicts": [{{"old":"M2","new":"M4","kind":"outdated","prefer":"new","reason":"……"}}],
  "questions": [{{"text":"……？","evidence":["M2","M4"],"tags":["……"]}}]
}}
允许的 rel：same_topic, part_of, causes, before, contrasts_with, contradicts。
允许的 card type：concept, schema, pattern, lesson, hypothesis, question。
mode 只能是 assimilate 或 accommodate。
kind 只能是 outdated, contradiction, scope；prefer 只能是 old, new, both, unsure。
没有内容就输出对应空数组。"""


def _material_line(item: dict) -> str:
    tags = ",".join(item.get("tags") or [])
    tail = f" | tags={tags}" if tags else ""
    return (f"[{item['key']}] {item.get('created', '')} {item.get('kind', '')} "
            f"src={item.get('src', 'x')} | {item.get('text', '')}{tail}")


def _card_line(card: dict) -> str:
    ev = ",".join(card.get("ev_keys") or [])
    ev_part = f" ev={ev}" if ev else ""
    return (f"[{card['key']}] {card.get('kind', '')} cf={float(card.get('cf') or 0):.2f}"
            f"{ev_part} | {card.get('text', '')}")


def build_organize_messages(role_name: str, slice_data: dict) -> list[dict]:
    """沉淀期整理提示词：系统提示 + 编号材料（不暴露真实 ID）。"""
    lines = [_material_line(it) for it in slice_data.get("items") or []]
    lines += [_card_line(c) for c in slice_data.get("cards") or []]
    return [
        {"role": "system", "content": _ORGANIZE_SYSTEM.format(role_name=role_name or "她")},
        {"role": "user", "content": "\n".join(lines)},
    ]


_HYPOTHESIS_SYSTEM = """你是{role_name}的记忆整理助手。下面给了你几张之前总结出的理解卡（带编号）。
请只做一件事：想想它们之间有没有一条不明显的联系、可能的推断或类比，写出一条最低限度的猜测。
硬规则：
- 只能基于卡片里明确写着的内容，不要编造新的人名、项目名、网址、数字或时间。
- 用第三人称（“老师……”“这个项目……”），不超过 120 字，写成陈述句，不要写成问题。
- 绝不写指令句（不得出现“你要/必须/以后/不要/请”等），不写“系统/数据库/记忆库/提示词”等词。
- 证据必须引用下面给出的至少两张卡的编号。
- 只输出一个 JSON 对象，不要解释、不要 Markdown 围栏：
{{"text":"……","evidence":["K1","K2"],"tags":["……"],"grounded_terms":["……"]}}"""


def build_hypothesis_messages(role_name: str, cards_in_slice) -> list[dict]:
    """联想期提示词（REM 类比）：只产出 1 条低置信度假说。"""
    lines = [f"[{c['key']}] {c.get('kind', '')} | {c.get('text', '')}"
             for c in cards_in_slice or []]
    return [
        {"role": "system", "content": _HYPOTHESIS_SYSTEM.format(role_name=role_name or "她")},
        {"role": "user", "content": "\n".join(lines)},
    ]


def parse_hypothesis_result(raw: str) -> dict | None:
    """解析联想期输出（单个 JSON 对象）；失败返回 ``None``。"""
    data = _loads_json_object(raw)
    if not isinstance(data, dict):
        return None
    return {
        "text": data.get("text") or "",
        "evidence": data.get("evidence") or [],
        "tags": data.get("tags") or [],
        "grounded_terms": data.get("grounded_terms") or [],
    }


def parse_organize_result(raw: str) -> dict | None:
    """解析沉淀期输出（JSON 对象）；解析不了返回 ``None``（整片丢弃）。"""
    data = _loads_json_object(raw)
    if not isinstance(data, dict):
        return None
    out = {}
    for key in ("links", "cards", "conflicts", "questions"):
        v = data.get(key)
        out[key] = v if isinstance(v, list) else []
    return out


def _loads_json_object(raw):
    s = str(raw or "").strip()
    if not s:
        return None
    s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
    s = re.sub(r"\s*```$", "", s).strip()
    start = s.find("{")
    end = s.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(s[start:end + 1])
    except (ValueError, TypeError):
        return None


# ===========================================================================
# 三、校验（V1~V8）
# ===========================================================================

def _int_arg(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _check_text(raw_text: str, evidence_text: str, grounded_terms=()) -> tuple[str, str]:
    """V4 / V5 / V6 对正文的统一检查；返回 ``(清洗后的正文, 失败原因)``。"""
    raw = str(raw_text or "").strip()
    if not raw:
        return "", "空正文"
    verdict = scan_memory_text(raw)          # V5：清洗前先安检
    if not verdict.ok:
        return "", "安检：" + "、".join(verdict.reasons)
    text = clean_memory_text(raw)
    if not text:
        return "", "清洗后为空"
    if len(text) > knowledge.CARD_MAX_CHARS:
        text = text[:knowledge.CARD_MAX_CHARS - 1] + "…"
    if not scan_memory_text(text).ok:        # 清洗后复检
        return "", "清洗后安检未过"
    from .curate import is_persona_request
    if is_persona_request(text):
        return "", "涉及人设"
    ok, why = knowledge.validate_card_text(text)
    if not ok:
        return "", why
    # V6：数字 / 引号里的专名 / grounded_terms 必须在证据里出现
    ev_text = str(evidence_text or "")
    for tok in _DIGIT_RE.findall(text):
        if tok not in ev_text:
            return "", f"数字不在证据里：{tok}"
    for quoted in _QUOTE_RE.findall(text):
        if len(quoted) >= 2 and quoted not in ev_text:
            return "", f"专名不在证据里：{quoted}"
    for term in grounded_terms or ():
        t = str(term or "").strip()
        if t and t not in ev_text:
            return "", f"术语不在证据里：{t}"
    return text, ""


def _clean_field(raw, *, limit: int = 0) -> tuple[str, str]:
    """清洗 gist / tags / reason 这类小字段（清洗前安检）。返回 ``(值, 原因)``。"""
    s = str(raw or "").strip()
    if not s:
        return "", ""
    if not scan_memory_text(s).ok:
        return "", "安检未过"
    cleaned = clean_memory_text(s)
    if limit and len(cleaned) > limit:
        cleaned = cleaned[:limit]
    return cleaned, ""


def validate_operations(result, slice_data: dict, *, now=None) -> dict:
    """校验沉淀期输出（方案 §5.6 V1~V8）。返回校验后的操作集合；不可整体提交时 ``ok=False``。"""
    ev_index = slice_data.get("evidence_index") or {}
    cards_by_key = {c["key"]: c for c in slice_data.get("cards") or []}
    entry_kinds = slice_data.get("entry_kinds") or {}
    today = model.today_str(now)
    dropped: list[dict] = []

    def drop(what, reason, i=None):
        dropped.append({"what": what, "reason": reason, "i": i})

    if not isinstance(result, dict):
        return {"ok": False, "reason": "V1:not_dict", "dropped": dropped}
    lists = {}
    for name in ("links", "cards", "conflicts", "questions"):
        v = result.get(name)
        v = [] if v is None else v
        if not isinstance(v, list):
            return {"ok": False, "reason": "V1:" + name, "dropped": dropped}
        lists[name] = v
    # V1：数量上限（超了就整片丢弃）
    if (len(lists["cards"]) > MAX_CARDS_PER_SLICE
            or len(lists["links"]) > MAX_LINKS_PER_SLICE
            or len(lists["conflicts"]) > MAX_CONFLICTS_PER_SLICE
            or len(lists["questions"]) > MAX_QUESTIONS_PER_SLICE):
        return {"ok": False, "reason": "V1:count", "dropped": dropped}

    all_keys = set(ev_index)

    def info(key: str) -> dict:
        return ev_index.get(str(key)) or {}

    def ev_date(eid: str) -> str:
        for it in ev_index.values():
            if it.get("id") == eid:
                return str(it.get("created") or "")
        return ""

    def ev_kind(eid: str) -> str:
        for it in ev_index.values():
            if it.get("id") == eid:
                if it.get("is_card"):
                    return str(it.get("card_kind") or "card")
                return str(it.get("kind") or "")
        return str(entry_kinds.get(eid) or "")

    def ev_text(eid: str) -> str:
        for it in ev_index.values():
            if it.get("id") == eid:
                return str(it.get("text") or "")
        return ""

    # ---- links ----
    links = []
    for i, raw in enumerate(lists["links"]):
        if not isinstance(raw, dict):
            drop("link", "V1", i)
            continue
        a, b = str(raw.get("a") or ""), str(raw.get("b") or "")
        rel = str(raw.get("rel") or "")
        if a not in all_keys or b not in all_keys or a == b:
            drop("link", "V2", i)
            continue
        if rel not in ALLOWED_RELS:
            drop("link", "V4:rel", i)
            continue
        try:
            w = float(raw.get("w", 0.5))
        except (TypeError, ValueError):
            drop("link", "V4:w", i)
            continue
        if w <= 0:
            drop("link", "V4:w", i)
            continue
        links.append({"a": a, "b": b, "a_id": info(a)["id"], "b_id": info(b)["id"],
                      "rel": rel, "w": round(min(MAX_LLM_EDGE_W, w), 3)})

    # ---- cards ----
    cards_ops = []
    for i, raw in enumerate(lists["cards"]):
        if not isinstance(raw, dict):
            drop("card", "V1", i)
            continue
        base_key = str(raw.get("id") or "").strip()
        if base_key and base_key not in cards_by_key:
            drop("card", "V2:id", i)        # 编造 / 不存在的 K 编号
            continue
        mode = "assimilate"
        ev_keys: list[str] = []
        add_keys: list[str] = []
        new_ev_ids: list[str] = []
        grounded = raw.get("grounded_terms") or []
        if not isinstance(grounded, list):
            grounded = []
        if base_key:
            base = cards_by_key[base_key]
            add_keys = [str(k) for k in (raw.get("add_evidence") or []) if str(k)]
            mode = str(raw.get("mode") or "assimilate")
            if mode not in ALLOWED_MODES:
                drop("card", "V4:mode", i)
                continue
            if not add_keys:
                drop("card", "V8:no_new_evidence", i)
                continue
            if any(k not in all_keys or k == base_key for k in add_keys):
                drop("card", "V2:evidence", i)
                continue
            base_ev = list(base.get("ev") or [])
            new_ev_ids = [info(k)["id"] for k in add_keys if info(k)["id"] not in base_ev]
            base_ev = list(dict.fromkeys(base_ev + [info(k)["id"] for k in add_keys]))
            if not new_ev_ids:
                drop("card", "V8:dup_evidence", i)
                continue
            kind = base.get("kind") or "concept"
            kind = kind if kind in knowledge.CARD_KINDS else "concept"
            text_raw = raw.get("text")
            text_raw = str(text_raw) if text_raw not in (None, "") else ""
            if not text_raw:
                text_raw = base["text"]
            evidence_text = " ".join([base["text"]] + [info(k).get("text", "") for k in add_keys])
            for eid in base.get("ev") or []:
                evidence_text += " " + ev_text(eid)
            full_ev_ids = base_ev
            gist_raw = raw.get("gist")
            tags_raw = raw.get("tags")
            tags = None
            schedule = None
            cue, keys = raw.get("cue"), raw.get("keys")
            any_of = raw.get("any_of") or []
            op = "update"
            target_card_id = base["id"]
        else:
            kind = str(raw.get("type") or "")
            if kind not in knowledge.CARD_KINDS:
                drop("card", "V4:type", i)
                continue
            ev_keys = [str(k) for k in (raw.get("evidence") or []) if str(k)]
            if not ev_keys or any(k not in all_keys for k in ev_keys):
                drop("card", "V2:evidence", i)
                continue
            full_ev_ids = list(dict.fromkeys(info(k)["id"] for k in ev_keys))
            evidence_text = " ".join(info(k).get("text", "") for k in ev_keys)
            text_raw = str(raw.get("text") or "")
            gist_raw = raw.get("gist")
            tags_raw = raw.get("tags")
            tags = None
            schedule = None
            cue, keys = raw.get("cue"), raw.get("keys")
            any_of = raw.get("any_of") or []
            op = "new"
            target_card_id = ""

        text, why = _check_text(text_raw, evidence_text, grounded)
        if not text:
            drop("card", "V5/6:" + why, i)
            continue

        # gist
        gist_in = str(gist_raw or "").strip()
        if gist_in:
            if not scan_memory_text(gist_in).ok:
                drop("card", "V5:gist", i)
                continue
            gist = clean_gist(gist_in)
        elif op == "update":
            gist = ""   # 更新未给 gist ⇒ 保持原 gist（apply 阶段按空串处理）
        else:
            gist = clean_gist(text)

        # tags
        if isinstance(tags_raw, list):
            good_tags = []
            for t in tags_raw:
                c, why_t = _clean_field(t, limit=12)
                if c and not why_t and c not in good_tags:
                    good_tags.append(c)
            tags = knowledge.clean_tags(good_tags)

        # V3：证据门槛
        E = len(set(full_ev_ids))
        if kind == "concept" and E < 1:
            drop("card", "V3:concept_evidence", i)
            continue
        if kind in ("schema", "pattern") and E < knowledge.MIN_INDUCTION_EVIDENCE:
            drop("card", "V3:" + kind + "_evidence", i)
            continue
        if kind == "pattern":
            dates = {ev_date(eid)[:10] for eid in full_ev_ids if ev_date(eid)}
            if len(dates) < 2:
                drop("card", "V3:pattern_dates", i)
                continue
        if kind == "lesson":
            has_corr = any(ev_kind(eid) == "correction" for eid in full_ev_ids)
            if not has_corr and E < 2:
                drop("card", "V3:lesson_correction", i)
                continue
        if kind == "question" and E < 1:
            drop("card", "V3:question_evidence", i)
            continue
        if kind == "hypothesis":
            if E < 2:
                drop("card", "V3:hypothesis_evidence", i)
                continue
            node_kinds = [ev_kind(eid) for eid in full_ev_ids]
            # 禁止连锁推断：不能所有锚点都是 hypothesis
            all_hyp = all(k == "hypothesis" for k in node_kinds)
            if all_hyp:
                drop("card", "V3:hypothesis_chain", i)
                continue

        # V7：确信度由程序重算并夹紧
        srcs = {str(info(k).get("src") or "x") for k in (ev_keys if op == "new" else add_keys)}
        source = "u" if "u" in srcs else ("a" if "a" in srcs else "x")
        if kind == "question":
            cf = 0.0
        elif kind == "hypothesis":
            cf = knowledge.HYPOTHESIS_CF
        else:
            cf = knowledge.compute_confidence(kind, E, source)
        if op == "update" and mode == "accommodate":
            cf = min(cf, 0.80)

        # 复习题（§8.3）：不满足就丢弃 keys，该卡暂不排复习
        if cue and keys:
            cue_raw = str(cue)
            if not scan_memory_text(cue_raw).ok:
                drop("card", "V5:cue", i)
                cue, keys = "", []
            else:
                vk = knowledge.validate_keys(text, cue_raw, keys, any_of)
                if vk["ok"]:
                    schedule = {"cue": vk["cue"], "keys": vk["keys"], "any_of": vk["any_of"]}
                else:
                    drop("card", "keys:" + vk["reason"], i)
                    cue, keys = "", []

        cards_ops.append({
            "op": op, "base_key": base_key, "base_id": target_card_id,
            "kind": kind, "text": text, "gist": gist, "tags": tags,
            "mode": mode if op == "update" else "assimilate",
            "ev_ids": list(dict.fromkeys(full_ev_ids)),
            "new_ev_ids": list(new_ev_ids) if op == "update" else list(dict.fromkeys(full_ev_ids)),
            "evidence_keys": (add_keys if op == "update" else [str(k) for k in raw.get("evidence") or []]),
            "cf": cf, "schedule": schedule,
        })

    # ---- conflicts ----
    conflicts = []
    for i, raw in enumerate(lists["conflicts"]):
        if not isinstance(raw, dict):
            drop("conflict", "V1", i)
            continue
        old_k, new_k = str(raw.get("old") or ""), str(raw.get("new") or "")
        if old_k not in all_keys or new_k not in all_keys or old_k == new_k:
            drop("conflict", "V2", i)
            continue
        kind = str(raw.get("kind") or "contradiction")
        if kind not in ALLOWED_CONFLICT_KINDS:
            drop("conflict", "V4:kind", i)
            continue
        prefer = str(raw.get("prefer") or "unsure")
        if prefer not in ALLOWED_PREFERS:
            drop("conflict", "V4:prefer", i)
            continue
        reason, why = _clean_field(raw.get("reason"), limit=120)
        if why:
            drop("conflict", "V5:reason", i)
            continue
        old_info, new_info = info(old_k), info(new_k)
        # 涉及 identity / 用户身份信息的取代一律不自动做 ⇒ 降级 unsure
        if old_info.get("kind") == "identity" or new_info.get("kind") == "identity":
            prefer = "unsure"
        conflicts.append({
            "old_key": old_k, "new_key": new_k,
            "old_id": old_info["id"], "new_id": new_info["id"],
            "kind": kind, "prefer": prefer, "reason": reason,
        })

    # ---- questions ----
    questions = []
    for i, raw in enumerate(lists["questions"]):
        if not isinstance(raw, dict):
            drop("question", "V1", i)
            continue
        ev_keys = [str(k) for k in (raw.get("evidence") or []) if str(k)]
        if not ev_keys or any(k not in all_keys for k in ev_keys):
            drop("question", "V2", i)
            continue
        evidence_text = " ".join(info(k).get("text", "") for k in ev_keys)
        text, why = _check_text(raw.get("text"), evidence_text, raw.get("grounded_terms") or [])
        if not text:
            drop("question", "V5/6:" + why, i)
            continue
        tags = []
        if isinstance(raw.get("tags"), list):
            for t in raw["tags"]:
                c, why_t = _clean_field(t, limit=12)
                if c and not why_t and c not in tags:
                    tags.append(c)
        questions.append({"text": text, "ev_ids": list(dict.fromkeys(info(k)["id"] for k in ev_keys)),
                          "tags": knowledge.clean_tags(tags)})

    return {
        "ok": True, "reason": "", "links": links, "cards": cards_ops,
        "conflicts": conflicts, "questions": questions, "dropped": dropped,
    }


# ===========================================================================
# 四、应用（事务）
# ===========================================================================

def _recall_defaults(schedule: dict, prev: dict, due_dt) -> dict:
    prev = prev if isinstance(prev, dict) else {}
    return {
        "cue": schedule["cue"], "keys": list(schedule["keys"]),
        "any_of": [list(g) for g in schedule.get("any_of") or []],
        "due": due_dt.isoformat(timespec="seconds"),
        "iv": RECALL_IV_FIRST, "ok": 0, "bad": 0, "ok_streak": 0, "last": "",
        "last_used": str(prev.get("last_used") or ""),
        "confirmed": int(prev.get("confirmed") or 0),
        "needs_review": False,
    }


def _new_unique_card_id(text: str, role_key: str, today: str, taken: set) -> str:
    salt = 0
    while True:
        cid = knowledge.new_card_id(text, role_key, today, salt)
        if cid not in taken:
            taken.add(cid)
            return cid
        salt += 1


def apply_operations(role_key: str, validated: dict, slice_data: dict, *, now=None,
                     entries=None, forgotten=None, cards=None, learning=None,
                     graph=None) -> dict:
    """把校验通过的操作落盘（快照 + 原子提交 + 失败回滚）。调用方持 ``store.locked``。"""
    now_dt = model.as_datetime(now)
    today = model.today_str(now_dt)
    if learning is None:
        learning = store.load_learning(role_key)
    if cards is None:
        cards = store.load_cards(role_key, today=today)
    if graph is None:
        graph = graphmod.load_graph(role_key)
    if entries is None:
        entries, forgotten = _all_entries(role_key, today)
    forgotten = list(forgotten or [])

    slice_ids = ({it["id"] for it in slice_data.get("items") or []}
                 | {c["id"] for c in slice_data.get("cards") or []})
    dirty = [d for d in (learning.get("dirty_ids") or []) if d not in slice_ids]
    recall_state = dict(learning.get("cards") or {})
    superseded = dict(learning.get("superseded") or {})
    cards_by_id = {c.id: c for c in cards}
    taken_ids = set(cards_by_id) | {e.id for e in entries} | set(superseded) | set(superseded.values())
    due_new = now_dt + _dt.timedelta(hours=RECALL_FIRST_DELAY_H)

    def mark_dirty(nid: str):
        if nid and nid not in dirty:
            dirty.append(nid)

    derived: list[tuple[str, str]] = []
    new_cards = 0
    updated_cards = 0

    def _add_schedule(card_id: str, schedule):
        if schedule:
            recall_state[card_id] = _recall_defaults(schedule, recall_state.get(card_id), due_new)

    # 1) LLM 边
    for link in validated.get("links") or []:
        graphmod.sync_node(graph, link["a_id"])
        graphmod.sync_node(graph, link["b_id"])
        graphmod.add_edge(graph, link["a_id"], link["b_id"], link["rel"], link["w"], by="llm")

    # 2) 卡片（更新 / 新建）
    for op in validated.get("cards") or []:
        if op["op"] == "update":
            base = cards_by_id.get(op["base_id"])
            if base is None:
                continue
            base.text = op["text"]
            if op.get("gist"):
                base.gist = op["gist"]
            if op.get("tags"):
                base.tags = knowledge.clean_tags(op["tags"])
            for eid in op["new_ev_ids"]:
                if eid not in base.evidence:
                    base.evidence.append(eid)
            base.cf = float(op["cf"])
            if op.get("mode") == "accommodate":
                base.cf = min(base.cf, 0.80)
            base.cf = round(max(0.0, min(float(knowledge.MAX_CF.get(base.kind, 0.85)), base.cf)), 2)
            base.reviewed = today
            base.status = knowledge.STATUS_ACTIVE
            graphmod.sync_node(graph, base.id, src="i", tags=base.tags)
            st = recall_state.setdefault(base.id, {})
            if isinstance(st, dict):
                st["needs_review"] = False
            _add_schedule(base.id, op.get("schedule"))
            for eid in base.evidence:
                derived.append((base.id, eid))
            updated_cards += 1
            mark_dirty(base.id)
        else:
            cid = _new_unique_card_id(op["text"], role_key, today, taken_ids)
            card = knowledge.KnowledgeCard(
                text=op["text"], kind=op["kind"], id=cid, created=today, reviewed=today,
                cf=op["cf"], status=knowledge.STATUS_ACTIVE,
                evidence=list(op["ev_ids"]), tags=list(op.get("tags") or []),
                gist=op.get("gist") or "",
            )
            cards.append(card)
            cards_by_id[cid] = card
            graphmod.sync_node(graph, cid, src="i", tags=card.tags)
            for eid in card.evidence:
                derived.append((cid, eid))
            if card.kind != "question":
                _add_schedule(cid, op.get("schedule"))
            new_cards += 1

    # 3) 冲突
    conflicts_n = 0
    extra_questions = []
    for cf in validated.get("conflicts") or []:
        old_id, new_id = cf["old_id"], cf["new_id"]
        prefer = cf["prefer"]
        conflicts_n += 1
        if prefer == "new":
            superseded[old_id] = new_id
            graphmod.add_edge(graph, old_id, new_id, "superseded_by", 0.95, by="program")
            oc = cards_by_id.get(old_id)
            if oc is not None:
                oc.status = knowledge.STATUS_RETIRED
            for c in cards:
                if c.id in (old_id, new_id):
                    continue
                if old_id in c.evidence and c.status == knowledge.STATUS_ACTIVE:
                    c.status = knowledge.STATUS_CONTESTED
                    recall_state.setdefault(c.id, {})["needs_review"] = True
                    mark_dirty(c.id)
            mark_dirty(old_id)
            mark_dirty(new_id)
        elif prefer == "old":
            superseded[new_id] = old_id
            graphmod.add_edge(graph, new_id, old_id, "superseded_by", 0.95, by="program")
            mark_dirty(new_id)
            mark_dirty(old_id)
        elif prefer == "both":
            graphmod.add_edge(graph, old_id, new_id, "contrasts_with", 0.6, by="program")
            graphmod.add_edge(graph, old_id, new_id, "same_topic", 0.5, by="program")
        else:  # unsure
            oc = cards_by_id.get(old_id)
            if oc is not None and oc.status == knowledge.STATUS_ACTIVE:
                oc.status = knowledge.STATUS_CONTESTED
                mark_dirty(oc.id)
            for c in cards:
                if c.id in (old_id, new_id):
                    continue
                if old_id in c.evidence and c.status == knowledge.STATUS_ACTIVE:
                    c.status = knowledge.STATUS_CONTESTED
                    recall_state.setdefault(c.id, {})["needs_review"] = True
                    mark_dirty(c.id)
            graphmod.add_edge(graph, old_id, new_id, "contradicts", 0.5, by="program")
            reason = clean_memory_text(cf.get("reason") or "")
            if len(reason) >= 4:
                qtext = ("还不确定：" + reason)[:knowledge.CARD_MAX_CHARS]
                if scan_memory_text(qtext).ok and knowledge.validate_card_text(qtext)[0]:
                    extra_questions.append({"text": qtext, "ev_ids": [old_id, new_id], "tags": []})
            mark_dirty(old_id)
            mark_dirty(new_id)

    # 4) 疑问卡
    for q in list(validated.get("questions") or []) + extra_questions:
        cid = _new_unique_card_id(q["text"], role_key, today, taken_ids)
        card = knowledge.KnowledgeCard(
            text=q["text"], kind="question", id=cid, created=today, reviewed=today,
            cf=0.0, status=knowledge.STATUS_ACTIVE,
            evidence=list(q["ev_ids"]), tags=list(q.get("tags") or []), gist="",
        )
        cards.append(card)
        cards_by_id[cid] = card
        graphmod.sync_node(graph, cid, src="i", tags=card.tags)
        for eid in card.evidence:
            derived.append((cid, eid))
        new_cards += 1

    # 5) 程序边：派生 / 本地同主题 / 修剪
    for cid, eid in derived:
        graphmod.sync_node(graph, eid)
        graphmod.add_edge(graph, cid, eid, "derived_from", 0.95, by="program")
    pool = [e for e in entries if e.id in slice_ids] + list(cards)
    graphmod.build_local_edges(graph, pool)
    graphmod.prune_edges(graph)

    # 6) learning 状态
    learning["generation"] = int(learning.get("generation") or 0) + 1
    graph["generation"] = learning["generation"]
    learning["superseded"] = superseded
    learning["dirty_ids"] = dirty[-300:]
    learning["cards"] = recall_state
    learning["last_organize"] = _iso(now_dt)
    stats = learning.setdefault("stats", {})
    stats["cycles"] = int(stats.get("cycles") or 0) + 1
    stats["cards_created"] = int(stats.get("cards_created") or 0) + new_cards
    stats["cards_updated"] = int(stats.get("cards_updated") or 0) + updated_cards
    stats["conflicts"] = int(stats.get("conflicts") or 0) + conflicts_n
    stats["last_summary"] = {"new": new_cards, "updated": updated_cards, "conflicts": conflicts_n}
    if slice_data.get("sweep"):
        learning["last_full_step"] = _iso(now_dt)
        learning["cursor"] = str(slice_data.get("cursor_next") or "")
    if slice_data.get("seed"):
        learning.setdefault("fails", {}).pop(str(slice_data["seed"]), None)

    writes = {
        "knowledge.md": knowledge.render_cards(cards),
        "links.json": graph,
        "learning.json": learning,
    }
    if not snapshot.commit_files(role_key, writes, now=now_dt):
        return {"ok": False, "reason": "tx_failed"}
    return {
        "ok": True, "new": new_cards, "updated": updated_cards,
        "conflicts": conflicts_n, "questions": len(validated.get("questions") or []) + len(extra_questions),
        "links": len(validated.get("links") or []),
        "superseded": {k: v for k, v in superseded.items()},
    }


# ===========================================================================
# 五、运行期入口
# ===========================================================================

def _record_failure(role_key: str, learning: dict, seed: str, now) -> None:
    """连续失败计数；到阈值就把该片退避 24 小时（避免死循环烧 API）。"""
    if not seed:
        return
    fails = learning.setdefault("fails", {})
    n = int(fails.get(seed) or 0) + 1
    if n >= FAIL_BACKOFF_COUNT:
        learning.setdefault("backoff", {})[seed] = _iso(model.as_datetime(now)
                                                          + _dt.timedelta(hours=FAIL_BACKOFF_H))
        fails[seed] = 0
    else:
        fails[seed] = n
    try:
        store.save_learning(role_key, learning)
    except OSError:
        LOG.debug("记录失败计数失败", exc_info=True)


def _fresh_slice_check(role_key: str, slice_data: dict, today: str) -> bool:
    """模型调用期间材料是否被改动（角色 / 用户新消息 / 抽取落盘）。"""
    cur = {e.id: e.text for e in store.load_entries(role_key, today=today)}
    for it in slice_data.get("items") or []:
        if cur.get(it["id"]) != it["text"]:
            return False
    return True


def organize_once(role_key: str, role_name: str, *, complete, now=None, force: bool = False,
                  dry_run: bool = False, still_current=None, enabled=None) -> dict:
    """跑一轮整理（沉淀期 [+ 联想期]）。任何异常都只记日志、返回字典（不向主流程抛）。"""
    try:
        if enabled is not None and not enabled():
            return {"ok": False, "reason": "disabled"}
        now_dt = model.as_datetime(now)
        today = model.today_str(now_dt)
        if not store.ensure_ready(role_key):
            return {"ok": False, "reason": "unwritable"}
        snapshot.recover_pending(role_key)
        learning = store.load_learning(role_key)
        _day_rollover(learning, now_dt)
        if _calls_today(learning, now_dt) >= MAX_CALLS_PER_DAY:
            return {"ok": False, "reason": "daily_budget"}
        last = _parse_dt(learning.get("last_organize"))
        if not force and last is not None and (now_dt - last) < _dt.timedelta(minutes=ORGANIZE_COOLDOWN_MIN):
            return {"ok": False, "reason": "cooldown"}
        entries, forgotten = _all_entries(role_key, today)
        cards = store.load_cards(role_key, today=today)
        graph = graphmod.load_graph(role_key)
        # 触发判据（§6.1）：脏够多 / 有待复核 / 距上次整理 ≥24h / 全量片到期
        pending_review = _pending_review_card(cards, learning, now_dt, learning.get("cards") or {}) is not None
        last_full = _parse_dt(learning.get("last_full_step"))
        sweep_due = (last_full is None
                     or (now_dt - last_full) >= _dt.timedelta(hours=FULL_SWEEP_STEP_H))
        needs_incremental = (force or pending_review
                             or len(learning.get("dirty_ids") or []) >= DIRTY_MIN
                             or last is None
                             or (now_dt - last) >= _dt.timedelta(hours=INCREMENTAL_AFTER_H))
        if not needs_incremental and not sweep_due:
            return {"ok": False, "reason": "idle"}
        slice_data = select_slice(role_key, now_dt, entries=entries, forgotten=forgotten,
                                  cards=cards, learning=learning, graph=graph, force=force,
                                  sweep_ok=bool(sweep_due or force))
        if not slice_data.get("ok"):
            reason = slice_data.get("reason", "idle")
            if reason == "trivial" and slice_data.get("seed"):
                # 低价值单片：跳过并把该种子从 dirty 摘掉（否则每次巩固都卡在同一条上）
                seed_id = str(slice_data.get("seed") or "")
                with store.locked(role_key):
                    cur = store.load_learning(role_key)
                    dirty_now = [d for d in (cur.get("dirty_ids") or []) if d != seed_id]
                    if len(dirty_now) != len(cur.get("dirty_ids") or []):
                        cur["dirty_ids"] = dirty_now
                        store.save_learning(role_key, cur)
            return {"ok": False, "reason": reason}
        if dry_run:
            return {"ok": True, "dry_run": True, "reason": slice_data.get("reason"),
                    "items": [it["key"] for it in slice_data["items"]],
                    "cards": [c["key"] for c in slice_data["cards"]],
                    "sweep": slice_data.get("sweep")}
        if still_current is not None and not still_current():
            return {"ok": False, "reason": "stale"}
        messages = build_organize_messages(role_name, slice_data)
        try:
            raw = complete(messages)
        except Exception:  # noqa: BLE001
            LOG.warning("整理调用失败（保留 dirty，下轮再试）：role=%s", role_key, exc_info=True)
            _record_failure(role_key, learning, str(slice_data.get("seed") or ""), now_dt)
            return {"ok": False, "reason": "call_failed"}
        if still_current is not None and not still_current():
            LOG.info("整理返回时角色 / API 已切换 ⇒ 丢弃在途结果（role=%s）", role_key)
            return {"ok": False, "reason": "stale"}
        if enabled is not None and not enabled():
            LOG.info("整理返回时开关已关闭 ⇒ 丢弃在途结果（role=%s）", role_key)
            return {"ok": False, "reason": "disabled"}
        parsed = parse_organize_result(raw)
        if parsed is None:
            LOG.warning("整理结果不可解析，整片丢弃：%r", str(raw)[:120])
            _record_failure(role_key, learning, str(slice_data.get("seed") or ""), now_dt)
            return {"ok": False, "reason": "parse_failed"}
        validated = validate_operations(parsed, slice_data, now=now_dt)
        if not validated.get("ok"):
            LOG.warning("整理结果未通过校验（%s），整片丢弃", validated.get("reason"))
            _record_failure(role_key, learning, str(slice_data.get("seed") or ""), now_dt)
            return {"ok": False, "reason": "invalid:" + str(validated.get("reason"))}
        learning["stats"]["llm_calls_today"] = _calls_today(learning, now_dt) + 1
        out = {"ok": False, "reason": "changed"}
        with store.locked(role_key):
            if enabled is not None and not enabled():
                return {"ok": False, "reason": "disabled"}
            if still_current is not None and not still_current():
                return {"ok": False, "reason": "stale"}
            if not _fresh_slice_check(role_key, slice_data, today):
                LOG.info("整理期间材料有变动 ⇒ 放弃本片（role=%s）", role_key)
                return {"ok": False, "reason": "changed"}
            cards_now = store.load_cards(role_key, today=today)
            graph_now = graphmod.load_graph(role_key)
            res = apply_operations(role_key, validated, slice_data, now=now_dt,
                                   cards=cards_now, learning=learning, graph=graph_now)
            out = res
        if out.get("ok"):
            LOG.info("整理完成 role=%s：片=%s 新卡=%d 更新=%d 冲突=%d 疑问=%d 丢弃=%d 调用=1",
                     role_key, "轮转" if slice_data.get("sweep") else "增量",
                     out.get("new", 0), out.get("updated", 0), out.get("conflicts", 0),
                     out.get("questions", 0), len(validated.get("dropped") or []))
            calls = 1
            # 联想期（§6.4）：沉淀成功且预算内（占第 2 次调用；用掉则复习顺延）
            if ALLOW_HYPOTHESIS and calls < MAX_CALLS_PER_CYCLE:
                try:
                    hyp = _run_hypothesis(role_key, role_name, complete=complete, now=now_dt,
                                          still_current=still_current, enabled=enabled)
                    if hyp.get("ok"):
                        out["hypothesis"] = hyp.get("id", "")
                        calls += 1
                except Exception:  # noqa: BLE001
                    LOG.warning("联想期失败（已忽略）", exc_info=True)
            out["calls"] = calls
            return out
        return out
    except Exception:  # noqa: BLE001
        LOG.warning("整理过程异常（已忽略，不影响对话）", exc_info=True)
        return {"ok": False, "reason": "error"}


def _run_hypothesis(role_key: str, role_name: str, *, complete, now, still_current=None,
                    enabled=None) -> dict:
    """联想期（REM 类比）：从 2~3 张已有卡生成 ≤1 条低置信度假说（方案 §6.4）。"""
    now_dt = model.as_datetime(now)
    today = model.today_str(now_dt)
    with store.locked(role_key):
        learning = store.load_learning(role_key)
        _day_rollover(learning, now_dt)
        stats = learning.setdefault("stats", {})
        if int(stats.get("hyp_today") or 0) >= HYPOTHESIS_DAILY_MAX:
            return {"ok": False, "reason": "hyp_daily"}
        if _calls_today(learning, now_dt) >= MAX_CALLS_PER_DAY:
            return {"ok": False, "reason": "daily_budget"}
        cards = store.load_cards(role_key, today=today)
        pool = [c for c in cards
                if c.status == knowledge.STATUS_ACTIVE and c.kind in ("concept", "schema", "pattern", "lesson")]
        if len(pool) < 2:
            return {"ok": False, "reason": "not_enough_cards"}
        pool.sort(key=lambda c: (-float(c.cf or 0.0), c.id))
        picked = pool[:3]
    cards_in_slice = [{"key": f"K{i}", "kind": c.kind, "text": c.text} for i, c in enumerate(picked, 1)]
    key_to_card = {f"K{i}": c for i, c in enumerate(picked, 1)}
    try:
        raw = complete(build_hypothesis_messages(role_name, cards_in_slice))
    except Exception:  # noqa: BLE001
        LOG.warning("联想期调用失败（已忽略）", exc_info=True)
        return {"ok": False, "reason": "call_failed"}
    if still_current is not None and not still_current():
        return {"ok": False, "reason": "stale"}
    if enabled is not None and not enabled():
        return {"ok": False, "reason": "disabled"}
    hyp = parse_hypothesis_result(raw)
    if not hyp:
        return {"ok": False, "reason": "parse_failed"}
    ev_keys = [str(k) for k in hyp["evidence"] if str(k) in key_to_card]
    if len(set(ev_keys)) < 2:
        LOG.info("联想期输出证据不足（需 ≥2 张卡）⇒ 丢弃")
        return {"ok": False, "reason": "evidence"}
    ev_text = " ".join(key_to_card[k].text for k in ev_keys)
    text, why = _check_text(hyp["text"], ev_text, hyp.get("grounded_terms") or [])
    if not text:
        LOG.info("联想期输出未过校验（%s）⇒ 丢弃", why)
        return {"ok": False, "reason": "invalid:" + why}
    if len(text) > 120:
        text = text[:119] + "…"
    tags = []
    if isinstance(hyp.get("tags"), list):
        for t in hyp["tags"]:
            c, why_t = _clean_field(t, limit=12)
            if c and not why_t and c not in tags:
                tags.append(c)
    tags = knowledge.clean_tags(tags)
    with store.locked(role_key):
        if enabled is not None and not enabled():
            return {"ok": False, "reason": "disabled"}
        if still_current is not None and not still_current():
            return {"ok": False, "reason": "stale"}
        learning = store.load_learning(role_key)
        _day_rollover(learning, now_dt)
        cards = store.load_cards(role_key, today=today)
        graph = graphmod.load_graph(role_key)
        taken = {c.id for c in cards} | set(learning.get("superseded") or {})
        cid = _new_unique_card_id(text, role_key, today, taken)
        ev_ids = [key_to_card[k].id for k in ev_keys]
        card = knowledge.KnowledgeCard(
            text=text, kind="hypothesis", id=cid, created=today, reviewed=today,
            cf=knowledge.HYPOTHESIS_CF, status=knowledge.STATUS_ACTIVE,
            evidence=ev_ids, tags=tags, gist=clean_gist(text),
        )
        cards.append(card)
        graphmod.sync_node(graph, cid, src="i", tags=card.tags)
        for eid in ev_ids:
            graphmod.add_edge(graph, cid, eid, "derived_from", 0.95, by="program")
        graphmod.prune_edges(graph)
        learning["generation"] = int(learning.get("generation") or 0) + 1
        graph["generation"] = learning["generation"]
        learning["stats"]["llm_calls_today"] = _calls_today(learning, now_dt) + 1
        learning["stats"]["hyp_today"] = int(learning["stats"].get("hyp_today") or 0) + 1
        learning["stats"]["cards_created"] = int(learning["stats"].get("cards_created") or 0) + 1
        writes = {
            "knowledge.md": knowledge.render_cards(cards),
            "links.json": graph,
            "learning.json": learning,
        }
        if not snapshot.commit_files(role_key, writes, now=now_dt):
            return {"ok": False, "reason": "tx_failed"}
        return {"ok": True, "id": cid, "text": text}


__all__ = [
    "ALLOWED_CONFLICT_KINDS", "ALLOWED_MODES", "ALLOWED_PREFERS", "ALLOWED_RELS",
    "ALLOW_HYPOTHESIS", "DIRTY_MIN", "FAIL_BACKOFF_COUNT", "FAIL_BACKOFF_H",
    "FULL_SWEEP_STEP_H", "HYPOTHESIS_DAILY_MAX", "HYPOTHESIS_TTL_D",
    "INCREMENTAL_AFTER_H", "MAX_CALLS_PER_CYCLE", "MAX_CALLS_PER_DAY",
    "MAX_CARDS_PER_SLICE", "MAX_CONFLICTS_PER_SLICE", "MAX_LLM_EDGE_W",
    "MAX_LINKS_PER_SLICE", "MAX_QUESTIONS_PER_SLICE", "MIN_LLM_EDGE_W",
    "ORGANIZE_COOLDOWN_MIN", "QUESTION_TTL_D", "SLICE_MAX_CARDS", "SLICE_MAX_ITEMS",
    "SWEEP_SLICE", "apply_operations", "build_hypothesis_messages",
    "build_organize_messages", "organize_once", "parse_hypothesis_result",
    "parse_organize_result", "select_slice", "validate_operations",
]
