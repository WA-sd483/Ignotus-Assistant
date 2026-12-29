"""多文件事务：压缩快照（保留最近 5 份）+ 提交标记 + 失败回滚。

2026-12-19 按《记忆整理与学习方案》§5.4 / §5.6 V10 落地。纯标准库。

- :func:`write_snapshot` 把角色目录下的受管文件（``memory.md`` / ``forgotten.md`` /
  ``knowledge.md`` / ``links.json`` / ``learning.json`` / ``state.json``）打进
  ``snapshots/snap-<时间戳>.zip``，只留最近 :data:`SNAPSHOT_KEEP` 份。
- :func:`restore_snapshot` 把快照解回角色目录（快照里没有的受管文件会被删掉 ⇒ 恢复后
  与提交前**逐字节一致**）。
- :func:`commit_files` 是整理 / 练习落盘的唯一入口：先快照 → 写 ``learning.json``
  带 ``tx`` 标记 → 写其它文件 → 最后写 ``learning.json``（``tx=null``）；任一步抛异常就
  回滚到刚写的快照并返回 ``False``。
- :func:`recover_pending` 在每次整理开始时调用：上次异常退出留下 ``tx`` ⇒ 先回滚。
"""
from __future__ import annotations

import datetime as _dt
import json
import zipfile

from ..config_io import atomic_write_json, atomic_write_text
from ..logging_setup import get_logger
from . import model, store

LOG = get_logger("memory.snapshot")

TRACKED = ("memory.md", "forgotten.md", "knowledge.md", "links.json", "learning.json", "state.json")
SNAPSHOT_KEEP = 5
MANIFEST = "manifest.json"
LEARNING_NAME = "learning.json"


def _iso(now=None) -> str:
    return model.as_datetime(now).isoformat(timespec="seconds")


def _stamp(now=None) -> str:
    return model.as_datetime(now).strftime("%Y%m%d-%H%M%S-%f")


def list_snapshots(role_key: str) -> list[str]:
    """已有的快照文件名（按名字升序 = 从旧到新）。"""
    sdir = store.snapshots_dir(role_key)
    try:
        if not sdir.is_dir():
            return []
        return sorted(p.name for p in sdir.iterdir() if p.is_file() and p.suffix == ".zip")
    except OSError:
        return []


def write_snapshot(role_key: str, now=None) -> str:
    """写一份快照，返回文件名（失败返回空串，不抛）。只留最近 5 份。"""
    try:
        rdir = store.role_dir(role_key)
        sdir = store.snapshots_dir(role_key)
        sdir.mkdir(parents=True, exist_ok=True)
        base = f"snap-{_stamp(now)}"
        name = f"{base}.zip"
        n = 1
        while (sdir / name).exists():
            n += 1
            name = f"{base}-{n}.zip"
        present: list[str] = []
        with zipfile.ZipFile(sdir / name, "w", zipfile.ZIP_DEFLATED) as zf:
            for fname in TRACKED:
                p = rdir / fname
                if p.is_file():
                    zf.write(p, fname)
                    present.append(fname)
            zf.writestr(MANIFEST, json.dumps({"files": present}, ensure_ascii=False))
        _prune(sdir)
        return name
    except OSError:
        LOG.warning("写快照失败（继续提交，但本次无法回滚）：role=%s", role_key, exc_info=True)
        return ""


def _prune(sdir) -> None:
    names = sorted(p.name for p in sdir.iterdir() if p.is_file() and p.suffix == ".zip")
    for old in names[:-SNAPSHOT_KEEP]:
        try:
            (sdir / old).unlink()
        except OSError:
            LOG.debug("清理旧快照失败：%s", old, exc_info=True)


def restore_snapshot(role_key: str, name: str | None = None) -> bool:
    """从指定快照（缺省 = 最新一份）恢复角色目录的受管文件。"""
    names = list_snapshots(role_key)
    if not names:
        return False
    target = str(name or names[-1])
    if target not in names:
        return False
    sdir = store.snapshots_dir(role_key)
    rdir = store.role_dir(role_key)
    try:
        with zipfile.ZipFile(sdir / target, "r") as zf:
            members = set(zf.namelist())
            present = set()
            if MANIFEST in members:
                try:
                    manifest = json.loads(zf.read(MANIFEST).decode("utf-8"))
                    present = set(manifest.get("files") or [])
                except (ValueError, UnicodeDecodeError):
                    present = {n for n in members if n in TRACKED}
            for fname in TRACKED:
                if fname in members:
                    rdir.mkdir(parents=True, exist_ok=True)
                    data = zf.read(fname)
                    text = data.decode("utf-8")
                    if fname.endswith(".json"):
                        atomic_write_json(rdir / fname, json.loads(text))
                    else:
                        atomic_write_text(rdir / fname, text)
                elif fname not in present:
                    p = rdir / fname
                    if p.exists():
                        p.unlink()
        return True
    except (OSError, ValueError, zipfile.BadZipFile):
        LOG.warning("从快照恢复失败：%s / %s", role_key, target, exc_info=True)
        return False


def _write_one(role_key: str, fname: str, value) -> None:
    """写一个受管文件（文本走 atomic_write_text，JSON 走 atomic_write_json）。"""
    if fname not in TRACKED:
        raise ValueError(f"不受管的文件名：{fname}")
    path = store.role_dir(role_key) / fname
    if fname.endswith(".json"):
        atomic_write_json(path, value)
    else:
        atomic_write_text(path, str(value))


def begin_tx(role_key: str, now=None) -> str:
    """事务开头：先写快照，返回快照文件名（失败返回空串）。"""
    return write_snapshot(role_key, now)


def commit_files(role_key: str, writes: dict, now=None) -> bool:
    """一次多文件原子提交。``writes``：文件名 → 文本（md）或对象（json）。

    必须在 ``store.locked(role_key)`` 内调用。失败时回滚到快照并返回 ``False``。
    """
    writes = dict(writes or {})
    if not writes:
        return True
    snap = begin_tx(role_key, now)
    learning = writes.get(LEARNING_NAME)
    try:
        if isinstance(learning, dict):
            pend = dict(learning)
            pend["tx"] = {"snapshot": snap, "at": _iso(now), "files": sorted(writes)}
            _write_one(role_key, LEARNING_NAME, pend)
        for fname in sorted(k for k in writes if k != LEARNING_NAME):
            _write_one(role_key, fname, writes[fname])
        if isinstance(learning, dict):
            _write_one(role_key, LEARNING_NAME, learning)
        return True
    except Exception:  # noqa: BLE001 - 任何写入失败都整批回滚
        LOG.warning("多文件提交失败，从快照回滚（role=%s, snap=%s）", role_key, snap, exc_info=True)
        if snap:
            rollback_tx(role_key, {"snapshot": snap})
        return False


def rollback_tx(role_key: str, tx: dict | None = None, now=None) -> bool:
    """回滚：优先用 ``tx["snapshot"]`` 指名的快照，否则用最新一份。"""
    name = ""
    if isinstance(tx, dict):
        name = str(tx.get("snapshot") or "")
    return restore_snapshot(role_key, name or None)


def recover_pending(role_key: str) -> bool:
    """加载时检查上一次是否留下未清的事务标记；有则从快照恢复并返回 True。"""
    path = store.learning_path(role_key)
    try:
        if not path.exists():
            return False
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    tx = data.get("tx")
    if not tx:
        return False
    LOG.warning("发现未完成的多文件事务（role=%s），从快照恢复", role_key)
    ok = rollback_tx(role_key, tx if isinstance(tx, dict) else None)
    if ok:
        # 恢复出来后 tx 仍是快照里那份 learning.json 的状态；把 tx 清掉免得反复回滚
        try:
            cur = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(cur, dict) and cur.get("tx"):
                cur["tx"] = None
                atomic_write_json(path, cur)
        except (OSError, ValueError):
            LOG.debug("清理 tx 标记失败", exc_info=True)
    return ok


__all__ = [
    "LEARNING_NAME", "MANIFEST", "SNAPSHOT_KEEP", "TRACKED", "begin_tx", "commit_files",
    "list_snapshots", "recover_pending", "restore_snapshot", "rollback_tx",
    "write_snapshot",
]
