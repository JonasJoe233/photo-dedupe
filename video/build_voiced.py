#!/usr/bin/env python3
"""把 video/frames/{v,h}/s1..8.png + video/voice/s1..8.wav + 合成音乐 合成为带配音和配乐的演示视频。

依赖 ffmpeg；配音用 CapCut MCP 同一音色「亲切女声」（见 video/make_voice.mjs），配乐由 make_music.py 纯代码合成。

输出:
    assets/video-9x16.mp4   小红书竖版
    assets/video-16x9.mp4   推特横版
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FPS = 30
XFADE = 0.45
SCENE_PAD = 1.0        # 每场在配音之外多留的秒数（片头过渡 + 片尾留白）
LEAD_IN = 0.55         # 场景开始后多久开始说话（等淡入完成）
MIN_SCENE = 3.0

ASPECTS = {
    "v": {"size": (1080, 1920), "out": ROOT / "assets" / "video-9x16.mp4"},
    "h": {"size": (1920, 1080), "out": ROOT / "assets" / "video-16x9.mp4"},
}


def probe_duration(path: Path) -> float:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        text=True,
    ).strip()
    return float(out)


def scene_timeline(voice_durations: list[float]) -> list[dict]:
    plans = []
    t = 0.0
    for i, vd in enumerate(voice_durations):
        d = max(MIN_SCENE, vd + SCENE_PAD)
        plans.append({
            "idx": i + 1,
            "start": t,
            "dur": d,
            "voice_at": t + LEAD_IN,
            "voice_dur": vd,
        })
        t += d - XFADE
    total = t + XFADE
    return plans, total


def build_video(aspect: str, plans: list[dict], audio_path: Path) -> Path:
    cfg = ASPECTS[aspect]
    w, h = cfg["size"]
    frames_dir = ROOT / "video" / "frames" / aspect

    inputs = []
    parts = []
    for i, p in enumerate(plans):
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{p['dur']:.3f}", "-i", str(frames_dir / f"s{i + 1}.png")]
        parts.append(f"[{i}:v]scale={w}:{h}:flags=lanczos,fps={FPS},setsar=1[v{i}]")

    prev = "v0"
    for i in range(1, len(plans)):
        out = f"x{i}"
        offset = plans[i]["start"]
        parts.append(f"[{prev}][v{i}]xfade=transition=fade:duration={XFADE}:offset={offset:.3f}[{out}]")
        prev = out

    audio_idx = len(plans)
    inputs += ["-i", str(audio_path)]
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        *inputs,
        "-filter_complex", ";".join(parts),
        "-map", f"[{prev}]", "-map", f"{audio_idx}:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
        "-movflags", "+faststart", "-shortest",
        str(cfg["out"]),
    ]
    print(f"合成 {aspect} -> {cfg['out']} ...", flush=True)
    subprocess.run(cmd, check=True)
    return cfg["out"]


def build_audio(plans: list[dict], total: float, out_path: Path) -> Path:
    voices = sorted((ROOT / "video" / "voice").glob("s*.wav"), key=lambda p: int(p.stem[1:]))
    assert len(voices) == len(plans), (len(voices), len(plans))

    music_wav = out_path.parent / "_music.wav"
    subprocess.run([sys.executable, str(ROOT / "video" / "make_music.py"), f"{total:.3f}", str(music_wav)], check=True)

    inputs = []
    for v in voices:
        inputs += ["-i", str(v)]
    music_idx = len(voices)
    inputs += ["-i", str(music_wav)]

    parts = []
    for i, p in enumerate(plans):
        delay_ms = int(round(p["voice_at"] * 1000))
        parts.append(f"[{i}:a]aresample=44100,adelay={delay_ms}|{delay_ms}[vo{i}]")
    voice_labels = "".join(f"[vo{i}]" for i in range(len(plans)))
    parts.append(f"{voice_labels}amix=inputs={len(plans)}:normalize=0:duration=longest,apad=whole_dur={total:.3f}[vox]")
    parts.append(f"[{music_idx}:a]aresample=44100,volume=0.30[mus]")
    parts.append(f"[vox][mus]amix=inputs=2:normalize=0:duration=longest,alimiter=limit=0.95,atrim=0:{total:.3f}[aout]")

    cmd = [
        "ffmpeg", "-y", "-loglevel", "error",
        *inputs,
        "-filter_complex", ";".join(parts),
        "-map", "[aout]",
        "-c:a", "pcm_s16le", str(out_path),
    ]
    subprocess.run(cmd, check=True)
    music_wav.unlink(missing_ok=True)
    return out_path


def main() -> None:
    voice_dir = ROOT / "video" / "voice"
    voices = sorted(voice_dir.glob("s*.wav"), key=lambda p: int(p.stem[1:]))
    if len(voices) != 8:
        raise SystemExit(f"需要 8 条配音，当前 {len(voices)} 条：{voice_dir}")
    vds = [probe_duration(v) for v in voices]
    plans, total = scene_timeline(vds)
    print(f"总时长 {total:.2f}s")
    for p in plans:
        print(f"  scene {p['idx']}: 场景 {p['start']:.2f}s 起，时长 {p['dur']:.2f}s，配音 {p['voice_at']:.2f}s 起 {p['voice_dur']:.2f}s")

    audio = build_audio(plans, total, ROOT / "video" / "voice" / "_mix.wav")
    which = sys.argv[1:] or ["v", "h"]
    for a in which:
        build_video(a, plans, audio)
    audio.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
