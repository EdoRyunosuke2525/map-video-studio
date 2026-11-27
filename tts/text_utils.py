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
        "この土地の理由" in stripped
        or "それが、" in stripped
        or (is_last and stripped.endswith("ます。"))
    )
    if is_concluding:
        return "concluding"
    return "normal"
