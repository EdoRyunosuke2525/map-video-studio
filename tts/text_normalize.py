"""TTS-only text normalisation for numbers, ranges and symbols (subtitles keep the original).

Measured with AivisSpeech 1.2 (``/audio_query`` kana):

* ``標高は-2mです`` → 「ニメートル」 — the minus sign was silently dropped (a factual error)
* ``東京〜横浜`` → 「トーキョーヨコハマ」 — 〜 between words was not read as 「から」
* ``——`` / ``……`` / ``（1889年）`` came out as stray symbols instead of controlled pauses
* ``約41.8万人`` → 「ヨンジュウイッテン・ハチバンニン」, ``周辺6町`` → 「ロクマチ」, ``2町目`` → 「ニマチメ」
* ``560平方キロメートル`` → Edge TTS misread ``平方`` as 「ひらかた」; ``100ha`` → 「ヒャクハア」, ``100万t`` → 「ティイ」

Rules here only add readable words or 「、」 (a short pause). They never add or remove the
sentence enders 。！？, so sentence segmentation, subtitle timing and
``restore_segment_texts`` stay aligned with the on-screen text.
"""

from __future__ import annotations

import re
from typing import Any

_DIGIT = r"[0-9０-９]"
_Z2H = str.maketrans("０１２３４５６７８９", "0123456789")


def _decimal_large_unit(m: re.Match[str]) -> str:
    """「41.8万」→「41万8千」, 「51.25万」→「51万2千5百」, 「1.25億」→「1億2千5百万」, 「0.5万」→「5千」."""
    whole = int(m.group(1).translate(_Z2H))
    frac = m.group(2).translate(_Z2H)
    unit = m.group(3)
    rest = "".join(f"{d}{sub}" for d, sub in zip(frac, ("千", "百")) if d != "0")
    if rest and unit == "億":
        rest += "万"  # 1.25億 = 1億 + 2千5百万
    head = f"{whole}{unit}" if whole else ""
    return (head + rest) or f"0{unit}"


_RULES: list[tuple[re.Pattern[str], str | Any]] = [
    # minus numbers: 「-2m」「−3.5℃」「▲120人」 (not hyphenated ranges like 1-2)
    (re.compile(rf"(?<![0-9０-９A-Za-z])[-−－–▲](?={_DIGIT})"), "マイナス"),
    # range between words (digits keep the engine's own 「カラ」): 東京〜横浜 → 東京から横浜
    (re.compile(rf"(?<!{_DIGIT})[〜～](?!{_DIGIT})"), "から"),
    (re.compile(rf"(?<={_DIGIT})[〜～](?={_DIGIT})"), "から"),
    # dashes and ellipses → a breath
    (re.compile(r"[—―─]{1,}"), "、"),
    (re.compile(r"(?:…|\.\.\.)+(?=[。！？!?」』])"), ""),
    (re.compile(r"(?:…|\.\.\.)+"), "、"),
    # parenthetical asides are read with pauses around them
    (re.compile(r"[（(]"), "、"),
    (re.compile(r"[）)](?=[。！？!?、ぁ-ゖ])"), ""),  # 「（1889年）に」 → 「、1889年に」
    (re.compile(r"[）)]"), "、"),
    # Area/volume units: Edge TTS misreads 「平方」 as 「ひらかた」; katakana reads cleanly on all engines
    (re.compile(r"平方(キロメートル|キロ|メートル)"), r"ヘイホウ\1"),
    (re.compile(r"立方(キロメートル|キロ|メートル)"), r"リッポウ\1"),
    (re.compile(rf"(?<={_DIGIT})(?:km²|㎢)"), "ヘイホウキロメートル"),
    (re.compile(rf"(?<={_DIGIT})(?:m²|㎡)"), "ヘイホウメートル"),
    (re.compile(rf"(?<={_DIGIT})(?:m³|㎥)"), "リッポウメートル"),
    # Metric abbreviations that AivisSpeech misreads (「100ha」→「ハア」, 「100万t」→「ティイ」)
    (re.compile(rf"(?<={_DIGIT})ha(?![A-Za-z])"), "ヘクタール"),
    (re.compile(r"(?<=[0-9０-９万億])t(?![A-Za-z])"), "トン"),
    # 「41.8万人」 → 「41万8千人」: AivisSpeech read the decimal form as 「…イッテン・ハチバンニン」
    (re.compile(rf"({_DIGIT}+)[.．]({_DIGIT}{{1,2}})(万|億)"), _decimal_large_unit),
    # counted 「2町目」 is ちょうめ (AivisSpeech read 「ニマチメ」); 「周辺6町」 is ちょう (「6町村」 stays)
    (re.compile(rf"({_DIGIT}+)町目"), r"\1ちょうめ"),
    (re.compile(rf"({_DIGIT}+)町(?![村内目丁歩])"), r"\1ちょう"),
    # 「A vs B」 reads as 「A対B」 in Japanese narration
    (re.compile(r"\s*(?:vs\.?|VS|ＶＳ)\s*"), "たい"),
    # tidy pauses
    (re.compile(r"、{2,}"), "、"),
    (re.compile(r"、(?=[。！？!?])"), ""),
    (re.compile(r"(^|[。！？!?「『])、"), r"\1"),
]


def normalize_for_tts(text: str) -> str:
    """Readable TTS input; sentence enders (。！？) are preserved exactly."""
    out = text or ""
    for pattern, repl in _RULES:
        out = pattern.sub(repl, out)
    return out


def sentence_enders(text: str) -> list[str]:
    return [c for c in text or "" if c in "。！？!?"]


__all__ = ["normalize_for_tts", "sentence_enders"]
