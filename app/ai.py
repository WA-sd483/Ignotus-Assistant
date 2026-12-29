"""AI 对话（想）：封装 OpenAI 兼容接口，返回中文+日语双语回复。

任何一个 API 条目都可以自带「接口地址 + 模型名」，
因此同一个程序可以接 DeepSeek、通义、Kimi、智谱、本地 Ollama 等任意 OpenAI 兼容服务。
"""
import re

from openai import OpenAI

from .web_guard import normalize_base_url
from .vision import (IMAGE_UNTRUSTED_HINT, LOOK_MARK, LOOK_SCREEN_HINT,
                     VISION_FOLLOWUP_HINT)
# ★手部操作（2026-12-18）：两类标记「【看窗口】」「【操作】」与给模型的提示
from .hands import protocol as hands_protocol
from .hands.protocol import HANDS_HINT

# 默认端点统一在 config.py 里定义（DeepSeek：模型名 deepseek-flash）
from .config import DEFAULT_BASE_URL, DEFAULT_MODEL  # noqa: E402
from .logging_setup import get_logger  # noqa: E402

# 本模块的 logger（`rev63` 起：整条流没有日语时要留痕，否则这类模型违规**零痕迹**）。
LOG = get_logger("ai")

def _marker_allowed(kind: str, hands_active: bool, learn_active: bool,
                    trigger_active: bool = False) -> bool:
    """标记是否属于本轮开启的通道（学习类标记与「手」解耦，2026-12-21）。

    ★2026-12-22（v0.12.0）：语义触发类标记（【执行口令】/【执行功能】）只在
    `trigger_active`（注入了封闭已学口令表的那一轮）才认。
    """
    if kind in hands_protocol.TRIGGER_KINDS:
        return bool(trigger_active)
    if kind in hands_protocol.LEARN_KINDS:
        return bool(learn_active)
    return bool(hands_active)


# 兼容旧引用
BASE_URL = DEFAULT_BASE_URL
MODEL = DEFAULT_MODEL

# 网络请求上限：SDK 自己的默认超时很长，后台线程一旦碰上黑洞代理会长期占着一轮回复。
# 60s 足够普通闲聊；流式生成的总时长另由“是否还在吐字”决定，读超时只针对无数据。
API_TIMEOUT = 60.0
API_MAX_RETRIES = 1
# 「日语不合规时补请求几次」（`rev65`）：加上最初那次流式，**共三次输出**。
# ★为什么是 2：用户口径 —— 「最多重新输出两次（共三次），三次都失败后再采用不出声 +
#   界面提示」。实现在 `chat_stream` 收尾（`_JA_RETRY_LIMIT`）。
_JA_RETRY_LIMIT = 2

MAX_TOKENS = 2048  # 必须同时覆盖「推理思考 token + 中文 + 日语」；320 太小，思考就吃光预算


# ★原 `load_persona(path)` 已于 2026-09-30 晚**删除**：人设的载体从「文件路径」改成
#   「文本本身」（「设定卡」可切换，见 `config.resolve_persona_text`），取值入口**只剩那一个**
#   —— 本模块统一**收下已经组装好的 persona 字符串**（`_build_messages` 的第一个参数），
#   不负责"人设从哪来"。★别再在这里加一个读文件的函数：两份读法必然漂移。

# 双语标签与间隔符。persona 要求「日语在前、中文在后」，但解析必须两个顺序都能吃下
# （模型偶尔会按旧习惯把中文写在前面；写死顺序会静默把中文送进日语语音模型）。
_LABEL_ZH = r"(?:中文|汉语)"
_LABEL_JA = r"(?:日语|日文|日本語|Japanese|ja)"
_RE_ZH_LABEL = re.compile(rf"{_LABEL_ZH}\s*[:：]\s*")
_RE_JA_LABEL = re.compile(rf"{_LABEL_JA}\s*[:：]\s*", re.I)
# 段首（允许前导空白）的标签
_RE_ZH_FIRST = re.compile(rf"^{_LABEL_ZH}\s*[:：]\s*")
_RE_JA_FIRST = re.compile(rf"^{_LABEL_JA}\s*[:：]\s*", re.I)
# 「标签只打到一半」（流式刚好停在「日」「中文：」这种位置）——此时先当正文为空
_RE_JA_LABEL_PARTIAL = re.compile(rf"^\s*(?:日|{_LABEL_JA})?\s*[:：]?\s*$", re.I)
_RE_ZH_LABEL_PARTIAL = re.compile(rf"^\s*(?:中|{_LABEL_ZH})?\s*[:：]?\s*$")
# 日语段与中文段的分界：间隔符，或（模型漏写间隔符时的）**下一段的标签**。
# 分界标志随「谁在前」而不同：日语在前的回复以「中文：」开头下一段，反之亦然。
_RE_BOUNDARY_JA_FIRST = re.compile(rf"\|\|\||{_LABEL_ZH}\s*[:：]")
_RE_BOUNDARY_ZH_FIRST = re.compile(rf"\|\|\||{_LABEL_JA}\s*[:：]", re.I)
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
# ★★2026-09-30：语言判据从「假名」细化成「**平假名**」（`_has_hiragana`）。
#   片假名**不能**当"这是日语"的证据 —— 中文回复里会正经出现片假名站名
#   （ビリビリ / ピクシブ / ティックトック…，人设明确要求专有名词用日文写法）。
#   拿 `_has_kana` 判的后果：**整句中文被误判成"只有日语一段"** ⇒ 界面拿不到中文
#   （弹「缺少中文版本」＝用户报的「打开B站时无中文输出」），静音模式下更会把中文
#   当日语送去合成。平假名**只出现在日语里**（中文不会有），所以判据换成它。
#   代价：全是片假名、又没写「日语：」标签的一整段（如单喊「ビリビリ。」）会被当成
#   中文 —— 罕见，且比"中文回复整个丢掉"轻得多。旧名 `_has_kana` 保留（测试在用）。
_HIRAGANA_RE = re.compile(r"[\u3040-\u309f]")


def _has_kana(text: str) -> bool:
    """含平假名 / 片假名 → 判定为日语（没有标签时用来兜底判定语言）。"""
    return bool(_KANA_RE.search(text or ""))


def _has_hiragana(text: str) -> bool:
    """含**平假名** → 判定为日语。★语言判据的统一入口（2026-09-30 起，见 `_HIRAGANA_RE`）。

    为什么不用 `_has_kana`（含片假名）：中文回复里会出现片假名站名（ビリビリ 等），
    用它判会把中文误判成日语 ⇒ 中文被丢掉（「缺少中文版本」）或送错合成语言。
    平假名是日语独有的（中文没有），所以「有平假名 ⇒ 日语」这条**单向**判据是安全的；
    反向（"没平假名 ⇒ 一定不是日语"）对纯片假名 / 纯汉字段不成立，取舍见 `_HIRAGANA_RE`。
    """
    return bool(_HIRAGANA_RE.search(text or ""))


# ★★2026-10-08 第二十一批 `rev65`：「这份文本能不能当日语送去合成」的**唯一判据**。
#   真机 bug「合成出的语音没有实际意义（不是日语）」：模型把**中文**写进了「日语：」那一槽
#   （`日语：爱丽丝喜欢和老师一起玩的游戏哦。…|||中文：…`），而闸门原来是
#   「有平假名 **或** 段首写着『日语：』就放行」—— 标签是模型自己写的，写了就一定放行
#   ⇒ 30 字中文被送进日语克隆模型，GPT-SoVITS 的日语前端读不了简体 ⇒ 只合成出 1.18s 怪音。
#   ⇒ 判据改成**只看文本本身**：有平假名 ⇒ 日语；没有则只有**极短**
#   （≤ `_JA_SHORT_EXEMPT_CHARS` 字）才豁免（「はい！」「アイス」这种短到不可能是一句中文的）。
#   ★为什么不能用片假名当判据：中文回复里会正经出现片假名站名（ビリビリ / ピクシブ，见
#     `_HIRAGANA_RE` 的注释）⇒ 片假名只能靠「短」这条豁免放行。
#   ★三处共用同一份判据：`chat_stream.pump`（流式放行）/ `main.py`（收尾与非流式两条路）/
#     `tts.synthesize`（最后一道防线）。**任何一处都不许再写第二份判据。**
_JA_SHORT_EXEMPT_CHARS = 4


def ja_usable(text: str) -> bool:
    """这份文本能不能当日语送去合成（语言闸门）。

    有平假名 ⇒ 是日语（平假名只在日语里出现，见 `_has_hiragana`）；
    否则只有 ≤ `_JA_SHORT_EXEMPT_CHARS` 字（去掉空白 / 换行后）才豁免 —— 兜住「はい！」
    这类极短句，同时把「整句中文」（真机实测 15~31 字）挡在门外。
    """
    s = (text or "").replace("\n", "").replace(" ", "").replace("\u3000", "").strip()
    if not s:
        return False
    if _has_hiragana(s):
        return True
    return len(s) <= _JA_SHORT_EXEMPT_CHARS


def _strip_label(text: str, which: str) -> str:
    """去掉开头的「中文：」/「日语：」标签（正则全量版，用于已完整的文本）。"""
    pat = _RE_ZH_LABEL if which == "zh" else _RE_JA_LABEL
    return pat.sub("", (text or "").strip(), count=1).strip()


def _strip_prefix_label(text: str, which: str) -> str:
    """流式版：去掉段首标签；**标签还没打完时返回空串**（别把「日」当成正文）。

    用 startswith 语义而不是 `re.sub(...count=1)`：流式每一帧都会重算，
    必须在「标签只到一半」时稳住不动，否则标签的首字会被当成台词送到 TTS。
    """
    s = (text or "").lstrip()
    pat = _RE_ZH_FIRST if which == "zh" else _RE_JA_FIRST
    m = pat.match(s)
    if m:
        return s[m.end():]
    partial = _RE_ZH_LABEL_PARTIAL if which == "zh" else _RE_JA_LABEL_PARTIAL
    if partial.match(s):
        return ""
    return s


def _split_zh_ja_pair(left: str, right: str) -> tuple[str, str]:
    """把间隔符两侧判成 (中文, 日语)。

    先看「哪一侧带标签」；两侧都没标签时用「含不含假名」兜底
    （日语必然含假名，中文基本不含）—— 这样"日语在前"和"中文在前"都吃得下。
    """
    left = (left or "").strip()
    right = (right or "").strip()
    if _RE_ZH_FIRST.match(left):
        return _strip_label(left, "zh"), _strip_label(right, "ja")
    if _RE_JA_FIRST.match(left):
        return _strip_label(right, "zh"), _strip_label(left, "ja")
    if _has_hiragana(right) and not _has_hiragana(left):
        return left, right
    if _has_hiragana(left) and not _has_hiragana(right):
        return right, left
    return left, right  # 实在分不出来：按旧约定「中文在前」处理


def _has_label(text: str, which: str) -> bool:
    """整段里出现过「日语：」/「中文：」标签吗（用来兜底判语言，见 `_parse_zh_ja`）。"""
    pat = _RE_ZH_LABEL if which == "zh" else _RE_JA_LABEL
    return bool(pat.search(text or ""))


def _fold_pipes(text: str) -> str:
    """把**同一语言内部**残留的 `|||` 折成换行、并剪掉首尾的孤立刻线。

    模型偶尔把「同语言的各段」也用间隔符连起来（`日语：A|||B|||中文：…`）：那些 `|||`
    不是语言分界，但会原样显示进聊天气泡、也会被送进 TTS（日语模型念不了 `|`）⇒ 必须消掉。
    （语言分界那一个已经被 `_lang_boundary` 切走了，剩下的都是**语言内部**的。）
    """
    t = re.sub(r"\s*\|\|\|\s*", "\n", text or "")
    return t.strip().strip("|").strip()


def _strip_line_labels(text: str, which: str) -> str:
    """去掉**每一行行首**的语言标签（模型偶尔逐行都写一遍「日语：」）。

    ★标签绝不能进 TTS（`tts._preprocess_ja_text` 不认它，会当成汉字念出来），
      也不该显示到气泡里。只有**行首**才算标签 —— 正文里出现「日语：」三个字不算。
    """
    pat = _RE_ZH_LABEL if which == "zh" else _RE_JA_LABEL
    out = []
    for ln in (text or "").split("\n"):
        s = ln.lstrip()
        m = pat.match(s)
        out.append(s[m.end():] if m else ln)
    return "\n".join(out)


def _reclaim_labeled_lines(ja: str, zh: str) -> tuple[str, str]:
    """把**跑错边**的「带标签的行」搬回它自己那一边。

    模型偶尔把两种语言**交替**写（`日语：A|||中文：B|||日语：C|||中文：D`）：后半句日语
    `C` 会落在中文侧（于是既不会出声、还会连标签一起显示出来）。带**日语标签**的行不可能
    是中文、带**中文标签**的行也不可能是日语 ⇒ 按标签无歧义地搬回去（没有标签的行不动）。
    ★必须在 `_fold_pipes` **之后**做：那时每一段才是独立的一行。
    """
    def _split(text, label_pat):
        keep, moved = [], []
        for ln in (text or "").split("\n"):
            m = label_pat.match(ln.lstrip())
            if m:
                moved.append(ln.lstrip()[m.end():])
            else:
                keep.append(ln)
        return "\n".join(keep).strip(), moved

    ja_keep, ja_moved = _split(ja, _RE_ZH_LABEL)   # 日语侧里带**中文**标签的行 → 搬去中文侧
    zh_keep, zh_moved = _split(zh, _RE_JA_LABEL)   # 中文侧里带**日语**标签的行 → 搬去日语侧
    ja2 = "\n".join([p for p in [ja_keep] + zh_moved if p])
    zh2 = "\n".join([p for p in [zh_keep] + ja_moved if p])
    return ja2, zh2


def _lang_boundary(text: str, order: str, streaming: bool = False) -> int | None:
    """语言分界的**起点下标**（`None` = 还没出现）。

    ★★2026-10-08 第十九批 `rev63`（真机 bug「日语语音输出不完整」）：分界**不能只看
      第一个 `|||`** —— 人设要求「日语在前、一个 `|||`、中文在后」，而 `_SPLIT_REPLY_HINT`
      又让模型把**同一语言的各段**分开写，模型实测会把 `|||` 写在**日语各段之间**
      （`日语：A|||B|||中文：C`）：只认第一个 `|||` 会把 B 那半句日语整段丢掉
      （而且它还会漏进中文侧）。判据改成看**分界之后那一段是谁**：
        - 「**另一种语言**的标签」⇒ 一定是分界（标签才是语言的标志）；
        - `|||` ⇒ 看它**后面**第一个非空字符：`ja_first` 后面还有假名 ⇒ 那是日语内部的
          分段符（继续往后找）；后面没有假名 ⇒ 才是分界。`zh_first` 反过来。

    ★★2026-10-08 第二十批 `rev64`（真机 bug「每次打开软件后的**初次唤醒**，合成的语音只念了
      第一句」）：上面那条「后面没有假名 ⇒ 分界」是**否定判据**，在**半截文本**上会误判 ——
      流式下 `after` 往往只到第一个字（`日语：A|||今日は…|||中文：C` 在第一个 `|||` 后面
      先到的是 `今` 这种**汉字**）⇒ 被当成「后面没有假名 ⇒ 这就是语言分界」⇒ 日语只剩前半句，
      而界面用的是收尾时的完整解析（正确）⇒ 现象正是「文字三段、语音只有一句」。
      ⇒ `streaming=True`（`chat_stream.pump` 的**逐帧**调用）时**只认正向判据**（另一种语言的
      标签 / 后面已经出现平假名），否定判据一律先返回 `None`、继续往后等；收尾那次调用
      （`pump(final=True)` / `_parse_zh_ja`）文本已完整，才允许用它兜底。
    """
    other_label = _RE_ZH_LABEL if order == "ja_first" else _RE_JA_LABEL
    m = other_label.search(text or "")
    if m is not None:
        return m.start()
    other_is_ja = order == "zh_first"      # 分界之后那一段该是日语吗
    for pm in re.finditer(r"\|\|\|", text or ""):
        after = text[pm.end():].lstrip()
        if not after:
            continue        # 后面还没收到（或只剩空白）⇒ 还判不了，等下一个字
        if _has_hiragana(after) == other_is_ja:
            if streaming and not other_is_ja:
                # ★★`rev64`：这一支是**否定判据**（`after` 里没假名 ⇒ 当作中文）—— 流式下
                #   `after` 只有半截（日语那句的下一个字还没到）⇒ 现在认就是错的。
                #   继续往后找：真正的分界要么带「中文：」标签、要么等收尾那次调用再认。
                continue
            return pm.start()
    return None


def _parse_zh_ja(text: str) -> tuple[str, str]:
    """从 AI 回复中提取中文和日语。

    优先按间隔符 `|||` 分割，取日语那一侧交给 TTS（确保 TTS 只用纯日语合成，
    避免把中日混合文本送进语音模型产生"胡言乱语"）。**顺序不固定**：
    persona 现在是「日语：xxx|||中文：yyy」，但旧格式「中文：xxx|||日语：yyy」
    以及漏写间隔符的退化情形都要能解析出来。

    仍失败则日语置空（不合成，宁缺毋滥），由调用方用中文兜底。
    """
    text = text or ""
    # ★第一顺位：与流式路径**同一套**分界（`_lang_boundary`）——否则同一条回复在
    #   「流式」与「非流式回退」两条路上会被切得不一样（模型把 `|||` 写进同语言各段之间时，
    #   旧写法「按第一个 `|||` 切」会把后半句日语丢掉，见 `_lang_boundary` 的注释）。
    _order = detect_order(text)
    if _has_label(text, "zh") or _has_label(text, "ja") or "|||" in text:
        _ja, _zh, _closed = _stream_regions(text, _order)
        if _zh and _ja:
            return _zh, _ja
    if "|||" in text:
        left, right = text.split("|||", 1)
        zh, ja = _split_zh_ja_pair(left, right)
        if zh and ja:
            return zh, ja
    # 兜底：没有间隔符（旧格式，或模型漏写）——按标签匹配，两个顺序都试
    m = re.search(rf"{_LABEL_JA}\s*[:：]\s*(.*?)\s*{_LABEL_ZH}\s*[:：]\s*(.*)", text, re.S | re.I)
    if m and m.group(1).strip() and m.group(2).strip():
        return m.group(2).strip(), m.group(1).strip()
    m = re.search(rf"{_LABEL_ZH}\s*[:：]\s*(.*?)\s*{_LABEL_JA}\s*[:：]\s*(.*)", text, re.S | re.I)
    if m and m.group(1).strip() and m.group(2).strip():
        return m.group(1).strip(), m.group(2).strip()
    # 解析失败。若通篇没有中文标签却满是假名，那其实是**只有日语一段**
    # （模型漏写了中文）—— 别把它当中文返回，否则界面会把日语显示出来。
    if not _RE_ZH_LABEL.search(text) and _has_hiragana(text):
        return "", _strip_label(text, "ja")
    # 否则整体当中文，日语置空（避免把中日混合文本送进语音模型）
    return _strip_label(text, "zh"), ""


def split_sentences(text: str) -> list[str]:
    """按句末标点切句（**保留标点**、丢掉空句）。

    保留标点很重要：TTS 靠标点决定停顿和语调，去掉会让句子读起来一截一截的。
    （当前回复走「整段合成」不再需要它；保留为通用文本工具，供日后按需使用。）
    """
    text = (text or "").strip()
    if not text:
        return []
    return [s.strip() for s in re.split(r"(?<=[。！？!?…])", text) if s.strip()]


def detect_order(raw: str) -> str:
    """看回复开头判定「谁在前」（`"ja_first"` / `"zh_first"`），默认日语在前。

    只在开头认一次标签：中途出现的「中文：」字样不算数（正文里可能正好有这仨字）。
    """
    if _RE_ZH_FIRST.match(raw.lstrip()):
        return "zh_first"
    return "ja_first"


def _stream_regions(raw: str, order: str = "ja_first",
                    streaming: bool = False) -> tuple[str, str, bool]:
    """把「当前已收到的文本」切成 (日语段, 中文段, 是否已到分界)。

    流式每一步都会重算，所以必须容忍半截文本：标签只打了一半时对应段返回空串
    （宁可先不显示，也不要把标签的半个字当台词）；间隔符只到一半时 `rstrip("|")`。

    ★分界怎么找**统一交给 `_lang_boundary`**（语言标签优先 / `|||` 要看清后面是谁）——
      绝不能再退回「第一个 `|||` 就是分界」：那正是「日语只剩前半句」的成因（见该函数注释）。
    """
    m = _lang_boundary(raw, order, streaming)
    if m is None:
        head, tail, closed = raw, "", False
    else:
        # 分界是标签：标签本身留给下面的 `_strip_prefix_label` 吃（它连冒号一起管）；
        # 分界是 `|||`：把这三个字符一起切掉。
        end = m + 3 if raw.startswith("|||", m) else m
        head, tail, closed = raw[:m], raw[end:], True
    if order == "zh_first":
        # 中文在前的回复：head 是中文段、tail 是日语段
        zh = _strip_prefix_label(head, "zh")
        ja = _strip_prefix_label(tail, "ja")
    else:
        ja = _strip_prefix_label(head, "ja")
        zh = _strip_prefix_label(tail, "zh")
        if not _has_hiragana(ja) and _has_hiragana(zh) and not _RE_JA_FIRST.match(head.lstrip()):
            # 没有任何标签时按假名兜底：日语那侧连一个假名都没有、另一侧有 → 其实反了
            ja, zh = zh, ja
    if not closed:
        # 间隔符可能只收到一半（`|` / `||`），别把它显示出来
        ja, zh = ja.rstrip("|"), zh.rstrip("|")
    # 同一语言**内部**残留的 `|||`（模型把各段也用间隔符连了）折成换行，
    # 并逐行清掉重复的语言标签 —— 两样都不能漏给界面与 TTS（见上面两个函数的注释）。
    ja_r = _strip_line_labels(_fold_pipes(ja), "ja")
    zh_r = _strip_line_labels(_fold_pipes(zh), "zh")
    # 最后一道：两种语言**交替**写时，跑错边的行按标签搬回来（见该函数注释）
    ja_r, zh_r = _reclaim_labeled_lines(ja_r, zh_r)
    return ja_r, zh_r, closed


def resolve_endpoint(api) -> tuple[str, str, str]:
    """把 API 配置解析成 (api_key, base_url, model)。

    api 既可以是 config 里的条目 dict（含 api_key/base_url/model），
    也可以直接是字符串形式的 api_key（向后兼容旧调用）。
    未填 base_url/model 时回退到 DeepSeek 默认值。
    """
    if isinstance(api, dict):
        key = str(api.get("api_key", "") or "")
        base = normalize_base_url(api.get("base_url", ""), DEFAULT_BASE_URL)
        model = str(api.get("model", "") or "").strip() or DEFAULT_MODEL
        return key, base, model
    return str(api or ""), DEFAULT_BASE_URL, DEFAULT_MODEL


def _make_client(api_key: str, base_url: str) -> OpenAI:
    """统一构造 SDK 客户端，把超时 / 重试次数收在一处。"""
    return OpenAI(api_key=api_key, base_url=base_url,
                  timeout=API_TIMEOUT, max_retries=API_MAX_RETRIES)


def _thinking_disabled_kwargs(base_url: str) -> dict:
    """对 DeepSeek 端点显式关闭「思考模式」。

    DeepSeek 新模型（如 deepseek-flash / V4-Flash）默认开启思考：思考 token 计入
    max_tokens 输出预算，会把预算吃光 → 正文为空、或日语（排在末尾）被截断，
    表现为「聊天界面中文完整、但克隆语音只念一半」甚至「AI 没回复」。
    角色扮演闲聊并不需要思考，关闭后响应更快、更省 token。

    其它 OpenAI 兼容服务（Kimi/通义/Ollama 等）不认该参数，故只对 deepseek 端点启用。
    """
    if "deepseek" in (base_url or "").lower():
        return {"extra_body": {"thinking": {"type": "disabled"}}}
    return {}


def _usage_kwargs(base_url: str) -> dict:
    """流式请求里**要求把用量也返回**（只对 DeepSeek 端点加）。

    非流式响应本来就带 `usage`；`stream=True` 时 OpenAI 协议**默认不发** —— 必须显式要
    `stream_options.include_usage`（此时最后一帧 `choices` 为空、只带 `usage`）。
    ★它只改变**响应的形状**，不延长生成、也不额外耗 token（用户 2026-09-21 的口径：
    对 token 消耗没影响才做）。其它 OpenAI 兼容服务不一定认这个参数，故与
    `_thinking_disabled_kwargs` 同一判据，只对 deepseek 端点启用。
    """
    if "deepseek" in (base_url or "").lower():
        return {"stream_options": {"include_usage": True}}
    return {}


# ---- 用量出口（二十三改）----
# **默认 None = 完全零副作用**：冒烟测试与其它调用方原样不受影响。
# 主程序（`main.py`）把它接到 `app.stats.record_tokens`，「今日 Token 用量」就自己累计起来了。
# ★读的是**本来就会返回**的字段 ⇒ 不发新请求、不额外耗 token。
_USAGE_SINK = None


def set_usage_sink(fn):
    """设置「一次对话用掉多少 token」的出口（参数 = `int` total_tokens）；`None` = 关掉。"""
    global _USAGE_SINK
    _USAGE_SINK = fn


def _report_usage(total):
    """把一次请求的 `usage.total_tokens` 交出去。★出口出错绝不许把对话带崩。"""
    if _USAGE_SINK is None or total is None:
        return
    try:
        n = int(total)
    except (TypeError, ValueError):
        return
    if n <= 0:
        return
    try:
        _USAGE_SINK(n)
    except Exception:  # noqa: BLE001
        LOG.debug("用量回调失败已忽略", exc_info=True)


def _usage_of(resp):
    """从响应（或流的某一帧）里取 `usage.total_tokens`；没有 ⇒ `None`。"""
    usage = getattr(resp, "usage", None)
    if usage is None:
        return None
    return getattr(usage, "total_tokens", None)


_ACTION_RESULT_HINT = (
    "[系统提示] 系统返回的执行结果如下：{result}\n"
    "请据此自然地告知用户（保持你的人设、口癖和语气）。"
    "注意：以「[已排程]」开头表示操作尚未执行、正在倒计时等待，"
    "要提醒用户可以说「取消」来中止；以「[权限拦截]」开头表示操作被安全设置"
    "拒绝、没有执行，请如实说明原因，不要假装已经完成；"
    "以「[将执行]」开头表示系统**马上就会执行**这个操作（与你这句回复同时进行），"
    "请用你的语气确认你这就去做，**不要**说你做不到、也不要说你不清楚。"
    "★同一件事每次都要换一种自然说法：不要连续几轮用相同的开场、口头禅或句式。"
)

# 静音模式（`zh_only=True`）：本轮只要中文。
#
# 放在**最后一条 system**（紧挨用户消息）：人设要求双语、格式规则也写双语，而历史里
# 全是双语样例 —— 靠「最近的一条指令」才压得住。用词要显式否定（不要日语 / 不要标签 /
# 不要间隔符），只说「用中文」模型仍可能按人设补一段日语。
#
# ★ 还必须同时给**篇幅**：平时中文是「日语那一句的翻译」，长度被日语**锚住**；
#   一旦只说「只输出中文」，锚就没了，模型会自由展开。实测（真实 DeepSeek，
#   6 个用例 × 多轮，`tools/_mute_len_probe*.py` 跑完即删）：
#
#     | 提示词 | 平均字数 | 最大 |
#     |---|---|---|
#     | 平时（双语，只看中文那半） | 21.5 | 44 |
#     | 旧提示（只说「只输出中文」） | **53.5** | **105**（约 2.5 倍）|
#     | 本提示 | **22.4** | **38** |
#
#   用户的要求就是「控制在与平时相当」。所以这里明写「先在心里按平时的格式想好、
#   只输出中文那一半」+ 一个字数区间。**字数区间只属于这个模式**，不写进人设 ——
#   人设必须保持「不限长」（`smoke_api` 有反向断言钉着），否则会静默把语速拖慢。
_MUTE_MODE_HINT = (
    "[静音模式已开启] 本轮**只输出中文**：不要输出日语，不要写「日语：」「中文：」"
    "这类标签，也不要用 ||| 间隔符。\n"
    "写法：先在心里像平时一样用日语组织好这一句，然后**只输出它的中文翻译**。"
    "平时中文通常 20 字上下、最多 40 字 —— 保持这个篇幅，"
    "不要因为省掉日语就把内容展开、补充解释或罗列。"
)

# 分段回复（2026-10-08，第十七批 `rev61`）：**只在「分段回复」开关开着时**追加。
# ★与 `_MUTE_MODE_HINT` 同类（临时 system，不进人设）—— 人设必须保持「不限长」口径
#   （`smoke_api` 有反向断言钉着），**绝不许**把这条写进 `persona/*.md`。
# ★为什么「分不分、分几段」交给**模型**判：截点虽然只落在句子边界，但「该选哪几个边界」
#   是语用判断（`愛麗絲要出發了。請祝愛麗絲好運` 不切、`那個，其實` 却独立成条），
#   程序判不出来。程序只做两件事：**给格式**（这条提示）与**按换行切**（`split_reply.py`）。
#   ⇒ 无换行 = 单段 = 与改动前逐位一致（天然兼容旧行为）。
# ★★2026-10-08 第二十批 `rev64`（用户真机报「开了分段回复后，中文总字数明显超出 40 字」，
#   设定卡用的是「局内聊天记录统计」那一项）：这条提示补**总长度**硬约束 —— **分段不改变
#   长度**（中文整轮 ≤ 40 字、平时 20 字上下，与 `_MUTE_MODE_HINT` 同一档标定），并加一个
#   **两段**的示例（首轮历史为空时，模型最容易把 `|||` 写进同一语言各段之间）。
_SPLIT_REPLY_HINT = (
    "[分段回复] 这一轮允许把话**分成几步**说（像真人一条条发消息），但**总长度不变**："
    "中文**整轮不超过 40 字**（平时 20 字上下）—— 分段只是把同样多的话换个节奏说出来，"
    "**不要因为能分几段就把话变多、展开、补充解释或罗列**。\n"
    "想分的时候，就把日语与中文**各自按换行分成 1~3 段**：日语那几段在前（每段一行）、"
    "写完日语再写**一个** ||| 把两种语言隔开、中文那几段在后（每段一行），"
    "两种语言的**段数与顺序一一对应**。\n"
    "★||| **全篇只能出现一次**、只用来分隔日语与中文：**同一语言内部要分段只用换行，"
    "段与段之间绝对不要再写 |||**（写成 `日语：A|||B|||中文：C` 会让程序把 B 当成中文，"
    "日语语音就只剩前半句）。\n"
    "★不要为了分条而分条：一口气能说完的，就照旧写成一段（不写换行）。\n"
    "例子（**只示范两段的形状**，不要照抄内容）——\n"
    "日语：今日も一緒に遊ぼうね。\n新しいクエスト、楽しみにしてるよ。|||中文：今天也一起玩吧。\n新任务，我很期待哦。"
)


def _build_messages(persona: str, history: list[dict], user_text: str,
                    action_result: str | None = None, zh_only: bool = False,
                    split_reply: bool = True,
                    memory_block: str | None = None,
                    images: list[str] | None = None,
                    look_enabled: bool = False,
                    vision_followup: bool = False,
                    hands_hint: bool = False,
                    hands_context: str | None = None) -> list[dict]:
    """组装 messages（流式 / 非流式共用，避免两条路径的提示词走偏）。

    注意：调用方（`main.py::_ask_ai`）**已经把本轮用户消息塞进 `history`** 了
    （历史要留给下一轮），所以这里要判断一次、不要重复追加 ——
    否则模型会看到同一句话出现两遍，白烧 token 还可能带偏语气。

    `zh_only=True`（静音模式）会在用户消息**之前**追加一条 system，要求本轮只出中文。
    `split_reply=True`（2026-12-04 起固定开启）再追加一条 system，告诉模型**可以**用换行
    把这一轮分成 1~3 段（分不分、分几段由模型自己判断，见 `_SPLIT_REPLY_HINT`）。

    `memory_block`（2026-12-16，记忆与遗忘方案 §5.2 第二道）：非空时在**人设之后、
    历史之前**插一条 system（「你的回忆」）。人设仍是第一条、逐字不动；
    `_MUTE_MODE_HINT` 仍排在最后一条 system（记忆块绝不排在它后面）。
    注入块的文案与清洗由 `app.memory.inject` 负责，这里只负责摆位置。

    `images`（2026-12-17 视觉方案 §3.4）：本轮要附的图片（`data:image/...;base64,...` 列表）。
    有图片时**本轮的用户消息**换成「文字 + 图片」的多模态形式；聊天历史（入参 `history`）
    仍是纯文字、**不被修改**。防注入提示紧跟在用户消息后面。
    `look_enabled=True` 时多带一段「你可以看屏幕…只输出一行【看屏幕】」的系统提示；
    默认 False，行为与改动前逐字相同。`vision_followup=True` 时追加「上一轮看到的画面
    已经不在了」的提醒（§4.5）。
    """
    hist = list(history)
    already = bool(hist) and hist[-1].get("role") == "user" and hist[-1].get("content") == user_text
    img_list = [str(u) for u in (images or []) if str(u or "").strip()]
    messages = [{"role": "system", "content": persona}]
    if memory_block:
        messages.append({"role": "system", "content": str(memory_block)})
    if img_list:
        # 有图片：本轮用户消息放到所有系统提示之后，防注入提示紧随其后。
        # 从 history 里摘掉最后那条同文用户消息（不修改入参），避免重复发一遍。
        messages += list(hist[:-1]) if already else hist
        if action_result:
            messages.append({"role": "system",
                             "content": _ACTION_RESULT_HINT.format(result=action_result)})
        if split_reply:
            messages.append({"role": "system", "content": _SPLIT_REPLY_HINT})
        if vision_followup:
            messages.append({"role": "system", "content": VISION_FOLLOWUP_HINT})
        if zh_only:
            messages.append({"role": "system", "content": _MUTE_MODE_HINT})
        # 「可以看屏幕」提示排在静音 / 分段之后（最后一条 system）：模型要输出「【看屏幕】」
        # 时语气最强；静音模式只要求最终回答别写日语，不影响先要求看屏幕这一步。
        if look_enabled:
            messages.append({"role": "system", "content": LOOK_SCREEN_HINT})
        # 手（2026-12-18）：清单 / 操作结果只在当轮发送（不进聊天历史）；
        # 「可以操作窗口」的提示只在用户刚说话的第一轮带（第二轮起只带清单，避免循环）。
        # ★2026-12-19 三改：HANDS_HINT 在前、hands_context（含 SCREEN_FIRST_HINT「屏幕优先」）在后 ——
        #   越靠后越靠**近用户消息**，模型更愿意按「先看屏幕 → 点击坐标」来点，而不是按窗口名字找窗口。
        if hands_hint:
            messages.append({"role": "system", "content": HANDS_HINT})
        if hands_context:
            messages.append({"role": "system", "content": str(hands_context)})
        content = [{"type": "text", "text": user_text}]
        content += [{"type": "image_url", "image_url": {"url": url}} for url in img_list]
        messages.append({"role": "user", "content": content})
        messages.append({"role": "system", "content": IMAGE_UNTRUSTED_HINT})
        return messages
    messages += hist
    if action_result:
        messages.append({"role": "system",
                         "content": _ACTION_RESULT_HINT.format(result=action_result)})
    if split_reply:
        messages.append({"role": "system", "content": _SPLIT_REPLY_HINT})
    if vision_followup:
        messages.append({"role": "system", "content": VISION_FOLLOWUP_HINT})
    if zh_only:
        messages.append({"role": "system", "content": _MUTE_MODE_HINT})
    if look_enabled:
        messages.append({"role": "system", "content": LOOK_SCREEN_HINT})
    # 手（2026-12-18）：清单 / 操作结果只在当轮发送（不进聊天历史）。
    # ★2026-12-19 三改：HANDS_HINT 在前、hands_context（含 SCREEN_FIRST_HINT）在后（靠近用户消息）。
    if hands_hint:
        messages.append({"role": "system", "content": HANDS_HINT})
    if hands_context:
        messages.append({"role": "system", "content": str(hands_context)})
    if not already:
        messages.append({"role": "user", "content": user_text})
    return messages


def chat_once(api, persona: str, history: list[dict], user_text: str,
              action_result: str | None = None, zh_only: bool = False,
              split_reply: bool = True,
              memory_block: str | None = None,
              images: list[str] | None = None,
              look_enabled: bool = False,
              vision_followup: bool = False,
              hands_hint: bool = False,
              hands_active: bool = False,
              hands_context: str | None = None,
              learn_active: bool = False,
              trigger_active: bool = False) -> dict:
    """单次对话，返回 {"zh": 中文, "ja": 日语}。

    api 可以是 API 配置 dict（推荐，可指定接口地址与模型）或 api_key 字符串。
    解析失败（缺少日语）会自动附加格式要求重试，确保每次都有双语；重试仍失败则日语置空，
    由调用方（main.py）用中文兜底合成，保证一定有声音。

    `zh_only=True`（静音模式）：只要中文，`ja` 恒为空串 —— 且**不因「缺日语」重试**
    （那会白白多烧两次 API）。见 `_MUTE_MODE_HINT`。

    ⚠️ 这是**非流式**路径：要等整段生成完才返回。日常走 `chat_stream`（见下），
    本函数作为它的**回退**保留（带"被截断 / 缺日语"的重试保障）。
    """
    api_key, base_url, model = resolve_endpoint(api)
    client = _make_client(api_key, base_url)
    extra = _thinking_disabled_kwargs(base_url)
    messages = _build_messages(persona, history, user_text, action_result,
                               zh_only=zh_only, split_reply=split_reply,
                               memory_block=memory_block, images=images,
                               look_enabled=look_enabled,
                               vision_followup=vision_followup,
                               hands_hint=hands_hint, hands_context=hands_context)

    zh, ja = "", ""
    content = ""
    for attempt in range(3):
        resp = client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.5,
            max_tokens=MAX_TOKENS,
            **extra,
        )
        choice = resp.choices[0]
        content = choice.message.content or ""
        finish = getattr(choice, "finish_reason", None)
        # ★每一次尝试都记一次用量：重试的失败轮**也真的烧了 token**，不记就会低估。
        _report_usage(_usage_of(resp))
        # 视觉（2026-12-17）：模型一开始就只输出「【看屏幕】」⇒ 这是「要求看屏幕」，不是回复。
        # 用量照常记（已在上方 `_report_usage`），本轮不解析 / 不重试 / 不显示。
        if look_enabled and str(content).lstrip().startswith(LOOK_MARK):
            return {"zh": "", "ja": "", "look": True}
        # 手（2026-12-18）：模型一开始就输出「【看窗口】…」/「【操作】…」⇒ 这是动手请求，
        # 不是给老师的回复：不解析 / 不重试 / 不显示，交主线程去读清单 / 执行动作。
        if hands_active or learn_active or trigger_active:
            _hm = hands_protocol.parse_marker(content)
            if _hm is not None and _marker_allowed(_hm[0], hands_active, learn_active,
                                                  trigger_active):
                return {"zh": "", "ja": "", "hands": {"kind": _hm[0], "arg": _hm[1]}}
        if zh_only:
            # 静音模式：只要中文。**绝不能**落到下面「缺日语」的重试分支 ——
            # 那会为了一个我们根本不需要的日语版本白烧两次 API（静音模式本来就是为了快）。
            if finish == "length":
                messages.append({
                    "role": "user",
                    "content": "注意：你上一条回复超出了长度限制、被截断了。请更简短地用中文重新完整回答。",
                })
                continue
            # 万一模型仍按人设输出双语，这里也顺手切一刀，只留中文
            zh, _ja = _parse_zh_ja(content)
            zh = zh or content.strip()
            if zh:
                return {"zh": zh, "ja": ""}
            continue
        zh, ja = _parse_zh_ja(content)
        # 被长度上限截断（推理模型的「思考 token」也计入 max_tokens）：
        # 排在末尾的那一段（现在是中文）会最先被砍 → 表现为「日语完整、中文缺一半」。
        # 此时不能直接用，要求精简后重试。
        if finish == "length":
            messages.append({
                "role": "user",
                "content": (
                    "注意：你上一条回复超出了长度限制、被截断了（排在后面的中文往往会缺失或只剩一半）。"
                    "请把日语和中文都压缩得更简短（各自控制在 60 字以内），"
                    "并按格式完整输出：日语：<简短日语>|||中文：<简短中文>"
                ),
            })
            continue
        if zh and ja:
            return {"zh": zh, "ja": ja}
        # 解析失败（缺少日语/间隔符）：附加格式要求，重试
        messages.append({
            "role": "user",
            "content": (
                "注意：你上一次的回复缺少日语版本或间隔符。请严格按以下格式重新完整输出，"
                "务必同时包含日语和中文两个版本，**日语在前**，中间用三个竖线 ||| 分隔："
                "日语：<日语回复>|||中文：<中文回复>"
            ),
        })
    # 重试仍失败：日语置空，交给调用方用中文兜底合成（保证有声音）
    return {"zh": zh or content.strip(), "ja": ""}


def aux_complete(api, messages: list[dict], *, max_tokens: int | None = None) -> str:
    """记忆抽取 / 合并用的**辅助**模型调用（2026-12-16，记忆与遗忘方案 §7.4）。

    与对话调用共用同一份端点解析（``api`` = 该角色当前的 API 条目）与客户端构造；
    但**不加 temperature**、沿用 `_thinking_disabled_kwargs`（DeepSeek 端点关闭思考模式）
    —— 这是项目里辅助调用的既有规则，别改成对话那套采样参数。

    返回助手文本（``str``）；网络 / 额度异常原样抛出，由调用方（``memory.manager``）
    在后台线程里捕获并只记日志 —— 绝不许影响主对话。
    """
    api_key, base_url, model = resolve_endpoint(api)
    client = _make_client(api_key, base_url)
    kwargs = _thinking_disabled_kwargs(base_url)
    if max_tokens is not None:
        kwargs["max_tokens"] = int(max_tokens)
    resp = client.chat.completions.create(model=model, messages=messages, **kwargs)
    try:
        _report_usage(_usage_of(resp))
    except Exception:  # noqa: BLE001
        LOG.debug("辅助调用用量上报失败已忽略", exc_info=True)
    choice = resp.choices[0]
    return (getattr(getattr(choice, "message", None), "content", "") or "").strip()


# ========== 流式对话（回应流水线的第一段） ==========


def chat_stream(api, persona: str, history: list[dict], user_text: str,
                action_result: str | None = None, on_event=None,
                zh_only: bool = False, split_reply: bool = True,
                should_stop=None, ja_retry_limit: int | None = None,
                memory_block: str | None = None,
                images: list[str] | None = None,
                look_enabled: bool = False,
                vision_followup: bool = False,
                hands_hint: bool = False,
                hands_active: bool = False,
                hands_context: str | None = None,
                learn_active: bool = False,
                trigger_active: bool = False) -> dict:
    """**流式**对话：边生成边把结果交出去，返回 {"zh","ja"}（与 chat_once 一致）。

    人设要求「日语在前」，所以**日语段会先吐完** —— 分界符一出现日语就完整了，
    调用方可以立刻把它**整段**送去合成（与后面「中文段」的生成**并行**）：
    既拿到无缝的整段语音，又不必等中文写完才开始合成。

    `on_event(kind, payload)`（从**生成线程**调用，实现方要注意跨线程安全）：

    | kind | payload | 含义 |
    |---|---|---|
    | `"ja"` | `str` | 日语段**整段**已完整（分界符出现 / 流结束）→ 立刻送去合成（**只发一次**）|
    | `"done"` | `{"zh","ja"}` | 整段已完整（权威结果，用它写聊天记录、放行播放）|

    为什么**不再**「按句」回调（上一版的教训）：逐句合成会一句一次 HTTP + 一次
    `play_wav`，而 `play_wav` 每次都要重开音频流并补 80ms 前导静音 —— 句与句之间能听出
    明显停顿。整段一次合成由服务端按行拼接（`api.py: text.split("\\n")`），是**无缝**的；
    代价只是「要等整段日语吐完」，而日语本来就在最前面，等不了多久。

    `zh_only=True`（静音模式）：提示词要求本轮只出中文，所以通常**不会**有 `"ja"` 事件 ——
    没有间隔符 → 整段被当成中文；而中文不含假名，`pump()` 的假名判据也不会把它误当日语
    送去合成。返回的 `ja` 同样是空串（调用方据此不合成语音）。

    返回值比 `chat_once` 多一个 `"truncated"`：为 `True` 表示被 `max_tokens` 截断
    （此时**不会**发 `done`）—— 调用方据此决定要不要在"尚未出声"的前提下回退重试。

    `ja_retry_limit`：收尾时「缺日语 ⇒ 补请求」的次数上限。`None` 保持既有口径
    （`_JA_RETRY_LIMIT`）；首唤醒招呼传 `0` —— 那一轮宁可只显示中文，也不能为了补日语
    在没有任何可见文字时串行追加请求（2026-10-21 首唤醒长时间无响应的主因之一）。
    """
    api_key, base_url, model = resolve_endpoint(api)
    client = _make_client(api_key, base_url)
    extra = _thinking_disabled_kwargs(base_url)
    # ★流式必须额外要 `include_usage`，否则整条流一帧 `usage` 都没有（见 `_usage_kwargs`）。
    extra.update(_usage_kwargs(base_url))
    messages = _build_messages(persona, history, user_text, action_result,
                               zh_only=zh_only, split_reply=split_reply,
                               memory_block=memory_block, images=images,
                               look_enabled=look_enabled,
                               vision_followup=vision_followup,
                               hands_hint=hands_hint, hands_context=hands_context)

    def emit(kind, payload=None):
        if on_event is None:
            return
        try:
            on_event(kind, payload)
        except Exception:  # noqa: BLE001
            # 回调（往 TTS 流水线喂句子 / 发跨线程信号）出错不能把生成线程带崩，
            # 否则整条回复都会丢，用户看到的是"AI 没回复"。
            LOG.debug("流式事件回调异常已忽略", exc_info=True)

    def stop_requested():
        """取消 / 立即执行 / 新指令时，调用方会用 should_stop 把这条流掐掉。"""
        if should_stop is None:
            return False
        try:
            return bool(should_stop())
        except Exception:  # noqa: BLE001
            return False

    raw = ""
    ja_sent = False    # 日语整段是否已送出（只送一次）
    look_requested = False   # 模型是否一开始就要求看屏幕（§4.3）
    hands_requested = None   # 手（2026-12-18）：模型是否一开始就要求看窗口 / 操作窗口
    hands_seen = False        # 是否已经看到两类标记的开头（看到就不再 pump；等整行的参数到齐）

    def pump(final: bool = False):
        nonlocal ja_sent
        if ja_sent:
            return
        order = detect_order(raw)
        ja, _zh, closed = _stream_regions(raw, order, streaming=not final)
        # 日语段「结束」的时刻：日语在前 → 分界符一出现就完整；**或者**整条流已经吐完
        # （模型漏写间隔符时，日语段只能到收尾才认定完整）；中文在前 → 只能等收尾。
        ja_ended = final or (order == "ja_first" and closed)
        # 别把中文当日语念：只认**文本本身**是日语（`ja_usable`：有平假名，或 ≤4 字豁免）。
        # ★★`rev65`：原先这里还 **或** 上「段首写着『日语：』」—— 那等于把判据交回给模型自己
        #   （标签就是它写的），真机上那两句中文正是这样被送进日语 TTS 的（合成出 1.18s 怪音）。
        #   ★拦下来之后的去处：收尾的补请求（最多两次）→ 仍拿不到就**不出声 + 界面提示**。
        if ja_ended and ja_usable(ja):
            ja_sent = True
            emit("ja", ja)

    stream = client.chat.completions.create(
        model=model,
        messages=messages,
        temperature=0.5,
        max_tokens=MAX_TOKENS,
        stream=True,
        **extra,
    )
    finish = None
    usage_total = None
    for chunk in stream:
        # 取消 / 立即执行 / 新指令：立刻关流，别再继续生成和补请求。
        if stop_requested():
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                LOG.debug("关闭流时异常已忽略", exc_info=True)
            return {"zh": "", "ja": "", "truncated": True}
        # 带 `include_usage` 时，最后一帧 `choices` 是空的、只挂 `usage`；
        # ★先取用量再取 choice —— 那一帧进不了下面，漏取就整轮都不记。
        got = _usage_of(chunk)
        if got is not None:
            usage_total = got
        try:
            choice = chunk.choices[0]
            delta = choice.delta
        except (AttributeError, IndexError):
            continue
        piece = getattr(delta, "content", None)
        if piece:
            raw += piece
            # ★视觉（2026-12-17）：在「送语音」的判断之前识别「【看屏幕】」。
            #   模型只要一开始输出这个标记，本轮就不再送 TTS / 不发 done；但仍把流读
            #   完以拿到末尾的 usage（被中止的那次请求照样计费，必须照常记录）。
            if look_enabled and not look_requested and raw.lstrip().startswith(LOOK_MARK):
                look_requested = True
            # ★手（2026-12-18，12-19 修）：两类标记「【看窗口】」「【操作】」必须在**
            #   送语音之前**识别（方案 §12 用例 21）—— 看到合法标记就一律不 pump、不发 done。
            #   ★★2026-12-19 真机日志：模型先说了一句人设台词，再另起一行给
            #     「【操作】点击坐标 1001 339」—— 所以**不要求标记在整段回复开头**：
            #     每一块都用 find_marker 扫全文（`parse_marker` 现在就是扫全文）。
            #   ★流式下标记和它的参数会分成几块到（「【操作】」+「点击」+「 5」）：
            #     参数没到齐时 `parse_operation` 解析不出 ⇒ 返回 None ⇒ 下一块再试。
            if ((hands_active or learn_active or trigger_active)
                    and not look_requested and not hands_seen):
                _hit = hands_protocol.find_marker(raw, final=False)
                if _hit is not None and _marker_allowed(_hit[0], hands_active,
                                                        learn_active, trigger_active):
                    hands_requested = _hit
                    hands_seen = True
            _pending_marker = False
            if ((hands_active or learn_active or trigger_active)
                    and not look_requested and not hands_seen):
                _pending_marker = hands_protocol.has_pending_marker(
                    raw, learn=learn_active, hands=hands_active,
                    trigger=trigger_active)
            if not look_requested and not hands_seen and not _pending_marker:
                pump()
        fr = getattr(choice, "finish_reason", None)
        if fr:
            finish = fr
    _report_usage(usage_total)
    if look_requested:
        try:
            stream.close()
        except Exception:  # noqa: BLE001
            LOG.debug("关闭看屏幕请求的流时异常已忽略", exc_info=True)
        return {"zh": "", "ja": "", "truncated": False, "look": True}
    if not look_requested and (hands_active or learn_active or trigger_active):
        # 整条流读完了：以完整的 raw 再解析一次（参数可能到最后一块才到齐 / 非法教学标记要收口）。
        hands_requested = hands_protocol.find_marker(raw) or hands_requested
        if hands_requested is not None and not _marker_allowed(
                hands_requested[0], hands_active, learn_active, trigger_active):
            hands_requested = None
    if hands_requested is not None:
        try:
            stream.close()
        except Exception:  # noqa: BLE001
            LOG.debug("关闭看窗口 / 操作请求的流时异常已忽略", exc_info=True)
        return {"zh": "", "ja": "", "truncated": False,
                "hands": {"kind": hands_requested[0], "arg": hands_requested[1]}}
    pump(final=True)
    # 分界明确时，以「流式分段」的结果为准：它已经去掉了标签、判过了顺序，
    # 而 `_parse_zh_ja` 在「只有日语一段」（`日语：xxx|||` 后面没东西）时
    # 会把整串当中文返回 —— 那会让界面显示出日语。
    ja_stream, zh_stream, closed = _stream_regions(raw, detect_order(raw))
    zh, ja = _parse_zh_ja(raw)
    if closed:
        zh, ja = zh_stream, ja_stream
    if finish == "length":
        # 被长度上限截断：**不**发 done，把决定权交给调用方 ——
        # 它知道此刻有没有已经出声，只有"还没出声"才值得回退重试（否则同一句会念两遍）。
        return {"zh": zh, "ja": ja, "truncated": True}
    # ★★整条流没有**可用的日语**（模型没按人设输出，或把中文写进了日语那一槽）⇒ 补请求。
    #   为什么非补不可：没有日语 ⇒ 过去只能用**中文兜底合成**（用户听到的就是「角色用中文
    #   说话」）。用户口径（`rev65`）：**最多补两次**（加上最初这次流式，共三次输出），
    #   三次都拿不到合规日语就**不出声**（`ja` 置空，由 `main.py` 给界面提示）。
    #   为什么复用 `chat_once`：它自带「缺日语 ⇒ 附加格式要求重试」那条保障（真值只有一份，
    #   别在这里再写第二份重试逻辑）。`chat_once` 出错（网络 / 额度）就**继续下一次**，
    #   绝不把已经拿到的中文丢掉。
    #   ★静音模式（`zh_only`）本来就只要中文 ⇒ 不补（否则白烧 API，与 `chat_once` 口径一致）。
    ja_retries = (_JA_RETRY_LIMIT if ja_retry_limit is None
                  else max(0, int(ja_retry_limit)))
    if not ja_sent and not zh_only and zh and ja_retries <= 0:
        LOG.warning("首唤醒招呼跳过补日语（ja_retry_limit=0）⇒ 先显示中文：%r",
                    (zh or "")[:40])
        ja = ""
    elif not ja_sent and not zh_only and zh:
        if stop_requested():
            return {"zh": zh, "ja": "", "truncated": False}
        for attempt in range(ja_retries):
            if stop_requested():
                return {"zh": zh, "ja": "", "truncated": False}
            try:
                retried = chat_once(api, persona, history, user_text,
                                    action_result=action_result, split_reply=split_reply,
                                    memory_block=memory_block, images=images,
                                    look_enabled=look_enabled,
                                    vision_followup=vision_followup,
                                    hands_hint=hands_hint, hands_active=hands_active,
                                    hands_context=hands_context, learn_active=learn_active,
                                    trigger_active=trigger_active)
            except Exception:  # noqa: BLE001
                LOG.warning("第 %d 次补请求失败（本轮没有合规日语）", attempt + 1, exc_info=True)
                continue
            if retried and retried.get("hands"):
                # 手（2026-12-18）：补请求里模型改口要动手 ⇒ 按动手请求交回主线程。
                return {"zh": "", "ja": "", "truncated": False, "hands": retried["hands"]}
            if not retried:
                continue
            _zh2 = (retried.get("zh") or "").strip()
            _ja2 = retried.get("ja") or ""
            if ja_usable(_ja2):
                zh, ja = (_zh2 or zh), _ja2      # 采纳**成对**的结果（中文随之更新）
                LOG.warning("本轮没有合规日语（模型未按人设输出）⇒ 第 %d 次补请求拿回日语"
                            "（本轮共输出 %d 次）", attempt + 1, attempt + 2)
                emit("ja", ja)
                break
        else:
            if ja_retries == _JA_RETRY_LIMIT:
                LOG.warning("三次输出都没有合规日语 ⇒ 本轮不出声（只显示中文）：%r",
                            (zh or "")[:40])
            else:
                LOG.warning("%d 次输出都没有合规日语 ⇒ 本轮不出声（只显示中文）：%r",
                            ja_retries + 1, (zh or "")[:40])
            ja = ""
    emit("done", {"zh": zh, "ja": ja})
    return {"zh": zh, "ja": ja, "truncated": False}
