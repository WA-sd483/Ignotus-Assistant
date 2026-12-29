"""记忆落盘（方案 §4.2 / §4.3 / §7.8）：Markdown、按角色隔离、原子写、单文件串行。

存储位置：``%LOCALAPPDATA%\\IgnotusAssistant\\memory\\<role_key>\\``
- ``memory.md``    当前记忆（一行一条，用户可以直接编辑）
- ``forgotten.md`` 已遗忘的记忆（文件保留，管理页可手动恢复）
- ``state.json``   熔断 / 出界计数（``guard`` 用）

测试通过环境变量 ``IGNOTUS_MEMORY_DIR`` 把根指到临时目录（与 ``IGNOTUS_LOG_DIR`` 同款）；
读写时**必须**带 ``role_key``，角色之间不共享任何文件。

条目格式::

    - 老师最近在做一个问答游戏 <!-- i=a3f9 k=project c=2026-12-16 t=2026-12-20 n=3 s=5.2 g=老师在写问答游戏 -->

没有元数据的旧条目照样解析（日期视为当天）；多余空格、缺字段都容忍；
被改坏的注释 / 非法字段 → **跳过该条并记日志**，不让整个文件失效。
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from ..config_io import atomic_write_json, atomic_write_text
from ..logging_setup import get_logger
from . import model
from .scan import clean_gist, clean_memory_text, scan_memory_text

LOG = get_logger("memory.store")

MEMORY_FILE = "memory.md"
FORGOTTEN_FILE = "forgotten.md"
STATE_FILE = "state.json"
# ---- 2026-12-19 记忆整理与学习（方案 §4.1）：知识层 / 关系图 / 学习状态 / 快照 ----
KNOWLEDGE_FILE = "knowledge.md"
LINKS_FILE = "links.json"
LEARNING_FILE = "learning.json"
SNAPSHOTS_DIR = "snapshots"

_KIND_SAFE_RE = re.compile(r"[^A-Za-z0-9_\-]")
_LINE_RE = re.compile(r"^\s*-\s+(?P<body>.*)$")
_META_RE = re.compile(r"^(?P<text>.*?)\s*<!--(?P<meta>.*?)-->\s*$")
_META_TOKEN_RE = re.compile(r"([a-z]+)=([^\s]*)")

# 单角色一把可重入锁：读改写（load → 改 → save）必须整段串行，否则两个线程
# 同时「先读再写」会互相盖掉对方的新条目（方案 §2.2 ④「单文件串行」）。
_ROLE_LOCKS: dict[str, threading.RLock] = {}
_ROLE_LOCKS_GUARD = threading.Lock()
_WARNED_UNWRITABLE: set[str] = set()
# 用户在「记忆管理 → 修改默认位置」里设置的根目录（`general.memory_dir`）。
# 空/None = 默认 `%LOCALAPPDATA%\IgnotusAssistant\memory`。`IGNOTUS_MEMORY_DIR`
# 永远优先于它（测试 / 探针隔离不能被用户配置绕开）。
_CONFIGURED_ROOT: Path | None = None


def _lock_for(role_key: str) -> threading.RLock:
    key = str(role_key or "default")
    with _ROLE_LOCKS_GUARD:
        lock = _ROLE_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _ROLE_LOCKS[key] = lock
        return lock


@contextmanager
def locked(role_key: str):
    """单角色串行锁（可重入）：跨 load→save 的读改写放在这个 with 里。"""
    lock = _lock_for(role_key)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()


# ---- 路径 ----

def memory_root() -> Path:
    """记忆根目录。``IGNOTUS_MEMORY_DIR`` 优先（测试隔离），否则用户数据目录。"""
    override = os.environ.get("IGNOTUS_MEMORY_DIR")
    if override:
        return Path(override)
    if _CONFIGURED_ROOT is not None:
        return Path(_CONFIGURED_ROOT)
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return Path(base) / "IgnotusAssistant" / "memory"


def set_configured_root(path) -> None:
    """设置用户的自定义记忆根目录；空串 / None = 回到默认根目录。

    由 `main.py` 在加载配置后调用（`general.memory_dir`）以及「记忆管理 → 修改默认位置」
    落地后调用。`IGNOTUS_MEMORY_DIR` 仍优先（测试隔离）。
    """
    global _CONFIGURED_ROOT
    raw = str(path or "").strip()
    _CONFIGURED_ROOT = Path(raw).expanduser().resolve(strict=False) if raw else None


def configure_from_config(cfg) -> None:
    """按 `cfg["general"]["memory_dir"]` 设置根目录（缺字段 = 默认位置）。"""
    general = cfg.get("general") if isinstance(cfg, dict) else None
    raw = general.get("memory_dir", "") if isinstance(general, dict) else ""
    set_configured_root(raw)


def copy_memory_files(target_root) -> int:
    """把当前根目录下已有的文件**复制**到新的根目录，返回复制的文件数。

    保留角色子目录结构（`<role_key>/memory.md`、`forgotten.md`、`state.json` …），
    只复制、不删除、不改动源文件（用户口径「复制粘贴到目标文件夹位置下」）。
    复制前先把文件清单列完，因此即使目标位于源目录内也不会递归。
    """
    src = memory_root()
    dst = Path(target_root).expanduser().resolve(strict=False)
    if src.resolve(strict=False) == dst:
        return 0
    files: list[tuple[Path, Path]] = []
    if src.is_dir():
        for item in sorted(src.iterdir()):
            if item.is_dir():
                for f in sorted(item.rglob("*")):
                    if f.is_file():
                        files.append((f, dst / item.name / f.relative_to(item)))
            elif item.is_file():
                files.append((item, dst / item.name))
    dst.mkdir(parents=True, exist_ok=True)
    for s, d in files:
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(s, d)
    return len(files)


def _safe_role(role_key) -> str:
    raw = str(role_key or "").strip()
    safe = _KIND_SAFE_RE.sub("_", raw)
    return safe or "default"


def role_dir(role_key: str) -> Path:
    """某个角色的记忆目录（数据不进仓库）。"""
    return memory_root() / _safe_role(role_key)


def memory_path(role_key: str) -> Path:
    return role_dir(role_key) / MEMORY_FILE


def forgotten_path(role_key: str) -> Path:
    return role_dir(role_key) / FORGOTTEN_FILE


def state_path(role_key: str) -> Path:
    return role_dir(role_key) / STATE_FILE


def knowledge_path(role_key: str) -> Path:
    return role_dir(role_key) / KNOWLEDGE_FILE


def links_path(role_key: str) -> Path:
    return role_dir(role_key) / LINKS_FILE


def learning_path(role_key: str) -> Path:
    return role_dir(role_key) / LEARNING_FILE


def snapshots_dir(role_key: str) -> Path:
    return role_dir(role_key) / SNAPSHOTS_DIR


def ensure_ready(role_key: str) -> bool:
    """确保该角色的记忆目录可建（不可写时返回 False，**不抛异常**）。

    2026-12-17：Windows 上进程可能因完整性级别 / ACL 限制写不了用户数据目录
    （实测 `.venv` 被标成 Low Mandatory Level 时 mkdir 抛 PermissionError）。
    记忆是锦上添花的功能，**绝不许因为它让主对话 / 睡觉指令报错**：
    建目录失败只在日志里留一条简短警告（每个角色只警告一次），由调用方跳过记忆步骤。
    """
    key = str(role_key or "default")
    try:
        role_dir(role_key).mkdir(parents=True, exist_ok=True)
        return True
    except OSError as exc:
        if key not in _WARNED_UNWRITABLE:
            _WARNED_UNWRITABLE.add(key)
            LOG.warning("记忆目录不可写（跳过记忆功能，不影响对话）：%s（%s）",
                        role_dir(role_key), exc)
        return False


# ---- 条目 ----

def new_id(text: str = "") -> str:
    """确定性的短 id（同一文本 + 随机盐）：旧条目没写 ``i`` 时也能稳定指代。"""
    salt = f"{text}|{_dt.date.today().isoformat()}".encode("utf-8", "replace")
    return "h" + hashlib.sha1(salt).hexdigest()[:7]


def _fmt_s(value: float) -> str:
    """稳定性写成短小数字（``5`` / ``5.2`` / ``5.1234``），读回来是同一个 float。"""
    s = f"{float(value):.4f}".rstrip("0").rstrip(".")
    return s or "0"


@dataclass
class MemoryEntry:
    """一条记忆。``i/k/c/t/n/s/g`` 与方案 §4.3 的元数据字段一一对应。"""

    text: str
    kind: str = "fact"
    id: str = ""
    created: str = ""
    last: str = ""
    n: int = 0
    s: float = model.INITIAL_STABILITY
    gist: str = ""
    extra: dict = field(default_factory=dict, repr=False, compare=False)
    # 2026-12-19（整理方案 §6.6）：合并产出的新条目记下被它合并掉的旧 id（不写进行格式，
    # 只用于 learning.json 的 merged_into 映射对账，保证知识卡证据链不断）。
    merged_from: list = field(default_factory=list, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.text = clean_memory_text(self.text)
        if self.kind not in model.KINDS:
            self.kind = "fact"
        today = _dt.date.today().isoformat()
        if not self.created:
            self.created = today
        if not self.last:
            self.last = self.created
        if not self.id:
            self.id = new_id(self.text)
        self.n = max(0, int(self.n or 0))
        try:
            self.s = float(self.s)
        except (TypeError, ValueError):
            self.s = model.INITIAL_STABILITY
        if self.s <= 0:
            self.s = model.INITIAL_STABILITY
        self.gist = clean_gist(self.gist) if self.gist else ""

    def to_line(self) -> str:
        text = clean_memory_text(self.text)
        gist = clean_gist(self.gist)
        # 防御：手工改出来的 id 也不能带空白 / 等号，否则会把注释写坏
        safe_id = re.sub(r"[\s=]+", "_", str(self.id or "")) or new_id(text)
        meta = (f"i={safe_id} k={self.kind} c={self.created} t={self.last} "
                f"n={int(self.n)} s={_fmt_s(self.s)} g={gist}")
        return f"- {text} <!-- {meta} -->"


def parse_line(line: str, *, today: str | None = None) -> MemoryEntry | None:
    """解析一行；不是条目 / 注释写坏 / 字段非法 ⇒ ``None``（调用方记日志）。"""
    today = today or _dt.date.today().isoformat()
    if not (line or "").strip() or line.lstrip().startswith("#"):
        return None
    m = _LINE_RE.match(line)
    if not m:
        return None
    body = m.group("body").strip()
    if not body:
        return None
    meta_text = ""
    if "<!--" in body or "-->" in body:
        mm = _META_RE.match(body)
        if not mm:
            LOG.warning("记忆条目注释不完整，已跳过：%r", line[:80])
            return None
        text = mm.group("text").strip()
        meta_text = mm.group("meta")
    else:
        text = body
    text = clean_memory_text(text)
    if not text:
        return None
    vals: dict[str, str] = {}
    if meta_text:
        for k, v in _META_TOKEN_RE.findall(meta_text):
            vals[k] = v
    kind = vals.get("k", "fact")
    if kind not in model.KINDS:
        LOG.warning("记忆条目类别非法（%r），已跳过：%r", kind, line[:80])
        return None
    created = vals.get("c") or today
    last = vals.get("t") or created
    try:
        _dt.date.fromisoformat(created[:10])
        _dt.date.fromisoformat(last[:10])
    except ValueError:
        LOG.warning("记忆条目日期非法，已跳过：%r", line[:80])
        return None
    try:
        n = int(vals.get("n", "0") or "0")
        s = float(vals.get("s", str(model.INITIAL_STABILITY)) or model.INITIAL_STABILITY)
    except ValueError:
        LOG.warning("记忆条目数值非法，已跳过：%r", line[:80])
        return None
    if n < 0 or s <= 0:
        LOG.warning("记忆条目数值越界，已跳过：%r", line[:80])
        return None
    gist = clean_gist(vals.get("g", ""))
    eid = vals.get("i", "").strip()
    if not eid:
        eid = new_id(text)
    return MemoryEntry(text=text, kind=kind, id=eid, created=created[:10],
                       last=last[:10], n=n, s=s, gist=gist)


def parse_entries(text: str, *, today: str | None = None) -> list[MemoryEntry]:
    """解析整份 Markdown；坏行跳过并记日志（不让整个文件失效）。"""
    out: list[MemoryEntry] = []
    seen: set[str] = set()
    today = today or _dt.date.today().isoformat()
    for lineno, line in enumerate(str(text or "").splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            entry = parse_line(line, today=today)
        except Exception:  # noqa: BLE001 - 手工编辑出的任何怪形状都不许炸掉整份记忆
            LOG.warning("记忆第 %d 行解析异常，已跳过", lineno, exc_info=True)
            continue
        if entry is None:
            if not _LINE_RE.match(line):
                LOG.warning("记忆第 %d 行不是条目格式，已跳过：%r", lineno, line[:60])
            continue
        if entry.id in seen:
            entry.id = f"{entry.id}-{len(seen)}"
        seen.add(entry.id)
        out.append(entry)
    return out


def render_entries(entries) -> str:
    """条目列表 → 文件全文（空列表给空串，不写空文件内容的多余换行）。"""
    lines = [e.to_line() for e in entries if clean_memory_text(getattr(e, "text", ""))]
    return ("\n".join(lines) + "\n") if lines else ""


def load_entries(role_key: str, *, kind: str = "memory",
                 today: str | None = None) -> list[MemoryEntry]:
    """读某角色的当前记忆（``kind="forgotten"`` 读 forgotten.md）。"""
    path = memory_path(role_key) if kind == "memory" else forgotten_path(role_key)
    try:
        if not path.exists():
            return []
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        LOG.warning("读取记忆文件失败：%s（按空处理）", path, exc_info=True)
        return []
    return parse_entries(text, today=today)


def save_entries(role_key: str, entries, *, kind: str = "memory") -> None:
    """原子写整份记忆（同目录临时文件 + fsync + os.replace，复用 config_io）。"""
    path = memory_path(role_key) if kind == "memory" else forgotten_path(role_key)
    atomic_write_text(path, render_entries(entries))


def append_entries(role_key: str, new_entries) -> int:
    """在单角色锁内追加新条目（按 id / 文本去重），返回真正新增的条数。"""
    new_entries = list(new_entries or ())
    if not new_entries:
        return 0
    with locked(role_key):
        entries = load_entries(role_key)
        have_ids = {e.id for e in entries}
        have_text = {_norm_text(e.text) for e in entries}
        added = 0
        for e in new_entries:
            norm = _norm_text(e.text)
            if e.id in have_ids or norm in have_text:
                continue
            entries.append(e)
            have_ids.add(e.id)
            have_text.add(norm)
            added += 1
        if added:
            save_entries(role_key, entries)
        return added


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", "", clean_memory_text(text))


# ---- 出界 / 熔断状态 ----

DEFAULT_STATE = {
    "disabled": False,          # True = 记忆注入被熔断关闭
    "reason": "",
    "since": "",
    "oob_with_memory": 0,
    "oob_without_memory": 0,
}


def load_state(role_key: str) -> dict:
    """读某角色的熔断状态；缺失 / 损坏都回默认（不影响启动）。"""
    state = dict(DEFAULT_STATE)
    path = state_path(role_key)
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                state.update({k: data[k] for k in DEFAULT_STATE if k in data})
    except (OSError, ValueError):
        LOG.warning("读取记忆状态失败：%s（按默认处理）", path, exc_info=True)
    state["disabled"] = bool(state.get("disabled"))
    for key in ("oob_with_memory", "oob_without_memory"):
        try:
            state[key] = max(0, int(state.get(key) or 0))
        except (TypeError, ValueError):
            state[key] = 0
    return state


def save_state(role_key: str, state: dict) -> None:
    data = dict(DEFAULT_STATE)
    if isinstance(state, dict):
        data.update({k: state[k] for k in DEFAULT_STATE if k in state})
    atomic_write_json(state_path(role_key), data)


# ---- 归档 / 恢复 / 管理页操作 ----

def archive_forgotten(role_key: str, now=None) -> int:
    """把满足遗忘条件的条目从 memory.md 移入 forgotten.md（文件保留）。"""
    today = model.today_str(now)
    with locked(role_key):
        entries = load_entries(role_key, today=today)
        forgotten = load_entries(role_key, kind="forgotten", today=today)
        keep, moved = [], []
        for e in entries:
            if model.memory_state(e, now) == model.FORGOTTEN:
                moved.append(e)
            else:
                keep.append(e)
        if not moved:
            return 0
        have = {e.id for e in forgotten}
        for e in moved:
            if e.id not in have:
                forgotten.append(e)
                have.add(e.id)
        save_entries(role_key, keep)
        save_entries(role_key, forgotten, kind="forgotten")
        return len(moved)


def restore_entry(role_key: str, entry_id: str, now=None) -> bool:
    """把遗忘条目手动恢复到当前记忆：稳定性回到初始值、提取时间重置为今天。"""
    today = model.today_str(now)
    with locked(role_key):
        entries = load_entries(role_key, today=today)
        forgotten = load_entries(role_key, kind="forgotten", today=today)
        found = None
        rest = []
        for e in forgotten:
            if found is None and e.id == entry_id:
                found = e
            else:
                rest.append(e)
        if found is None:
            return False
        found.s = model.INITIAL_STABILITY
        found.last = today
        found.n = 0
        if all(e.id != found.id for e in entries):
            entries.append(found)
        save_entries(role_key, entries)
        save_entries(role_key, rest, kind="forgotten")
        return True


def delete_entry(role_key: str, entry_id: str, *, kind: str = "memory",
                 now=None) -> bool:
    """删除一条（当前记忆或已遗忘记忆）。"""
    today = model.today_str(now)
    with locked(role_key):
        entries = load_entries(role_key, kind=kind, today=today)
        kept = [e for e in entries if e.id != entry_id]
        if len(kept) == len(entries):
            return False
        save_entries(role_key, kept, kind=kind)
        return True


def edit_entry(role_key: str, entry_id: str, *, text: str | None = None,
               gist: str | None = None, kind: str | None = None,
               source: str = "memory", now=None) -> tuple[bool, str]:
    """管理页编辑：清洗 + 安检后才写回。返回 ``(是否成功, 提示文案)``。"""
    today = model.today_str(now)
    with locked(role_key):
        entries = load_entries(role_key, kind=source, today=today)
        target = next((e for e in entries if e.id == entry_id), None)
        if target is None:
            return False, "没有找到这条记忆"
        new_text = target.text if text is None else clean_memory_text(text)
        if not new_text:
            return False, "记忆内容不能为空"
        new_gist = target.gist if gist is None else clean_gist(gist)
        if gist is not None and gist.strip() and not new_gist:
            return False, "简略说法不能只包含被清理掉的标记"
        if kind is not None and kind not in model.KINDS:
            return False, "类别不合法"
        verdict = scan_memory_text(new_text)
        if not verdict.ok:
            return False, "内容没有通过安全检查：" + "、".join(verdict.reasons)
        verdict_g = scan_memory_text(new_gist)
        if not verdict_g.ok:
            return False, "简略说法没有通过安全检查：" + "、".join(verdict_g.reasons)
        target.text = new_text
        target.gist = new_gist
        if kind is not None:
            target.kind = kind
        save_entries(role_key, entries, kind=source)
        return True, "已保存"


def total_chars(entries) -> int:
    """条目正文总字符数（巩固时判断是否超预算的口径）。"""
    return sum(len(clean_memory_text(getattr(e, "text", ""))) for e in entries)


# ---- 知识层 / 学习状态（2026-12-19，整理与学习方案 §5.2 / §5.4）----

DEFAULT_LEARNING = {
    "version": 1,
    "generation": 0,
    "enabled_snapshot": True,
    "last_organize": "",
    "last_full_step": "",
    "cursor": "",
    "dirty_ids": [],
    "superseded": {},
    "merged_into": {},
    "cards": {},
    "stats": {
        "cycles": 0, "cards_created": 0, "cards_updated": 0, "conflicts": 0,
        "recall_ok": 0, "recall_fail": 0, "llm_calls_today": 0, "day": "",
        "hyp_today": 0, "last_summary": {"new": 0, "updated": 0, "conflicts": 0},
    },
    "backoff": {},
    "fails": {},
    "tx": None,
}


def _norm_learning(data) -> dict:
    """把读回来的 learning.json 规整成完整结构（缺字段补默认，类型脏了回默认）。"""
    out = json.loads(json.dumps(DEFAULT_LEARNING))  # 深拷贝默认值
    if not isinstance(data, dict):
        return out
    out["version"] = 1
    try:
        out["generation"] = max(0, int(data.get("generation") or 0))
    except (TypeError, ValueError):
        out["generation"] = 0
    for key in ("last_organize", "last_full_step", "cursor"):
        out[key] = str(data.get(key) or "")
    for key in ("superseded", "merged_into"):
        v = data.get(key)
        out[key] = {str(a): str(b) for a, b in v.items() if a and b} if isinstance(v, dict) else {}
    dirty = data.get("dirty_ids")
    if isinstance(dirty, list):
        seen: list[str] = []
        for x in dirty:
            s = str(x)
            if s and s not in seen:
                seen.append(s)
        out["dirty_ids"] = seen[-300:]
    cards = data.get("cards")
    if isinstance(cards, dict):
        clean_cards: dict[str, dict] = {}
        for cid, st in cards.items():
            if not isinstance(st, dict):
                continue
            clean_cards[str(cid)] = {
                "cue": str(st.get("cue") or ""),
                "keys": [str(k) for k in (st.get("keys") or []) if str(k)],
                "any_of": [[str(a) for a in g] for g in (st.get("any_of") or []) if isinstance(g, list)],
                "due": str(st.get("due") or ""),
                "iv": float(st.get("iv") or 1.0),
                "ok": max(0, int(st.get("ok") or 0)),
                "bad": max(0, int(st.get("bad") or 0)),
                "ok_streak": max(0, int(st.get("ok_streak") or 0)),
                "fail_streak": max(0, int(st.get("fail_streak") or 0)),
                "last": str(st.get("last") or ""),
                "last_used": str(st.get("last_used") or ""),
                "confirmed": max(0, int(st.get("confirmed") or 0)),
                "needs_review": bool(st.get("needs_review")),
            }
        out["cards"] = clean_cards
    stats = data.get("stats")
    if isinstance(stats, dict):
        for key in out["stats"]:
            if key == "day":
                out["stats"]["day"] = str(stats.get("day") or "")
            elif key == "last_summary":
                ls = stats.get("last_summary")
                if isinstance(ls, dict):
                    out["stats"]["last_summary"] = {
                        k: max(0, int(ls.get(k) or 0)) for k in ("new", "updated", "conflicts")
                    }
            else:
                try:
                    out["stats"][key] = max(0, int(stats.get(key) or 0))
                except (TypeError, ValueError):
                    pass
    if isinstance(data.get("backoff"), dict):
        out["backoff"] = {str(k): str(v) for k, v in data["backoff"].items() if k and v}
    if isinstance(data.get("fails"), dict):
        out["fails"] = {str(k): max(0, int(v or 0)) for k, v in data["fails"].items() if k}
    out["tx"] = data.get("tx") if isinstance(data.get("tx"), dict) else None
    return out


def load_learning(role_key: str) -> dict:
    """读某角色的学习状态；缺失 / 损坏回默认（不影响启动）。"""
    path = learning_path(role_key)
    try:
        if not path.exists():
            return _norm_learning(None)
        return _norm_learning(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        LOG.warning("读取学习状态失败：%s（按默认处理）", path, exc_info=True)
        return _norm_learning(None)


def save_learning(role_key: str, data: dict) -> None:
    atomic_write_json(learning_path(role_key), _norm_learning(data))


def load_cards(role_key: str, *, today: str | None = None) -> list:
    """读某角色的知识卡（knowledge.md）；文件缺失 / 损坏回空列表。"""
    from . import knowledge
    path = knowledge_path(role_key)
    try:
        if not path.exists():
            return []
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        LOG.warning("读取知识卡文件失败：%s（按空处理）", path, exc_info=True)
        return []
    return knowledge.parse_cards(text, today=today)


def save_cards(role_key: str, cards) -> None:
    from . import knowledge
    atomic_write_text(knowledge_path(role_key), knowledge.render_cards(cards))


def resolve_id(role_key: str, node_id: str, learning: dict | None = None) -> str:
    """沿 ``superseded`` / ``merged_into`` 找到某个 id 当前对应的节点（找不到原样返回）。"""
    if learning is None:
        learning = load_learning(role_key)
    mapping: dict[str, str] = {}
    mapping.update(learning.get("merged_into") or {})
    mapping.update(learning.get("superseded") or {})
    from .graph import resolve_chain
    return resolve_chain(mapping, node_id)


__all__ = [
    "DEFAULT_LEARNING", "DEFAULT_STATE", "FORGOTTEN_FILE", "KNOWLEDGE_FILE",
    "LEARNING_FILE", "LINKS_FILE", "MEMORY_FILE", "MemoryEntry", "SNAPSHOTS_DIR",
    "STATE_FILE", "append_entries", "archive_forgotten", "delete_entry", "edit_entry",
    "configure_from_config", "copy_memory_files", "set_configured_root",
    "forgotten_path", "knowledge_path", "learning_path", "links_path",
    "load_cards", "load_entries", "load_learning", "load_state", "locked",
    "memory_path", "memory_root", "new_id", "parse_entries", "parse_line",
    "render_entries", "resolve_id", "restore_entry", "role_dir", "save_cards",
    "save_entries", "save_learning", "save_state", "snapshots_dir", "state_path",
    "total_chars",
]
