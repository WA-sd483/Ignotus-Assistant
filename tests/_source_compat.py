# -*- coding: utf-8 -*-
"""源码级冒烟断言的路径适配层（仅测试使用）。

方案要求拆分后保留旧契约、tests/ 不改断言。历史测试把 ``app/gui.py`` / ``app/pet.py``
直接当**单体源码**做 AST / 字符串自省；拆分后实现散落在 ``app/ui/`` 与 ``app/pet/`` 包中。
本模块把实现模块按原逻辑顺序聚合，并为 mixin 化的 ``MainWindow`` / ``PetWindow`` 合成一个
仅用于 AST 检查的等价类视图，让原有断言不改语义、不改数量、仍能准确抓到代码回归。
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "app" / "ui"
PET = ROOT / "app" / "pet"

_GUI_FILES = [
    "common.py",
    "widgets/buttons.py",
    "widgets/inputs.py",
    "dialogs/base.py",
    "dialogs/onboarding.py",
    "dialogs/danger.py",
    "widgets/navigation.py",
    "widgets/switches.py",
    "dialogs/api_form.py",
    "panels/api.py",
    "panels/preset.py",
    "widgets/permissions.py",
    "widgets/settings_rows.py",
    "panels/permissions.py",
    "panels/general.py",
    "chat/chat.py",
    "main_window_core.py",
    "main_window_nav.py",
    "main_window_actions.py",
    "main_window_state.py",
]

_PET_FILES = [
    "geometry.py",
    "bubble.py",
    "toast.py",
    "overlays.py",
    "menu.py",
    "window_core.py",
    "window_behavior.py",
    "window_view.py",
]


def _body(path: Path, cls_name: str) -> str:
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    lines = text.splitlines()
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls_name)
    parts = []
    for item in cls.body:
        if isinstance(item, ast.Pass):
            continue
        lo = min([item.lineno] + [d.lineno for d in getattr(item, "decorator_list", [])]) - 1
        parts.append("\n".join(lines[lo:item.end_lineno]))
    return "\n".join(parts)


def _synthetic_class(name: str, final_file: Path, final_cls: str,
                     mixin_files: list[tuple[Path, str]]) -> str:
    parts = [_body(final_file, final_cls)] if final_file.is_file() else []
    parts += [_body(p, c) for p, c in mixin_files]
    return f"\n\nclass {name}:\n" + "\n".join(parts) + "\n"


def _join_gui() -> str:
    parts = [(UI / rel).read_text(encoding="utf-8") for rel in _GUI_FILES]
    parts.append(_synthetic_class(
        "MainWindow", UI / "main_window.py", "MainWindow", [
            (UI / "main_window_core.py", "MainWindowCoreMixin"),
            (UI / "main_window_nav.py", "MainWindowNavMixin"),
            (UI / "main_window_actions.py", "MainWindowActionsMixin"),
            (UI / "main_window_state.py", "MainWindowStateMixin"),
        ],
    ))
    return "\n\n".join(parts)


def _join_pet() -> str:
    parts = [(PET / rel).read_text(encoding="utf-8") for rel in _PET_FILES]
    parts.insert(1, (ROOT / "app" / "ui" / "widgets" / "volume.py").read_text(encoding="utf-8"))
    parts.append(_synthetic_class(
        "PetWindow", PET / "window.py", "PetWindow", [
            (PET / "window_core.py", "PetWindowCoreMixin"),
            (PET / "window_behavior.py", "PetWindowBehaviorMixin"),
            (PET / "window_view.py", "PetWindowViewMixin"),
        ],
    ))
    return "\n\n".join(parts)


def source(rel) -> str:
    """返回逻辑上的 ``app/gui.py`` / ``app/pet.py`` 源码视图；其他路径按实际读取。"""
    p = Path(rel)
    name = p.name.lower()
    if name == "gui.py":
        return _join_gui()
    if name == "pet.py":
        return _join_pet()
    if not p.is_absolute():
        p = ROOT / p
    return p.read_text(encoding="utf-8")


def tree(rel) -> ast.AST:
    return ast.parse(source(rel))
