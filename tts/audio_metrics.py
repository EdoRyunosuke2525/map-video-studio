"""Objective narration audio metrics (pure Python, 16-bit PCM WAV) for TTS tuning and QA.

Used by the voice stage QA log and by tests/manual A/B comparisons:

* ``speech_ratio`` / ``silence_ratio`` — share of 20 ms frames above / below the voice gate
* ``pauses`` — internal silences ≥ 120 ms (count, mean, max) → rhythm / breath design
* ``peak_dbfs`` / ``rms_dbfs`` / ``clipped_samples`` — level and clipping
* ``lead_silence_ms`` / ``tail_silence_ms`` and ``tail_cut`` — a file that ends while the voice is
  still loud (last 30 ms energy close to speech level) has a clipped word ending (語尾切れ)
* ``morae_per_sec`` — speaking rate when the mora count is known (Japanese documentary
  narration sits around 6.5–8 morae/s)
"""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path
from typing import Any

FRAME_MS = 20.0


def _read_mono(path: Path) -> tuple[list[int], int]:
    with wave.open(str(path), "rb") as wf:
        ch, sw, sr, n = wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes()
        raw = wf.readframes(n)
    if sw != 2:
        raise ValueError(f"{path}: only 16-bit PCM is supported (got {sw * 8}-bit)")
    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
    if ch > 1:
        samples = tuple(int(sum(samples[i:i + ch]) / ch) for i in range(0, len(samples), ch))
    return list(samples), sr


def _db(x: float) -> float:
    return 20.0 * math.log10(max(x, 1e-9) / 32768.0)


def analyze_wav(path: Path | str, morae: int | None = None, gate_db_below_peak: float = 38.0) -> dict[str, Any]:
    samples, sr = _read_mono(Path(path))
    if not samples:
        return {"duration_sec": 0.0}
    win = max(1, int(sr * FRAME_MS / 1000.0))
    rms = []
    for i in range(0, len(samples) - win + 1, win):
        chunk = samples[i:i + win]
        rms.append(math.sqrt(sum(s * s for s in chunk) / win))
    peak = max(abs(s) for s in samples)
    gate = peak * (10 ** (-gate_db_below_peak / 20.0))
    voiced = [r > gate for r in rms]
    duration = len(samples) / float(sr)
    first = next((i for i, v in enumerate(voiced) if v), len(voiced))
    last = max((i for i, v in enumerate(voiced) if v), default=-1)
    pauses: list[float] = []
    run = 0
    for v in voiced[first:last + 1]:
        if not v:
            run += 1
        else:
            if run * FRAME_MS >= 120:
                pauses.append(run * FRAME_MS)
            run = 0
    speech_rms = [r for r, v in zip(rms, voiced) if v]
    speech_level = math.sqrt(sum(r * r for r in speech_rms) / len(speech_rms)) if speech_rms else 0.0
    tail_n = max(1, int(30 / FRAME_MS))
    tail_level = max(rms[-tail_n:]) if rms else 0.0
    voiced_sec = sum(voiced) * FRAME_MS / 1000.0
    out: dict[str, Any] = {
        "duration_sec": round(duration, 3),
        "speech_ratio": round(sum(voiced) / max(1, len(voiced)), 3),
        "silence_ratio": round(1 - sum(voiced) / max(1, len(voiced)), 3),
        "lead_silence_ms": round(first * FRAME_MS),
        "tail_silence_ms": round((len(voiced) - 1 - last) * FRAME_MS) if last >= 0 else round(duration * 1000),
        "pause_count": len(pauses),
        "pause_mean_ms": round(sum(pauses) / len(pauses)) if pauses else 0,
        "pause_max_ms": round(max(pauses)) if pauses else 0,
        "peak_dbfs": round(_db(peak), 2),
        "rms_dbfs": round(_db(speech_level), 2),
        "clipped_samples": sum(1 for s in samples if abs(s) >= 32767),
        "tail_cut": bool(speech_level and tail_level > speech_level * 0.35),
    }
    if morae:
        out["morae_per_sec"] = round(morae / max(voiced_sec, 1e-6), 2)
    return out


__all__ = ["analyze_wav"]
