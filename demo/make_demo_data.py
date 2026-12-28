#!/usr/bin/env python3
"""生成合成演示数据集：用于截图、视频和 README，不含任何真实文件。

纯标准库实现（PNG 编码 + zlib），视频用 ffmpeg 生成纯色短片；
没有 ffmpeg 时跳过视频，其余照常。

用法:
    python3 demo/make_demo_data.py --out demo/sample
"""
from __future__ import annotations

import argparse
import shutil
import struct
import subprocess
import zlib
from pathlib import Path


def _png(width: int, height: int, rows: list[bytes]) -> bytes:
    raw = b"".join(b"\x00" + r for r in rows)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def make_image(path: Path, c1: str, c2: str, *, w: int = 1200, h: int = 900, circle: bool = True) -> None:
    """对角渐变 + 一个半透明圆形，做出可区分的「照片」观感。"""
    a, b = _hex(c1), _hex(c2)
    cx, cy, r = w * 0.62, h * 0.42, min(w, h) * 0.22
    rows = []
    for y in range(h):
        row = bytearray()
        t = y / (h - 1)
        for x in range(w):
            u = (x / (w - 1) + t) / 2
            cr = int(a[0] + (b[0] - a[0]) * u)
            cg = int(a[1] + (b[1] - a[1]) * u)
            cb = int(a[2] + (b[2] - a[2]) * u)
            if circle:
                dx, dy = x - cx, y - cy
                if dx * dx + dy * dy < r * r:
                    cr = min(255, int(cr * 0.55 + 110))
                    cg = min(255, int(cg * 0.55 + 110))
                    cb = min(255, int(cb * 0.55 + 110))
            row += bytes((cr, cg, cb))
        rows.append(bytes(row))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_png(w, h, rows))


def make_video(path: Path, color: str, seconds: int = 2) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c=0x{color.lstrip('#')}:s=960x540:d={seconds}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path),
    ]
    try:
        subprocess.run(cmd, check=True)
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


BASES = [
    ("IMG_3301.jpg", "#2f6f8f", "#7fb8cf"),
    ("IMG_3302.jpg", "#8f3f5f", "#cf8fae"),
    ("IMG_3303.jpg", "#4a7a3f", "#9ac98f"),
    ("截图 2026-03-11 10.24.32.png", "#3a3a3a", "#6a6a6a"),
    ("截图 2026-03-11 10.25.08.png", "#3f3a5a", "#7a72a8"),
    ("海报-终稿.png", "#8a5a1f", "#d4a35c"),
    ("IMG_4501.jpg", "#1f5f5f", "#6fb8b8"),
    ("IMG_4502.jpg", "#5f1f2f", "#b86f82"),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="demo/sample")
    args = ap.parse_args()
    root = Path(args.out).resolve()
    if root.exists():
        shutil.rmtree(root)
    inbox = root / "inbox"
    archive = root / "archive"

    for name, c1, c2 in BASES:
        make_image(inbox / name, c1, c2)

    # 与归档重复
    make_image(archive / "2024" / "07 - 海边" / "IMG_3301.jpg", "#2f6f8f", "#7fb8cf")

    # 同名副本（不同目录）
    (inbox / "手机备份").mkdir(parents=True, exist_ok=True)
    shutil.copy2(inbox / "IMG_3301.jpg", inbox / "手机备份" / "IMG_3301.jpg")
    (inbox / "归档待整理").mkdir(parents=True, exist_ok=True)
    shutil.copy2(inbox / "截图 2026-03-11 10.24.32.png", inbox / "归档待整理" / "截图 2026-03-11 10.24.32.png")

    # 副本标记
    shutil.copy2(inbox / "海报-终稿.png", inbox / "海报-终稿 (1).png")
    shutil.copy2(inbox / "IMG_4501.jpg", inbox / "IMG_4501 2.jpg")
    shutil.copy2(inbox / "IMG_4502.jpg", inbox / "IMG_4502_副本.jpg")

    # 改名副本（文件名完全不同）
    shutil.copy2(inbox / "海报-终稿.png", inbox / "poster_final_v2.png")
    shutil.copy2(inbox / "IMG_3302.jpg", inbox / "birthday_export_01.jpg")

    # 同名但内容不同（应被排除，不进重复列表）
    (inbox / "子目录").mkdir(exist_ok=True)
    make_image(inbox / "子目录" / "IMG_4501.jpg", "#775555", "#b08a8a")

    # 视频（有 ffmpeg 才生成）
    made = make_video(inbox / "IMG_3301.MOV", "#2f6f8f")
    if made:
        shutil.copy2(inbox / "IMG_3301.MOV", inbox / "海边视频_导出版.MOV")

    n = sum(1 for p in root.rglob("*") if p.is_file())
    print(f"演示数据已生成: {root}（{n} 个文件，视频{'已' if made else '未'}生成）")
    print("扫描示例:")
    print(f"  python3 scripts/photo_dedupe.py scan --root {inbox} --data-dir demo_out")


if __name__ == "__main__":
    main()
