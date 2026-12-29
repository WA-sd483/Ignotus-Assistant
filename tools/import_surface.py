# -*- coding: utf-8 -*-
"""重构护栏：保存 / 校验 ``app.gui``、``app.pet`` 的导入面与核心类 ``dir()``。

用法::

    .venv/Scripts/python.exe tools/import_surface.py save
    .venv/Scripts/python.exe tools/import_surface.py check

基线：``tools/_import_surface_baseline.json``。保存时按类当时定义的模块筛选控件类；
校验时只按汇总后的类名反查，因此类从 gui.py / pet.py 搬到子模块后仍可逐名对上。
模块级集合是**非双下划线**的全部名字（含下划线私有名、导入名），拆分时门面必须逐个保留。
"""
from __future__ import annotations

import argparse
import inspect
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tools" / "_import_surface_baseline.json"
os.environ.setdefault("IGNOTUS_NO_AUDIO", "1")


def _import():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import app.gui as gui
    import app.pet as pet
    return {"app.gui": gui, "app.pet": pet}


def snapshot_save() -> dict:
    mods = _import()
    modules = {name: sorted(n for n in dir(mod) if not n.startswith("__")) for name, mod in mods.items()}
    classes: dict[str, list[str]] = {}
    for mod_name, mod in mods.items():
        for name, obj in vars(mod).items():
            # 2026-12-16：gui.py / pet.py 已拆成 app/ui/*、app/pet/* 包 —— 类的 __module__
            # 不再是门面名，而是具体实现模块。按「是否属于这两个包的实现模块」认领，
            # 否则重存基线会把 66 个控件类悄悄清空（classes=0），护栏成摆设。
            impl_module = getattr(obj, "__module__", "")
            owned = (impl_module == mod_name
                     or impl_module.startswith(("app.ui.", "app.pet.")))
            if inspect.isclass(obj) and owned and name not in classes:
                classes[name] = sorted(n for n in dir(obj) if not n.startswith("__"))
    return {"schema": 1, "modules": modules, "classes": classes}


def cmd_save(args) -> int:
    data = snapshot_save()
    BASELINE.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    print(f"[import_surface] saved modules={list(data['modules'])} classes={len(data['classes'])} -> {BASELINE}")
    return 0


def cmd_check(args) -> int:
    if not BASELINE.is_file():
        raise SystemExit(f"[import_surface] 基线不存在：{BASELINE}（先 save）")
    base = json.loads(BASELINE.read_text(encoding="utf-8"))
    mods = _import()
    bad = 0
    for mod_name, want in base["modules"].items():
        mod = mods[mod_name]
        have = set(n for n in dir(mod) if not n.startswith("__"))
        miss = sorted(set(want) - have)
        extra = sorted(have - set(want))
        if miss or extra:
            bad += len(miss) + len(extra)
            print(f"[{mod_name}] MISSING={miss}")
            print(f"[{mod_name}] EXTRA  ={extra}")
    for cls_name, want in base["classes"].items():
        # 从实现 / 门面任一导出位置找同名类
        obj = None
        for mod in mods.values():
            obj = getattr(mod, cls_name, None)
            if inspect.isclass(obj):
                break
        if obj is None:
            bad += 1
            print(f"CLASS MISSING {cls_name}")
            continue
        have = set(n for n in dir(obj) if not n.startswith("__"))
        miss = sorted(set(want) - have)
        extra = sorted(have - set(want))
        if miss or extra:
            bad += len(miss) + len(extra)
            print(f"[{cls_name}] MISSING={miss}")
            print(f"[{cls_name}] EXTRA  ={extra}")
    if bad:
        print(f"IMPORT_SURFACE_FAILED differences={bad}")
        return 1
    print(f"IMPORT_SURFACE_OK modules={len(base['modules'])} classes={len(base['classes'])}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=["save", "check"])
    args = ap.parse_args(argv)
    return cmd_save(args) if args.mode == "save" else cmd_check(args)


if __name__ == "__main__":
    raise SystemExit(main())
