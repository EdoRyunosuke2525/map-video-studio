"""CTR scoring for thumbnail variants: copy rules + rendered-image QA + the LLM's own estimate.

``score_variant`` returns a 0–100 score with a breakdown; the stage picks the best rendered
variant, writes it to ``out/thumbnail.png`` (what the YouTube upload sends) and records every
score + reason in ``06_thumbnail.json`` / ``logs/thumbnail_framing_report.json`` /
``out/youtube_post.txt``.

* **rules (45 %)** — mobile-legible copy length (top ≤ 14, impact ≤ 10 chars), a number or a
  place name in the copy, a gap/question word, emphasis word actually inside the impact line,
  no clickbait, no duplicated badge, genre fit (〇選 → count, versus → 対比, why → なぜ/？),
  and not a verbatim copy of the video title.
* **render (40 %)** — pixel/geometry QA on the actual frame: tile-gap bands or seams
  (``detect_backdrop_defects``), framing issues left after the consistency gate, pins/labels
  omitted, subject coverage (a tiny map in an empty ocean), and density (2–6 annotated places).
* **llm (15 %)** — ``ctr_estimate`` (1–10) the thumbnail LLM gives each variant in the same call
  (no extra request). Missing → its weight is redistributed.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

CLICKBAIT = ("衝撃", "ヤバい", "やばい", "驚愕", "閲覧注意", "誰も知らない", "絶対")
GAP_WORDS = ("なぜ", "？", "?", "のに", "なのに", "だけ", "消えた", "逆転", "ゼロ", "0", "vs", "VS", "対", "差")
WEIGHTS = {"rules": 0.45, "render": 0.40, "llm": 0.15}


def _flat(text: str) -> str:
    return re.sub(r"[\s？?！!、。「」]", "", str(text or ""))


def _place_tokens(places: list[str]) -> set[str]:
    """「沖縄県沖縄市」 → {沖縄県沖縄市, 沖縄市, 沖縄}; 「長野・松本」 → {長野, 松本}."""
    from src.assets.title_optimizer import place_tokens

    return place_tokens(places)


# The measured hit thumbnail (CTR 9.5 %, A/B 11.8 %) had four parts — see docs/hit_analysis.md:
#   badge  「人口逆転」  = a *concept* label naming the kind of surprise (not a place / number)
#   top    「なぜ高松より松山が」 = both sides of the comparison + なぜ
#   impact 「9.4万人も多い謎」   = the gap number with an intensifier (も / しか / 倍 / 差)
#   accent  big red 「？」
GAP_INTENSIFIER_RE = re.compile(r"(も|しか|だけ|倍|差|vs|VS|対|超|逆転|ゼロ|0|未満|以上|以下|足らず|わずか)")
CONCEPT_BADGE_RE = re.compile(
    r"(逆転|謎|明暗|差|消え|ゼロ|0|日本一|唯一|境|飛び地|格差|選|vs|VS|沈|孤立|幻|未完|分断|一極|最大|最小|最古|誤解)"
)
QUESTION_GENRES = {"", "why_paradox", "versus", "border_mystery", "rise_and_fall", "infrastructure_fork", "hidden_terrain"}


def hit_formula(spec: dict[str, Any], *, genre: str = "", places: list[str] | None = None) -> tuple[float, list[str], dict[str, bool]]:
    """Penalties for each missing part of the measured hit formula (badge / sides / gap / ？)."""
    top = str(spec.get("top_hook") or "")
    bottom = str(spec.get("bottom_impact") or "")
    badge = str(spec.get("badge_text") or "").strip()
    emph = str(spec.get("emphasis_word") or "")
    copy_text = top + bottom
    tokens = _place_tokens(places or [])
    parts: dict[str, bool] = {}
    notes: list[str] = []
    penalty = 0.0

    badge_is_place = bool(badge) and (badge in tokens or any(badge == t + s for t in tokens for s in ("市", "町", "村", "県")))
    badge_is_number = bool(badge) and bool(re.fullmatch(r"[0-9０-９.,]+\s*\S{0,3}", badge)) and bool(
        emph and (emph in badge or badge in emph)
    )
    parts["concept_badge"] = bool(badge) and not badge_is_place and not badge_is_number and bool(CONCEPT_BADGE_RE.search(badge))
    if not parts["concept_badge"]:
        penalty += 4
        notes.append("badge is not a concept label (e.g. 人口逆転 / 県境の謎) — it repeats a place/number or is empty")

    has_number = bool(re.search(r"[0-9０-９]", bottom)) or bool(re.search(r"[一二三四五六七八九十百千万億]+(?:人|倍|km|m|選|年|駅)", bottom))
    parts["gap_number"] = has_number and bool(GAP_INTENSIFIER_RE.search(bottom))
    if not parts["gap_number"]:
        penalty += 4
        notes.append("impact line lacks a gap number with an intensifier (も / しか / 倍 / 差 / vs)")

    parts["question"] = bool(spec.get("question_mark_accent")) or bool(re.search(r"なぜ|？|\?", copy_text))
    if not parts["question"] and genre in QUESTION_GENRES:
        penalty += 3
        notes.append("no question cue (なぜ / ？ accent)")

    if genre == "versus":
        named = {t for t in tokens if t in top}
        # count distinct places, not prefix variants of the same one (松山 / 松山市)
        distinct = {t for t in named if not any(t != o and t in o for o in named)}
        parts["both_sides"] = len(distinct) >= 2
        if not parts["both_sides"]:
            penalty += 4
            notes.append("versus copy names only one side (なぜ〔A〕より〔B〕が)")
    return penalty, notes, parts


def promise_kept(spec: dict[str, Any], opening_text: str) -> bool | None:
    """Is the thumbnail's gap number spoken in the opening (cold open) narration?

    The hit said 「約9万4千人も上回ります」 at ~0:15, paying off the thumbnail's 「9.4万人」
    before the first-minute drop. ``None`` when there is no number to check.
    """
    from src.assets.title_optimizer import parse_jp_quantities, shares_quantity

    emph = str(spec.get("emphasis_word") or "") or str(spec.get("bottom_impact") or "")
    if not opening_text or not [q for q in parse_jp_quantities(emph) if q >= 10]:
        return None
    return shares_quantity(emph, opening_text)


def rule_score(
    spec: dict[str, Any],
    *,
    genre: str = "",
    places: list[str] | None = None,
    video_title: str = "",
    opening_text: str = "",
) -> tuple[float, list[str]]:
    top = str(spec.get("top_hook") or "")
    bottom = str(spec.get("bottom_impact") or "")
    copy_text = top + bottom
    notes: list[str] = []
    score = 100.0
    if len(_flat(top)) > 14:
        score -= 12
        notes.append("top hook too long for mobile")
    if len(_flat(bottom)) > 10:
        score -= 12
        notes.append("impact line too long")
    if not re.search(r"[0-9０-９]|[一二三四五六七八九十百千万億]+(?:人|倍|km|m|選|年|駅)", copy_text):
        score -= 12
        notes.append("no number in the copy")
    if places and not any(tok in copy_text for tok in _place_tokens(places)):
        score -= 6
        notes.append("no place name in the copy")
    if not any(w in copy_text for w in GAP_WORDS):
        score -= 10
        notes.append("no gap / question word")
    emph = str(spec.get("emphasis_word") or "")
    if emph and emph not in bottom:
        score -= 6
        notes.append("emphasis word not in the impact line")
    if any(w in copy_text for w in CLICKBAIT):
        score -= 25
        notes.append("clickbait wording")
    badge = str(spec.get("badge_text") or "").strip()
    if badge and badge in copy_text:
        score -= 5
        notes.append("badge repeats the copy (hidden at render)")
    if genre == "ranking_list" and not re.search(r"[0-9０-９]+選", copy_text + badge):
        score -= 10
        notes.append("〇選 count missing")
    if genre == "versus" and not re.search(r"vs|VS|対|より|差|の差", copy_text):
        score -= 6
        notes.append("versus contrast missing")
    if genre in {"why_paradox", ""} and not re.search(r"なぜ|？|\?", copy_text):
        score -= 4
    if video_title and len(_flat(copy_text)) >= 8 and _flat(copy_text) in _flat(video_title):
        score -= 10
        notes.append("thumbnail copy duplicates the title")
    hit_penalty, hit_notes, _parts = hit_formula(spec, genre=genre, places=places)
    score -= hit_penalty
    notes.extend(hit_notes)
    if promise_kept(spec, opening_text) is False:
        score -= 5
        notes.append("thumbnail number is not spoken in the cold open (pay the promise off in the first 15 s)")
    return max(0.0, score), notes


def render_score(props: dict[str, Any], image_path: Path | str | None) -> tuple[float, list[str]]:
    from src.assets.thumbnail_backdrop import detect_backdrop_defects

    notes: list[str] = []
    score = 100.0
    if image_path and Path(image_path).is_file():
        qa = detect_backdrop_defects(image_path)
        if not qa["ok"]:
            score -= 45
            notes.extend(qa["issues"][:3])
    report = props.get("framingReport") or {}
    remaining = report.get("remaining_issues") or []
    if remaining:
        score -= min(30, 10 * len(remaining))
        notes.extend(remaining[:2])
    omitted = [n for n in report.get("notes") or [] if "omitted" in n or "outside frame" in n]
    if omitted:
        score -= min(20, 7 * len(omitted))
        notes.append(f"{len(omitted)} subject(s) not drawn")
    n_items = len(props.get("projectedPins") or []) + len(props.get("projectedCompareItems") or []) + (
        1 if props.get("targetRegionPolygons") else 0
    )
    if n_items == 0:
        score -= 15
        notes.append("nothing on the map points at the subject")
    elif n_items > 7:
        score -= 10
        notes.append("too many annotations for a thumbnail")
    zoom = int((props.get("mapView") or {}).get("zoom") or 9)
    if zoom <= 5 and not props.get("insetMap"):
        score -= 12
        notes.append("very wide map (mostly ocean)")
    return max(0.0, score), notes


def score_variant(
    spec: dict[str, Any],
    props: dict[str, Any] | None,
    image_path: Path | str | None,
    *,
    genre: str = "",
    places: list[str] | None = None,
    video_title: str = "",
    opening_text: str = "",
) -> dict[str, Any]:
    r_rules, n_rules = rule_score(spec, genre=genre, places=places, video_title=video_title, opening_text=opening_text)
    r_render, n_render = render_score(props or {}, image_path) if props is not None else (0.0, ["not rendered"])
    llm_raw = spec.get("ctr_estimate")
    parts = {"rules": r_rules, "render": r_render}
    weights = dict(WEIGHTS)
    if isinstance(llm_raw, (int, float)) and 1 <= float(llm_raw) <= 10:
        parts["llm"] = (float(llm_raw) - 1) / 9.0 * 100.0
    else:
        weights.pop("llm")
    total_w = sum(weights.values())
    total = sum(parts[k] * weights[k] for k in weights) / total_w
    return {
        "score": round(total, 1),
        "breakdown": {k: round(v, 1) for k, v in parts.items()},
        "notes": n_rules + n_render + ([str(spec.get("ctr_reason"))] if spec.get("ctr_reason") else []),
    }


def pick_best(scores: dict[int, dict[str, Any]], llm_recommended: int | None = None) -> int:
    """Highest score; ties (≤ 1 point) go to the LLM's recommendation, then the lower index."""
    if not scores:
        return 0
    best = max(scores.values(), key=lambda s: s["score"])["score"]
    tied = sorted(i for i, s in scores.items() if best - s["score"] <= 1.0)
    if llm_recommended in tied:
        return int(llm_recommended)  # type: ignore[arg-type]
    return tied[0]


__all__ = ["hit_formula", "pick_best", "promise_kept", "render_score", "rule_score", "score_variant"]
