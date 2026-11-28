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
_IGNORED_CHARS = set(" \t\r\n「」『』（）()【】[]・…—")
_UNIT_CHARS = set("万億千百kmｍ年人歳回倍円度")


def estimate_spoken_weight(text: str) -> float:
    """Estimate relative spoken duration weight for a Japanese subtitle line."""
    clean = (text or "").strip()
    if not clean:
        return 1.0

    weight = 0.0
    prev_is_digit = False
    for ch in clean:
        code = ord(ch)
        is_digit = ("0" <= ch <= "9") or ("０" <= ch <= "９")
        if ch in _PAUSE_STRONG:
            weight += 3.4
        elif ch in _PAUSE_COMMA:
            weight += 1.9
        elif ch in _IGNORED_CHARS:
            prev_is_digit = False
            continue
        elif ch in _SMALL_KANA:
            weight += 0.4
        elif ch == "ー":
            weight += 0.9
        elif is_digit:
            weight += 2.1
        elif prev_is_digit and ch in _UNIT_CHARS:
            weight += 2.2
        elif ("A" <= ch <= "Z") or ("a" <= ch <= "z"):
            weight += 1.25
        elif 0x4E00 <= code <= 0x9FFF:  # CJK Unified Ideographs (Kanji, often ~2 morae)
            weight += 1.95
        elif (0x3040 <= code <= 0x309F) or (0x30A0 <= code <= 0x30FF):  # Hiragana / Katakana
            weight += 1.0
        else:
            weight += 1.0
        prev_is_digit = is_digit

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

    sorted_rms = sorted(rms_list)
    p95_rms = sorted_rms[int(0.95 * (len(sorted_rms) - 1))]
    threshold = max(0.0025, min(peak_rms * 0.05, p95_rms * 0.065))
    active_indices = [idx for idx, r in enumerate(rms_list) if r >= threshold]
    if not active_indices:
        return {"duration_sec": total_sec, "speech_start_sec": 0.0, "speech_end_sec": total_sec, "pauses": []}

    win_sec = step_samples / float(framerate)
    speech_start_sec = max(0.0, active_indices[0] * win_sec - 0.02)
    speech_end_sec = min(total_sec, (active_indices[-1] + 1) * win_sec + 0.06)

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
    return re.sub(r"[\s　。、！？!?,.，．「」『』（）()【】\[\]・…—①②③④⑤⑥⑦⑧⑨⑩]+", "", text or "")


def _extract_anchor_tokens(text: str) -> set[str]:
    clean = re.sub(r"[①②③④⑤⑥⑦⑧⑨⑩\s　]+", "", text or "")
    nums = set(re.findall(r"[0-9０-９.]+", clean))
    kanji = set(re.findall(r"[\u4e00-\u9fff]{2,}", clean))
    return nums | kanji


def _text_similarity_score(group_text: str, seg_text: str) -> float:
    """Measure overlap between a condensed subtitle group and a spoken TTS sentence."""
    g = _strip_for_match(group_text)
    s = _strip_for_match(seg_text)
    if not g or not s:
        return 0.0

    # 1. Character bigram Dice coefficient
    g_bi = {g[i : i + 2] for i in range(max(1, len(g) - 1))} if len(g) >= 2 else {g}
    s_bi = {s[i : i + 2] for i in range(max(1, len(s) - 1))} if len(s) >= 2 else {s}
    bigram_dice = (2.0 * len(g_bi & s_bi)) / float(max(1, len(g_bi) + len(s_bi)))

    # 2. Numeric & multi-kanji anchor recall
    g_toks = _extract_anchor_tokens(group_text)
    s_toks = _extract_anchor_tokens(seg_text)
    if g_toks:
        hits = sum(1 for tok in g_toks if tok in s_toks or tok in s)
        anchor_recall = hits / float(len(g_toks))
    else:
        anchor_recall = bigram_dice

    # 3. Edge bonuses (start/end correspondence)
    edge_bonus = 0.0
    if len(g) >= 2 and len(s) >= 2 and g[:2] in s[:6]:
        edge_bonus += 0.12
    if len(g) >= 2 and len(s) >= 2 and g[-2:] in s[-8:]:
        edge_bonus += 0.08

    return 0.55 * bigram_dice + 0.45 * anchor_recall + edge_bonus


def _split_window_across_lines(
    group_lines: list[str],
    t0: float,
    t1: float,
    detected_pauses: list[float] | None = None,
) -> list[tuple[float, float]]:
    """Distribute a spoken segment window [t0, t1] smoothly across 1..K subtitle lines."""
    span = max(0.08 * len(group_lines), t1 - t0)
    eff_t1 = t0 + span
    if len(group_lines) == 1:
        return [(t0, eff_t1)]

    weights = [estimate_spoken_weight(ln) for ln in group_lines]
    total_w = max(1.0, sum(weights))
    bounds: list[float] = [t0]
    cum_w = 0.0
    pauses_in_seg = [p for p in (detected_pauses or []) if t0 + 0.15 < p < eff_t1 - 0.15]

    for idx, w in enumerate(weights[:-1]):
        cum_w += w
        raw_t = t0 + span * (cum_w / total_w)
        tail = group_lines[idx][-1:] if group_lines[idx] else ""
        if pauses_in_seg and (tail in _PAUSE_STRONG or tail in _PAUSE_COMMA or len(group_lines[idx]) >= 12):
            nearest = min(pauses_in_seg, key=lambda p: abs(p - raw_t))
            if abs(nearest - raw_t) <= 0.28 and nearest > bounds[-1] + 0.14:
                raw_t = nearest
        remaining = len(group_lines) - 1 - idx
        min_next = bounds[-1] + 0.10
        max_next = eff_t1 - 0.10 * remaining
        bounds.append(max(min_next, min(max_next, raw_t)))
    bounds.append(eff_t1)

    return [(bounds[i], bounds[i + 1]) for i in range(len(group_lines))]


def _align_lines_to_segment_timings(
    lines: list[str],
    segment_timings: list[dict[str, Any]],
    *,
    audio_duration_sec: float | None = None,
    detected_pauses: list[float] | None = None,
) -> list[tuple[float, float]] | None:
    """Map subtitle lines onto spoken TTS segment windows via monotonic DP + mora weighting."""
    if not lines or not segment_timings:
        return None

    clean_segs: list[tuple[str, float, float]] = []
    for seg in segment_timings:
        s_txt = str(seg.get("text") or "").strip()
        s0 = float(seg.get("start_sec", 0.0))
        s1 = max(s0 + 0.05, float(seg.get("end_sec", s0 + 0.05)))
        clean_segs.append((s_txt, s0, s1))
    if not clean_segs:
        return None

    # Rescale segment timings when measured audio file duration differs slightly (e.g. MP3 encode drift)
    last_seg_end = clean_segs[-1][2]
    if audio_duration_sec is not None and audio_duration_sec > 0.1 and last_seg_end > 0.1:
        if abs(audio_duration_sec - last_seg_end) > 0.03:
            scale = audio_duration_sec / last_seg_end
            clean_segs = [(txt, s0 * scale, s1 * scale) for txt, s0, s1 in clean_segs]

    m = len(lines)
    n = len(clean_segs)

    # Exact 1-to-1 fast path
    if m == n:
        return [(s0, s1) for _, s0, s1 in clean_segs]

    line_weights = [estimate_spoken_weight(ln) for ln in lines]
    total_line_w = max(1.0, sum(line_weights))
    seg_durs = [max(0.05, s1 - s0) for _, s0, s1 in clean_segs]
    total_seg_dur = max(0.1, sum(seg_durs))

    # M > N: partition M subtitle lines into N contiguous non-empty groups matching the N spoken segments
    if m > n:
        neg_inf = float("-inf")
        dp: list[list[float]] = [[neg_inf] * (m + 1) for _ in range(n + 1)]
        back: list[list[int]] = [[-1] * (m + 1) for _ in range(n + 1)]
        dp[0][0] = 0.0

        for j in range(1, n + 1):
            seg_txt, _, _ = clean_segs[j - 1]
            seg_frac = seg_durs[j - 1] / total_seg_dur
            min_end = j
            max_end = m - (n - j)
            for k in range(min_end, max_end + 1):
                min_start = j - 1
                max_start = k - 1
                for i in range(min_start, max_start + 1):
                    if dp[j - 1][i] == neg_inf:
                        continue
                    grp_txt = "".join(lines[i:k])
                    sim = _text_similarity_score(grp_txt, seg_txt)
                    grp_frac = sum(line_weights[i:k]) / total_line_w
                    dur_pen = abs(grp_frac - seg_frac) * 0.45
                    score = dp[j - 1][i] + sim - dur_pen
                    if score > dp[j][k]:
                        dp[j][k] = score
                        back[j][k] = i

        # Reconstruct partitions
        groups: list[tuple[int, int]] = []
        cur = m
        for j in range(n, 0, -1):
            prev = back[j][cur]
            if prev < 0:
                return None
            groups.append((prev, cur))
            cur = prev
        groups.reverse()

        windows: list[tuple[float, float]] = []
        for (i, k), (_, s0, s1) in zip(groups, clean_segs):
            windows.extend(_split_window_across_lines(lines[i:k], s0, s1, detected_pauses=detected_pauses))
        return windows

    # M < N: partition N spoken segments into M contiguous non-empty groups matching the M subtitle lines
    neg_inf = float("-inf")
    dp_sm: list[list[float]] = [[neg_inf] * (n + 1) for _ in range(m + 1)]
    back_sm: list[list[int]] = [[-1] * (n + 1) for _ in range(m + 1)]
    dp_sm[0][0] = 0.0

    for i in range(1, m + 1):
        l_frac = line_weights[i - 1] / total_line_w
        min_end = i
        max_end = n - (m - i)
        for k in range(min_end, max_end + 1):
            for s_idx in range(i - 1, k):
                if dp_sm[i - 1][s_idx] == neg_inf:
                    continue
                seg_grp_txt = "".join(clean_segs[x][0] for x in range(s_idx, k))
                sim = _text_similarity_score(lines[i - 1], seg_grp_txt)
                dur_frac = sum(seg_durs[s_idx:k]) / total_seg_dur
                score = dp_sm[i - 1][s_idx] + sim - abs(l_frac - dur_frac) * 0.45
                if score > dp_sm[i][k]:
                    dp_sm[i][k] = score
                    back_sm[i][k] = s_idx

    seg_groups: list[tuple[int, int]] = []
    cur_s = n
    for i in range(m, 0, -1):
        prev_s = back_sm[i][cur_s]
        if prev_s < 0:
            return None
        seg_groups.append((prev_s, cur_s))
        cur_s = prev_s
    seg_groups.reverse()

    return [(clean_segs[a][1], clean_segs[b - 1][2]) for a, b in seg_groups]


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
    trailing_hold_frames: int = 0,
) -> list[dict[str, Any]]:
    """Produce frame-accurate subtitle chunks synced to actual audio playback & speech pauses."""
    lines = normalize_subtitle_lines(subtitle_lines, max_chars=max_line_chars)
    if not lines:
        return []

    effective_audio_frames = max(
        1,
        int(audio_frames),
        math.ceil(max(0.0, float(audio_duration_sec)) * fps),
    )
    max_end_frame = start_offset_frames + effective_audio_frames + max(0, int(trailing_hold_frames))
    env = detect_wav_speech_envelope(audio_path) if audio_path is not None else None
    detected_pauses: list[float] = list(env["pauses"]) if env else []

    # 1. Exact TTS segment timing alignment (handles 1:1 and M:N sentence-to-subtitle mapping)
    if segment_timings:
        seg_windows = _align_lines_to_segment_timings(
            lines,
            segment_timings,
            audio_duration_sec=audio_duration_sec,
            detected_pauses=detected_pauses,
        )
        if seg_windows and len(seg_windows) == len(lines):
            chunks: list[dict[str, Any]] = []
            cursor = start_offset_frames
            for idx, (line, (t0, t1)) in enumerate(zip(lines, seg_windows)):
                if idx == 0:
                    lead_frames = int(round(t0 * fps)) if t0 > 0.15 else 0
                    chunk_start = max(start_offset_frames, start_offset_frames + lead_frames)
                else:
                    chunk_start = max(cursor, start_offset_frames + int(round(t0 * fps)))
                if idx == len(lines) - 1:
                    chunk_end = max(chunk_start + 1, max_end_frame)
                else:
                    next_t0 = seg_windows[idx + 1][0]
                    gap_sec = next_t0 - t1
                    if gap_sec <= 0.45:
                        # Bridge normal inter-sentence pauses smoothly so subtitles never flicker off
                        effective_end_sec = next_t0
                    else:
                        # Linger briefly into longer pauses without crossing the pause boundary
                        effective_end_sec = min(next_t0 - 0.05, t1 + min(0.14, gap_sec * 0.35))
                    remaining_lines = len(lines) - 1 - idx
                    chunk_end = max(
                        chunk_start + 1,
                        min(
                            max_end_frame - remaining_lines,
                            start_offset_frames + int(round(effective_end_sec * fps)),
                        ),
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
    speech_start_sec = float(env["speech_start_sec"]) if env else 0.0
    speech_end_sec = float(env["speech_end_sec"]) if env else max(0.2, float(audio_duration_sec))
    if speech_end_sec <= speech_start_sec + 0.15:
        speech_start_sec = 0.0
        speech_end_sec = max(0.2, float(audio_duration_sec))
    else:
        speech_end_sec = max(speech_end_sec, max(0.2, float(audio_duration_sec) - 0.12))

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
        remaining = len(lines) - 1 - idx
        boundary_secs.append(
            max(boundary_secs[-1] + 0.12, min(speech_end_sec - 0.12 * remaining, raw_t))
        )
    boundary_secs.append(speech_end_sec)

    chunks = []
    start_f_lead = start_offset_frames + (int(round(boundary_secs[0] * fps)) if boundary_secs[0] > 0.15 else 0)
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
