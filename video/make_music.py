#!/usr/bin/env python3
"""生成原创背景音乐（纯标准库合成，无版权素材）。

输出 44.1kHz 16-bit 立体声 WAV。柔和的 pad 和弦循环，音量很低，垫在人声下面。
"""
from __future__ import annotations

import math
import struct
import sys
import wave

SR = 44100

# 和弦进行（Hz）：Cmaj7 → Am7 → Fmaj7 → G
CHORDS = [
    [130.81, 196.00, 261.63, 329.63, 493.88],
    [110.00, 164.81, 220.00, 261.63, 392.00],
    [87.31, 174.61, 220.00, 261.63, 329.63],
    [98.00, 146.83, 196.00, 246.94, 392.00],
]
CHORD_SEC = 4.0
CROSS = 0.6  # 和弦交叠秒数


def make_music(duration: float, out_path: str, gain: float = 0.22) -> None:
    n = int(duration * SR)
    left = [0.0] * n
    right = [0.0] * n
    total_cycle = CHORD_SEC * len(CHORDS)

    # 预计算每个和弦的包络与相位
    for ci, chord in enumerate(CHORDS):
        # 和弦从 ci*CHORD_SEC - CROSS 开始，到 ci*CHORD_SEC + CHORD_SEC + CROSS 结束
        start = ci * CHORD_SEC
        end = start + CHORD_SEC + CROSS
        s_idx = max(0, int((start - CROSS / 2) * SR))
        e_idx = min(n, int((end - CROSS / 2) * SR))
        if e_idx <= s_idx:
            continue
        seg = e_idx - s_idx

        # 每个和弦重复到整条时长
        cycle = 0
        while True:
            base = cycle * total_cycle
            s_a = max(0, int((base + start - CROSS / 2) * SR))
            e_a = min(n, int((base + end - CROSS / 2) * SR))
            if s_a >= n:
                break
            if e_a > s_a:
                seg_len = e_a - s_a
                fade_len = max(1, int(CROSS * SR))
                for k in range(seg_len):
                    t = k / SR
                    # 包络：两端渐入渐出
                    env = 1.0
                    if k < fade_len:
                        env = k / fade_len
                    if seg_len - k < fade_len:
                        env = min(env, (seg_len - k) / fade_len)
                    if env <= 0:
                        continue
                    val_l = 0.0
                    val_r = 0.0
                    for vi, f in enumerate(chord):
                        # 轻微失谐与相位错开
                        fl = f * (1.0 + 0.0015 * (vi - 2))
                        fr = f * (1.0 - 0.0015 * (vi - 2))
                        phase = 2 * math.pi * fl * (t + base)
                        val_l += math.sin(phase)
                        val_r += math.sin(2 * math.pi * fr * (t + base))
                    val_l /= len(chord)
                    val_r /= len(chord)
                    idx = s_a + k
                    left[idx] += val_l * env
                    right[idx] += val_r * env
            cycle += 1
            if base > duration:
                break

    # 总增益与首尾淡入淡出
    fade_in = int(1.2 * SR)
    fade_out = int(1.5 * SR)
    frames = bytearray()
    peak = 0.0
    for i in range(n):
        env = 1.0
        if i < fade_in:
            env = i / fade_in
        if n - i < fade_out:
            env = min(env, (n - i) / fade_out)
        l = left[i] * gain * env
        r = right[i] * gain * env
        peak = max(peak, abs(l), abs(r))
        frames += struct.pack("<hh", int(max(-1, min(1, l)) * 32767), int(max(-1, min(1, r)) * 32767))

    with wave.open(out_path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(bytes(frames))
    print(f"music: {out_path} ({duration:.2f}s, peak {peak:.3f})")


if __name__ == "__main__":
    dur = float(sys.argv[1]) if len(sys.argv) > 1 else 35.0
    out = sys.argv[2] if len(sys.argv) > 2 else "music.wav"
    make_music(dur, out)
