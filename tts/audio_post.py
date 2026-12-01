"""Narration WAV finishing (pure Python, 16-bit PCM): level, peaks, fades, safe edges.

Problems measured on real AivisSpeech output (tts/audio_metrics.py):

* peaks hit 0.0 dBFS with clipped samples in every scene → harsh "pops" under BGM ducking;
* per-scene speech loudness drifts, which the BGM ducker then exaggerates;
* sentence segments are butt-joined with digital silence → tiny clicks at the joins.

``finish_pcm`` applies, in order: short fade-in/out at every segment join, a gain that brings the
speech RMS to ``target_rms_dbfs``, then a soft-knee limiter so no sample exceeds
``peak_ceiling_dbfs``. Trimming never cuts into voice: only silence beyond ``keep_tail_ms`` /
``keep_lead_ms`` is removed, so word endings (語尾) keep their natural decay.
"""

from __future__ import annotations

import math
import struct
from typing import Any

DEFAULT_FINISH = {
    "enabled": True,
    "target_rms_dbfs": -16.5,
    "peak_ceiling_dbfs": -1.5,
    "max_gain_db": 9.0,
    "fade_ms": 8.0,
    "keep_lead_ms": 60.0,
    "keep_tail_ms": 220.0,
}


def _to_samples(pcm: bytes) -> list[int]:
    return list(struct.unpack(f"<{len(pcm) // 2}h", pcm[: len(pcm) // 2 * 2]))


def _to_pcm(samples: list[float]) -> bytes:
    return struct.pack(f"<{len(samples)}h", *(max(-32768, min(32767, int(round(s)))) for s in samples))


def fade_edges(samples: list[float], sr: int, fade_ms: float) -> list[float]:
    n = min(len(samples) // 2, int(sr * fade_ms / 1000.0))
    for i in range(n):
        g = (i + 1) / (n + 1)
        samples[i] *= g
        samples[-1 - i] *= g
    return samples


def speech_rms(samples: list[float], sr: int, gate_db_below_peak: float = 38.0) -> float:
    win = max(1, int(sr * 0.02))
    peak = max((abs(s) for s in samples), default=0.0)
    if peak <= 0:
        return 0.0
    gate = peak * 10 ** (-gate_db_below_peak / 20.0)
    acc, cnt = 0.0, 0
    for i in range(0, len(samples) - win + 1, win):
        e = sum(s * s for s in samples[i:i + win]) / win
        if math.sqrt(e) > gate:
            acc += e
            cnt += 1
    return math.sqrt(acc / cnt) if cnt else 0.0


def soft_limit(samples: list[float], ceiling: float) -> list[float]:
    """Soft-knee limiter: linear below 70 % of the ceiling, tanh-compressed above it."""
    knee = ceiling * 0.7
    span = ceiling - knee
    out = []
    for s in samples:
        a = abs(s)
        if a <= knee:
            out.append(s)
        else:
            y = knee + span * math.tanh((a - knee) / span)
            out.append(math.copysign(y, s))
    return out


def trim_silence(samples: list[float], sr: int, keep_lead_ms: float, keep_tail_ms: float, gate_db_below_peak: float = 45.0) -> list[float]:
    """Remove only the silence beyond the kept margins (never cuts into the voice)."""
    peak = max((abs(s) for s in samples), default=0.0)
    if peak <= 0:
        return samples
    gate = peak * 10 ** (-gate_db_below_peak / 20.0)
    first = next((i for i, s in enumerate(samples) if abs(s) > gate), 0)
    last = next((len(samples) - 1 - i for i, s in enumerate(reversed(samples)) if abs(s) > gate), len(samples) - 1)
    start = max(0, first - int(sr * keep_lead_ms / 1000.0))
    end = min(len(samples), last + 1 + int(sr * keep_tail_ms / 1000.0))
    return samples[start:end]


def finish_segments(segments_pcm: list[bytes], sr: int, settings: dict[str, Any] | None = None) -> tuple[list[bytes], dict[str, Any]]:
    """Finish sentence segments with ONE shared gain (keeps the natural level contour of the scene)."""
    st = {**DEFAULT_FINISH, **(settings or {})}
    segs = [[float(x) for x in _to_samples(p)] for p in segments_pcm]
    if not st.get("enabled", True) or not segs:
        return segments_pcm, {"applied": False}
    segs = [trim_silence(s, sr, st["keep_lead_ms"], st["keep_tail_ms"]) for s in segs]
    segs = [fade_edges(s, sr, st["fade_ms"]) for s in segs]
    allsamp = [x for s in segs for x in s]
    rms = speech_rms(allsamp, sr)
    gain_db = 0.0
    if rms > 0:
        gain_db = st["target_rms_dbfs"] - 20 * math.log10(rms / 32768.0)
        gain_db = max(-24.0, min(float(st["max_gain_db"]), gain_db))
    g = 10 ** (gain_db / 20.0)
    ceiling = 32768.0 * 10 ** (st["peak_ceiling_dbfs"] / 20.0)
    out = [_to_pcm(soft_limit([x * g for x in s], ceiling)) for s in segs]
    return out, {"applied": True, "gain_db": round(gain_db, 2), "input_rms_dbfs": round(20 * math.log10(max(rms, 1e-9) / 32768.0), 2)}


__all__ = ["DEFAULT_FINISH", "fade_edges", "finish_segments", "soft_limit", "speech_rms", "trim_silence"]
