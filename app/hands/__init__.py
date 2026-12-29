# -*- coding: utf-8 -*-
"""手部操作（2026-12-18，按《IgnotusAssistant-手部操作方案-2026-12-18.md》第二版）。

用户口径（覆盖方案里的「确认卡」部分）：**所有操作都不需要确认卡** ——
危险级并入直接执行、第一次打开开关也不弹卡。禁止级（密码框 / 关机类控件 /
手不碰的窗口）仍然永远不碰。

模块分工：
    protocol.py  标记、给模型的提示、灰字文案、操作记录（纯字符串）
    snapshot.py  带编号的控件清单 / 指纹 / 新清单里找回控件（纯数据）
    safety.py    两级风险、受保护窗口、统一入口判断、步数上限
    task.py      任务进度（步数 / 连续失败 / 编号失效 / 取消）
    windows.py   Win32 窗口枚举 / 查找 / 恢复 / 提到最前
    mouse.py     真实鼠标 / 遮挡检查 / 最近有没有动鼠标键盘
    uia.py       UI Automation（ctypes）：读控件 / SetValue / WindowPattern.Close
    actor.py     读清单 + 执行一个动作 + 四样对照判断是否成功
"""
from __future__ import annotations

from . import protocol, safety, snapshot  # noqa: F401

__all__ = ["protocol", "safety", "snapshot"]
