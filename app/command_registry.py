"""声明式语音指令注册表 + 通用匹配器（纯逻辑，不 import Qt / tools）。

★设计口径（2026-10-18，`rev76`）：
  - **指令是数据**：意图、动词、否定词、语气词、别名都在 `app/data/commands.json`；
    用户还能用仓库根的 `command_aliases.json` 覆盖别名。新增软件/说法不需要改 Python。
  - **同一实体多称呼也是数据**：`entity_aliases` 按标准名聚合别名，软件 / 收藏夹 / 本地文件 /
    ASR 热词共用同一份；别名组只做精确匹配，不拿子串猜实体。
  - **实体是动态的**：软件名来自 `tools.APP_MAP + permissions.custom_apps`，目录来自
    `tools.DIR_MAP`；调用方把实体表传进来，本模块不反向 import tools（避免循环依赖）。
  - **匹配是结构化的**：动词 + 槽位 + 实体链接；实体链接先精确/别名，再字符与拼音相似度。
    这不是整句白名单 —— 新 App/新说法只进数据表。
  - **高危指令不模糊**：关机/重启/注销/锁屏只认精确词与别名；模糊匹配只用于打开软件/目录。
"""
from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

SPEC_PATH = Path(__file__).resolve().parent / "data" / "commands.json"
USER_ALIASES_PATH = Path(__file__).resolve().parent.parent / "command_aliases.json"

_PUNCT_RE = re.compile(r"[\s\W_]+", re.UNICODE)

# 打开/查看类实体匹配阈值：短软件名更严格，避免「打开微信」误开成别的 2 字 App。
APP_THRESHOLD = 0.86
APP_SHORT_THRESHOLD = 0.92
DIR_THRESHOLD = 0.88
ENTITY_MARGIN = 0.08
UNCERTAIN_FLOOR = 0.62
AMBIGUOUS_CANDIDATE_LIMIT = 5


def app_id(target) -> str:
    """应用条目的稳定 ID：由真实启动目标派生，不随显示名 / 别名变化。"""
    value = str(target or "").strip().replace("\\", "/").casefold()
    return "app:" + value


@dataclass(frozen=True)
class ControlMatch:
    intent: str
    score: float
    text: str


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _merge_entity_alias_groups(base, override) -> dict:
    """`entity_aliases` 专用并集合并：用户新增别名不能覆盖内置别名。"""
    out: dict[str, list[str]] = {}
    for source in (base or {}, override or {}):
        if not isinstance(source, dict):
            continue
        for canonical, values in source.items():
            canonical = str(canonical or "").strip()
            if not canonical:
                continue
            bucket = out.setdefault(canonical, [])
            seen = {item.casefold() for item in bucket}
            if isinstance(values, (list, tuple)):
                items = values
            elif values is None:
                items = ()
            else:
                items = (values,)
            for value in items:
                text = str(value or "").strip()
                key = text.casefold()
                if text and key not in seen:
                    seen.add(key)
                    bucket.append(text)
    return out


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in (override or {}).items():
        if key == "entity_aliases":
            merged = _merge_entity_alias_groups(out.get(key), value)
            if merged:
                out[key] = merged
            elif value is not None:
                out[key] = value
        elif isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


@lru_cache(maxsize=1)
def load_spec() -> dict:
    spec = _read_json(SPEC_PATH)
    if not isinstance(spec, dict) or not spec:
        raise RuntimeError(f"指令注册表缺失或损坏：{SPEC_PATH}")
    user = _read_json(USER_ALIASES_PATH)
    if isinstance(user, dict):
        spec = _deep_merge(spec, user)
    return spec


def clear_cache() -> None:
    """测试 / 用户改完别名后调用（正常运行时读一次就够）。"""
    load_spec.cache_clear()
    _pinyin.cache_clear()
    _initials.cache_clear()


def normalize(text, wake_words=()) -> str:
    """无标点、无空白、小写，并去掉唤醒词。"""
    value = _PUNCT_RE.sub("", str(text or "").strip().lower())
    for word in sorted((_norm_word(w) for w in (wake_words or ()) if w), key=len, reverse=True):
        if word:
            value = value.replace(word, "")
    return value


def _norm_word(text) -> str:
    return _PUNCT_RE.sub("", str(text or "").strip().lower())


def _unique_names(items) -> tuple[str, ...]:
    """按大小写去重并保留原始写法与顺序（空格 / 连字符可能对应真实文件名）。"""
    out: list[str] = []
    seen: set[str] = set()
    for item in items or ():
        text = str(item or "").strip()
        key = text.casefold()
        if text and key not in seen:
            seen.add(key)
            out.append(text)
    return tuple(out)


@lru_cache(maxsize=4096)
def _pinyin(text: str) -> str:
    try:
        from pypinyin import Style, lazy_pinyin
    except ImportError:          # 没装 pypinyin 时退化成字符匹配，不影响启动
        return ""
    # ★用 `default` 保留数字 / 字母（例如「绝区0」「SuperTool」）：`ignore` 会把它们丢掉，
    #   让「绝区0」和「绝区」的拼音完全相同，短名阈值就形同虚设。
    return "".join(lazy_pinyin(text, style=Style.NORMAL, errors="default"))


@lru_cache(maxsize=4096)
def _initials(text: str) -> str:
    try:
        from pypinyin import Style, lazy_pinyin
    except ImportError:
        return ""
    return "".join(p[0] for p in lazy_pinyin(text, style=Style.NORMAL, errors="default") if p)


def similarity(a: str, b: str) -> float:
    """0~1 的相似度：字符编辑比 + 无调拼音编辑比；ASCII 缩写再比一次声母。"""
    a, b = normalize(a), normalize(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    char = difflib.SequenceMatcher(None, a, b).ratio()
    pa, pb = _pinyin(a), _pinyin(b)
    py = difflib.SequenceMatcher(None, pa, pb).ratio() if pa and pb else 0.0
    score = max(char, py)
    if a.isascii() and not b.isascii():
        score = max(score, 0.97 if a == _initials(b) else 0.0)
    elif b.isascii() and not a.isascii():
        score = max(score, 0.97 if b == _initials(a) else 0.0)
    if a.startswith(b) or b.startswith(a):
        score = min(1.0, score + 0.03)
    return score


def control_phrases(intent: str) -> tuple[str, ...]:
    """某类本地控制（sleep / mute_on …）的完整说法（含用户别名）。"""
    cfg = (load_spec().get("controls") or {}).get(intent) or {}
    out = [str(x) for x in cfg.get("phrases", ()) if str(x).strip()]
    out.extend(str(x) for x in ((load_spec().get("aliases") or {}).get("controls") or {})
               .get(intent, ()) if str(x).strip())
    # 去重且保序
    seen, uniq = set(), []
    for item in out:
        key = normalize(item)
        if key and key not in seen:
            seen.add(key)
            uniq.append(item)
    return tuple(uniq)


def app_aliases() -> dict:
    """软件识别别名：旧 `aliases.apps` + 实体别名组的标准名。"""
    out = {
        str(name): list(extras or ())
        for name, extras in ((load_spec().get("aliases") or {}).get("apps") or {}).items()
        if str(name).strip()
    }
    for canonical, extras in entity_aliases().items():
        out[canonical] = list(_unique_names([*(out.get(canonical) or ()), *extras]))
    return out


def entity_aliases() -> dict[str, tuple[str, ...]]:
    """标准实体名 → 其他称呼。数据真值只在 `commands.json` / `command_aliases.json`。"""
    raw = load_spec().get("entity_aliases") or {}
    if not isinstance(raw, dict):
        return {}
    out: dict[str, tuple[str, ...]] = {}
    for canonical, extras in raw.items():
        canonical = str(canonical or "").strip()
        if not canonical:
            continue
        if not isinstance(extras, (list, tuple)):
            extras = (extras,) if extras is not None else ()
        out[canonical] = _unique_names(extras)
    return out


def entity_alias_variants(text) -> tuple[str, ...]:
    """用户输入恰好是某个标准名 / 别名时，返回该实体的全部称呼；否则返回空。"""
    key = normalize(text)
    if not key:
        return ()
    groups: list[tuple[str, ...]] = []
    for canonical, extras in entity_aliases().items():
        names = _unique_names((canonical, *extras))
        if any(normalize(name) == key for name in names):
            groups.append(names)
    if not groups:
        return ()
    return _unique_names(name for group in groups for name in group)


def search_file_markers() -> tuple[str, ...]:
    """显式文件搜索标记；命中后“搜索 XXX 文件”走本地 open_path，不进网页搜索。"""
    return tuple(str(x) for x in (load_spec().get("search_file_markers") or ()) if str(x).strip())


def _strip_prefixes(text: str, prefixes) -> str:
    out = normalize(text)
    ordered = sorted((normalize(p) for p in (prefixes or ()) if p), key=len, reverse=True)
    changed = True
    while changed and out:
        changed = False
        for p in ordered:
            if p and out.startswith(p) and len(out) >= len(p):
                out = out[len(p):]
                changed = True
                break
    return out


def _consume_words(text: str, words) -> str:
    """删掉整段文本里所有已知词（用于系统命令的「允许后缀 / 对象」白名单）。"""
    out = normalize(text)
    uniq = {normalize(w) for w in (words or ()) if normalize(w)}
    for word in sorted(uniq, key=len, reverse=True):
        out = out.replace(word, "")
    return out


def _control_candidates(intent: str) -> tuple[str, ...]:
    cfg = (load_spec().get("controls") or {}).get(intent) or {}
    out = list(control_phrases(intent))
    for pattern in cfg.get("patterns", ()) or ():
        stem = str(pattern.get("stem", "") or "")
        for particle in pattern.get("particles", ()) or ():
            if stem:
                value = stem + str(particle or "")
                if value not in out:
                    out.append(value)
    return tuple(out)


def _control_score(norm: str, intent: str) -> float:
    candidates = _control_candidates(intent)
    best = 0.0
    for cand in candidates:
        cn = normalize(cand)
        if not cn:
            continue
        if norm == cn:
            return 1.0
        best = max(best, similarity(norm, cn))
    return best


def _is_truncated_control(norm: str, intent: str) -> bool:
    """输入是某条完整说法的**严格前缀** ⇒ 多半是语音被截断，不能直接执行。

    ★「打开静音模」与「打开静音模式」的字符相似度有 0.953，光靠阈值会误开静音；
      但「打开静音」本身是注册表里的完整短语，不能一律按前缀拒绝。
      所以先认完整短语，再拒绝“比完整短语少了尾巴”的残片。
    """
    candidates = [normalize(c) for c in _control_candidates(intent) if normalize(c)]
    if norm in candidates:
        return False
    return any(cn.startswith(norm) for cn in candidates)


def _tokens_cover(text: str, tokens) -> bool:
    """`text` 能否正好由 `tokens` 里的词拼出来（用于宽松句式的前 / 后缀白名单）。"""
    if not text:
        return True
    if not tokens:
        return False
    n = len(text)
    dp = [False] * (n + 1)
    dp[0] = True
    for i in range(n):
        if not dp[i]:
            continue
        for tok in tokens:
            if text.startswith(tok, i):
                dp[i + len(tok)] = True
    return dp[n]


def _relaxed_control_match(norm: str, cfg: dict, spec: dict) -> bool:
    """控制项的**宽松句式**白名单（如休眠：「好了，你先休息吧」「那快去睡吧」）。

    ★2026-12-26（v0.12.2）：只在 `commands.json` 里该控制项声明了 `relax` 时才生效
    （目前仅 sleep）。结构 = `lead* + core + tail*`，三段都来自数据表白名单：
      · `cores`：核心词（休息 / 睡 / 睡觉 / 晚安 / 休眠）；
      · `lead`：前置口语（我 / 你 / 老师 / 好了 / 先 / 该 / 快去 / 现在可以 …）；
      · `tail`：后置语气 / 补语（一下 / 一会儿 / 了 / 吧 / 啦 / 个好觉 …）。
    整句必须恰好由这些词拼出来 ⇒「休息一下再打开抖音」「他休息了」「别休息了」都不会被猜成休眠。
    否定词（不想 / 不要 / 别 / 算了 …）出现即否决；疑问句已在 `match_control` 里先挡掉。
    """
    relax = cfg.get("relax") or {}
    if not isinstance(relax, dict):
        return False
    cores = [normalize(c) for c in (relax.get("cores") or ()) if normalize(c)]
    if not cores:
        return False
    negations = [normalize(w) for w in (spec.get("negations") or ()) if normalize(w)]
    if any(n and n in norm for n in negations):
        return False
    lead = tuple(sorted({normalize(w) for w in (relax.get("lead") or ()) if normalize(w)},
                        key=len, reverse=True))
    tail = tuple(sorted({normalize(w) for w in (relax.get("tail") or ()) if normalize(w)},
                        key=len, reverse=True))
    for core in cores:
        start = 0
        while True:
            idx = norm.find(core, start)
            if idx < 0:
                break
            if (_tokens_cover(norm[:idx], lead)
                    and _tokens_cover(norm[idx + len(core):], tail)):
                return True
            start = idx + 1
    return False


def match_control(text, wake_words=()) -> ControlMatch | None:
    """识别本地控制指令（休眠 / 静音 / 防遮挡）。返回得分最高的那个。"""
    spec = load_spec()
    norm = _strip_prefixes(normalize(text, wake_words),
                           (spec.get("control_prefixes") or ()))
    if not norm:
        return None
    # 疑问句不是指令：「关闭静音模式了吗」「你要休息吗」应交给 AI 正常回答。
    if _has_question(norm, spec.get("question_words")):
        return None
    best: ControlMatch | None = None
    best_priority = -1
    for intent, cfg in (spec.get("controls") or {}).items():
        if _is_truncated_control(norm, intent):
            continue
        score = _control_score(norm, intent)
        threshold = float(cfg.get("threshold", 0.92))
        if score < threshold and cfg.get("relax") and _relaxed_control_match(norm, cfg, spec):
            score = threshold
        priority = int(cfg.get("priority", 0) or 0)
        if score >= threshold and (
                best is None or score > best.score + 1e-9
                or (abs(score - best.score) <= 1e-9 and priority > best_priority)):
            best = ControlMatch(intent, score, norm)
            best_priority = priority
    return best


def uncertain_control(text, wake_words=(), resolved_action=None) -> ControlMatch | None:
    """「像某条控制指令、但没到阈值」—— 调用方应本地提示/忽略，**不要送 AI**。"""
    # 已解析出明确目标的动作优先。只有通用 search 仍是弱结果，需要继续做疑似判定。
    if resolved_action and str(resolved_action.get("type") or "") != "search":
        return None
    if match_control(text, wake_words) is not None:
        return None
    spec = load_spec()
    norm = _strip_prefixes(normalize(text, wake_words),
                           (spec.get("control_prefixes") or ()))
    if not norm or len(norm) < 3 or len(norm) > 10:
        return None
    if _has_question(norm, spec.get("question_words")):
        return None
    # ★2026-12-22（v0.11.1）：疑似控制必须带控制锚点（静音 / 防遮挡 / 休息 / 睡觉 / 实时 / 屏幕…）。
    #   旧版只看字符相似度：普通短句「我想吃火锅了 / 我现在想看抖音了 / 变大了」会被猜成
    #   sleep / live_off（0.62~0.65），在 on_command 里被 `_reply_not_heard` 截走 ⇒ 角色只回
    #   台词不执行（真机：「我现在想看抖音了。」猜成 sleep 0.63 ⇒ 答"这就帮老师打开抖音哦"
    #   却什么都没开）。截断指令（静音模 / 打开防遮挡模 / 关闭静音模）都带锚点，仍会接住。
    anchors = [normalize(a) for a in (spec.get("control_anchors") or ()) if a]
    if anchors and not any(anchor in norm for anchor in anchors):
        return None
    # 系统命令（关机 / 重启 / 注销 / 锁屏）**永远不进入“疑似静音”通道**：
    # 「关机」和「关闭静音」的拼音只差一点，短词阈值一旦放宽就会被误吞成静音开关。
    for item in spec.get("system_commands", ()) or ():
        if any(normalize(w) and normalize(w) in norm for w in item.get("words", ())):
            return None
    # 「打开 + 任意两字」不能一律当成疑似控制：`打开抖音` 与 `打开静音` 的整句相似度有 0.75，
    # 只靠 UNCERTAIN_FLOOR 会把它截成「没听清」。打开类文本必须出现控制锚点
    # （静音 / 防遮挡 / 休息 / 睡 …）才继续判疑似控制；「打开静音模」仍会被接住。
    if _slot_after_verb(norm, (spec.get("verbs") or {}).get("open")) is not None:
        anchors = [normalize(a) for a in (spec.get("control_anchors") or ()) if a]
        if not any(anchor and anchor in norm for anchor in anchors):
            return None
    best: ControlMatch | None = None
    for intent, cfg in (spec.get("controls") or {}).items():
        score = _control_score(norm, intent)
        threshold = float(cfg.get("threshold", 0.92))
        if UNCERTAIN_FLOOR <= score < threshold and (best is None or score > best.score):
            best = ControlMatch(intent, score, norm)
    return best


def build_entities(pairs, aliases=None, entity_alias_map=None) -> list[dict]:
    """把 `(名字, 目标)` 表按目标合并成实体；同名目标的多个叫法只算一个实体。"""
    by_target: dict[str, dict] = {}
    for name, target in pairs or ():
        name = str(name or "").strip()
        if not name:
            continue
        target = str(target or name)
        entry = by_target.setdefault(target, {
            "id": app_id(target), "name": name, "target": target, "aliases": set(),
        })
        entry["aliases"].add(name)
    for name, extra in (aliases or {}).items():
        name = str(name or "").strip()
        if not name:
            continue
        for entry in by_target.values():
            if name == entry["name"] or name in entry["aliases"]:
                entry["aliases"].update(str(x) for x in (extra or ()) if str(x).strip())
    for canonical, extras in (entity_alias_map or {}).items():
        group = _unique_names((canonical, *(extras or ())))
        group_keys = {normalize(name) for name in group}
        for entry in by_target.values():
            if group_keys & _entry_names(entry):
                entry["aliases"].update(group)
    return list(by_target.values())


def _entry_names(entry) -> set[str]:
    return {normalize(entry["name"])} | {normalize(a) for a in entry.get("aliases", ())}


def _candidate(entry, score: float) -> dict:
    return {"id": entry.get("id") or app_id(entry.get("target")),
            "label": entry.get("name", ""), "target": entry.get("target", ""),
            "score": float(score)}


def _ambiguous_action(kind: str, query: str, candidates) -> dict:
    """歧义结果：调用方只能让角色反问，**不能**挑第一个执行。"""
    return {"type": "ambiguous", "kind": kind, "query": normalize(query),
            "candidates": list(candidates)[:AMBIGUOUS_CANDIDATE_LIMIT]}


def _open_app_action(entry, query: str) -> dict:
    return {"type": "open_app", "label": entry["name"], "target": entry["target"],
            "app_id": entry.get("id") or app_id(entry.get("target")),
            "query": normalize(query)}


def _exact_app_action(slot: str, entities):
    """只认字面完全相同的软件名 / 别名；同名不同目标时返回歧义。"""
    key = normalize(slot)
    if not key:
        return None
    exact = [entry for entry in (entities or ()) if key in _entry_names(entry)]
    if not exact:
        return None
    if len(exact) > 1:
        return _ambiguous_action("app", slot,
                                 [_candidate(entry, 1.0) for entry in exact])
    return _open_app_action(exact[0], slot)


def _fuzzy_app_action(slot: str, entities):
    """相似度匹配软件；分数接近的候选一律返回歧义，不猜。"""
    result = resolve_entity(slot, entities, APP_THRESHOLD, APP_SHORT_THRESHOLD)
    if not result:
        return None
    if result.get("status") == "ambiguous":
        return _ambiguous_action("app", slot, result.get("candidates") or ())
    return _open_app_action(result["entry"], slot)


def resolve_entity(slot: str, entities, threshold: float,
                   short_threshold: float = APP_SHORT_THRESHOLD) -> dict | None:
    """把槽位解析成一个实体，或返回歧义候选。

    返回结构：
      - `{"status": "matched", "entry": {...}, "score": 1.0}`
      - `{"status": "ambiguous", "candidates": [...]}`（不自动选第一个）
      - `None`（没有达到阈值的候选）
    """
    if not slot or not entities:
        return None
    key = normalize(slot)
    if not key:
        return None
    exact = [entry for entry in entities if key in _entry_names(entry)]
    if exact:
        if len(exact) > 1:
            return {"status": "ambiguous",
                    "candidates": [_candidate(e, 1.0)
                                   for e in exact[:AMBIGUOUS_CANDIDATE_LIMIT]]}
        return {"status": "matched", "entry": exact[0], "score": 1.0}

    scored = []
    for entry in entities:
        score = max(similarity(slot, n) for n in _entry_names(entry))
        if score > 0:
            scored.append((score, entry))
    scored.sort(key=lambda item: item[0], reverse=True)
    if not scored:
        return None
    top_score, top_entry = scored[0]
    need = (max(threshold, short_threshold)
            if len(normalize(top_entry["name"])) <= 2 else threshold)
    if top_score < need:
        return None
    if len(scored) > 1 and top_score - scored[1][0] < ENTITY_MARGIN:
        candidates = [_candidate(e, s) for s, e in scored[:AMBIGUOUS_CANDIDATE_LIMIT]
                      if s >= need - 1e-9]
        if len(candidates) >= 2:
            return {"status": "ambiguous", "candidates": candidates}
    return {"status": "matched", "entry": top_entry, "score": top_score}


def _best_entity(slot: str, entities) -> tuple[float, dict | None]:
    best_score, best = 0.0, None
    for entry in entities or ():
        score = max([similarity(slot, entry["name"])]
                    + [similarity(slot, alias) for alias in entry["aliases"]])
        if score > best_score:
            best_score, best = score, entry
    return best_score, best


def _entity_margin(slot: str, entities, best_entry) -> float:
    best_other = 0.0
    for entry in entities or ():
        if entry is best_entry:
            continue
        score = max([similarity(slot, entry["name"])]
                    + [similarity(slot, alias) for alias in entry["aliases"]])
        best_other = max(best_other, score)
    return (max([similarity(slot, best_entry["name"])]
                + [similarity(slot, alias) for alias in best_entry["aliases"]])
            - best_other)


def link_entity(slot: str, entities, threshold: float, short_threshold: float = APP_SHORT_THRESHOLD):
    """把槽位文本链到一个实体；低分/歧义返回 None（宁可不执行，也不猜错）。"""
    result = resolve_entity(slot, entities, threshold, short_threshold)
    if not result or result.get("status") != "matched":
        return None
    entry = result["entry"]
    return {"id": entry.get("id") or app_id(entry["target"]),
            "name": entry["name"], "target": entry["target"],
            "score": result.get("score", 1.0)}


def _slot_after_verb(norm: str, verbs) -> str | None:
    for verb in sorted((normalize(v) for v in (verbs or ()) if v), key=len, reverse=True):
        if verb and norm.startswith(verb):
            return norm[len(verb):]
    return None


def _clean_slot(slot: str, fillers) -> str:
    out = normalize(slot)
    fills = sorted((normalize(f) for f in (fillers or ()) if f), key=len, reverse=True)
    changed = True
    while changed and out:
        changed = False
        for f in fills:
            if f and out.startswith(f) and len(out) > len(f):
                out = out[len(f):]
                changed = True
                break
            if f and out.endswith(f) and len(out) > len(f):
                out = out[:-len(f)]
                changed = True
                break
    return out


def _strip_app_type_suffix(slot: str, suffixes) -> str:
    """只剥结尾的「软件 / 程序 / 应用 / 客户端」。

    ★「工具 / 游戏」不在这里剥：它们可能本来就是软件名的一部分（如「超级工具」）。
    """
    norm = normalize(slot)
    for suffix in sorted((normalize(s) for s in (suffixes or ()) if s),
                         key=len, reverse=True):
        if suffix and norm.endswith(suffix) and len(norm) > len(suffix):
            return norm[:-len(suffix)]
    return norm


def _web_intent_slot(slot: str, words) -> str | None:
    """识别「网页版抖音 / 抖音网页版 / 抖音官网」，返回去掉修饰词后的主体。

    只认数据表里的修饰词；找不到主体（例如光说「打开网页」）时返回 None。
    """
    norm = normalize(slot)
    if not norm:
        return None
    modifiers = sorted((normalize(w) for w in (words or ()) if w),
                       key=len, reverse=True)
    changed = True
    matched = False
    while changed:
        changed = False
        for word in modifiers:
            if word and norm.startswith(word) and len(norm) > len(word):
                norm = norm[len(word):]
                changed = True
                matched = True
                break
            if word and norm.endswith(word) and len(norm) > len(word):
                norm = norm[:-len(word)]
                changed = True
                matched = True
                break
    if not matched:
        return None
    norm = norm.strip("的")
    return norm or None


def action_slot(text, wake_words=()) -> str:
    """取出「打开/搜索/查看 + 槽位」里的槽位；不是这三类动作时返回空串。

    这是热词融合的只读辅助：只判断“像不像动作指令”，不执行任何动作。
    """
    spec = load_spec()
    norm = _strip_prefixes(normalize(text, wake_words), spec.get("polite_prefixes") or ())
    if not norm:
        return ""
    for key in ("open", "search", "list"):
        slot = _slot_after_verb(norm, (spec.get("verbs") or {}).get(key))
        if slot is not None:
            return _clean_slot(slot, spec.get("fillers") or ())
    return ""


def _filler_only(text: str, fillers) -> bool:
    fills = {normalize(f) for f in (fillers or ()) if f}
    norm = normalize(text)
    if not norm:
        return True
    changed = True
    while changed and norm:
        changed = False
        for f in sorted(fills, key=len, reverse=True):
            if f and norm.startswith(f):
                norm = norm[len(f):]
                changed = True
                break
            if f and norm.endswith(f):
                norm = norm[:-len(f)]
                changed = True
                break
    return not norm


def _prefix_entity(slot: str, entities):
    """槽位以某个已知名字开头时返回 `(entry, 前缀, 剩余)`（取最长前缀）。"""
    norm = normalize(slot)
    best = None
    for entry in entities or ():
        for name in {entry["name"], *entry["aliases"]}:
            n = normalize(name)
            if len(n) < 2 or not norm.startswith(n) or len(norm) <= len(n):
                continue
            if best is None or len(n) > len(best[1]):
                best = (entry, n, norm[len(n):])
    return best


def _exact_entity(slot: str, entities):
    """只认字面完全相同的实体名 / 别名（不做模糊）。用于清理填充词**之前**先保护原名。"""
    key = normalize(slot)
    if not key:
        return None
    for entry in entities or ():
        names = {normalize(entry["name"])} | {normalize(a) for a in entry["aliases"]}
        if key in names:
            return {"name": entry["name"], "target": entry["target"], "score": 1.0}
    return None


def _dir_slot(slot: str, dir_entities, fillers):
    """把「桌面文件夹 / 桌面上的报告 / 桌面上有什么」拆成 `(目录, 剩余, 是否有方位词)`。

    这是「目录是实体、不是关键词」的关键：目录名来自 `DIR_MAP`，方位词只在这里剥一次；
    剩余部分再交给 `_resolve_open` 做路径 → 文件 → 书签 → 搜索的分层查找。
    """
    cleaned = _clean_slot(slot, fillers)
    if not cleaned:
        return None
    hit = link_entity(cleaned, dir_entities, DIR_THRESHOLD)
    if hit:
        return hit, "", True
    prefix = _prefix_entity(cleaned, dir_entities)
    if not prefix:
        return None
    entry, _name, rest = prefix
    rest = normalize(rest)
    locative = False
    for head in ("上的", "里的", "内的", "中的", "上", "里", "内", "中", "的"):
        if rest.startswith(head):
            rest = rest[len(head):]
            locative = True
            break
    return {"name": entry["name"], "target": entry["target"], "score": 1.0}, rest, locative


def _has_question(norm: str, words) -> bool:
    return any(normalize(w) and normalize(w) in norm for w in (words or ()) if w)


def _is_negated(norm: str, index: int, negations) -> bool:
    before = norm[max(0, index - 6):index]
    return any(normalize(w) and normalize(w) in before for w in (negations or ()) if w)


def match_action(text, *, apps=(), dirs=None, aliases=None, resolve_open=None,
                 resolve_search=None, resolve_web=None, wake_words=()) -> dict | None:
    """把一句话匹配成动作 dict（与 `tools.detect_action` 的返回结构一致）。"""
    spec = load_spec()
    norm = _strip_prefixes(normalize(text, wake_words), spec.get("polite_prefixes") or ())
    if not norm:
        return None

    # 0. 查询（位置 / IP / 时间 / 日期）
    for item in spec.get("queries", ()) or ():
        words = [normalize(w) for w in item.get("words", ()) if w]
        if any(w and w in norm for w in words):
            if any(normalize(s) and normalize(s) in norm for s in item.get("skip_if", ())):
                continue
            return dict(item.get("action") or {})

    # 1. 系统操作：只认精确词，**绝不模糊**；否定词与疑问句直接跳过。
    #    结构 = 允许的前缀 + 命令词 + 允许的后缀 / 对象（都来自数据表）。
    #    ★不能写成 `word in norm`：「锁屏壁纸」「关机动画」会被误执行。
    system_prefixes = (tuple(spec.get("polite_prefixes") or ())
                       + tuple(spec.get("control_prefixes") or ())
                       + tuple(spec.get("system_prefixes") or ()))
    system_tail = (tuple(spec.get("fillers") or ())
                   + tuple(spec.get("system_suffixes") or ())
                   + tuple(spec.get("system_objects") or ()))
    for item in spec.get("system_commands", ()) or ():
        for word in item.get("words", ()) or ():
            w = normalize(word)
            idx = norm.find(w) if w else -1
            if idx < 0:
                continue
            if _is_negated(norm, idx, spec.get("negations")):
                continue
            if _has_question(norm, spec.get("question_words")):
                continue
            prefix = _strip_prefixes(norm[:idx], system_prefixes)
            rest = _consume_words(norm[idx + len(w):], system_tail)
            if prefix or rest:
                continue
            return {"type": "run_command", "label": item.get("label", ""),
                    "target": list(item.get("target") or ())}

    app_entities = build_entities(
        apps, aliases or app_aliases(), entity_alias_map=entity_aliases())
    dir_entities = build_entities((dirs or {}).items()) if dirs else []
    fillers = spec.get("fillers") or ()
    # 「游戏 / 软件 / 工具」不是无条件可剥的语气词：自定义软件可能就叫「超级工具」。
    # 它们只在「已知实体 + 这个后缀」时才算填充词（见 `_filler_only`）。
    suffix_fillers = tuple(fillers) + tuple(spec.get("entity_suffixes") or ())

    # 2. 打开类：精确应用 → 网页意图 → 模糊应用 → 目录 → 文件 / 书签 / 搜索
    slot = _slot_after_verb(norm, (spec.get("verbs") or {}).get("open"))
    if slot is not None:
        # 2.1 未清理前的字面完全匹配：保护「超级工具」这类名字里带填充词的软件。
        exact = _exact_app_action(slot, app_entities)
        if exact:
            return exact
        exact_dir = _exact_entity(slot, dir_entities)
        if exact_dir:
            return {"type": "open_path", "label": exact_dir["name"],
                    "target": exact_dir["target"]}
        cleaned = _strip_app_type_suffix(_clean_slot(slot, fillers),
                                         spec.get("app_name_suffixes") or ())
        if cleaned:
            # 2.2 去掉语气词 / 类型后缀后再做一次精确匹配（「打开微信软件」）。
            exact = _exact_app_action(cleaned, app_entities)
            if exact:
                return exact
            # 2.3 明确的网页意图：只找网址 / 收藏夹，不拿同名的本地软件顶替。
            web_slot = _web_intent_slot(cleaned, spec.get("web_intent_words") or ())
            if web_slot:
                hit = resolve_web(web_slot) if resolve_web else None
                if hit:
                    return hit
                if resolve_search:
                    return resolve_search(web_slot)
                return {"type": "search", "keyword": normalize(web_slot)}
            # 2.4 已知软件名开头 + 纯语气后缀（「打开绝区零吧」）。
            prefix = _prefix_entity(cleaned, app_entities)
            if prefix:
                entry, hit, rest = prefix
                if rest and not _filler_only(rest, suffix_fillers):
                    return None          # 「打开绝区零好玩吗」= 聊天，不是指令
                cleaned = hit
            # 2.5 模糊应用匹配（分数接近 → 歧义反问）。
            app_hit = _fuzzy_app_action(cleaned, app_entities)
            if app_hit:
                return app_hit
            # 2.6 目录（精确 → 模糊 / 目录内子项）。
            dir_hit = link_entity(cleaned, dir_entities, DIR_THRESHOLD)
            if dir_hit:
                return {"type": "open_path", "label": dir_hit["name"], "target": dir_hit["target"]}
            dir_slot = _dir_slot(cleaned, dir_entities, fillers)
            if dir_slot:
                dir_hit, rest, locative = dir_slot
                if rest:
                    # 「打开桌面上的报告」= 在目录里找子项；不是「打开桌面」本身。
                    if locative and resolve_open:
                        return resolve_open(rest)
                    return None
                return {"type": "open_path", "label": dir_hit["name"],
                        "target": dir_hit["target"]}
            # 2.7 兜底：路径 → 本地同名文件 → 书签 → 网页搜索。
            if resolve_open:
                return resolve_open(cleaned)
        return None

    # 3. 查看目录
    slot = _slot_after_verb(norm, (spec.get("verbs") or {}).get("list"))
    if slot is not None:
        exact_dir = _exact_entity(slot, dir_entities)
        if exact_dir:
            return {"type": "list_dir", "label": exact_dir["name"],
                    "target": exact_dir["target"]}
        slot = _clean_slot(slot, fillers)
        if slot:
            dir_slot = _dir_slot(slot, dir_entities, fillers)
            if dir_slot:
                dir_hit, rest, locative = dir_slot
                # 「看看桌面上有什么」= 列桌面；「看看桌面好玩吗」= 聊天。
                if not rest or locative:
                    return {"type": "list_dir", "label": dir_hit["name"],
                            "target": dir_hit["target"]}
        return None

    # 4. 通用搜索 / 打开 URL / 打开路径
    slot = _slot_after_verb(norm, (spec.get("verbs") or {}).get("search"))
    if slot is not None:
        # “文件 / 文件夹 / 目录”是搜索语义的一部分，不能当普通填充词提前剥掉。
        markers = {normalize(x) for x in (spec.get("search_file_markers") or ()) if normalize(x)}
        search_fillers = [f for f in fillers if normalize(f) not in markers]
        slot = _clean_slot(slot, search_fillers)
        resolver = resolve_search or resolve_open
        if slot and resolver:
            return resolver(slot)
    return None


def uncertain_action(text, *, apps=(), dirs=None, aliases=None, wake_words=()) -> bool:
    """像「打开/查看 + 某个已知实体」但分数不够 —— 调用方应本地提示，不要送 AI。"""
    spec = load_spec()
    norm = _strip_prefixes(normalize(text, wake_words), spec.get("polite_prefixes") or ())
    if not norm:
        return False
    if _has_question(norm, spec.get("question_words")):
        return False
    slot = None
    for key in ("open", "list"):
        slot = _slot_after_verb(norm, (spec.get("verbs") or {}).get(key))
        if slot is not None:
            break
    if slot is None:
        return False
    slot = _clean_slot(slot, spec.get("fillers") or ())
    slot = _strip_app_type_suffix(slot, spec.get("app_name_suffixes") or ())
    if not slot:
        return False
    # 明确的「网页版 / 官网」是完整语义，不是没听清；交给网页解析分支处理。
    if _web_intent_slot(slot, spec.get("web_intent_words") or ()):
        return False
    entities = (build_entities(apps, aliases or app_aliases(),
                               entity_alias_map=entity_aliases())
                + (build_entities((dirs or {}).items()) if dirs else []))
    if not entities:
        return False
    if _prefix_entity(slot, entities):
        return False                     # 「打开绝区零好玩吗」= 聊天，不是听不清
    score, _entry = _best_entity(slot, entities)
    return UNCERTAIN_FLOOR <= score < APP_THRESHOLD
