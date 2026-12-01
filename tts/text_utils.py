"""Shared Japanese narration sentence splitting and prosody classification utilities."""

from __future__ import annotations

import re


def split_japanese_sentences(text: str) -> list[str]:
    """Split Japanese narration cleanly on sentence-ending punctuation while keeping delimiters."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    parts = re.split(r"(?<=[。！？!?])", cleaned)
    sentences = [part.strip() for part in parts if part and part.strip()]
    merged: list[str] = []
    for seg in sentences:
        if merged and re.fullmatch(r"[。！？!?」』）\)]+", seg):
            merged[-1] += seg
        else:
            merged.append(seg)
    return merged or [cleaned]


def classify_sentence_kind(sentence: str, is_last: bool) -> str:
    """Classify a Japanese sentence as 'question', 'concluding', or 'normal'."""
    stripped = sentence.strip()
    is_question = (
        stripped.endswith("？")
        or stripped.endswith("?")
        or "でしょうか" in stripped
        or "ますか。" in stripped
    )
    if is_question:
        return "question"
    is_concluding = (
        "こうして、" in stripped
        or "このように、" in stripped
        or "形づくられ" in stripped
        or "成り立ち" in stripped
        or "物語っています" in stripped
        or "残されています" in stripped
        or (is_last and stripped.endswith(("ます。", "でした。", "でしょう。")))
    )
    if is_concluding:
        return "concluding"
    return "normal"


DEFAULT_PAUSE_RULES: dict[str, int | float] = {
    "sentence_pause_ms": 360,  # between ordinary sentences (a breath)
    "question_pause_ms": 640,  # after a question: let the viewer think
    "concluding_pause_ms": 520,
    "short_sentence_chars": 12,  # 「ところが、違いました。」 short punch lines get a beat after them
    "short_sentence_pause_ms": 480,
    "punchline_hold_ms": 760,  # aha_reveal / twist: hold BEFORE the last sentence (溜め)
    "beat_pause_scale": {"cold_open": 1.0, "aha_reveal": 1.12, "twist": 1.1, "viewer_question": 1.15, "conclusion": 1.12},
}


def plan_sentence_pauses(
    sentences: list[str],
    beat: str = "",
    rules: dict | None = None,
) -> list[tuple[int, str]]:
    """(pause_ms after the sentence, kind) for each sentence of one scene.

    Rhythm design for documentary narration: a breath between sentences, longer after questions
    and short punch lines, and — for ``aha_reveal`` / ``twist`` scenes — a held beat right before
    the final (revealing) sentence. The last sentence gets 0 (scene padding handles the gap).
    """
    r = {**DEFAULT_PAUSE_RULES, **(rules or {})}
    scale_map = r.get("beat_pause_scale") or {}
    scale = float(scale_map.get(beat, 1.0)) if isinstance(scale_map, dict) else 1.0
    out: list[tuple[int, str]] = []
    n = len(sentences)
    for idx, sentence in enumerate(sentences):
        kind = classify_sentence_kind(sentence, is_last=(idx == n - 1))
        if idx == n - 1:
            out.append((0, kind))
            continue
        if kind == "question":
            pause = float(r["question_pause_ms"])
        elif kind == "concluding":
            pause = float(r["concluding_pause_ms"])
        elif len(re.sub(r"[。！？!?、」』\s]", "", sentence)) <= int(r["short_sentence_chars"]):
            pause = float(r["short_sentence_pause_ms"])
        else:
            pause = float(r["sentence_pause_ms"])
        if beat in {"aha_reveal", "twist"} and idx == n - 2 and n >= 2:
            pause = max(pause, float(r["punchline_hold_ms"]))
        out.append((int(round(pause * scale)), kind))
    return out
