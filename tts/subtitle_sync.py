"""High-precision subtitle-to-audio alignment using TTS segments, WAV speech envelope, and mora weights."""

from __future__ import annotations

import math
import re
import struct
import wave
from pathlib import Path
from typing import Any

_SMALL_KANA = set("ゃゅょっぁぃぅぇぉゎャュョッァィゥェォヮヵヶ")
_PAUSE_STRONG = set("。！？!?")
_PAUSE_COMMA = set("、,，")
_IGNORED_CHARS = set(" \t\r\n「」『』（）()【】[]・…—ー")


def estimate_spoken_weight(text: str) -> float:
    """Estimate relative spoken duration weight for a Japanese subtitle line."""
    clean = (text or "").strip()
    if not clean:
        return 1.0

    weight = 0.0
    for ch in clean:
        code = ord(ch)
        if ch in _PAUSE_STRONG:
            weight += 3.0
        elif ch in _PAUSE_COMMA:
            weight += 1.6
        elif ch in _IGNORED_CHARS:
            continue
        elif ch in _SMALL_KANA:
            weight += 0.35
        elif ch == "ー":
            weight += 0.85
        elif "0" <= ch <= "9" or "０" <= ch <= "９":
            weight += 1.9
        elif ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
            weight += 1.2
        elif 0x4E00 <= code <= 0x9FFF:  # CJK Unified Ideographs (Kanji, often ~2 morae)
            weight += 1.85
        elif (0x3040 <= code <= 0x309F) or (0x30A0 <= code <= 0x30FF):  # Hiragana / Katakana
            weight += 1.0
        else:
            weight += 1.0

    return max(1.0, weight)


def normalize_subtitle_lines(subtitle_lines: list[str], max_chars: int = 30) -> list[str]:
    """Split overly long subtitle lines cleanly at punctuation without changing well-sized lines."""
    out: list[str] = []
    for raw in subtitle_lines:
        line = " ".join((raw or "").split()).strip()
        if not line:
            continue
        if len(line) <= max_chars:
            out.append(line)
            continue

        # Split at sentence end first, then commas if still long
        parts = [p.strip() for p in re.split(r"(?<=[。！？!?])", line) if p.strip()]
        for part in parts:
            if len(part) <= max_chars:
                out.append(part)
                continue
            sub_parts = [sp.strip() for sp in re.split(r"(?<=[、,])", part) if sp.strip()]
            buf = ""
            for sp in sub_parts:
                if not buf:
                    buf = sp
                elif len(buf) + len(sp) <= max_chars:
                    buf += sp
                else:
                    out.append(buf)
                    buf = sp
            if buf:
                if len(buf) <= max_chars + 4:
                    out.append(buf)
                else:
                    mid = len(buf) // 2
                    out.append(buf[:mid].strip())
                    if buf[mid:].strip():
                        out.append(buf[mid:].strip())
    return out


def detect_wav_speech_envelope(
    wav_path: Path,
    *,
    frame_ms: float = 20.0,
    min_silence_sec: float = 0.16,
) -> dict[str, Any] | None:
    """Inspect a PCM WAV file to locate active speech start/end and internal pause midpoints."""
    if not wav_path.is_file() or wav_path.suffix.lower() != ".wav":
        return None
    try:
        with wave.open(str(wav_path), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            if framerate <= 0 or nframes <= 0 or sampwidth != 2:
                return None
            raw = wf.readframes(nframes)
    except Exception:  # noqa: BLE001
        return None

    total_sec = nframes / float(framerate)
    win_samples = max(1, int(round(framerate * (frame_ms / 1000.0))))
    step_samples = win_samples
    total_samples = len(raw) // (2 * max(1, nchannels))
    if total_samples < win_samples:
        return {"duration_sec": total_sec, "speech_start_sec": 0.0, "speech_end_sec": total_sec, "pauses": []}

    rms_list: list[float] = []
    for start in range(0, total_samples, step_samples):
        end = min(total_samples, start + win_samples)
        byte_start = start * nchannels * 2
        byte_end = end * nchannels * 2
        chunk = raw[byte_start:byte_end]
        count = len(chunk) // 2
        if count <= 0:
            break
        vals = struct.unpack(f"<{count}h", chunk)
        if nchannels > 1:
            mono = [
                sum(vals[i + c] for c in range(nchannels)) / float(nchannels)
                for i in range(0, len(vals) - nchannels + 1, nchannels)
            ]
        else:
            mono = vals
        if not mono:
            rms_list.append(0.0)
            continue
        mean_sq = sum(v * v for v in mono) / float(len(mono))
        rms_list.append((mean_sq ** 0.5) / 32768.0)

    if not rms_list:
        return {"duration_sec": total_sec, "speech_start_sec": 0.0, "speech_end_sec": total_sec, "pauses": []}

    peak_rms = max(rms_list)
    if peak_rms <= 1e-4:
        return {"duration_sec": total_sec, "speech_start_sec": 0.0, "speech_end_sec": total_sec, "pauses": []}

    threshold = max(0.004, peak_rms * 0.075)
    active_indices = [idx for idx, r in enumerate(rms_list) if r >= threshold]
    if not active_indices:
        return {"duration_sec": total_sec, "speech_start_sec": 0.0, "speech_end_sec": total_sec, "pauses": []}

    win_sec = step_samples / float(framerate)
    speech_start_sec = max(0.0, active_indices[0] * win_sec - 0.02)
    speech_end_sec = min(total_sec, (active_indices[-1] + 1) * win_sec + 0.03)

    pauses: list[float] = []
    min_silence_bins = max(2, int(round(min_silence_sec / win_sec)))
    run_start: int | None = None
    for idx in range(active_indices[0], active_indices[-1] + 1):
        if rms_list[idx] < threshold:
            if run_start is None:
                run_start = idx
        else:
            if run_start is not None and (idx - run_start) >= min_silence_bins:
                mid_bin = (run_start + idx) / 2.0
                pauses.append(round(mid_bin * win_sec, 3))
            run_start = None

    return {
        "duration_sec": round(total_sec, 3),
        "speech_start_sec": round(speech_start_sec, 3),
        "speech_end_sec": round(speech_end_sec, 3),
        "pauses": pauses,
    }


def _strip_for_match(text: str) -> str:
    return re.sub(r"[\s　]+", "", text or "")


def _align_lines_to_segment_timings(
    lines: list[str],
    segment_timings: list[dict[str, Any]],
) -> list[tuple[float, float]] | None:
    """Map arbitrary subtitle lines onto exact TTS sentence segment windows via character spans."""
    if not lines or not segment_timings:
        return None

    # Exact 1-to-1 fast path
    if len(segment_timings) == len(lines):
        return [
            (
                float(seg.get("start_sec", 0.0)),
                max(float(seg.get("start_sec", 0.0)) + 0.05, float(seg.get("end_sec", 0.0))),
            )
            for seg in segment_timings
        ]

    # Build normalized character stream over segment timings
    seg_spans: list[tuple[int, int, float, float]] = []
    seg_concat_parts: list[str] = []
    pos = 0
    for seg in segment_timings:
        s_txt = _strip_for_match(str(seg.get("text") or ""))
        if not s_txt:
            continue
        s_start = float(seg.get("start_sec", 0.0))
        s_end = max(s_start + 0.05, float(seg.get("end_sec", s_start + 0.05)))
        seg_concat_parts.append(s_txt)
        seg_spans.append((pos, pos + len(s_txt), s_start, s_end))
        pos += len(s_txt)

    full_seg_str = "".join(seg_concat_parts)
    if not full_seg_str or not seg_spans:
        return None

    # Map each subtitle line to character interval [line_c0, line_c1] in full_seg_str
    line_char_spans: list[tuple[int, int]] = []
    cursor = 0
    total_chars = len(full_seg_str)
    for idx, line in enumerate(lines):
        clean_l = _strip_for_match(line)
        if not clean_l:
            line_char_spans.append((cursor, min(total_chars, cursor + 1)))
            continue
        found = full_seg_str.find(clean_l, cursor)
        if found == -1 and len(clean_l) >= 4:
            found = full_seg_str.find(clean_l[: min(8, len(clean_l))], cursor)
        if found != -1:
            start_c = found
            end_c = min(total_chars, found + len(clean_l))
        else:
            start_c = cursor
            end_c = min(total_chars, cursor + len(clean_l))
        if idx == len(lines) - 1:
            end_c = total_chars
        line_char_spans.append((start_c, max(start_c + 1, end_c)))
        cursor = max(cursor, end_c)

    def _char_to_sec(char_pos: int, is_end: bool) -> float:
        clamped = max(0, min(total_chars, char_pos))
        for c0, c1, t0, t1 in seg_spans:
            if clamped < c1 or (is_end and clamped <= c1):
                if clamped <= c0:
                    return t0
                # Distribute within this sentence proportionally by mora/char position
                seg_text = full_seg_str[c0:c1]
                prefix = seg_text[: clamped - c0]
                w_all = max(1.0, estimate_spoken_weight(seg_text))
                w_pre = estimate_spoken_weight(prefix) if prefix else 0.0
                frac = max(0.0, min(1.0, w_pre / w_all))
                return t0 + (t1 - t0) * frac
        return seg_spans[-1][3] if is_end else seg_spans[-1][2]

    windows: list[tuple[float, float]] = []
    for idx, (c0, c1) in enumerate(line_char_spans):
        t0 = _char_to_sec(c0, False)
        t1 = _char_to_sec(c1, True)
        if windows and t0 < windows[-1][1]:
            t0 = windows[-1][1]
        if t1 <= t0 + 0.04:
            t1 = t0 + 0.04
        windows.append((t0, t1))

    # Snap final end to last segment end
    last_seg_end = seg_spans[-1][3]
    if windows:
        last_s, _ = windows[-1]
        windows[-1] = (last_s, max(last_s + 0.05, last_seg_end))
    return windows


def align_subtitles_to_audio(
    subtitle_lines: list[str],
    highlight_tokens: list[str],
    *,
    audio_path: Path | None = None,
    audio_duration_sec: float,
    start_offset_frames: int,
    audio_frames: int,
    fps: int = 30,
    segment_timings: list[dict[str, Any]] | None = None,
    max_line_chars: int = 30,
) -> list[dict[str, Any]]:
    """Produce frame-accurate subtitle chunks synced to actual audio playback & speech pauses."""
    lines = normalize_subtitle_lines(subtitle_lines, max_chars=max_line_chars)
    if not lines:
        return []

    max_end_frame = start_offset_frames + max(1, audio_frames)

    # 1. Exact TTS segment timing alignment (handles 1:1 and M:N sentence-to-subtitle mapping)
    if segment_timings:
        seg_windows = _align_lines_to_segment_timings(lines, segment_timings)
        if seg_windows and len(seg_windows) == len(lines):
            chunks: list[dict[str, Any]] = []
            cursor = start_offset_frames
            for idx, (line, (t0, t1)) in enumerate(zip(lines, seg_windows)):
                chunk_start = max(cursor, start_offset_frames + int(round(t0 * fps)))
                if idx == 0:
                    chunk_start = max(start_offset_frames, start_offset_frames + int(round(t0 * fps)))
                if idx == len(lines) - 1:
                    chunk_end = max(chunk_start + 1, max_end_frame)
                else:
                    next_t0 = seg_windows[idx + 1][0]
                    # Hold subtitle cleanly up to midpoint/start of next line (avoid flicker gaps < 4 frames)
                    gap_sec = next_t0 - t1
                    effective_end_sec = next_t0 if gap_sec <= 0.16 else t1
                    chunk_end = max(
                        chunk_start + 1,
                        min(max_end_frame - (len(lines) - 1 - idx), start_offset_frames + int(round(effective_end_sec * fps))),
                    )
                chunks.append(
                    {
                        "text": line,
                        "start_frame": chunk_start,
                        "end_frame": chunk_end,
                        "highlight_tokens": highlight_tokens,
                    }
                )
                cursor = chunk_end
            return chunks

    # 2. Acoustic WAV speech envelope + mora/punctuation weighted alignment
    env = detect_wav_speech_envelope(audio_path) if audio_path is not None else None
    speech_start_sec = float(env["speech_start_sec"]) if env else 0.0
    speech_end_sec = float(env["speech_end_sec"]) if env else max(0.2, float(audio_duration_sec))
    if speech_end_sec <= speech_start_sec + 0.15:
        speech_start_sec = 0.0
        speech_end_sec = max(0.2, float(audio_duration_sec))

    detected_pauses: list[float] = list(env["pauses"]) if env else []
    weights = [estimate_spoken_weight(line) for line in lines]
    total_weight = sum(weights)
    speech_span_sec = max(0.2, speech_end_sec - speech_start_sec)

    # Compute initial cumulative boundary seconds and optionally snap punctuation boundaries to real pauses
    boundary_secs: list[float] = [speech_start_sec]
    cum_w = 0.0
    for idx, w in enumerate(weights[:-1]):
        cum_w += w
        raw_t = speech_start_sec + speech_span_sec * (cum_w / total_weight)
        line_tail = lines[idx][-1:] if lines[idx] else ""
        if detected_pauses and (line_tail in _PAUSE_STRONG or line_tail in _PAUSE_COMMA):
            nearest = min(detected_pauses, key=lambda p: abs(p - raw_t))
            if abs(nearest - raw_t) <= 0.28 and nearest > boundary_secs[-1] + 0.12:
                raw_t = nearest
        boundary_secs.append(max(boundary_secs[-1] + 0.08, min(speech_end_sec - 0.08, raw_t)))
    boundary_secs.append(speech_end_sec)

    chunks = []
    start_f_lead = start_offset_frames + int(round(boundary_secs[0] * fps))
    cursor = max(start_offset_frames, min(max_end_frame - len(lines), start_f_lead))
    for idx, line in enumerate(lines):
        if idx == len(lines) - 1:
            end_frame = max(cursor + 1, max_end_frame)
        else:
            raw_end = start_offset_frames + int(round(boundary_secs[idx + 1] * fps))
            remaining_lines = len(lines) - 1 - idx
            end_frame = max(cursor + 1, min(max_end_frame - remaining_lines, raw_end))
        chunks.append(
            {
                "text": line,
                "start_frame": cursor,
                "end_frame": end_frame,
                "highlight_tokens": highlight_tokens,
            }
        )
        cursor = end_frame
    return chunks
