"""关系图 ``links.json``：节点属性 + 有类型边、本地相似度连边、图扩散加成、修剪、对账。

2026-12-19 按《记忆整理与学习方案》§5.3 / §9.1 落地。纯标准库。

结构::

    {
      "version": 1,
      "generation": 42,
      "nodes": {"haf5d9fa": {"src": "u", "tags": ["问答游戏"]}},
      "edges": [{"a": "k3f9a2c1", "b": "haf5d9fa", "rel": "derived_from", "w": 0.95, "by": "program"}]
    }

- 边权重 ``w ∈ (0, 1]``；同一对节点同一种关系只留一条（取最大权重并更新 ``by``）。
- 关系词表固定：``derived_from / superseded_by / contradicts / contrasts_with /
  same_topic / part_of / causes / before / answers``。
- 扩散只走 ``same_topic / part_of / causes / contrasts_with / derived_from``，
  **不走 ``superseded_by``**（被取代的旧内容不该再把分传回来）。
"""
from __future__ import annotations

import json

from ..config_io import atomic_write_json
from ..logging_setup import get_logger

LOG = get_logger("memory.graph")

GRAPH_VERSION = 1

EDGE_RELS = (
    "derived_from", "superseded_by", "contradicts", "contrasts_with",
    "same_topic", "part_of", "causes", "before", "answers",
)
LLM_RELS = ("same_topic", "part_of", "causes", "before", "contrasts_with", "contradicts")
SYMMETRIC_RELS = frozenset({"same_topic", "contradicts", "contrasts_with"})
SPREAD_RELS = frozenset({"same_topic", "part_of", "causes", "contrasts_with", "derived_from"})

JACCARD_MIN = 0.30          # 本地 same_topic 连边门槛
BOOST_HOP1 = 0.35           # 1 跳加成上限
BOOST_HOP2 = 0.12           # 2 跳加成上限
PRUNE_MIN_W = 0.15          # 整理时修剪的 LLM 边权重下限
MAX_EDGE_FACTOR = 5         # 每角色边数上限 ≈ 5 × 活跃节点数


def empty_graph() -> dict:
    return {"version": GRAPH_VERSION, "generation": 0, "nodes": {}, "edges": []}


def load_graph(role_key: str) -> dict:
    """读某角色的关系图；缺失 / 损坏回空图（不影响主流程）。"""
    from . import store
    path = store.links_path(role_key)
    try:
        if not path.exists():
            return empty_graph()
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        LOG.warning("读取关系图失败：%s（按空图处理）", path, exc_info=True)
        return empty_graph()
    if not isinstance(data, dict):
        return empty_graph()
    g = empty_graph()
    g["generation"] = _as_int(data.get("generation"), 0)
    nodes = data.get("nodes")
    if isinstance(nodes, dict):
        for nid, attrs in nodes.items():
            if isinstance(attrs, dict):
                g["nodes"][str(nid)] = {
                    "src": str(attrs.get("src") or "x"),
                    "tags": [str(t) for t in (attrs.get("tags") or []) if t],
                }
    for e in data.get("edges") or ():
        if not isinstance(e, dict):
            continue
        a, b, rel = str(e.get("a") or ""), str(e.get("b") or ""), str(e.get("rel") or "")
        if not a or not b or a == b or rel not in EDGE_RELS:
            continue
        try:
            w = float(e.get("w", 0.5))
        except (TypeError, ValueError):
            continue
        if w <= 0:
            continue
        g["edges"].append({"a": a, "b": b, "rel": rel,
                           "w": round(min(1.0, w), 3), "by": str(e.get("by") or "llm")})
    return g


def save_graph(role_key: str, graph: dict) -> None:
    from . import store
    atomic_write_json(store.links_path(role_key), graph)


def _as_int(v, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def sync_node(graph: dict, node_id: str, *, src: str | None = None, tags=None) -> None:
    """登记 / 更新节点属性（节点存在后边才有意义）。"""
    nid = str(node_id or "")
    if not nid:
        return
    node = graph["nodes"].get(nid)
    if node is None:
        node = {"src": "x", "tags": []}
        graph["nodes"][nid] = node
    if src:
        node["src"] = str(src)
    if tags is not None:
        clean = [str(t) for t in tags if str(t).strip()]
        if clean:
            node["tags"] = clean[:6]
    elif "tags" not in node:
        node["tags"] = []


def _same_pair(e: dict, a: str, b: str, rel: str) -> bool:
    if e.get("rel") != rel:
        return False
    ea, eb = str(e.get("a")), str(e.get("b"))
    if rel in SYMMETRIC_RELS:
        return {ea, eb} == {a, b}
    return ea == a and eb == b


def add_edge(graph: dict, a: str, b: str, rel: str, w: float, by: str = "llm") -> bool:
    """加一条边；同一对节点同一种关系只留一条（取最大权重并更新 ``by``）。"""
    a, b, rel = str(a or ""), str(b or ""), str(rel or "")
    if not a or not b or a == b or rel not in EDGE_RELS:
        return False
    try:
        w = float(w)
    except (TypeError, ValueError):
        return False
    if w <= 0:
        return False
    w = round(min(1.0, w), 3)
    for e in graph["edges"]:
        if _same_pair(e, a, b, rel):
            if w > float(e.get("w") or 0.0):
                e["w"] = w
                e["by"] = str(by or e.get("by") or "llm")
                return True
            return False
    graph["edges"].append({"a": a, "b": b, "rel": rel, "w": w, "by": str(by or "llm")})
    return True


def edge_between(graph: dict, a: str, b: str, rel: str) -> bool:
    return any(_same_pair(e, str(a), str(b), str(rel)) for e in graph.get("edges") or ())


def _adjacency(graph: dict, allowed_rels) -> dict[str, list[tuple[str, str, float]]]:
    adj: dict[str, list[tuple[str, str, float]]] = {}
    for e in graph.get("edges") or ():
        rel = str(e.get("rel") or "")
        if allowed_rels is not None and rel not in allowed_rels:
            continue
        a, b = str(e.get("a")), str(e.get("b"))
        try:
            w = float(e.get("w") or 0.0)
        except (TypeError, ValueError):
            continue
        if w <= 0:
            continue
        adj.setdefault(a, []).append((b, rel, w))
        adj.setdefault(b, []).append((a, rel, w))
    return adj


def neighbors(graph: dict, node_id: str, *, rels=None) -> list[tuple[str, str, float]]:
    """某节点的邻居 ``[(other, rel, w), …]``（``rels`` 为 None 表示全部关系）。"""
    allowed = None if rels is None else set(rels)
    return list(_adjacency(graph, allowed).get(str(node_id), ()))


def bigram_jaccard(a_text: str, b_text: str) -> float:
    """两条文本的 bigram Jaccard（与 ``curate.is_duplicate`` 同一种切分，去掉泛词「老师」）。"""
    from .inject import tokenize
    ga = {t for t in tokenize(str(a_text or "")) if t != "老师"}
    gb = {t for t in tokenize(str(b_text or "")) if t != "老师"}
    union = ga | gb
    if not union:
        return 0.0
    return len(ga & gb) / len(union)


def build_local_edges(graph: dict, items, *, min_jaccard: float = JACCARD_MIN) -> int:
    """本地相似度连边：bigram Jaccard ≥ 0.30 的条目 / 卡片自动连 ``same_topic``。

    ``items`` 可以是 ``MemoryEntry`` / ``KnowledgeCard`` 列表（要有 ``id`` 与 ``text``）。
    权重 = Jaccard（封顶 0.9，``by="local"``）。返回新增 / 更新的边数。
    """
    pool = [it for it in (items or ()) if str(getattr(it, "id", "") or "") and str(getattr(it, "text", "") or "")]
    added = 0
    for i in range(len(pool)):
        a = pool[i]
        for j in range(i + 1, len(pool)):
            b = pool[j]
            if a.id == b.id:
                continue
            jac = bigram_jaccard(a.text, b.text)
            if jac >= min_jaccard:
                w = round(min(0.9, jac), 3)
                if add_edge(graph, a.id, b.id, "same_topic", w, by="local"):
                    added += 1
    return added


def spread_boost(graph: dict, seeds, *, max_hops: int = 2) -> dict[str, float]:
    """图扩散加成：1 跳 ``0.35 × w``、2 跳 ``0.12 × w1 × w2``（同类取最大，不叠加）。

    只走 :data:`SPREAD_RELS`（不含 ``superseded_by``）；种子节点本身不返还加成。
    """
    seed_list = [str(s) for s in (seeds or ()) if str(s)]
    if not seed_list or not isinstance(graph, dict):
        return {}
    seed_set = set(seed_list)
    adj = _adjacency(graph, SPREAD_RELS)
    out: dict[str, float] = {}
    frontier: dict[str, float] = {s: 1.0 for s in seed_list}
    for hop, factor in ((1, BOOST_HOP1), (2, BOOST_HOP2)):
        if hop > max_hops:
            break
        nxt: dict[str, float] = {}
        for node, path_w in frontier.items():
            for other, _rel, w in adj.get(node, ()):
                if other in seed_set:
                    continue
                cand = path_w * w
                if cand > nxt.get(other, 0.0):
                    nxt[other] = cand
        for other, path_w in nxt.items():
            boost = round(factor * path_w, 4)
            if boost > out.get(other, 0.0):
                out[other] = boost
        frontier = nxt
    return out


def prune_edges(graph: dict, *, min_w: float = PRUNE_MIN_W,
                max_factor: int = MAX_EDGE_FACTOR) -> int:
    """整理时修剪：删掉 ``w < min_w`` 的 LLM 边，并把总边数压到 ``max_factor × 节点数`` 以内。

    只删边、不删节点与记忆。返回删除的边数。
    """
    edges = list(graph.get("edges") or ())
    keep = [e for e in edges
            if not (str(e.get("by")) == "llm" and float(e.get("w") or 0.0) < min_w)]
    n_nodes = max(1, len(graph.get("nodes") or {}))
    cap = int(max_factor) * n_nodes
    if len(keep) > cap:
        keep.sort(key=lambda e: (-float(e.get("w") or 0.0), str(e.get("a")), str(e.get("b"))))
        keep = keep[:cap]
    removed = len(edges) - len(keep)
    graph["edges"] = keep
    return removed


def resolve_chain(mapping: dict, node_id: str) -> str:
    """沿 ``superseded`` / ``merged_into`` 映射找到当前节点 id（带环保护）。"""
    cur = str(node_id or "")
    seen: set[str] = set()
    for _ in range(10):
        if not cur or cur in seen:
            break
        seen.add(cur)
        nxt = mapping.get(cur)
        if not nxt or str(nxt) == cur:
            break
        cur = str(nxt)
    return cur


__all__ = [
    "BOOST_HOP1", "BOOST_HOP2", "EDGE_RELS", "GRAPH_VERSION", "JACCARD_MIN", "LLM_RELS",
    "MAX_EDGE_FACTOR", "PRUNE_MIN_W", "SPREAD_RELS", "SYMMETRIC_RELS",
    "add_edge", "bigram_jaccard", "build_local_edges", "edge_between", "empty_graph",
    "load_graph", "neighbors", "prune_edges", "resolve_chain", "save_graph",
    "spread_boost", "sync_node",
]
