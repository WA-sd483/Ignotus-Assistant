"""角色「分次输出」的纯函数工具：触发判据 / 拆显示 / 间隔时长。

**背景**：让角色像真人发消息那样，把一条回复分成几次吐出来（用户 2026-10-08 拍板，
方案见仓库外 `new-proj/角色分次输出方案.md`，落地口径以它的 §13 为准）。

本模块**只做纯计算**（不碰 Qt、不碰 tts、不读文件），所以能离屏逐条断言 ——
「触发判据 / 拆显示 / 间隔插值」三件事都必须可复现，冒烟测试全按绝对值钉住。

三条口径（§13 拍板，改这里前先读方案）：

1. **触发按句数，不按字数**（v3 的「总字数 ≥ 40」已作废）：
   中文段 **≥ 2 句**触发；**只要含 1~4 字的短句**（字符数含标点，`哇！`=2、`老師`=2）
   门槛就抬到 **≥ 3 句** —— 短句密的时候更容易被凑成「两句就分」，门槛要高一点。
2. **拆显示是「从原文可复现的纯函数」**：`display_segments()` 是**唯一真值**，
   实时显示与 `_load_chat_history` 重建**都走它**（否则切页 / 换角色后同一句话会变样）。
3. **段末去句号**只影响**显示**（`strip_end_period`）—— 送 TTS 的文本与进历史的原文
   一个字都不许动（方案 §六的「三个必须区分开的对象」）。

★2026-10-08 第十八批 `rev62` 的四条修订（方案 §14，用户口径）：
  ① **按句子分段**（不再是按换行）：`。` `？` `！` `？！` `……` 处断；
  ② 以**关联词**开头的句子并进上一句（`CONNECTIVE_HEADS` / `_merge_connectives`）；
  ③ **静音模式**下段间隔固定 **1.0 秒**（`MUTE_PAUSE_SECONDS`，`split_schedule(mute=True)`）；
  ④ 界面**头像**只在第 1 段（与中间出现的**短句**）那一条上（`segment_avatar`）。

★2026-10-08 第二十批 `rev64`（真机 bug「第三段里明显有两句、中间却没有标点」）：**段数上限
  提到「去段末句号」之前** —— 以前是「先逐段去句末句号、再把溢出段拼进最后一段」，被并进来的
  每一段在拼接前就已经没有「。」了（`那里有宝箱。爱丽丝很期待` 显示成 `那里有宝箱爱丽丝很期待`）。
  现在顺序 = **合并关联词 → 切口癖 → cap → 去段末句号**，段中 / 段间的标点一个字不动。

★ 为什么**不能**直接用 `app/ai.py::split_sentences`：它是按 `(?<=[。！？!?…])` 切的，
连续的 `……` 会被切出**两个空尾巴**（实测 `因為愛麗絲的行動，添了不少麻煩……`
⇒ `['…麻煩…', '…']`，算 2 句）⇒ 省略号句被重复计数、触发频次虚高。
本模块的 `count_sentences()` 把**连续的句末标点并作一处**再数（见 `_SENT_END_RUN`）。
"""
from __future__ import annotations

import random
import re

# ---- 触发判据（§13.1 拍板；全部是**绝对值**，冒烟测试逐条钉住）----
# 句末标点。★这里就是「数句」的判据，别在别处再写一份。
SENTENCE_ENDS = "。！？!?…"
# 短句上限：**字符数含标点**（`哇！` = 2 字、`那個，其實` = 5 字 ⇒ 不算短句）。
SHORT_SENTENCE_MAX = 4
# 含短句时的句数门槛 / 不含时的门槛。
SHORT_SENTENCE_MIN_SENTENCES = 3
NORMAL_MIN_SENTENCES = 2

# ---- 拆显示（§8.4）----
# 段数上限。模型侧提示词要求「最多 3 段」，这里再做一次**硬**限制。
MAX_SEGMENTS = 3

# ---- 间隔时长（§8.3 的线性插值 + 抖动）----
PAUSE_MIN = 0.30           # 1 字档（也是全函数的**下限**）
PAUSE_MAX = 0.70           # 30 字及以上（也是全函数的**上限**）
PAUSE_FULL_CHARS = 30.0    # 「到顶」的字数：间距在本数处插值到 PAUSE_MAX
PAUSE_JITTER = 0.06        # 抖动幅度（±）——真人停顿不是每次都一样
MUTE_PAUSE_SECONDS = 1.0   # **静音模式**下的固定间隔（2026-10-08 第十八批 `rev62`）

# ---- 口癖（显示层，§7）----
# 界面上的**规范写法**：破折号 + 感叹号（用户 2026-10-08 口径）。
# ★只影响**显示**：送 TTS 的日语仍是 `ばんばかばん！`（不带破折号，见方案 §7.3）。
BANG_DISPLAY = "邦邦卡邦——！"
# 口癖在**中文段**里可能出现的写法（模型不总照抄人设）。只认**句首**那一次。
_BANG_WORDS = ("邦邦卡邦", "邦邦卡幫", "ばんばかばん", "バンバカバン", "バンバカバン",
               "バンバカバン", "バンカバン")
# 口癖后面那一串「语气标点」：切出来时**整体丢掉**，统一显示成 `BANG_DISPLAY`。
_BANG_TAIL = "！!?？~～…—－–-、,，。． \t"
_BANG_HEAD_RE = re.compile(
    "^(?P<head>" + "|".join(re.escape(w) for w in
                            sorted(set(_BANG_WORDS), key=len, reverse=True)) + ")"
    f"[{re.escape(_BANG_TAIL)}]*"
)

# 句末标点的**连续串**（`…+` / `？？` / `！？`）算**一处**句末；后面跟一串破折号 /
# 波浪号（`——` / `～`）也一并并进去（`邦邦卡邦——！` 只算一句）。
_SENT_END_RUN = re.compile(rf"[{re.escape(SENTENCE_ENDS)}]+[—－–~～]*")

# ---- 关联词（2026-10-08 第十八批 `rev62`；方案 §14.2）----
# 下一句**以这些词开头** ⇒ 与上一句是**同一口气**，并进上一段、不单独成一条。
# 用户给的例子：「那个，今天要和老师做什么呢？**是新任务吗？还是要一起玩游戏呢？**」
# —— 「是……？还是……？」这种成对结构不许被断开。
# ★全部用**两个字以上**的词：单字（「也」「都」「但」）会把「也许」「都怪」「但是」这类
#   误判成接续；宁可漏并（多切一条）也不要错并（把两句不相干的话粘成一坨）。
CONNECTIVE_HEADS = (
    "还是说", "還是說", "还是", "還是", "或是", "或者", "又或者", "又或是", "抑或",
    "而是", "还有", "還有", "以及", "并且", "並且", "而且",
    "然后", "然後", "接着", "接著", "于是", "於是", "所以", "因此",
    "不然", "要不", "不过", "不過", "但是", "可是",
)


def strip_end_period(text: str) -> str:
    """去掉**段末唯一那个**「。」（`段末是「？」「！」「……」则保留`，见方案 §六）。

    ★**只用于显示**：送 TTS 的文本、进 `ai_history` 的原文都**不许**过这个函数
    （去了句号 TTS 会读得一顿一顿；历史去句号会让模型自我强化「不写句号」）。
    """
    t = (text or "").strip()
    return t[:-1] if t.endswith("。") else t


def _units(text: str) -> list[str]:
    """把文本切成**句单位**（**保留标点**）。

    ① 先按**换行**切（换行 = 模型自己划的分段边界，本身就是一个断句点）；
    ② 每行内按句末标点切，**连续的句末标点并作一处**（这就是「省略号不重复计数」）。
    """
    out: list[str] = []
    for line in (text or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        pos = 0
        for m in _SENT_END_RUN.finditer(line):
            out.append(line[pos:m.end()])
            pos = m.end()
        if line[pos:].strip():      # 末尾没有句末标点的那一小截也算一句
            out.append(line[pos:])
    return out


def count_sentences(text: str) -> int:
    """句数（`_units` 的个数）。空文本 = 0。"""
    return len(_units(text))


def is_short_sentence(text: str) -> bool:
    """这一小段是不是「短句」（字符数**含标点** ≤ `SHORT_SENTENCE_MAX`）。"""
    s = (text or "").strip()
    return 0 < len(s) <= SHORT_SENTENCE_MAX


def has_short_sentence(text: str) -> bool:
    """整段文本里**是否含**任何一句短句（含 ⇒ 句数门槛抬高）。"""
    return any(is_short_sentence(u) for u in _units(text))


def should_split(text: str) -> bool:
    """句数是否达到「分次输出」的触发门槛（§13.1 #1 的唯一实现）。"""
    n = count_sentences(text)
    if n <= 0:
        return False
    need = SHORT_SENTENCE_MIN_SENTENCES if has_short_sentence(text) else NORMAL_MIN_SENTENCES
    return n >= need


def _merge_connectives(units: list[str]) -> list[str]:
    """把**以关联词开头**的那一句并进上一句（方案 §14.2）。

    只认**句首**（句中出现的「还是」不算）。并就是把两段直接接上 —— 上一句的句末标点
    原样留着（`是新任务吗？还是要一起玩游戏呢？`），读起来仍是两句话，只是**一条气泡**。
    """
    out: list[str] = []
    for u in units:
        if out and u.startswith(CONNECTIVE_HEADS):
            out[-1] = out[-1] + u
        else:
            out.append(u)
    return out


def cut_bang(segments: list[str]) -> list[str]:
    """把**首段句首**的口癖切出来，单独成为一条 `BANG_DISPLAY`（方案 §7.1）。

    只认 `segments[0]` 的句首（人设的用法约束是「必须出现在句首」「只会出现在第一句」）；
    切不出口癖时**原样返回**（不改变任何东西）。口癖后面的语气标点一并吞掉。
    """
    if not segments:
        return list(segments)
    m = _BANG_HEAD_RE.match(segments[0])
    if m is None:
        return list(segments)
    rest = strip_end_period(segments[0][m.end():])
    out = [BANG_DISPLAY]
    if rest:
        out.append(rest)
    out.extend(segments[1:])
    return out


def cap_segments(segments: list[str], max_segments: int = MAX_SEGMENTS) -> list[str]:
    """段数上限（§8.4 #1）：超出的部分**并进最后一段**（不丢字）。"""
    segs = list(segments)
    if max_segments < 1 or len(segs) <= max_segments:
        return segs
    return segs[:max_segments - 1] + ["".join(segs[max_segments - 1:])]


def enabled(cfg) -> bool:
    """「分段回复」开关（`config.general.split_reply`）—— 读配置的**唯一入口**。

    `gui`（设置页 / 历史重建）与 `main`（实时输出）都走它，避免两处各写一遍读法。
    ★**只认真正的 `True`** —— 与 `config.load_config` 对同一个字段的归一化同一条口径
    （`_split_disk if isinstance(_split_disk, bool) else False`）：脏值宁可当「关」，
    也不许磁盘上一个 `"yes"` 就把输出节奏改掉。
    """
    general = cfg.get("general") if isinstance(cfg, dict) else None
    return (general or {}).get("split_reply", False) is True


def segment_avatar(segment: str, *, first: bool = False) -> bool:
    """这一段在聊天界面里**带不带角色头像**（唯一真值：实时显示与历史重建共用）。

    用户 2026-10-08 口径：「该次分段输出仅需在第一句话旁显示头像（若中间存在短句则输出
    短句时也要显示头像），后几句话仅需聊天气泡」。

    ⇒ 第 1 段（`first=True`）**恒带**；其余段**只有短句**（1~4 字，`is_short_sentence`）
    才带；空段不带（不然会凭空多出一个头像）。
    ★不带头像的那些段，界面用**等宽占位**顶出头像那一列，气泡左边缘照样对齐（见 `ChatView`）。
    """
    s = str(segment or "").strip()
    if not s:
        return False
    return bool(first) or is_short_sentence(s)


def display_segments(text: str, *, split_on: bool = False) -> list[str]:
    """一条回复 ⇒ 界面要显示的若干条（**实时显示与历史重建共用的唯一函数**）。

    - `split_on=False`：整条一段（**只**去段末句号）—— 等于「这功能不存在」；
    - `split_on=True`：
      ① 句数**达阈值** ⇒ **按句子切成 N 段**（在 `。` `？` `！` `？！` `……` 这些句末标点处
         断，见 `_units`；未达阈值则归档为**一整段**，与旧行为一致）；
      ② 以**关联词**开头的那一句并进上一句（`_merge_connectives`）；
      ③ 每段去掉**段末唯一那个「。」**（`！` `？` `……` 一律保留）；
      ④ 首段句首若带口癖 ⇒ 再切出独立一条 `BANG_DISPLAY`
         ★口癖**不受句数阈值约束**（它有自己的显示规范），只受这个开关约束；
      ⑤ 段数上限 3。
    ★2026-10-08 第十八批 `rev62`：①从「**按换行**切」改成「**按句子**切」（用户口径：
      「改为按句子来分段，在『。』『？』『！』『？！』『……』等标点处进行分段」）。
      换行仍算一个断句点（`_units` 先按换行切、再按标点切）⇒ 模型自己划的换行它照样尊重。
    """
    t = str(text or "")
    if not split_on:
        s = strip_end_period(t)
        return [s] if s else []
    if should_split(t):
        # ★顺序要紧（两条，都是真机 bug 换来的）：
        #   ① 先**合并关联词**（并的时候上一句的句末标点原样留着）；
        #   ② 再**切口癖**、**套段数上限**。
        segs = [s for s in _merge_connectives(_units(t)) if s.strip()]
        if not segs:
            segs = [t]
    else:
        segs = [t]
    # ★★`rev64`：去段末「。」必须放到 **cap 之后** —— 只吃**最终保留**的那几段的段末句号
    #   （段中 / 段间的标点一个都不动）。反过来的话，超上限被并进最后一段的那几句，在拼接
    #   之前就已经各自没了「。」（真机现象：第三段里明显有两句、中间却没有标点）。
    capped = cap_segments([s for s in cut_bang(segs) if s.strip()])
    return [s for s in (strip_end_period(x) for x in capped) if s.strip()]


def segment_ratios(segments: list[str]) -> tuple[float, ...]:
    """各段**字数占比**的**累计**切点（N 段 ⇒ N-1 个值，落在 (0, 1) 内）。

    音频侧用它把「整段日语」切成 N 截（方案 §四 B2：停顿是听觉上的，切点按字数占比估）。
    """
    lens = [max(1, len((s or "").strip())) for s in segments]
    total = sum(lens)
    if total <= 0 or len(lens) < 2:
        return ()
    out, acc = [], 0
    for n in lens[:-1]:
        acc += n
        out.append(acc / total)
    return tuple(out)


def split_pause_seconds(next_text: str, *, rng=None) -> float:
    """两段之间的停顿时长（秒）：按**下一段**的字数在 0.30~0.70 之间线性插值 + 抖动。

    `rng` 可注入（测试传 `random.Random(0)` 拿到确定值）；不传就用模块级 `random`。
    返回**必定**落在 `[PAUSE_MIN, PAUSE_MAX]`。
    """
    t = (next_text or "").strip()
    n = len(t)
    base = PAUSE_MIN + (PAUSE_MAX - PAUSE_MIN) * min(1.0, max(0, n) / PAUSE_FULL_CHARS)
    tail = t[-1:] if t else ""
    if tail in "？?…":
        base += 0.08
    elif tail in "！!":
        base += 0.04
    jitter = (rng or random).uniform(-PAUSE_JITTER, PAUSE_JITTER)
    return max(PAUSE_MIN, min(PAUSE_MAX, base + jitter))


def split_schedule(segments: list[str], *, rng=None, mute: bool = False) -> tuple[float, ...]:
    """段与段之间的停顿表（N 段 ⇒ N-1 个值；**最后一段之后没有间隔**，§8.4 #2）。

    ★段数越多，间隔取区间**低端**（抵掉总时长增长，上限约 +1.4 秒，§8.4 #3）：
    段数 ≥ 3 时整体乘 0.85。

    `mute=True`（**静音模式**）：一律 `MUTE_PAUSE_SECONDS`（1.0 秒）—— 用户 2026-10-08
    口径「静音模式时分次输出的间隔有点太短了，间隔时间全部改为 1s」。★这一档**不插值、
    不加抖动**：静音模式下没有声音兜底，节奏必须肉眼可预期、每段都一样。
    ★只改**显示**节奏（`main.py` 的计时器链）：有音频那条路走的是 `cuts` / `pauses`
    插静音，而静音模式下**根本不合成**（`silent=True` ⇒ 不会走到那里）。
    """
    segs = list(segments or [])
    if len(segs) < 2:
        return ()
    if mute:
        return (MUTE_PAUSE_SECONDS,) * (len(segs) - 1)
    pauses = [split_pause_seconds(s, rng=rng) for s in segs[1:]]
    if len(segs) >= 3:
        pauses = [max(PAUSE_MIN, round(p * 0.85, 4)) for p in pauses]
    return tuple(pauses)
