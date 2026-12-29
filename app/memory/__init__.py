"""长期记忆与遗忘（2026-12-16，按《IgnotusAssistant「记忆与遗忘」方案》v0.3）。

本包只用标准库：``store`` 落盘、``model`` 遗忘模型、``scan`` 安检与禁词清洗、
``inject`` 检索与注入、``curate`` 抽取与巩固护栏、``guard`` 人设出界检测与熔断、
``manager`` 把上述纯函数接到运行期（异步抽取 / 角色隔离 / 失败只记日志）。

数据在用户目录（``%LOCALAPPDATA%\\IgnotusAssistant\\memory\\<role_key>\\``），
**不进仓库**；测试用 ``IGNOTUS_MEMORY_DIR`` 指到临时目录。
"""
from __future__ import annotations

__all__ = [
    "curate",
    "guard",
    "inject",
    "manager",
    "model",
    "scan",
    "store",
]
