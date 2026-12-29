# -*- coding: utf-8 -*-
"""手部任务的进度状态（纯数据，不碰系统、不 import Qt）。

方案 §3 / §5.2 / §6.5 / §6.6 的可离线测试部分：
  - 编号只在紧跟的那一轮有效（`sent_gen == gen` 才算）；
  - 一个任务最多 5 步（可设 1~20）；
  - 连续两步没做成即停；
  - 「住手 / 关掉开关」⇒ `cancel()` 让 token 作废，迟到的结果对不上号被丢弃。
"""
from __future__ import annotations

from . import protocol, safety


class HandsTask:
    """一次「手部任务」的进度（从第一句【看窗口】到最终回答）。"""

    def __init__(self, max_steps: int = safety.DEFAULT_MAX_STEPS):
        self.max_steps = max(safety.MIN_MAX_STEPS, min(safety.MAX_MAX_STEPS, int(max_steps)))
        self.active = False
        self.token = 0
        self.key = ""
        self.gen = 0
        self.sent_gen = 0
        self.steps = 0
        self.fails = 0
        self.records = []
        self.title = ""
        self.stop_reason = ""
        self.busy = False

    # ---- 生命周期 ----
    def start(self, key: str, title: str) -> int:
        """开始 / 继续一个任务，返回任务 token。

        已在做（active）时只换目标窗口，步数与记录留着（同一个任务）；
        新任务则 token += 1（旧任务在途结果全部作废）、计数清零。
        """
        if not self.active:
            self.token = int(self.token) + 1
            self.active = True
            self.steps = 0
            self.fails = 0
            self.records = []
            self.stop_reason = ""
            self.gen = 0
            self.sent_gen = 0
        self.key = str(key)
        self.title = str(title or "")
        self.gen = int(self.gen) + 1
        self.sent_gen = 0
        self.busy = True
        return self.token

    def next_gen(self) -> int:
        self.gen = int(self.gen) + 1
        self.sent_gen = 0
        return self.gen

    def mark_sent(self) -> None:
        """这一代清单已经交给模型（只有这一次它给的编号有效）。"""
        self.sent_gen = int(self.gen)

    def invalidate(self) -> None:
        """让当前清单失效（清空 sent_gen），再读一次才有新编号。"""
        self.sent_gen = 0

    def can_operate(self) -> bool:
        """模型此刻给的【操作】编号是否有效：必须刚看过清单且没被新读取顶掉。"""
        return bool(self.active and self.gen > 0 and self.sent_gen == self.gen)

    def cancel(self, reason: str = "cancelled", *, count_step: bool = False) -> str:
        """停止当前任务：token + 1（在途结果一律对不上号）、记下停止原因。返回操作记录文字。"""
        if reason:
            self.stop_reason = reason
        self.active = False
        self.busy = False
        self.invalidate()
        self.token = int(self.token) + 1
        return self.record_text()

    # ---- 步数 / 连续失败 ----
    def note(self, result: str, *, counted: bool = True) -> str:
        """记一步的结果。`result` ∈ ok / uncertain / failed / ""；返回停止原因（空 = 继续）。"""
        if result in ("ok", "uncertain"):
            self.fails = 0
        elif result == "failed":
            self.fails = int(self.fails) + 1
        if counted:
            self.steps = int(self.steps) + 1
        if self.active and self.steps >= self.max_steps:
            return "step_limit"
        if self.active and self.fails >= 2:
            return "two_fails"
        return ""

    def add_record(self, entry: dict) -> None:
        if isinstance(entry, dict) and entry.get("what"):
            self.records.append(entry)

    def took_step(self, result: str, entry: dict = None, *, counted: bool = True) -> str:
        """记一步 + 记一条记录；返回停止原因（空 = 继续）。"""
        if entry:
            self.add_record(entry)
        return self.note(result, counted=counted)

    # ---- 记录 ----
    def record_text(self) -> str:
        reason = protocol.stop_reason_text(self.stop_reason, self.steps) if self.stop_reason else ""
        return protocol.build_record(self.records, reason)

    def stop_text(self) -> str:
        """「住手」后回复模型的结果说明（做到哪一步了）。"""
        reason = protocol.stop_reason_text(self.stop_reason or "user_stop", self.steps)
        text = protocol.build_record(self.records, reason)
        return text or f"老师让她住手。已经做到第 {self.steps} 步。"


__all__ = ["HandsTask"]
