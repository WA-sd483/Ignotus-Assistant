# -*- coding: utf-8 -*-
"""逐文件、逐帧做截图像素比对（不比较 PNG/GIF 的元数据）。

用法::

    .venv/Scripts/python.exe tools/screenshot_compare.py
    .venv/Scripts/python.exe tools/screenshot_compare.py --baseline docs/screenshots_baseline --current docs/screenshots

基线存于私有 ``docs/screenshots_baseline/``（与 docs 一起被 gitignore，不随公开仓库发布），
当前输出默认为 ``docs/screenshots/``。脚本比较两边同名
文件；基线每个文件都必须存在于当前目录，尺寸或任一 RGBA 像素不同即失败。图像以外的 GIF 逐帧比。
它是《项目体检与改进方案》§3.3「网三」的离线验收器。
"""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent


def frames(path: Path):
    with Image.open(path) as im:
        n = getattr(im, "n_frames", 1)
        for i in range(n):
            im.seek(i)
            frame = im.convert("RGBA")
            yield i, frame.size, frame.tobytes()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--baseline", default=str(ROOT / "docs" / "screenshots_baseline"))
    ap.add_argument("--current", default=str(ROOT / "docs" / "screenshots"))
    args = ap.parse_args(argv)
    base = Path(args.baseline)
    cur = Path(args.current)
    bad = 0
    checked = 0
    files = sorted(p.name for p in base.iterdir() if p.is_file())
    for name in files:
        bpath, cpath = base / name, cur / name
        if not cpath.is_file():
            print("MISSING", name)
            bad += 1
            continue
        bf = list(frames(bpath))
        cf = list(frames(cpath))
        if len(bf) != len(cf):
            print(f"FRAMES  {name}: baseline={len(bf)} current={len(cf)}")
            bad += 1
            continue
        for (bi, bsize, bpix), (ci, csize, cpix) in zip(bf, cf):
            if bsize != csize or bpix != cpix:
                print(f"DIFF    {name} frame={bi}: baseline={bsize} current={csize}")
                bad += 1
                break
        else:
            checked += 1
    print(f"[screenshot_compare] files={len(files)} identical={checked} differences={bad}")
    if bad:
        return 1
    print("SCREENSHOTS_IDENTICAL")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
