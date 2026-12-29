# -*- coding: utf-8 -*-
"""角色自建功能 L1 · 宏（2026-12-21，按《口令别名与角色自建功能方案》§4.2）。

边界：软件里没有的「新能力」角色加不出来，只能把**已有原语重新命名（L0 别名，见
`learned_commands`）或重新组合（L1 宏，本模块）**。L2 生成代码插件默认不做。

数据：`memory_root()/learned_features.json`（纯 JSON，原子写）：

    {"version": 1, "features": {"f_0001": {
        "feature_id": "f_0001", "name": "庆祝一下",
        "trigger": ["庆祝一下", "撒花庆祝"],
        "steps": [{"op": "pet.flash_toast", "args": ["撒花~"], "wait_ms": 0}, ...],
        "announce": "好呀，庆祝一下～", "enabled": true,
        "created_at": "2026-12-21 14:02:11"}}}

约束（全部在写入时校验；读取时只匹配）：
- 步数 1~5；`op` 必在白名单 `PRIMITIVES`；参数类型 / 长度严格校验，不含自由文件 / 网络 /
  shell / Qt 对象；每步 `wait_ms` 0~5000；
- 触发说法走 `learned_commands.validate_alias`（长度 / 停用词 / 不撞内置指令），且不能与
  已有口令别名 / 其他功能触发说法冲突；
- 执行：任一步返回 `False` 或抛异常 → `FeatureStepError`（调用方必须如实回执「第 n 步没成」，
  绝不回「已完成」）。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time

from . import command_registry, learned_commands
from .logging_setup import get_logger

LOG = get_logger("learned_features")

FILE_NAME = "learned_features.json"
VERSION = 1
MAX_STEPS = 5
MAX_WAIT_MS = 5000
MAX_TRIGGERS = 6
MAX_TEXT_STATE_TOAST = 20
MAX_TEXT_FLASH = 20
MAX_TEXT_BUBBLE = 60
MAX_ANNOUNCE = 60
_LOCK = threading.RLock()

# 原语白名单：op → (PetWindow 方法名, 中文说明, 参数说明)。顺序即提示词展示顺序。
PRIMITIVES = {
    "pet.set_state": ("set_state", "切换状态（idle/listening/thinking/speaking/working）"),
    "pet.set_power_save": ("set_power_save", "进出防遮挡"),
    "pet.set_locked": ("set_locked", "锁定 / 解锁桌宠"),
    "pet.set_patpat": ("set_patpat", "开 / 关 patpat 模式"),
    "pet.set_state_toast": ("set_state_toast", "状态提示"),
    "pet.clear_state_toast": ("clear_state_toast", "清除状态提示"),
    "pet.flash_toast": ("flash_toast", "闪现提示"),
    "pet.show_bubble": ("show_bubble", "气泡"),
    "pet.hide_bubble": ("hide_bubble", "收起气泡"),
    "pet.set_volume": ("set_volume", "设置音量"),
}
_STATES = ("idle", "listening", "thinking", "speaking", "working")
_STATE_ALIASES = {
    "待机": "idle", "idle": "idle",
    "聆听": "listening", "listening": "listening",
    "思考": "thinking", "thinking": "thinking",
    "说话": "speaking", "speaking": "speaking",
    "工作": "working", "working": "working",
}

# `【记住功能】` 中文步骤 DSL：关键词（长的在前）→ 动作。用于 parse_feature_arg。
_STEP_BOOL_OPS = (
    ("进入防遮挡模式", "pet.set_power_save", True),
    ("进入防遮挡", "pet.set_power_save", True),
    ("开启防遮挡", "pet.set_power_save", True),
    ("打开防遮挡", "pet.set_power_save", True),
    ("退出防遮挡模式", "pet.set_power_save", False),
    ("退出防遮挡", "pet.set_power_save", False),
    ("关闭防遮挡", "pet.set_power_save", False),
    ("防遮挡开", "pet.set_power_save", True),
    ("防遮挡关", "pet.set_power_save", False),
    ("锁定桌宠", "pet.set_locked", True),
    ("固定桌宠", "pet.set_locked", True),
    ("解锁桌宠", "pet.set_locked", False),
    ("取消固定桌宠", "pet.set_locked", False),
    ("开启patpat", "pet.set_patpat", True),
    ("打开patpat", "pet.set_patpat", True),
    ("patpat开", "pet.set_patpat", True),
    ("关闭patpat", "pet.set_patpat", False),
    ("退出patpat", "pet.set_patpat", False),
    ("patpat关", "pet.set_patpat", False),
    ("清除状态提示", "pet.clear_state_toast", None),
    ("收起状态提示", "pet.clear_state_toast", None),
    ("收起气泡", "pet.hide_bubble", None),
    ("隐藏气泡", "pet.hide_bubble", None),
)
_STEP_TEXT_OPS = (
    ("状态提示", "pet.set_state_toast", MAX_TEXT_STATE_TOAST),
    ("闪现提示", "pet.flash_toast", MAX_TEXT_FLASH),
    ("事件提示", "pet.flash_toast", MAX_TEXT_FLASH),
    ("弹提示", "pet.flash_toast", MAX_TEXT_FLASH),
    ("显示气泡", "pet.show_bubble", MAX_TEXT_BUBBLE),
    ("气泡", "pet.show_bubble", MAX_TEXT_BUBBLE),
    ("切换状态", "pet.set_state", 0),
    ("音量", "pet.set_volume", 0),
)


class FeatureStepError(RuntimeError):
    """某一步执行失败（返回 False 或抛异常）。"""

    def __init__(self, index: int, message: str = ""):
        super().__init__(message or f"第 {int(index)} 步没成")
        self.index = int(index)


def primitives_hint() -> str:
    """给提示词看的中文步骤写法（由白名单生成）。"""
    return (
        "进入防遮挡 / 退出防遮挡 / 锁定桌宠 / 解锁桌宠 / 开启patpat / 关闭patpat / "
        "状态提示 文字 / 清除状态提示 / 闪现提示 文字 / 气泡 文字 / 收起气泡 / "
        "切换状态 待机｜聆听｜思考｜说话｜工作 / 音量 0.5"
    )


def store_path():
    from .memory import store as _store
    return _store.memory_root() / FILE_NAME


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_text(value, limit: int, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}不能为空")
    text = value.strip()
    if len(text) > limit:
        raise ValueError(f"{label}最多 {limit} 个字")
    if "\n" in text or "\r" in text:
        raise ValueError(f"{label}不能换行")
    return text


def _validate_args(op: str, args) -> list:
    if not isinstance(args, (list, tuple)):
        raise ValueError("步骤参数必须是列表")
    args = list(args)
    if op == "pet.set_state":
        if len(args) != 1 or str(args[0]) not in _STATES:
            raise ValueError("切换状态的参数必须是 idle/listening/thinking/speaking/working")
        return [str(args[0])]
    if op in ("pet.set_power_save", "pet.set_locked", "pet.set_patpat"):
        if len(args) != 1 or not isinstance(args[0], bool):
            raise ValueError("这个步骤的参数必须是 true / false")
        return [bool(args[0])]
    if op == "pet.set_state_toast":
        if len(args) != 1:
            raise ValueError("状态提示需要一个文字参数")
        return [_check_text(args[0], MAX_TEXT_STATE_TOAST, "状态提示")]
    if op in ("pet.clear_state_toast", "pet.hide_bubble"):
        if args:
            raise ValueError("这个步骤不带参数")
        return []
    if op == "pet.flash_toast":
        if len(args) != 1:
            raise ValueError("闪现提示需要一个文字参数")
        return [_check_text(args[0], MAX_TEXT_FLASH, "闪现提示")]
    if op == "pet.show_bubble":
        if len(args) != 1:
            raise ValueError("气泡需要一个文字参数")
        return [_check_text(args[0], MAX_TEXT_BUBBLE, "气泡文字")]
    if op == "pet.set_volume":
        if len(args) != 1 or not _is_number(args[0]):
            raise ValueError("音量需要一个 0~1 的数字")
        value = float(args[0])
        if value < 0.0 or value > 1.0:
            raise ValueError("音量必须在 0~1 之间")
        return [round(value, 4)]
    raise ValueError(f"不认识的步骤操作：{op}")


def validate_feature(feature) -> dict:
    """校验并归一化一个功能（结构 / 白名单 / 参数类型 / 长度 / 步数）；不合法抛 ValueError。"""
    if not isinstance(feature, dict):
        raise ValueError("功能必须是一个对象")
    name = _check_text(feature.get("name"), 20, "功能名称")
    raw_triggers = feature.get("trigger")
    if isinstance(raw_triggers, str):
        raw_triggers = [raw_triggers]
    if not isinstance(raw_triggers, (list, tuple)) or not raw_triggers:
        raise ValueError("功能至少要有一个触发说法")
    if len(raw_triggers) > MAX_TRIGGERS:
        raise ValueError(f"触发说法最多 {MAX_TRIGGERS} 个")
    triggers = []
    seen = set()
    for item in raw_triggers:
        alias = str(item or "").strip().strip("“”「」『』\"'")
        # ★2026-12-22（v0.11.0）：触发说法用宽松校验（允许与内置指令同名，内置优先、宏兜底），
        #   旧的 `validate_alias` 会把「晚安」这类常用词整条拒收。
        key = learned_commands.validate_feature_trigger(alias)
        if key in seen:
            raise ValueError(f"触发说法重复：{alias}")
        seen.add(key)
        triggers.append(alias)
    raw_steps = feature.get("steps")
    if not isinstance(raw_steps, (list, tuple)) or not raw_steps:
        raise ValueError("功能至少要有一个步骤")
    if len(raw_steps) > MAX_STEPS:
        raise ValueError(f"一个功能最多 {MAX_STEPS} 步")
    steps = []
    for raw_step in raw_steps:
        if not isinstance(raw_step, dict):
            raise ValueError("每一步必须是一个对象")
        op = str(raw_step.get("op") or "").strip()
        if op not in PRIMITIVES:
            raise ValueError(f"不认识的步骤操作：{op or '（空）'}")
        args = _validate_args(op, raw_step.get("args", []))
        wait_raw = raw_step.get("wait_ms", 0)
        if isinstance(wait_raw, bool) or not isinstance(wait_raw, int):
            raise ValueError("wait_ms 必须是整数")
        if wait_raw < 0 or wait_raw > MAX_WAIT_MS:
            raise ValueError(f"wait_ms 必须在 0~{MAX_WAIT_MS} 毫秒之间")
        steps.append({"op": op, "args": args, "wait_ms": int(wait_raw)})
    announce_raw = feature.get("announce", "")
    announce = str(announce_raw or "").strip()
    if len(announce) > MAX_ANNOUNCE:
        raise ValueError(f"announce 最多 {MAX_ANNOUNCE} 个字")
    if "\n" in announce or "\r" in announce:
        raise ValueError("announce 不能换行")
    enabled_raw = feature.get("enabled", True)
    if not isinstance(enabled_raw, bool):
        raise ValueError("enabled 必须是 true / false")
    out = {
        "feature_id": str(feature.get("feature_id") or ""),
        "name": name,
        "trigger": triggers,
        "steps": steps,
        "announce": announce,
        "enabled": enabled_raw,
        "created_at": str(feature.get("created_at") or ""),
    }
    return out


def _load_features() -> dict:
    p = store_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8") or "{}")
    except FileNotFoundError:
        return {}
    except Exception:  # noqa: BLE001
        LOG.warning("学习功能账本无法解析，按空处理：%s", p)
        return {}
    feats = data.get("features") if isinstance(data, dict) else None
    if not isinstance(feats, dict):
        return {}
    out: dict = {}
    for fid, raw in feats.items():
        try:
            item = dict(raw) if isinstance(raw, dict) else {}
            item["feature_id"] = str(fid)
            norm = validate_feature(item)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("忽略一条不合法功能 %r：%s", fid, exc)
            continue
        out[str(fid)] = norm
    return out


def _save_features(features: dict) -> None:
    p = store_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {"version": VERSION, "features": features}
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _next_feature_id(features: dict) -> str:
    best = 0
    for fid in features:
        m = re.fullmatch(r"f_(\d+)", str(fid))
        if m:
            best = max(best, int(m.group(1)))
    nxt = best + 1
    while f"f_{nxt:04d}" in features:
        nxt += 1
    return f"f_{nxt:04d}"


def _trigger_key(alias: str) -> str:
    return command_registry.normalize(alias)


def remember_feature(feature, *, role_key: str = "*", source: str = "chat",
                     overwrite: bool = False) -> dict:
    """校验并写入 `learned_features.json`；与已有口令 / 功能说法冲突时抛 ValueError。

    ★2026-12-26（v0.12.1）：`overwrite=True` 允许**通过对话重教修改已有功能** ——
      - 同名称（或带已有 feature_id）→ 原地更新该功能（保留 feature_id / created_at）；
      - 触发说法撞到别的功能 → 接管该条并整条改写（旧步骤被新步骤覆盖）；
      - 仍绝不占用已学口令别名（口令优先于功能，占了也执行不到，直接拒收更诚实）。
    默认 `overwrite=False` 保持严格冲突拒收（库级调用方 / 测试用）。
    """
    draft = dict(feature or {}) if isinstance(feature, dict) else feature
    with _LOCK:
        features = _load_features()
        # 冲突：同一触发说法不能与已有口令别名（intent / setting）或别的功能重名
        existing_aliases = learned_commands.aliases_for(str(role_key or "*"))
        raw_triggers = []
        if isinstance(draft, dict):
            rt = draft.get("trigger")
            raw_triggers = [rt] if isinstance(rt, str) else list(rt or [])
        replace_id = ""
        if isinstance(draft, dict):
            given_id = str(draft.get("feature_id") or "")
            if given_id and given_id in features:
                if not overwrite:
                    raise ValueError("功能编号已经存在")
                replace_id = given_id
        if overwrite and not replace_id:
            draft_name_key = _trigger_key(str((draft or {}).get("name") or ""))
            for fid, old in features.items():
                if draft_name_key and draft_name_key == _trigger_key(old.get("name", "")):
                    replace_id = fid
                    break
            if not replace_id:
                for alias in raw_triggers:
                    key = _trigger_key(str(alias or ""))
                    for fid, old in features.items():
                        if any(key == _trigger_key(t) for t in (old.get("trigger") or ())):
                            replace_id = fid
                            break
                    if replace_id:
                        break
        existing_triggers = {}
        for fid, item in features.items():
            if replace_id and fid == replace_id:
                continue
            for alias in item.get("trigger") or ():
                existing_triggers[_trigger_key(alias)] = (fid, item.get("name", ""))
        for alias in raw_triggers:
            key = _trigger_key(str(alias or ""))
            if key in existing_triggers:
                fid, nm = existing_triggers[key]
                if not overwrite:
                    raise ValueError(f"触发说法「{alias}」已经被功能「{nm}」用了")
                replace_id = fid
                # 接管这条功能后，它其余触发说法的冲突一并消失（整条会被新定义覆盖）
                existing_triggers = {
                    k: v for k, v in existing_triggers.items() if v[0] != fid
                }
            if key and key in existing_aliases:
                raise ValueError(f"触发说法「{alias}」已经是学过的口令")
        item = dict(draft) if isinstance(draft, dict) else {}
        old_item = features.get(replace_id) if replace_id else None
        if replace_id:
            item["feature_id"] = replace_id
            if not item.get("created_at") and old_item is not None:
                item["created_at"] = str(old_item.get("created_at") or "")
        elif not item.get("feature_id"):
            item["feature_id"] = _next_feature_id(features)
        else:
            item["feature_id"] = str(item["feature_id"])
            if item["feature_id"] in features:
                raise ValueError("功能编号已经存在")
        if not item.get("created_at"):
            item["created_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        item.setdefault("enabled", True)
        item.setdefault("announce", "")
        norm = validate_feature(item)
        features[norm["feature_id"]] = norm
        _save_features(features)
    LOG.info("学习功能已保存：%s「%s」触发=%s 步数=%d 来源=%s%s", norm["feature_id"],
             norm["name"], norm["trigger"], len(norm["steps"]), source,
             "（覆盖旧定义）" if replace_id else "")
    return dict(norm)


def forget_feature(feature_id: str) -> bool:
    fid = str(feature_id or "")
    if not fid:
        return False
    with _LOCK:
        features = _load_features()
        if fid not in features:
            return False
        del features[fid]
        _save_features(features)
    return True


def set_feature_enabled(feature_id: str, enabled: bool) -> bool:
    fid = str(feature_id or "")
    if not fid:
        return False
    with _LOCK:
        features = _load_features()
        if fid not in features:
            return False
        features[fid]["enabled"] = bool(enabled)
        _save_features(features)
    return True


def list_features() -> list:
    return [dict(v) for _k, v in sorted(_load_features().items())]


def feature_items() -> list:
    """★2026-12-22（v0.12.0）：给 API 语义触发的**封闭功能清单**（只读，只含启用中的）。"""
    out = []
    for item in list_features():
        if not item.get("enabled", True):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        triggers = [str(x).strip() for x in (item.get("trigger") or ()) if str(x).strip()]
        out.append({"name": name, "trigger": triggers})
    return out


def find_feature(ref):
    """★2026-12-22（v0.12.0）：按功能名 / 触发说法 / feature_id 精确查启用中的功能；没有返回 None。"""
    raw = str(ref or "").strip().strip("“”「」『』\"'")
    if not raw:
        return None
    key = command_registry.normalize(raw)
    for item in list_features():
        if not item.get("enabled", True):
            continue
        if raw == str(item.get("feature_id") or ""):
            return item
        if key and key == _trigger_key(str(item.get("name") or "")):
            return item
        for alias in item.get("trigger") or ():
            if key and key == _trigger_key(str(alias)):
                return item
    return None


def match_feature(text, wake_words=()):
    """整句精确命中启用中的功能触发说法 → 功能 dict；不做模糊匹配。"""
    raw = command_registry.normalize(text, wake_words)
    if not raw:
        return None
    spec = command_registry.load_spec()
    if command_registry._has_question(raw, spec.get("question_words") or ()):
        return None
    norm = learned_commands._strip_control_prefix(raw)
    if not norm:
        return None
    candidates = set(learned_commands._match_candidates(norm))
    for item in list_features():
        if not item.get("enabled", True):
            continue
        for alias in item.get("trigger") or ():
            key = _trigger_key(alias)
            if key and key in candidates:
                LOG.info("学习功能命中 feature_id=%s trigger=%r name=%r",
                         item.get("feature_id"), alias, item.get("name"))
                return item
    return None


def _parse_step(text: str):
    s = str(text or "").strip().strip("。.，, ")
    if not s:
        return None
    wait_ms = 0
    m_wait = re.search(
        r"(?:(?:（|\()\s*等\s*(\d+)\s*(?:ms|毫秒)?\s*[）)]|@\s*(?:等\s*)?(\d+)\s*(?:ms|毫秒)?)\s*$",
        s,
    )
    if m_wait:
        wait_ms = int(m_wait.group(1) or m_wait.group(2))
        s = s[:m_wait.start()].strip()
    # 布尔 / 无参步骤（最长前缀优先；后面不能再跟自由文字）
    for word, op, val in sorted(_STEP_BOOL_OPS, key=lambda x: len(x[0]), reverse=True):
        if s == word or s.lower() == word.lower():
            args = [] if val is None else [bool(val)]
            return {"op": op, "args": args, "wait_ms": wait_ms}
    # 带参数步骤
    for word, op, limit in _STEP_TEXT_OPS:
        if not s.lower().startswith(word.lower()):
            continue
        rest = s[len(word):].strip(" \t:：、,，")
        if op == "pet.set_state":
            state = _STATE_ALIASES.get(rest.lower())
            if state is None:
                return None
            args = [state]
        elif op == "pet.set_volume":
            raw = rest.strip()
            try:
                if raw.endswith("%"):
                    value = float(raw[:-1]) / 100.0
                else:
                    value = float(raw)
            except ValueError:
                return None
            if value < 0.0 or value > 1.0:
                return None
            args = [round(value, 4)]
        else:
            if not rest:
                return None
            if limit and len(rest) > limit:
                return None
            args = [rest]
        step = {"op": op, "args": args, "wait_ms": wait_ms}
        try:
            _validate_args(op, args)
        except ValueError:
            return None
        return step
    return None


_DRAFT_SEP_RE = re.compile(r"\s*(?:[|｜=＝]|->|→|=>|：|:)\s*")


def _parse_wait_only(text: str):
    """独立的等待步骤（「等 300」/「等待 300 毫秒」）→ 毫秒；不是则 None。"""
    m = re.fullmatch(r"(?:等|等待|停|停顿)\s*(\d+)\s*(?:ms|毫秒)?", str(text or "").strip(), re.I)
    return int(m.group(1)) if m else None


def _build_steps(raw_steps):
    """把步骤文本列表解析成 step dict 列表 → `(steps, error)`。"""
    steps = []
    for text in raw_steps:
        wait_ms = _parse_wait_only(text)
        if wait_ms is not None:
            if not steps:
                return None, f"「{text}」前面没有步骤可等待"
            if wait_ms > MAX_WAIT_MS:
                return None, f"等待时间必须在 0~{MAX_WAIT_MS} 毫秒之间：{text}"
            if steps[-1]["wait_ms"] + wait_ms > MAX_WAIT_MS:
                return None, f"同一处等待时间超过 {MAX_WAIT_MS} 毫秒上限"
            steps[-1]["wait_ms"] = int(steps[-1]["wait_ms"]) + wait_ms
            continue
        step = _parse_step(text)
        if step is None:
            return None, (f"第 {len(steps) + 1} 步没看懂：{text}（可用步骤：{primitives_hint()}）")
        steps.append(step)
    if not steps:
        return None, "至少要有一个步骤"
    if len(steps) > MAX_STEPS:
        return None, f"一个功能最多 {MAX_STEPS} 步（现在 {len(steps)} 步）"
    return steps, None


def _parse_steps(right: str):
    """切分步骤：先按「；/;/换行」；若有不合法且文本里出现中文逗号，再按逗号细化整段重试。"""
    raw_steps = [x.strip() for x in re.split(r"[;；\n]+", str(right or "")) if x.strip()]
    if not raw_steps:
        return None, "没有步骤"
    first_err = None
    attempts = [raw_steps]
    if any(("，" in x or "," in x) for x in raw_steps):
        finer = [p.strip() for x in raw_steps for p in re.split(r"[，,]+", x) if p.strip()]
        if finer != raw_steps:
            attempts.append(finer)
    for candidate in attempts:
        steps, err = _build_steps(candidate)
        if err is None:
            return steps, None
        if first_err is None:
            first_err = err
    return None, first_err


def _parse_feature_arg_detail(arg: str):
    """解析 `【记住功能】` → `(draft, reason)`；失败时 reason 是给模型 / 回执看的中文原因。"""
    s = str(arg or "").strip()
    if not s:
        return None, "内容是空的"
    m = _DRAFT_SEP_RE.search(s)
    if not m:
        return None, "缺少「|」（写法：名称 | 步骤1；步骤2）"
    left, right = s[:m.start()].strip(), s[m.end():].strip()
    if not left or not right:
        return None, "名称或步骤是空的（写法：名称 | 步骤1；步骤2）"
    raw_names = [x.strip().strip("“”「」『』\"'") for x in re.split(r"[/／、,，]", left)]
    names = [x for x in raw_names if x]
    if not names:
        return None, "没有名称"
    steps, err = _parse_steps(right)
    if err is not None:
        return None, err
    draft = {
        "name": names[0],
        "trigger": names,
        "steps": steps,
        "announce": "",
        "enabled": True,
    }
    try:
        validate_feature(draft)
    except ValueError as exc:
        return None, str(exc)
    return draft, None


def parse_feature_arg(arg: str):
    """解析 `【记住功能】名称 / 别名 | 步骤1；步骤2` → 功能草稿 dict；不合法返回 None。

    - 前半是名称（用 `/`、`、`、`,` 分隔的多个触发说法；第一个是名称）；
    - 后半用 `；` / `;` / 换行分开的 1~5 个步骤（失败时会再尝试用中文逗号切）；
      分隔符认 `|` `｜` `=` `＝` `：` `:` `->` `→` `=>`；
    - 独立一步 `等 300` / `等待 300 毫秒` → 累加到上一步的 `wait_ms`；
    - 解析后走 `validate_feature`（白名单 / 参数 / 步数）才算合法。
    """
    return _parse_feature_arg_detail(arg)[0]


def explain_feature_arg(arg: str) -> str:
    """解析失败的原因（中文一句）；解析成功返回空串（给「没记住」回执带去给模型修正）。"""
    draft, reason = _parse_feature_arg_detail(arg)
    return "" if draft is not None else (reason or "没看懂步骤")


_STATE_PROBES = {
    "pet.set_power_save": "is_power_save",
    "pet.set_locked": "is_locked",
    "pet.set_patpat": "is_patpat",
}


def apply_step(pet, step: dict, *, index: int = 1):
    """执行一步原语；失败 → `FeatureStepError(index)`。

    ★2026-12-22（v0.11.0）：`set_power_save / set_locked / set_patpat` 的返回值语义是
    「**是否真的发生了切换**」—— 状态本来就已经是目标时返回 `False`，那不是失败。
    所以返回 `False` 时用对应的 `is_*()` 回读：状态已等于目标 ⇒ **幂等成功**；
    只有回读不到（或状态不符）才判失败。
    """
    op = str((step or {}).get("op") or "")
    meta = PRIMITIVES.get(op)
    if meta is None:
        raise FeatureStepError(index, f"第 {index} 步不认识操作：{op}")
    method_name = meta[0]
    try:
        args = _validate_args(op, (step or {}).get("args", []))
    except ValueError as exc:
        raise FeatureStepError(index, f"第 {index} 步参数不合法：{exc}") from exc
    fn = getattr(pet, method_name, None)
    if not callable(fn):
        raise FeatureStepError(index, f"第 {index} 步做不到：没有 {method_name}")
    try:
        result = fn(*args)
    except Exception as exc:  # noqa: BLE001
        raise FeatureStepError(index, f"第 {index} 步出错：{exc}") from exc
    if result is False:
        probe = _STATE_PROBES.get(op)
        getter = getattr(pet, probe, None) if probe else None
        if callable(getter) and len(args) == 1:
            try:
                if bool(getter()) == bool(args[0]):
                    return True          # 目标状态已经满足：幂等成功（不算没成）
            except Exception:  # noqa: BLE001
                pass
        raise FeatureStepError(index, f"第 {index} 步没有成功")
    return result


__all__ = [
    "FILE_NAME", "FeatureStepError", "MAX_STEPS", "MAX_WAIT_MS", "PRIMITIVES",
    "VERSION", "apply_step", "explain_feature_arg", "feature_items", "find_feature",
    "forget_feature", "list_features", "match_feature", "parse_feature_arg",
    "primitives_hint", "remember_feature", "set_feature_enabled", "store_path",
    "validate_feature",
]
