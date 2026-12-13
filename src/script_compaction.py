"""Output-token economy for the script stage (the most expensive LLM call of the pipeline).

The model only writes what needs judgement. Everything derivable is filled deterministically by
``fill_script_defaults`` (called from ``autofix_script`` *before* schema validation), so
``02_script.json`` keeps exactly the same, fully-populated contract for every downstream stage:

* ``subtitle_lines``  — re-split from the narration at 。！？ / 、 / particle boundaries
  (14–26 chars), which is what the prompt asked the model to do by hand anyway;
* ``source_refs``     — expanded from ``source_ids`` (indices into the numbered catalog of
  ``01_plan.json`` primary_sources shown in the prompt) instead of re-typing titles / URLs;
* ``map_credit``      — derived from ``map_style`` / ``visual_type`` unless the model wrote one;
* ``show_chapter_card`` / ``chapter_subtitle`` — first scene of a chapter / carried forward;
* empty placeholders  — ``image_query`` …, ``document_meta``, ``chart_data``, ``timeline_events``,
  ``counter``, ``markers``, ``routes`` default to their "unused" values.

``compact_script_for_llm`` is the inverse (what the model now has to emit); it is used by the
token-budget tests to quantify the saving on real scripts.
"""

from __future__ import annotations

import copy
import re
from typing import Any

SUBTITLE_MIN = 14
SUBTITLE_TARGET = 22
SUBTITLE_MAX = 26

_SENTENCE_RE = re.compile(r"(?<=[。！？!?])")
_COMMA_RE = re.compile(r"(?<=[、])|(?<=[，,])(?!\d)")
# Break-after candidates inside a long clause (particles / te-forms), longest first.
_PARTICLE_RE = re.compile(r"(から|まで|より|には|では|とは|へは|ので|けど|ても|でも|して|され|[はがをにでとのもへ])")
_OPEN_BRACKETS = "「『（(【"
_CLOSE_BRACKETS = "」』）)】"

MAP_STYLE_CREDITS: dict[str, str] = {
    "std": "地図: 国土地理院 地理院タイル（標準地図）",
    "pale": "地図: 国土地理院 地理院タイル（淡色地図）",
    "blank": "地図: 国土地理院 地理院タイル（白地図）",
    "relief": "地図: 国土地理院 地理院タイル（色別標高図）",
    "hillshade": "地図: 国土地理院 地理院タイル（陰影起伏図）",
    "aerial": "地図: 国土地理院 地理院タイル（全国最新写真）",
    "historical_aerial": "空中写真: 国土地理院（過去の空中写真・全国最新写真）",
    "earth_3d": "地形: 国土地理院 標高タイル・地理院タイルをもとに作成",
    "satellite_dark": "地図: 国土地理院 地理院タイル（全国最新写真）を加工",
    "shaded_relief_hydro": "地図: 国土地理院 陰影起伏図・河川データをもとに作成",
    "choropleth_grid": "地図: 国土数値情報 行政区域データをもとに作成",
    "night_lights": "夜間光: NASA Black Marble（VIIRS）／地図: 国土地理院",
}
VISUAL_TYPE_CREDITS: dict[str, str] = {
    "photo_archive": "写真: Wikimedia Commons（ライセンスはクレジット参照）",
    "comparison_split": "写真: Wikimedia Commons（ライセンスはクレジット参照）",
    "document_archive": "資料: 国立国会図書館デジタルコレクション 等（パブリックドメイン）",
    "illustration_diagram": "イラスト: AI生成（イメージ）",
    "literature_quote": "",
    "mesh_chart": "",
    "timeline": "",
    "chapter_card": "",
}
_MAP_VISUALS = {
    "map_elevation", "map_route", "map_aerial", "map_standard", "map_historical_compare",
    "map_coastline_glow", "map_vector_compare", "map_hydrology", "map_choropleth",
    "map_night_lights", "earth_3d", "terrain_profile",
}

EMPTY_VISUAL_DEFAULTS: dict[str, Any] = {
    "callout_value": "",
    "callout_label": "",
    "highlight_region_name": "",
    "image_query": "",
    "image_caption": "",
    "secondary_image_query": "",
    "secondary_image_caption": "",
    "document_meta": {"title": "", "publisher": "", "year": "", "document_type": "none"},
    "markers": [],
    "routes": [],
    "chart_data": {"chart_type": "none", "title": "", "unit": "", "items": []},
    "timeline_events": [],
    "counter": {"enabled": False, "start_value": 0, "end_value": 0, "prefix": "", "suffix": "", "decimals": 0},
}


# ---------------------------------------------------------------------------------------------
# subtitles
# ---------------------------------------------------------------------------------------------


def _bracket_depth_ok(text: str, idx: int) -> bool:
    """True when cutting after text[:idx] does not split inside 「…」 / （…）."""
    depth = 0
    for ch in text[:idx]:
        if ch in _OPEN_BRACKETS:
            depth += 1
        elif ch in _CLOSE_BRACKETS:
            depth = max(0, depth - 1)
    return depth == 0


def _split_long_clause(clause: str) -> list[str]:
    """Split a comma-free clause longer than SUBTITLE_MAX after the particle nearest the middle."""
    if len(clause) <= SUBTITLE_MAX:
        return [clause]
    target = len(clause) / 2 if len(clause) <= SUBTITLE_MAX * 2 else SUBTITLE_TARGET
    best = None
    for m in _PARTICLE_RE.finditer(clause):
        cut = m.end()
        if cut < 6 or len(clause) - cut < 6 or not _bracket_depth_ok(clause, cut):
            continue
        score = abs(cut - target)
        if best is None or score < best[0]:
            best = (score, cut)
    if best is None:  # no particle: hard cut, never inside a digit run
        cut = int(target)
        while 0 < cut < len(clause) - 1 and clause[cut - 1].isdigit() and clause[cut].isdigit():
            cut += 1
        best = (0, cut)
    head, tail = clause[: best[1]], clause[best[1]:]
    return _split_long_clause(head) + _split_long_clause(tail)


def derive_subtitle_lines(narration: str) -> list[str]:
    """Deterministic 14–26 char subtitle lines aligned with the narration's punctuation.

    Concatenating the lines reproduces the narration exactly (minus whitespace), which is what
    ``tts.subtitle_sync`` needs to time them against the audio.
    """
    text = " ".join(str(narration or "").split()).strip()
    if not text:
        return []
    lines: list[str] = []
    for sentence in (s.strip() for s in _SENTENCE_RE.split(text)):
        if not sentence:
            continue
        if len(sentence) <= SUBTITLE_MAX:
            lines.append(sentence)
            continue
        buf = ""
        for clause in (c for c in _COMMA_RE.split(sentence) if c):
            for piece in _split_long_clause(clause.strip()):
                if not buf:
                    buf = piece
                elif len(buf) + len(piece) <= SUBTITLE_TARGET or len(buf) < SUBTITLE_MIN - 4 and len(buf) + len(piece) <= SUBTITLE_MAX:
                    buf += piece
                else:
                    lines.append(buf)
                    buf = piece
        if buf:
            if lines and len(buf) < 6 and len(lines[-1]) + len(buf) <= SUBTITLE_MAX + 4:
                lines[-1] += buf  # never leave a 1-5 char orphan line
            else:
                lines.append(buf)
    return lines


# ---------------------------------------------------------------------------------------------
# sources
# ---------------------------------------------------------------------------------------------


def _source_ref(ps: dict[str, Any]) -> dict[str, str]:
    category = str(ps.get("category") or "other")
    return {
        "title": str(ps.get("title") or ""),
        "publisher_or_institution": str(ps.get("publisher_or_institution") or ""),
        "year": str(ps.get("year") or ""),
        "category": category,
        "url": str(ps.get("url") or ""),
    }


def plan_sources(plan: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [ps for ps in ((plan or {}).get("primary_sources") or []) if isinstance(ps, dict)]


def format_source_catalog(plan: dict[str, Any] | None) -> str:
    """Numbered source list for the script prompt (no URLs / notes: the model cites by index)."""
    rows = []
    for i, ps in enumerate(plan_sources(plan)):
        bits = [str(ps.get("title") or ""), str(ps.get("publisher_or_institution") or ""), str(ps.get("year") or "")]
        rows.append(f"[{i}] " + "｜".join(b for b in bits if b) + f"（{ps.get('category') or 'other'}）")
    return "\n".join(rows) if rows else "（なし。source_refs を直接書くこと）"


def default_map_credit(scene: dict[str, Any]) -> str:
    vtype = str(scene.get("visual_type") or "")
    vspec = scene.get("visual_spec") if isinstance(scene.get("visual_spec"), dict) else {}
    if vtype in VISUAL_TYPE_CREDITS:
        return VISUAL_TYPE_CREDITS[vtype]
    style = str(vspec.get("map_style") or "")
    if vtype in _MAP_VISUALS or style in MAP_STYLE_CREDITS:
        credit = MAP_STYLE_CREDITS.get(style, "地図: 国土地理院 地理院タイルをもとに作成")
        overlay = vspec.get("map_overlay") if isinstance(vspec.get("map_overlay"), dict) else {}
        if overlay.get("highlight_regions") and "国土数値情報" not in credit:
            credit += "／行政界: 国土数値情報"
        return credit
    return ""


# ---------------------------------------------------------------------------------------------
# fill / compact
# ---------------------------------------------------------------------------------------------


def fill_script_defaults(script: dict[str, Any], plan: dict[str, Any] | None = None) -> dict[str, Any]:
    """Fill every field the model may omit (see module docstring). Mutates and returns `script`."""
    sources = plan_sources(plan)
    prev_chapter: Any = object()
    chapter_subtitles: dict[Any, str] = {}
    for scene in (s for s in script.get("scenes") or [] if isinstance(s, dict)):
        chapter = scene.get("chapter_no")
        if "show_chapter_card" not in scene:
            scene["show_chapter_card"] = chapter != prev_chapter and chapter not in (0, None)
        if scene.get("chapter_subtitle") is None:
            scene["chapter_subtitle"] = chapter_subtitles.get(chapter, "")
        elif scene.get("chapter_subtitle"):
            chapter_subtitles.setdefault(chapter, str(scene["chapter_subtitle"]))
        prev_chapter = chapter
        if not scene.get("subtitle_lines"):
            scene["subtitle_lines"] = derive_subtitle_lines(str(scene.get("narration") or "")) or [
                str(scene.get("narration") or "")
            ]
        if "highlight_tokens" not in scene:
            scene["highlight_tokens"] = []

        vspec = scene.get("visual_spec")
        if not isinstance(vspec, dict):
            continue
        for key, value in EMPTY_VISUAL_DEFAULTS.items():
            if key not in vspec or vspec[key] is None:
                vspec[key] = copy.deepcopy(value)
        ids = vspec.get("source_ids")
        refs = [r for r in (vspec.get("source_refs") or []) if isinstance(r, dict)]
        if isinstance(ids, list):
            seen = {(r.get("title"), r.get("url")) for r in refs}
            for idx in ids:
                if isinstance(idx, int) and 0 <= idx < len(sources):
                    ref = _source_ref(sources[idx])
                    if (ref["title"], ref["url"]) not in seen:
                        refs.append(ref)
                        seen.add((ref["title"], ref["url"]))
            vspec["source_ids"] = [i for i in ids if isinstance(i, int) and 0 <= i < len(sources)]
        if not refs and vspec.get("source_citation") and sources:
            # Last resort: match the free-text citation against the catalog titles.
            cit = str(vspec["source_citation"])
            refs = [_source_ref(ps) for ps in sources if ps.get("title") and str(ps["title"])[:8] in cit][:2]
        vspec["source_refs"] = refs
        if "map_credit" not in vspec or vspec.get("map_credit") is None:
            vspec["map_credit"] = default_map_credit(scene)
    return script


def _is_default(key: str, value: Any) -> bool:
    return key in EMPTY_VISUAL_DEFAULTS and value == EMPTY_VISUAL_DEFAULTS[key]


def compact_script_for_llm(script: dict[str, Any], plan: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the model has to emit for `script` under the compact contract (inverse of fill)."""
    out = copy.deepcopy(script)
    sources = plan_sources(plan)
    index = {(str(ps.get("title") or ""), str(ps.get("url") or "")): i for i, ps in enumerate(sources)}
    prev_chapter: Any = object()
    seen_subtitles: dict[Any, str] = {}
    for scene in out.get("scenes") or []:
        chapter = scene.get("chapter_no")
        auto_card = chapter != prev_chapter and chapter not in (0, None)
        if scene.get("show_chapter_card") == auto_card:
            scene.pop("show_chapter_card", None)
        sub = scene.get("chapter_subtitle")
        if sub == seen_subtitles.get(chapter, "") or (chapter in seen_subtitles and sub == seen_subtitles[chapter]):
            scene.pop("chapter_subtitle", None)
        elif sub:
            seen_subtitles.setdefault(chapter, sub)
        prev_chapter = chapter
        scene.pop("subtitle_lines", None)
        vspec = scene.get("visual_spec") or {}
        for key in list(vspec):
            if _is_default(key, vspec[key]):
                vspec.pop(key)
        refs = vspec.pop("source_refs", []) or []
        ids, rest = [], []
        for ref in refs:
            key = (str(ref.get("title") or ""), str(ref.get("url") or ""))
            (ids.append(index[key]) if key in index else rest.append(ref))
        if ids:
            vspec["source_ids"] = ids
        if rest:
            vspec["source_refs"] = rest
        if vspec.get("map_credit") == default_map_credit(scene):
            vspec.pop("map_credit", None)
    return out


__all__ = [
    "EMPTY_VISUAL_DEFAULTS",
    "compact_script_for_llm",
    "default_map_credit",
    "derive_subtitle_lines",
    "fill_script_defaults",
    "format_source_catalog",
]
