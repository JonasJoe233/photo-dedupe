#!/usr/bin/env python3
"""把 video/frames/{v,h}/s1..8.png 合成为带淡入淡出的演示视频。

依赖 ffmpeg。输出:
    assets/video-9x16.mp4   小红书竖版
    assets/video-16x9.mp4   推特横版
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCENES = 8
SCENE_SEC = 3.0
XFADE = 0.45
FPS = 30

ASPECTS = {
    "v": {"size": (1080, 1920), "out": ROOT / "assets" / "video-9x16.mp4"},
    "h": {"size": (1920, 1080), "out": ROOT / "assets" / "video-16x9.mp4"},
}


def build(aspect: str) -> None:
    cfg = ASPECTS[aspect]
    w, h = cfg["size"]
    frames = ROOT / "video" / "frames" / aspect

    inputs = []
    for i in range(1, SCENES + 1):
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{SCENE_SEC}", "-i", str(frames / f"s{i}.png")]

    parts = []
    for i in range(SCENES):
        parts.append(f"[{i}:v]scale={w}:{h}:flags=lanczos,fps={FPS},setsar=1[v{i}]")

    prev = "v0"
    offset = SCENE_SEC - XFADE
    for i in range(1, SCENES):
        out = f"x{i}"
        parts.append(f"[{prev}][v{i}]xfade=transition=fade:duration={XFADE}:offset={offset:.2f}[{out}]")
        prev = out
        offset += SCENE_SEC - XFADE

    filter_complex = ";".join(parts)
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", f"[{prev}]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(cfg["out"]),
    ]
    print(f"合成 {aspect} -> {cfg['out']} ...", flush=True)
    subprocess.run(cmd, check=True)


if __name__ == "__main__":
    which = sys.argv[1:] or ["v", "h"]
    for a in which:
        build(a)
    for a in which:
        out = ASPECTS[a]["out"]
        print(f"  {out.name}: {out.stat().st_size / 1e6:.2f} MB")
