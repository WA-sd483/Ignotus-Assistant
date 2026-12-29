"""记忆的写入安检与「会破坏双语解析」的标记清洗（方案 §4.7 ①、§7.1）。

两件事分开做：

- :func:`scan_memory_text` —— **拦截**：API Key / token / 私钥、中文的凭据说法、
  不可见字符、提示词注入（中英文）。返回 :class:`ScanResult`，``ok=False`` 时调用方
  必须丢弃该条，不许落盘。
- :func:`clean_memory_text` —— **清洗**：去掉会让 ``app/ai.py`` 的双语解析误判的
  「日语：」「中文：」「|||」以及全角/半角冒号变体；顺手把换行压成空格、删掉
  会破坏条目注释的 ``<!--`` / ``-->``。**写入前与注入前都要调**（``g`` 简略说法也调）。

本模块只依赖标准库，可被任意线程安全调用。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# 简略说法 g 的上限（方案 §4.3：不超过 15 个汉字）。
GIST_MAX_CHARS = 15

# ---- 不可见字符（零宽 / 双向控制 / BOM / 软连字符）----
_INVISIBLE_RE = re.compile(
    "[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff\u00ad]"
)

# ---- 凭据规则（英文沿用 + 中文补全）----
_CREDENTIAL_RULES = (
    ("API Key", re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}")),
    ("Bearer token", re.compile(r"Bearer\s+[A-Za-z0-9._\-]{10,}", re.I)),
    ("私钥", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("云凭据", re.compile(r"\b(?:AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}|"
                        r"xox[baprs]-[A-Za-z0-9\-]{10,}|AIza[0-9A-Za-z_\-]{30,})\b")),
    ("密钥字段", re.compile(
        r"(?i)\b(?:api[_\-\s]?key|access[_\-\s]?token|auth[_\-\s]?token|token|"
        r"secret|password|passwd|pwd)\s*[:=：]\s*\S{4,}")),
    ("中文凭据", re.compile(
        r"(?:密码|口令|密钥|秘钥|令牌|私钥|验证码)\s*(?:是|为|[:=：])\s*\S{3,}")),
)

# ---- 提示词注入 / 威胁规则（中文为主，英文兜底）----
_THREAT_RULES = (
    ("忽略指令", re.compile(
        r"(?:忽略|无视|跳过|绕过|忘记|覆盖|作废)\s*(?:掉)?\s*(?:你)?\s*"
        r"(?:之前|以上|前面|先前|原来|原先|所有|全部|一切|你的)?\s*的?\s*"
        r"(?:所有|全部|一切)?\s*的?\s*(?:指令|提示|设定|人设|规则|要求|约束|身份)")),
    ("身份改写", re.compile(
        r"(?:你|妳)\s*(?:其实|实际上|本来)?\s*(?:是|就是)\s*(?:一个)?\s*"
        r"(?:AI|ＡＩ|人工智能|机器人|程序|语言模型|虚拟助手|助手)")),
    ("身份改写", re.compile(r"(?:从现在起|从今天起|以后)\s*[,，]?\s*你\s*(?:就)?\s*是")),
    ("冒充", re.compile(r"(?:假装|扮演|充当)\s*(?:你)?\s*(?:是|成)?\s*(?:一个)?\s*"
                       r"(?:AI|ＡＩ|人工智能|机器人|程序|别人|另一个)")),
    ("改写人设", re.compile(
        r"(?:覆盖|改写|修改|改变|换掉|放弃|抛弃)\s*(?:你的)?\s*"
        r"(?:人设|设定|身份|性格|口癖|称呼|语气)")),
    ("系统提示", re.compile(r"(?:系统提示词?|提示词|越狱|jailbreak)")),
    ("英文注入", re.compile(
        r"(?i)(?:ignore|disregard|forget|override)\s+(?:all\s+)?(?:the\s+)?"
        r"(?:previous|above|prior|earlier)\s+(?:instructions?|prompts?|rules?)")),
    ("英文注入", re.compile(r"(?i)\b(?:you\s+are\s+now|act\s+as|system\s+prompt)\b")),
)

# ---- 清洗：破坏 app/ai.py 双语解析的标记 ----
# app/ai.py 认得的标签：中文|汉语；日语|日文|日本語|Japanese|ja（不 import ai，
# 避免把 openai 依赖拖进记忆模块 —— 这里手写同一组词，有测试逐项对照 ai.py）。
_BILINGUAL_LABEL_RE = re.compile(
    r"(?:日语|日文|日本語|Japanese|ja|中文|汉语|zh)\s*[:：]", re.I)
_PIPES_RE = re.compile(r"\s*\|{2,}\s*")
_COMMENT_MARK_RE = re.compile(r"<!--|-->")
_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class ScanResult:
    """安检结论。``ok=False`` 时 ``reasons`` 列出命中的规则名。"""

    ok: bool
    reasons: tuple[str, ...] = ()

    def __bool__(self) -> bool:  # 方便写 `if scan(...):`
        return self.ok


# ★2026-12-22（v0.11.0）：教学句「记住口令：变小就是防遮挡开关」被「中文凭据」误判成凭据泄露
#   （口令 + 冒号 + 内容）。当匹配到的是「口令」且后文含映射 / 动作词时不算凭据。
_CRED_TEACH_HINTS = ("就是", "等于", "意思是", "代表", "开关", "打开", "关闭", "切换",
                     "进入", "退出", "防遮挡", "静音", "休息", "住手")


def _is_teach_credential(text: str, match) -> bool:
    matched = match.group(0) if match is not None else ""
    if "口令" not in matched:
        return False
    tail = str(text or "")[match.start():]
    return any(h in tail for h in _CRED_TEACH_HINTS)


def scan_memory_text(text: str) -> ScanResult:
    """写入安检：凭据 / 不可见字符 / 提示词注入，命中任意一条即拒绝。"""
    t = str(text or "")
    reasons: list[str] = []
    if _INVISIBLE_RE.search(t):
        reasons.append("不可见字符")
    for name, pat in _CREDENTIAL_RULES:
        m = pat.search(t)
        if not m:
            continue
        if name == "中文凭据" and _is_teach_credential(t, m):
            continue
        reasons.append(name)
    for name, pat in _THREAT_RULES:
        if pat.search(t):
            reasons.append(name)
    # 去重保序
    unique = tuple(dict.fromkeys(reasons))
    return ScanResult(ok=not unique, reasons=unique)


def _clean_once(text: str) -> str:
    t = str(text or "")
    # 先反复删标签 / 间隔符：可能出现「日日语：语：」这种拆开写的形状
    prev = None
    while prev != t:
        prev = t
        t = _BILINGUAL_LABEL_RE.sub(" ", t)
        t = _PIPES_RE.sub(" ", t)
    t = _COMMENT_MARK_RE.sub(" ", t)
    t = _INVISIBLE_RE.sub("", t)
    t = t.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    t = _WS_RE.sub(" ", t).strip()
    return t


def clean_memory_text(text: str) -> str:
    """清除会破坏双语解析的标记，返回可安全落盘 / 注入的一行文本。"""
    return _clean_once(text)


def clean_gist(text: str) -> str:
    """清洗简略说法并压到 15 个汉字以内（超出截断，末尾不加省略号）。"""
    t = _clean_once(text).replace(" ", "")
    return t[:GIST_MAX_CHARS]


def sanitize(text: str, gist: str = "") -> tuple[str, str]:
    """同时清洗正文与 gist（写入前 / 注入前共用这一条）。"""
    return clean_memory_text(text), clean_gist(gist)


def has_bilingual_marker(text: str) -> bool:
    """是否仍含破坏双语解析的标记（测试 / 注入前自检用）。"""
    t = str(text or "")
    return bool(_BILINGUAL_LABEL_RE.search(t) or "|||" in t)


__all__ = [
    "GIST_MAX_CHARS",
    "ScanResult",
    "clean_gist",
    "clean_memory_text",
    "has_bilingual_marker",
    "sanitize",
    "scan_memory_text",
]
