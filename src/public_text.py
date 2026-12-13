"""Guards for viewer-facing text (descriptions, pinned comments, Shorts copy).

Plan-stage fields such as ``theme.hook_paradox`` are written before fact-checking and the LLM
often appends production notes to them, e.g.
「（人口数値は企画メモ値。台本段階で2025年国勢調査確定値・速報値と照合。…）」 or
「（2020年国勢調査。2025年確定値が揃えば差し替え）」. Measured on 2026-12-13: these notes were
published verbatim in the first lines of four YouTube descriptions (津vs四日市, 静岡vs浜松,
宮崎の新幹線, …). Everything that reaches YouTube goes through :func:`strip_editorial_notes`.
"""

from __future__ import annotations

import re

# Words that only appear in notes addressed to the production team, never in viewer copy.
EDITORIAL_NOTE_TERMS: tuple[str, ...] = (
    "企画メモ",
    "企画段階",
    "企画値",
    "台本段階",
    "台本とサムネ",
    "台本作成時",
    "脚本前",
    "脚本化",
    "照合",
    "要確認",
    "要検証",
    "未検証",
    "検証していません",
    "確定する",
    "確定させる",
    "確定値が揃",
    "差し替え",
    "差替",
    "暫定値",
    "仮置き",
    "記憶に基づく",
    "記憶ベース",
    "私が把握",
    "タイトル案",
    "サムネ案",
    "同一基準・同一年",
    "可能性があり",
    "TODO",
    "TBD",
)

_NOTE_RE = re.compile("|".join(re.escape(t) for t in EDITORIAL_NOTE_TERMS))
_PAREN_RE = re.compile(r"[（(][^（）()]*[）)]")
_SENTENCE_RE = re.compile(r"[^。！？!?]*[。！？!?]?")


def has_editorial_note(text: str) -> bool:
    return bool(_NOTE_RE.search(text or ""))


def strip_editorial_notes(text: str) -> str:
    """Remove production notes: first parentheticals containing a note term, then whole
    sentences containing one. Viewer copy without notes is returned unchanged (whitespace
    collapsed)."""
    s = " ".join((text or "").split())
    if not s or not _NOTE_RE.search(s):
        return s
    prev = None
    while prev != s:  # nested parentheses are removed inside-out
        prev = s
        s = _PAREN_RE.sub(lambda m: "" if _NOTE_RE.search(m.group(0)) else m.group(0), s)
    kept = [seg for seg in _SENTENCE_RE.findall(s) if seg.strip() and not _NOTE_RE.search(seg)]
    return " ".join("".join(kept).split()).strip()
