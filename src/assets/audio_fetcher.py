"""Commercial-use / license-tracked BGM & SE fetcher with procedural WAV fallback."""

from __future__ import annotations

import hashlib
import html
import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from src.file_lock import atomic_write_text, file_lock
from tts.audio_probe import measure_audio_duration

JST = timezone(timedelta(hours=9))
SAMPLE_RATE = 44100
SUPPORTED_AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".oga", ".flac", ".m4a"}
AUTO_GENERATED_BGM_STEMS = {"bgm_default", "bgm_fetched"}


def _strip_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", "", value or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _is_commercial_license_allowed(license_name: str, allowed_prefixes: list[str]) -> bool:
    normalized = (license_name or "").strip().lower()
    if not normalized:
        return False
    # Strictly reject non-commercial / no-derivatives terms
    if any(bad in normalized for bad in ("noncommercial", "non-commercial", "by-nc", "-nc", "nc-", "by-nd", "-nd")):
        return False
    return any(prefix.lower() in normalized for prefix in allowed_prefixes)


def _guess_audio_ext(url: str, mime: str = "") -> str:
    m = (mime or "").lower()
    if "mpeg" in m or "mp3" in m:
        return ".mp3"
    if "wav" in m or "wave" in m:
        return ".wav"
    if "ogg" in m or "vorbis" in m or "opus" in m:
        return ".ogg"
    if "flac" in m:
        return ".flac"
    ext = Path(urlparse(url).path).suffix.lower()
    if ext in {".mp3", ".wav", ".ogg", ".oga", ".flac", ".m4a"}:
        return ext
    return ".mp3"


def _write_mono_wav(output_path: Path, samples: list[float], sample_rate: int = SAMPLE_RATE) -> float:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    pcm = bytearray()
    for val in samples:
        clamped = max(-0.98, min(0.98, val))
        pcm.extend(struct.pack("<h", int(round(clamped * 32767.0))))
    with wave.open(str(output_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(pcm))
    return round(len(samples) / float(sample_rate), 3)


DEFAULT_POSITIVE_BGM_KEYWORDS: tuple[str, ...] = (
    "bright",
    "upbeat",
    "cheerful",
    "uplifting",
    "optimistic",
    "acoustic",
    "marimba",
    "pizzicato",
    "documentary",
    "curious",
    "pleasant",
    "sunny",
    "major",
    "light",
    "instrumental",
)

DEFAULT_NEGATIVE_BGM_KEYWORDS: tuple[str, ...] = (
    "horror",
    "funeral",
    "requiem",
    "scary",
    "dark ambient",
    "sad",
    "tragic",
    "melancholy",
    "grief",
    "dirge",
    "speech",
    "interview",
    "lecture",
    "opera",
    "vocal",
    "siren",
)


def _score_audio_candidate(
    title: str,
    description: str = "",
    positive_keywords: list[str] | tuple[str, ...] | None = None,
    negative_keywords: list[str] | tuple[str, ...] | None = None,
) -> int | None:
    """Score an audio candidate for bright intellectual mood; returns None if disqualified."""
    blob = f"{title} {description}".lower()
    neg_list = negative_keywords if negative_keywords is not None else DEFAULT_NEGATIVE_BGM_KEYWORDS
    for bad in neg_list:
        token = str(bad).strip().lower()
        if token and token in blob:
            return None

    pos_list = positive_keywords if positive_keywords is not None else DEFAULT_POSITIVE_BGM_KEYWORDS
    score = 0
    for good in pos_list:
        token = str(good).strip().lower()
        if token and token in blob:
            score += 2
    if any(ext in blob for ext in (".wav", ".ogg", ".mp3", ".flac")):
        score += 1
    return score


def synthesize_bright_bgm_wav(output_path: Path, duration_sec: float = 32.0) -> float:
    """Synthesize a bright, upbeat, seamlessly loopable acoustic/marimba documentary BGM."""
    sr = SAMPLE_RATE
    total_samples = max(sr, int(round(duration_sec * sr)))
    samples = [0.0] * total_samples

    # 116 BPM (~0.517s beat, 0.2586s 8th note) in warm D major for uplifting curiosity
    # 8-bar progression (A: Dmaj7 -> A6 -> Bm7 -> Gmaj7, B: Gmaj7 -> A6 -> F#m7 -> A7sus4)
    chords = [
        [293.66, 369.99, 440.00, 554.37, 587.33],  # Dmaj7
        [220.00, 329.63, 440.00, 554.37, 659.25],  # A6
        [246.94, 293.66, 369.99, 440.00, 587.33],  # Bm7
        [196.00, 293.66, 369.99, 493.88, 587.33],  # Gmaj7
        [196.00, 293.66, 369.99, 493.88, 659.25],  # Gmaj7(9)
        [220.00, 329.63, 440.00, 554.37, 659.25],  # A6
        [185.00, 293.66, 369.99, 440.00, 554.37],  # F#m7
        [220.00, 329.63, 440.00, 493.88, 587.33],  # A7sus4
    ]
    arp_pattern = [0, 2, 3, 4, 2, 4, 1, 3]
    total_eighths = max(16, (total_samples * 4) // sr)
    eighth_samples = total_samples / float(total_eighths)
    bar_samples = total_samples / float(len(chords))

    # 1. Warm sunny harmonic pad + gentle pizzicato bass pulse
    for bar_idx, chord in enumerate(chords):
        start_i = int(round(bar_idx * bar_samples))
        end_i = min(total_samples, int(round((bar_idx + 1) * bar_samples)))
        win_len = max(1, end_i - start_i)
        pad_freqs = (chord[0], chord[1], chord[2])
        bass_freq = chord[0] * 0.5
        for i in range(start_i, end_i):
            local_t = (i - start_i) / float(win_len)
            env = math.sin(math.pi * local_t) ** 0.65
            t = i / float(sr)
            val = 0.0
            for idx_f, freq in enumerate(pad_freqs):
                weight = 0.055 if idx_f == 0 else 0.036
                val += weight * math.sin(2.0 * math.pi * freq * t)
            # Soft bass pizzicato on beats 1 and 3
            beat_phase = (local_t * 2.0) % 1.0
            bass_dt = beat_phase * (win_len / (2.0 * sr))
            bass_env = min(1.0, bass_dt / 0.008) * math.exp(-bass_dt * 6.5)
            val += 0.095 * math.sin(2.0 * math.pi * bass_freq * t) * bass_env
            samples[i] += val * env

    # 2. Bright marimba/acoustic-pluck 8th-note arpeggio
    note_dur_samples = int(0.42 * sr)
    for step in range(total_eighths):
        chord_idx = (step * len(chords) // total_eighths) % len(chords)
        chord = chords[chord_idx]
        freq = chord[arp_pattern[step % len(arp_pattern)]]
        accent = 1.15 if step % 4 == 0 else 0.88
        start_i = int(round(step * eighth_samples))
        end_i = min(total_samples, start_i + note_dur_samples)
        for i in range(start_i, end_i):
            dt = (i - start_i) / float(sr)
            env = min(1.0, dt / 0.006) * math.exp(-dt * 7.8) * accent
            tone = (
                0.15 * math.sin(2.0 * math.pi * freq * dt)
                + 0.055 * math.sin(2.0 * math.pi * (freq * 2.0) * dt) * math.exp(-dt * 10.5)
                + 0.02 * math.sin(2.0 * math.pi * (freq * 3.0) * dt) * math.exp(-dt * 16.0)
            )
            samples[i] += tone * env

    # 3. Cheerful upper melody sparkle + subtle light off-beat shaker pulse
    sparkle_dur = int(0.55 * sr)
    melody_notes = [
        739.99, 880.00, 880.00, 739.99,
        987.77, 880.00, 783.99, 739.99,
        783.99, 880.00, 987.77, 880.00,
        739.99, 659.25, 739.99, 880.00,
    ]
    rng = random.Random(2026)
    shaker_dur = int(0.045 * sr)
    for m_idx in range(total_eighths // 2):
        freq = melody_notes[m_idx % len(melody_notes)]
        start_i = int(round(m_idx * 2 * eighth_samples))
        end_i = min(total_samples, start_i + sparkle_dur)
        for i in range(start_i, end_i):
            dt = (i - start_i) / float(sr)
            env = min(1.0, dt / 0.008) * math.exp(-dt * 5.0)
            samples[i] += (
                0.09 * math.sin(2.0 * math.pi * freq * dt)
                + 0.025 * math.sin(2.0 * math.pi * (freq * 2.0) * dt) * math.exp(-dt * 12.0)
            ) * env

        # Light soft shaker tick on off-beats
        if m_idx % 2 == 1:
            sh_end = min(total_samples, start_i + shaker_dur)
            prev_n = 0.0
            for i in range(start_i, sh_end):
                dt = (i - start_i) / float(sr)
                w = rng.uniform(-1.0, 1.0)
                hp = w - prev_n * 0.85
                prev_n = w
                samples[i] += hp * 0.016 * math.exp(-dt * 70.0)

    # Normalize cleanly to ~0.58 peak for fuller presence with smooth 25ms loop boundary fade
    peak = max((abs(s) for s in samples), default=1.0)
    scale = (0.58 / peak) if peak > 0 else 1.0
    fade_n = min(int(0.025 * sr), total_samples // 8)
    for i in range(total_samples):
        s = samples[i] * scale
        if i < fade_n:
            s *= i / float(fade_n)
        elif i >= total_samples - fade_n:
            s *= (total_samples - 1 - i) / float(fade_n)
        samples[i] = s

    return _write_mono_wav(output_path, samples, sample_rate=sr)


def synthesize_se_wav(output_path: Path, cue_type: str) -> float:
    """Synthesize distinct, pleasant documentary sound effects across 12 cue roles."""
    sr = SAMPLE_RATE
    cue = (cue_type or "emphasis").strip().lower()

    if cue == "chapter":
        # Warm ascending three-note marimba chime (D5 -> F#5 -> A5)
        dur = 0.56
        n = int(dur * sr)
        samples = [0.0] * n
        for offset_s, freq in [(0.0, 587.33), (0.095, 739.99), (0.19, 880.00)]:
            start_i = int(offset_s * sr)
            for i in range(start_i, n):
                dt = (i - start_i) / float(sr)
                env = min(1.0, dt / 0.006) * math.exp(-dt * 7.2)
                samples[i] += (
                    0.30 * math.sin(2.0 * math.pi * freq * dt)
                    + 0.08 * math.sin(2.0 * math.pi * freq * 2.0 * dt) * math.exp(-dt * 14.0)
                ) * env
    elif cue == "page_turn":
        # Crisp layered book page-turn swish + gentle paper fold snap
        dur = 0.34
        n = int(dur * sr)
        rng = random.Random(108)
        samples = [0.0] * n
        lp = 0.0
        hp_prev = 0.0
        for i in range(n):
            dt = i / float(sr)
            p = i / float(max(1, n - 1))
            swish_env = math.sin(math.pi * p) ** 1.15
            snap_env = math.exp(-((dt - 0.16) ** 2) / 0.0012)
            white = rng.uniform(-1.0, 1.0)
            lp = lp + (0.24 + 0.18 * p) * (white - lp)
            hp = lp - hp_prev * 0.72
            hp_prev = lp
            samples[i] = hp * (0.48 * swish_env + 0.30 * snap_env)
    elif cue == "zoom":
        # Gentle band-limited airy whoosh
        dur = 0.34
        n = int(dur * sr)
        rng = random.Random(42)
        samples = [0.0] * n
        lp1 = 0.0
        lp2 = 0.0
        for i in range(n):
            progress = i / float(max(1, n - 1))
            env = math.sin(math.pi * progress) ** 1.4
            alpha = 0.04 + 0.14 * math.sin(math.pi * progress)
            white = rng.uniform(-1.0, 1.0)
            lp1 = lp1 + alpha * (white - lp1)
            lp2 = lp2 + alpha * (lp1 - lp2)
            samples[i] = lp2 * env * 0.65
    elif cue == "map_pan":
        # Smooth lateral air glide with soft woody overtone (distinct from zoom)
        dur = 0.38
        n = int(dur * sr)
        rng = random.Random(314)
        samples = [0.0] * n
        lp1 = 0.0
        for i in range(n):
            dt = i / float(sr)
            p = i / float(max(1, n - 1))
            env = math.sin(math.pi * p) ** 1.25
            alpha = 0.03 + 0.10 * (1.0 - abs(2.0 * p - 1.0))
            white = rng.uniform(-1.0, 1.0)
            lp1 = lp1 + alpha * (white - lp1)
            glide = 0.10 * math.sin(2.0 * math.pi * (320.0 + 180.0 * p) * dt) * math.exp(-dt * 8.5)
            samples[i] = (lp1 * 0.48 * env) + glide
    elif cue == "map_reveal":
        # Crisp radar/map focus ping + soft shimmer (A5 -> E6)
        dur = 0.42
        n = int(dur * sr)
        samples = [0.0] * n
        for offset_s, freq in [(0.0, 880.00), (0.075, 1318.51)]:
            start_i = int(offset_s * sr)
            for i in range(start_i, n):
                dt = (i - start_i) / float(sr)
                env = min(1.0, dt / 0.004) * math.exp(-dt * 11.5)
                samples[i] += (
                    0.28 * math.sin(2.0 * math.pi * freq * dt)
                    + 0.06 * math.sin(2.0 * math.pi * freq * 2.0 * dt) * math.exp(-dt * 18.0)
                ) * env
    elif cue == "chart":
        # Crisp wooden marimba pop (E5 -> B5)
        dur = 0.24
        n = int(dur * sr)
        samples = [0.0] * n
        for offset_s, freq in [(0.0, 659.25), (0.045, 987.77)]:
            start_i = int(offset_s * sr)
            for i in range(start_i, n):
                dt = (i - start_i) / float(sr)
                env = min(1.0, dt / 0.004) * math.exp(-dt * 18.0)
                samples[i] += 0.34 * math.sin(2.0 * math.pi * freq * dt) * env
    elif cue == "counter_tick":
        # Bright crystalline numeric tick sequence (B5 -> D6 -> F#6)
        dur = 0.28
        n = int(dur * sr)
        samples = [0.0] * n
        for offset_s, freq in [(0.0, 987.77), (0.06, 1174.66), (0.12, 1479.98)]:
            start_i = int(offset_s * sr)
            for i in range(start_i, n):
                dt = (i - start_i) / float(sr)
                env = min(1.0, dt / 0.0025) * math.exp(-dt * 24.0)
                samples[i] += 0.24 * math.sin(2.0 * math.pi * freq * dt) * env
    elif cue == "card_pop":
        # Warm soft marimba double-pop (F#5 -> A5) for cards & ranking items
        dur = 0.26
        n = int(dur * sr)
        samples = [0.0] * n
        for offset_s, freq in [(0.0, 739.99), (0.065, 880.00)]:
            start_i = int(offset_s * sr)
            for i in range(start_i, n):
                dt = (i - start_i) / float(sr)
                env = min(1.0, dt / 0.003) * math.exp(-dt * 16.0)
                samples[i] += (
                    0.30 * math.sin(2.0 * math.pi * freq * dt)
                    + 0.07 * math.sin(2.0 * math.pi * freq * 2.0 * dt) * math.exp(-dt * 22.0)
                ) * env
    elif cue == "conclusion":
        # Warm resolving major chord bell (D5 + F#5 + A5 + D6)
        dur = 0.72
        n = int(dur * sr)
        samples = [0.0] * n
        for offset_s, freq, amp in [
            (0.0, 587.33, 0.22),
            (0.06, 739.99, 0.20),
            (0.12, 880.00, 0.22),
            (0.18, 1174.66, 0.24),
        ]:
            start_i = int(offset_s * sr)
            for i in range(start_i, n):
                dt = (i - start_i) / float(sr)
                env = min(1.0, dt / 0.008) * math.exp(-dt * 5.2)
                samples[i] += amp * math.sin(2.0 * math.pi * freq * dt) * env
    elif cue == "document":
        # Soft tactile parchment/page brush + subtle low wooden tap
        dur = 0.28
        n = int(dur * sr)
        rng = random.Random(77)
        samples = [0.0] * n
        lp = 0.0
        for i in range(n):
            dt = i / float(sr)
            progress = i / float(max(1, n - 1))
            env = math.sin(math.pi * progress) ** 1.1
            white = rng.uniform(-1.0, 1.0)
            lp = lp + 0.18 * (white - lp)
            tap = 0.16 * math.sin(2.0 * math.pi * 340.0 * dt) * math.exp(-dt * 38.0)
            samples[i] = (lp * 0.34 * env) + tap
    elif cue == "timeline":
        # Light rhythmic 3-tick wooden pizzicato (D5 -> E5 -> F#5)
        dur = 0.36
        n = int(dur * sr)
        samples = [0.0] * n
        for offset_s, freq in [(0.0, 587.33), (0.09, 659.25), (0.18, 739.99)]:
            start_i = int(offset_s * sr)
            for i in range(start_i, n):
                dt = (i - start_i) / float(sr)
                env = min(1.0, dt / 0.003) * math.exp(-dt * 20.0)
                samples[i] += 0.28 * math.sin(2.0 * math.pi * freq * dt) * env
    else:
        # Soft bright emphasis chime (G5 + subtle octave)
        dur = 0.38
        n = int(dur * sr)
        samples = [0.0] * n
        freq = 783.99
        for i in range(n):
            dt = i / float(sr)
            env = min(1.0, dt / 0.005) * math.exp(-dt * 10.5)
            samples[i] = (
                0.35 * math.sin(2.0 * math.pi * freq * dt)
                + 0.10 * math.sin(2.0 * math.pi * freq * 2.0 * dt) * math.exp(-dt * 16.0)
            ) * env

    fade_n = min(int(0.012 * sr), len(samples) // 6)
    for i in range(fade_n):
        samples[i] *= i / float(max(1, fade_n))
        samples[-1 - i] *= i / float(max(1, fade_n))
    peak = max((abs(s) for s in samples), default=1.0)
    if peak > 0:
        scale = 0.78 / peak
        samples = [s * scale for s in samples]
    return _write_mono_wav(output_path, samples, sample_rate=sr)


def search_wikimedia_audio(
    query: str,
    api_url: str,
    user_agent: str,
    allowed_licenses: list[str],
    timeout_sec: int = 20,
    min_duration_sec: float = 0.0,
    max_duration_sec: float = 600.0,
    used_urls: set[str] | None = None,
    positive_keywords: list[str] | tuple[str, ...] | None = None,
    negative_keywords: list[str] | tuple[str, ...] | None = None,
    apply_mood_filter: bool = True,
) -> dict[str, Any] | None:
    """Query Wikimedia Commons for a commercial-use compatible audio file ranked by mood."""
    headers = {"User-Agent": user_agent}
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": f"{query} filetype:audio",
        "gsrnamespace": 6,
        "gsrlimit": 12,
        "prop": "imageinfo",
        "iiprop": "url|extmetadata|mime|size|mediatype",
    }
    resp = requests.get(api_url, params=params, headers=headers, timeout=timeout_sec)
    resp.raise_for_status()
    pages = resp.json().get("query", {}).get("pages", {})
    if not pages:
        return None

    scored_candidates: list[tuple[int, int, dict[str, Any]]] = []
    for page in sorted(pages.values(), key=lambda p: p.get("index", 999)):
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        mediatype = str(info.get("mediatype") or "").upper()
        mime = str(info.get("mime") or "").lower()
        if mediatype != "AUDIO" and not mime.startswith("audio/"):
            continue
        duration = float(info.get("duration") or 0.0)
        if duration > 0:
            if min_duration_sec > 0 and duration < min_duration_sec:
                continue
            if max_duration_sec > 0 and duration > max_duration_sec:
                continue
        extmeta = info.get("extmetadata", {})
        license_short = _strip_html(extmeta.get("LicenseShortName", {}).get("value", ""))
        if not _is_commercial_license_allowed(license_short, allowed_licenses):
            continue
        download_url = str(info.get("url") or "")
        page_url = str(info.get("descriptionurl") or f"https://commons.wikimedia.org/wiki/{page.get('title', '')}")
        if not download_url or (used_urls and (download_url in used_urls or page_url in used_urls)):
            continue
        artist = _strip_html(extmeta.get("Artist", {}).get("value", "")) or "Unknown"
        title = str(page.get("title", "")).replace("File:", "")
        desc_text = " ".join(
            [
                _strip_html(extmeta.get("ImageDescription", {}).get("value", "")),
                _strip_html(extmeta.get("ObjectName", {}).get("value", "")),
                _strip_html(extmeta.get("Categories", {}).get("value", "")),
            ]
        )
        mood_score = 0
        if apply_mood_filter:
            sc = _score_audio_candidate(
                title,
                desc_text,
                positive_keywords=positive_keywords,
                negative_keywords=negative_keywords,
            )
            if sc is None:
                continue
            mood_score = sc
        cand = {
            "source_platform": "Wikimedia Commons",
            "title": title,
            "page_url": page_url,
            "download_url": download_url,
            "author": artist,
            "license": license_short,
            "mime": mime,
            "duration_sec": duration,
            "mood_score": mood_score,
            "attribution_text": f"音源: {title} / {artist} / Wikimedia Commons ({license_short})",
        }
        scored_candidates.append((mood_score, -int(page.get("index", 999)), cand))

    if not scored_candidates:
        return None
    scored_candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return scored_candidates[0][2]


def search_freesound_audio(
    query: str,
    api_key: str,
    timeout_sec: int = 20,
    min_duration_sec: float = 0.0,
    max_duration_sec: float = 600.0,
    used_urls: set[str] | None = None,
    positive_keywords: list[str] | tuple[str, ...] | None = None,
    negative_keywords: list[str] | tuple[str, ...] | None = None,
    apply_mood_filter: bool = True,
) -> dict[str, Any] | None:
    """Query Freesound APIv2 for CC0 / CC BY audio previews when FREESOUND_API_KEY is set."""
    filter_parts = ['license:("Creative Commons 0" OR "Attribution")']
    if min_duration_sec > 0 or max_duration_sec > 0:
        lo = max(0.0, float(min_duration_sec))
        hi = max(lo + 1.0, float(max_duration_sec))
        filter_parts.append(f"duration:[{lo:.1f} TO {hi:.1f}]")
    resp = requests.get(
        "https://freesound.org/apiv2/search/text/",
        headers={"Authorization": f"Token {api_key}"},
        params={
            "query": query,
            "filter": " ".join(filter_parts),
            "fields": "id,name,username,license,url,previews,duration,description,tags",
            "page_size": 10,
        },
        timeout=timeout_sec,
    )
    resp.raise_for_status()
    scored_candidates: list[tuple[int, int, dict[str, Any]]] = []
    for idx, item in enumerate(resp.json().get("results") or []):
        previews = item.get("previews") or {}
        download_url = str(previews.get("preview-hq-mp3") or previews.get("preview-lq-mp3") or "")
        page_url = str(item.get("url") or "")
        if not download_url or (used_urls and (download_url in used_urls or page_url in used_urls)):
            continue
        lic = str(item.get("license") or "")
        if "noncommercial" in lic.lower():
            continue
        author = str(item.get("username") or "Freesound Contributor")
        title = str(item.get("name") or query)
        tags_str = " ".join(str(t) for t in (item.get("tags") or []))
        desc_text = f"{item.get('description') or ''} {tags_str}"
        mood_score = 0
        if apply_mood_filter:
            sc = _score_audio_candidate(
                title,
                desc_text,
                positive_keywords=positive_keywords,
                negative_keywords=negative_keywords,
            )
            if sc is None:
                continue
            mood_score = sc
        short_lic = "CC0" if "zero" in lic.lower() or "cc0" in lic.lower() else "CC BY"
        cand = {
            "source_platform": "Freesound",
            "title": title,
            "page_url": page_url,
            "download_url": download_url,
            "author": author,
            "license": short_lic,
            "mime": "audio/mpeg",
            "duration_sec": float(item.get("duration") or 0.0),
            "mood_score": mood_score,
            "attribution_text": f"音源: {title} / {author} / Freesound ({short_lic})",
        }
        scored_candidates.append((mood_score, -idx, cand))

    if not scored_candidates:
        return None
    scored_candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return scored_candidates[0][2]


def _transcode_audio_with_ffmpeg(
    src_path: Path,
    dest_path: Path,
    ffmpeg_executable: str,
) -> bool:
    proc = subprocess.run(
        [
            ffmpeg_executable,
            "-y",
            "-i",
            str(src_path),
            "-vn",
            "-ac",
            "2",
            "-ar",
            str(SAMPLE_RATE),
            str(dest_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    return proc.returncode == 0 and dest_path.exists() and dest_path.stat().st_size > 128


def _materialize_audio_file(
    *,
    raw_bytes: bytes,
    raw_ext: str,
    target_stem: Path,
    prefer_mp3: bool,
    ffmpeg_executable: str | None,
    ffprobe_executable: str | None,
    fallback_duration: float = 0.0,
) -> tuple[Path, float]:
    target_stem.parent.mkdir(parents=True, exist_ok=True)
    needs_transcode = raw_ext in {".ogg", ".oga", ".flac", ".m4a"}

    if not needs_transcode:
        out_path = target_stem.with_suffix(raw_ext)
        out_path.write_bytes(raw_bytes)
        try:
            dur = measure_audio_duration(out_path, ffprobe_executable=ffprobe_executable)
        except Exception:  # noqa: BLE001
            dur = fallback_duration
        return out_path, round(float(dur or fallback_duration), 3)

    if ffmpeg_executable:
        tmp_raw = target_stem.with_suffix(f".raw{raw_ext}")
        tmp_raw.write_bytes(raw_bytes)
        target_ext = ".mp3" if prefer_mp3 else ".wav"
        out_path = target_stem.with_suffix(target_ext)
        try:
            if _transcode_audio_with_ffmpeg(tmp_raw, out_path, ffmpeg_executable):
                dur = measure_audio_duration(out_path, ffprobe_executable=ffprobe_executable)
                return out_path, round(float(dur or fallback_duration), 3)
        except Exception:  # noqa: BLE001
            pass
        finally:
            if tmp_raw.exists():
                tmp_raw.unlink(missing_ok=True)

    raise RuntimeError(f"Cannot convert audio format '{raw_ext}' cleanly without ffmpeg.")


def _load_json_dict(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_json_dict(path: Path | None, payload: dict[str, Any]) -> None:
    if path is None:
        return
    try:
        atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _measure_duration_safe(path: Path, ffprobe_executable: str | None) -> float:
    try:
        return round(float(measure_audio_duration(path, ffprobe_executable=ffprobe_executable)), 3)
    except Exception:  # noqa: BLE001
        return 1.0 if path.parent.name == "se" else 30.0


def list_user_bgm_files(bgm_dir: Path) -> list[Path]:
    """Return all user-placed BGM tracks in deterministic sorted order."""
    if not bgm_dir.is_dir():
        return []
    return sorted(
        p
        for p in bgm_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() in SUPPORTED_AUDIO_EXTS
        and p.stem.lower() not in AUTO_GENERATED_BGM_STEMS
        and not p.name.startswith(".")
    )


def _find_user_bgm_file(bgm_dir: Path, selection_key: str = "") -> Path | None:
    """Pick a user BGM track; rotates deterministically by selection_key when multiple tracks exist."""
    candidates = list_user_bgm_files(bgm_dir)
    if not candidates:
        return None
    if len(candidates) == 1 or not selection_key:
        return candidates[0]
    digest = hashlib.sha256(selection_key.encode("utf-8")).digest()
    idx = int.from_bytes(digest[:4], "big") % len(candidates)
    return candidates[idx]


def _find_user_se_file(se_dir: Path, cue_type: str) -> Path | None:
    if not se_dir.is_dir():
        return None
    role_prefix = f"se_{cue_type}"
    for ext in (".mp3", ".wav", ".ogg", ".m4a", ".flac"):
        for stem in (role_prefix, cue_type):
            cand = se_dir / f"{stem}{ext}"
            if cand.is_file() and cand.stat().st_size > 128:
                return cand
    return None


def _build_user_credit_record(
    *,
    role: str,
    cue_type: str,
    file_path: Path,
    local_path: str,
    source_file: str,
    user_credits: dict[str, Any],
    ffprobe_executable: str | None,
    retrieved_today: str,
) -> dict[str, Any]:
    meta = {}
    for key in (file_path.name, role, cue_type):
        if isinstance(user_credits.get(key), dict):
            meta = user_credits[key]
            break

    title = str(meta.get("title") or file_path.stem)
    author = str(meta.get("author") or ("BGMer / ユーザー配置" if "bgmer" in file_path.stem.lower() else "ユーザー配置音源"))
    platform = str(meta.get("source_platform") or ("BGMer" if "bgmer" in file_path.stem.lower() else "Shared Local Audio Library"))
    lic = str(meta.get("license") or "商用利用可（ユーザー配置音源・利用規約確認済み）")
    page_url = str(meta.get("page_url") or "")
    attr = str(meta.get("attribution_text") or f"{'BGM' if cue_type == 'bgm' else f'効果音({cue_type})'}: {title} / {author}")
    dur = _measure_duration_safe(file_path, ffprobe_executable)
    return {
        "role": role,
        "cue_type": cue_type,
        "query": "user_shared_library",
        "local_path": local_path,
        "source_file": source_file,
        "shared": True,
        "source_platform": platform,
        "title": title,
        "page_url": page_url,
        "download_url": "",
        "author": author,
        "license": lic,
        "attribution_text": attr,
        "retrieved_at": retrieved_today,
        "duration_sec": dur,
        "status": "user_local",
    }


def _fetch_single_audio_role(
    *,
    role: str,
    cue_type: str,
    queries: list[str],
    target_dir: Path,
    local_path_prefix: str,
    target_stem_name: str,
    cache_dir: Path | None,
    assets_config: dict[str, Any],
    enable_network_fetch: bool,
    min_duration_sec: float,
    max_duration_sec: float,
    used_urls: set[str],
    ffmpeg_executable: str | None,
    ffprobe_executable: str | None,
    positive_keywords: list[str] | tuple[str, ...] | None = None,
    negative_keywords: list[str] | tuple[str, ...] | None = None,
    manifest_entry: dict[str, Any] | None = None,
    user_credits: dict[str, Any] | None = None,
    repo_root: Path | None = None,
    selection_key: str = "",
) -> dict[str, Any]:
    retrieved_today = datetime.now(JST).strftime("%Y-%m-%d")
    target_dir.mkdir(parents=True, exist_ok=True)
    user_credits = user_credits or {}

    def _rel_source(p: Path) -> str:
        if repo_root is not None:
            try:
                return p.resolve().relative_to(repo_root.resolve()).as_posix()
            except ValueError:
                pass
        return p.as_posix()

    # 1. User-placed track in shared library takes highest priority (e.g. BGMer MP3)
    if cue_type == "bgm":
        user_file = _find_user_bgm_file(target_dir, selection_key=selection_key)
        if user_file is not None:
            return _build_user_credit_record(
                role=role,
                cue_type=cue_type,
                file_path=user_file,
                local_path=f"{local_path_prefix}/{user_file.name}",
                source_file=_rel_source(user_file),
                user_credits=user_credits,
                ffprobe_executable=ffprobe_executable,
                retrieved_today=retrieved_today,
            )
    else:
        user_se = _find_user_se_file(target_dir, cue_type)
        # Treat as user-placed if listed in user_credits or if file is non-default (not in manifest as auto-generated)
        if user_se is not None and (
            user_se.name in user_credits
            or role in user_credits
            or cue_type in user_credits
            or (manifest_entry is None and user_se.suffix.lower() != ".wav")
        ):
            return _build_user_credit_record(
                role=role,
                cue_type=cue_type,
                file_path=user_se,
                local_path=f"{local_path_prefix}/{user_se.name}",
                source_file=_rel_source(user_se),
                user_credits=user_credits,
                ffprobe_executable=ffprobe_executable,
                retrieved_today=retrieved_today,
            )

    # 2. Reuse existing file in shared library (zero re-download & zero duplication)
    if isinstance(manifest_entry, dict) and manifest_entry.get("local_path"):
        existing_name = Path(str(manifest_entry["local_path"])).name
        existing_path = target_dir / existing_name
        if existing_path.is_file() and existing_path.stat().st_size > 128:
            # Allow network upgrade only when previous entry was procedural fallback AND network is enabled
            prev_status = str(manifest_entry.get("status") or "")
            if prev_status != "fallback_generated" or not enable_network_fetch:
                reused = dict(manifest_entry)
                reused["role"] = role
                reused["cue_type"] = cue_type
                reused["local_path"] = f"{local_path_prefix}/{existing_path.name}"
                reused["source_file"] = _rel_source(existing_path)
                reused["shared"] = True
                if not reused.get("duration_sec"):
                    reused["duration_sec"] = _measure_duration_safe(existing_path, ffprobe_executable)
                return reused

    audio_cfg = assets_config.get("audio", {})
    sources = audio_cfg.get("sources", ["wikimedia", "freesound"])
    wiki_cfg = assets_config.get("wikimedia", {})
    user_agent = str(wiki_cfg.get("user_agent", "MapVideoStudio/1.0"))
    allowed_licenses = list(
        wiki_cfg.get(
            "allowed_licenses",
            ["Public domain", "PD", "CC0", "CC BY", "CC-BY", "CC BY-SA", "CC-BY-SA"],
        )
    )
    timeout_sec = int(assets_config.get("request_timeout_sec", 20))
    freesound_env = str(audio_cfg.get("freesound", {}).get("api_key_env", "FREESOUND_API_KEY"))
    freesound_key = os.environ.get(freesound_env, "").strip()

    if enable_network_fetch:
        for query in queries:
            for source in sources:
                candidate: dict[str, Any] | None = None
                try:
                    if source == "wikimedia":
                        candidate = search_wikimedia_audio(
                            query=query,
                            api_url=str(wiki_cfg.get("api_url", "https://commons.wikimedia.org/w/api.php")),
                            user_agent=user_agent,
                            allowed_licenses=allowed_licenses,
                            timeout_sec=timeout_sec,
                            min_duration_sec=min_duration_sec,
                            max_duration_sec=max_duration_sec,
                            used_urls=used_urls,
                            positive_keywords=positive_keywords,
                            negative_keywords=negative_keywords,
                            apply_mood_filter=(cue_type == "bgm"),
                        )
                    elif source == "freesound" and freesound_key:
                        candidate = search_freesound_audio(
                            query=query,
                            api_key=freesound_key,
                            timeout_sec=timeout_sec,
                            min_duration_sec=min_duration_sec,
                            max_duration_sec=max_duration_sec,
                            used_urls=used_urls,
                            positive_keywords=positive_keywords,
                            negative_keywords=negative_keywords,
                            apply_mood_filter=(cue_type == "bgm"),
                        )

                    if not candidate or not candidate.get("download_url"):
                        continue

                    dl_url = candidate["download_url"]
                    raw_ext = _guess_audio_ext(dl_url, candidate.get("mime", ""))
                    raw_bytes: bytes | None = None
                    if cache_dir is not None:
                        cache_key = hashlib.sha256(dl_url.encode("utf-8")).hexdigest()[:24]
                        cached_file = cache_dir / f"{cache_key}{raw_ext}"
                        if cached_file.is_file() and cached_file.stat().st_size > 128:
                            raw_bytes = cached_file.read_bytes()
                    if raw_bytes is None:
                        dl_resp = requests.get(dl_url, headers={"User-Agent": user_agent}, timeout=timeout_sec)
                        dl_resp.raise_for_status()
                        if len(dl_resp.content) < 128:
                            continue
                        raw_bytes = dl_resp.content
                        if cache_dir is not None:
                            cache_dir.mkdir(parents=True, exist_ok=True)
                            cache_key = hashlib.sha256(dl_url.encode("utf-8")).hexdigest()[:24]
                            (cache_dir / f"{cache_key}{raw_ext}").write_bytes(raw_bytes)

                    out_path, dur = _materialize_audio_file(
                        raw_bytes=raw_bytes,
                        raw_ext=raw_ext,
                        target_stem=target_dir / target_stem_name,
                        prefer_mp3=(cue_type == "bgm"),
                        ffmpeg_executable=ffmpeg_executable,
                        ffprobe_executable=ffprobe_executable,
                        fallback_duration=float(candidate.get("duration_sec") or 0.0),
                    )
                    if dur > 0:
                        if min_duration_sec > 0 and dur < min_duration_sec:
                            out_path.unlink(missing_ok=True)
                            continue
                        if max_duration_sec > 0 and dur > max_duration_sec:
                            out_path.unlink(missing_ok=True)
                            continue

                    used_urls.add(dl_url)
                    if candidate.get("page_url"):
                        used_urls.add(candidate["page_url"])

                    return {
                        "role": role,
                        "cue_type": cue_type,
                        "query": query,
                        "local_path": f"{local_path_prefix}/{out_path.name}",
                        "source_file": _rel_source(out_path),
                        "shared": True,
                        "source_platform": candidate["source_platform"],
                        "title": candidate["title"],
                        "page_url": candidate["page_url"],
                        "download_url": dl_url,
                        "author": candidate["author"],
                        "license": candidate["license"],
                        "attribution_text": candidate["attribution_text"],
                        "retrieved_at": retrieved_today,
                        "duration_sec": dur,
                        "status": "downloaded",
                    }
                except Exception:  # noqa: BLE001
                    continue

    # 3. Offline / fallback procedural synthesis stored once in shared library
    fallback_name = "bgm_default.wav" if cue_type == "bgm" else f"{target_stem_name}.wav"
    fallback_path = target_dir / fallback_name
    if fallback_path.is_file() and fallback_path.stat().st_size > 128:
        dur = _measure_duration_safe(fallback_path, ffprobe_executable)
    elif cue_type == "bgm":
        dur = synthesize_bright_bgm_wav(fallback_path, duration_sec=32.0)
    else:
        dur = synthesize_se_wav(fallback_path, cue_type=cue_type)

    if cue_type == "bgm":
        title = "Bright Upbeat Documentary Arpeggio (Loop)"
        attr = "BGM: ローカル合成音源（明るく知的なドキュメンタリー調・商用利用可）"
    else:
        title = f"Documentary SE ({cue_type})"
        attr = f"効果音({cue_type}): ローカル合成音源（商用利用可）"

    return {
        "role": role,
        "cue_type": cue_type,
        "query": queries[0] if queries else cue_type,
        "local_path": f"{local_path_prefix}/{fallback_path.name}",
        "source_file": _rel_source(fallback_path),
        "shared": True,
        "source_platform": "Local Procedural Audio",
        "title": title,
        "page_url": "",
        "download_url": "",
        "author": "map-video-studio",
        "license": "CC0 / Generated local audio",
        "attribution_text": attr,
        "retrieved_at": retrieved_today,
        "duration_sec": dur,
        "status": "fallback_generated",
    }


DEFAULT_SE_QUERIES: dict[str, list[str]] = {
    "chapter": ["warm ascending marimba chime bell", "soft wooden chime notification"],
    "page_turn": ["clean paper page turn book flip", "crisp notebook page turn sound"],
    "zoom": ["soft airy whoosh camera transition", "gentle swoosh air sound"],
    "map_pan": ["light smooth air swipe transition", "soft wind pan swoosh"],
    "map_reveal": ["bright digital map ping chime", "soft radar sweep chime"],
    "chart": ["crisp wooden marimba pop click", "light wooden kalimba note"],
    "counter_tick": ["clean soft crystal tick ping", "light marimba digital blip"],
    "card_pop": ["soft warm wooden pop bubble", "gentle marimba double tap"],
    "emphasis": ["bright soft bell ding", "clean sparkling chime ping"],
    "conclusion": ["warm harmonic bell chord resolution", "gentle uplifting piano chime chord"],
    "document": ["soft paper page turn crisp", "light parchment rustle sound"],
    "timeline": ["soft wooden clock tick chime", "gentle pizzicato pluck sequence"],
}


def fetch_audio_assets(
    assets_audio_dir: Path | None,
    assets_config: dict[str, Any],
    *,
    shared_audio_dir: Path | None = None,
    repo_root: Path | None = None,
    enable_network_fetch: bool = True,
    ffmpeg_executable: str | None = None,
    ffprobe_executable: str | None = None,
    selection_key: str = "",
) -> list[dict[str, Any]]:
    """Resolve centralized shared BGM + 12 SE tracks (user files -> shared cache -> download -> synthesized WAV)."""
    audio_cfg = assets_config.get("audio", {})
    if not audio_cfg.get("enabled", True):
        return []

    if shared_audio_dir is not None:
        shared_root = Path(shared_audio_dir)
    elif audio_cfg.get("shared_dir"):
        cfg_shared = Path(str(audio_cfg["shared_dir"]))
        shared_root = (repo_root / cfg_shared) if (repo_root is not None and not cfg_shared.is_absolute()) else cfg_shared
    elif assets_audio_dir is not None:
        shared_root = Path(assets_audio_dir)
    else:
        shared_root = Path("assets/audio")

    bgm_dir = shared_root / "bgm"
    se_dir = shared_root / "se"
    bgm_dir.mkdir(parents=True, exist_ok=True)
    se_dir.mkdir(parents=True, exist_ok=True)

    with file_lock(shared_root / ".audio_library.lock", timeout_sec=120.0):
        manifest_path = shared_root / "library_manifest.json"
        user_credits_path = shared_root / "credits.json"
        manifest_data = _load_json_dict(manifest_path)
        manifest_roles = manifest_data.get("roles") if isinstance(manifest_data.get("roles"), dict) else {}
        user_credits = _load_json_dict(user_credits_path)

        effective_network = bool(enable_network_fetch and audio_cfg.get("enable_network_fetch", True))
        cache_cfg = audio_cfg.get("cache_dir")
        cache_dir = Path(cache_cfg) if cache_cfg else None
        used_urls: set[str] = set()
        records: list[dict[str, Any]] = []

        bgm_cfg = audio_cfg.get("bgm", {})
        bgm_queries = list(
            bgm_cfg.get("queries")
            or [
                "upbeat bright acoustic guitar marimba instrumental",
                "cheerful uplifting piano pizzicato background music",
            ]
        )
        pos_kw = bgm_cfg.get("positive_keywords")
        neg_kw = bgm_cfg.get("negative_keywords")
        bgm_rec = _fetch_single_audio_role(
            role="bgm",
            cue_type="bgm",
            queries=bgm_queries,
            target_dir=bgm_dir,
            local_path_prefix="shared_audio/bgm",
            target_stem_name="bgm_fetched",
            cache_dir=cache_dir,
            assets_config=assets_config,
            enable_network_fetch=effective_network,
            min_duration_sec=float(bgm_cfg.get("min_duration_sec", 25.0)),
            max_duration_sec=float(bgm_cfg.get("max_duration_sec", 600.0)),
            used_urls=used_urls,
            ffmpeg_executable=ffmpeg_executable,
            ffprobe_executable=ffprobe_executable,
            positive_keywords=pos_kw,
            negative_keywords=neg_kw,
            manifest_entry=manifest_roles.get("bgm"),
            user_credits=user_credits,
            repo_root=repo_root,
            selection_key=selection_key,
        )
        records.append(bgm_rec)
        if bgm_rec.get("status") != "user_local":
            manifest_roles["bgm"] = bgm_rec

        se_cfg = audio_cfg.get("se", {})
        for cue_type, def_queries in DEFAULT_SE_QUERIES.items():
            cue_queries = list((se_cfg.get(cue_type) or {}).get("queries") or def_queries)
            role_name = f"se_{cue_type}"
            se_rec = _fetch_single_audio_role(
                role=role_name,
                cue_type=cue_type,
                queries=cue_queries,
                target_dir=se_dir,
                local_path_prefix="shared_audio/se",
                target_stem_name=role_name,
                cache_dir=cache_dir,
                assets_config=assets_config,
                enable_network_fetch=effective_network,
                min_duration_sec=0.1,
                max_duration_sec=8.0,
                used_urls=used_urls,
                ffmpeg_executable=ffmpeg_executable,
                ffprobe_executable=ffprobe_executable,
                manifest_entry=manifest_roles.get(role_name),
                user_credits=user_credits,
                repo_root=repo_root,
            )
            records.append(se_rec)
            if se_rec.get("status") != "user_local":
                manifest_roles[role_name] = se_rec

        _save_json_dict(
            manifest_path,
            {
                "updated_at": datetime.now(JST).isoformat(),
                "roles": manifest_roles,
            },
        )
    return records
