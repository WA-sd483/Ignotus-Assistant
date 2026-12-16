# -*- coding: utf-8 -*-
"""重构护栏：按类 / 函数保存并比对 AST（不依赖文件位置）。

用法（项目根）::

    .venv/Scripts/python.exe tools/ast_snapshot.py save app/gui.py app/pet.py --baseline tools/_ast_baseline_pre_refactor.json
    .venv/Scripts/python.exe tools/ast_snapshot.py check app --baseline tools/_ast_baseline_pre_refactor.json --allow-new

- 默认基线：``tools/_ast_baseline.json``。
- 采集类体内的方法键为 ``类名.方法名``；顶层函数键为函数名。
- ``--by-method`` 仅按短方法名比对，并写出 ``<baseline>.ownership.json`` 归属表；
  用于 MainWindow / PetWindow 改由 mixin 承载、类名会变的批次。
- ``--allow-new`` 允许新增方法（例如 mixin 拆出的新 helper）；MISSING / CHANGED 始终失败。
- ``paths`` 可传目录或 glob，递归收集 ``*.py``。

来源：《IgnotusAssistant-项目体检与改进方案-2026-12-07》§3.3「网一」。本脚本只读源码，
不改任何业务文件。
"""
from __future__ import annotations

import argparse
import ast
import glob
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BASELINE = ROOT / "tools" / "_ast_baseline.json"


def _expand(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if not p.is_absolute():
            p = (Path.cwd() / p) if (Path.cwd() / p).exists() else (ROOT / p)
        if p.is_dir():
            out.extend(sorted(p.rglob("*.py")))
        elif p.exists():
            out.append(p)
        else:
            matches = [Path(x) for x in glob.glob(str(p), recursive=True)]
            if not matches:
                raise SystemExit(f"[ast_snapshot] 没有匹配的路径：{raw}")
            out.extend(sorted(x for x in matches if x.is_file()))
    # 去重（glob + 目录同时给出时）
    seen: set[str] = set()
    unique: list[Path] = []
    for p in out:
        key = str(p.resolve()).lower()
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def collect_by_class(paths: list[Path]) -> tuple[dict[str, str], dict[str, str]]:
    out: dict[str, str | list[str]] = {}
    owners: dict[str, str] = {}

    def put(key: str, value: str, owner: str) -> None:
        old = out.get(key)
        if old is None:
            out[key] = value
        elif isinstance(old, list):
            old.append(value)
        else:
            out[key] = [old, value]
        if key not in owners:
            owners[key] = owner

    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

        def walk(body, prefix: str):
            for n in body:
                if isinstance(n, ast.ClassDef):
                    # 类体内的方法 / 嵌套类都带上前缀；不为每个方法再重复采集一次
                    walk(n.body, prefix + n.name + ".")
                elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    key = f"{prefix}{n.name}"
                    put(key, ast.dump(n, include_attributes=False),
                        f"{path.as_posix()}::{prefix.rstrip('.') or '<module>'}")
        walk(tree.body, "")
    # 同名顶层定义（例如 gui.py 与 split_reply.py 都有 display_segments）保留成排序后的列表，
    # 避免后读文件悄悄覆盖前一个，也让搬文件改变遍历顺序时仍能比较多重集合。
    for key, value in list(out.items()):
        if isinstance(value, list):
            out[key] = sorted(value)
    return out, owners  # type: ignore[return-value]


def collect_by_method(paths: list[Path]) -> tuple[dict[str, str], dict[str, str]]:
    out: dict[str, str | list[str]] = {}
    owners: dict[str, str] = {}

    def put(name: str, value: str, owner: str) -> None:
        old = out.get(name)
        if old is None:
            out[name] = value
        elif isinstance(old, list):
            old.append(value)
        else:
            out[name] = [old, value]
        if name not in owners:
            owners[name] = owner

    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for n in tree.body:
            if isinstance(n, ast.ClassDef):
                for child in n.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        name = child.name
                        put(name, ast.dump(child, include_attributes=False),
                            f"{path.as_posix()}::{n.name}")
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = n.name
                put(name, ast.dump(n, include_attributes=False),
                    f"{path.as_posix()}::<module>")
    for key, value in list(out.items()):
        if isinstance(value, list):
            out[key] = sorted(value)
    return out, owners  # type: ignore[return-value]


def collect(paths: list[Path], *, by_method: bool):
    return collect_by_method(paths) if by_method else collect_by_class(paths)


def cmd_save(args) -> int:
    paths = _expand(args.paths)
    cur, owners = collect(paths, by_method=args.by_method)
    baseline = Path(args.baseline)
    baseline.parent.mkdir(parents=True, exist_ok=True)
    baseline.write_text(json.dumps(cur, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    own_path = baseline.with_suffix(baseline.suffix + ".ownership.json")
    own_path.write_text(json.dumps(owners, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print(f"[ast_snapshot] saved {len(cur)} definitions -> {baseline}")
    print(f"[ast_snapshot] ownership -> {own_path}")
    return 0


def cmd_check(args) -> int:
    paths = _expand(args.paths)
    cur, owners = collect(paths, by_method=args.by_method)
    baseline = Path(args.baseline)
    if not baseline.is_file():
        raise SystemExit(f"[ast_snapshot] 基线不存在：{baseline}（先 save）")
    base = json.loads(baseline.read_text(encoding="utf-8"))
    changed = missing = new = 0
    for key in sorted(set(base) | set(cur)):
        if key not in cur:
            missing += 1
            print("MISSING ", key)
        elif key not in base:
            new += 1
            print("NEW     ", key)
        elif base[key] != cur[key]:
            changed += 1
            print("CHANGED ", key)
    print(f"[ast_snapshot] base={len(base)} cur={len(cur)} changed={changed} missing={missing} new={new}")
    if args.ownership:
        own_path = baseline.with_suffix(baseline.suffix + ".ownership.json")
        own_path.write_text(json.dumps(owners, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        print(f"[ast_snapshot] ownership -> {own_path}")
    if changed or missing or (new and not args.allow_new):
        return 1
    print("AST_OK")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=["save", "check"])
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--baseline", default=str(DEFAULT_BASELINE))
    ap.add_argument("--by-method", action="store_true")
    ap.add_argument("--allow-new", action="store_true")
    ap.add_argument("--ownership", action="store_true", help="check 时重写 .ownership.json（方法归属表）")
    args = ap.parse_args(argv)
    return cmd_save(args) if args.mode == "save" else cmd_check(args)


if __name__ == "__main__":
    raise SystemExit(main())
