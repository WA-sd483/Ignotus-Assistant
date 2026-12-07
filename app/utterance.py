"""语音文本的归一化、断句合并与去重（纯函数 / 纯状态机，不碰 Qt / 音频设备）。

为什么需要这一层（2026-10-18）：
    VAD 把「休息吧」切成「休息」+「吧」两段时，两段都不命中休眠词，于是各走一次普通 AI 分支
    —— 用户看到的就是「说了一次休息，AI 多回了一次」。这里用「短句先缓存 + 合并 + 去重」
    把这种碎片拼回一句，再交给 `main.on_text()`。

★这一层只做「形态」处理，不认识具体指令：指令判定在 `app/command_registry.py`。
"""
import re
import time

_PUNCT_RE = re.compile(r"[\s\W_]+", re.UNICODE)

# 单字噪声：VAD 常把这些尾巴单独切成一段。它们不该触发 AI，也不该被当成命令。
NOISE_WORDS = frozenset(("吧", "啊", "呀", "了", "呢", "哦", "喔", "啦", "嘛", "唉", "嗯", "呃"))

# 这些短句本身就是完整命令：不要为了「可能还有后半句」而拖延（倒计时里的「取消」尤其要快）。
COMPLETE_SHORT = frozenset((
    "取消", "立刻执行", "立即执行", "马上执行",
    "休息", "休息吧", "休息一下", "我休息一下", "我先休息了",
    "睡", "睡吧", "睡觉", "晚安", "睡了", "休眠",
    "我要睡", "我要睡了", "我睡了", "我睡觉了",
    "关机", "重启", "注销", "锁屏",
))

# 以这些词结尾 = 明显还没说完（用户在等后半句：打开… / 休息…）。
INCOMPLETE_TAILS = (
    "打开", "启动", "运行", "关闭", "退出", "开启", "进入",
    "帮我", "给我", "请", "麻烦", "搜索", "查询", "查", "搜",
    "取消", "立刻", "立即", "马上", "我要", "我想",
)

# 以这些词开头且只比动词多一个字 = 可能是「打开 + 软件名」被切开，先等 merge_window 看后续。
# ★「打开微信 / 打开绝区零」这种已经有宾语的，不应再等 —— 否则每条打开命令都白等 0.6s。
VERB_STARTS = (
    "打开", "启动", "运行", "关闭", "退出", "开启", "进入",
    "搜索", "查询", "查", "搜", "看看", "查看", "列出",
)

COMPLETE_TAILS = ("吧", "啦", "了", "呀", "哦", "喔", "吗", "呢", "嘛")


def normalize(text, wake_words=()) -> str:
    """统一成「无标点、无空白、小写」的比较形态，并去掉唤醒词。"""
    value = str(text or "").strip().lower()
    value = _PUNCT_RE.sub("", value)
    for word in sorted((_norm_word(w) for w in (wake_words or ()) if w), key=len, reverse=True):
        if word:
            value = value.replace(word, "")
    return value


def _norm_word(text) -> str:
    return _PUNCT_RE.sub("", str(text or "").strip().lower())


def is_noise(text) -> bool:
    """单字语气词 / 空串 = 噪声，不派发。"""
    norm = normalize(text)
    return not norm or norm in NOISE_WORDS


def looks_incomplete(text) -> bool:
    """这句是否像「还没说完」，值得在 merge_window 内等下一段。

    规则刻意保守：
    - 已在 `COMPLETE_SHORT` 的完整命令 → 不等；
    - 以「吧/啦/了/呀/吗」等收尾 → 认为完整；
    - 以「打开/帮我…」收尾 → 明显缺宾语，等；
    - 「打开 + 只多一个字」→ 可能软件名刚起头，等 merge_window；
    - 其余（包括「你好」）→ 立即派发，不为了短句凭空增加延迟。
    """
    norm = normalize(text)
    if not norm:
        return False
    if norm in COMPLETE_SHORT:
        return False
    if norm.endswith(COMPLETE_TAILS):
        return False
    if any(norm.endswith(tail) for tail in INCOMPLETE_TAILS):
        return True
    for verb in VERB_STARTS:
        if norm.startswith(verb):
            return len(norm) <= len(verb) + 1
    return False


class UtteranceAssembler:
    """把 VAD 的碎片段拼成一句：短句缓存 `merge_window` 秒，重复文本 `dedup_window` 秒内只派发一次。

    ★时间由调用方传入（`now`），便于测试完全不依赖真实时钟。
    """

    def __init__(self, merge_window: float = 0.6, dedup_window: float = 0.35):
        # ★去重窗口不能太长：用户有意在 0.45s 后再喊一次唤醒词是**正常交流**
        #   （2026-09-27 口径「再喊一次唤醒词要当普通话说」）。0.35s 只挡同段重复回调。
        self.merge_window = float(merge_window)
        self.dedup_window = float(dedup_window)
        self._pending = ""
        self._pending_at = 0.0
        self._recent = {}

    def feed(self, text: str, now: float | None = None) -> list[str]:
        """喂一段识别结果，返回**本次应派发**的文本（0 或 1 条，极少数情况 2 条）。"""
        now = time.monotonic() if now is None else float(now)
        norm = normalize(text)
        if not norm or norm in NOISE_WORDS:
            return []

        out = []
        if self._pending:
            # 完全相同的一段（ASR 重复回调）→ 只把等待时间往后挪，不拼成两遍。
            if norm == normalize(self._pending):
                self._pending_at = now
                return []
            if now - self._pending_at <= self.merge_window:
                self._pending += str(text)
                self._pending_at = now
                if not looks_incomplete(self._pending):
                    out.extend(self._flush_text(now))
                return out
            out.extend(self._flush_text(now))

        if looks_incomplete(text):
            self._pending = str(text)
            self._pending_at = now
            return out
        emitted = self._emit(text, now)
        if emitted:
            out.append(emitted)
        return out

    def flush(self, now: float | None = None) -> list[str]:
        """把缓存里已经等够 `merge_window` 的那句派发出去。"""
        now = time.monotonic() if now is None else float(now)
        if not self._pending or now - self._pending_at < self.merge_window:
            return []
        return self._flush_text(now)

    def _flush_text(self, now: float) -> list[str]:
        text, self._pending, self._pending_at = self._pending, "", 0.0
        emitted = self._emit(text, now)
        return [emitted] if emitted else []

    def _emit(self, text: str, now: float) -> str | None:
        norm = normalize(text)
        if not norm or norm in NOISE_WORDS:
            return None
        last = self._recent.get(norm)
        if last is not None and now - last < self.dedup_window:
            return None
        self._recent[norm] = now
        if len(self._recent) > 32:
            # 只保留最近 32 条，防止长时间运行无限增长。
            self._recent = {k: v for k, v in self._recent.items()
                            if now - v < self.dedup_window}
        return str(text).strip()
