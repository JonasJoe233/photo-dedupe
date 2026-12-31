#!/usr/bin/env python3
"""用本地 Qwen3-TTS（mlx-audio，音色 serena）生成 video/voice/s1..8.wav。

依赖：mlx-audio、mlx、numpy（见 12-22 配音试验的环境），以及本地模型目录。
用法:
    python video/make_voice.py <模型目录> [输出目录]

模型目录示例: ~/Downloads/2026-12-22_配音试验/models/qwen-custom
"""
from __future__ import annotations

import subprocess
import sys
import time
import wave
from pathlib import Path

import mlx.core as mx
import numpy as np
from mlx_audio.tts.utils import load_model

ROOT = Path(__file__).resolve().parent.parent
VOICE_DIR = ROOT / "video" / "voice"
VOICE = "serena"
STYLE = "用普通话，像在跟朋友分享自己刚做的一个小工具。语气轻松、自然、口语化，语速稍快，不要播音腔。"

# (文本, 语气提示, 随机种子) —— 与 video/voice/lines.txt 一一对应
JOBS = [
    ("下载文件夹里，一千张图，一半是重复的。", "开头随口说起，数字清楚。", 212),
    ("两千五百七十七个文件，扫出一百二十九组重复。", "数字要清楚，语速稳。", 213),
    ("两百一十一组，文件名一样，内容完全不一样。", "两句之间稍作停顿，第二句带点意外。", 214),
    ("八十三组，内容一样，名字毫无关系。", "同样两句之间稍作停顿，第二句带点意外。", 215),
    ("文件名找线索，哈希下结论。", "短句干脆，节奏清楚。", 216),
    ("一组一组看缩略图，点一下，移进废纸篓。", "像边操作边讲，轻快。", 302),
    ("每组只留一份，删除前再校验一次，还能一键撤销。", "三条并列，字字清楚，最后一条稍重。", 312),
    ("开源在 GitHub，photo dedupe。", "轻松收尾，英文读清楚。", 219),
]


def main() -> None:
    model_dir = sys.argv[1] if len(sys.argv) > 1 else str(Path.home() / "Downloads/2026-12-22_配音试验/models/qwen-custom")
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else VOICE_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    model = load_model(model_dir)
    print("speakers:", model.get_supported_speakers(), flush=True)
    for i, (text, note, seed) in enumerate(JOBS, start=1):
        t0 = time.time()
        mx.random.seed(seed)
        audio = next(model.generate(text=text, voice=VOICE, lang_code="chinese",
                                    instruct=STYLE + note, max_tokens=260,
                                    temperature=0.8, top_p=0.94))
        samples = np.array(audio.audio).reshape(-1)
        assert np.isfinite(samples).all() and np.max(np.abs(samples)) > 0.01
        raw = out_dir / f"_raw{i}.wav"
        with wave.open(str(raw), "wb") as f:
            f.setparams((1, 2, audio.sample_rate, 0, "NONE", "NONE"))
            f.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
        # 统一响度到 -16 LUFS，转 44.1k 单声道
        out = out_dir / f"s{i}.wav"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw),
                        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=44100",
                        "-ac", "1", "-c:a", "pcm_s16le", str(out)], check=True)
        raw.unlink(missing_ok=True)
        print(f"s{i}: {len(samples) / audio.sample_rate:.2f}s ({time.time() - t0:.1f}s) {text}", flush=True)


if __name__ == "__main__":
    main()
