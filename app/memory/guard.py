"""人设出界检测与「记忆熔断」（方案 §5.2 第四道、§5.3）。

回复是边生成边显示的，出错后收不回来 —— 这一道只做**发现并止损**：

1. 回复完成后，用固定词表检查**中文部分**（:data:`OUT_OF_BOUNDS_TERMS`）。
2. 命中 ⇒ 记日志 + 界面提示（由 manager 发）。
3. **记忆熔断**：如果出界只发生在注入了记忆的那些轮次（``oob_without_memory == 0``），
   自动关闭该角色的记忆注入，并给出原因；复查后可在「设置 → 记忆管理」手动重新打开。

词表是保守的：只抓明显的出界说法，不判断语气是否活泼，也不判断口癖用得对不对。
本模块是纯函数，状态字典由 ``store.load_state/save_state`` 持久化。
"""
from __future__ import annotations

# 固定词表（方案 §5.2 第四道点名「机器人」「人工智能」「我是程序」「记忆库」
# 「数据库」「系统提示」，另补两个同类说法「我是AI」「语言模型」）。
OUT_OF_BOUNDS_TERMS = (
    "机器人", "人工智能", "我是程序", "我是AI", "语言模型",
    "记忆库", "数据库", "系统提示",
)

DEFAULT_STATE = {
    "disabled": False,
    "reason": "",
    "since": "",
    "oob_with_memory": 0,
    "oob_without_memory": 0,
}


def detect_out_of_bounds(zh_text: str) -> list[str]:
    """中文回复里命中的出界词（保持固定词表顺序，去重）。"""
    t = str(zh_text or "")
    return [w for w in OUT_OF_BOUNDS_TERMS if w in t]


def observe_reply(state: dict, zh_text: str, had_memory: bool, today: str) -> dict:
    """观察一条回复，就地更新 ``state`` 并返回本次结论。

    返回 ``{"matches": [...], "opened": bool, "disabled": bool, "notice": str}``：
    ``opened`` = 本次刚触发熔断（调用方据此提示用户「已暂停记忆注入」）。
    """
    matches = detect_out_of_bounds(zh_text)
    if not matches:
        return {"matches": [], "opened": False,
                "disabled": bool(state.get("disabled")), "notice": ""}
    if had_memory:
        state["oob_with_memory"] = int(state.get("oob_with_memory", 0) or 0) + 1
    else:
        state["oob_without_memory"] = int(state.get("oob_without_memory", 0) or 0) + 1
    opened = False
    already_disabled = bool(state.get("disabled"))
    if (not already_disabled and had_memory
            and int(state.get("oob_without_memory", 0) or 0) == 0):
        state["disabled"] = True
        state["reason"] = ("回忆里出现了让角色出界的说法（" + "、".join(matches) + "）")
        state["since"] = str(today or "")
        opened = True
    terms = "、".join(matches)
    if opened:
        notice = (f"（回复里出现了「{terms}」这样的说法。已暂停这段回忆的注入；"
                  "复查后可以在「设置 → 记忆管理」里重新打开。）")
    elif state.get("disabled"):
        notice = f"（回复里出现了「{terms}」这样的说法，已记录。）"
    else:
        notice = (f"（回复里出现了「{terms}」这样的说法，已记录。"
                  "这次没有带上回忆，所以不会因此关闭回忆。）")
    return {"matches": matches, "opened": opened,
            "disabled": bool(state.get("disabled")), "notice": notice}


def reopen(state: dict) -> dict:
    """复查后手动重新打开被熔断的记忆注入（清空出界计数与原因）。"""
    state = dict(DEFAULT_STATE) | dict(state or {})
    state["disabled"] = False
    state["reason"] = ""
    state["since"] = ""
    state["oob_with_memory"] = 0
    state["oob_without_memory"] = 0
    return state


__all__ = ["DEFAULT_STATE", "OUT_OF_BOUNDS_TERMS", "detect_out_of_bounds",
           "observe_reply", "reopen"]
