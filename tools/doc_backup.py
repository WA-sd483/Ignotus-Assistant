# -*- coding: utf-8 -*-
"""把不随公开仓库发布的文档镜像到仓外（默认 OneDrive 私有目录）并校验。

需求来自《项目体检与改进方案》P0-1：``docs/``、``devlog/``、``design.md`` 与
``.workbuddy/memory/`` 是项目真值，但被公开仓库的 ``.gitignore`` 排除，必须另有备份。

设计约束：
- 绝不写进公开仓库的工作树（目标若在仓库内直接拒绝）；
- 镜像后逐个文件比大小 / SHA-256，并写 manifest，验收不靠 robocopy 返回码单一证据；
- 目标用 robocopy `/MIR` 同步单个顶层项，不碰目标根的其他文件；
- ``--git`` 时在备份目录初始化独立私有仓库并留历史，可与 OneDrive / 另一块盘叠加。

用法::

    .venv/Scripts/python.exe tools/doc_backup.py
    .venv/Scripts/python.exe tools/doc_backup.py --dest E:\\IgnotusDocsBackup --git

默认目标：``%OneDrive%\\IgnotusAssistant-private-docs``（OneDrive 未配置时必须显式 ``--dest``）。
OneDrive 是否真的完成云端同步取决于本机同步客户端；本脚本只验证本地镜像。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MEMORY = ROOT.parent / ".workbuddy" / "memory"
SOURCE_DIRS = [("docs", ROOT / "docs"), ("devlog", ROOT / "devlog")]
SOURCE_FILES = [("design.md", ROOT / "design.md")]
MEMORY_REL = Path(".workbuddy") / "memory"
MARKER = ".ignotus-doc-backup.json"
MANIFEST = "backup-manifest.json"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _run(cmd, **kwargs):
    return subprocess.run(
        cmd, text=True, encoding="utf-8", errors="replace",
        capture_output=True, **kwargs
    )


def mirror_tree(src: Path, dst: Path, *, is_file: bool = False) -> None:
    """robocopy 单项镜像；返回码 0..7 都是成功（8+ 才失败）。"""
    if not src.exists():
        raise SystemExit(f"[doc_backup] 源不存在：{src}")
    if is_file:
        dst.parent.mkdir(parents=True, exist_ok=True)
        # 单项文件不用 /MIR（那要求目录）；/IS 覆盖，/IT 包含相同项
        cmd = ["robocopy", str(src.parent), str(dst.parent), src.name, "/IS", "/IT", "/R:2", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"]
    else:
        dst.mkdir(parents=True, exist_ok=True)
        cmd = ["robocopy", str(src), str(dst), "/MIR", "/R:2", "/W:1", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"]
    p = _run(cmd)
    if p.returncode >= 8:
        raise SystemExit(f"[doc_backup] robocopy 失败（{p.returncode}）：{src} -> {dst}\n{p.stdout}\n{p.stderr}")


def expected_files() -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    for name, src in SOURCE_DIRS:
        if not src.is_dir():
            raise SystemExit(f"[doc_backup] 源目录不存在：{src}")
        out.extend((f"{name}/{p.relative_to(src).as_posix()}", p) for p in sorted(src.rglob("*")) if p.is_file())
    for name, src in SOURCE_FILES:
        if not src.is_file():
            raise SystemExit(f"[doc_backup] 源文件不存在：{src}")
        out.append((name, src))
    if not MEMORY.is_dir():
        raise SystemExit(f"[doc_backup] 长期记忆目录不存在：{MEMORY}")
    out.extend((f"{MEMORY_REL.as_posix()}/{p.relative_to(MEMORY).as_posix()}", p) for p in sorted(MEMORY.rglob("*")) if p.is_file())
    return out


def build_manifest(files: list[tuple[str, Path]]) -> dict:
    items = []
    for rel, p in files:
        st = p.stat()
        items.append({"path": rel, "size": st.st_size, "sha256": sha256(p), "mtime_ns": st.st_mtime_ns})
    return {
        "schema": 1,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "root_name": ROOT.name,
        "files": items,
    }


def verify_mirror(dest: Path, files: list[tuple[str, Path]]) -> tuple[list[str], set[str]]:
    bad: list[str] = []
    for rel, src in files:
        dst = dest / rel
        if not dst.is_file():
            bad.append(f"缺失 {rel}")
            continue
        if dst.stat().st_size != src.stat().st_size or sha256(dst) != sha256(src):
            bad.append(f"内容不一致 {rel}")
    expected = {rel for rel, _ in files}
    # 清单只核我们负责的四类源；目标根额外文件（marker / manifest / .git / README）不报错
    return bad, expected


def git_snapshot(dest: Path) -> str:
    git = ["git", "-C", str(dest)]
    if not (dest / ".git").exists():
        p = _run(git + ["init", "-q"])
        if p.returncode:
            return f"git init 失败：{p.stderr.strip()}"
    _run(git + ["add", "-A"])
    st = _run(git + ["status", "--porcelain"])
    if not st.stdout.strip():
        return "备份仓库无新变化"
    msg = "docs backup " + datetime.now().astimezone().isoformat(timespec="seconds")
    p = _run(git + ["commit", "--allow-empty-message", "-m", msg])
    if p.returncode:
        return "git commit 失败：" + (p.stderr or p.stdout).strip()
    h = _run(git + ["rev-parse", "--short", "HEAD"]).stdout.strip()
    return f"已提交备份快照 {h}"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=None,
                        help="仓外备份目录（默认 %%OneDrive%%/IgnotusAssistant-private-docs）")
    parser.add_argument("--git", action="store_true", help="在备份目录初始化 / 提交独立 git 历史")
    args = parser.parse_args(argv)

    dest = args.dest
    if dest is None:
        od = os.environ.get("OneDrive")
        if not od:
            print("[doc_backup] 未设置 OneDrive，必须用 --dest 指定仓外目录", file=sys.stderr)
            return 2
        dest = Path(od) / "IgnotusAssistant-private-docs"
    dest = dest.expanduser().resolve()
    if _inside(dest, ROOT.resolve()):
        print(f"[doc_backup] 拒绝写入公开仓库内：{dest}", file=sys.stderr)
        return 2
    dest.mkdir(parents=True, exist_ok=True)
    marker = {
        "schema": 1, "owner": "IgnotusAssistant/doc_backup.py",
        "source_root_name": ROOT.name,
        "warning": "私有文档备份；不要放进公开仓库，不要上传到公开仓库。",
    }
    (dest / MARKER).write_text(json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8")

    files = expected_files()
    for name, src in SOURCE_DIRS:
        mirror_tree(src, dest / name)
    for name, src in SOURCE_FILES:
        mirror_tree(src, dest / name, is_file=True)
    mirror_tree(MEMORY, dest / MEMORY_REL)
    # 复制完成后再取源清单（以最终磁盘内容为准）
    files = expected_files()
    manifest = build_manifest(files)
    (dest / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    bad, _ = verify_mirror(dest, files)
    if bad:
        print("[doc_backup] 镜像校验失败：\n  " + "\n  ".join(bad), file=sys.stderr)
        return 1
    print(f"[doc_backup] OK 文件 {len(files)} 个 / 共 {sum(len(p.read_bytes()) for _, p in files)} 字节")
    print(f"[doc_backup] 目标：{dest}")
    print(f"[doc_backup] manifest：{dest / MANIFEST}")
    if args.git:
        print("[doc_backup] " + git_snapshot(dest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
