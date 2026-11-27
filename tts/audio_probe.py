"""Measure exact duration of WAV/MP3 audio files."""

from __future__ import annotations

import subprocess
import wave
from pathlib import Path


def measure_audio_duration(audio_path: Path, ffprobe_executable: str | None = None) -> float:
    """Return actual playback duration in seconds for WAV, MP3, or other audio formats."""
    if not audio_path.exists():
        raise FileNotFoundError(f"Audio file does not exist: {audio_path}")

    suffix = audio_path.suffix.lower()
    if suffix == ".wav":
        with wave.open(str(audio_path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate > 0:
                return frames / float(rate)

    if ffprobe_executable:
        proc = subprocess.run(
            [
                ffprobe_executable,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                return float(proc.stdout.strip())
            except ValueError:
                pass

    if suffix == ".mp3":
        duration = _estimate_mp3_duration_cbr_or_vbr(audio_path)
        if duration > 0:
            return duration

    raise RuntimeError(
        f"Unable to measure duration of '{audio_path}'. Ensure ffprobe is available or output WAV."
    )


def _estimate_mp3_duration_cbr_or_vbr(path: Path) -> float:
    """Minimal pure-Python MP3 frame scanner fallback when ffprobe is unavailable."""
    data = path.read_bytes()
    pos = 0
    if data[:3] == b"ID3" and len(data) >= 10:
        size = (
            ((data[6] & 0x7F) << 21)
            | ((data[7] & 0x7F) << 14)
            | ((data[8] & 0x7F) << 7)
            | (data[9] & 0x7F)
        )
        pos = 10 + size

    bitrates_v1_l3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
    bitrates_v2_l3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
    sr_v1 = [44100, 48000, 32000, 0]
    sr_v2 = [22050, 24000, 16000, 0]
    sr_v25 = [11025, 12000, 8000, 0]

    total_sec = 0.0
    n = len(data)
    while pos + 4 <= n:
        if data[pos] != 0xFF or (data[pos + 1] & 0xE0) != 0xE0:
            pos += 1
            continue
        b1, b2 = data[pos + 1], data[pos + 2]
        version_id = (b1 >> 3) & 0x03
        layer_id = (b1 >> 1) & 0x03
        bitrate_idx = (b2 >> 4) & 0x0F
        sr_idx = (b2 >> 2) & 0x03
        padding = (b2 >> 1) & 0x01
        if version_id == 1 or layer_id != 1 or bitrate_idx in (0, 15) or sr_idx == 3:
            pos += 1
            continue
        if version_id == 3:
            bitrate = bitrates_v1_l3[bitrate_idx] * 1000
            sr = sr_v1[sr_idx]
            samples = 1152
            frame_len = (144 * bitrate) // sr + padding
        else:
            bitrate = bitrates_v2_l3[bitrate_idx] * 1000
            sr = sr_v2[sr_idx] if version_id == 2 else sr_v25[sr_idx]
            samples = 576
            frame_len = (72 * bitrate) // sr + padding
        if frame_len < 4 or pos + frame_len > n:
            break
        total_sec += samples / float(sr)
        pos += frame_len
    return total_sec
