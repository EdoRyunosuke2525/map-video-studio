"""Theme registry: every theme this channel has made, and the "exact duplicate" rule.

Records come from two places so a theme stays known after its media is deleted:

* ``runs/<run_id>/`` (``01_plan.json`` / ``logs/run_meta.json``) — live runs, and
* ``archive/theme_index.json`` — runs archived by ``scripts/archive_runs.py`` (kept in git).

Similar themes are fine (a new angle on a known city, the same genre again). What must never
happen is a *complete* overlap — the same subject told the same way again. Measured on the
first 30 runs: 「青森市の立地戦略」 was produced 3× under the identical title, and the
「東京の家賃 × 路線5選」 video twice under two different titles with the same 5 routes. The rule
in :func:`duplicate_reason` catches both and nothing else among those runs:

1. identical title (whitespace / case / full-width digits ignored), or
2. the same readable slug, or
3. the same place set (Jaccard ≥ 0.75; identical for one-place themes) **and** the same
   ``format_type`` **and** an overlapping story (character-bigram similarity of the title + core
   question with the place names removed; a lower bar when the place set is identical), or
4. the same main subject (``target_place``, ≤ 2 places) in the same ``format_type`` with a
   re-told story (bigram overlap ≥ 0.30) — 「青森ねぶた祭」 after 「青森市の豪雪と立地」 is fine,
   a re-worded 「豪雪なのに26万人」 is not.
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

INDEX_NAME = "theme_index.json"

PREFECTURES = (
    "北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県", "茨城県", "栃木県", "群馬県",
    "埼玉県", "千葉県", "東京都", "神奈川県", "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県",
    "岐阜県", "静岡県", "愛知県", "三重県", "滋賀県", "京都府", "大阪府", "兵庫県", "奈良県", "和歌山県",
    "鳥取県", "島根県", "岡山県", "広島県", "山口県", "徳島県", "香川県", "愛媛県", "高知県", "福岡県",
    "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県",
)
PLACE_JACCARD_MIN = 0.75
TOPIC_SIM_MIN = 0.30
TOPIC_SIM_MIN_SAME_PLACES = 0.18
TOPIC_OVERLAP_MIN_SAME_SUBJECT = 0.30
EXPLICIT_TITLE_SIM_MIN = 0.72
# Stop-bigrams that every title of this channel shares (they say nothing about the story).
_STOP_BIGRAMS = {"なぜ", "地図", "図で", "で解", "解く", "の謎", "の方", "方が", "人口", "が多", "多い", "万人", "選"}


def norm_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    return re.sub(r"\s+", "", text).lower()


def _is_readable_slug(slug: str) -> bool:
    """「asahikawa-basin」 yes; 「26-3d21b6」「theme-3b62f5」「list-8」「vs-02d036」 no."""
    words = [w for w in slug.split("-") if w]
    if any(re.fullmatch(r"[0-9a-f]{6}", w) and re.search(r"\d", w) for w in words):
        return False
    readable = [w for w in words if re.fullmatch(r"[a-z]{3,}", w) and w not in {"theme", "list", "auto"}]
    return bool(readable)


def place_key(raw: Any) -> str:
    """「岐阜県羽島市（岐阜羽島駅）」→「羽島」, 「JR中央線（新宿〜立川）」→「jr中央線」, 「札幌市」→「札幌」."""
    text = unicodedata.normalize("NFKC", str(raw or ""))
    text = re.sub(r"[（(][^）)]*[）)]", "", text).strip()
    text = re.sub(r"\s+", "", text)
    for pref in PREFECTURES:
        if text.startswith(pref) and len(text) > len(pref):
            text = text[len(pref):]
            break
    text = re.sub(r"^.{1,4}郡", "", text) if re.search(r"郡.+[町村]$", text) else text
    text = re.sub(r"(市|町|村|区)$", "", text) if len(text) > 2 else text
    return text.lower()


def place_keys(record: dict[str, Any]) -> set[str]:
    places = record.get("featured_places") or []
    if isinstance(places, str):
        places = [places]
    keys = {place_key(part) for p in places for part in _split_places(p)}
    keys.discard("")
    if not keys:
        keys = primary_place_keys(record)
    return {k for k in keys if len(k) >= 2}


def _split_places(raw: Any) -> list[str]:
    text = re.sub(r"[（(][^）)]*[）)]", "", unicodedata.normalize("NFKC", str(raw or "")))
    return [p for p in re.split(r"[・、,，／/]|と(?=\S{2,}[市町村])", text) if p.strip()]


def primary_place_keys(record: dict[str, Any]) -> set[str]:
    """The main subject (``target_place``): 「愛媛県松山市・香川県高松市」→ {松山, 高松}."""
    target = str(record.get("target_place") or "")
    # A target_place that is the whole title (explicit --theme before planning) is not a place.
    if not target or norm_text(target) == norm_text(record.get("title")) or len(target) > 40:
        return set()
    return {k for k in (place_key(p) for p in _split_places(target)) if len(k) >= 2}


def _bigrams(text: str) -> set[str]:
    clean = re.sub(r"[0-9.,%％]+", "#", norm_text(text))
    clean = re.sub(r"[？?！!、。・「」『』｜|:：〜~\-（）()]", "", clean)
    grams = {clean[i : i + 2] for i in range(len(clean) - 1)}
    return {g for g in grams if g not in _STOP_BIGRAMS and g != "##"}


def topic_text(record: dict[str, Any], places: Iterable[str] = ()) -> str:
    text = " ".join(
        str(record.get(k) or "") for k in ("title", "core_paradox", "core_question", "key_question")
    )
    text = norm_text(text)
    for p in sorted({place_key(x) for x in places} | set(places), key=len, reverse=True):
        if p and len(p) >= 2:
            text = text.replace(norm_text(p), "")
    for pref in PREFECTURES:
        text = text.replace(pref, "")
    return text


def _topic_grams(a: dict[str, Any], b: dict[str, Any]) -> tuple[set[str], set[str]]:
    places = place_keys(a) | place_keys(b) | primary_place_keys(a) | primary_place_keys(b)
    return _bigrams(topic_text(a, places)), _bigrams(topic_text(b, places))


def topic_similarity(a: dict[str, Any], b: dict[str, Any]) -> float:
    """Jaccard of story bigrams (place names removed)."""
    ga, gb = _topic_grams(a, b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def topic_overlap(a: dict[str, Any], b: dict[str, Any]) -> float:
    """Overlap coefficient of story bigrams: robust when one side is a short candidate."""
    ga, gb = _topic_grams(a, b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / min(len(ga), len(gb))


def title_similarity(a: Any, b: Any) -> float:
    ga, gb = _bigrams(str(a or "")), _bigrams(str(b or ""))
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def duplicate_reason(candidate: dict[str, Any], record: dict[str, Any]) -> str | None:
    """Why ``candidate`` is a complete overlap of ``record`` (None when it is new enough)."""
    title_a, title_b = norm_text(candidate.get("title")), norm_text(record.get("title"))
    if title_a and title_a == title_b:
        return "same title"
    slug_a, slug_b = norm_text(candidate.get("theme_slug")), norm_text(record.get("theme_slug"))
    if slug_a and slug_a == slug_b and _is_readable_slug(slug_a):
        return f"same slug '{slug_a}'"
    fmt_a, fmt_b = str(candidate.get("format_type") or ""), str(record.get("format_type") or "")
    same_format = not (fmt_a and fmt_b and fmt_a != fmt_b)
    prim_a, prim_b = primary_place_keys(candidate), primary_place_keys(record)
    if same_format and prim_a and prim_a == prim_b and len(prim_a) <= 2:
        # Same main subject told in the same format: a re-worded remake (e.g. 青森市 ×3).
        sim = topic_overlap(candidate, record)
        if sim >= TOPIC_OVERLAP_MIN_SAME_SUBJECT:
            return f"same subject ({'・'.join(sorted(prim_a))}), same format, similar story ({sim:.2f})"
    pa, pb = place_keys(candidate), place_keys(record)
    if not pa or not pb or not same_format:
        return None
    jaccard = len(pa & pb) / len(pa | pb)
    same_places = pa == pb
    if not same_places and (len(pa) == 1 or len(pb) == 1 or jaccard < PLACE_JACCARD_MIN):
        return None
    sim = topic_similarity(candidate, record)
    need = TOPIC_SIM_MIN_SAME_PLACES if same_places and len(pa) >= 2 else TOPIC_SIM_MIN
    if sim >= need:
        return f"same places ({'・'.join(sorted(pa & pb))}), same format, similar story ({sim:.2f})"
    return None


def explicit_title_duplicate(title: str, records: Iterable[dict[str, Any]]) -> tuple[dict[str, Any], str] | None:
    """For ``--theme``: only the title is known before planning, so compare titles."""
    for rec in records:
        if norm_text(title) and norm_text(title) == norm_text(rec.get("title")):
            return rec, "same title"
        sim = title_similarity(title, rec.get("title"))
        if sim >= EXPLICIT_TITLE_SIM_MIN:
            return rec, f"near-identical title ({sim:.2f})"
    return None


def find_duplicate(candidate: dict[str, Any], records: Iterable[dict[str, Any]]) -> tuple[dict[str, Any], str] | None:
    for rec in records:
        reason = duplicate_reason(candidate, rec)
        if reason:
            return rec, reason
    return None


# --------------------------------------------------------------------------------------------
# archive index (archive/theme_index.json)
# --------------------------------------------------------------------------------------------


def default_archive_dir(runs_dir: Path) -> Path:
    return runs_dir.parent / "archive"


def load_archive_index(archive_dir: Path | None) -> list[dict[str, Any]]:
    if archive_dir is None:
        return []
    path = archive_dir / INDEX_NAME
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    runs = data.get("runs") if isinstance(data, dict) else data
    return [r for r in (runs or []) if isinstance(r, dict) and r.get("run_id")]


def merge_records(live: list[dict[str, Any]], archived: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Live runs win; archived-only runs (media deleted / run folder removed) are appended."""
    seen = {r.get("run_id") for r in live}
    merged = list(live)
    for rec in archived:
        if rec.get("run_id") not in seen:
            merged.append({**rec, "archived_only": True})
    return sorted(merged, key=lambda r: str(r.get("run_id")))


__all__ = [
    "INDEX_NAME",
    "default_archive_dir",
    "duplicate_reason",
    "explicit_title_duplicate",
    "find_duplicate",
    "load_archive_index",
    "merge_records",
    "norm_text",
    "place_key",
    "place_keys",
    "title_similarity",
    "primary_place_keys",
    "topic_overlap",
    "topic_similarity",
]
