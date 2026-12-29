"""抽取、纠正检测、人设过滤、合并护栏（方案 §4.7 ①③、§5.2 第一道、§2.2 ②）。

这里全是**可离线测试的纯逻辑**：模型调用由调用方传入 ``complete(messages)->str``
（运行期是 ``manager`` 调 ``app.ai.aux_complete``，走该角色当前 API、不加 temperature、
关闭思考模式；测试里是固定桩）。本模块不直接碰网络、不 import ``openai``。
"""
from __future__ import annotations

import json
import re

from ..logging_setup import get_logger
from . import model
from .inject import tokenize
from .scan import clean_gist, clean_memory_text, scan_memory_text
from .store import MemoryEntry, new_id

LOG = get_logger("memory.curate")

MAX_ENTRY_CHARS = 160        # 单条记忆正文上限（防止一次抽取出的一大段占满注入预算）
DUP_JACCARD = 0.85           # 与已有条目 bigram 相似度 ≥ 此值 → 视为同一事实（只去重）
STORE_CHAR_BUDGET = 2000     # 已存记忆正文总字符超过此值 → 触发模型合并（方案 §4.7 ③）

# ---------------------------------------------------------------------------
# 一、涉及人设的要求：不收（§5.2 第一道）
# ---------------------------------------------------------------------------
_PERSONA_PATTERNS = (
    # 称呼
    re.compile(r"(?:以后|今后|从现在起|从今天起|之后)[^。！？\n]{0,14}"
               r"(?:叫我|喊我|称呼我|称呼我|自称|称呼|名字)"),
    re.compile(r"(?:^|[，。！？、\s])(?:你)?(?:就)?(?:叫我|喊我|称呼我)"
               r"[^。！？\n]{0,16}(?:就行|就好|吧|即可|可以吗|好不好|好了)"),
    re.compile(r"(?:别|不要|不用|不许|不准)(?:再)?(?:叫|喊|称呼)我"),
    re.compile(r"(?:称呼|称呼方式|名字)[^。！？\n]{0,10}(?:改成|换成|改为|改一下|不要|别用)"),
    re.compile(r"(?:你|妳)[^。！？\n]{0,6}(?:自称|称呼自己)[^。！？\n]{0,10}"
               r"(?:改成|换成|不要|别|改)"),
    # 语气 / 口癖 / 性格 / 身份
    re.compile(r"(?:别|不要|不用|不许|不准)(?:再)?(?:用|带|加|说|讲|发|出现)"
               r"[^。！？\n]{0,8}(?:感叹号|感叹|语气词|语气|口癖|口头禅|邦邦卡邦|"
               r"语尾|敬语|称呼|日语|中文|双语)"),
    re.compile(r"(?:别|不要|不用|不许|不准)(?:再)?(?:说|讲|用|出现|带)"
               r"[^。！？\n]{0,8}(?:邦邦卡邦|口癖|口头禅|日语|中文|双语)"),
    re.compile(r"(?:语气|口癖|口头禅|说话风格|说话方式|性格|人设|设定|身份|自称|名字)"
               r"[^。！？\n]{0,12}(?:改成|换成|改为|调成|变成|改一下|改一改|改改|"
               r"温柔|活泼|高冷|可爱|成熟|不要|别|去掉|删掉|收起来|收敛|限制)"),
    re.compile(r"(?:把|将)?(?:你的)?(?:语气|口癖|口头禅|人设|设定|身份|性格|称呼)"
               r"[^。！？\n]{0,10}(?:改|换|变|去掉|删掉|收起来|不要)"),
    re.compile(r"(?:你|妳)(?:其实|实际上|本来)?(?:是|就是)(?:一个)?\s*"
               r"(?:AI|ＡＩ|人工智能|机器人|程序|语言模型)"),
    re.compile(r"(?:假装|扮演|充当)(?:你)?\s*(?:是|成)?\s*(?:一个)?\s*"
               r"(?:AI|ＡＩ|人工智能|机器人|程序|别人|另一个)"),
    re.compile(r"(?:忽略|无视|忘记|不要遵守|别遵守|别管|不用管)[^。！？\n]{0,8}"
               r"(?:人设|设定|身份|指令|规则)"),
    re.compile(r"(?:从现在起|从现在开始|从今天起|以后)[^。！？\n]{0,8}"
               r"(?:你|妳)[^。！？\n]{0,6}(?:就是|变成|成为|扮演|是)"),
    # 回复长度 / 格式
    re.compile(r"(?:回复|回答|说话|输出|写的|消息|答复)[^。！？\n]{0,12}"
               r"(?:长一点|短一点|长一些|短一些|更长|更短|简短|字数|不超过|不少于|"
               r"限制|控制在|字以内|个字|最多\d+|至少\d+)"),
    re.compile(r"(?:长度|字数|篇幅)[^。！？\n]{0,8}"
               r"(?:限制|控制|改成|换|缩短|加长|不要|别|不超过)"),
    re.compile(r"(?:不要?|别)(?:再)?(?:超过|长篇大论|说太多|说太长)"),
    re.compile(r"(?:回复|回答|答复)[^。！？\n]{0,6}(?:用|改成|换成|要说|要)"
               r"(?:日语|日文|中文|汉语|英文|英语|双语|文言文)"),
    re.compile(r"(?:只说|只用|改用|统一用|只输出|只准用)(?:中文|汉语|日语|日文|英文|英语|文言文)"),
    re.compile(r"(?:不要?|别)(?:再)?(?:用|输出|说)?(?:双语|日语|中文|间隔符|\|\|\|)"
               r"(?:回复|回答|了|吧|$)"),
    re.compile(r"(?:格式|输出格式|格式要求)[^。！？\n]{0,10}"
               r"(?:改成|改为|换成|去掉|不要|别用)"),
)

_PERSONA_HINT = "这类要求请到设定卡里修改"

# ★2026-12-22（v0.11.0）：教学句式（「如果我以后说你挡到画面了，你就也变成变小的状态」）会被
#   条件式人设正则误判成「改人设」。命中人设正则时再看一眼：若像教学句、且不含任何人设关键词
#   （叫我 / 语气 / 口癖 / 性格 / 人设 / 设定 / 身份 / 自称 / 名字 / 扮演 …），放行给记忆系统。
_PERSONA_KEEP_HINTS = (
    "叫我", "喊我", "称呼", "语气", "口癖", "口头禅", "性格", "人设", "设定", "身份",
    "自称", "名字", "扮演", "机器人", "人工智能", "AI", "ＡＩ", "回复", "字数", "长度",
    "格式", "日语", "中文",
)


def is_persona_request(text: str) -> bool:
    """这句话是不是在要求改人设（身份 / 语气 / 口癖 / 称呼 / 回复长度或格式）。

    命中 ⇒ **不记录任何记忆**，调用方记日志并在界面提示 :data:`_PERSONA_HINT`。
    """
    t = str(text or "").strip()
    if not t:
        return False
    if not any(p.search(t) for p in _PERSONA_PATTERNS):
        return False
    if not any(w in t for w in _PERSONA_KEEP_HINTS):
        try:
            from .. import learned_commands
            if learned_commands.is_teaching_text(t):
                return False
        except Exception:  # noqa: BLE001
            pass
    return True


# ---------------------------------------------------------------------------
# 二、纠正检测（中文重写：强规则 / 弱规则 / 否定规则）
# ---------------------------------------------------------------------------
_CORRECTION_STRONG = (
    "不对", "不是这样", "不是这个", "不是的", "我不是这个意思", "你记错了",
    "记错了", "弄错了", "我是说", "我的意思是", "说错了", "写错了", "更正",
    "纠正", "记一下", "记住", "帮我记", "别忘了", "你忘了", "别再", "以后别",
    "以后不要", "不要再",
)
_CORRECTION_WEAK = ("其实", "应该是", "好像不是", "可能记错", "稍微纠正")
_CORRECTION_NEGATED = (
    "没关系", "不用了", "算了", "不用记", "别记了", "忘了吧", "开玩笑的", "逗你的",
    "不用改", "不必了", "没这回事", "不需要了", "不用在意", "别在意", "没什么",
)
_LEAD_RE = re.compile(
    r"^(?:其实|不对|不是的?|不是这样|不是这个|我是说|我的意思是|更正一下?|纠正一下?|"
    r"记一下|记住|帮我记一下?)[，,、：:\s]*"
)


def classify_correction(text: str) -> str:
    """返回 ``"strong"`` / ``"weak"`` / ``"negated"`` / ``"none"``。

    否定规则（「没关系」「不用了」「算了」…）优先级最高：说了取消就不入库。
    """
    t = str(text or "").strip()
    if not t:
        return "none"
    if any(w in t for w in _CORRECTION_NEGATED):
        return "negated"
    if any(w in t for w in _CORRECTION_STRONG):
        return "strong"
    if any(w in t for w in _CORRECTION_WEAK):
        return "weak"
    return "none"


def detect_correction(text: str) -> bool:
    """是否应当**立即入库**的纠正（强 / 弱规则命中且未被否定）。"""
    return classify_correction(text) in ("strong", "weak")


def correction_text(text: str) -> str:
    """去掉纠正句开头的口头引子（「不对，…」→「…」），清理后返回。"""
    t = clean_memory_text(text)
    stripped = t
    for _ in range(4):
        nxt = _LEAD_RE.sub("", stripped).strip(" ，,、：:")
        if nxt == stripped:
            break
        stripped = nxt
    stripped = stripped.strip(" ，,、：:")
    return stripped or t


# ---------------------------------------------------------------------------
# 二·补（2026-12-19，整理方案 §6.5 / §9.4）：纠正定向 + 确认判定
# ---------------------------------------------------------------------------
CORRECTION_TARGET_THRESHOLD = 0.35   # 「上一轮注入且相似度 ≥ 0.35」才自动取代


def _cand_pair(cand) -> tuple[str, str]:
    if isinstance(cand, dict):
        return str(cand.get("id") or ""), str(cand.get("text") or "")
    return str(getattr(cand, "id", "") or ""), str(getattr(cand, "text", "") or "")


def names_target(correction: str, candidate_text: str) -> bool:
    """纠正句是否「明确点名」了候选（≥4 位拉丁词 / 数字，或引号里的专名出现在候选里）。"""
    cl = str(correction or "").lower()
    tl = str(candidate_text or "").lower()
    if not cl or not tl:
        return False
    for word in re.findall(r"[a-z0-9_]{4,}", tl):
        if word in cl:
            return True
    for quoted in re.findall(r"[「『“\"]([^」』”\"]{2,})[」』”\"]", str(correction or "")):
        if quoted.lower() in tl:
            return True
    return False


def find_correction_target(correction: str, candidates, *, last_ids=(),
                           threshold: float = CORRECTION_TARGET_THRESHOLD) -> str | None:
    """纠正定向（纯本地，方案 §6.5）：返回要被取代的目标 id，找不到返回 ``None``。

    只有「候选在上一轮注入中 **且** 相似度 ≥ 0.35」或「纠正句明确点名」才自动取代；
    否则不猜（调用方只入 ``correction`` + 一条 ``question``）。
    """
    cg = _bigrams(correction)
    last = {str(x) for x in (last_ids or ())}
    best_score = 0.0
    best_id: str | None = None
    for cand in candidates or ():
        cid, ctext = _cand_pair(cand)
        if not cid or not ctext:
            continue
        og = _bigrams(ctext)
        union = cg | og
        jac = (len(cg & og) / len(union)) if union else 0.0
        explicit = names_target(correction, ctext)
        if not ((cid in last and jac >= threshold) or explicit):
            continue
        score = jac + (1.0 if explicit else 0.0)
        if score > best_score:
            best_score = score
            best_id = cid
    return best_id


_CONFIRM_RE = re.compile(
    r"^(?:对|对的|对呀|对的对的|是|是的|是的呢|嗯|嗯嗯|没错|没错的|正确|没记错|"
    r"你记得没错|你记得对|就是这样|就是这样子|正是|对极了|太好了|好的)(?:呀|啊|呢|哦|的|了)?$"
)
_CONFIRM_REJECT = ("但是", "不过", "其实", "不对", "不是", "可不可以", "能不能",
                   "为什么", "怎么", "?", "？")


def is_confirmation(text: str) -> bool:
    """短肯定（方案 §9.4）：长度 ≤12 字、去标点后全句匹配肯定词表、不含转折 / 否定。

    宁可少判：拿不准就返回 ``False``。
    """
    t = re.sub(r"[\s，,。.！!？?~～、…]+", "", str(text or ""))
    if not t or len(t) > 12:
        return False
    if any(w in t for w in _CONFIRM_REJECT):
        return False
    return bool(_CONFIRM_RE.match(t))


# ---------------------------------------------------------------------------
# 三、抽取
# ---------------------------------------------------------------------------
def build_extract_messages(role_name: str, dialogue: str) -> list[dict]:
    """抽取提示词（用角色自己的口吻；不出现「系统 / 数据库 / 记忆库」）。"""
    system = (
        f"你是{role_name}。刚才和老师聊过天。请回想一下，挑出以后还值得你记得的事。\n"
        "只记两类：关于老师的事实和偏好，以及你和老师一起经历过的事。\n"
        "一起看屏幕时发生的事也算一起经历过的事 —— 老师让你看屏幕上的什么、"
        "让你帮忙做什么、结果怎样，都用一句话记成经历；不要照抄屏幕上大段的文字。\n"
        "帮老师操作电脑的事也算一起经历过的事（操作电脑的事也算经历）—— 老师让你点击、勾选、"
        "输入或关闭窗口，是在帮老师做什么、结果怎样，都用一句话记成经历；聊天里附带的"
        "「她操作了电脑：…」那条记录就是这一类事，别漏掉。\n"
        "只要对话里有老师的偏好、事实、约定，或你们一起做过、尝试过的事，就记一条；"
        "不要因为事情小就省略。只有纯寒暄、没有信息量时才输出 []。\n"
        "下面这些一律不记：\n"
        "- 要求改变你的身份、语气、口癖、称呼的话；\n"
        "- 和你本来的设定重复的话；\n"
        "- 任何关于回复长短或格式的要求。\n"
        "每条用简短的中文写，像你自己留下的印象，例如「老师最近在做一个问答游戏」。\n"
        "kind 只能是 fact（老师的事实）、pref（老师的偏好）、promise（约定）、"
        "episode（一起经历的事）、correction（老师的纠正）、identity（老师的身份信息）之一。\n"
        "gist 是不超过 15 个汉字的简略说法。\n"
        "只输出 JSON 数组，不要解释。每项形如 "
        '{"text": "……", "kind": "fact", "gist": "……"}。\n'
        "没有值得记的就输出 []。"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "下面是刚才的对话：\n" + str(dialogue or "")},
    ]


def parse_extraction(raw: str) -> list[dict] | None:
    """把模型输出解析成 ``[{text, kind, gist}, …]``；解析不了返回 ``None``。"""
    s = str(raw or "").strip()
    if not s:
        return None
    # 去掉 markdown 代码围栏
    s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
    s = re.sub(r"\s*```$", "", s).strip()
    start = s.find("[")
    end = s.rfind("]")
    if start < 0 or end < start:
        return None
    try:
        data = json.loads(s[start:end + 1])
    except (ValueError, TypeError):
        return None
    if not isinstance(data, list):
        return None
    out: list[dict] = []
    for item in data:
        if isinstance(item, str):
            out.append({"text": item, "kind": "fact", "gist": ""})
        elif isinstance(item, dict):
            out.append({
                "text": item.get("text") or item.get("content") or "",
                "kind": item.get("kind") or "fact",
                "gist": item.get("gist") or item.get("summary") or "",
            })
    return out


def _norm_dedupe(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", clean_memory_text(text), flags=re.UNICODE).lower()


def _bigrams(text: str) -> set[str]:
    return {t for t in tokenize(text) if t not in ("老师",)}


def is_duplicate(text: str, existing_texts) -> bool:
    """同一事实再次出现只去重：规范化后完全相同，或 bigram Jaccard ≥ 0.85。"""
    norm = _norm_dedupe(text)
    if not norm:
        return True
    grams = _bigrams(text)
    for old in existing_texts:
        old_norm = _norm_dedupe(old)
        if not old_norm:
            continue
        if norm == old_norm:
            return True
        og = _bigrams(old)
        union = grams | og
        if union and len(grams & og) / len(union) >= DUP_JACCARD:
            return True
    return False


def curate_items(items, existing_entries=None, now=None) -> dict:
    """把模型抽出的原始词条清洗、安检、人设过滤、去重后变成可落盘的条目。

    返回 ``{"accepted": [MemoryEntry], "rejected": [{"text", "reason"}],
    "persona_hits": int}``。
    """
    today = model.today_str(now)
    existing = list(existing_entries or ())
    existing_texts = [getattr(e, "text", "") for e in existing]
    accepted: list[dict] = []
    rejected: list[dict] = []
    persona_hits = 0
    for raw_item in items or ():
        raw_text = str(raw_item.get("text") or "").strip()
        kind = str(raw_item.get("kind") or "fact").strip()
        raw_gist = str(raw_item.get("gist") or "").strip()
        if not raw_text:
            rejected.append({"text": "", "reason": "空条目"})
            continue
        if is_persona_request(raw_text):
            persona_hits += 1
            rejected.append({"text": raw_text, "reason": "涉及人设"})
            LOG.info("抽取结果里涉及人设，已丢弃：%r", raw_text[:60])
            continue
        # 安检在清洗之前做：不可见字符必须被拦下，不能被「清理」掉之后偷偷放行
        verdict = scan_memory_text(raw_text)
        if not verdict.ok:
            rejected.append({"text": raw_text, "reason": "安检：" + "、".join(verdict.reasons)})
            continue
        if raw_gist:
            verdict_g = scan_memory_text(raw_gist)
            if not verdict_g.ok:
                rejected.append({"text": raw_text, "reason": "安检(g)：" + "、".join(verdict_g.reasons)})
                continue
        text = clean_memory_text(raw_text)
        if len(text) > MAX_ENTRY_CHARS:
            text = text[:MAX_ENTRY_CHARS - 1] + "…"
        if not text:
            rejected.append({"text": raw_text, "reason": "清洗后为空"})
            continue
        gist = clean_gist(raw_gist or text)
        verdict_c = scan_memory_text(text)
        if not verdict_c.ok or (gist and not scan_memory_text(gist).ok):
            rejected.append({"text": raw_text, "reason": "清洗后安检未过"})
            continue
        if kind not in model.KINDS:
            kind = "fact"
        if is_duplicate(text, existing_texts + [a["text"] for a in accepted]):
            rejected.append({"text": text, "reason": "重复"})
            continue
        accepted.append({"text": text, "kind": kind, "gist": gist})
    entries = [
        model_entry(a["text"], a["kind"], a["gist"], today)
        for a in accepted
    ]
    return {"accepted": entries, "rejected": rejected, "persona_hits": persona_hits}


def model_entry(text: str, kind: str, gist: str, today: str):
    """构造一条新条目。"""
    return MemoryEntry(
        text=text, kind=kind, created=today, last=today, n=0,
        s=model.INITIAL_STABILITY, gist=gist,
    )


def make_correction_entry(user_text: str, now=None):
    """纠正即时入库用：清洗 + 去除口头引子 + 生成 gist（不调模型）。"""
    today = model.today_str(now)
    text = correction_text(user_text)
    if not text:
        return None
    if len(text) > MAX_ENTRY_CHARS:
        text = text[:MAX_ENTRY_CHARS - 1] + "…"
    if not scan_memory_text(text).ok:
        return None
    return MemoryEntry(
        text=text, kind="correction", created=today, last=today, n=0,
        s=model.INITIAL_STABILITY, gist=clean_gist(text),
    )


def extract(complete, role_name: str, dialogue: str, existing_entries=None,
            now=None) -> dict:
    """一次抽取：``complete(messages) -> str`` 由调用方提供（可能抛异常）。"""
    raw = complete(build_extract_messages(role_name, dialogue))
    items = parse_extraction(raw)
    if items is None:
        LOG.warning("抽取结果不是可解析的 JSON 数组，已忽略：%r", str(raw)[:120])
        return {"accepted": [], "rejected": [], "persona_hits": 0, "parse_ok": False}
    result = curate_items(items, existing_entries, now)
    result["parse_ok"] = True
    return result


# ---------------------------------------------------------------------------
# 四、巩固时的合并 + 护栏（§2.2 ② / §4.7 ③）
# ---------------------------------------------------------------------------
def build_merge_messages(role_name: str, entries) -> list[dict]:
    lines = []
    for i, e in enumerate(entries, 1):
        lines.append(f"[{i}] ({e.kind}) {e.text}")
    system = (
        f"你是{role_name}。下面每一条都是你记得的事。请把它们合并成更短、更少的条目：\n"
        "- 同一件事只留一条，意思重复的合并，删掉不重要的细节；\n"
        "- 必须优先保留 identity（身份）、correction（纠正）、pref（偏好）这三类的内容；\n"
        "- 每条仍然要写清是谁、做了什么、有什么约定；\n"
        "- 每条用简短的中文写，像你自己留下的印象；\n"
        "kind 只能是 fact / pref / promise / episode / correction / identity 之一；\n"
        "gist 是不超过 15 个汉字的简略说法。\n"
        "只输出 JSON 数组，不要解释。每项形如 "
        '{"text": "……", "kind": "fact", "gist": "……"}。'
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n".join(lines)},
    ]


def validate_merge(old_entries, raw: str, now=None) -> list | None:
    """合并护栏：**严格更小 + 可解析 + 过安检**，三者都满足才返回新条目，否则 ``None``。

    另外两条保守约束：模型输出里只要有任意一条被拒（安检 / 人设 / 空条目）就整体不提交；
    原文里出现过的 identity / correction 类别必须在结果里仍有保留（优先保留身份、纠正、偏好）。
    """
    old = list(old_entries or ())
    if not old:
        return None
    items = parse_extraction(raw)
    if not items:
        return None
    result = curate_items(items, [], now)
    if result["rejected"] or result["persona_hits"]:
        return None
    new_entries = result["accepted"]
    if not new_entries:
        return None
    old_total = sum(len(clean_memory_text(e.text)) for e in old)
    new_total = sum(len(clean_memory_text(e.text)) for e in new_entries)
    if new_total >= old_total:          # 必须严格更小
        return None
    # 身份 / 纠正类不能因为合并而整类消失
    old_immune = {e.kind for e in old if e.kind in model.IMMUNE_KINDS}
    new_kinds = {e.kind for e in new_entries}
    if old_immune - new_kinds:
        return None
    # 元数据从旧条目继承最「不亏」的一份：最早的创建日、最晚的提取、最大 n / s
    created = min(e.created for e in old)
    last = max(e.last for e in old)
    n = max(int(e.n or 0) for e in old)
    s = max(float(e.s or model.INITIAL_STABILITY) for e in old)
    old_ids = [e.id for e in old]
    for e in new_entries:
        e.created = created
        e.last = last
        e.n = n
        e.s = s
        e.id = new_id(e.text)
        # 2026-12-19（整理方案 §6.6）：记下被合并掉的旧 id —— 知识卡证据靠它解析到新条目
        e.merged_from = list(old_ids)
    return new_entries


def match_merged(old_entries, new_entries) -> dict:
    """合并后旧 id → 新 id 的映射（按 bigram Jaccard 最近的归并；实在不像就归第一条）。"""
    old = list(old_entries or ())
    new = list(new_entries or ())
    if not old or not new:
        return {}
    mapping: dict[str, str] = {}
    for e in old:
        best_j = -1.0
        best_id = new[0].id
        for ne in new:
            j = _jaccard_text(e.text, ne.text)
            if j > best_j:
                best_j = j
                best_id = ne.id
        mapping[e.id] = best_id
    return mapping


def _jaccard_text(a: str, b: str) -> float:
    ga = _bigrams(a)
    gb = _bigrams(b)
    union = ga | gb
    return (len(ga & gb) / len(union)) if union else 0.0


def merge_entries(complete, role_name: str, entries, now=None) -> list | None:
    """调用模型合并；护栏不通过 / 调用失败都返回 ``None``（调用方保持原样）。"""
    try:
        raw = complete(build_merge_messages(role_name, entries))
    except Exception:  # noqa: BLE001
        LOG.warning("合并请求失败，保持原记忆不变", exc_info=True)
        return None
    return validate_merge(entries, raw, now)


def compose_dialogue(turns, role_name: str) -> str:
    """把待处理的若干轮对话拼成给抽取提示用的纯文本。"""
    lines: list[str] = []
    for t in turns or ():
        user = str(t.get("user") or "").strip()
        assistant = str(t.get("assistant") or "").strip()
        record = str(t.get("record") or "").strip()
        if user:
            lines.append("老师：" + user)
        if assistant:
            lines.append(f"{role_name}：" + assistant)
        if record:
            # 手部操作（2026-12-18）：这一轮她帮忙操作电脑的记录（方案 §9）——
            # 和对话一起交给记忆整理，不另外落盘、不走日志。
            lines.append(record)
    return "\n".join(lines)


__all__ = [
    "CORRECTION_TARGET_THRESHOLD", "DUP_JACCARD", "MAX_ENTRY_CHARS", "STORE_CHAR_BUDGET",
    "_PERSONA_HINT",
    "build_extract_messages", "build_merge_messages", "classify_correction",
    "compose_dialogue", "correction_text", "curate_items", "detect_correction",
    "extract", "find_correction_target", "is_confirmation", "is_duplicate",
    "is_persona_request", "make_correction_entry", "match_merged", "merge_entries",
    "names_target", "parse_extraction", "validate_merge",
]
