"""间隔提取练习 + 沉睡证据的线索唤醒（方案 §8）。

2026-12-19 按《IgnotusAssistant-记忆整理与学习方案-2026-12-19.md》§8 落地。纯标准库。

- 练习 = **先闭卷作答、再按键子串判分**（不信模型自评）；一次批量调用，每周期最多 4 题。
- 调度：首次间隔 1 天；成功后 ×2.2（封顶 60 天），连续成功 3 次且间隔 ≥14 天 ⇒ 进入 60 天长间隔；
  失败后 ×0.4（下限 0.5 天），连续失败 2 次 ⇒ 排入下次整理复核。
- 线索唤醒：每周期最多 2 条沉睡证据，与练习共用同一批模型调用；命中才 ``model.wake_dormant``。
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import unicodedata

from ..logging_setup import get_logger
from . import inject, knowledge, model, snapshot, store
from .inject import tokenize
from .scan import clean_memory_text

LOG = get_logger("memory.recall")

# ---- 默认参数（方案附录 C）----
RECALL_MAX_ITEMS = 4
RECALL_FIRST_DELAY_H = 8        # 新卡首次到期至少延迟（小时）
RECALL_IV_FIRST = 1.0           # 首次间隔（天）
RECALL_IV_FACTOR = 2.2          # 成功后间隔倍率
RECALL_IV_MAX = 60.0            # 间隔上限（天）
RECALL_FAIL_FACTOR = 0.4        # 失败后间隔倍率
RECALL_FAIL_MIN = 0.5           # 失败后间隔下限（天）
RECALL_GRADUATE_OK = 3          # 连续成功次数
RECALL_GRADUATE_IV = 14.0       # 且间隔 ≥ 此值 → 进入长间隔
REMIND_MAX = 2                  # 每周期线索唤醒沉睡证据上限
REMIND_MIN_OVERLAP = 1          # 线索命中至少答出 1 个关键点
MAX_CALLS_PER_DAY = 24

_UNKNOWN_ANSWERS = (
    "不知道", "想不起来", "不确定", "忘了", "不记得", "不记得了", "记不清",
    "记不得了", "不太确定", "不清楚", "没印象", "无", "不会",
)


def _iso(dt: _dt.datetime) -> str:
    return dt.isoformat(timespec="seconds")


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
    today = model.today_str(now)
    stats = learning.setdefault("stats", {})
    if stats.get("day") != today:
        stats["day"] = today
        stats["llm_calls_today"] = 0
        stats["hyp_today"] = 0


def _calls_today(learning: dict, now) -> int:
    _day_rollover(learning, now)
    return max(0, int(learning.get("stats", {}).get("llm_calls_today") or 0))


# ===========================================================================
# 一、调度
# ===========================================================================

def next_interval(ok: bool, iv, ok_streak: int = 0) -> float:
    """成功后间隔 ×2.2（封顶 60）；连续成功 ≥3 且间隔 ≥14 天 ⇒ 直接进入 60 天长间隔。

    失败后 ×0.4（下限 0.5 天）。
    """
    try:
        cur = float(iv)
    except (TypeError, ValueError):
        cur = RECALL_IV_FIRST
    if cur <= 0:
        cur = RECALL_IV_FIRST
    if ok:
        nxt = round(min(RECALL_IV_MAX, max(1.0, cur * RECALL_IV_FACTOR)), 2)
        if int(ok_streak or 0) >= RECALL_GRADUATE_OK and nxt >= RECALL_GRADUATE_IV:
            return float(RECALL_IV_MAX)
        return nxt
    return round(max(RECALL_FAIL_MIN, cur * RECALL_FAIL_FACTOR), 2)


def select_due(learning: dict, cards_by_id: dict, now, *,
               max_items: int = RECALL_MAX_ITEMS) -> list[tuple[str, dict]]:
    """到期的复习项：只练 active 的 concept/schema/pattern/lesson；按 P0→P1→P2 + 到期时间排序。"""
    now_dt = model.as_datetime(now)
    out: list[tuple[int, _dt.datetime, str, dict]] = []
    for cid, st in (learning.get("cards") or {}).items():
        if not isinstance(st, dict):
            continue
        card = cards_by_id.get(cid)
        if card is None or card.status != knowledge.STATUS_ACTIVE:
            continue
        if card.kind not in ("concept", "schema", "pattern", "lesson"):
            continue
        if not st.get("keys") or not st.get("cue"):
            continue
        due = _parse_dt(st.get("due"))
        if due is None or due > now_dt:
            continue
        prio = 0 if card.kind == "lesson" else (2 if card.kind == "pattern" else 1)
        out.append((prio, due, cid, st))
    out.sort(key=lambda x: (x[0], x[1], x[2]))
    return [(cid, st) for _p, _d, cid, st in out[:max(0, int(max_items))]]


def _trace_keys(gist: str) -> list[str]:
    """从 gist 取 2 个非停用关键词（拉丁词 / 数字优先，其余取末尾 bigram）。"""
    g = clean_memory_text(str(gist or ""))
    latin = [w for w in re.findall(r"[a-z0-9_]{2,}", g.lower())]
    toks = [t for t in tokenize(g) if t not in inject._STOP_KEYWORDS]
    picked: list[str] = []
    for k in latin + list(reversed(toks[-3:])):
        k = str(k).lower()
        if len(k) >= 2 and k not in picked:
            picked.append(k)
        if len(picked) >= 2:
            break
    return picked


def select_remind(entries, cards, learning: dict, now, *, limit: int = REMIND_MAX) -> list[dict]:
    """沉睡证据的线索唤醒候选（方案 §8.7）：被 active 知识卡引用，或 promise / correction 高价值痕迹。"""
    now_dt = model.as_datetime(now)
    ev_cards: dict[str, list] = {}
    for c in cards or []:
        if c.status != knowledge.STATUS_ACTIVE:
            continue
        for ev in c.evidence:
            ev_cards.setdefault(ev, []).append(c)
    out: list[dict] = []
    for e in entries or []:
        if model.memory_state(e, now_dt) != model.DORMANT:
            continue
        refs = ev_cards.get(e.id) or []
        if not refs and e.kind not in ("promise", "correction"):
            continue
        keys = _trace_keys(e.gist or e.text)
        if not keys:
            continue
        if refs:
            ref = refs[0]
            cue = f"关于『{ref.gist or ref.text[:12]}』，你还记得当时具体发生了什么吗？"
        else:
            cue = "关于之前那件约定或纠正，你还记得当时具体发生了什么吗？"
        out.append({"entry": e, "card": refs[0] if refs else None, "cue": cue, "keys": keys})
        if len(out) >= max(0, int(limit)):
            break
    return out


# ===========================================================================
# 二、提示词与判分（附录 B.2 / B.3）
# ===========================================================================

_RECALL_SYSTEM = """你在帮一个角色做回忆练习。下面每条只给一个线索，不给原文。
请只根据线索尽力简短回答；想不起来就写“不知道”；不要编造，不要解释。
只输出 JSON：{"answers":[{"i":1,"a":"……"}]}。"""


def build_recall_messages(items) -> list[dict]:
    """闭卷练习提示词：只给线索（不含原文、不含 keys）。"""
    lines = []
    for it in items or ():
        tags = "、".join(str(t) for t in (it.get("tags") or []))
        tail = f"类型：{it.get('type', '')}" + (f"；主题：{tags}" if tags else "")
        if it.get("kind") == "trace":
            tail = "关于之前的一件经历"
        lines.append(f"{it['i']}. 线索：{it.get('cue', '')}（{tail}）")
    return [
        {"role": "system", "content": _RECALL_SYSTEM},
        {"role": "user", "content": "\n".join(lines)},
    ]


def parse_recall_answers(raw: str) -> dict[int, str] | None:
    """解析 ``{"answers":[{"i":1,"a":"…"}]}`` → ``{1: "…"}``；解析不了返回 ``None``。"""
    s = str(raw or "").strip()
    if not s:
        return None
    s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
    s = re.sub(r"\s*```$", "", s).strip()
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(s[start:end + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    answers = data.get("answers")
    if not isinstance(answers, list):
        return None
    out: dict[int, str] = {}
    for item in answers:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("i"))
        except (TypeError, ValueError):
            continue
        out[idx] = str(item.get("a") or "")
    return out


def normalize_answer(text: str) -> str:
    """判分前的规范化：NFKC（全角转半角）、转小写、去空白与标点。"""
    t = unicodedata.normalize("NFKC", str(text or "")).lower()
    return re.sub(r"[\s\W_]+", "", t, flags=re.UNICODE)


def grade_answer(answer: str, keys, any_of=(), *, kind: str = "card") -> dict:
    """客观、保守、可复现的判分（方案 §8.5）：全部 key 都是答案子串才算成功；「不知道」不算。"""
    a = normalize_answer(answer)
    keys = [str(k) for k in (keys or ())]
    keys_n = [normalize_answer(k) for k in keys]
    keys_n = [k for k in keys_n if k]
    if not a or len(a) < 2 or a in _UNKNOWN_ANSWERS:
        return {"ok": False, "hits": [], "miss": keys, "reason": "unknown"}
    if not keys_n:
        return {"ok": False, "hits": [], "miss": [], "reason": "no_keys"}
    if kind == "trace":
        hits = [k for k, kn in zip(keys, keys_n) if kn in a]
        miss = [k for k, kn in zip(keys, keys_n) if kn not in a]
        ok = len(hits) >= REMIND_MIN_OVERLAP
        return {"ok": ok, "hits": hits, "miss": miss,
                "reason": "remind_hit" if ok else "remind_miss"}
    hits: list[str] = []
    miss: list[str] = []
    for k, kn in zip(keys, keys_n):
        if kn in a:
            hits.append(k)
        else:
            miss.append(k)
    ok = not miss
    reason = "all_keys" if ok else "miss_key"
    if ok:
        for group in any_of or ():
            alts = [normalize_answer(x) for x in (group or ()) if normalize_answer(x)]
            if alts and not any(alt in a for alt in alts):
                ok = False
                reason = "any_of_miss"
                miss.append("/".join(str(x) for x in group))
                break
    return {"ok": ok, "hits": hits, "miss": miss, "reason": reason}


def grade_answers(items, answers_by_i: dict) -> list[dict]:
    """按题判分；缺答按「不知道」处理（失败）。返回与 ``items`` 等长的结果列表。"""
    out = []
    for it in items or ():
        ans = str((answers_by_i or {}).get(it.get("i"), "") or "")
        out.append(grade_answer(ans, it.get("keys") or (), it.get("any_of") or (),
                                kind=str(it.get("kind") or "card")))
    return out


def mark_used(learning: dict, cards, injected_card_ids, reply_text: str, today: str) -> list[str]:
    """回复后结算（方案 §9.3）：回复里提到卡片的 keys / 标签 ⇒ 记 ``last_used``（不加 cf）。"""
    text = normalize_answer(reply_text)
    if not text or not injected_card_ids:
        return []
    card_map = {c.id: c for c in cards or []}
    states = learning.setdefault("cards", {})
    changed: list[str] = []
    for cid in injected_card_ids:
        card = card_map.get(cid)
        if card is None:
            continue
        st = states.get(cid)
        if not isinstance(st, dict):
            # 没排过复习题的知识卡（无 cue/keys）也记 last_used：建一份最小状态
            st = {"cue": "", "keys": [], "any_of": [], "due": "", "iv": RECALL_IV_FIRST,
                  "ok": 0, "bad": 0, "ok_streak": 0, "fail_streak": 0, "last": "",
                  "last_used": "", "confirmed": 0, "needs_review": False}
            states[cid] = st
        keys = list(st.get("keys") or []) + list(getattr(card, "tags", None) or [])
        if any(normalize_answer(k) and normalize_answer(k) in text for k in keys):
            if st.get("last_used") != today:
                st["last_used"] = today
                changed.append(cid)
    return changed


# ===========================================================================
# 三、运行期入口
# ===========================================================================

def _state_default(st: dict | None) -> dict:
    st = dict(st or {})
    st.setdefault("cue", "")
    st.setdefault("keys", [])
    st.setdefault("any_of", [])
    st.setdefault("due", "")
    try:
        st["iv"] = float(st.get("iv") or RECALL_IV_FIRST)
    except (TypeError, ValueError):
        st["iv"] = RECALL_IV_FIRST
    for k in ("ok", "bad", "ok_streak", "confirmed"):
        try:
            st[k] = max(0, int(st.get(k) or 0))
        except (TypeError, ValueError):
            st[k] = 0
    st.setdefault("fail_streak", 0)
    st.setdefault("last", "")
    st.setdefault("last_used", "")
    st.setdefault("needs_review", False)
    return st


def run_recall_once(role_key: str, role_name: str, *, complete, now=None, dry_run: bool = False,
                    calls_left: int = 1, still_current=None, enabled=None) -> dict:
    """跑一轮提取练习（+ 线索唤醒）。任何异常都只记日志、返回字典。"""
    try:
        if enabled is not None and not enabled():
            return {"called": False, "reason": "disabled"}
        if int(calls_left or 0) <= 0:
            return {"called": False, "reason": "cycle_budget"}
        now_dt = model.as_datetime(now)
        today = model.today_str(now_dt)
        if not store.ensure_ready(role_key):
            return {"called": False, "reason": "unwritable"}
        snapshot.recover_pending(role_key)
        learning = store.load_learning(role_key)
        _day_rollover(learning, now_dt)
        if _calls_today(learning, now_dt) >= MAX_CALLS_PER_DAY:
            return {"called": False, "reason": "daily_budget"}
        entries = store.load_entries(role_key, today=today)
        cards = store.load_cards(role_key, today=today)
        cards_by_id = {c.id: c for c in cards}
        due = select_due(learning, cards_by_id, now_dt)
        if not due:
            return {"called": False, "reason": "none_due"}
        reminds = select_remind(entries, cards, learning, now_dt)
        items: list[dict] = []
        for idx, (cid, st) in enumerate(due, 1):
            card = cards_by_id[cid]
            items.append({
                "i": idx, "kind": "card", "card_id": cid, "cue": st.get("cue", ""),
                "type": card.kind, "tags": list(card.tags or []),
                "keys": list(st.get("keys") or []), "any_of": list(st.get("any_of") or []),
            })
        for r in reminds:
            items.append({
                "i": len(items) + 1, "kind": "trace", "entry_id": r["entry"].id,
                "cue": r["cue"], "type": r["entry"].kind, "tags": [],
                "keys": r["keys"], "any_of": [],
            })
        if dry_run:
            return {"called": False, "dry_run": True, "due": len(due),
                    "remind": len(reminds), "items": [it["i"] for it in items]}
        if still_current is not None and not still_current():
            return {"called": False, "reason": "stale"}
        try:
            raw = complete(build_recall_messages(items))
        except Exception:  # noqa: BLE001
            LOG.warning("复习调用失败（下轮再试）：role=%s", role_key, exc_info=True)
            return {"called": True, "ok": False, "reason": "call_failed"}
        if still_current is not None and not still_current():
            LOG.info("复习返回时角色 / API 已切换 ⇒ 丢弃在途结果（role=%s）", role_key)
            return {"called": False, "reason": "stale"}
        if enabled is not None and not enabled():
            return {"called": False, "reason": "disabled"}
        answers = parse_recall_answers(raw)
        if answers is None:
            LOG.warning("复习结果不可解析，丢弃：%r", str(raw)[:120])
            return {"called": True, "ok": False, "reason": "parse_failed"}
        graded = grade_answers(items, answers)
        ok_n = fail_n = woken = 0
        with store.locked(role_key):
            if enabled is not None and not enabled():
                return {"called": False, "reason": "disabled"}
            if still_current is not None and not still_current():
                return {"called": False, "reason": "stale"}
            learning = store.load_learning(role_key)
            _day_rollover(learning, now_dt)
            cards = store.load_cards(role_key, today=today)
            entries = store.load_entries(role_key, today=today)
            cards_by_id = {c.id: c for c in cards}
            entries_by_id = {e.id: e for e in entries}
            states = learning.setdefault("cards", {})
            for it, g in zip(items, graded):
                if it["kind"] == "card":
                    cid = it["card_id"]
                    card = cards_by_id.get(cid)
                    if card is None:
                        continue
                    st = _state_default(states.get(cid))
                    if g["ok"]:
                        ok_n += 1
                        st["ok"] = st["ok"] + 1
                        st["ok_streak"] = st["ok_streak"] + 1
                        st["fail_streak"] = 0
                        st["last"] = today
                        st["iv"] = next_interval(True, st.get("iv", RECALL_IV_FIRST), st["ok_streak"])
                        st["due"] = _iso(now_dt + _dt.timedelta(days=st["iv"]))
                        st["needs_review"] = False
                        card.reviewed = today
                        cap = float(knowledge.MAX_CF.get(card.kind, 0.85))
                        card.cf = round(min(cap, float(card.cf or 0.0) + 0.01), 2)
                    else:
                        fail_n += 1
                        st["bad"] = st["bad"] + 1
                        st["ok_streak"] = 0
                        st["fail_streak"] = int(st.get("fail_streak") or 0) + 1
                        st["last"] = today
                        st["iv"] = next_interval(False, st.get("iv", RECALL_IV_FIRST), 0)
                        delay_h = max(float(RECALL_FIRST_DELAY_H), st["iv"] * 24.0)
                        st["due"] = _iso(now_dt + _dt.timedelta(hours=delay_h))
                        if st["fail_streak"] >= 2:
                            st["needs_review"] = True
                    states[cid] = st
                else:  # trace：线索唤醒
                    if g["ok"]:
                        e = entries_by_id.get(it["entry_id"])
                        if e is not None and model.memory_state(e, now_dt) == model.DORMANT:
                            model.wake_dormant(e, now_dt)
                            woken += 1
            stats = learning.setdefault("stats", {})
            stats["recall_ok"] = int(stats.get("recall_ok") or 0) + ok_n
            stats["recall_fail"] = int(stats.get("recall_fail") or 0) + fail_n
            stats["llm_calls_today"] = _calls_today(learning, now_dt) + 1
            learning["generation"] = int(learning.get("generation") or 0) + 1
            writes = {
                "memory.md": store.render_entries(entries),
                "knowledge.md": knowledge.render_cards(cards),
                "learning.json": learning,
            }
            if not snapshot.commit_files(role_key, writes, now=now_dt):
                return {"called": True, "ok": False, "reason": "tx_failed"}
        LOG.info("复习完成 role=%s：到期=%d 通过=%d 失败=%d 唤醒=%d",
                 role_key, len(due), ok_n, fail_n, woken)
        return {"called": True, "ok": True, "due": len(due), "ok": ok_n, "fail": fail_n,
                "woken": woken, "calls": 1}
    except Exception:  # noqa: BLE001
        LOG.warning("复习过程异常（已忽略，不影响对话）", exc_info=True)
        return {"called": False, "reason": "error"}


__all__ = [
    "MAX_CALLS_PER_DAY", "RECALL_FAIL_FACTOR", "RECALL_FAIL_MIN", "RECALL_FIRST_DELAY_H",
    "RECALL_GRADUATE_IV", "RECALL_GRADUATE_OK", "RECALL_IV_FACTOR", "RECALL_IV_FIRST",
    "RECALL_IV_MAX", "RECALL_MAX_ITEMS", "REMIND_MAX", "REMIND_MIN_OVERLAP",
    "build_recall_messages", "grade_answer", "grade_answers", "mark_used",
    "next_interval", "normalize_answer", "parse_recall_answers", "run_recall_once",
    "select_due", "select_remind",
]
