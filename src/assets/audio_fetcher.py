"""Commercial-use / license-tracked BGM & SE fetcher with procedural WAV fallback."""

from __future__ import annotations

import hashlib
import html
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

from tts.audio_probe import measure_audio_duration

JST = timezone(timedelta(hours=9))
SAMPLE_RATE = 44100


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


def synthesize_bright_bgm_wav(output_path: Path, duration_sec: float = 16.0) -> float:
    """Synthesize a bright, warm, seamlessly loopable marimba/electric-piano documentary BGM."""
    sr = SAMPLE_RATE
    total_samples = max(sr, int(round(duration_sec * sr)))
    samples = [0.0] * total_samples

    # 120 BPM -> 0.5s per beat, 0.25s per 8th note, 64 8th notes in 16s
    # Progression (2 bars each = 4 bars total -> 8s cycle, repeated twice cleanly):
    # Cmaj7 -> G6 -> Am7 -> Fmaj7
    chords = [
        [261.63, 329.63, 392.00, 493.88, 523.25],  # Cmaj7
        [196.00, 293.66, 392.00, 493.88, 659.25],  # G6
        [220.00, 261.63, 329.63, 392.00, 523.25],  # Am7
        [174.61, 261.63, 349.23, 440.00, 523.25],  # Fmaj7
    ]
    arp_pattern = [0, 2, 3, 4, 2, 3, 1, 3]
    eighth_sec = 0.25
    eighth_samples = int(eighth_sec * sr)
    num_eighths = total_samples // eighth_samples

    # Gentle warm pad across each 2-second chord window
    chord_len_samples = int(2.0 * sr)
    for bar_idx in range(max(1, total_samples // chord_len_samples)):
        chord = chords[bar_idx % len(chords)]
        start_i = bar_idx * chord_len_samples
        end_i = min(total_samples, start_i + chord_len_samples)
        win_len = max(1, end_i - start_i)
        pad_freqs = (chord[0], chord[1], chord[2])
        for i in range(start_i, end_i):
            local_t = (i - start_i) / float(win_len)
            env = math.sin(math.pi * local_t) ** 0.7
            t = i / float(sr)
            val = 0.0
            for idx_f, freq in enumerate(pad_freqs):
                weight = 0.045 if idx_f == 0 else 0.03
                val += weight * math.sin(2.0 * math.pi * freq * t)
            samples[i] += val * env

    # Bright, soft marimba/kalimba-like 8th-note arpeggio
    note_dur_samples = int(0.42 * sr)
    for step in range(num_eighths):
        chord_idx = (step // 8) % len(chords)
        chord = chords[chord_idx]
        freq = chord[arp_pattern[step % len(arp_pattern)]]
        if step % 8 in (0, 4):
            freq *= 1.0
        start_i = step * eighth_samples
        end_i = min(total_samples, start_i + note_dur_samples)
        for i in range(start_i, end_i):
            dt = (i - start_i) / float(sr)
            attack = min(1.0, dt / 0.008)
            decay = math.exp(-dt * 7.2)
            env = attack * decay
            tone = (
                0.14 * math.sin(2.0 * math.pi * freq * dt)
                + 0.045 * math.sin(2.0 * math.pi * (freq * 2.0) * dt) * math.exp(-dt * 10.0)
                + 0.015 * math.sin(2.0 * math.pi * (freq * 3.0) * dt) * math.exp(-dt * 15.0)
            )
            samples[i] += tone * env

    # Subtle bright top melody sparkle on beat 1 & 3
    sparkle_dur = int(0.55 * sr)
    melody_notes = [659.25, 783.99, 783.99, 659.25, 880.00, 783.99, 698.46, 659.25]
    for m_idx in range(num_eighths // 4):
        freq = melody_notes[m_idx % len(melody_notes)]
        start_i = m_idx * 4 * eighth_samples
        end_i = min(total_samples, start_i + sparkle_dur)
        for i in range(start_i, end_i):
            dt = (i - start_i) / float(sr)
            env = min(1.0, dt / 0.01) * math.exp(-dt * 5.2)
            samples[i] += (
                0.08 * math.sin(2.0 * math.pi * freq * dt)
                + 0.02 * math.sin(2.0 * math.pi * (freq * 2.0) * dt) * math.exp(-dt * 12.0)
            ) * env

    # Normalize cleanly to ~ -15 dBFS peak (~0.178) with smooth loop boundary fade (20ms)
    peak = max((abs(s) for s in samples), default=1.0)
    scale = (0.28 / peak) if peak > 0 else 1.0
    fade_n = min(int(0.02 * sr), total_samples // 8)
    for i in range(total_samples):
        s = samples[i] * scale
        if i < fade_n:
            s *= i / float(fade_n)
        elif i >= total_samples - fade_n:
            s *= (total_samples - 1 - i) / float(fade_n)
        samples[i] = s

    return _write_mono_wav(output_path, samples, sample_rate=sr)


def synthesize_se_wav(output_path: Path, cue_type: str) -> float:
    """Synthesize subtle, clean documentary sound effects (chapter, zoom, chart, emphasis)."""
    sr = SAMPLE_RATE
    cue = (cue_type or "emphasis").strip().lower()

    if cue == "chapter":
        # Warm ascending two-tone marimba chime (C5 -> G5)
        dur = 0.50
        n = int(dur * sr)
        samples = [0.0] * n
        notes = [(0.0, 523.25), (0.11, 783.99)]
        for offset_s, freq in notes:
            start_i = int(offset_s * sr)
            for i in range(start_i, n):
                dt = (i - start_i) / float(sr)
                env = min(1.0, dt / 0.006) * math.exp(-dt * 7.5)
                samples[i] += (
                    0.34 * math.sin(2.0 * math.pi * freq * dt)
                    + 0.09 * math.sin(2.0 * math.pi * freq * 2.0 * dt) * math.exp(-dt * 14.0)
                ) * env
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
) -> dict[str, Any] | None:
    """Query Wikimedia Commons for a commercial-use compatible audio file."""
    headers = {"User-Agent": user_agent}
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": f"{query} filetype:audio",
        "gsrnamespace": 6,
        "gsrlimit": 10,
        "prop": "imageinfo",
        "iiprop": "url|extmetadata|mime|size|mediatype",
    }
    resp = requests.get(api_url, params=params, headers=headers, timeout=timeout_sec)
    resp.raise_for_status()
    pages = resp.json().get("query", {}).get("pages", {})
    if not pages:
        return None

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
        return {
            "source_platform": "Wikimedia Commons",
            "title": title,
            "page_url": page_url,
            "download_url": download_url,
            "author": artist,
            "license": license_short,
            "mime": mime,
            "duration_sec": duration,
            "attribution_text": f"音源: {title} / {artist} / Wikimedia Commons ({license_short})",
        }
    return None


def search_freesound_audio(
    query: str,
    api_key: str,
    timeout_sec: int = 20,
    min_duration_sec: float = 0.0,
    max_duration_sec: float = 600.0,
    used_urls: set[str] | None = None,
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
            "fields": "id,name,username,license,url,previews,duration",
            "page_size": 8,
        },
        timeout=timeout_sec,
    )
    resp.raise_for_status()
    for item in resp.json().get("results") or []:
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
        short_lic = "CC0" if "zero" in lic.lower() or "cc0" in lic.lower() else "CC BY"
        return {
            "source_platform": "Freesound",
            "title": title,
            "page_url": page_url,
            "download_url": download_url,
            "author": author,
            "license": short_lic,
            "mime": "audio/mpeg",
            "duration_sec": float(item.get("duration") or 0.0),
            "attribution_text": f"音源: {title} / {author} / Freesound ({short_lic})",
        }
    return None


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


def _fetch_single_audio_role(
    *,
    role: str,
    cue_type: str,
    queries: list[str],
    assets_audio_dir: Path,
    cache_dir: Path | None,
    assets_config: dict[str, Any],
    enable_network_fetch: bool,
    min_duration_sec: float,
    max_duration_sec: float,
    used_urls: set[str],
    ffmpeg_executable: str | None,
    ffprobe_executable: str | None,
) -> dict[str, Any]:
    retrieved_today = datetime.now(JST).strftime("%Y-%m-%d")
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
                        )
                    elif source == "freesound" and freesound_key:
                        candidate = search_freesound_audio(
                            query=query,
                            api_key=freesound_key,
                            timeout_sec=timeout_sec,
                            min_duration_sec=min_duration_sec,
                            max_duration_sec=max_duration_sec,
                            used_urls=used_urls,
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
                        target_stem=assets_audio_dir / role,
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
                        "local_path": f"04_assets/audio/{out_path.name}",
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

    # Offline / fallback procedural synthesis
    fallback_path = assets_audio_dir / f"{role}.wav"
    if cue_type == "bgm":
        dur = synthesize_bright_bgm_wav(fallback_path, duration_sec=16.0)
        title = "Bright Intellectual Documentary Arpeggio (Loop)"
        attr = "BGM: ローカル合成音源（明朗知性ドキュメンタリー調・商用利用可）"
    else:
        dur = synthesize_se_wav(fallback_path, cue_type=cue_type)
        title = f"Documentary SE ({cue_type})"
        attr = f"効果音({cue_type}): ローカル合成音源（商用利用可）"

    return {
        "role": role,
        "cue_type": cue_type,
        "query": queries[0] if queries else cue_type,
        "local_path": f"04_assets/audio/{fallback_path.name}",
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


def fetch_audio_assets(
    assets_audio_dir: Path,
    assets_config: dict[str, Any],
    *,
    enable_network_fetch: bool = True,
    ffmpeg_executable: str | None = None,
    ffprobe_executable: str | None = None,
) -> list[dict[str, Any]]:
    """Fetch commercial-use BGM + SE tracks or generate procedural WAV fallbacks."""
    audio_cfg = assets_config.get("audio", {})
    if not audio_cfg.get("enabled", True):
        return []

    assets_audio_dir.mkdir(parents=True, exist_ok=True)
    effective_network = bool(enable_network_fetch and audio_cfg.get("enable_network_fetch", True))
    cache_cfg = audio_cfg.get("cache_dir")
    cache_dir = Path(cache_cfg) if cache_cfg else None
    used_urls: set[str] = set()
    records: list[dict[str, Any]] = []

    bgm_cfg = audio_cfg.get("bgm", {})
    bgm_queries = list(
        bgm_cfg.get("queries")
        or ["bright acoustic documentary background music instrumental", "pleasant piano instrumental"]
    )
    records.append(
        _fetch_single_audio_role(
            role="bgm",
            cue_type="bgm",
            queries=bgm_queries,
            assets_audio_dir=assets_audio_dir,
            cache_dir=cache_dir,
            assets_config=assets_config,
            enable_network_fetch=effective_network,
            min_duration_sec=float(bgm_cfg.get("min_duration_sec", 25.0)),
            max_duration_sec=float(bgm_cfg.get("max_duration_sec", 600.0)),
            used_urls=used_urls,
            ffmpeg_executable=ffmpeg_executable,
            ffprobe_executable=ffprobe_executable,
        )
    )

    se_cfg = audio_cfg.get("se", {})
    default_se_queries = {
        "chapter": ["soft wooden chime bell", "marimba chime notification"],
        "zoom": ["soft whoosh air transition", "gentle swoosh sound"],
        "chart": ["soft wooden pop click", "light marimba note"],
        "emphasis": ["bright soft bell ding", "gentle chime ping"],
    }
    for cue_type, def_queries in default_se_queries.items():
        cue_queries = list((se_cfg.get(cue_type) or {}).get("queries") or def_queries)
        records.append(
            _fetch_single_audio_role(
                role=f"se_{cue_type}",
                cue_type=cue_type,
                queries=cue_queries,
                assets_audio_dir=assets_audio_dir,
                cache_dir=cache_dir,
                assets_config=assets_config,
                enable_network_fetch=effective_network,
                min_duration_sec=0.1,
                max_duration_sec=8.0,
                used_urls=used_urls,
                ffmpeg_executable=ffmpeg_executable,
                ffprobe_executable=ffprobe_executable,
            )
        )

    return records
