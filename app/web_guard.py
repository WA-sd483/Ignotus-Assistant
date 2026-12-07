"""把「用户输入的网址」和「API 端点」收束到 http/https。

桌宠会打开网页、收藏夹、API 端点，也会把异常文本回给模型。`os.startfile` 与
`webbrowser` 对 `file:` / `javascript:` / 自定义协议并不总是拒绝；输入一旦来自书签文件
或手输配置，就值得在入口处只放行 http/https。
"""
from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit

ALLOWED_WEB_SCHEMES = frozenset({"http", "https"})


def normalize_web_url(raw) -> str | None:
    """把常见网址规范化；不是 http/https 或没有主机名时返回 `None`。"""
    text = str(raw or "").strip().strip('"').strip("'")
    if not text:
        return None
    if text.lower().startswith("www."):
        text = "https://" + text
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    if parts.scheme.casefold() not in ALLOWED_WEB_SCHEMES:
        return None
    if not parts.hostname:
        return None
    try:
        parts.port  # 触发非法端口校验
    except ValueError:
        return None
    return urlunsplit((parts.scheme.casefold(), parts.netloc, parts.path,
                       parts.query, parts.fragment))


def is_safe_web_url(raw) -> bool:
    """是否可作为浏览器目标打开。"""
    return normalize_web_url(raw) is not None


def normalize_base_url(raw, default: str | None = None) -> str | None:
    """规范化 OpenAI 兼容端点：只允许 http/https，去掉末尾 `/`。

    端点允许带路径（`/v1`、`/api/paas/v4`），因此不能复用 `normalize_web_url`
    的「浏览器网址」语义，只在协议与主机上做同样的把关。
    """
    url = normalize_web_url(raw)
    if url is None:
        return default
    return url.rstrip("/")


__all__ = [
    "ALLOWED_WEB_SCHEMES",
    "is_safe_web_url",
    "normalize_base_url",
    "normalize_web_url",
]
