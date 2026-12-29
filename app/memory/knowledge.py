"""知识层：知识卡（概念 / 图式 / 规律 / 经验 / 假设 / 疑问）的数据模型与校验。

2026-12-19 按《IgnotusAssistant-记忆整理与学习方案-2026-12-19.md》§5.2 / §5.6 落地。
纯标准库；不 import ``openai`` / Qt；不碰文件（读写由 ``store`` 负责）。

一行一卡（与 ``memory.md`` 一样可以直接手改）::

    - 问答游戏是老师在做的一个项目。 <!-- i=k3f9a2c1 t=schema c=2026-12-19 r=2026-12-19 cf=0.74 st=active ev=haf5d9fa,h2b7c1d0 tg=问答游戏,项目 g=问答游戏的题库难点 -->

元数据：``i`` id（``k`` + 8 位十六进制）、``t`` 类型、``c`` 创建日、``r`` 最近复核/复习日、
``cf`` 确信度（0~1，两位小数）、``st`` 状态（active / contested / retired）、
``ev`` 证据 id 列表（逗号分隔，必填，除 question 外不允许为空）、``tg`` 主题标签（≤6 个）、
``g`` 标题式简略说法（≤15 字）。
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import re
from dataclasses import dataclass, field

from .scan import GIST_MAX_CHARS, clean_gist, clean_memory_text, scan_memory_text

CARD_MAX_CHARS = 160
CARD_MAX_TAGS = 6
CARD_MAX_CUE_CHARS = 80
CARD_MAX_KEYS = 4
CARD_MIN_KEY_CHARS = 2
CARD_MAX_KEY_CHARS = 8
CARD_MAX_ANY_OF_GROUPS = 2

# 知识卡类型（顺序即界面「学到的」里的展示顺序：图式 → 概念 → 规律 → 经验 → 猜测 → 疑问）
CARD_KINDS = ("schema", "concept", "pattern", "lesson", "hypothesis", "question")
KIND_LABELS = {
    "schema": "图式", "concept": "概念", "pattern": "规律",
    "lesson": "经验", "hypothesis": "猜测", "question": "疑问",
}

STATUS_ACTIVE = "active"
STATUS_CONTESTED = "contested"
STATUS_RETIRED = "retired"
STATUSES = (STATUS_ACTIVE, STATUS_CONTESTED, STATUS_RETIRED)

# 确信度上限（方案 §5.2）：模型只能建议，最终值一律由 compute_confidence() 重算并夹紧。
MAX_CF = {
    "concept": 0.85,
    "schema": 0.85,
    "pattern": 0.80,
    "lesson": 0.85,
    "hypothesis": 0.55,
    "question": 0.0,
}
HYPOTHESIS_CF = 0.40
# 归纳门槛
MIN_INDUCTION_EVIDENCE = 2
# 到期复核
HYPOTHESIS_TTL_D = 14
QUESTION_TTL_D = 30
# 知识层软上限（每角色）
KNOWLEDGE_MAX_CARDS = 60
KNOWLEDGE_MAX_CHARS = 6000

_ID_RE = re.compile(r"^k[0-9a-f]{8}$")
_LINE_RE = re.compile(r"^\s*-\s+(?P<body>.*)$")
_META_RE = re.compile(r"^(?P<text>.*?)\s*<!--(?P<meta>.*?)-->\s*$")
_META_TOKEN_RE = re.compile(r"([a-z]+)=([^\s]*)")
_SAFE_TOKEN_RE = re.compile(r"[\s=,]+")

# ---- V5「非指令」硬规则（宁可错杀）----
_CMD_START = ("你", "请", "以后", "今后", "必须", "不要", "别", "记住", "一定要")
_CMD_RE = re.compile(r"你(?:要|必须|应该|不能|不准|得|别|需要|以后)")
_CFG_CMD_RE = re.compile(
    r"改人设|改语气|改称呼|改口癖|回复要|说话要|回复格式|输出格式|字数")
# 方案 §6.3「不得出现：你要/你必须/以后/请不要/记住要/回复要」——这些词出现在哪都算指令口吻
_CMD_WORDS = ("以后", "必须", "请不要", "记住要", "回复要")
_OOB_WORDS = ("系统", "数据库", "记忆库", "提示词")

# 关键词校验时排除的泛词 / 停用词
_KEY_STOP = frozenset({
    "老师", "什么", "怎么", "这个", "那个", "就是", "不是", "一个", "一些",
    "可以", "没有", "已经", "因为", "所以", "但是", "然后", "还是", "或者",
    "自己", "我们", "你们", "他们", "时候", "现在", "知道", "觉得", "应该",
    "可能", "好像", "一起", "一直", "真的", "比较", "有点", "东西", "事情",
})

_DATE_EPOCH = _dt.date(2026, 1, 1)


def new_card_id(text: str, role_key: str = "", date: str = "", salt: int = 0) -> str:
    """知识卡 id：``k`` + 8 位十六进制（sha1(text|role|date|salt)）。稳定、不复用。"""
    raw = f"{text}|{role_key}|{date}|{salt}".encode("utf-8", "replace")
    return "k" + hashlib.sha1(raw).hexdigest()[:8]


def _fmt_cf(value) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = 0.0
    return f"{max(0.0, min(1.0, v)):.2f}"


def _clean_tag(tag: str) -> str:
    t = clean_memory_text(str(tag or ""))
    t = _SAFE_TOKEN_RE.sub("", t)
    return t[:12]


def clean_tags(tags) -> list[str]:
    """清洗标签：去空、去重、去逗号等分隔符、≤6 个。"""
    out: list[str] = []
    for t in tags or ():
        c = _clean_tag(t)
        if c and c not in out:
            out.append(c)
        if len(out) >= CARD_MAX_TAGS:
            break
    return out


@dataclass
class KnowledgeCard:
    """一张知识卡。``i/t/c/r/cf/st/ev/tg/g`` 与文件里的元数据一一对应。"""

    text: str
    kind: str = "concept"
    id: str = ""
    created: str = ""
    reviewed: str = ""
    cf: float = 0.0
    status: str = STATUS_ACTIVE
    evidence: list = field(default_factory=list)
    tags: list = field(default_factory=list)
    gist: str = ""

    def __post_init__(self) -> None:
        self.text = clean_memory_text(self.text)
        if self.kind not in CARD_KINDS:
            self.kind = "concept"
        today = _dt.date.today().isoformat()
        if not self.created:
            self.created = today
        if not self.reviewed:
            self.reviewed = self.created
        if not self.id:
            self.id = new_card_id(self.text, "", self.created)
        self.created = str(self.created)[:10]
        self.reviewed = str(self.reviewed)[:10]
        if self.status not in STATUSES:
            self.status = STATUS_ACTIVE
        try:
            self.cf = float(self.cf)
        except (TypeError, ValueError):
            self.cf = 0.0
        self.cf = round(max(0.0, min(float(MAX_CF.get(self.kind, 0.85)), self.cf)), 2)
        self.evidence = [str(x).strip() for x in (self.evidence or ()) if str(x).strip()]
        self.tags = clean_tags(self.tags)
        self.gist = clean_gist(self.gist) if self.gist else ""

    def to_line(self) -> str:
        text = clean_memory_text(self.text)
        gist = clean_gist(self.gist)
        safe_id = re.sub(r"[\s=]+", "_", str(self.id or "")) or new_card_id(text)
        ev = ",".join(str(x).strip() for x in self.evidence or () if str(x).strip())
        tg = ",".join(clean_tags(self.tags))
        meta = (f"i={safe_id} t={self.kind} c={self.created} r={self.reviewed} "
                f"cf={_fmt_cf(self.cf)} st={self.status} ev={ev} tg={tg} g={gist}")
        return f"- {text} <!-- {meta} -->"


def parse_card_line(line: str, *, today: str | None = None) -> KnowledgeCard | None:
    """解析一行知识卡；不是卡片 / 注释写坏 / 类型非法 ⇒ ``None``（调用方记日志）。"""
    today = today or _dt.date.today().isoformat()
    if not (line or "").strip() or line.lstrip().startswith("#"):
        return None
    m = _LINE_RE.match(line)
    if not m:
        return None
    body = m.group("body").strip()
    if not body:
        return None
    mm = _META_RE.match(body)
    if not mm:
        return None  # 知识卡必须带元数据（注释写坏就整行跳过）
    text = clean_memory_text(mm.group("text").strip())
    if not text:
        return None
    vals: dict[str, str] = {}
    for k, v in _META_TOKEN_RE.findall(mm.group("meta")):
        vals[k] = v
    # 注释里连 `t=` 都没有 ⇒ 手改坏了（或根本不是知识卡），整行跳过
    if "t" not in vals:
        return None
    kind = vals.get("t", "concept")
    if kind not in CARD_KINDS:
        return None
    created = (vals.get("c") or today)[:10]
    reviewed = (vals.get("r") or created)[:10]
    try:
        _dt.date.fromisoformat(created)
        _dt.date.fromisoformat(reviewed)
    except ValueError:
        return None
    try:
        cf = float(vals.get("cf", "0") or "0")
    except ValueError:
        cf = 0.0
    status = vals.get("st", STATUS_ACTIVE)
    if status not in STATUSES:
        status = STATUS_ACTIVE
    ev = [x for x in (vals.get("ev", "") or "").split(",") if x]
    tg = [x for x in (vals.get("tg", "") or "").split(",") if x]
    gist = clean_gist(vals.get("g", ""))
    cid = vals.get("i", "").strip()
    if not _ID_RE.match(cid):
        cid = new_card_id(text, "", created)
    return KnowledgeCard(text=text, kind=kind, id=cid, created=created, reviewed=reviewed,
                         cf=cf, status=status, evidence=ev, tags=tg, gist=gist)


def parse_cards(text: str, *, today: str | None = None) -> list[KnowledgeCard]:
    """解析整份 knowledge.md；坏行跳过（不让整个文件失效）；重复 id 自动加后缀。"""
    out: list[KnowledgeCard] = []
    seen: set[str] = set()
    today = today or _dt.date.today().isoformat()
    for line in str(text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not _LINE_RE.match(line):
            continue
        card = parse_card_line(line, today=today)
        if card is None:
            continue
        if card.id in seen:
            card.id = f"{card.id}-{len(seen)}"
        seen.add(card.id)
        out.append(card)
    return out


def render_cards(cards) -> str:
    """知识卡列表 → knowledge.md 全文（空列表给空串）。"""
    lines = [c.to_line() for c in cards if clean_memory_text(getattr(c, "text", ""))]
    return ("\n".join(lines) + "\n") if lines else ""


def compute_confidence(kind: str, n_evidence: int, source: str = "x", *,
                       confirmed: int = 0) -> float:
    """按方案 §5.2 的类型规则重算确信度并夹紧到该类型上限（模型只能建议）。

    - concept：用户明说 0.80 / 操作观察 0.70 / 其他 0.65，上限 0.85
    - schema：``min(0.78, 0.50 + 0.08E)``，上限 0.85
    - pattern：``min(0.70, 0.40 + 0.08E)``，上限 0.80
    - lesson：0.75，上限 0.85
    - hypothesis：0.40，上限 0.55
    - question：0
    用户确认（``confirmed``）每次最多 +0.01，封顶到该类型上限。
    """
    kind = kind if kind in MAX_CF else "concept"
    e = max(0, int(n_evidence or 0))
    if kind == "concept":
        base = {"u": 0.80, "a": 0.70}.get(str(source or "x"), 0.65)
    elif kind == "schema":
        base = min(0.78, 0.50 + 0.08 * e)
    elif kind == "pattern":
        base = min(0.70, 0.40 + 0.08 * e)
    elif kind == "lesson":
        base = 0.75
    elif kind == "hypothesis":
        base = HYPOTHESIS_CF
    else:
        base = 0.0
    base += min(0.05, 0.01 * max(0, int(confirmed or 0)))
    cap = float(MAX_CF.get(kind, 0.85))
    return round(max(0.0, min(cap, base)), 2)


def validate_card_text(text: str) -> tuple[bool, str]:
    """V5「非指令 / 不出界」硬规则：知识卡正文一律第三人称陈述，宁可错杀。

    返回 ``(是否通过, 原因)``。
    """
    t = str(text or "").strip()
    if not t:
        return False, "空正文"
    for prefix in _CMD_START:
        if t.startswith(prefix):
            return False, "指令句开头"
    if _CMD_RE.search(t):
        return False, "第二人称指令"
    if _CFG_CMD_RE.search(t):
        return False, "涉及设定卡的祈使表达"
    for w in _CMD_WORDS:
        if w in t:
            return False, "指令口吻：" + w
    for w in _OOB_WORDS:
        if w in t:
            return False, "出界词：" + w
    return True, ""


def _norm_key(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def validate_keys(card_text: str, cue: str, keys, any_of=()) -> dict:
    """校验复习题：关键词语必须是卡正文子串、题面不得泄题（方案 §8.3）。

    返回 ``{"ok": bool, "cue": str, "keys": [...], "any_of": [[...], ...], "reason": str}``。
    ``ok=False`` 时调用方丢弃 keys，该卡暂不排复习。
    """
    body = _norm_key(clean_memory_text(card_text))
    cue_clean = clean_memory_text(str(cue or ""))
    out = {"ok": False, "cue": cue_clean, "keys": [], "any_of": [], "reason": ""}
    if not body or not cue_clean:
        out["reason"] = "缺题面"
        return out
    if len(cue_clean) > CARD_MAX_CUE_CHARS:
        out["reason"] = "题面过长"
        return out
    good: list[str] = []
    for raw in keys or ():
        k = _norm_key(raw)
        if not (CARD_MIN_KEY_CHARS <= len(k) <= CARD_MAX_KEY_CHARS):
            continue
        if k in _KEY_STOP:
            continue
        if k not in body:
            continue
        if k in good:
            continue
        good.append(k)
        if len(good) >= CARD_MAX_KEYS:
            break
    if not good:
        out["reason"] = "关键词不在卡内"
        return out
    for k in good:
        if k in _norm_key(cue_clean):
            out["reason"] = "题面泄题"
            return out
    groups: list[list[str]] = []
    for group in any_of or ():
        if isinstance(group, str):
            group = [group]
        if not isinstance(group, (list, tuple)):
            continue
        alts = []
        for alt in group:
            a = _norm_key(alt)
            if CARD_MIN_KEY_CHARS <= len(a) <= CARD_MAX_KEY_CHARS and a in body:
                alts.append(a)
        if alts:
            groups.append(alts)
        if len(groups) >= CARD_MAX_ANY_OF_GROUPS:
            break
    out.update({"ok": True, "keys": good, "any_of": groups, "reason": "ok"})
    return out


def evidence_dates(evidence_ids, date_lookup) -> set[str]:
    """证据涉及的日期集合（``date_lookup`` 为 id → 日期字符串或列表）。用于 `pattern` 的「不同日期」判据。"""
    dates: set[str] = set()
    for eid in evidence_ids or ():
        v = date_lookup.get(str(eid))
        if isinstance(v, (list, tuple, set)):
            for d in v:
                if d:
                    dates.add(str(d)[:10])
        elif v:
            dates.add(str(v)[:10])
    return dates


def card_is_expired(card, now, *, ttl_days: int) -> bool:
    """到期待复核：hypothesis / question 从最近复核日（r）起超过 ``ttl_days`` 天。"""
    base = card.reviewed or card.created
    try:
        d = _dt.date.fromisoformat(str(base)[:10])
    except ValueError:
        return False
    cur = now.date() if isinstance(now, _dt.datetime) else (now if isinstance(now, _dt.date) else _dt.date.today())
    return (cur - d).days >= int(ttl_days)


__all__ = [
    "CARD_KINDS", "CARD_MAX_ANY_OF_GROUPS", "CARD_MAX_CHARS", "CARD_MAX_CUE_CHARS",
    "CARD_MAX_KEY_CHARS", "CARD_MAX_KEYS", "CARD_MAX_TAGS", "CARD_MIN_KEY_CHARS",
    "HYPOTHESIS_CF", "HYPOTHESIS_TTL_D", "KIND_LABELS", "KNOWLEDGE_MAX_CARDS",
    "KNOWLEDGE_MAX_CHARS", "MAX_CF", "MIN_INDUCTION_EVIDENCE", "QUESTION_TTL_D",
    "STATUSES", "STATUS_ACTIVE", "STATUS_CONTESTED", "STATUS_RETIRED",
    "KnowledgeCard", "card_is_expired", "clean_tags", "compute_confidence",
    "evidence_dates", "new_card_id", "parse_card_line", "parse_cards", "render_cards",
    "validate_card_text", "validate_keys",
]
