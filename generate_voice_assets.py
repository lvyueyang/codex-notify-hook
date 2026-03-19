#!/usr/bin/env python3
"""生成 Codex 通知用的可爱女声音频素材。

优先用 edge-tts 生成 mp3，再转成 wav，供 notify.py 直接播放。
这是开发辅助脚本，不会在 notify 执行时自动调用。

依赖：
  pip install edge-tts miniaudio
  或者安装 ffmpeg（优先使用）
"""

from __future__ import annotations

import asyncio
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

VOICE = "zh-CN-XiaoyiNeural"
RATE = "-10%"
PITCH = "+14Hz"

EVENTS = {
    "complete": "完成啦~",
    "confirm": "需要你确认一下哦~",
    "warning": "有个提醒，记得看一下哦~",
    "error": "出错了，快来看看我呀~",
    "stopped": "已经停下来了哦~",
}

OUTPUT_DIR = Path(__file__).resolve().parent / "sounds"
TARGET_SAMPLE_RATE = 22050
TARGET_CHANNELS = 1
TARGET_SAMPLE_WIDTH = 2


def has_ffmpeg() -> bool:
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True)
        return True
    except (FileNotFoundError, subprocess.CalledProcessError):
        return False


async def generate_mp3(text: str, output_path: Path) -> None:
    import edge_tts

    communicate = edge_tts.Communicate(text, VOICE, rate=RATE, pitch=PITCH)
    await communicate.save(str(output_path))


def convert_to_wav_ffmpeg(mp3_path: Path, wav_path: Path) -> None:
    result = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(mp3_path),
            "-ar",
            str(TARGET_SAMPLE_RATE),
            "-ac",
            str(TARGET_CHANNELS),
            "-sample_fmt",
            "s16",
            str(wav_path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg 转换失败: {result.stderr[:200]}")


def convert_to_wav_miniaudio(mp3_path: Path, wav_path: Path) -> None:
    import miniaudio

    decoded = miniaudio.mp3_read_file_s16(str(mp3_path))
    src_rate = decoded.sample_rate
    src_channels = decoded.nchannels
    raw_bytes = decoded.samples.tobytes()
    num_samples = len(raw_bytes) // 2
    sample_data = list(struct.unpack(f"<{num_samples}h", raw_bytes))

    if src_channels > 1:
        sample_data = sample_data[::src_channels]

    if src_rate != TARGET_SAMPLE_RATE:
        ratio = TARGET_SAMPLE_RATE / src_rate
        new_len = int(len(sample_data) * ratio)
        resampled = []
        for index in range(new_len):
            src_pos = index / ratio
            left = int(src_pos)
            frac = src_pos - left
            if left + 1 < len(sample_data):
                value = sample_data[left] * (1 - frac) + sample_data[left + 1] * frac
            else:
                value = sample_data[min(left, len(sample_data) - 1)]
            resampled.append(int(max(-32768, min(32767, value))))
        sample_data = resampled

    pcm_bytes = struct.pack(f"<{len(sample_data)}h", *sample_data)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(TARGET_CHANNELS)
        wf.setsampwidth(TARGET_SAMPLE_WIDTH)
        wf.setframerate(TARGET_SAMPLE_RATE)
        wf.writeframes(pcm_bytes)


async def main() -> int:
    try:
        import edge_tts  # noqa: F401
    except ImportError:
        print("错误：请先安装 edge-tts：pip install edge-tts")
        return 1

    if has_ffmpeg():
        convert_fn = convert_to_wav_ffmpeg
        print("转换方式：ffmpeg")
    else:
        try:
            import miniaudio  # noqa: F401
        except ImportError:
            print("错误：请安装 ffmpeg，或执行 pip install miniaudio")
            return 1
        convert_fn = convert_to_wav_miniaudio
        print("转换方式：miniaudio")

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    print(f"语音：{VOICE}")
    print(f"输出目录：{OUTPUT_DIR}")

    with tempfile.TemporaryDirectory() as tmpdir:
        for event, text in EVENTS.items():
            mp3_path = Path(tmpdir) / f"{event}.mp3"
            wav_path = OUTPUT_DIR / f"{event}.wav"
            print(f"生成 {wav_path.name} <- {text}")
            await generate_mp3(text, mp3_path)
            convert_fn(mp3_path, wav_path)

    print("完成。")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
