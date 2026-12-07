"""危险操作倒计时期间的语音指令解析（纯函数，不碰 Qt / 文件 / 网络）。

倒计时窗口只允许两种意图：取消 / 立即执行。这里用“槽位语法 + 数据词表”，
不做整句白名单：新增说法只改下面的词表，不改判定流程。
"""
import re

CANCEL = "cancel"
RUN_NOW = "run_now"

CANCEL_PHRASES = (
    "取消", "中止", "撤销", "停止执行", "停止", "停下来", "停下", "算了",
    "不执行", "不要执行", "别执行", "不用执行",
    "别关", "别关机", "不要关", "不要关机", "不关机",
    "别重启", "不要重启", "不重启",
    "别注销", "不要注销", "不注销",
    "别锁屏", "不要锁屏", "不锁屏",
)
CANCEL_NEGATIONS = (
    "不要取消", "别取消", "不用取消", "不取消", "先别取消", "暂不取消",
    "不要中止", "别中止", "不用中止",
    "不要撤销", "别撤销", "不用撤销",
)
NEGATIONS = ("不要", "别", "不用", "先别", "暂不", "不是", "不想", "不")
URGENT = ("立刻", "立即", "马上", "现在就", "赶紧", "赶快", "快点", "快", "现在")
ACTIONS = ("执行", "关机", "重启", "注销", "锁屏")
FILLERS = (
    "请", "帮我", "给我", "一下", "吧", "啊", "呀", "呢", "好的", "好",
    "那就", "麻烦", "老师", "了", "掉", "就", "来", "去",
)
_CANCEL_ACTION_RE = re.compile(r"(不要|别|不用|先别|暂不|不想).{0,4}(关机|重启|注销|锁屏)")
_KNOWN = tuple(sorted(set(CANCEL_PHRASES + CANCEL_NEGATIONS + NEGATIONS + URGENT
                         + ACTIONS + FILLERS), key=len, reverse=True))


def _clean(text):
    return re.sub(r"[\s\W]+", "", str(text or ""), flags=re.UNICODE)


def _strip_wake_words(clean, wake_words):
    for word in sorted((_clean(w) for w in (wake_words or ()) if _clean(w)),
                       key=len, reverse=True):
        clean = clean.replace(word, "")
    return clean


def _strip_known(clean):
    for word in _KNOWN:
        clean = clean.replace(word, "")
    return clean


def classify_danger_command(text, wake_words=()):
    """返回 `CANCEL` / `RUN_NOW` / `None`。

    规则顺序（安全优先）：
    1. 先归一化、去唤醒词；
    2. 取消优先；但“不要取消”这类否定取消不算；
    3. 有否定 + 紧急/动作 ⇒ None（例如“不要立刻执行”不能执行）；
    4. 紧急 + 动作，且去掉已知词后没有别的宾语 ⇒ RUN_NOW；
    5. 其余一律 None（例如“取消静音模式”不会被误当成取消关机）。
    """
    clean = _strip_wake_words(_clean(text), wake_words)
    if not clean:
        return None

    cancel_hit = any(w in clean for w in CANCEL_PHRASES) or bool(
        _CANCEL_ACTION_RE.search(clean))
    cancel_negated = any(w in clean for w in CANCEL_NEGATIONS)
    if cancel_hit and not cancel_negated and not _strip_known(clean):
        return CANCEL

    if any(w in clean for w in NEGATIONS):
        return None

    urgent = any(w in clean for w in URGENT)
    action = any(w in clean for w in ACTIONS)
    if urgent and action and not _strip_known(clean):
        return RUN_NOW
    return None
