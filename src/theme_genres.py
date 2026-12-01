"""Video genres (動画ジャンル) for theme selection — `pipeline.py theme|all --genre <slug>`.

The catalog lives in ``config/pipeline.yaml`` → ``theme_genres``. A genre is a *combination* of
the existing contracts — ``format_type`` (how the video is structured, drives plan/script/
duration budgets) × ``hook_angle`` (which gap carries the cold open) — plus an optional title
pattern and a featured-place count. That keeps every downstream stage unchanged: the genre only
narrows what the theme LLM may propose, and Python checks the candidates against it.

Genre membership is *inferred* from ``format_type`` / ``hook_angle`` (no extra LLM output field).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

GENRE_SLUG_RE = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class Genre:
    slug: str
    label: str
    format_types: tuple[str, ...]
    hook_angles: tuple[str, ...]
    aliases: tuple[str, ...] = ()
    title_regex: str = ""
    places: tuple[int, int] = (1, 7)
    brief: str = ""
    structure: str = ""
    extra: dict[str, Any] = field(default_factory=dict, compare=False)

    def matches(self, candidate: dict[str, Any]) -> bool:
        return not candidate_genre_errors(candidate, self)

    def as_brief(self) -> dict[str, Any]:
        """Compact genre memo for the plan prompt."""
        return {"genre": self.slug, "genre_label": self.label, "genre_structure": self.structure}


def _norm_alias(text: str) -> str:
    return re.sub(r"[\s\-_「」『』〜~]", "", str(text or "")).lower()


def load_genres(cfg: Any) -> dict[str, Genre]:
    raw = (getattr(cfg, "raw", {}) or {}).get("theme_genres") or {}
    out: dict[str, Genre] = {}
    for slug, spec in raw.items():
        if not isinstance(spec, dict) or not GENRE_SLUG_RE.match(str(slug)):
            raise ValueError(f"theme_genres.{slug}: invalid genre definition (slug must be snake_case ASCII)")
        places = spec.get("places") or [1, 7]
        out[str(slug)] = Genre(
            slug=str(slug),
            label=str(spec.get("label") or slug),
            format_types=tuple(str(x) for x in spec.get("format_types") or ()),
            hook_angles=tuple(str(x) for x in spec.get("hook_angles") or ()),
            aliases=tuple(str(x) for x in spec.get("aliases") or ()),
            title_regex=str(spec.get("title_regex") or ""),
            places=(int(places[0]), int(places[-1])),
            brief=str(spec.get("brief") or ""),
            structure=str(spec.get("structure") or ""),
        )
    return out


def resolve_genre(cfg: Any, value: str | None) -> Genre | None:
    """Resolve a CLI value (slug, English alias or Japanese alias) to a Genre; None when empty."""
    if value is None or not str(value).strip() or str(value).strip().lower() in {"auto", "any", "none"}:
        return None
    genres = load_genres(cfg)
    key = _norm_alias(value)
    for genre in genres.values():
        if key == _norm_alias(genre.slug) or key in {_norm_alias(a) for a in genre.aliases}:
            return genre
    options = ", ".join(f"{g.slug}（{g.label}）" for g in genres.values())
    raise ValueError(f"Unknown genre '{value}'. Choose one of: {options}")


def candidate_genre_errors(candidate: dict[str, Any], genre: Genre) -> list[str]:
    """Why a theme candidate does not belong to `genre` (empty list = it matches)."""
    errors: list[str] = []
    fmt = str(candidate.get("format_type") or "")
    angle = str(candidate.get("hook_angle") or "")
    if genre.format_types and fmt not in genre.format_types:
        errors.append(f"format_type '{fmt or '-'}' must be one of {list(genre.format_types)}")
    if genre.hook_angles and angle not in genre.hook_angles:
        errors.append(f"hook_angle '{angle or '-'}' must be one of {list(genre.hook_angles)}")
    title = str(candidate.get("title") or "")
    if genre.title_regex and not re.search(genre.title_regex, title):
        errors.append(f"title '{title}' does not follow the genre pattern /{genre.title_regex}/")
    places = [p for p in candidate.get("featured_places") or [] if str(p).strip()]
    lo, hi = genre.places
    if places and not (lo <= len(places) <= hi):
        errors.append(f"featured_places has {len(places)} entries; this genre needs {lo}-{hi}")
    return errors


def infer_genre(candidate: dict[str, Any], genres: dict[str, Genre]) -> str:
    """First catalog genre whose format/angle (and title pattern) the candidate fits, else ''."""
    for genre in genres.values():
        if genre.matches(candidate):
            return genre.slug
    fmt = str(candidate.get("format_type") or "")
    angle = str(candidate.get("hook_angle") or "")
    for genre in genres.values():  # looser: format + angle only
        if fmt in genre.format_types and angle in genre.hook_angles:
            return genre.slug
    return ""


def genre_directive(genre: Genre | None, genres: dict[str, Genre]) -> str:
    """Prompt block for the theme stage: strict genre constraints, or a one-line catalog."""
    if genre is None:
        catalog = " / ".join(f"{g.slug}={g.label}" for g in genres.values())
        return (
            "ジャンル指定なし。5案は異なるジャンルにまたがるよう散らし、直近の履歴で多いジャンルは避ける"
            f"（参考ジャンル: {catalog}）。"
        )
    lo, hi = genre.places
    lines = [
        f"**今回は動画ジャンル `{genre.slug}`（{genre.label}）に厳密に合致する5案だけを出す。他ジャンルの案は1つも混ぜない。**",
        f"- 狙い: {genre.brief}",
        f"- 構成の型: {genre.structure}",
        f"- `format_type` は {' / '.join(genre.format_types)} のみ、`hook_angle` は {' / '.join(genre.hook_angles)} のみ。",
        f"- `featured_places` は {lo}〜{hi} 件。",
    ]
    if genre.title_regex:
        lines.append(f"- タイトルはこのジャンルの型（正規表現 `{genre.title_regex}` に一致）にする。")
    lines.append("- 下の「形式のバランス」ルールは適用しない（ジャンル内で地域・切り口・題材を散らす）。")
    return "\n".join(lines)


def format_genre_list(cfg: Any) -> str:
    rows = []
    for g in load_genres(cfg).values():
        alias = ", ".join(g.aliases[:6])
        rows.append(f"  {g.slug:<20} {g.label}\n  {'':<20} aliases: {alias}\n  {'':<20} {g.brief}")
    return "\n".join(rows)


__all__ = [
    "Genre",
    "candidate_genre_errors",
    "format_genre_list",
    "genre_directive",
    "infer_genre",
    "load_genres",
    "resolve_genre",
]
