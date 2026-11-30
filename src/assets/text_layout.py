"""Japanese-aware text measurement, wrapping and auto-shrink helpers for generated plates.

Used by locally generated reference plates (PIL) and schematic SVG diagrams so that long
place names or numeric annotations never run past card edges, even when the image is later
shown inside a narrow two-column comparison card.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

# Characters that must not start a line (simplified Japanese kinsoku shori).
NO_LINE_START = set("、。，．,.）)」』】〕〉》ー・：；？！?!ぁぃぅぇぉっゃゅょァィゥェォッャュョ%％")
# Characters that must not end a line.
NO_LINE_END = set("（(「『【〔〈《")

_NARROW = set(" .,:;'\"|!()[]")


def estimate_char_em(ch: str) -> float:
    """Conservative advance-width estimate (in em) for a single glyph."""
    if ch in _NARROW:
        return 0.35
    code = ord(ch)
    if code < 0x80:
        return 0.6
    if 0xFF61 <= code <= 0xFF9F:  # half-width katakana
        return 0.55
    return 1.0


def estimate_text_em(text: str) -> float:
    return sum(estimate_char_em(ch) for ch in (text or ""))


_TOKEN_RE = re.compile(r"[A-Za-z0-9０-９][A-Za-z0-9０-９.,:%％²³_\-]*|.", re.DOTALL)


def tokenize_for_wrap(text: str) -> list[str]:
    """Split into wrap units: latin/digit runs (e.g. `1,765億`'s `1,765`, `10km`) stay whole."""
    return _TOKEN_RE.findall(text or "")


def wrap_text(text: str, max_width: float, measure: Callable[[str], float]) -> list[str]:
    """Greedy wrap honouring basic kinsoku rules and keeping numbers/latin words intact.

    `measure(s)` returns the rendered width of `s` in the same unit as `max_width`.
    """
    clean = " ".join((text or "").split())
    lines: list[str] = []
    cur = ""
    for tok in tokenize_for_wrap(clean):
        candidate = cur + tok
        if cur and measure(candidate) > max_width:
            if tok[0] in NO_LINE_START:
                # Hang the forbidden-start character on the current line.
                lines.append(candidate.rstrip())
                cur = ""
                continue
            if cur[-1] in NO_LINE_END and len(cur) > 1:
                lines.append(cur[:-1].rstrip())
                cur = cur[-1] + ("" if tok == " " else tok)
                continue
            lines.append(cur.rstrip())
            cur = "" if tok == " " else tok
            # A single token wider than the line (very long number/word) is split by chars.
            while cur and measure(cur) > max_width and len(cur) > 1:
                cut = len(cur) - 1
                while cut > 1 and measure(cur[:cut]) > max_width:
                    cut -= 1
                lines.append(cur[:cut])
                cur = cur[cut:]
            continue
        cur = candidate
    if cur.strip():
        lines.append(cur.strip())
    return lines


@dataclass
class FittedText:
    size: int
    lines: list[str]
    truncated: bool


def fit_text(
    text: str,
    *,
    max_width: float,
    max_lines: int,
    max_size: int,
    min_size: int,
    measure_at: Callable[[str, int], float],
) -> FittedText:
    """Find the largest size in [min_size, max_size] where text wraps into ≤ max_lines.

    When even `min_size` overflows, the final line is ellipsized so it still fits.
    """
    clean = " ".join((text or "").split())
    if not clean:
        return FittedText(size=max_size, lines=[], truncated=False)
    for size in range(max_size, min_size - 1, -1):
        lines = wrap_text(clean, max_width, lambda s, _sz=size: measure_at(s, _sz))
        if len(lines) <= max_lines:
            return FittedText(size=size, lines=lines, truncated=False)
    size = min_size
    lines = wrap_text(clean, max_width, lambda s: measure_at(s, size))[:max_lines]
    last = lines[-1] if lines else ""
    while last and measure_at(last + "…", size) > max_width:
        last = last[:-1]
    lines[-1] = last + "…"
    return FittedText(size=size, lines=lines, truncated=True)


def fit_text_estimated(
    text: str,
    *,
    max_width_px: float,
    max_lines: int,
    max_size: int,
    min_size: int,
    safety: float = 0.94,
) -> FittedText:
    """Font-free variant (SVG output) using conservative em-width estimates."""
    usable = max_width_px * safety
    return fit_text(
        text,
        max_width=usable,
        max_lines=max_lines,
        max_size=max_size,
        min_size=min_size,
        measure_at=lambda s, size: estimate_text_em(s) * size,
    )
