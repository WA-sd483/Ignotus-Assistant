"""声明式通用设置注册表 + 语音短语匹配（纯逻辑，不 import Qt）。

通用设置里的普通项（开关 / 选项 / 数值 / 动作）在这里登记一次，语音短语由标题、
别名与控件类型自动生成。`main.py` 只负责把匹配到的意图落地；新增普通开关不需要再改
`on_command` 里的 if/elif 链。

★显式不开放语音的项目必须写 `voice=False` + `exclude_reason`：语音模型、关闭行为、帮助卡片。
★设置页每一行也必须带同一个 `setting_key`，完整性测试会双向核对。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable, Sequence

from . import command_registry


@dataclass(frozen=True)
class SettingSpec:
    """一条通用设置的声明。

    `kind`：toggle / choice / range / action / path。
    `config_path`：cfg 里的落点；action 可以没有。
    `handler_key`：有副作用的项（自启、静音、桌宠、音量）在 main.py 登记的落地器。
    """

    key: str
    title: str
    group: str
    kind: str
    config_path: tuple[str, ...] | None = None
    aliases: tuple[str, ...] = ()
    options: tuple[tuple[str, tuple[str, ...]], ...] = ()
    min_value: float | None = None
    max_value: float | None = None
    step: float = 0.05
    unit: str = ""
    handler_key: str = ""
    voice: bool = True
    exclude_reason: str = ""
    on_aliases: tuple[str, ...] = ()
    off_aliases: tuple[str, ...] = ()
    value_phrases: tuple[tuple[str, tuple[str, ...]], ...] = ()
    priority: int = 0
    threshold: float = 0.94
    allow_bare_options: bool = False
    allow_bare_range: bool = False
    # ★2026-12-21（口令别名方案 §3.3.2）：显式声明「可被口头别名学习」的动作表。
    #   ((action, 中文操作名), ...)；默认空 = 不开放。带自由文本 / 数值参数的项永不声明。
    learn_actions: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class SettingIntent:
    """一次设置语音命令。action = on / off / set / increase / decrease / run / uncertain。"""

    key: str
    action: str
    value: Any
    score: float
    text: str


SETTINGS: tuple[SettingSpec, ...] = (
    SettingSpec(
        "auto_start", "开机自启", "启动", "toggle",
        config_path=("general", "auto_start"),
        aliases=("开机自动启动", "开机启动", "自动启动", "自启动", "开机自启动"),
        on_aliases=("开机时自动启动", "开机后自动启动", "开机自动运行",
                    "随系统启动", "随开机启动", "开机自己启动", "一开机就启动"),
        off_aliases=("不要开机自启", "别开机自启", "不用开机自启", "开机不要启动",
                      "不想开机自启", "别让电脑开机自启", "不要让电脑开机自启"),
        handler_key="autostart", priority=30,
        learn_actions=(("toggle", "开关开机自启"),),
    ),
    SettingSpec(
        "voice_model_download", "音色克隆模型下载", "语音模型", "action",
        voice=False, exclude_reason="语音模型分组不开放语音操作",
    ),
    SettingSpec(
        "voice_model_dir", "安装位置", "语音模型", "path",
        config_path=("general", "model_dir"),
        voice=False, exclude_reason="语音模型分组不开放语音操作",
    ),
    SettingSpec(
        "mute_mode", "静音模式", "模式切换", "toggle",
        config_path=("general", "mute_mode"),
        aliases=("静音", "静音状态"), handler_key="mute", priority=80,
    ),
    SettingSpec(
        "patpat_mode", "patpat模式", "模式切换", "toggle",
        config_path=("general", "patpat_mode"),
        aliases=("patpat", "拍拍模式", "摸摸模式", "摸摸头", "拍拍头"),
        handler_key="patpat", priority=50,
        learn_actions=(("toggle", "开关patpat模式"),),
    ),
    # ---- 默认输入模式（2026-12-28，v0.13.2；★v0.13.4 解耦）----
    # 这条 spec 同时承担两件事，**语义已分开**：
    #   · 设置页那一行「默认输入模式」= 每次打开软件时的初始输入模式（仅落 cfg，不切当前）；
    #   · 指令入口（语音态说 / 打字态打字）= **切换当前输入模式**（handler_key="input_mode"
    #     → main.py 只切界面 + 主流程状态，不写 cfg、不动设置页那一行）；
    #   按钮和 Esc 仍归聊天输入区自己管。
    SettingSpec(
        "input_mode", "默认输入模式", "模式切换", "choice",
        config_path=("general", "input_mode"),
        aliases=("输入模式", "默认输入方式", "输入方式"),
        options=(("voice", ("语音输入", "语音模式", "语音")),
                 ("text", ("文字输入", "文字模式", "文字", "打字输入", "打字", "文本输入"))),
        value_phrases=(
            ("voice", ("语音输入", "语音输入模式", "切换到语音输入", "切到语音输入",
                       "切换为语音输入", "换到语音输入", "换成语音输入", "改为语音输入",
                       "改成语音输入", "切回语音输入", "切回语音", "切换到语音",
                       "切到语音", "用语音输入", "改回语音输入")),
            ("text", ("文字输入", "文字输入模式", "打字输入", "切换到文字输入", "切到文字输入",
                      "切换为文字输入", "换到文字输入", "换成文字输入", "改为文字输入",
                      "改成文字输入", "切换到文字", "切到文字", "切换到打字", "切到打字",
                      "切换到打字输入", "切到打字输入", "用文字输入", "用打字输入")),
        ),
        handler_key="input_mode", priority=75, allow_bare_options=True,
    ),
    # ---- 视觉（2026-12-17，视觉方案 §5.1 / §5.3）----
    # ★2026-12-19：设置页的「视觉」开关已删除（默认打开、恒开）⇒ 不再有 vision_enabled 这条
    #   SettingSpec；「实时视觉」开关仍在，不开放设置注册表的语音开关；
    #   语音只认 `commands.json` 的两条控制指令 live_on / live_off（§5.8）。
    SettingSpec(
        "vision_live_enabled", "实时视觉", "模式切换", "toggle",
        config_path=("general", "vision_live_enabled"),
        voice=False, exclude_reason="实时视觉开关涉及隐私确认，只从设置页开启",
    ),
    SettingSpec(
        "vision_live_rate", "实时视觉频率", "模式切换", "choice",
        config_path=("general", "vision_live_rate"),
        options=(("calm", ("平静", "30 秒")), ("normal", ("普通", "15 秒")),
                 ("dense", ("高频", "8 秒"))),
        voice=False, exclude_reason="实时视觉频率只从设置页选择",
    ),
    # ---- 手部操作（2026-12-18，手部操作方案第二版；用户口径：所有操作都不需要确认卡）----
    # ★2026-12-19：设置页的「手」开关已删除（默认打开、恒开）⇒ 不再有 hands_enabled 这条 SettingSpec；
    # 「单轮点击次数上限」（原「步数上限」，v0.13.4 仅改文案）仍可调，不开放设置注册表的语音开关。
    SettingSpec(
        "hands_max_steps", "单轮点击次数上限", "模式切换", "range",
        config_path=("general", "hands_max_steps"),
        min_value=1, max_value=20, step=1, unit="次",
        voice=False, exclude_reason="单轮点击次数上限只从设置页调整",
    ),
    SettingSpec(
        "close_action", "关闭主界面时", "关闭行为", "choice",
        config_path=("general", "close_action"),
        options=(("tray", ("最小化到托盘", "托盘")), ("quit", ("关闭软件", "退出软件"))),
        voice=False, exclude_reason="关闭行为不开放语音操作",
    ),
    SettingSpec(
        "lock_pet", "桌宠固定", "桌宠调整", "toggle",
        config_path=("general", "lock_pet"),
        aliases=("角色固定", "固定桌宠", "锁定桌宠", "固定位置", "锁定位置",
                 "桌宠", "角色", "小人"),
        on_aliases=("固定桌宠", "锁定桌宠", "禁止拖动", "不让拖动", "锁定位置",
                    "固定位置", "别让桌宠乱跑", "不让桌宠乱跑", "禁止移动桌宠",
                    "锁住", "锁上", "固定住", "别乱跑", "不乱跑", "乱跑",
                    "别拖走", "拖不走", "不许动", "别动"),
        off_aliases=("取消固定", "解除固定", "解锁桌宠", "允许拖动", "可以拖动",
                      "解锁位置", "取消位置锁定", "松开桌宠", "让桌宠可以拖动",
                      "让桌宠能拖动", "解除桌宠锁定", "取消桌宠锁定", "解锁",
                      "松开", "放开", "可以拖", "能拖", "拖得动", "解除锁定",
                      "取消锁定"),
        handler_key="pet_lock", priority=60,
        learn_actions=(("toggle", "开关桌宠固定"),),
    ),
    SettingSpec(
        "volume", "音量", "桌宠调整", "range",
        config_path=("volume",),
        aliases=("声音", "声音大小", "音量大小", "声量"),
        min_value=0.0, max_value=1.0, step=0.05, unit="%",
        handler_key="volume", priority=70, allow_bare_range=True,
    ),
    SettingSpec(
        "reset_pet_pos", "重置角色位置", "桌宠调整", "action",
        aliases=("重置位置", "重置一下位置", "位置重置一下", "角色位置重置",
                 "放回默认位置", "回到默认位置", "恢复默认位置", "放回原位",
                 "回到原位", "回到原来的位置", "回到老位置", "放回原来的位置",
                 "把桌宠放回去", "桌宠回原位", "恢复位置", "恢复一下位置",
                 "位置恢复一下", "位置复原", "复原位置", "移回默认位置",
                 "移动回默认位置", "移回原位"),
        handler_key="pet_reset", priority=55,
        learn_actions=(("run", "重置角色位置"),),
    ),
    SettingSpec(
        "pet_default_side", "角色默认位置", "桌宠调整", "choice",
        config_path=("general", "pet_default_side"),
        aliases=("桌宠默认位置", "桌宠位置", "角色位置", "默认位置",
                 "桌宠", "角色", "小人"),
        options=(("left", ("左侧", "左边", "左面", "左", "屏幕左侧", "屏幕左边",
                            "左下角", "屏幕左下角", "左端")),
                 ("right", ("右侧", "右边", "右面", "右", "屏幕右侧", "屏幕右边",
                             "右下角", "屏幕右下角", "右端"))),
        value_phrases=(
            ("left", ("以后放在左边", "以后放左边", "放在左边", "桌宠放左边",
                       "把桌宠放在左边", "默认放左边", "以后在左边")),
            ("right", ("以后放在右边", "以后放右边", "放在右边", "桌宠放右边",
                        "把桌宠放在右边", "默认放右边", "以后在右边")),
        ),
        handler_key="pet_side", priority=65, allow_bare_options=True,
    ),
    SettingSpec(
        "help_guide", "使用引导", "帮助", "action",
        voice=False, exclude_reason="帮助卡片不开放语音操作",
    ),
    SettingSpec(
        "help_self_check", "一键自检", "帮助", "action",
        voice=False, exclude_reason="帮助卡片不开放语音操作",
    ),
    SettingSpec(
        "help_update", "版本更新", "帮助", "action",
        voice=False, exclude_reason="帮助卡片不开放语音操作",
    ),
)

_BY_KEY = {spec.key: spec for spec in SETTINGS}

_ON_PREFIX = ("打开", "开启", "启动", "进入", "开一下", "启用", "打开一下")
_OFF_PREFIX = ("关闭", "关掉", "退出", "取消", "关一下", "禁用", "停用",
               "别", "不要", "不用")
_ON_SUFFIX = ("打开", "开启", "开一下", "开", "启用")
_OFF_SUFFIX = ("关闭", "关掉", "关一下", "关", "禁用", "停用")

# choice 的精确短语只保留少量高频骨架；其余「名称 + 动词 + 选项」由下面的
# 结构化匹配处理。候选表不再随动词数量膨胀（以前位置一项就生成上万条）。
_CHOICE_TEMPLATE_VERBS = ("设为", "改成", "移到")
_CHOICE_VERBS = ("设为", "设置成", "设置到", "调整到", "调整成", "调至", "改至",
                 "设至", "改成", "改到", "调到", "调成", "切换为", "切换成",
                 "切换到", "切到", "切成", "切回", "换回", "改为", "换为",
                 "换成", "换到", "移到",
                 "移动到", "移动至", "挪到", "挪至", "放到", "放在", "放至",
                 "靠", "靠到", "靠在", "靠向", "去", "到", "待在", "呆在",
                 "站在", "站到", "停在", "停到", "待", "在", "变成", "选", "用",
                 "放", "移", "挪", "摆", "偏", "往", "向")
_BARE_CHOICE_VERBS = ("移动到", "移动至", "移到", "挪到", "挪至", "放到", "放在",
                      "切换到", "切换成", "切换为", "切到", "切成", "切回",
                      "换到", "换成", "换为", "换回", "改成", "改为", "改回",
                      "靠到", "靠向", "靠", "往", "向",
                      "去", "待在", "呆在", "待", "站在", "停在", "停到", "放",
                      "移", "挪", "摆", "偏")
_RANGE_HINTS = ("调", "设", "改", "变", "到", "为", "成", "加", "减", "大", "小",
                "高", "低", "响", "轻", "吵", "提高", "降低", "百分", "半",
                "最大", "最小", "点", "一点", "一些", "点儿")
_MAX_WORDS = ("最大", "最大声", "最高", "调到最大", "开到最大", "声音最大")
_MIN_WORDS = ("最小", "最小声", "最低", "调到最小", "开到最小", "声音最小")
_PLUS_WORDS = ("调大", "增大", "加大", "增加", "大一点", "大点", "大些", "大声",
               "大声点", "再大点", "开大", "提高", "调高", "高一点", "高点", "高些",
               "加", "升", "响一点", "太小声", "太小", "大", "高", "响")
_MINUS_WORDS = ("调小", "减小", "减少", "降低", "小一点", "小点", "小些", "小一些",
                "小声", "小声点", "再小点", "关小", "调低", "低一点", "低点", "低些",
                "减", "降", "太吵", "太响", "太大", "太大了", "很大", "好大",
                "好响", "太难听", "太大声", "小", "低", "轻", "轻一点", "轻点", "吵")

# 不带设置名时只认「明显在说音量」的完整短句；单字「大 / 小」会把「小人」
#「左边有一个按钮」之类误吸进来。带设置名时才启用完整方向词表。
_BARE_PLUS_WORDS = ("大声点", "大声一点", "大声些", "大点声", "声音大点",
                    "声音大一点", "响一点", "响点", "高一点", "调大点", "再大点",
                    "大声")
_BARE_MINUS_WORDS = ("小声点", "小声一点", "小声些", "小点声", "声音小点",
                     "声音小一点", "轻一点", "轻点", "低一点", "调小点", "再小点",
                     "太吵了", "太吵", "太响了", "太响", "小声")

_NEGATIONS = ("不许", "不准", "不想让", "不想", "不要", "不用", "别", "禁止")
_TOGGLE_ON_WORDS = ("打开一下", "打开", "开启", "启用", "启动", "进入", "开一下", "开")
_TOGGLE_OFF_WORDS = ("关闭", "关掉", "退出", "取消", "停用", "禁用", "关一下", "关")
_AMBIGUOUS_RANGE_WORDS = ("大不大", "小不小", "高不高", "低不低", "吵不吵", "响不响")

# 结构化匹配用的「非语义填充词」。只删这些，不猜自由文本；删不干净就不执行。
_FILLER_WORDS = tuple(sorted({
    "麻烦你帮我", "能不能帮我", "可以帮我", "请帮我", "帮我一下", "能不能", "可以帮我",
    "帮我", "给我", "请", "麻烦", "把", "将", "让", "给", "我想", "我要", "我", "你",
    "能", "可以", "能否", "可否", "一下", "一遍", "一点", "一些", "点儿", "稍微", "稍",
    "吧", "啊", "呀", "哦", "喔", "啦", "嘛", "呢", "吗", "么", "好", "了", "的", "就", "也", "先",
    "要", "需要", "想要", "应该", "得",
    "现在", "以后", "平时", "一直", "都", "再", "已经", "刚才", "马上", "立刻", "赶紧",
    "电脑", "系统", "机器", "开关", "模式", "状态", "设置", "调整", "调", "改", "换",
    "切", "选", "用", "最", "屏幕", "往", "向", "到", "在", "于", "成", "为", "位置",
    "那边", "边", "里", "角", "这", "那", "这个", "那个", "默认", "老师", "桌面",
    "桌宠", "角色", "小人", "固定", "拖动", "拖", "走动", "到处",
}, key=len, reverse=True))

_REQUEST_PREFIXES = (
    "你能不能帮我", "你可以帮我", "你帮我", "能不能帮我", "可以帮我", "能帮我",
    "能否帮我", "可否帮我", "你能不能", "你可以", "能不能", "可以", "能否", "可否",
    "帮我", "请帮我", "麻烦你", "麻烦", "请", "能",
)


def _is_request(norm: str) -> bool:
    """礼貌请求句（「能帮我关掉…吗」）仍是指令；真正的疑问句才交给 AI。"""
    if not norm:
        return False
    if norm.endswith(("可以吗", "行吗", "好吗", "可以么", "行么", "好不好")):
        return True
    return norm.endswith(("吗", "么", "嘛")) and any(
        norm.startswith(prefix) for prefix in _REQUEST_PREFIXES)


def all_settings() -> tuple[SettingSpec, ...]:
    return SETTINGS


def voice_settings() -> tuple[SettingSpec, ...]:
    return tuple(spec for spec in SETTINGS if spec.voice)


def get_setting(key: str) -> SettingSpec | None:
    return _BY_KEY.get(str(key or ""))


def _norm(text) -> str:
    return command_registry.normalize(text)


@lru_cache(maxsize=1)
def _prefixes() -> tuple[str, ...]:
    spec = command_registry.load_spec()
    values = []
    for key in ("control_prefixes", "polite_prefixes"):
        values.extend(str(x) for x in (spec.get(key) or ()) if str(x).strip())
    return tuple(sorted({_norm(x) for x in values if _norm(x)}, key=len, reverse=True))


def _strip_prefixes(norm: str) -> str:
    """去掉一次或多次礼貌 / 控制前缀（「帮我打开 X」→「打开 X」）。"""
    for _ in range(4):
        changed = False
        for prefix in _prefixes():
            if prefix and norm.startswith(prefix) and len(norm) > len(prefix):
                norm = norm[len(prefix):]
                changed = True
                break
        if not changed:
            break
    return norm


def _is_question(norm: str, raw: str = "") -> bool:
    words = command_registry.load_spec().get("question_words") or ()
    if not any(_norm(w) and _norm(w) in norm for w in words):
        return False
    # 去掉礼貌前缀前先看原句：「能帮我关掉分段回复吗」是请求，不是提问。
    return not _is_request(raw or norm)


@lru_cache(maxsize=None)
def _names(spec: SettingSpec) -> tuple[str, ...]:
    seen: list[str] = []
    for raw in (spec.title, *spec.aliases):
        name = _norm(raw)
        if not name or name in seen:
            continue
        seen.append(name)
        if name.endswith("模式") and len(name) > 2:
            base = name[:-2]
            # ★2026-12-28（v0.13.2）：「输入模式」若再派生出「输入」，它会落在选项标签
            #   「文字输入 / 语音输入」里 ⇒ 描述句「我在用文字输入」被误当成切换指令（实测）。
            #   派生名一旦与某个选项标签互相包含就不要它（有歧义）。
            labels = tuple(str(lbl) for _val, lbls in spec.options for lbl in lbls)
            ambiguous = any(base in lbl or lbl in base for lbl in labels)
            if base and base not in seen and not ambiguous:
                seen.append(base)
    return tuple(seen)


@lru_cache(maxsize=None)
def _toggle_phrases(spec: SettingSpec) -> tuple[tuple[str, ...], tuple[str, ...]]:
    on: set[str] = set()
    off: set[str] = set()
    names = list(_names(spec))
    names.extend(name + "模式" for name in tuple(names) if not name.endswith("模式"))
    for name in names:
        if not name:
            continue
        for verb in _ON_PREFIX:
            on.add(verb + name)
        for verb in _OFF_PREFIX:
            off.add(verb + name)
        for verb in _ON_SUFFIX:
            on.add(name + verb)
            on.add("把" + name + verb)
        for verb in _OFF_SUFFIX:
            off.add(name + verb)
            off.add("把" + name + verb)
    on.update(_norm(x) for x in spec.on_aliases if _norm(x))
    off.update(_norm(x) for x in spec.off_aliases if _norm(x))
    return tuple(sorted(x for x in on if x)), tuple(sorted(x for x in off if x))


@lru_cache(maxsize=None)
def _choice_phrases(spec: SettingSpec) -> dict[str, tuple[str, ...]]:
    out: dict[str, set[str]] = {}
    names = _names(spec)
    for value, labels in spec.options:
        bucket = out.setdefault(str(value), set())
        for label in labels:
            label = _norm(label)
            if not label:
                continue
            for name in names:
                bucket.update((f"{name}{label}", f"{label}{name}"))
                for verb in _CHOICE_TEMPLATE_VERBS:
                    bucket.update((
                        f"{name}{verb}{label}", f"把{name}{verb}{label}",
                    ))
            if spec.allow_bare_options:
                bucket.update(f"{verb}{label}" for verb in _BARE_CHOICE_VERBS)
        for phrase in dict(spec.value_phrases).get(str(value), ()):
            phrase = _norm(phrase)
            if phrase:
                bucket.add(phrase)
    return {value: tuple(sorted(x for x in phrases if x)) for value, phrases in out.items()}


@lru_cache(maxsize=None)
def _action_phrases(spec: SettingSpec) -> tuple[str, ...]:
    out: set[str] = set()
    for name in _names(spec):
        out.add(name)
        out.add("帮我" + name)
        out.add("请" + name)
        out.add("麻烦" + name)
    return tuple(sorted(x for x in out if x))


def _find_name(spec: SettingSpec, norm: str) -> str:
    """取句子里最长的设置名 / 别名（长名优先，避免「角色」吃掉「角色默认位置」）。"""
    for name in sorted(_names(spec), key=len, reverse=True):
        if name and name in norm:
            return name
    return ""


def _consume_fillers(text: str) -> str:
    """删掉已知的礼貌词 / 语气词 / 连接词，返回剩余的「未解释文本」。"""
    out = text
    for word in _FILLER_WORDS:
        if word and word in out:
            out = out.replace(word, "")
    return out


def _match_toggle_flexible(spec: SettingSpec, norm: str) -> SettingIntent | None:
    """结构化开关匹配：设置名 + 可解释的开 / 关语义。"""
    name = _find_name(spec, norm)
    if not name:
        return None
    rest = norm.replace(name, "", 1)
    if not rest:
        return None

    on_aliases = sorted({_norm(x) for x in spec.on_aliases if _norm(x)},
                        key=len, reverse=True)
    off_aliases = sorted({_norm(x) for x in spec.off_aliases if _norm(x)},
                         key=len, reverse=True)
    direction = ""
    for alias in on_aliases:
        if alias in rest:
            direction = "on"
            rest = rest.replace(alias, "", 1)
            break
    if not direction:
        for alias in off_aliases:
            if alias in rest:
                direction = "off"
                rest = rest.replace(alias, "", 1)
                break

    if not direction:
        neg = next((word for word in _NEGATIONS if word in rest), "")
        on = next((word for word in _TOGGLE_ON_WORDS if word in rest), "")
        off = next((word for word in _TOGGLE_OFF_WORDS if word in rest), "")
        if neg and on and not off:
            direction = "off"          # 不要打开 = 关
        elif neg and off and not on:
            direction = "on"           # 别关闭 = 保持开
        elif on and not off:
            direction = "on"
        elif off and not on:
            direction = "off"
        elif neg and not on and not off:
            direction = "off"          # 别开机自启
        if direction:
            for word in sorted({item for item in (neg, on, off) if item},
                               key=len, reverse=True):
                rest = rest.replace(word, "", 1)

    if not direction or _consume_fillers(rest):
        return None
    return SettingIntent(spec.key, direction, direction == "on", 0.96, norm)


def _match_choice_flexible(spec: SettingSpec, norm: str) -> SettingIntent | None:
    """结构化选项匹配：设置名 + 选项标签 + 可解释的方位 / 移动动词。"""
    name = _find_name(spec, norm)
    if not name and not spec.allow_bare_options:
        return None
    base = norm.replace(name, "", 1) if name else norm
    for value, labels in spec.options:
        for label in sorted({_norm(item) for item in labels if _norm(item)},
                            key=len, reverse=True):
            if label not in base:
                continue
            rest = base.replace(label, "", 1)
            if not name and not any(verb in rest for verb in _BARE_CHOICE_VERBS):
                continue
            for verb in sorted(_CHOICE_VERBS, key=len, reverse=True):
                if verb and verb in rest:
                    rest = rest.replace(verb, "", 1)
            if _consume_fillers(rest):
                continue
            return SettingIntent(spec.key, "set", value, 0.97 if name else 0.96, norm)
    return None


def _match_action_flexible(spec: SettingSpec, norm: str) -> SettingIntent | None:
    """结构化动作匹配：动作别名可以出现在「把 / 让 / 帮我…」这类包装里。"""
    for alias in sorted({_norm(item) for item in (spec.title, *spec.aliases)
                         if _norm(item)}, key=len, reverse=True):
        if alias not in norm:
            continue
        rest = norm.replace(alias, "", 1)
        if not _consume_fillers(rest):
            return SettingIntent(spec.key, "run", None, 0.96, norm)
    return None


def _best_phrase(norm: str, phrases: Sequence[str], threshold: float):
    candidates = tuple(x for x in phrases if x)
    if not candidates:
        return None
    truncated = False
    for candidate in candidates:
        if norm == candidate:
            return 1.0, norm
        # 先认完整短语，再拒绝「完整短语少了尾巴」的残片（与 commands.json 同口径）。
        if candidate.startswith(norm):
            truncated = True
    if truncated:
        return None
    # ★候选表仍可能有几百条（选项 × 名称 × 少量高频骨架）。先用长度上界 + 共同字符数做
    #   廉价预筛，只把真正可能够阈值的候选交给 `similarity()`；语音误识通常仍会保留至少两个
    #   相同汉字。结构化匹配会先处理绝大多数自然说法，这里只负责模糊兜底。
    norm_chars = set(norm)
    norm_len = len(norm)
    best = (0.0, "")
    for candidate in candidates:
        if len(candidate) < 3:
            continue
        cand_len = len(candidate)
        ratio_cap = 2.0 * min(norm_len, cand_len) / (norm_len + cand_len)
        if ratio_cap < threshold - 0.08:
            continue
        if len(norm_chars & set(candidate)) < 2:
            continue
        score = command_registry.similarity(norm, candidate)
        if score > best[0]:
            best = (score, candidate)
    if best[0] >= threshold:
        return best
    return None


def _cn_number(text: str) -> float | None:
    """解析 0~100 的常见中文数字（五十 / 五十五 / 一百 / 十）。"""
    # 「百分之五十」里的第一个「百」是百分号，不是数值本身；先取「百分之」后面的数字。
    percent = re.search(r"百分之([零〇一二两三四五六七八九十百]+)", text)
    if percent:
        text = percent.group(1)
    digits = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3,
              "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
    match = re.search(r"[零〇一二两三四五六七八九十百]+", text)
    if not match:
        return None
    value = match.group(0)
    if "百" in value:
        return 100.0 if value.startswith("一百") or value == "百" else None
    if "十" in value:
        left, _, right = value.partition("十")
        tens = digits.get(left, 1) if left else 1
        ones = digits.get(right, 0) if right else 0
        return float(tens * 10 + ones)
    if all(ch in digits for ch in value):
        number = 0
        for ch in value:
            number = number * 10 + digits[ch]
        return float(number)
    return None


def _extract_number(text: str) -> float | None:
    match = re.search(r"\d+(?:\.\d+)?", text)
    if match:
        try:
            return float(match.group(0))
        except ValueError:
            return None
    return _cn_number(text)


def _as_fraction(value: float, has_decimal: bool) -> float:
    if has_decimal and 0.0 <= value <= 1.0:
        return value
    return value / 100.0


def _absolute_range_target(text: str) -> float | None:
    """从「调到 / 高到 / 设成 … 80」里取**目标值**（区别于「加 10%」的增量）。"""
    match = re.search(
        r"(?:调到|调为|调成|设到|设为|改成|改到|变成|到|为|成)"
        r"(?:百分之)?(\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百]+)",
        text,
    )
    if not match:
        return None
    raw = match.group(1)
    number = _extract_number(raw)
    if number is None:
        return None
    return _as_fraction(number, bool(re.search(r"\d+\.\d+", raw)))


def _match_range(spec: SettingSpec, norm: str) -> SettingIntent | None:
    names = sorted((name for name in _names(spec) if name), key=len, reverse=True)
    name = next((item for item in names if item in norm), "")
    bare = not name
    if name:
        index = norm.find(name)
        around = norm[:index] + norm[index + len(name):]
    elif spec.allow_bare_range:
        around = norm
    else:
        return None
    if not around:
        return None
    if any(word in norm for word in _AMBIGUOUS_RANGE_WORDS):
        return None
    if any(word in around for word in _MAX_WORDS):
        return SettingIntent(spec.key, "set", spec.max_value, 1.0, norm)
    if any(word in around for word in _MIN_WORDS):
        return SettingIntent(spec.key, "set", spec.min_value, 1.0, norm)
    if "一半" in around or "半" in around and ("调到" in around or "百分之" in around):
        return SettingIntent(spec.key, "set", 0.5, 1.0, norm)
    if bare:
        plus_words = _BARE_PLUS_WORDS
        minus_words = _BARE_MINUS_WORDS
    else:
        plus_words = _PLUS_WORDS
        minus_words = _MINUS_WORDS
    plus_hit = max((word for word in plus_words if word in around), key=len, default="")
    minus_hit = max((word for word in minus_words if word in around), key=len, default="")
    plus = bool(plus_hit)
    minus = bool(minus_hit)
    if plus and minus:
        if len(plus_hit) == len(minus_hit):
            plus = minus = False
        elif len(plus_hit) > len(minus_hit):
            minus = False
        else:
            plus = False
    if bare and not (plus or minus):
        return None
    target = _absolute_range_target(around)
    if target is not None:
        return SettingIntent(spec.key, "set", target, 1.0, norm)

    # 「大一点 / 小一些」里的「一」不是数字，不能当成调 1%。
    number_text = around.replace("一点", "").replace("一些", "").replace("点儿", "").replace("点", "")
    number = _extract_number(number_text)
    decimal = bool(re.search(r"\d+\.\d+", around))
    if (not any(word in around for word in _RANGE_HINTS)
            and number is None
            and not (spec.allow_bare_range and (plus or minus))):
        return None
    if plus:
        amount = _as_fraction(number, decimal) if number is not None else spec.step
        return SettingIntent(spec.key, "increase", amount, 0.98, norm)
    if minus:
        amount = _as_fraction(number, decimal) if number is not None else spec.step
        return SettingIntent(spec.key, "decrease", amount, 0.98, norm)
    if number is not None:
        return SettingIntent(spec.key, "set", _as_fraction(number, decimal), 1.0, norm)
    return None


def _match_one(spec: SettingSpec, norm: str) -> SettingIntent | None:
    if spec.kind == "toggle":
        on_phrases, off_phrases = _toggle_phrases(spec)
        on = _best_phrase(norm, on_phrases, spec.threshold)
        off = _best_phrase(norm, off_phrases, spec.threshold)
        if on and (not off or on[0] >= off[0]):
            return SettingIntent(spec.key, "on", True, on[0], norm)
        if off:
            return SettingIntent(spec.key, "off", False, off[0], norm)
        return _match_toggle_flexible(spec, norm)
    if spec.kind == "choice":
        flexible = _match_choice_flexible(spec, norm)
        if flexible is not None:
            return flexible
        best = None
        for value, phrases in _choice_phrases(spec).items():
            hit = _best_phrase(norm, phrases, spec.threshold)
            if hit and (best is None or hit[0] > best[0]):
                best = (hit[0], value)
        if best:
            return SettingIntent(spec.key, "set", best[1], best[0], norm)
        return None
    if spec.kind == "range":
        return _match_range(spec, norm)
    if spec.kind == "action":
        hit = _best_phrase(norm, _action_phrases(spec), spec.threshold)
        if hit:
            return SettingIntent(spec.key, "run", None, hit[0], norm)
        return _match_action_flexible(spec, norm)
    return None


def match_setting_command(text, wake_words=(), specs: Iterable[SettingSpec] | None = None) -> SettingIntent | None:
    """把一句话匹配成通用设置意图；没命中返回 None。"""
    raw = command_registry.normalize(text, wake_words)
    norm = _strip_prefixes(raw)
    if not norm or len(norm) < 2 or _is_question(norm, raw):
        return None
    best: SettingIntent | None = None
    best_priority = -1
    for spec in specs if specs is not None else voice_settings():
        if not spec.voice:
            continue
        hit = _match_one(spec, norm)
        if hit is None:
            continue
        if (best is None or hit.score > best.score + 1e-9
                or (abs(hit.score - best.score) <= 1e-9 and spec.priority > best_priority)):
            best = hit
            best_priority = spec.priority
    return best


def _truncated_phrases(spec: SettingSpec) -> tuple[str, ...]:
    if spec.kind == "toggle":
        on, off = _toggle_phrases(spec)
        return on + off
    if spec.kind == "choice":
        return tuple(x for phrases in _choice_phrases(spec).values() for x in phrases)
    if spec.kind == "action":
        return _action_phrases(spec)
    return ()


def uncertain_setting_command(text, wake_words=(), specs: Iterable[SettingSpec] | None = None) -> SettingIntent | None:
    """像某条设置命令但被截断：调用方应回「没听清」，不要送去搜索。"""
    raw = command_registry.normalize(text, wake_words)
    norm = _strip_prefixes(raw)
    if not norm or len(norm) < 4 or _is_question(norm, raw):
        return None
    for spec in specs if specs is not None else voice_settings():
        if not spec.voice:
            continue
        phrases = _truncated_phrases(spec)
        if norm in phrases:
            continue
        if any(p.startswith(norm) and 0 < len(p) - len(norm) <= 3 for p in phrases):
            return SettingIntent(spec.key, "uncertain", None, 0.0, norm)
    return None


def _get_path(cfg: dict, path: tuple[str, ...]):
    current: Any = cfg
    for key in path[:-1]:
        if not isinstance(current, dict):
            return None
        current = current.setdefault(key, {})
    return current.get(path[-1]) if isinstance(current, dict) and path else None


def _set_path(cfg: dict, path: tuple[str, ...], value) -> None:
    current: Any = cfg
    for key in path[:-1]:
        if not isinstance(current, dict):
            return
        current = current.setdefault(key, {})
    if isinstance(current, dict) and path:
        current[path[-1]] = value


def generic_value(cfg: dict, spec: SettingSpec, intent: SettingIntent):
    """普通项的统一落地（只改 cfg；写盘 / UI 同步由 main.py 负责）。"""
    if spec.kind == "toggle":
        if intent.action == "toggle":
            # 学习到的开关类口令（§3.4.4）：方向永远按当前状态取反，不存方向值。
            value = not bool(_get_path(cfg, spec.config_path))
        else:
            value = bool(intent.value)
    elif spec.kind == "choice":
        value = str(intent.value)
    elif spec.kind == "range":
        current = float(_get_path(cfg, spec.config_path) or 0.0) if spec.config_path else 0.0
        if intent.action == "increase":
            value = current + float(intent.value or 0.0)
        elif intent.action == "decrease":
            value = current - float(intent.value or 0.0)
        else:
            value = float(intent.value or 0.0)
        if spec.min_value is not None:
            value = max(float(spec.min_value), value)
        if spec.max_value is not None:
            value = min(float(spec.max_value), value)
        value = round(value, 4)
    else:
        return None
    if spec.config_path:
        _set_path(cfg, spec.config_path, value)
    return value


def feedback_text(spec: SettingSpec, value) -> str:
    # ★v0.13.4：input_mode 指令只切**当前**输入模式（不写 cfg、不改设置页「默认输入模式」），
    #   回执说「已切换到…」而不是「已把默认输入模式设为…」。
    if spec.key == "input_mode":
        return "已切换到文字输入" if str(value) == "text" else "已切换到语音输入"
    if spec.kind == "toggle":
        return ("已开启" if bool(value) else "已关闭") + spec.title
    if spec.kind == "choice":
        label = str(value)
        for option, labels in spec.options:
            if option == value and labels:
                label = labels[0]
                break
        return f"已把{spec.title}设为{label}"
    if spec.kind == "range":
        try:
            number = round(float(value) * 100)
        except (TypeError, ValueError):
            number = 0
        return f"{spec.title}已调整到 {number}%"
    if spec.kind == "action":
        return f"已执行{spec.title}"
    return f"已更新{spec.title}"
