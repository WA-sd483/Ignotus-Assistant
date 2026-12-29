# -*- coding: utf-8 -*-
"""记住网址（2026-12-19 五改）：老师让记住的网页 → 本地的 `称呼 → 网址` 小账本。

背景（用户报）：老师说「记住这个网页，以后我说打开QIQI直播间就直接打开」——
她嘴上说记住了，但**网址根本没存下来**；之后说「打开QIQI直播间」只落进搜索兜底，不会打开那个网址。

这里存的是**确定性的数据**（不靠模型逐轮复述）：
  - 位置：``memory_root()/remembered_urls.json``（`IGNOTUS_MEMORY_DIR` 测试隔离同样生效；
    用户改过记忆位置也会跟着走）。
  - 写入：模型看过截图 / 收到链接后输出 ``【记住网址】称呼 | https://…``（见 ``hands/protocol.py``）；
    main 的 ``_hands_save_url_request`` 校验 http/https 后调 ``remember()``。
  - 读取：``tools._resolve_open`` / ``_resolve_web`` 在本地文件之后、书签之前问本模块 ——
    唯一命中就返回 ``{"type":"open_url",...}`` ⇒ 照旧走「打开类」动作的权限检查与
    `_run_pending_action`（真用浏览器打开）。多个同名候选返回 ``type=ambiguous`` 让角色反问。

只接受 http/https（`web_guard.normalize_web_url`）；只认本文件，脏数据跳过不炸。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from difflib import SequenceMatcher

try:  # 可选：有 pypinyin 就能把 奇奇 / 琪琪 / QIQI 这几种说法按读音对齐
    from pypinyin import lazy_pinyin as _lazy_pinyin
except Exception:  # noqa: BLE001
    _lazy_pinyin = None

from .web_guard import normalize_web_url

FILE_NAME = "remembered_urls.json"
_MAX_NAME = 60
_LOCK = threading.RLock()


def store_path():
    """当前生效的账本路径（测试可改 `IGNOTUS_MEMORY_DIR` / 配置记忆根）。"""
    from .memory import store as _memory_store
    return _memory_store.memory_root() / FILE_NAME


def _key(s) -> str:
    """匹配用的 key：小写、去空白 / 标点。"""
    t = str(s or "").strip().lower()
    return re.sub(r"[\s\u3000，。！？、,.!?;；:：\"'“”‘’「」『』《》()（）]+", "", t)


_LIVE_ROOM_WORDS = ("直播间", "直播室")


def _core_key(s) -> str:
    """等值比较用的归一化 key：去「的」，并把「直播间 / 直播室」统一成「直播」。

    ★2026-12-29（v0.13.3）：「我想看 QIQI的直播」的查询 key 是 `qiqizhibo`，账本名是
    `qiqizhibojian` ⇒ 旧逻辑等值不等、包含不中、读音相似度 0.83 < 0.88 ⇒ 落空掉到 AI。
    统一成 `qiqizhibo` 后同键等值命中（95 分）。只改「等值比较」的键，不改账本显示名，
    也不放宽读音近似（`_fuzzy_score` 仍用原 key，避免仅辅音骨架相同的名字被误认）。
    """
    k = _key(s).replace("的", "")
    for word in _LIVE_ROOM_WORDS:
        k = k.replace(word, "直播")
    return k


# 「那个网址 / 这个网页」这类不带名字的说法
_GENERIC_KEYS = {
    "那个网址", "这个网址", "那个网页", "这个网页", "那个网站", "这个网站",
    "那个链接", "这个链接", "网址", "网页", "网站", "链接", "那个直播间", "这个直播间",
    "我让你记住的网址", "刚才那个网址", "刚刚那个网址", "我发给你的网址",
    "刚才那个", "刚刚那个", "刚才", "刚刚", "那个", "这个", "上次那个", "之前那个",
    "记忆里的", "记住的", "我让你记的", "我让你记住的", "让你记住的", "让你记的",
    "网页的网址", "直播间的网址", "那个直播间的网址",
}
_GENERIC_WORDS = ("那个", "这个", "刚才", "刚刚", "之前", "上次", "记住", "记下",
                  "记忆", "我让你记", "让你记")
_GENERIC_NOUNS = ("网址", "网页", "网站", "链接", "页面", "直播间", "直播", "地址")


def _is_generic(q: str) -> bool:
    """「那个网址 / 我让你记住的直播间」这种**不点名**的说法 → 所有记录都算候选。"""
    if not q:
        return False
    if q in _GENERIC_KEYS:
        return True
    return (any(w in q for w in _GENERIC_WORDS)
            and any(n in q for n in _GENERIC_NOUNS))


def _phonetic(s) -> str:
    """读音键：拉丁字母小写；汉字转拼音（无 pypinyin 时保留原字）。"""
    out = []
    for ch in str(s or ""):
        if ch.isascii():
            if ch.isalnum():
                out.append(ch.lower())
        elif "\u4e00" <= ch <= "\u9fff" and _lazy_pinyin is not None:
            try:
                out.append("".join(_lazy_pinyin(ch)))
            except Exception:  # noqa: BLE001
                out.append(ch)
        else:
            out.append(ch)
    return "".join(out)


def _skeleton(s) -> str:
    """辅音骨架（q/k/c → k，去元音）：QIQI / QIQY / QIQUI / KIKI / 奇奇 / 琪琪 → 同一个骨架。

    ★2026-12-19 七改：ASR 会把 QIQI 听成 QIQY / QIQUI / KIKI / 奇奇…，只按字面永远对不上。
    """
    p = _phonetic(s)
    p = p.replace("q", "k").replace("c", "k")
    return "".join(ch for ch in p if ch.isalpha() and ch not in "aeiouy")


def _fuzzy_score(q2: str, n2: str) -> int:
    """字面对不上时的读音相近分（0 = 不放）。只收「几乎同音」的，不把别的直播间乱认成这条。"""
    if not q2 or not n2:
        return 0
    skq, skn = _skeleton(q2), _skeleton(n2)
    if len(skq) >= 2 and skq == skn:
        return 82
    pq, pn = _phonetic(q2), _phonetic(n2)
    if pq and pn:
        r = SequenceMatcher(None, pq, pn).ratio()
        if r >= 0.88:
            return 70
    return 0


def _load() -> list:
    p = store_path()
    try:
        if not p.exists():
            return []
        data = json.loads(p.read_text(encoding="utf-8") or "{}")
    except Exception:  # noqa: BLE001
        return []
    items = data.get("urls") if isinstance(data, dict) else None
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip()
        url = normalize_web_url(str(it.get("url") or ""))
        if not name or not url:
            continue
        out.append({"name": name[:_MAX_NAME], "url": url,
                    "source": str(it.get("source") or ""),
                    "saved_at": str(it.get("saved_at") or "")})
    return out


def _save(entries: list) -> None:
    p = store_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {"version": 1, "urls": list(entries or [])}
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def list_all() -> list:
    with _LOCK:
        return _load()


def remember(name: str, url: str, *, source: str = "chat") -> dict:
    """记下 `称呼 → 网址`（同名覆盖；返回写入的条目）。网址不合法抛 ValueError。"""
    safe = normalize_web_url(str(url or ""))
    if safe is None:
        raise ValueError("网址必须是 http:// 或 https:// 开头")
    nm = str(name or "").strip() or safe
    nm = nm[:_MAX_NAME]
    with _LOCK:
        entries = _load()
        entries = [e for e in entries if _key(e.get("name")) != _key(nm)]
        entry = {"name": nm, "url": safe, "source": str(source or ""),
                 "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")}
        entries.append(entry)
        _save(entries)
        return dict(entry)


def forget(name: str) -> bool:
    """删掉某一条（按名字 key 精确）。返回是否删了。"""
    with _LOCK:
        entries = _load()
        keep = [e for e in entries if _key(e.get("name")) != _key(name)]
        if len(keep) == len(entries):
            return False
        _save(keep)
        return True


def candidates(query: str) -> list:
    """`打开 <query>` 时候选（按得分只保留最高分的一档；空 = 没有）。"""
    entries = list_all()
    q = _key(query)
    if not entries or not q:
        return []
    generic = _is_generic(q)
    q2 = _core_key(query)
    qz = q.replace("的", "")
    scored = []
    for e in entries:
        nk = _key(e.get("name"))
        if not nk:
            continue
        n2 = _core_key(e.get("name"))
        if q == nk:
            s = 100
        elif q2 == n2:
            # ★「直播间 / 直播室」与「直播」同键等值（95 分）—— 只放宽等值比较，
            #   读音近似（_fuzzy_score）仍用原来的 key，避免「KK直播」「QYQY直播」这类
            #   仅辅音骨架相同的名字被乱认成 QIQI 直播间。
            s = 95
        elif generic:
            s = 60
        elif nk in q or q in nk:
            s = 55
        else:
            s = _fuzzy_score(qz, nk.replace("的", ""))   # ★七改：ASR 音近写法（QIQY / QIQUI / KIKI / 奇奇…）
            if not s:
                continue
        scored.append((s, e))
    if not scored:
        return []
    top = max(s for s, _ in scored)
    return [e for s, e in scored if s == top]


def action_for(query: str):
    """给 tools 用：唯一命中 → open_url 动作；多个 → ambiguous 动作；没有 → None。"""
    cand = candidates(query)
    if not cand:
        return None
    if len(cand) == 1:
        e = cand[0]
        return {"type": "open_url", "label": e["name"], "target": e["url"]}
    return {
        "type": "ambiguous", "kind": "url_memory", "query": str(query),
        "candidates": [
            {"id": "url:" + str(e["url"]).casefold(), "label": e["name"],
             "target": e["url"], "score": 1.0}
            for e in cand[:5]
        ],
    }


__all__ = ["FILE_NAME", "action_for", "candidates", "forget", "list_all", "remember",
           "store_path"]
