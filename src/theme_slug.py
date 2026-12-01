"""Readable ASCII slugs for Japanese themes (``run_id`` = ``<YYYYMMDD>_<slug>``), zero LLM calls.

``pipeline.py all --theme "なぜ駅が1つもない？ 14万人の街5選"`` used to produce
``20261201_5-1ad0a6`` / ``theme-3b62f5``: the old slugifier kept only ASCII characters and
appended a hash. This module builds ``no-station-towns-5`` deterministically from
``config/slug_dictionary.yaml`` (place romaji + geography keywords, longest match, order of
appearance), the prefecture ``en_name`` data, ``〇選`` → trailing count, ``A vs B`` → ``a-vs-b``
and a kana→romaji fallback for kana words. The result is always ``[a-z0-9-]``, ≤ 40 chars
(Windows path / git branch ``render/<run_id>`` friendly); a short hash is added only when
nothing readable can be derived.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
DICT_PATH = REPO_ROOT / "config" / "slug_dictionary.yaml"
PREF_PATH = REPO_ROOT / "src" / "assets" / "data" / "japan_prefectures.json"
MAX_SLUG_LEN = 40
MAX_PLACES = 3
MAX_KEYWORDS = 2

_KANA = {
    "きゃ": "kya", "きゅ": "kyu", "きょ": "kyo", "しゃ": "sha", "しゅ": "shu", "しょ": "sho", "ちゃ": "cha",
    "ちゅ": "chu", "ちょ": "cho", "にゃ": "nya", "にゅ": "nyu", "にょ": "nyo", "ひゃ": "hya", "ひゅ": "hyu",
    "ひょ": "hyo", "みゃ": "mya", "みゅ": "myu", "みょ": "myo", "りゃ": "rya", "りゅ": "ryu", "りょ": "ryo",
    "ぎゃ": "gya", "ぎゅ": "gyu", "ぎょ": "gyo", "じゃ": "ja", "じゅ": "ju", "じょ": "jo", "びゃ": "bya",
    "びゅ": "byu", "びょ": "byo", "ぴゃ": "pya", "ぴゅ": "pyu", "ぴょ": "pyo",
    "あ": "a", "い": "i", "う": "u", "え": "e", "お": "o", "か": "ka", "き": "ki", "く": "ku", "け": "ke",
    "こ": "ko", "さ": "sa", "し": "shi", "す": "su", "せ": "se", "そ": "so", "た": "ta", "ち": "chi",
    "つ": "tsu", "て": "te", "と": "to", "な": "na", "に": "ni", "ぬ": "nu", "ね": "ne", "の": "no",
    "は": "ha", "ひ": "hi", "ふ": "fu", "へ": "he", "ほ": "ho", "ま": "ma", "み": "mi", "む": "mu",
    "め": "me", "も": "mo", "や": "ya", "ゆ": "yu", "よ": "yo", "ら": "ra", "り": "ri", "る": "ru",
    "れ": "re", "ろ": "ro", "わ": "wa", "を": "o", "ん": "n", "が": "ga", "ぎ": "gi", "ぐ": "gu",
    "げ": "ge", "ご": "go", "ざ": "za", "じ": "ji", "ず": "zu", "ぜ": "ze", "ぞ": "zo", "だ": "da",
    "ぢ": "ji", "づ": "zu", "で": "de", "ど": "do", "ば": "ba", "び": "bi", "ぶ": "bu", "べ": "be",
    "ぼ": "bo", "ぱ": "pa", "ぴ": "pi", "ぷ": "pu", "ぺ": "pe", "ぽ": "po", "ぁ": "a", "ぃ": "i",
    "ぅ": "u", "ぇ": "e", "ぉ": "o", "ゃ": "ya", "ゅ": "yu", "ょ": "yo", "ゔ": "vu",
}
_KATAKANA_RE = re.compile(r"[ァ-ヺー]{3,}")
_HIRAGANA_RE = re.compile(r"[ぁ-ゖ]+")
_LIST_RE = re.compile(r"([0-9０-９]+)\s*選")
_VS_RE = re.compile(r"\s*(?:vs\.?|VS|ＶＳ|Vs|対)\s*")


def _to_hiragana(text: str) -> str:
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in text)


def kana_to_romaji(text: str) -> str:
    """Hepburn-ish romaji for hiragana/katakana (っ doubles, ー is dropped)."""
    s = _to_hiragana(text)
    out: list[str] = []
    i = 0
    double = False
    while i < len(s):
        ch = s[i]
        if ch == "っ":
            double = True
            i += 1
            continue
        if ch == "ー":
            i += 1
            continue
        roma = _KANA.get(s[i:i + 2]) or _KANA.get(ch, "")
        step = 2 if _KANA.get(s[i:i + 2]) else 1
        if double and roma:
            roma = roma[0] + roma
        double = False
        out.append(roma)
        i += step
    return "".join(out)


@lru_cache(maxsize=1)
def _dictionary() -> tuple[dict[str, tuple[str, str]], frozenset[str]]:
    data: dict[str, Any] = {}
    if DICT_PATH.is_file():
        data = yaml.safe_load(DICT_PATH.read_text(encoding="utf-8")) or {}
    entries: dict[str, tuple[str, str]] = {}
    if PREF_PATH.is_file():
        for pref in json.loads(PREF_PATH.read_text(encoding="utf-8")).get("prefectures", []):
            en = str(pref.get("en_name") or "").lower().replace(" ", "-")
            for key in {str(pref.get("name") or ""), re.sub(r"[都府県]$", "", str(pref.get("name") or ""))}:
                if len(key) >= 2 and en:
                    entries[key] = ("place", en)
    for section, kind in (("keywords", "keyword"), ("places", "place")):  # places win on equal keys
        for k, v in (data.get(section) or {}).items():
            entries[str(k)] = (kind, str(v))
    return entries, frozenset(data.get("stop_tokens") or [])


def _tokens(text: str) -> list[tuple[str, str]]:
    """(kind, romaji) in order of appearance; kind = place | keyword | word."""
    entries, _stop = _dictionary()
    keys_by_first: dict[str, list[str]] = {}
    for key in entries:
        keys_by_first.setdefault(key[0], []).append(key)
    for lst in keys_by_first.values():
        lst.sort(key=len, reverse=True)
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(text):
        hit = next((k for k in keys_by_first.get(text[i], []) if text.startswith(k, i)), None)
        if hit:
            out.append(entries[hit])
            i += len(hit)
            continue
        m = _KATAKANA_RE.match(text, i)  # loanwords (カルデラ, ベッドタウン) read well in romaji
        if m:
            out.append(("keyword", kana_to_romaji(m.group(0))))
            i = m.end()
            continue
        m = _HIRAGANA_RE.match(text, i)  # hiragana outside the dictionary is grammar (なぜ, だけ, でも)
        if m:
            i = m.end()
            continue
        m2 = re.match(r"[A-Za-z][A-Za-z]{2,}", text[i:])
        if m2 and m2.group(0).lower() != "vs":
            out.append(("word", m2.group(0).lower()))
            i += len(m2.group(0))
            continue
        i += 1
    return out


def _pick(tokens: list[tuple[str, str]], max_places: int = MAX_PLACES, max_keywords: int = MAX_KEYWORDS) -> list[str]:
    """Places first (where), then the strongest keywords (what) — both in order of appearance."""
    _entries, stop = _dictionary()
    places = _dedupe([v for k, v in tokens if k == "place"])[:max_places]
    others = [v for v in _dedupe([v for k, v in tokens if k != "place"]) if v not in stop and v not in places]
    return places + others[:max_keywords]


def _clean(parts: list[str]) -> str:
    slug = "-".join(p for p in parts if p)
    slug = re.sub(r"[^a-z0-9-]+", "-", slug.lower())
    return re.sub(r"-{2,}", "-", slug).strip("-")


def _dedupe(tokens: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for t in tokens:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def readable_slug(text: str) -> str:
    """Readable ASCII slug for a (Japanese) theme title; never empty."""
    raw = unicodedata.normalize("NFKC", text or "").strip()
    count = None
    m = _LIST_RE.search(raw)
    if m:
        count = str(int(m.group(1)))
    vs_parts = _VS_RE.split(raw, maxsplit=1) if _VS_RE.search(raw) else None
    if vs_parts and len(vs_parts) == 2:
        left = [v for k, v in _tokens(vs_parts[0]) if k == "place"]
        right_tokens = _tokens(vs_parts[1])
        right = [v for k, v in right_tokens if k == "place"]
        if left and right:
            extra = [v for v in _pick(right_tokens, 0, 1) if v not in (left[-1], right[0])]
            tokens = [left[-1], "vs", right[0]] + extra
        else:
            tokens = _pick(_tokens(raw))
    else:
        tokens = _pick(_tokens(raw))
    slug = _clean(tokens)
    while len(slug) > MAX_SLUG_LEN - (len(count) + 1 if count else 0) and len(tokens) > 1:
        tokens = tokens[:-1]
        slug = _clean(tokens)
    slug = slug[: MAX_SLUG_LEN - (len(count) + 1 if count else 0)].strip("-")
    if count:
        slug = f"{slug}-{count}" if slug else f"list-{count}"
    if not slug:
        slug = "theme-" + hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:6]
    return slug


__all__ = ["kana_to_romaji", "readable_slug"]
