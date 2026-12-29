# -*- coding: utf-8 -*-
"""学习到的本地口令别名（2026-12-20 用户需求；2026-12-21 按《口令别名与角色自建功能方案》扩成 v2）。

用户报：角色记忆里已经记住「变大变小」是开关防遮挡模式的指令，但说「变大变小」时
并不会真的切防遮挡 —— 因为本地控制只认 `app/data/commands.json` 里**写死的说法**。
本模块为这类「老师教过的自定义说法」开一条受控的学习通道：

- **只映射到已有动作**（代码枚举是唯一真源）：
  1. `intent`：10 个本地控制（`INTENT_LABELS`）；
  2. `setting`：通用设置里显式声明了 `learn_actions` 的项（`patpat_mode` / `lock_pet` /
     `auto_start` / `reset_pet_pos`，见 `settings_registry.SettingSpec.learn_actions`）；
  3. `action`：★2026-12-22（v0.11.1）「打开某样东西」——**只收本机已有明确目标的打开类动作**
     （`open_app` / `open_url` / `open_path`，即 `tools.detect_action` 能解析出的强动作，例如
     「打开抖音」「打开记事本」）。账本只存那句指令原文（≤40 字），**命中时重新解析**再执行，
     所以不是任意脚本，也覆盖不了内置说法；`search` 兜底 / 歧义 / 系统命令一律不收。
  永不放权：`system_commands` / `search` / 带自由文本参数的非打开动作。
- **两个来源**（合并、账本优先）：
  1. 持久账本 v2：`memory_root()/learned_commands.json`（按角色存）—— 模型在老师教口令时
     输出 `【记住指令】说法 | 操作`，`main` 校验后调 `remember()` 落盘；读 v1 向后兼容；
  2. 已有记忆：扫描 `memory.md` 条目与 `knowledge.md` 知识卡里形如「老师说“变大变小”是开关
     防遮挡模式的指令」的句子（带引号 + 定义词 + 明确操作关键词）—— **只读兜底**、不改记忆文件。
- 命中方式：唤醒词 / 控制前缀去掉后**整句精确匹配**（允许末尾语气词与封闭的礼貌后缀
  `一下 / 一遍 / 好不好 / 行不行 / 可以吗 / 好吗 / 谢谢`）；不做模糊相似，避免误触。
- 内置指令永远优先：`main.on_command` 先调内置 `match_control` / `match_setting_command`，
  没命中才来这里；学习了也不能覆盖内置说法、改参数类型或提权。

所有读写都不抛到主流程：坏了当没有，返回 None / 空表。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time

from . import command_registry, settings_registry
from .logging_setup import get_logger

LOG = get_logger("learned_commands")

FILE_NAME = "learned_commands.json"
LEDGER_VERSION = 2
_MAX_ALIAS = 30
_MAX_ALIAS_ZH = 12
_MAX_ENTRIES_PER_ROLE = 64
# ★2026-12-22（v0.11.1）：「打开某样东西」动作目标只存指令原文，上限防脏数据。
_MAX_ACTION_TEXT = 40
OPEN_ACTION_TYPES = ("open_app", "open_url", "open_path")
_LOCK = threading.RLock()
_TRAIL_PARTICLES = "吧呀啊哦喔啦嘛呢了哈"
# 封闭礼貌后缀（方案 §3.4.3）：只认这张表，不做中缀 / 字符 / 拼音相似
_SOFT_SUFFIXES = ("好不好", "行不行", "可以吗", "好吗", "谢谢", "一下", "一遍")

# ★2026-12-21 二改（用户真机测试）：老师真正常说出口的是「试一下变小 / 你变小 / 变小一点」这类
#   带祈使前缀 / 程度后缀的口语。旧版只认整句 + 语气词 + 上面那几个礼貌后缀，结果「变小」虽在
#   账本里，用户说「你变小」「试一下变小」时整句没命中 ⇒ 落到 AI，角色只回台词、没有动作。
#   这里只做**固定词表的边界剥离**（前缀 / 后缀各剥一层，可递归），依然不做中缀 / 编辑距离 / 拼音模糊。
_LEARN_PREFIXES = (
    "你试一下", "你试一试", "你试试看", "你试试", "帮我试一下", "帮我试一试", "帮我试试",
    "给我试一下", "给我试一试", "给我试试", "测试一下", "测试下", "试一下", "试一试",
    "试试看", "试试", "试下", "试着", "你帮我", "请帮我", "麻烦你", "给我", "帮我",
    "请你", "快点", "赶紧", "马上", "立刻", "现在", "那就", "然后", "接着",
    "你", "您", "快", "先", "再", "来", "去", "那", "请", "麻烦",
    # ★2026-12-22（v0.11.0）：口语条件 / 重复前缀（「又挡到画面了」「如果挡到画面了」）
    #   与条件后缀「的话 / 的时候」一起，仍只剥固定词表、不做中缀 / 模糊。
    "又", "如果", "要是", "假如", "每次", "当",
)
_LEARN_SUFFIXES = _SOFT_SUFFIXES + (
    "一点儿", "一点点", "一点", "一些", "一下子", "一下下", "下", "些", "点",
    "试试看", "试一试", "试一下", "试试", "看看", "的话", "的时候",
)

# 可被学习的本地控制白名单（→ 用户可读标签）。
# 新增可学习操作时：这里加一条 + commands.json 有同名 intent（或 main 有处理分支）。
INTENT_LABELS = {
    "power_save_toggle": "开关防遮挡模式",
    "power_save_on": "进入防遮挡模式",
    "power_save_off": "退出防遮挡模式",
    "mute_toggle": "开关静音模式",
    "mute_on": "开启静音模式",
    "mute_off": "关闭静音模式",
    "live_on": "开始实时视觉",
    "live_off": "停止实时视觉",
    "sleep": "休息",
    "hands_stop": "住手",
}

# 只在提示词里展示的操作名（模型写中文即可，resolve_intent / resolve_target 认）。
_INTENT_HINTS = (
    ("防遮挡开", "power_save_on"),
    ("防遮挡关", "power_save_off"),
    ("防遮挡开关", "power_save_toggle"),
    ("静音开", "mute_on"),
    ("静音关", "mute_off"),
    ("静音开关", "mute_toggle"),
    ("开始实时看", "live_on"),
    ("停止实时看", "live_off"),
    ("休息", "sleep"),
    ("住手", "hands_stop"),
)

# 入表校验的停用词（宁多勿少；防「好 / 嗯 / 那个」这类型被学成动作）
STOPWORDS = frozenset({
    "好", "好的", "好吧", "行", "行吧", "行呀", "嗯", "嗯嗯", "对", "是", "是的",
    "可以", "不可以", "不", "不要", "别", "不用", "那个", "这个", "一下", "谢谢",
    "知道", "明白", "哦", "哦哦", "啊", "吧", "呢", "了", "嘛", "哈", "好呀",
    "没问题", "收到", "懂了", "你好", "在吗", "再见", "拜拜",
})

_QUOTED_RE = re.compile(r"[“「『‘\"]([^”」』’\"\n]{1,30})[”」』’\"]")
_DEF_HINTS = ("指令", "命令", "意思是", "就是让", "指的是", "代表", "用来", "当作",
              "定为", "设为", "以后说", "叫作", "叫做", "口令", "就是")

# 通用设置操作关键词（配合 `SettingSpec.learn_actions` 白名单；每项都必须有声明才收）
_SETTING_KEYWORDS = {
    "patpat_mode": ("patpat", "拍拍模式", "拍拍头", "拍拍", "摸摸模式", "摸摸头", "摸摸"),
    "lock_pet": ("桌宠固定", "固定桌宠", "锁定桌宠", "桌宠锁定", "角色固定", "固定位置",
                 "锁定位置", "桌宠锁"),
    "auto_start": ("开机自启", "开机自启动", "自启动", "开机启动", "开机自动启动", "自动启动"),
    "reset_pet_pos": ("重置角色位置", "重置位置", "角色位置重置", "位置重置", "放回原位",
                      "放回默认位置", "回到原位", "回到默认位置", "恢复默认位置", "复原位置"),
}


class ConflictError(ValueError):
    """同一个说法已经对应另一个目标（不静默覆盖）。"""

    def __init__(self, message: str, existing: dict | None = None):
        super().__init__(message)
        self.existing = dict(existing or {})


def _norm(text) -> str:
    return command_registry.normalize(text)


def _strip_particles(norm: str) -> str:
    out = norm.rstrip(_TRAIL_PARTICLES)
    return out or norm


def _strip_control_prefix(norm: str) -> str:
    spec = command_registry.load_spec()
    return command_registry._strip_prefixes(
        norm, spec.get("control_prefixes") or ())


# ---------------------------------------------------------------------------
# 0) 目标空间：intent（本地控制） + setting（通用设置里显式声明的动作）
# ---------------------------------------------------------------------------

def setting_learn_actions():
    """`[(spec, action, 中文操作名)]`：只取 voice=True 且显式声明了 learn_actions 的项。"""
    out = []
    for spec in settings_registry.voice_settings():
        for action, label in (getattr(spec, "learn_actions", ()) or ()):
            if action and label:
                out.append((spec, str(action), str(label)))
    return out


def learn_hint_operations() -> str:
    """给模型看的「操作只能是这些之一」清单（唯一真源 = 两份白名单，不再手写拷贝）。"""
    parts = [name for name, _intent in _INTENT_HINTS]
    parts.extend(label for _spec, _action, label in setting_learn_actions())
    parts.append("打开某样东西（原样写老师的话，如：打开抖音）")
    return " / ".join(parts)


LEARN_HINT_OPERATIONS = learn_hint_operations()


def intent_label(intent) -> str:
    return INTENT_LABELS.get(str(intent or ""), str(intent or ""))


def target_label(target) -> str:
    """目标的中文说明（界面 / 角色回执共用）。"""
    if isinstance(target, str):
        return intent_label(target)
    if not isinstance(target, dict):
        return str(target or "")
    kind = str(target.get("kind") or "")
    tid = str(target.get("id") or "")
    if kind == "intent":
        return intent_label(tid)
    if kind == "action":
        return str(target.get("text") or "")
    if kind == "setting":
        action = str(target.get("action") or "")
        spec = settings_registry.get_setting(tid)
        if spec is not None:
            for act, label in (getattr(spec, "learn_actions", ()) or ()):
                if str(act) == action:
                    return str(label)
            return spec.title
    return tid


def target_id(target) -> str:
    """日志 / 测试用的紧凑 target 字符串：`intent:<id>` / `setting:<key>:<action>` / `action:<原文>`。"""
    if isinstance(target, str):
        return "intent:" + str(target)
    if not isinstance(target, dict):
        return str(target or "")
    kind = str(target.get("kind") or "")
    tid = str(target.get("id") or "")
    if kind == "setting":
        return f"setting:{tid}:{str(target.get('action') or '')}"
    if kind == "action":
        return "action:" + str(target.get("text") or "")
    return f"{kind}:{tid}"


def validate_target(target) -> dict:
    """校验并归一化目标；不认识 / 越界抛 ValueError。"""
    if isinstance(target, str):
        if target in INTENT_LABELS:
            return {"kind": "intent", "id": target}
        raise ValueError("不认识这个本地操作")
    if not isinstance(target, dict):
        raise ValueError("不认识这个本地操作")
    kind = str(target.get("kind") or "")
    if kind == "intent":
        tid = str(target.get("id") or "")
        if tid not in INTENT_LABELS:
            raise ValueError("不认识这个本地操作")
        return {"kind": "intent", "id": tid}
    if kind == "setting":
        tid = str(target.get("id") or "")
        action = str(target.get("action") or "")
        spec = settings_registry.get_setting(tid)
        if spec is None or not spec.voice:
            raise ValueError("这条通用设置不开放学习")
        allowed = tuple(str(a) for a, _label in (getattr(spec, "learn_actions", ()) or ()))
        if action not in allowed:
            raise ValueError("这条通用设置不支持这个操作")
        return {"kind": "setting", "id": tid, "action": action}
    if kind == "action":
        target_action = resolve_action_target(str(target.get("text") or ""))
        if target_action is None:
            raise ValueError("不认识这个打开动作")
        return target_action
    raise ValueError("不认识这个操作类型")


def resolve_intent(text):
    """把一句操作说明（中文 / 内部 token）解析成白名单里的 intent；不行返回 None。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    if raw in INTENT_LABELS:
        return raw
    t = re.sub(r"\s+", "", raw).lower()
    if t in INTENT_LABELS:
        return t
    # ★2026-12-22（v0.11.0）：口语转喻也认 —— 「挡到画面 = 变小（防遮挡）」「变大」。
    #   只在**没有**「防遮挡」字样的口径里兜底；顺序：先防遮挡原词 → 再「挡到画面」类。
    if "防遮挡" in t:
        if any(w in t for w in ("开关", "切换", "切换开关")):
            return "power_save_toggle"
        if any(w in t for w in ("退出", "关闭", "关掉", "取消", "关")):
            return "power_save_off"
        if any(w in t for w in ("进入", "开启", "打开", "启动", "开")):
            return "power_save_on"
        return "power_save_toggle"
    if any(w in t for w in ("挡到画面", "挡住画面", "挡住屏幕", "挡着画面", "挡画面", "挡屏")):
        if any(w in t for w in ("退出", "关闭", "关掉", "取消", "关", "变大")):
            return "power_save_off"
        if any(w in t for w in ("进入", "开启", "打开", "启动", "变小", "开")):
            return "power_save_on"
        return "power_save_on"
    if "变小" in t and not any(w in t for w in ("小声", "音量", "声音")):
        if any(w in t for w in ("退出", "关闭", "关掉", "取消", "关")):
            return "power_save_off"
        return "power_save_on"
    if "变大" in t and not any(w in t for w in ("小声", "音量", "声音")):
        return "power_save_off"
    if "静音" in t:
        if any(w in t for w in ("开关", "切换", "切换开关")):
            return "mute_toggle"
        if any(w in t for w in ("退出", "关闭", "关掉", "取消", "关")):
            return "mute_off"
        if any(w in t for w in ("开启", "打开", "启动", "开")):
            return "mute_on"
        return "mute_toggle"
    if "实时" in t or "看屏幕" in t or "一直看" in t or "持续看" in t:
        if any(w in t for w in ("停止", "关", "别", "不要", "不用", "停")):
            return "live_off"
        return "live_on"
    if any(w in t for w in ("休息", "睡觉", "休眠", "晚安", "去睡")):
        return "sleep"
    if any(w in t for w in ("住手", "停手", "别动", "停止操作")):
        return "hands_stop"
    return None


def _setting_direction(t: str) -> str:
    if any(w in t for w in ("开关", "切换")):
        return "toggle"
    if any(w in t for w in ("关闭", "关掉", "取消", "退出", "不要", "停用", "关")):
        return "off"
    if any(w in t for w in ("开启", "打开", "启动", "进入", "启用", "开")):
        return "on"
    return "toggle"


def resolve_setting_target(text):
    """把一句操作说明解析成 `{"kind":"setting","id":...,"action":...}`；不行返回 None。"""
    t = re.sub(r"\s+", "", str(text or "").strip()).lower()
    if not t:
        return None
    for spec, action, label in setting_learn_actions():
        key = spec.key
        label_n = _norm(label)
        if label_n and t == label_n:
            return {"kind": "setting", "id": key, "action": action}
    for key, keywords in _SETTING_KEYWORDS.items():
        if not any(k.lower() in t for k in keywords):
            continue
        spec = settings_registry.get_setting(key)
        if spec is None or not spec.voice:
            continue
        allowed = tuple(str(a) for a, _label in (getattr(spec, "learn_actions", ()) or ()))
        if not allowed:
            continue
        action = "run" if key == "reset_pet_pos" else _setting_direction(t)
        if action not in allowed:
            return None
        return {"kind": "setting", "id": key, "action": action}
    return None


def resolve_action_target(text):
    """★2026-12-22（v0.11.1）：把「打开抖音 / 打开记事本」这类指令解析成 `action` 目标。

    只收 `tools.detect_action` 能解析出的**明确打开类强动作**（`OPEN_ACTION_TYPES`）；
    搜索兜底（`search`）、歧义、系统命令、找不到的实体一律返回 None。
    这里延迟 import `tools`：tools 不依赖本模块，避免启动期循环。
    """
    s = re.sub(r"\s+", " ", str(text or "").strip()).strip(" 。.!！?？~～")
    if not s or len(s) > _MAX_ACTION_TEXT:
        return None
    try:
        from . import tools as _tools
        act = _tools.detect_action(s)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(act, dict):
        return None
    if str(act.get("type") or "") not in OPEN_ACTION_TYPES:
        return None
    return {"kind": "action", "text": s}


_OPEN_VERB_RE = re.compile(r"(?:打开|点开|启动|进入)([^，,。！？!?\s]{1,20})")


def open_action_from_text(text):
    """★2026-12-22（v0.11.1）：从老师原句里抠出明确「打开X」并解析成 action 目标。

    只用于 main 修正模型误选：老师原句明明说「打开抖音」，模型却把操作写成
    「开始实时看」（live_on/off）时，以原句的打开动作为准。解析不出 / 非打开类 → None。
    """
    s = str(text or "")
    for m in _OPEN_VERB_RE.finditer(s):
        tgt = resolve_action_target(m.group(0))
        if tgt is not None:
            return tgt
    return None


def resolve_target(text):
    """解析 `【记住指令】` 里的操作说明 → 目标 dict（intent / setting / action）；不行返回 None。

    内置语义优先：先固定控制 intent，再可学习设置，最后才是「打开某样东西」的 action 目标
    （「打开防遮挡」仍是 power_save_on，不会被当成打开某个叫防遮挡的软件）。
    """
    intent = resolve_intent(text)
    if intent is not None:
        return {"kind": "intent", "id": intent}
    setting = resolve_setting_target(text)
    if setting is not None:
        return setting
    return resolve_action_target(text)


# ---------------------------------------------------------------------------
# 1) 从已有记忆 / 知识卡里读「老师教过的说法」（只读兜底）
# ---------------------------------------------------------------------------

def aliases_from_text(text) -> dict:
    """从一段记忆文本里提取 `{normalized_alias: entry}`；不确定就不提（宁缺毋滥）。

    ★2026-12-26（v0.12.1）：除本地控制 intent 外也认「打开某样东西」的 action 目标
    （「老师说“想看抖音”是打开抖音的指令」）—— 以前只认 intent，记忆里记住的正确
    打开口令永远扫不出来，旧账本错了就一直错。
    """
    raw = str(text or "")
    if not raw or not any(h in raw for h in _DEF_HINTS):
        return {}
    intent = resolve_intent(raw)
    if intent is not None:
        target = {"kind": "intent", "id": intent}
    else:
        # ★2026-12-26（v0.12.1 自查）：通用设置目标（如「开关patpat模式」）也一起扫，
        #   否则记忆里写下的设置类口令永远读不回来。
        target = resolve_setting_target(raw) or open_action_from_text(raw)
        if target is None:
            return {}
    out = {}
    for m in _QUOTED_RE.finditer(raw):
        alias = m.group(1).strip()
        key = _norm(alias)
        if not key or len(key) > _MAX_ALIAS:
            continue
        # 已经是内置指令的说法不用学（内置优先级更高，学了也不生效）
        try:
            if command_registry.match_control(alias) is not None:
                continue
        except Exception:  # noqa: BLE001
            pass
        out[key] = {
            "alias": alias,
            "target": dict(target),
            "enabled": True,
            "source": "memory",
        }
    return out


_MEMORY_CACHE: dict = {}


def _clear_caches() -> None:
    _MEMORY_CACHE.clear()
    _SYNC_CACHE.clear()


def _memory_signature(role_key: str):
    from .memory import store as _store
    parts = [str(role_key)]
    for path in (_store.memory_path(role_key), _store.knowledge_path(role_key)):
        try:
            st = path.stat()
            parts.append((str(path), int(st.st_mtime_ns), int(st.st_size)))
        except OSError:
            parts.append((str(path), -1, -1))
    return tuple(parts)


def memory_aliases(role_key: str) -> dict:
    """当前角色记忆 / 知识卡里学到的别名（按文件 mtime+size 缓存）。坏了一律返回 {}。"""
    role_key = str(role_key or "")
    if not role_key:
        return {}
    try:
        sig = _memory_signature(role_key)
        hit = _MEMORY_CACHE.get(role_key)
        if hit is not None and hit[0] == sig:
            return dict(hit[1])
        from .memory import store as _store
        merged: dict = {}
        for entry in _store.load_entries(role_key):
            merged.update(aliases_from_text(getattr(entry, "text", "")))
        for card in _store.load_cards(role_key):
            if str(getattr(card, "status", "active") or "active") == "retired":
                continue
            merged.update(aliases_from_text(getattr(card, "text", "")))
        _MEMORY_CACHE[role_key] = (sig, merged)
        return dict(merged)
    except Exception:  # noqa: BLE001
        return {}


# ---------------------------------------------------------------------------
# 2) 持久账本 v2（模型 `【记住指令】` 写入 / 用户手动管理）；读 v1 兼容
# ---------------------------------------------------------------------------

def store_path():
    from .memory import store as _store
    return _store.memory_root() / FILE_NAME


def _shape_error(display: str):
    """说法的形状校验（长度 / 停用词 / 纯数字 / 可用字符）；与「撞不撞内置」无关。"""
    key = _norm(display)
    if not key:
        return "说法不能为空"
    if len(key) < 2:
        return "说法太短了（至少 2 个字）"
    ascii_only = all(ord(c) < 128 for c in key)
    limit = _MAX_ALIAS if ascii_only else _MAX_ALIAS_ZH
    if len(key) > limit:
        return "说法太长了"
    if key.isdigit():
        return "说法不能只是数字"
    if key in STOPWORDS:
        return "这个说法太常见了，不能当口令"
    if not re.search(r"[0-9a-z\u4e00-\u9fff]", key):
        return "这个说法里没有可用的字"
    return None


def _alias_error(alias: str):
    """说法本身是否合法：返回中文原因或 None。"""
    display = str(alias or "").strip().strip("“”「」『』\"'")
    reason = _shape_error(display)
    if reason:
        return reason
    try:
        if command_registry.match_control(display) is not None:
            return "这个说法已经是内置指令"
    except Exception:  # noqa: BLE001
        pass
    try:
        if settings_registry.match_setting_command(display) is not None:
            return "这个说法已经是内置设置指令"
    except Exception:  # noqa: BLE001
        pass
    return None


def validate_alias(alias: str) -> str:
    """校验说法并返回归一化 key；不合法抛 ValueError。"""
    display = str(alias or "").strip().strip("“”「」『』\"'")
    reason = _alias_error(display)
    if reason:
        raise ValueError(reason)
    return _norm(display)


def feature_trigger_error(alias: str):
    """自建功能触发说法的校验：只查形状，**不禁止与内置同名**（内置优先、宏兜底）。"""
    display = str(alias or "").strip().strip("“”「」『』\"'")
    return _shape_error(display)


def validate_feature_trigger(alias: str) -> str:
    """校验功能触发说法并返回归一化 key；不合法抛 ValueError（允许与内置指令同名）。"""
    display = str(alias or "").strip().strip("“”「」『』\"'")
    reason = feature_trigger_error(display)
    if reason:
        raise ValueError(reason)
    return _norm(display)


def _normalize_loaded_target(raw_target):
    """返回 `(target, problem)`；problem ∈ None / 'dangling' / 'invalid'。"""
    if isinstance(raw_target, str):
        if raw_target in INTENT_LABELS:
            return {"kind": "intent", "id": raw_target}, None
        return None, "dangling"
    if not isinstance(raw_target, dict):
        return None, "invalid"
    kind = str(raw_target.get("kind") or "")
    tid = str(raw_target.get("id") or "")
    if kind == "intent":
        if tid in INTENT_LABELS:
            return {"kind": "intent", "id": tid}, None
        return None, ("dangling" if tid else "invalid")
    if kind == "setting":
        spec = settings_registry.get_setting(tid)
        action = str(raw_target.get("action") or "")
        if spec is None or not spec.voice:
            return None, ("dangling" if tid else "invalid")
        allowed = tuple(str(a) for a, _label in (getattr(spec, "learn_actions", ()) or ()))
        if action in allowed:
            return {"kind": "setting", "id": tid, "action": action}, None
        return None, ("dangling" if action else "invalid")
    if kind == "action":
        text = str(raw_target.get("text") or "").strip()
        if not text:
            return None, "invalid"
        if len(text) > _MAX_ACTION_TEXT:
            return None, "invalid"
        return {"kind": "action", "text": text}, None
    return None, "invalid"


def _read_ledger():
    """解析账本文件 → `(roles, ok_list, dangling_list, invalid_list)`（纯读，不写不抛）。"""
    roles_out: dict = {}
    ok_list: list = []
    dangling: list = []
    invalid: list = []
    p = store_path()
    try:
        raw_text = p.read_text(encoding="utf-8") or "{}"
        data = json.loads(raw_text)
    except FileNotFoundError:
        return roles_out, ok_list, dangling, invalid
    except Exception:  # noqa: BLE001
        invalid.append({"role": "", "alias": "", "key": "", "detail": "账本 JSON 无法解析"})
        return roles_out, ok_list, dangling, invalid
    roles = data.get("roles") if isinstance(data, dict) else None
    if not isinstance(roles, dict):
        if data not in ({}, None):
            invalid.append({"role": "", "alias": "", "key": "", "detail": "账本缺少 roles"})
        return roles_out, ok_list, dangling, invalid
    for role, items in roles.items():
        role = str(role)
        if not isinstance(items, dict):
            invalid.append({"role": role, "alias": "", "key": "", "detail": "角色桶不是对象"})
            continue
        bucket: dict = {}
        for key, value in items.items():
            if isinstance(value, str):
                alias, raw_target, source, created, enabled, history = (
                    str(key), value, "", "", True, None)
            elif isinstance(value, dict):
                alias = str(value.get("alias") or key or "").strip()
                if "target" in value:
                    raw_target = value.get("target")
                else:
                    raw_target = value.get("intent")
                source = str(value.get("source") or "")
                created = str(value.get("created_at") or value.get("saved_at") or "")
                enabled_raw = value.get("enabled", True)
                enabled = enabled_raw if isinstance(enabled_raw, bool) else True
                history = value.get("history") if isinstance(value.get("history"), list) else None
            else:
                invalid.append({"role": role, "alias": str(key), "key": str(key),
                                "detail": "条目不是对象"})
                continue
            nk = _norm(alias)
            reason = _alias_error(alias)
            if not nk or reason:
                invalid.append({"role": role, "alias": alias, "key": str(key),
                                "detail": reason or "说法为空"})
                continue
            target, problem = _normalize_loaded_target(raw_target)
            if problem == "dangling":
                dangling.append({"role": role, "alias": alias, "key": nk,
                                 "target": raw_target,
                                 "detail": f"目标不存在或已停用：{raw_target!r}"})
                continue
            if problem:
                invalid.append({"role": role, "alias": alias, "key": str(key),
                                "detail": f"目标格式不合法：{raw_target!r}"})
                continue
            entry = {"alias": alias, "target": target, "enabled": bool(enabled),
                     "source": source, "created_at": created}
            if history:
                entry["history"] = history
            bucket[nk] = entry
            ok_list.append({"role": role, "alias": alias, "key": nk, "target": target,
                            "enabled": bool(enabled), "source": source,
                            "created_at": created})
        if bucket:
            roles_out[role] = bucket
    return roles_out, ok_list, dangling, invalid


_LEDGER_ISSUE_SIG = None


def _load_ledger() -> dict:
    """返回 `{role_key: {norm_alias: entry}}`；悬空 / 不合法条目丢弃并按文件版本记一次告警。"""
    global _LEDGER_ISSUE_SIG
    roles, _ok, dangling, invalid = _read_ledger()
    issues = dangling + invalid
    if issues:
        p = store_path()
        try:
            st = p.stat()
            sig = (str(p), int(st.st_mtime_ns), int(st.st_size))
        except OSError:
            sig = (str(p), -1, -1)
        if sig != _LEDGER_ISSUE_SIG:
            _LEDGER_ISSUE_SIG = sig
            LOG.warning("学习口令账本忽略了 %d 条不合法 / 悬空条目：%s",
                        len(issues), "; ".join(
                            f"{x.get('role')}:{x.get('alias')}({x.get('kind') or x.get('detail')})"
                            for x in issues[:8]))
    return roles


def audit(role_key: str | None = None) -> dict:
    """只读自检：`{"ok": [...], "dangling": [...], "invalid": [...]}`（每项含 role/alias/...）。"""
    _roles, ok_list, dangling, invalid = _read_ledger()
    if role_key is not None:
        role = str(role_key)
        want = {"*", role}
        ok_list = [x for x in ok_list if x.get("role") in want]
        dangling = [x for x in dangling if x.get("role") in want]
        invalid = [x for x in invalid if x.get("role") in want]
    return {"ok": ok_list, "dangling": dangling, "invalid": invalid}


def _save_ledger(roles: dict) -> None:
    p = store_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {"version": LEDGER_VERSION, "roles": roles}
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def remember(alias: str, target, *, role_key: str = "*", source: str = "chat",
             overwrite: bool = False, enabled: bool = True) -> dict:
    """记住 `说法 → 已有动作`（v2 目标：intent 字符串或 target dict）。

    - 同说法同目标：幂等返回已有条目；
    - 同说法不同目标：不静默覆盖，抛 `ConflictError`（ValueError 子类）；显式 `overwrite=True`
      才覆盖并把旧条目写进 `history`；
    - 任何不合法输入一律抛 ValueError（main 捕获后走「没记住」如实回执）。
    """
    display = str(alias or "").strip().strip("“”「」『』\"'")
    key = validate_alias(display)
    tgt = validate_target(target)
    role = str(role_key or "*")
    with _LOCK:
        roles = _load_ledger()
        bucket = roles.setdefault(role, {})
        existing = bucket.get(key)
        history = []
        if existing is not None:
            if existing.get("target") == tgt:
                if enabled and not existing.get("enabled", True):
                    # ★2026-12-26（v0.12.1 自查）：同目标重教「复活」被忘掉的旧口令 ——
                    #   以前幂等返回 disabled 条目，回执说记住了却仍旧不生效。
                    existing["enabled"] = True
                    _save_ledger(roles)
                    _clear_caches()
                    return dict(existing)
                return dict(existing)
            if not overwrite:
                old_label = target_label(existing.get("target"))
                raise ConflictError(
                    f"「{display}」已经对应「{old_label}」，要改口先忘掉旧口令",
                    existing=existing)
            history = list(existing.get("history") or [])
            history.append({
                "alias": existing.get("alias"), "target": existing.get("target"),
                "source": existing.get("source", ""),
                "created_at": existing.get("created_at", ""),
                "replaced_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            })
        elif len(bucket) >= _MAX_ENTRIES_PER_ROLE:
            raise ValueError("记住的口令太多了（每角色最多 64 条）")
        entry = {
            "alias": display,
            "target": tgt,
            "enabled": bool(enabled),
            "source": str(source or ""),
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        if history:
            entry["history"] = history
        bucket[key] = entry
        _save_ledger(roles)
    _clear_caches()
    return dict(entry)


def set_enabled(alias: str, enabled: bool, *, role_key: str = "*") -> bool:
    """停用 / 启用账本里某条口令（保留条目，匹配时跳过）。"""
    key = _norm(alias)
    if not key:
        return False
    role = str(role_key or "*")
    with _LOCK:
        roles = _load_ledger()
        bucket = roles.get(role) or {}
        if key not in bucket:
            return False
        bucket[key]["enabled"] = bool(enabled)
        _save_ledger(roles)
    _clear_caches()
    return True


def disable(alias: str, *, role_key: str = "*") -> bool:
    """★2026-12-26（v0.12.1）：会话语义删除 —— 把该角色下的口令停用（保留条目作墓碑）。

    记忆扫描兜底里也可能有同名旧说法；这里在当前角色桶写一条 `enabled=False` 条目压住它
    （`aliases_for` 里账本覆盖记忆），以后就不会再被旧说法触发。
    """
    key = _norm(str(alias or "").strip().strip("“”「」『』\"'"))
    if not key:
        return False
    role = str(role_key or "*")
    with _LOCK:
        try:
            merged = aliases_for(role)
        except Exception:  # noqa: BLE001
            merged = {}
        entry = merged.get(key)
        if entry is None:
            for k, e in merged.items():
                if _norm((e or {}).get("alias") or "") == key:
                    entry = e
                    key = k
                    break
        if entry is None:
            return False
        roles = _load_ledger()
        bucket = roles.setdefault(role, {})
        existing = bucket.get(key)
        if existing is not None:
            existing["enabled"] = False
        else:
            bucket[key] = {
                "alias": str(entry.get("alias") or alias).strip(),
                "target": entry.get("target"),
                "enabled": False,
                "source": "chat",
                "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
        _save_ledger(roles)
    _clear_caches()
    return True


def memory_sentence(alias: str, target) -> str:
    """★2026-12-26（v0.12.1）：把学会 / 改记的口令写成一条规范记忆句（可被 `aliases_from_text` 读回）。"""
    a = str(alias or "").strip().strip("“”「」『』\"'")
    label = str(target_label(target) or "").strip()
    if not a or not label:
        return ""
    return f"老师说“{a}”的意思是{label}。"


def forget(alias: str, *, role_key: str = "*") -> bool:
    key = _norm(alias)
    if not key:
        return False
    role = str(role_key or "*")
    with _LOCK:
        roles = _load_ledger()
        bucket = roles.get(role) or {}
        if key not in bucket:
            return False
        del bucket[key]
        if not bucket:
            roles.pop(role, None)
        _save_ledger(roles)
    _clear_caches()
    return True


def list_aliases(role_key: str | None = None) -> list:
    roles = _load_ledger()
    out = []
    keys = [str(role_key)] if role_key is not None else list(roles)
    for role in keys:
        for entry in (roles.get(role) or {}).values():
            out.append({"role": role, **dict(entry)})
    return out


_MEM_CONN_RE = re.compile(
    r"^(?:[」』”\"'）)\]]*\s*)"
    r"(?:(?:的时候|时|的话)\s*)?[，,]?\s*"
    r"(?:(?:爱丽丝|你|我|他|她|它|老师|角色|桌宠)\s*)?"
    r"(?:的?(?:意思是|意思|代表|等于|指的是|是指)|就是|就|也|都|是|应该|要|得|会|需要|可以)+"
)
_MEM_NEG_RE = re.compile(r"(?:不是|而不是|而非|不要|别|并非)[^，,。；;！？!?]*")
_MEM_SUBJ_RE = re.compile(
    r"^(?:爱丽丝|你|我|他|她|它|老师|角色|桌宠)(?:帮我|帮忙|帮你|帮老师|去|直接|自动)?"
    r"(?=(?:让|叫|使|帮|打开|开启|关闭|关掉|切换|进入|退出|启动|停止|变成|变小|变大|"
    r"开关|静音|防遮挡|休息|住手|看屏幕|实时))"
)
_SYNC_BUSY: set = set()
_SYNC_CACHE: dict = {}


def memory_definition_for(text, alias):
    """从一条记忆 / 知识卡文本里读出它给 `alias` 下的定义目标；读不出返回 None。

    ★2026-12-27（v0.12.4）：只认「说法 + 定义 / 纠正连接词 + 白名单目标」的记忆句
    （如 `老师说过想看抖音就让爱丽丝去打开抖音，不是实时看。`），并先剔掉「不是 X」这类
    否定片段，避免把被纠正的旧操作当成新目标；单纯提到说法不算。
    """
    raw = str(text or "")
    name = str(alias or "").strip()
    if not raw or not name:
        return None
    idx = raw.find(name)
    if idx < 0:
        return None
    tail = raw[idx + len(name):]
    m = _MEM_CONN_RE.match(tail)
    if not m:
        return None
    rest = _MEM_NEG_RE.sub("", tail[m.end():])
    for piece in re.split(r"[，,。；;！？!?]+", rest):
        clause = piece.strip()
        if not clause:
            continue
        cleaned = _MEM_SUBJ_RE.sub("", clause).strip()
        for cand in (clause, cleaned):
            if not cand:
                continue
            target = _resolve_op_text(cand)
            if target is not None:
                return target
    return None


def _ledger_stat_sig():
    try:
        st = store_path().stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return (-1, -1)


def _memory_sync_items(role_key: str):
    """给账本同步用的记忆 / 知识卡条目：`[(created_date, kind, text)]`（只读）。"""
    from .memory import store as _store
    items = []
    for entry in _store.load_entries(role_key):
        items.append((str(getattr(entry, "created", "") or ""),
                      str(getattr(entry, "kind", "") or ""),
                      str(getattr(entry, "text", "") or "")))
    for card in _store.load_cards(role_key):
        if str(getattr(card, "status", "active") or "active") == "retired":
            continue
        items.append((str(getattr(card, "created", "") or ""),
                      str(getattr(card, "kind", "") or ""),
                      str(getattr(card, "text", "") or "")))
    return items


def reconcile_from_memory(role_key: str) -> list:
    """★2026-12-27（v0.12.4）：记忆里已修正的口令定义 → 自动同步到账本。

    背景：老师纠正后，记忆 / 知识卡已写成正确指令，但旧账本还留着错误目标（账本覆盖记忆扫描），
    界面「学会的口令」与命中都继续用错目标。这里按「记忆日期新于账本 created_at」判定为
    新修正（同日只认显式纠正句），把旧账本条目覆盖为记忆里的目标、旧定义写进 history 留底，
    source 记 `memory-sync`。已停用（enabled=False）的墓碑不复活；旧于账本的记忆不回滚账本。
    返回本次变更列表（无变更 []）。失败只记日志，不影响读取。
    """
    role = str(role_key or "")
    if not role:
        return []
    try:
        sig = (_memory_signature(role), _ledger_stat_sig())
    except Exception:  # noqa: BLE001
        sig = None
    if sig is not None and _SYNC_CACHE.get(role) == sig:
        return []
    with _LOCK:
        if role in _SYNC_BUSY:
            return []
        _SYNC_BUSY.add(role)
    try:
        roles = _load_ledger()
        effective: dict = {}
        for scope in ("*", role):
            for key, entry in (roles.get(scope) or {}).items():
                effective[key] = entry
        if not effective:
            if sig is not None:
                _SYNC_CACHE[role] = sig
            return []
        try:
            items = _memory_sync_items(role)
        except Exception:  # noqa: BLE001
            LOG.debug("读取记忆用于口令同步失败（忽略）", exc_info=True)
            items = []
        cands: dict = {}
        for order, (created, kind, text) in enumerate(items):
            if not text:
                continue
            for key, entry in effective.items():
                if not isinstance(entry, dict) or not entry.get("enabled", True):
                    continue
                alias = str(entry.get("alias") or key)
                target = memory_definition_for(text, alias)
                if target is None:
                    continue
                try:
                    target = validate_target(target)
                except Exception:  # noqa: BLE001
                    continue
                rec = {
                    "alias": alias,
                    "key": key,
                    "target": target,
                    "created": str(created or "")[:10],
                    "corr": (str(kind) == "correction" or is_correction_text(text)),
                    "order": order,
                    "text": text[:60],
                }
                prev = cands.get(key)
                if prev is None or (rec["created"], rec["order"]) > (prev["created"], prev["order"]):
                    cands[key] = rec
        changes = []
        now_s = time.strftime("%Y-%m-%d %H:%M:%S")
        for key, rec in cands.items():
            existing = effective.get(key) or {}
            if not isinstance(existing, dict) or not existing.get("enabled", True):
                continue
            old_t = existing.get("target") or {}
            new_t = rec["target"]
            if new_t == old_t:
                continue
            mem_date = rec["created"]
            old_date = str(existing.get("created_at") or "")[:10]
            if not mem_date:
                continue
            newer = (not old_date) or mem_date > old_date or (
                mem_date == old_date and rec["corr"])
            if not newer:
                continue
            base = dict(existing)
            base.pop("role", None)
            history = list(base.get("history") or [])
            history.append({
                "alias": base.get("alias") or rec["alias"],
                "target": old_t,
                "source": base.get("source", ""),
                "created_at": base.get("created_at", ""),
                "replaced_at": now_s,
                "reason": "memory-sync",
            })
            bucket = roles.setdefault(role, {})
            bucket[key] = {
                "alias": str(base.get("alias") or rec["alias"]),
                "target": new_t,
                "enabled": True,
                "source": "memory-sync",
                "created_at": now_s,
                "history": history,
            }
            changes.append({"alias": bucket[key]["alias"], "old": old_t, "new": new_t,
                            "mem_date": mem_date, "text": rec["text"]})
        if changes:
            _save_ledger(roles)
            _clear_caches()
            for ch in changes:
                LOG.info("记忆已修正 ⇒ 同步口令：role=%s alias=%r %s → %s（记忆日期 %s）",
                         role, ch["alias"], target_id(ch["old"]), target_id(ch["new"]),
                         ch["mem_date"])
        if sig is not None:
            _SYNC_CACHE[role] = (_memory_signature(role), _ledger_stat_sig())
        return changes
    except Exception:  # noqa: BLE001
        LOG.warning("记忆修正同步口令失败（忽略）", exc_info=True)
        return []
    finally:
        with _LOCK:
            _SYNC_BUSY.discard(role)


def ledger_entries_for(role_key: str) -> list:
    """当前角色可用的账本条目（`*` 在前、角色桶覆盖，含 `enabled=False` 的）。

    ★2026-12-27：读取前先把记忆里已修正的口令同步进账本（界面 / 命中都能拿到新目标）。
    """
    reconcile_from_memory(role_key)
    roles = _load_ledger()
    merged: dict = {}
    for scope in ("*", str(role_key or "")):
        for key, entry in (roles.get(scope) or {}).items():
            merged[key] = {"role": scope, **dict(entry)}
    return list(merged.values())


def memory_only_aliases(role_key: str) -> list:
    """记忆 / 知识卡里扫到、但还没固化进账本的口令（界面「学会的口令」用）。"""
    ledger_keys = {_norm(x["alias"]) for x in ledger_entries_for(role_key)}
    out = []
    for key, entry in memory_aliases(role_key).items():
        if key in ledger_keys:
            continue
        item = {"role": str(role_key or ""), **dict(entry)}
        item["key"] = key
        out.append(item)
    return out


def aliases_for(role_key: str) -> dict:
    """合并后的别名表 `{norm_alias: entry}`：已有记忆 + 持久账本（账本覆盖记忆）。

    含 `enabled=False` 的条目（匹配时跳过；它的存在也用于压住同名记忆扫描兜底）。
    ★2026-12-27：合并前先按记忆里的新修正同步账本（`reconcile_from_memory`）。
    """
    reconcile_from_memory(role_key)
    merged = memory_aliases(role_key)
    try:
        roles = _load_ledger()
    except Exception:  # noqa: BLE001
        roles = {}
    for scope in ("*", str(role_key or "")):
        merged.update(roles.get(scope) or {})
    return merged


# ---------------------------------------------------------------------------
# 3) 匹配入口（给 main.on_command / on_text / parse_marker 用）
# ---------------------------------------------------------------------------

def _match_candidates(norm: str) -> list:
    """整句 + 去尾部语气词 + 封闭礼貌后缀 + 固定边界前后缀（你 / 试一下 / 一点 …）后的候选。

    只剥**固定词表**的首尾词（可递归，例如「你试一下变小一点」→「变小」），
    不做中缀删除 / 拼音 / 编辑距离相似；候选数量封顶防止长句组合爆炸。
    """
    out = [norm]

    def add(value: str) -> None:
        if value and value not in out and len(out) < 48:
            out.append(value)

    add(_strip_particles(norm))
    idx = 0
    while idx < len(out):
        cur = out[idx]
        idx += 1
        base = _strip_particles(cur)
        add(base)
        for suffix in _LEARN_SUFFIXES:
            if cur.endswith(suffix) and len(cur) > len(suffix):
                add(_strip_particles(cur[:-len(suffix)]))
        for prefix in _LEARN_PREFIXES:
            if cur.startswith(prefix) and len(cur) > len(prefix):
                add(_strip_particles(cur[len(prefix):]))
    return out


def _match_entry(text, role_key: str, wake_words, kind: str, *, log_hit: bool = True):
    norm = command_registry.normalize(text, wake_words)
    if not norm:
        return None
    spec = command_registry.load_spec()
    if command_registry._has_question(norm, spec.get("question_words") or ()):
        return None
    stripped = _strip_control_prefix(norm)
    if not stripped:
        return None
    try:
        aliases = aliases_for(role_key)
    except Exception:  # noqa: BLE001
        aliases = {}
    if not aliases:
        return None
    candidates = _match_candidates(stripped)
    # ★2026-12-22（v0.11.0）：账本里的说法可能自带尾部语气词（「挡到画面了」），
    #   用户说「挡到画面啦 / 挡到画面」或反之都要命中 —— 比较时两侧都去尾语气词。
    cand_forms = set(candidates) | {_strip_particles(x) for x in candidates}
    for key in sorted(aliases, key=len, reverse=True):
        entry = aliases[key]
        if not entry.get("enabled", True):
            continue
        target = entry.get("target") or {}
        if str(target.get("kind") or "") != kind:
            continue
        if key in cand_forms or _strip_particles(key) in cand_forms:
            if log_hit:
                LOG.info("学习口令命中 alias=%r target=%s source=%s role=%s",
                         entry.get("alias"), target_id(target),
                         entry.get("source") or "ledger", role_key)
            return entry, stripped
    return None


def match_control(text, role_key: str = "", wake_words=(), *, log_hit: bool = True):
    """整句命中学习到的本地控制 → `command_registry.ControlMatch(intent, 1.0, norm)`。

    `log_hit=False` 给「早拦预判」（`on_text`）用：真正分派时由 `on_command` 记一次命中日志，
    避免同一句话记两条。
    """
    hit = _match_entry(text, role_key, wake_words, "intent", log_hit=log_hit)
    if hit is None:
        return None
    entry, norm = hit
    return command_registry.ControlMatch(
        str((entry.get("target") or {}).get("id") or ""), 1.0, norm)


def setting_intent_from_entry(entry, norm: str = ""):
    """由账本条目（target kind=setting）构造 `SettingIntent`；坏条目不抛异常，返回 None。"""
    target = (entry or {}).get("target") or {}
    key = str(target.get("id") or "")
    action = str(target.get("action") or "")
    spec = settings_registry.get_setting(key)
    if spec is None:
        return None
    if action == "toggle":
        return settings_registry.SettingIntent(spec.key, "toggle", None, 1.0, norm)
    if action == "on":
        return settings_registry.SettingIntent(spec.key, "on", True, 1.0, norm)
    if action == "off":
        return settings_registry.SettingIntent(spec.key, "off", False, 1.0, norm)
    if action == "run":
        return settings_registry.SettingIntent(spec.key, "run", None, 1.0, norm)
    if action == "set":
        return settings_registry.SettingIntent(spec.key, "set", None, 1.0, norm)
    return None


def match_setting(text, role_key: str = "", wake_words=()):
    """整句命中学习到的通用设置 → `settings_registry.SettingIntent`（交 _apply_setting_intent）。"""
    hit = _match_entry(text, role_key, wake_words, "setting")
    if hit is None:
        return None
    entry, norm = hit
    return setting_intent_from_entry(entry, norm)


def match_action(text, role_key: str = "", wake_words=()):
    """★2026-12-22（v0.11.1）整句命中学习到的「打开某样东西」口令 → 账本条目 dict。

    只返回条目；**真正执行前由 main 重新用 `detect_action(条目.target.text)` 解析**，
    不在这里缓存动作结果（网址 / 软件名可能变）。
    """
    hit = _match_entry(text, role_key, wake_words, "action")
    if hit is None:
        return None
    entry, _norm = hit
    return dict(entry)


def find_alias(alias, role_key: str = ""):
    """★2026-12-22（v0.12.0）：按说法精确查当前角色可用（启用中）的口令条目；没有返回 None。

    API 语义触发用：模型只能照抄注入口令表里的说法，代码再按这个说法查回原定义。
    口径与本地精确匹配一致：归一化后整句相等；不接受停用/越界条目。
    """
    raw = str(alias or "").strip().strip("“”「」『』\"'")
    if not raw:
        return None
    lookup = _norm(raw)
    if not lookup:
        return None
    try:
        merged = aliases_for(str(role_key or ""))
    except Exception:  # noqa: BLE001
        return None
    entry = merged.get(lookup)
    if entry is None:
        for _k, e in merged.items():
            if _norm((e or {}).get("alias") or "") == lookup:
                entry = e
                break
    if not entry or not entry.get("enabled", True):
        return None
    return dict(entry)


def trigger_items(role_key: str = "") -> list:
    """★2026-12-22（v0.12.0）：给 API 语义触发的**封闭口令清单**（只读）。

    返回 `[{"alias","label","kind","source"}]`：只含启用中、能给出中文说明的条目；
    账本条目排前、记忆扫描兜底条目排后；不暴露内部 id / 原始结构。坏了一律 []。
    """
    try:
        merged = aliases_for(str(role_key or ""))
    except Exception:  # noqa: BLE001
        return []
    out = []
    for key in sorted(merged):
        entry = merged[key]
        if not isinstance(entry, dict) or not entry.get("enabled", True):
            continue
        target = entry.get("target") or {}
        label = str(target_label(target) or "").strip()
        alias = str(entry.get("alias") or key).strip()
        if not alias or not label:
            continue
        out.append({
            "alias": alias,
            "label": label,
            "kind": str(target.get("kind") or ""),
            "source": str(entry.get("source") or ""),
        })
    out.sort(key=lambda x: (0 if x["source"] != "memory" else 1, x["alias"]))
    return out


_TRIG_CJK_RE = re.compile(r"[\u3400-\u9fff]+")
_TRIG_WORD_RE = re.compile(r"[a-z0-9]+")


def _trig_grams(text) -> list:
    """触发相关性用的切分：中文按重叠两字（单字单独成 token），英文 / 数字按词；归一化后小写。"""
    s = _norm(text)
    out: list = []
    for run in _TRIG_CJK_RE.findall(s):
        if len(run) == 1:
            out.append(run)
        else:
            out.extend(run[i:i + 2] for i in range(len(run) - 1))
    out.extend(_TRIG_WORD_RE.findall(s))
    return out


def trigger_relevance(text, refs) -> bool:
    """★2026-12-29（v0.13.3）：语义触发的**相关性守卫** —— `refs` 里有没有哪个说法能在老师原话里找到足够字面依据。

    - `refs` 可以是单个说法字符串或说法列表（功能传「功能名 + 全部触发说法」）；
    - 归一化后整段出现在原话里 → 命中；
    - 否则算说法 token（中文重叠 bigram，英文 / 数字按词）被原话 token 覆盖的比例，**≥ 一半**才命中；
    - `refs` 为空 → True（没给依据可查，保持旧行为）。

    纯字面 / 覆盖率，不做「语义相近」猜测：防的是模型把表里最像的口令（如「想看抖音」）套到
    老师说的另一件事（「我想看 QYQY 直播」）上。宁可漏触发一次，也不打开错的东西。
    """
    items = [refs] if isinstance(refs, str) else list(refs or ())
    keys = [k for k in (_norm(r) for r in items) if k]
    if not keys:
        return True
    norm_text = _norm(text)
    text_grams = set(_trig_grams(text))
    for key in keys:
        if key in norm_text:
            return True
        grams = _trig_grams(key)
        if not grams:
            continue
        hit = sum(1 for g in grams if g in text_grams)
        if hit * 2 >= len(grams):
            return True
    return False


_TEST_CUES = ("试试", "试一下", "试一试", "试下", "来试", "演示一下", "现在试")
_NEG_MULTI = ("不要", "不用", "不想", "取消", "算了", "先不", "停止", "住手", "不许", "不用了")
# 「问这个词是什么意思 / 怎么用」这类**元问题**（不是让执行；普通的请求问句
# 「你能帮我打开抖音吗」不在此列，别误伤）。
_QUESTION_CUES = ("什么意思", "是什么意思", "什么是", "什么叫", "怎么用", "干嘛用",
                  "有什么用", "为什么", "是怎么", "咋用")


def has_test_cue(text) -> bool:
    """这句话里有没有「试试」类明确测试口令的词（教学句带它时才允许执行）。"""
    return any(c in str(text or "") for c in _TEST_CUES)


def trigger_guard(text, ref: str = "") -> str:
    """★2026-12-22（v0.12.0）：API 语义触发的确定性守卫；返回空串 = 放行，否则是原因。

    - `teaching`：教学定义句（「以后我说 X 你就做 Y」）不算执行，除非带「试试」类测试词；
    - `question`：问口令含义 / 用法（「X 是什么意思」）不是执行，除非带「试试」类测试词；
    - `negated`：否定请求（不要 / 别 / 取消…紧邻触发说法；说法没逐字出现时按句首/标点后的否定词判）；
    - `empty`：空输入。
    只做保守拦截：宁可漏触发一次，也不在否定 / 教学时误执行。
    """
    raw = str(text or "")
    if not raw.strip():
        return "empty"
    norm = _norm(raw)
    key = _norm(str(ref or "").strip().strip("“”「」『』\"'"))
    idx = norm.find(key) if key else -1
    if not has_test_cue(raw):
        # 教学 / 纠正句一律不算执行（v0.12.1：纠正句里提到旧说法也不能拿旧定义去执行）
        if is_teaching_text(raw):
            return "teaching"
        if key and idx >= 0 and is_correction_text(raw):
            return "teaching"
    if any(q in raw for q in _QUESTION_CUES) and not has_test_cue(raw):
        return "question"
    if idx >= 0:
        window = norm[max(0, idx - 4):idx]
        if (any(w in window for w in _NEG_MULTI)
                or window.endswith("别") or window.startswith("别")):
            return "negated"
    else:
        if any(w in raw for w in _NEG_MULTI):
            return "negated"
        if re.search(r"(?:^|[，,。！!\s])别", raw):
            return "negated"
    return ""


_SEPARATORS = (
    re.compile(r"\s*[=＝|｜]\s*"),
    re.compile(r"\s*[:：]\s*"),
    re.compile(r"\s*(?:->|→|=>)\s*"),
    re.compile(r"\s+(?:就是|是)\s+"),
    re.compile(r"\s*就是\s*"),
    re.compile(r"\s*是\s*"),
    re.compile(r"\s+"),
)


def parse_learned_arg(arg: str):
    """解析 `【记住指令】` 后面的内容 → `(alias, target)`；不合法返回 None。

    推荐写法 `说法 | 操作`（例如 `变大变小 | 防遮挡开关`、`拍拍开关 | 开关patpat模式`）；
    也接受 `=` / `：` / `->` / 空白分隔。只认白名单里能解析出的操作（`resolve_target`）。
    """
    s = str(arg or "").strip()
    if not s:
        return None
    parts = None
    for rx in _SEPARATORS:
        m = rx.search(s)
        if not m:
            continue
        left, right = s[:m.start()].strip(), s[m.end():].strip()
        if left and right:
            parts = (left, right)
            break
    if parts is None:
        return None
    alias = parts[0].strip("“”「」『』\"' ")
    if not alias or len(_norm(alias)) > _MAX_ALIAS:
        return None
    target = resolve_target(parts[1])
    if target is None:
        return None
    return alias, target


_TEACH_WORDS = (
    "记住", "记一下", "记下来", "教你", "学到",
    "口令", "指令", "叫做", "叫作", "自定义", "自建", "新功能",
)
# ★2026-12-22（v0.11.0）：教学句**句式**（用户实测「下次我说变小你就开防遮挡 / 当我说 X 的时候就做 Y /
#   把『晚安』设成防遮挡加提示 / 以后喊『趴下』就退出防遮挡」旧词表全漏 ⇒ 教学轮没带 LEARN_HINT）。
#   仍是封闭句式正则：只认「条件 + 说/喊 + 就」这类教学语义，不把普通闲聊当教学。
_TEACH_PATTERNS = (
    re.compile(r"(?:下次|以后|今后|往后|之后)[^。！？\n]{0,16}?(?:说|喊|叫|讲|提)"
               r"[^。！？\n]{0,20}?(?:就|便|再|都|要|的时候)"),
    re.compile(r"(?:当|如果|要是|假如)[^。！？\n]{0,12}?(?:我)?(?:说|喊|叫|讲|提)"
               r"[^。！？\n]{0,24}?(?:就|便|再|都|的时候|时)"),
    re.compile(r"(?:把|给)[^。！？\n]{0,20}?(?:设成|设为|改成|改为|当作|当成|叫做|叫作|定成|定为)"),
    re.compile(r"(?:说|喊|叫|讲)[^。！？\n]{0,16}?(?:就是|就等于|就代表|的意思是|意思就是|等于|代表)"),
    re.compile(r"(?:用来|代表|表示)[^。！？\n]{0,12}?"
               r"(?:开|关|切换|退出|进入|打开|关闭|防遮挡|静音|休息|住手|启动|停止)"),
    # ★2026-12-26（v0.12.1）：真机日志 2026-12-23 23:38 根因 —— 上一版只认「说/喊/叫/讲」，
    #   老师实际会说的「以后想看抖音就打开抖音」「你记错了，想看抖音是打开抖音」「X 不是 A，是 B」
    #   都漏了 ⇒ 教学轮没附 LEARN_HINT、模型只口头答应、还继续把旧口令表塞给模型去触发。
    #   下面三类仍是封闭句式：只认「以后/下次…就 + 操作」「X 是/就是/意思是 + 操作」「不是 A 是 B」。
    re.compile(r"(?:下次|以后|今后|往后|之后|从现在起|从今以后|每当|每次)"
               r"[^。！？\n]{0,24}?(?:就|便|再|都|要)"
               r"[^。！？\n]{0,16}?(?:打开|开启|关闭|关掉|切换|进入|退出|变成|变小|变大|"
               r"启动|停止|开关|静音|防遮挡|休息|住手|实时看|看屏幕)"),
    re.compile(r"[^，,。！？；;\n]{1,16}?(?:的意思|意思)?(?:就|也|应该)?是"
               r"(?:让[^，,。！？；;\n]{0,8})?"
               r"(?:打开|开启|关闭|关掉|切换|进入|退出|变小|变大|开关|静音|防遮挡|"
               r"休息|住手|实时看|看屏幕)"),
    re.compile(r"(?:不是|而是|不对|记错|说错|弄错|纠正|更正)"
               r"[^。！？\n]{0,24}?(?:是|而是|应该|要|改成|改为|换成)"
               r"[^。！？\n]{0,12}?(?:打开|开启|关闭|关掉|切换|进入|退出|变小|变大|"
               r"开关|静音|防遮挡|休息|住手|实时看|看屏幕)"),
    re.compile(r"^(?:请|你)?(?:把|将)[^。！？\n]{1,20}?"
               r"(?:改成|改为|换成|设成|设为|定义为|定成|定为|当作|当成)"),
)
# 教学 / 纠错句里常见、但不是说法本身的口头词（切分说法候选时过滤用）。
_CORRECTION_CUES = (
    "记错了", "你记错", "记错", "不对", "不是这样", "不是这个", "说错了", "说错",
    "弄错了", "弄错", "纠正", "更正", "其实是", "应该是", "而是", "不是",
)
_ACTION_CUES = (
    "打开", "开启", "关闭", "关掉", "切换", "进入", "退出", "变小", "变大",
    "静音", "防遮挡", "休息", "住手", "实时看", "看屏幕", "开关",
)


def is_correction_text(text) -> bool:
    """这句话像不像在纠正 / 改口（「你记错了」「不对，是…」「把 X 改成…」）。"""
    s = str(text or "")
    if not s:
        return False
    if any(c in s for c in _CORRECTION_CUES):
        return True
    return any(c in s for c in ("改成", "改为", "换成", "设成", "设为"))


def _mentions_known_alias(text, role_key: str = "") -> bool:
    """文本里有没有提到当前角色已学过的口令 / 功能触发说法（只读）。"""
    norm = _norm(text)
    if not norm:
        return False
    try:
        merged = aliases_for(str(role_key or ""))
    except Exception:  # noqa: BLE001
        merged = {}
    for key, entry in merged.items():
        k = str(key or "")
        if len(k) >= 2 and k in norm and (entry or {}).get("enabled", True):
            return True
    try:
        from . import learned_features as _lf
        for feat in _lf.list_features():
            if not feat.get("enabled", True):
                continue
            for t in feat.get("trigger") or ():
                k = _norm(t)
                if len(k) >= 2 and k in norm:
                    return True
    except Exception:  # noqa: BLE001
        pass
    return False


def is_teaching_text(text, role_key: str = "") -> bool:
    """这一轮话像不像「在教 / 改自定义口令或功能」（决定要不要附 LEARN_HINT）。"""
    s = str(text or "")
    if not s:
        return False
    if any(w in s for w in _TEACH_WORDS):
        return True
    if any(p.search(s) for p in _TEACH_PATTERNS):
        return True
    # 纠正 / 改口：明确 cue + 操作词 +（链接词 或 提到已学说法）
    if is_correction_text(s) and any(a in s for a in _ACTION_CUES):
        if any(w in s for w in ("记错", "不对", "说错", "弄错", "纠正", "更正")):
            if any(link in s for link in ("是", "应该", "要", "改成", "改为", "换成")):
                return True
        if any(link in s for link in ("是", "应该", "要", "改成", "改为", "换成", "就是")):
            if role_key and _mentions_known_alias(s, role_key):
                return True
    return False


# ---- 2026-12-26（v0.12.1）：代码侧确定性教学解析（模型没输出标记时的兜底） ----
_TEACH_CLAUSE_CHANGE_RE = re.compile(
    r"^(?:把|将)\s*[「『“\"']?(?P<a>.+?)[」』”\"']?\s*"
    r"(?:改成|改为|换成|设成|设为|定义为|定成|定为|当作|当成)\s*(?P<op>.+)$")
_TEACH_CLAUSE_DEF_RE = re.compile(
    r"^(?P<a>.+?)(?:的意思|意思)?(?:就是|就|也|应该)?(?:是|代表|等于|指的是|是指)"
    r"(?:让(?:你|我|她|他|爱丽丝|角色|桌宠)?(?:去)?|叫(?:你|我|她|他)?(?:去)?)?\s*"
    r"(?P<op>.+)$")
_TEACH_CLAUSE_FUTURE_RE = re.compile(
    r"^(?:以后|下次|今后|往后|之后|从现在起|从今以后|每当|每次|如果|要是|假如|只要|当)?"
    r"(?:我|咱们|咱|老师)?(?:如果|要是|假如)?"
    r"(?:说|喊|叫|讲|提到|听到|提)?"
    r"[「『“\"']?(?P<a>[^「」『』“”\"'\s，,]{1,16}?)[」』”\"']?"
    r"(?:的时候|的时候呢|时|的话)?"
    r"[，,]?(?:你|您)?"
    r"(?:就|便|再|都|要|得|应该|可以|请|帮我|帮忙|给我|去|直接|自动|替我|先|一下)+"
    r"[，,]?(?P<op>.+)$")
_OP_ACTION_WORDS = (
    "打开", "开启", "关闭", "关掉", "切换", "进入", "退出", "启动", "停止",
    "变成", "变小", "变大", "开关", "静音", "防遮挡", "休息", "住手", "看屏幕", "实时",
)
_ALIAS_NOISE_RE = re.compile(
    r"^(?:请|你|我|老师|以后|下次|之后|刚才|这个|那个|就是说|说|喊|叫|讲|提|"
    r"如果|要是|假如|当|只要|每次|每当|从现在起|从今以后|的)+")
_ALIAS_TAIL_RE = re.compile(r"(?:的时候呢|的时候|时|的话|吧|呀|啊|呢|哦|了)$")


def _clean_alias_candidate(raw) -> str:
    s = str(raw or "").strip().strip("“”「」『』\"' ")
    s = s.strip("，,、。.!！ ")
    prev = None
    while s and prev != s:
        prev = s
        s = _ALIAS_NOISE_RE.sub("", s).strip()
        s = _ALIAS_TAIL_RE.sub("", s).strip()
    return s.strip("“”「」『』\"' ")


def _match_existing_alias(candidate: str, role_key: str = ""):
    """候选里含已学过的说法就取它（最长优先）；没命中返回 None。"""
    norm = _norm(candidate)
    if not norm:
        return None
    best = None
    try:
        merged = aliases_for(str(role_key or ""))
    except Exception:  # noqa: BLE001
        merged = {}
    for key, entry in (merged or {}).items():
        k = str(key or "")
        if len(k) >= 2 and k in norm and (entry or {}).get("enabled", True):
            if best is None or len(k) > len(str(best[0])):
                best = (k, str((entry or {}).get("alias") or k))
    try:
        from . import learned_features as _lf
        for feat in _lf.list_features():
            if not feat.get("enabled", True):
                continue
            for t in feat.get("trigger") or ():
                k = _norm(t)
                if len(k) >= 2 and k in norm:
                    if best is None or len(k) > len(str(best[0])):
                        best = (k, str(t))
    except Exception:  # noqa: BLE001
        pass
    return best[1] if best else None


def _resolve_teaching_alias(raw, role_key: str = ""):
    base = str(raw or "").strip().strip("“”「」『』\"' ")
    # 先拿**未去尾语气词**的候选去认已有说法（「挡到画面了」的「了」也是说法的一部分）
    base_lead = _ALIAS_NOISE_RE.sub("", base).strip().strip("“”「」『』\"' ")
    known = _match_existing_alias(base_lead, role_key) or _match_existing_alias(base, role_key)
    if known:
        try:
            validate_alias(known)
        except ValueError:
            return None
        return known
    cand = _clean_alias_candidate(raw)
    if not cand:
        return None
    known = _match_existing_alias(cand, role_key)
    if known:
        cand = known
    else:
        if any(w in cand for w in ("记错", "不对", "说错", "弄错", "纠正", "更正",
                                   "而是", "应该", "其实", "不是")):
            return None
    try:
        validate_alias(cand)
    except ValueError:
        return None
    return cand.strip("“”「」『』\"' ")


def _clean_op_text(raw) -> str:
    s = str(raw or "").strip().strip("。.!！?？~～ ")
    prev = None
    while s and prev != s:
        prev = s
        s = re.sub(r"^(?:就|便|要|会|得|应该|可以|请|你|您|我|帮我|帮忙|给我|去|直接|自动|替我|先|再|然后|一下)+", "", s).strip()
        s = re.sub(r"^帮(?:我|你|您|他|她|它|老师|爱丽丝){0,3}(?=" + "|".join(_OP_ACTION_WORDS) + ")", "", s).strip()
        s = re.sub(r"^(?:让|叫|使)[^，。！？\s]{0,6}?(?=(?:打开|开启|关闭|关掉|切换|进入|退出|启动|停止|变成|变小|变大|开关|静音|防遮挡|休息|住手|看屏幕|实时))", "", s).strip()
        s = re.sub(r"(?:就行|就好|就可以了|可以了|吧|了|哦|呀|啊|的)+$", "", s).strip()
    m = re.match(r"^把(.+?)(打开|开启|关闭|关掉|启动|进入)$", s)
    if m:
        s = m.group(2) + m.group(1)
    return s


def _resolve_op_text(raw):
    op = _clean_op_text(raw)
    if not op:
        return None
    tgt = resolve_target(op)
    if tgt is not None:
        return tgt
    act = open_action_from_text("打开" + op) if not any(
        op.startswith(w) for w in _OP_ACTION_WORDS) else None
    return act


def parse_teaching_text(text, role_key: str = ""):
    """★2026-12-26（v0.12.1）：从老师原句**确定性地**抠出 `(说法, 目标)`；抠不出返回 None。

    只认封闭句式（分句后整句匹配）：
      - 「以后说 / 当我说 / 下次说 X 就(帮我)打开 Y」等条件句；
      - 「把 X 改成 / 换成 Y」；
      - 「X 是 / 就是 / 的意思是 / 代表 Y」（含「你记错了，X 是 Y」）；
    说法必须通过 `validate_alias`，目标必须能 `resolve_target`（白名单内）；拿不准就返回 None，
    由模型标记路径或原对话处理。
    """
    s = str(text or "")
    if not s.strip():
        return None
    for sentence in re.split(r"[。！？!?；;\n]+", s):
        sentence = sentence.strip().strip("“”「」『』\"' ")
        if not sentence:
            continue
        # 1) 条件句允许带逗号（「下次我说想看抖音，你就帮我打开抖音」）——整句先试条件句；
        #    定义 / 改口句必须先按逗号分句，避免把「打开抖音，不是实时看」当成一个目标。
        m = _TEACH_CLAUSE_FUTURE_RE.match(sentence)
        if m:
            alias = _resolve_teaching_alias(m.group("a"), role_key)
            target = _resolve_op_text(m.group("op")) if alias else None
            if alias and target is not None:
                return alias, target
        chunks = [sentence]
        if "，" in sentence or "," in sentence:
            chunks = [c.strip() for c in re.split(r"[，,]+", sentence) if c.strip()]
        for c in chunks:
            if not c:
                continue
            for rx in (_TEACH_CLAUSE_CHANGE_RE, _TEACH_CLAUSE_DEF_RE,
                       _TEACH_CLAUSE_FUTURE_RE):
                m = rx.match(c)
                if not m:
                    continue
                alias = _resolve_teaching_alias(m.group("a"), role_key)
                if not alias:
                    continue
                target = _resolve_op_text(m.group("op"))
                if target is None:
                    continue
                return alias, target
    return None


# 会话语义删除（「忘掉口令 X」「把 X 这个口令删掉」「别再说 X 了」）的封闭句式。
_FORGET_PREFIX_RE = re.compile(
    r"^(?:请|你|帮我)?(?:把|将)?(?:这个|那个|刚才|之前|学过的|记住的)?(?:口令|指令|说法|功能)?\s*"
    r"[「『“\"']?(?P<a>[^，。！？；;\s「」『』“”\"']{2,20}?)[」』”\"']?\s*"
    r"(?:这个|这条|那句)?(?:口令|指令|说法|功能)?\s*"
    r"(?:忘掉|忘记|删掉|删除|去掉|作废|不要了|别用了|别再说|别再用|不要再说|不用再说)(?:吧|了|掉|啦)?$")
_FORGET_HEAD_RE = re.compile(
    r"^(?:请|你|帮我)?(?:忘掉|忘记|删掉|删除|去掉|作废)(?:这个|那个|这条|刚才的)?"
    r"(?:口令|指令|说法|功能)?\s*[「『“\"']?(?P<a>[^，。！？；;\s「」『』“”\"']{2,20}?)"
    r"[」』”\"']?(?:这个|这条|那句)?(?:口令|指令|说法|功能)?(?:吧|了|掉|啦)?$")
_FORGET_TAIL_RE = re.compile(
    r"^(?:以后)?(?:别|不要|不用|不许)(?:再)?(?:用|说|喊|叫|提)\s*"
    r"[「『“\"']?(?P<a>[^，。！？；;\s「」『』“”\"']{2,20}?)[」』”\"']?\s*"
    r"(?:这个|这条)?(?:口令|指令|说法|功能)?\s*(?:了|啦)?$")


def parse_forget_text(text):
    """★2026-12-26（v0.12.1）：会话语义删除口令 → `(kind, name)`；不是删除句返回 None。

    `kind` 为 `"alias"`（口令说法）或 `"feature"`（自建功能名 / 触发说法）；命中与否由调用方
    用账本 / 功能表核对（不存在就不动任何东西）。
    """
    s = str(text or "").strip()
    if not s:
        return None
    s = s.rstrip("。.!！ ")
    for rx in (_FORGET_PREFIX_RE, _FORGET_HEAD_RE, _FORGET_TAIL_RE):
        m = rx.match(s)
        if not m:
            continue
        name = m.group("a").strip("“”「」『』\"' ")
        kind = "feature" if ("功能" in s and "口令" not in s and "指令" not in s) else "alias"
        return kind, name
    return None


__all__ = [
    "ConflictError", "FILE_NAME", "INTENT_LABELS", "LEARN_HINT_OPERATIONS",
    "LEDGER_VERSION", "OPEN_ACTION_TYPES", "STOPWORDS", "aliases_for", "aliases_from_text", "audit",
    "disable", "feature_trigger_error", "find_alias", "forget", "has_test_cue", "intent_label",
    "is_correction_text", "is_teaching_text", "learn_hint_operations", "ledger_entries_for",
    "list_aliases", "match_action", "match_control", "match_setting", "memory_aliases",
    "memory_definition_for", "memory_only_aliases", "memory_sentence", "open_action_from_text",
    "parse_forget_text", "parse_learned_arg", "parse_teaching_text", "reconcile_from_memory",
    "remember", "resolve_action_target", "resolve_intent", "resolve_setting_target",
    "resolve_target", "set_enabled", "setting_intent_from_entry", "setting_learn_actions",
    "store_path", "target_id", "target_label", "trigger_guard", "trigger_items",
    "trigger_relevance", "validate_alias", "validate_feature_trigger", "validate_target",
]
