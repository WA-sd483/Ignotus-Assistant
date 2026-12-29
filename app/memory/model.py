"""遗忘模型（方案 §4.4 / §3.2）：可提取性、稳定性、三种状态。

- **可提取性** ``R = (1 + 经过天数 / s) ^ (-β)``：未巩固 β=2.5，已巩固 β=1.0。
  「经过天数」从**最近一次被成功提取**（``t``；没有就取创建日 ``c``）算起。
- **提取成功后稳定性上升**：``s' = s × (1 + ln(1 + 经过天数 / s))``（强命中，回复里提到关键词）；
  只进了注入块、回复里没提到 → 弱命中：**不算一次成功提取**（不改 ``t`` / ``n``），只在不够新鲜时
  微微加固 ``s × (1 + 0.05 × (1 - R))``（R=1 时不变，见 :data:`WEAK_HIT_FACTOR`）。
- **状态**：active（R≥0.10）/ dormant（其余且 R≥0.01，或未满足遗忘条件）/ forgotten
  （R<0.01 且存续>30 天且被成功提取次数≤1）。
- ``identity`` / ``correction`` 两类**永不遗忘**（恒为 active，不参与衰减 / 稳定性变更）。
- 沉睡条目被唤醒时稳定性减半、提取时间重置为今天 ⇒ 当天 R 回到 1.0，重新参与注入。

★2026-12-29（`v0.13.3`）按 13 天真机数据重新标定：旧初值（β=1.0/0.35、90 天、R<0.5）+ 弱命中算成功提取
  ⇒ 每天被注入的条目 ``t`` 永远重置为今天、``n`` 只增不减、``s`` 滚大，48 条全部永远活跃、遗忘从未发生。
  新初值下未巩固新条目约 3.7 天进久远表现、8 天进沉睡、31 天进遗忘（详见 docs/02 §61.3 / §77.1）。
  方案原话：所有数值都是**待标定初值**；``now`` 参数可注入，测试里时间完全可控。
"""
from __future__ import annotations

import datetime as _dt
import math

# ---- 待标定初值（方案 §4.4 / §4.6；2026-12-29 v0.13.3 重新标定）----
INITIAL_STABILITY = 5.0             # 新条目的初始稳定性（天）
BETA_UNCONSOLIDATED = 2.5           # 未巩固档（还没有被真正想起过，n=0）
BETA_CONSOLIDATED = 1.0             # 已巩固档（被想起过，n≥1）
ACTIVE_THRESHOLD = 0.10             # R ≥ 0.10 → 活跃
FORGOTTEN_THRESHOLD = 0.01          # R < 0.01 且…
FORGET_MIN_AGE_DAYS = 30            # …存续超过 30 天…
FORGET_MAX_EXTRACTIONS = 1          # …且 n ≤ 1 → 遗忘（移入 forgotten.md）
DISTANT_THRESHOLD = 0.25            # 活跃但 R<0.25 → 久远记忆（两表现各 50%）
WEAK_HIT_FACTOR = 1.05              # 弱命中：稳定性小幅上升（× (1 + (factor-1)×(1-R))）
DORMANT_WAKE_FACTOR = 0.5           # 沉睡被唤醒：稳定性减半

# 类别（方案 §4.3）
KINDS = ("fact", "pref", "promise", "episode", "correction", "identity")
IMMUNE_KINDS = ("identity", "correction")

# 状态名
ACTIVE = "active"
DORMANT = "dormant"
FORGOTTEN = "forgotten"

_MIN_STABILITY = 0.05


def as_date(value=None) -> _dt.date:
    """把 ``None`` / ``date`` / ``datetime`` / ISO 字符串统一成 ``date``。"""
    if value is None:
        return _dt.date.today()
    if isinstance(value, _dt.datetime):
        return value.date()
    if isinstance(value, _dt.date):
        return value
    s = str(value).strip()
    if len(s) >= 10:
        try:
            return _dt.date.fromisoformat(s[:10])
        except ValueError:
            pass
    return _dt.date.today()


def as_datetime(value=None) -> _dt.datetime:
    """把 ``None`` / ``date`` / ``datetime`` / ISO 字符串统一成 ``datetime``（日期取零点）。"""
    if value is None:
        return _dt.datetime.now()
    if isinstance(value, _dt.datetime):
        return value
    if isinstance(value, _dt.date):
        return _dt.datetime.combine(value, _dt.time.min)
    s = str(value).strip()
    try:
        if len(s) <= 10:
            return _dt.datetime.combine(_dt.date.fromisoformat(s[:10]), _dt.time.min)
        return _dt.datetime.fromisoformat(s)
    except ValueError:
        return _dt.datetime.now()


def today_str(now=None) -> str:
    """元数据里的日期一律 ``YYYY-MM-DD``。"""
    return as_date(now).isoformat()


def _parse_iso(value) -> _dt.datetime | None:
    if isinstance(value, _dt.datetime):
        return value
    if isinstance(value, _dt.date):
        return _dt.datetime.combine(value, _dt.time.min)
    s = str(value or "").strip()
    if not s:
        return None
    try:
        if len(s) <= 10:
            return _dt.datetime.combine(_dt.date.fromisoformat(s[:10]), _dt.time.min)
        return _dt.datetime.fromisoformat(s)
    except ValueError:
        return None


def days_between(earlier, now=None) -> float:
    """``earlier → now`` 经过的天数；解析不了 / 未来时间一律钳到 0。"""
    a = _parse_iso(earlier)
    if a is None:
        return 0.0
    b = as_datetime(now)
    delta = (b - a).total_seconds() / 86400.0
    return max(0.0, delta)


def age_days(entry, now=None) -> float:
    """条目存续天数（从创建日 ``created`` 算起）——「超过 90 天」用这个。"""
    return days_between(getattr(entry, "created", ""), now)


def elapsed_since_extract(entry, now=None) -> float:
    """距最近一次被成功提取过了几天（``last`` 为空则退回 ``created``）。"""
    anchor = getattr(entry, "last", "") or getattr(entry, "created", "")
    return days_between(anchor, now)


def is_immune(entry) -> bool:
    """身份类 / 纠正类不参与遗忘。"""
    return str(getattr(entry, "kind", "fact")) in IMMUNE_KINDS


def is_consolidated(entry, now=None) -> bool:
    """是否已进入「已巩固」档：**被成功提取过**（n≥1）才算巩固（方案 §3.2 第 3 条）。

    ★为什么不能只看「创建满 1 天」：那会让所有新条目过了一天就自动变成已巩固档，
      「新条目掉得快 / 被提取过的掉得更慢」这条分档就名存实亡（n=0 的旧条目也会
      一直慢速衰减，never 进入沉睡 / 遗忘）。方案 §3.2 第 3 条讲得很明确：
      **想起来才算巩固** —— 所以分档的判据就是 `n`（成功提取次数；★2026-12-29 起
      只算强命中，弱命中不改 `n`，否则天天被注入的条目也会自动变成已巩固档）。
    """
    return int(getattr(entry, "n", 0) or 0) >= 1


def retrievability(entry, now=None) -> float:
    """可提取性 R ∈ (0, 1]。身份类 / 纠正类恒为 1.0。"""
    if is_immune(entry):
        return 1.0
    try:
        s = float(getattr(entry, "s", INITIAL_STABILITY) or INITIAL_STABILITY)
    except (TypeError, ValueError):
        s = INITIAL_STABILITY
    s = max(s, _MIN_STABILITY)
    elapsed = elapsed_since_extract(entry, now)
    beta = BETA_CONSOLIDATED if is_consolidated(entry, now) else BETA_UNCONSOLIDATED
    return float((1.0 + elapsed / s) ** (-beta))


def memory_state(entry, now=None) -> str:
    """当前状态：``active`` / ``dormant`` / ``forgotten``。

    遗忘的判据三条**同时**满足：R<0.01、存续超过 30 天、被成功提取次数 n≤1。
    R<0.01 但没满足另外两条的（例如刚创建就被手动改小了 s）仍算沉睡，不归档。
    """
    if is_immune(entry):
        return ACTIVE
    r = retrievability(entry, now)
    try:
        n = int(getattr(entry, "n", 0) or 0)
    except (TypeError, ValueError):
        n = 0
    if (r < FORGOTTEN_THRESHOLD and age_days(entry, now) > FORGET_MIN_AGE_DAYS
            and n <= FORGET_MAX_EXTRACTIONS):
        return FORGOTTEN
    if r >= ACTIVE_THRESHOLD:
        return ACTIVE
    return DORMANT


def is_distant(entry, now=None) -> bool:
    """久远记忆：活跃、非身份/纠正类、且可提取性低于 :data:`DISTANT_THRESHOLD`（方案 §4.6）。"""
    if is_immune(entry):
        return False
    return retrievability(entry, now) < DISTANT_THRESHOLD


def apply_strong_hit(entry, now=None) -> None:
    """强命中（回复里确实提到了关键词）：按 4.4 公式提高稳定性并记录提取。"""
    if is_immune(entry):
        return
    try:
        s = max(float(getattr(entry, "s", INITIAL_STABILITY)), _MIN_STABILITY)
    except (TypeError, ValueError):
        s = INITIAL_STABILITY
    elapsed = elapsed_since_extract(entry, now)
    entry.s = round(s * (1.0 + math.log1p(elapsed / s)), 4)
    entry.last = today_str(now)
    entry.n = int(getattr(entry, "n", 0) or 0) + 1


def apply_weak_hit(entry, now=None) -> None:
    """弱命中（只进了注入块、回复里没提到）：★2026-12-29 起**不算一次成功提取**。

    旧口径写 ``t=今天``、``n+=1``、``s×1.05`` —— 而每轮注入的最多 4 条天天被选中，结果
    ``t`` 永远重置为今天（R 恒为 1）、``n`` 涨到几十、``s`` 越滚越大 ⇒ 所有记忆永远活跃、
    遗忘从不发生。现在：**不改 ``t`` / 不改 ``n``**，只在条目已经不新鲜时微微加固
    ``s × (1 + (WEAK_HIT_FACTOR - 1) × (1 - R))``（越鲜活加成越小，R=1 时原样不动）。
    """
    if is_immune(entry):
        return
    try:
        s = max(float(getattr(entry, "s", INITIAL_STABILITY)), _MIN_STABILITY)
    except (TypeError, ValueError):
        s = INITIAL_STABILITY
    r = retrievability(entry, now)
    gain = 1.0 + (WEAK_HIT_FACTOR - 1.0) * max(0.0, 1.0 - r)
    entry.s = round(s * gain, 4)


def wake_dormant(entry, now=None) -> None:
    """沉睡被关键词命中而唤醒：稳定性减半、提取时间重置为今天（R 回到 1）。"""
    if is_immune(entry):
        return
    try:
        s = float(getattr(entry, "s", INITIAL_STABILITY) or INITIAL_STABILITY)
    except (TypeError, ValueError):
        s = INITIAL_STABILITY
    entry.s = round(max(s * DORMANT_WAKE_FACTOR, _MIN_STABILITY), 4)
    entry.last = today_str(now)


__all__ = [
    "ACTIVE", "ACTIVE_THRESHOLD", "BETA_CONSOLIDATED", "BETA_UNCONSOLIDATED",
    "DISTANT_THRESHOLD", "DORMANT", "DORMANT_WAKE_FACTOR", "FORGOTTEN",
    "FORGOTTEN_THRESHOLD", "FORGET_MAX_EXTRACTIONS", "FORGET_MIN_AGE_DAYS",
    "IMMUNE_KINDS", "INITIAL_STABILITY", "KINDS", "WEAK_HIT_FACTOR",
    "age_days", "apply_strong_hit", "apply_weak_hit", "as_date", "as_datetime",
    "days_between", "elapsed_since_extract", "is_consolidated", "is_distant",
    "is_immune", "memory_state", "retrievability", "today_str", "wake_dormant",
]
