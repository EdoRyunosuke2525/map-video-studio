"""Post-render loudness normalisation (EBU R128, two-pass linear ``loudnorm``).

Measured 2026-12-13 with ffmpeg ebur128: finished videos sat at -17.6 LUFS (AivisSpeech runs)
and -20.0 LUFS (Edge fallback runs), 3.6-6 dB below YouTube's -14 LUFS reference, so they played
noticeably quieter than neighbouring videos on TV (45 % of watch time). YouTube only turns loud
videos down, never quiet ones up. The video stream is copied; only audio is re-encoded.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {"enabled": True, "target_lufs": -14.0, "true_peak_db": -1.5, "lra": 11.0}


def loudness_settings(cfg: Any) -> dict[str, Any]:
    raw = getattr(cfg, "raw", {}) if cfg is not None else {}
    user = ((raw.get("video") or {}).get("loudness") or {}) if isinstance(raw, dict) else {}
    return {**DEFAULTS, **(user if isinstance(user, dict) else {})}


def _measure(ffmpeg: str, src: Path, s: dict[str, Any]) -> dict[str, str] | None:
    af = f"loudnorm=I={s['target_lufs']}:TP={s['true_peak_db']}:LRA={s['lra']}:print_format=json"
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-i", str(src), "-vn", "-af", af, "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr or "", re.S)
    if proc.returncode != 0 or not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def normalize_loudness(video: Path, ffmpeg: str | None, cfg: Any = None) -> dict[str, Any]:
    """Normalise ``video`` in place. Returns a small report; never raises (a failed pass keeps the
    original file)."""
    s = loudness_settings(cfg)
    if not s.get("enabled") or not ffmpeg or not video.exists():
        return {"status": "skipped"}
    measured = _measure(ffmpeg, video, s)
    if not measured:
        return {"status": "measure_failed"}
    try:
        if abs(float(measured["input_i"]) - float(s["target_lufs"])) < 0.5:
            return {"status": "within_tolerance", "input_i": measured["input_i"]}
    except (KeyError, ValueError):
        return {"status": "measure_failed"}
    af = (
        f"loudnorm=I={s['target_lufs']}:TP={s['true_peak_db']}:LRA={s['lra']}"
        f":measured_I={measured['input_i']}:measured_TP={measured['input_tp']}"
        f":measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}"
        f":offset={measured['target_offset']}:linear=true:print_format=summary"
    )
    tmp = video.with_name(video.stem + ".loudnorm.mp4")
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-y", "-i", str(video), "-map", "0:v:0", "-map", "0:a:0",
         "-c:v", "copy", "-af", af, "-ar", "48000", "-c:a", "aac", "-b:a", "192k",
         "-movflags", "+faststart", str(tmp)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    if proc.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        return {"status": "encode_failed", "input_i": measured.get("input_i")}
    shutil.move(str(tmp), str(video))
    return {"status": "normalized", "input_i": measured.get("input_i"), "target_i": s["target_lufs"]}
