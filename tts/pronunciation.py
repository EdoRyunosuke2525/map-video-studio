"""Pronunciation (reading) dictionary for TTS-only text normalisation.

On-screen subtitles keep natural kanji (「弘前」), while the text sent to the TTS engine is
rewritten with verified readings (「ひろさき」). Readings come from three layers, later layers
winning on conflicts:

1. `config/pronunciation_dict.yaml` – curated list of easily misread place names, historical
   terms and people (tracked in git, easy to append to by hand)
2. `config/pronunciation_dict.local.yaml` – optional personal additions (gitignored)
3. `reading_overrides` in `02_script.json` – per-video hints generated with the script

Matching is longest-surface-first in a single left-to-right pass, so already replaced kana is
never re-matched, and optional guards prevent false hits inside other words
(e.g. 「大分類」 must not become 「おおいた類」).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

_KANA_RE = re.compile(r"^[ぁ-ゟ゠-ヿー・ 　]+$")
_KANJI_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿々〆ヶ]")
_SENTENCE_PUNCT = set("。！？!?、，,")


@dataclass(frozen=True)
class ReadingEntry:
    surface: str
    reading: str
    source: str = "dictionary"
    kind: str = "other"
    not_before: tuple[str, ...] = ()
    not_after: tuple[str, ...] = ()
    no_kanji_before: bool = False
    no_kanji_after: bool = False
    allow_after: tuple[str, ...] = ()


@dataclass
class AppliedReading:
    surface: str
    reading: str
    source: str
    count: int = 1


@dataclass
class PronunciationResult:
    text: str
    applied: list[AppliedReading] = field(default_factory=list)

    def as_log(self) -> list[dict[str, Any]]:
        return [
            {"surface": a.surface, "reading": a.reading, "source": a.source, "count": a.count}
            for a in self.applied
        ]


def is_kana(text: str) -> bool:
    return bool(_KANA_RE.match((text or "").strip()))


def hiragana_to_katakana(text: str) -> str:
    return "".join(chr(ord(ch) + 0x60) if "ぁ" <= ch <= "ゖ" else ch for ch in text or "")


def _as_tuple(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(v) for v in value if str(v))


def _entry_from_yaml(surface: str, value: Any, *, source: str, kind: str) -> ReadingEntry | None:
    surface = str(surface or "").strip()
    if not surface:
        return None
    if isinstance(value, str):
        reading = value.strip()
        opts: dict[str, Any] = {}
    elif isinstance(value, dict):
        reading = str(value.get("reading") or "").strip()
        opts = value
    else:
        return None
    if not reading or not is_kana(reading) or reading == surface:
        return None
    return ReadingEntry(
        surface=surface,
        reading=reading.replace(" ", "").replace("　", ""),
        source=source,
        kind=str(opts.get("kind") or kind),
        not_before=_as_tuple(opts.get("not_before")),
        not_after=_as_tuple(opts.get("not_after")),
        no_kanji_before=bool(opts.get("no_kanji_before", False)),
        no_kanji_after=bool(opts.get("no_kanji_after", False)),
        allow_after=_as_tuple(opts.get("allow_after")),
    )


def load_dictionary_file(path: Path, source: str = "dictionary") -> list[ReadingEntry]:
    """Load a YAML dictionary. Top-level keys are categories mapping surface → reading|options."""
    if not path or not Path(path).is_file():
        return []
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    entries: list[ReadingEntry] = []
    if not isinstance(data, dict):
        return entries
    for category, mapping in data.items():
        if category in {"version", "description"} or not isinstance(mapping, dict):
            continue
        for surface, value in mapping.items():
            entry = _entry_from_yaml(str(surface), value, source=source, kind=str(category))
            if entry is not None:
                entries.append(entry)
    return entries


_NOUN_OVERRIDE_KINDS = frozenset({"place", "person", "facility", "document", "term"})


def entries_from_script(script_data: dict[str, Any] | None) -> list[ReadingEntry]:
    """Convert `reading_overrides` from 02_script.json into entries (invalid ones are skipped).

    Noun-like overrides containing hiragana は/へ (e.g. 「はりまへいや」「ひろはたちょう」) are
    normalised to katakana so TTS engines never misparse internal は/へ as particles (ワ/エ).
    """
    out: list[ReadingEntry] = []
    for item in (script_data or {}).get("reading_overrides") or []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "other")
        reading = item.get("reading")
        if (
            isinstance(reading, str)
            and kind in _NOUN_OVERRIDE_KINDS
            and ("は" in reading or "へ" in reading)
        ):
            reading = hiragana_to_katakana(reading)
        entry = _entry_from_yaml(
            str(item.get("surface") or ""),
            {"reading": reading},
            source="script",
            kind=kind,
        )
        if entry is not None:
            out.append(entry)
    return out


def merge_entries(*layers: Iterable[ReadingEntry]) -> dict[str, ReadingEntry]:
    """Merge dictionary layers; later layers override earlier ones for the same surface."""
    merged: dict[str, ReadingEntry] = {}
    for layer in layers:
        for entry in layer:
            merged[entry.surface] = entry
    return merged


class PronunciationDictionary:
    """Compiled longest-match reading replacer."""

    def __init__(self, entries: dict[str, ReadingEntry] | Iterable[ReadingEntry]) -> None:
        if not isinstance(entries, dict):
            entries = merge_entries(entries)
        self.entries: dict[str, ReadingEntry] = dict(entries)
        surfaces = sorted(self.entries, key=len, reverse=True)
        self._pattern = re.compile("|".join(re.escape(s) for s in surfaces)) if surfaces else None

    def __len__(self) -> int:
        return len(self.entries)

    def _guard_ok(self, entry: ReadingEntry, text: str, start: int, end: int) -> bool:
        after = text[end:]
        before = text[:start]
        if any(after.startswith(tok) for tok in entry.not_before):
            return False
        if any(before.endswith(tok) for tok in entry.not_after):
            return False
        if (
            entry.no_kanji_before
            and before
            and _KANJI_RE.match(before[-1])
            and not any(before.endswith(tok) for tok in entry.allow_after)
        ):
            return False
        if entry.no_kanji_after and after and _KANJI_RE.match(after[0]):
            return False
        return True

    def apply(self, text: str) -> PronunciationResult:
        """Return TTS text with readings applied (punctuation and sentence count preserved)."""
        if not text or self._pattern is None:
            return PronunciationResult(text=text or "")
        applied: dict[str, AppliedReading] = {}
        out: list[str] = []
        pos = 0
        while pos < len(text):
            match = self._pattern.search(text, pos)
            if match is None:
                break
            start, end = match.span()
            surface = match.group(0)
            entry = self.entries[surface]
            if not self._guard_ok(entry, text, start, end):
                # Try shorter surfaces that start at the same position before giving up.
                replaced = False
                for alt_len in range(len(surface) - 1, 0, -1):
                    alt = text[start : start + alt_len]
                    alt_entry = self.entries.get(alt)
                    if alt_entry and self._guard_ok(alt_entry, text, start, start + alt_len):
                        out.append(text[pos:start])
                        out.append(alt_entry.reading)
                        self._record(applied, alt_entry)
                        pos = start + alt_len
                        replaced = True
                        break
                if not replaced:
                    out.append(text[pos : start + 1])
                    pos = start + 1
                continue
            out.append(text[pos:start])
            out.append(entry.reading)
            self._record(applied, entry)
            pos = end
        out.append(text[pos:])
        return PronunciationResult(text="".join(out), applied=list(applied.values()))

    @staticmethod
    def _record(applied: dict[str, AppliedReading], entry: ReadingEntry) -> None:
        if entry.surface in applied:
            applied[entry.surface].count += 1
        else:
            applied[entry.surface] = AppliedReading(entry.surface, entry.reading, entry.source)


def build_pronunciation_dictionary(
    tts_cfg: dict[str, Any],
    script_data: dict[str, Any] | None,
    resolve_path: Any,
) -> PronunciationDictionary | None:
    """Build the merged dictionary from config (`tts.pronunciation`) + script overrides."""
    pcfg = (tts_cfg or {}).get("pronunciation") or {}
    if not pcfg.get("enabled", True):
        return None
    layers: list[list[ReadingEntry]] = []
    for key, source in (("dictionary_file", "dictionary"), ("local_dictionary_file", "local_dictionary")):
        rel = pcfg.get(key)
        if rel:
            layers.append(load_dictionary_file(resolve_path(rel), source=source))
    if pcfg.get("script_overrides", True):
        layers.append(entries_from_script(script_data))
    return PronunciationDictionary(merge_entries(*layers))


def sentence_signature(text: str) -> list[str]:
    """Punctuation skeleton used to assert substitution never changes pauses/sentence breaks."""
    return [ch for ch in text or "" if ch in _SENTENCE_PUNCT]
