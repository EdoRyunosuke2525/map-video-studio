"""Keep the year of a reversal in titles / Shorts copy identical to what the narration says.

Measured on ``20261203_kitakyushu-fukuoka``: the uploaded title said 「1975年に逆転した」 and
Short 1 said 「抜かれた1975年の逆転」, while the narration (s06) says 「逆転は、次の5年で起きます。
1980年、…」 — 1975 is the last year Kitakyushu was still ahead. The title scorer gave the wrong
title 99 points. Copy written by a separate LLM call (thumbnail / Shorts) drifts this way; the
narration is the reviewed source, so the copy follows it.

Only *ranking-reversal* events are checked (逆転 / 抜かれる / 抜く / 上回る / 追い越す): they
carry the hook of the channel's best format and their year is the fact viewers comment on.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Iterable

EVENT = r"(?:逆転|追い抜|抜かれ|抜い|抜く|上回|追い越)"
# A survey / reference year (「2020年国勢調査」「2020年時点」) is not the year of an event.
YEAR = r"(1[6-9]\d{2}|20\d{2})年(?!の?(?:国勢調査|調査|時点|現在|統計|基準|データ))"
_NOT_A_YEAR = r"(?:(?!(?:1[6-9]|20)\d{2}年).)"
# 「1975年に逆転」「1975年の逆転」「1975年、福岡が抜いた」: year right before the event.
_YEAR_THEN_EVENT = re.compile(YEAR + r"(?:に|の|には|頃|ごろ|、)?[^\d。！？!?、]{0,6}?" + EVENT)
# 「逆転は1980年」「抜かれたのは1980年」: event right before the year.
_EVENT_THEN_YEAR = re.compile(EVENT + r"[^\d。！？!?]{0,8}?" + YEAR)
# Narration often states the event first and the year in the next sentence:
# 「逆転は、次の5年で起きます。1980年、福岡市は108万人」.
_EVENT_THEN_YEAR_LOOSE = re.compile(EVENT + _NOT_A_YEAR + r"{0,24}?" + YEAR)


def copy_event_years(text: str) -> list[str]:
    """Years the copy (title / Shorts text) attaches to a reversal event."""
    years = [m.group(1) for m in _YEAR_THEN_EVENT.finditer(text or "")]
    years += [m.group(1) for m in _EVENT_THEN_YEAR.finditer(text or "")]
    return list(dict.fromkeys(years))


def narration_event_years(narration: str) -> Counter[str]:
    """How often each year is tied to a reversal event in the narration."""
    counts: Counter[str] = Counter()
    for pattern in (_YEAR_THEN_EVENT, _EVENT_THEN_YEAR_LOOSE):
        for m in pattern.finditer(narration or ""):
            counts[m.group(1)] += 1
    return counts


def script_narration(script_data: dict[str, Any] | None) -> str:
    scenes = (script_data or {}).get("scenes") or []
    return "\n".join(str(s.get("narration") or "") for s in scenes if isinstance(s, dict))


def _replace_event_year(text: str, wrong: str, right: str) -> str:
    """Swap ``wrong`` → ``right`` only inside the year–event spans (other years stay untouched)."""
    for pattern in (_YEAR_THEN_EVENT, _EVENT_THEN_YEAR):
        text = pattern.sub(
            lambda m: m.group(0).replace(f"{wrong}年", f"{right}年") if m.group(1) == wrong else m.group(0), text
        )
    return text


def reconcile_event_years(text: str, narration: str) -> tuple[str, list[str]]:
    """Rewrite a reversal year that the narration never uses for a reversal.

    Returns (text, notes). The text is changed only when the narration ties exactly one year to
    reversals (unambiguous); otherwise notes report an unresolved mismatch and the text is kept.
    """
    claimed = copy_event_years(text)
    if not claimed:
        return text, []
    spoken = narration_event_years(narration)
    if not spoken:
        return text, []
    notes: list[str] = []
    for year in claimed:
        if year in spoken:
            continue
        if len(spoken) == 1:
            right = next(iter(spoken))
            text = _replace_event_year(text, year, right)
            notes.append(f"逆転の年を{year}年→{right}年に修正（ナレーションに合わせる）")
        else:
            notes.append(f"逆転の年{year}年がナレーション（{'・'.join(sorted(spoken))}年）と不一致")
    return text, notes


def unresolved(notes: Iterable[str]) -> bool:
    return any("不一致" in n for n in notes)


__all__ = [
    "copy_event_years",
    "narration_event_years",
    "reconcile_event_years",
    "script_narration",
    "unresolved",
]
