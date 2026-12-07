"""敏感信息脱敏：日志、异常、诊断导出共用一套规则。

API Key 只应存在于 `config.json` 和请求头里。它会通过三种意外渠道出现在日志中：
异常消息、OpenAI SDK 的请求摘要、用户把带 `?key=...` 的 URL 粘进配置。
本项目原来的日志设施只负责「留痕」，没有「脱敏」；这里补上一层。
"""
from __future__ import annotations

import copy
import logging
import re

_KEY_PATTERNS = (
    # OpenAI / DeepSeek / Moonshot 等 `sk-...`
    re.compile(r"\bsk-[A-Za-z0-9][A-Za-z0-9_-]{7,}\b"),
    # GitHub token（诊断文本里可能带 release / 代理报错）
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    # Authorization: Bearer ...
    re.compile(r"(?i)(\bBearer\s+)([A-Za-z0-9._~+/-]{8,})"),
    # api_key= / token= / access_token= 之类的 URL 查询参数或 JSON 片段
    re.compile(
        r"(?i)(\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|token|secret)\b"
        r"\s*[\"']?\s*[:=]\s*[\"']?)([^&\s\"',}]+)"
    ),
)


def mask_secret(value, *, keep_prefix: int = 3, keep_suffix: int = 4) -> str:
    """保留少量首尾字符，中间替换为 `…`；短值直接全遮。"""
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= keep_prefix + keep_suffix + 2:
        return "***"
    return text[:keep_prefix] + "…" + text[-keep_suffix:]


def _redact_match(match: re.Match) -> str:
    text = match.group(0)
    if match.lastindex:
        prefix = match.group(1)
        secret = match.group(2)
        return prefix + mask_secret(secret)
    return mask_secret(text)


def redact(text) -> str:
    """把字符串里像密钥的片段替换掉。对普通文本是恒等变换。"""
    out = str(text or "")
    if not out:
        return out
    for pattern in _KEY_PATTERNS:
        out = pattern.sub(_redact_match, out)
    return out


def redact_bytes(payload: bytes) -> bytes:
    """UTF-8 文本脱敏；非 UTF-8 内容原样返回，绝不因脱敏把日志写崩。"""
    try:
        return redact(payload.decode("utf-8")).encode("utf-8")
    except UnicodeDecodeError:
        return payload


def redact_mapping(value):
    """递归复制并脱敏字典 / 列表里所有字符串。"""
    if isinstance(value, dict):
        return {redact(k) if isinstance(k, str) else k: redact_mapping(v)
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact_mapping(v) for v in value]
    if isinstance(value, tuple):
        return tuple(redact_mapping(v) for v in value)
    if isinstance(value, str):
        return redact(value)
    return copy.deepcopy(value)


def redact_config(cfg: dict) -> dict:
    """给诊断导出用：保留配置结构，API Key 只留可辨识的首尾。"""
    out = copy.deepcopy(cfg) if isinstance(cfg, dict) else {}
    apis = out.get("apis")
    if isinstance(apis, dict):
        for entries in apis.values():
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if isinstance(entry, dict) and entry.get("api_key"):
                    entry["api_key"] = mask_secret(entry["api_key"])
    return redact_mapping(out)


class RedactingFormatter(logging.Formatter):
    """格式化后再脱敏：能覆盖 `exc_info` 打出的完整 traceback。"""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


__all__ = [
    "RedactingFormatter",
    "mask_secret",
    "redact",
    "redact_bytes",
    "redact_config",
    "redact_mapping",
]
