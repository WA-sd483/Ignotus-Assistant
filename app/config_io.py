"""小型 JSON 文件的原子写、滚动备份与损坏恢复。

这个模块只依赖标准库，刻意不 import 项目内其它模块：

- `config.py` 用它给 `config.json` 做上一版备份与损坏恢复；
- `stats.py` 用它把用量文件改成原子写；
- `diagnostics.py` 用它导出不含 API Key 的诊断文本。

真正的配置结构校验仍留在 `config.py`。这里只回答三个问题：
文件是不是一个 JSON 对象、能不能安全替换、坏了还能不能从备份救回来。
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path

BACKUP_SUFFIX = ".bak"
MAX_JSON_BYTES = 8 * 1024 * 1024

_WRITE_LOCK = threading.RLock()


def backup_path(path) -> Path:
    """`config.json` → `config.json.bak`（保留完整文件名，便于用户识别）。"""
    p = Path(path)
    return p.with_name(p.name + BACKUP_SUFFIX)


def corrupt_path(path, *, stamp: str | None = None) -> Path:
    """给损坏文件一个不会覆盖旧证据的隔离名。"""
    p = Path(path)
    suffix = stamp or time.strftime("%Y%m%d-%H%M%S")
    return p.with_name(f"{p.name}.corrupt-{suffix}")


def read_json_object(path, *, max_bytes: int = MAX_JSON_BYTES) -> dict:
    """读一个 JSON 对象；缺失、超限、坏 JSON、顶层不是对象都抛异常。"""
    p = Path(path)
    size = p.stat().st_size
    if max_bytes and size > max_bytes:
        raise ValueError(f"JSON 文件过大（{size} bytes > {max_bytes}）")
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("JSON 顶层不是对象")
    return data


def load_json_object_with_recovery(path) -> tuple[dict | None, str, str]:
    """读取主文件，失败时回退到 `.bak`。

    返回 `(data, source, error)`：
    - `source == "primary"`：主文件正常；
    - `source == "backup"`：主文件损坏，已读取备份；
    - `source == "missing"`：主文件不存在，且没有备份；
    - `source == "none"`：主文件损坏，备份也没有或同样损坏。
    """
    p = Path(path)
    primary_error = ""
    if p.exists():
        try:
            return read_json_object(p), "primary", ""
        except Exception as exc:  # noqa: BLE001 - 损坏文件的异常类型很多
            primary_error = f"{type(exc).__name__}: {exc}"
    else:
        primary_error = "文件不存在"

    bp = backup_path(p)
    if bp.exists():
        try:
            return read_json_object(bp), "backup", primary_error
        except Exception as exc:  # noqa: BLE001
            backup_error = f"{type(exc).__name__}: {exc}"
            return None, "none", f"{primary_error}；备份也损坏：{backup_error}"
    return None, ("missing" if not p.exists() else "none"), primary_error


def quarantine_corrupt(path) -> Path | None:
    """把损坏的主文件复制一份到 `.corrupt-时间戳`，保留排查证据。

    只复制、不移动：用户可能还想手工修复原文件；真正覆盖发生在下一次保存。
    已经存在同名隔离文件时自动加序号，绝不覆盖上一份证据。
    """
    p = Path(path)
    if not p.exists():
        return None
    target = corrupt_path(p)
    index = 1
    while target.exists():
        target = p.with_name(f"{p.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}-{index}")
        index += 1
    target.write_bytes(p.read_bytes())
    return target


def promote_to_backup(path, *, max_bytes: int = MAX_JSON_BYTES) -> bool:
    """把当前**有效** JSON 原子地提升为 `.bak`。

    当前文件损坏时什么都不做：否则一次坏保存会顺手把本来还能救命的旧备份也弄坏。
    返回是否真的更新了备份。
    """
    path = Path(path)
    if not path.exists():
        return False
    try:
        read_json_object(path, max_bytes=max_bytes)
    except Exception:  # noqa: BLE001
        return False

    bp = backup_path(path)
    bp.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{bp.name}.", suffix=".tmp", dir=str(bp.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(path.read_bytes())
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, bp)
        return True
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def atomic_write_bytes(path, payload: bytes, *, backup: bool = False) -> None:
    """同目录临时文件 + fsync + os.replace；失败时原文件保持不变。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _WRITE_LOCK:
        if backup:
            promote_to_backup(p)
        fd, tmp = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=str(p.parent))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, p)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise


def atomic_write_text(path, text: str, *, backup: bool = False) -> None:
    """文本版 `atomic_write_bytes`（固定 UTF-8）。"""
    atomic_write_bytes(path, str(text).encode("utf-8"), backup=backup)


def atomic_write_json(path, data: dict, *, backup: bool = False,
                      ensure_ascii: bool = False, indent: int = 2) -> None:
    """字典 → 格式化 JSON → 原子写。"""
    text = json.dumps(data, ensure_ascii=ensure_ascii, indent=indent)
    atomic_write_text(path, text, backup=backup)


__all__ = [
    "BACKUP_SUFFIX",
    "MAX_JSON_BYTES",
    "atomic_write_bytes",
    "atomic_write_json",
    "atomic_write_text",
    "backup_path",
    "corrupt_path",
    "load_json_object_with_recovery",
    "promote_to_backup",
    "quarantine_corrupt",
    "read_json_object",
]
