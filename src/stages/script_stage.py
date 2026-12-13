"""Script stage: generate 02_script.json from 01_plan.json with duration & visual quality gates."""

from __future__ import annotations

import json
import re
from typing import Any

from src.assets.earth_renderer import haversine_km
from src.assets.geo_verifier import is_in_japan_bounds
from src.config import PipelineConfig
from src.duration_profile import DurationProfile, compute_duration_profile, resolve_target_minutes, scale_timeout
from src.llm_context import compact_json, compact_plan_for_script, load_stage_style_reference
from src.llm_runner import BaseLLMRunner, create_llm_runner
from src.prompt_loader import render_prompt_template
from src.run_manager import RunPaths, load_run_meta, save_run_meta


FORBIDDEN_CHANNEL_PHRASES: tuple[str, ...] = (
    "土地の理由",
    "とちのりゆう",
    "tochinoriyuu",
)

GREETING_OPENERS: tuple[str, ...] = (
    "こんにちは",
    "こんばんは",
    "どうも",
    "今回は",
    "今日は",
    "このチャンネル",
    "皆さん",
    "みなさん",
)

_KANA_READING_RE = re.compile(r"^[ぁ-ゟ゠-ヿー・ 　]+$")

# "Not verified" boilerplate that used to appear 2-4x per video ("…は、この動画では確かめられて
# いません」「ここから先は、見方が分かれるところです」). The narration should tell what the sources
# DO show; unverifiable points are left out instead of being announced.
UNVERIFIED_RE = re.compile(
    r"(確かめられ(て)?(い)?ません|確かめられない|確かめきれ|確認(でき|され)(て)?(い)?ません|確認できない|"
    r"分かっていません|わかっていません|はっきりしません|はっきりしていません|定かではありません|定かでありません|"
    r"(記録|資料|史料|文書)(は|が)(見つかって|残って)いません|見方が分かれ|断定できません|言い切れません)"
)
META_VIDEO_RE = re.compile(r"この動画(内|の中|で|では|内では)")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?])")


def is_unverified_disclaimer(sentence: str) -> bool:
    """True for a sentence whose point is that something is NOT verified / disputed."""
    return bool(UNVERIFIED_RE.search(sentence or ""))


def find_unverified_disclaimers(scenes: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """(scene_id, sentence) for every not-verified boilerplate sentence in the narration."""
    hits: list[tuple[str, str]] = []
    for sc in scenes:
        for sentence in _SENTENCE_SPLIT_RE.split(str(sc.get("narration") or "")):
            if sentence.strip() and is_unverified_disclaimer(sentence):
                hits.append((str(sc.get("scene_id") or ""), sentence.strip()))
    return hits


def strip_unverified_disclaimers(scenes: list[dict[str, Any]], allowance: int = 1) -> list[str]:
    """Remove not-verified boilerplate sentences from the narration (deterministic autofix).

    Sentences that talk about "this video" not having verified something are always removed;
    the first `allowance` other disclaimers are kept (a genuinely contested point, said once).
    A scene never loses its last sentence. Returns the removed sentences (for logs/tests).
    """
    from src.script_compaction import derive_subtitle_lines

    removed: list[str] = []
    kept = 0
    for sc in scenes:
        narration = str(sc.get("narration") or "")
        sentences = [s for s in _SENTENCE_SPLIT_RE.split(narration) if s.strip()]
        out: list[str] = []
        for i, sentence in enumerate(sentences):
            if is_unverified_disclaimer(sentence):
                meta = bool(META_VIDEO_RE.search(sentence))
                remaining = len(out) + (len(sentences) - i - 1)
                if (meta or kept >= allowance) and remaining > 0:
                    removed.append(sentence.strip())
                    continue
                kept += 1
            out.append(sentence)
        new_text = "".join(out).strip()
        if new_text != narration.strip():
            sc["narration"] = new_text
            sc["subtitle_lines"] = derive_subtitle_lines(new_text)
    return removed


_THANKS_RE = re.compile(r"ご視聴(?:いただき)?[、,]?\s*(?:本当に)?ありがとうございま(?:した|す)")


def select_closing_cta(planning_cfg: dict[str, Any], seed: str = "") -> str:
    """Pick a deterministic closing CTA variant per run so videos do not repeat identical boilerplate."""
    variants = [
        str(v).strip()
        for v in (planning_cfg.get("closing_cta_variants") or [])
        if str(v).strip()
    ]
    if variants:
        if not seed:
            return variants[0]
        import hashlib

        digest = hashlib.sha256(seed.encode("utf-8")).digest()
        return variants[int.from_bytes(digest[:4], "big") % len(variants)]
    return str(planning_cfg.get("closing_cta") or "").strip()


def ensure_closing_cta(scene: dict[str, Any], closing_cta: str) -> bool:
    """End the last scene with the thanks + like / subscribe request (`planning.closing_cta`).

    Left untouched when the narration already asks for both 高評価 and チャンネル登録. A bare
    thanks sentence the model wrote is replaced (not doubled). Returns True when changed.
    """
    from src.script_compaction import derive_subtitle_lines

    narration = str(scene.get("narration") or "").strip()
    if "高評価" in narration and "チャンネル登録" in narration:
        return False
    sentences = [s for s in _SENTENCE_SPLIT_RE.split(narration) if s.strip()]
    sentences = [s for s in sentences if not _THANKS_RE.search(s)]
    new_text = "".join(sentences).strip() + closing_cta.strip()
    scene["narration"] = new_text
    scene["subtitle_lines"] = derive_subtitle_lines(new_text)
    return True


def is_kana_reading(text: str) -> bool:
    """True when `text` consists only of hiragana/katakana (plus ー・ and spaces)."""
    return bool(_KANA_READING_RE.match((text or "").strip()))


def find_forbidden_channel_phrases(text: str) -> list[str]:
    """Return any forbidden third-party channel names or catchphrases found in text."""
    raw = (text or "").strip()
    if not raw:
        return []
    lowered = raw.lower()
    return [phrase for phrase in FORBIDDEN_CHANNEL_PHRASES if phrase.lower() in lowered]


def validate_script_quality(
    script_data: dict[str, Any],
    cfg: PipelineConfig,
    target_minutes: float,
    profile: DurationProfile | None = None,
) -> list[str]:
    """Verify narration length, anti-slide limits, map/document diversity and story beats."""
    errors: list[str] = []
    planning = cfg.planning
    scenes = script_data.get("scenes", [])
    if not scenes:
        return ["scenes list is empty"]

    prof = profile or compute_duration_profile(target_minutes, planning)
    gate_tolerance = float(planning.get("narration_gate_tolerance", 0.85))
    min_chars = int(prof.min_narration_chars * gate_tolerance)
    min_scenes = prof.min_scenes

    total_chars = sum(len((s.get("narration") or "").strip()) for s in scenes)
    if len(scenes) < min_scenes:
        errors.append(
            f"Scene count {len(scenes)} is below minimum {min_scenes} for {target_minutes} min target."
        )
    if total_chars < min_chars:
        errors.append(
            f"Total narration length {total_chars} chars is below {min_chars} chars needed for >={prof.min_minutes} min."
        )
    if prof.tier == "long" and total_chars > int(prof.max_narration_chars * 1.08):
        errors.append(
            f"Total narration length {total_chars} chars exceeds {int(prof.max_narration_chars * 1.08)} chars "
            f"for a {target_minutes} min target; trim repetition instead of padding."
        )

    first_narr = str(scenes[0].get("narration") or "").strip()
    for opener in GREETING_OPENERS:
        if first_narr.startswith(opener):
            errors.append(
                f"Scene {scenes[0].get('scene_id')} opens with a greeting/preamble ('{opener}…'); "
                "start with the paradox, number or mystery instead."
            )
            break

    overrides = script_data.get("reading_overrides")
    if isinstance(overrides, list):
        for idx, item in enumerate(overrides):
            if not isinstance(item, dict):
                continue
            reading = str(item.get("reading") or "")
            if not is_kana_reading(reading):
                errors.append(
                    f"reading_overrides[{idx}] ('{item.get('surface')}') reading '{reading}' must be hiragana/katakana only."
                )

    allowance = int(planning.get("max_unverified_sentences", 1))
    disclaimers = find_unverified_disclaimers(scenes)
    meta_hits = [(sid, sent) for sid, sent in disclaimers if META_VIDEO_RE.search(sent)]
    if len(disclaimers) > allowance or meta_hits:
        shown = "; ".join(f"{sid}: 「{sent[:40]}」" for sid, sent in (meta_hits or disclaimers)[:4])
        errors.append(
            f"Narration announces unverified points {len(disclaimers)}x (max {allowance}, never 'この動画では…'): {shown}. "
            "Drop these sentences and tell what the sources DO show instead (rewrite the scene around a verified fact)."
        )

    summary_count = sum(1 for s in scenes if s.get("visual_type") == "summary_card")
    if summary_count > 0:
        errors.append(
            f"Generic slide 'summary_card' is deprecated and disallowed (found {summary_count}); use an evidence-first visual_type such as 'illustration_diagram', 'earth_3d', or 'mesh_chart'."
        )

    for hit in find_forbidden_channel_phrases(str(script_data.get("video_title") or "")):
        errors.append(
            f"Forbidden third-party channel phrase '{hit}' in video_title; replace with a natural geography/history title."
        )

    for s in scenes:
        sid = s.get("scene_id")
        vtype = s.get("visual_type")
        vspec = s.get("visual_spec", {})

        text_checks: list[tuple[str, str]] = [
            ("narration", str(s.get("narration") or "")),
            ("chapter_title", str(s.get("chapter_title") or "")),
            ("visual_spec.headline", str(vspec.get("headline") or "")),
            ("visual_spec.callout_label", str(vspec.get("callout_label") or "")),
        ]
        for line in s.get("subtitle_lines") or []:
            text_checks.append(("subtitle_lines", str(line)))
        for tok in s.get("highlight_tokens") or []:
            text_checks.append(("highlight_tokens", str(tok)))
        for field_name, field_val in text_checks:
            for hit in find_forbidden_channel_phrases(field_val):
                errors.append(
                    f"Scene {sid} {field_name} contains forbidden channel phrase '{hit}'; use a natural, channel-neutral documentary closing instead."
                )
        map_ov = vspec.get("map_overlay") if isinstance(vspec.get("map_overlay"), dict) else {}
        show_coastline = bool(map_ov.get("show_coastline_highlight", False))
        for rt in vspec.get("routes") or []:
            if isinstance(rt, dict) and str(rt.get("kind") or "") == "coastline" and not show_coastline:
                errors.append(
                    f"Scene {sid} uses routes[].kind='coastline' without visual_spec.map_overlay.show_coastline_highlight=true; "
                    "remove the coastline route unless this scene specifically explains a coastline, port, or maritime topic."
                )
        mv = vspec.get("map_view")
        if isinstance(mv, dict) and "lat" in mv and "lon" in mv:
            mv_lat = float(mv["lat"])
            mv_lon = float(mv["lon"])
            if not is_in_japan_bounds(mv_lat, mv_lon):
                errors.append(
                    f"Scene {sid} map_view ({mv_lat}, {mv_lon}) is outside Japan coordinate bounds."
                )
            mv_zoom = int(mv.get("zoom", 9))
            for mk in vspec.get("markers") or []:
                mk_lat = float(mk["lat"])
                mk_lon = float(mk["lon"])
                if not is_in_japan_bounds(mk_lat, mk_lon):
                    errors.append(
                        f"Scene {sid} marker '{mk.get('name')}' ({mk_lat}, {mk_lon}) is outside Japan coordinate bounds."
                    )
                elif mv_zoom >= 11 and haversine_km(mv_lat, mv_lon, mk_lat, mk_lon) > 150.0:
                    errors.append(
                        f"Scene {sid} marker '{mk.get('name')}' is >150km from zoomed map_view center (zoom={mv_zoom})."
                    )
        if vtype == "literature_quote":
            lit = vspec.get("literature_card")
            if not isinstance(lit, dict):
                errors.append(f"Scene {s.get('scene_id')} has visual_type='literature_quote' without 'literature_card'.")
            else:
                for req_key in ("source_title", "author_or_institution", "excerpt_quote", "citation_text"):
                    if not (lit.get(req_key) or "").strip():
                        errors.append(
                            f"Scene {s.get('scene_id')} literature_card is missing non-empty '{req_key}'."
                        )
        elif vtype == "illustration_diagram":
            prompt_text = (vspec.get("illustration_prompt") or "").strip()
            query_text = (vspec.get("image_query") or "").strip()
            if not prompt_text and not query_text:
                errors.append(
                    f"Scene {s.get('scene_id')} has visual_type='illustration_diagram' without 'illustration_prompt' or 'image_query'."
                )
            callouts = vspec.get("diagram_callouts")
            if isinstance(callouts, list) and len(callouts) > 3:
                errors.append(
                    f"Scene {s.get('scene_id')} diagram_callouts has {len(callouts)} items; limit to at most 3."
                )

    if target_minutes >= 8:
        visual_types = {s.get("visual_type") for s in scenes}
        map_styles = {s.get("visual_spec", {}).get("map_style") for s in scenes}
        earth_count = sum(1 for s in scenes if s.get("visual_type") == "earth_3d")
        archive_photo_count = sum(
            1
            for s in scenes
            if s.get("visual_type")
            in {"photo_archive", "document_archive", "literature_quote", "illustration_diagram"}
        )
        lit_count = sum(
            1
            for s in scenes
            if s.get("visual_type") == "literature_quote"
            or isinstance(s.get("visual_spec", {}).get("literature_card"), dict)
        )

        min_archive = 3 if prof.tier != "long" else 5
        min_lit = 1 if prof.tier != "long" else 2

        if earth_count < 1:
            errors.append("Must include at least 1 'earth_3d' scene.")
        if archive_photo_count < min_archive:
            errors.append(
                f"Must include at least {min_archive} 'photo_archive'/'document_archive'/'literature_quote'/'illustration_diagram' scenes (got {archive_photo_count})."
            )
        if lit_count < min_lit:
            errors.append(f"Must include at least {min_lit} 'literature_quote' scene(s) with 'literature_card'.")
        if len(map_styles) < prof.min_distinct_map_styles:
            errors.append(
                f"Must use at least {prof.min_distinct_map_styles} distinct map_style values across scenes "
                f"(got {sorted(str(m) for m in map_styles)})."
            )
        if len(visual_types) < prof.min_distinct_visual_types:
            errors.append(
                f"Must use at least {prof.min_distinct_visual_types} distinct visual_type values across scenes "
                f"(got {sorted(str(v) for v in visual_types)})."
            )

        # Story-driven retention beats (see prompts/script.md 「物語ドライブ」).
        errors.extend(validate_story_beats(scenes, prof))
        opening_cfg = planning.get("opening") if isinstance(planning.get("opening"), dict) else {}
        if bool(opening_cfg.get("enforce_gate", False)):
            # Opt-in: a failed gate regenerates the whole (Opus) script, so pacing is a warning by default.
            errors.extend(validate_opening_pace(script_data, prof))
        if "reading_overrides" not in script_data:
            errors.append(
                "Missing top-level 'reading_overrides'. List difficult place/person/facility/document names "
                "with kana readings (use [] only if there are none)."
            )

    return errors


def autofix_script(
    script_data: dict[str, Any],
    plan: dict[str, Any] | None = None,
    unverified_allowance: int = 1,
    closing_cta: str = "",
) -> dict[str, Any]:
    """Deterministically repair slips that would otherwise trigger a full (Opus) regeneration.

    Only mechanical, content-neutral fixes: never invents narration, facts or scenes. It also
    fills every field the compact output contract lets the model omit (subtitle lines, source
    refs from ``source_ids``, map credits, empty placeholders — see ``src/script_compaction.py``)
    and removes "not verified in this video" boilerplate sentences.
    """
    from src.script_compaction import fill_script_defaults

    if not isinstance(script_data, dict):
        return script_data
    data = script_data
    scenes_all = [s for s in (data.get("scenes") or []) if isinstance(s, dict)]
    removed = strip_unverified_disclaimers(scenes_all, unverified_allowance)
    if removed:
        print(f"[script] autofix: removed {len(removed)} 'not verified' boilerplate sentence(s)", flush=True)
    if closing_cta.strip() and scenes_all:
        ensure_closing_cta(scenes_all[-1], closing_cta)
    # Before subtitle lines are derived, so the telop shows the 「？」 of every spoken question.
    mark_spoken_questions(scenes_all)
    fill_script_defaults(data, plan)
    overrides = data.get("reading_overrides")
    if overrides is None:
        data["reading_overrides"] = []
    elif isinstance(overrides, list):
        data["reading_overrides"] = [
            o for o in overrides if not isinstance(o, dict) or is_kana_reading(str(o.get("reading") or ""))
        ]
    scenes = [s for s in (data.get("scenes") or []) if isinstance(s, dict)]
    if scenes and str(scenes[0].get("story_beat") or "") in {"", "clue", "evidence", "hook", "intro"}:
        scenes[0]["story_beat"] = "cold_open"
    for sc in scenes:
        vspec = sc.get("visual_spec")
        if not isinstance(vspec, dict):
            continue
        callouts = vspec.get("diagram_callouts")
        if isinstance(callouts, list) and len(callouts) > 3:
            vspec["diagram_callouts"] = callouts[:3]
        map_ov = vspec.get("map_overlay") if isinstance(vspec.get("map_overlay"), dict) else {}
        if isinstance(vspec.get("routes"), list) and not bool(map_ov.get("show_coastline_highlight", False)):
            vspec["routes"] = [
                r for r in vspec["routes"] if not (isinstance(r, dict) and str(r.get("kind") or "") == "coastline")
            ]
        if isinstance(vspec.get("markers"), list):
            kept = []
            for mk in vspec["markers"]:
                try:
                    if is_in_japan_bounds(float(mk["lat"]), float(mk["lon"])):
                        kept.append(mk)
                except (KeyError, TypeError, ValueError):
                    kept.append(mk)  # let schema validation report malformed markers
            vspec["markers"] = kept
    return data


def validate_list_variety(script_data: dict[str, Any]) -> list[str]:
    """〇選 videos: the city chapters must not open with the same template (「第N選は〜。人口は〜」).

    Compares the first sentence of each city chapter: 3+ chapters starting with the same 4
    characters (after digits → N) are flagged (cheap, deterministic; logged as a warning).
    """
    if str(script_data.get("format_type") or "") != "multi_city_list":
        return []
    openings: list[str] = []
    seen_chapters: set[Any] = set()
    for sc in script_data.get("scenes") or []:
        ch = sc.get("chapter_no")
        if ch in (0, 99, None) or ch in seen_chapters:
            continue
        seen_chapters.add(ch)
        first = _SENTENCE_SPLIT_RE.split(str(sc.get("narration") or "").strip())[0]
        openings.append(re.sub(r"[0-9０-９一二三四五六七八九十]+", "N", first))
    if len(openings) < 3:
        return []
    heads = [o[:4] for o in openings if len(o) >= 4]  # 「第N選は」「第Nの街」: the template part
    repeated = {h for h in heads if heads.count(h) >= 3}
    if repeated:
        return [
            "〇選 city chapters open with the same template "
            f"({', '.join(sorted(repeated))}…); vary the entry per city (a number / a person / an old map / today's street)."
        ]
    return []


_SPOKEN_QUESTION_RE = re.compile(r"(でしょうか|ますか|でしょう|のか)。")
_QUESTION_TAIL_RE = re.compile(r"(？|\?|でしょうか|ますか|だろうか|のか)[。」』]?$")
_ROSTER_RE = re.compile(r"(1つ目は|一つ目は|ひとつ目は|2つ目は|二つ目は|ふたつ目は|第一に|まず1つ目)")


def mark_spoken_questions(scenes: list[dict[str, Any]]) -> int:
    """「〜でしょうか。」 → 「〜でしょうか？」 in narration (and already-written subtitle lines).

    The measured hit was the only run whose chapter ends showed a 「？」 in the burned-in
    subtitles (71 % of its watch time had captions off): the open question is *seen*, not only
    heard. Orthographic only — words, facts and sentence count are unchanged. 「のか。」 is
    converted only when it ends the sentence after a question word (なぜ/どう/何/どこ/いつ/誰).
    """
    changed = 0

    def _fix(text: str) -> str:
        nonlocal changed
        out: list[str] = []
        for sent in _SENTENCE_SPLIT_RE.split(text):
            m = _SPOKEN_QUESTION_RE.search(sent)
            if m and m.end() == len(sent.rstrip()):
                if m.group(1) == "でしょう":  # 「〜でしょう。」 is a conjecture, not a question
                    out.append(sent)
                    continue
                if m.group(1) == "のか" and not re.search(r"(なぜ|どう|何|なに|どこ|いつ|誰|どれ|どちら)", sent):
                    out.append(sent)
                    continue
                stripped = sent.rstrip()
                sent = stripped[:-1] + "？" + sent[len(stripped):]
                changed += 1
            out.append(sent)
        return "".join(out)

    for sc in scenes:
        if not isinstance(sc, dict):
            continue
        sc["narration"] = _fix(str(sc.get("narration") or ""))
        lines = sc.get("subtitle_lines")
        if isinstance(lines, list) and lines:
            before = changed
            sc["subtitle_lines"] = [_fix(str(line)) for line in lines]
            changed = before  # count each sentence once (narration)
    return changed


def measure_opening(timings: dict[str, Any], planning: dict[str, Any]) -> dict[str, Any]:
    """Rendered opening length from ``05_timings.json`` vs ``planning.opening`` (seconds).

    The script-side check counts characters; this one measures what viewers get (lead-ins,
    padding and the real speech rate included). Returns ``{cold_open_sec, intro_sec,
    intro_scenes, chapter1_start_sec, warnings}``.
    """
    cfg = planning.get("opening") if isinstance(planning.get("opening"), dict) else {}
    scenes = [s for s in (timings.get("scenes") or []) if isinstance(s, dict)]
    intro = [s for s in scenes if s.get("chapter_no") == 0]
    if not scenes or not intro:
        return {}
    cold = float(scenes[0].get("scene_duration_sec") or 0.0)
    intro_sec = sum(float(s.get("scene_duration_sec") or 0.0) for s in intro)
    total = float(timings.get("total_duration_sec") or 0.0)
    intro_budget = max(30.0, min(float(cfg.get("intro_max_sec", 50)), total * 0.09 if total else 50.0))
    cold_budget = float(cfg.get("cold_open_max_sec", 16))
    warnings: list[str] = []
    if cold > cold_budget * 1.1:
        warnings.append(f"Rendered cold open is {cold:.1f} s (budget {cold_budget:g} s).")
    if intro_sec > intro_budget * 1.1:
        warnings.append(
            f"Rendered intro is {intro_sec:.1f} s in {len(intro)} scenes (budget {intro_budget:g} s); "
            "chapter 1 starts late."
        )
    return {
        "cold_open_sec": round(cold, 1),
        "intro_sec": round(intro_sec, 1),
        "intro_scenes": len(intro),
        "chapter1_start_sec": round(intro_sec + float(timings.get("intro_lead_in_sec") or 0.0), 1),
        "warnings": warnings,
    }


def validate_opening_pace(script_data: dict[str, Any], prof: DurationProfile) -> list[str]:
    """Chapter-0 pacing against the opening budget (soft by default; see planning.opening).

    Measured on the hit (12:11, CTR 9.5 %): retention fell in 0:00–1:00, then stayed flat at
    ~40 % to the end. Its intro ran 84 s in 3 scenes (one cut in the first minute), defined
    3 statistical yardsticks at ~0:45 and then listed the 3 answers as a roster.
    """
    scenes = [s for s in (script_data.get("scenes") or []) if isinstance(s, dict)]
    intro = [s for s in scenes if s.get("chapter_no") == 0]
    if not scenes or not intro:
        return []
    warnings: list[str] = []
    per_sec = prof.chars_per_minute / 60.0
    first = str(scenes[0].get("narration") or "")
    if len(first) > prof.cold_open_max_chars * 1.25:
        warnings.append(
            f"Cold open {scenes[0].get('scene_id')} is {len(first)} chars (≈{len(first) / per_sec:.0f} s); "
            f"keep it ≤ {prof.cold_open_max_chars} chars so the first cut lands by ~0:16."
        )
    if not re.search(r"[0-9０-９]|[一二三四五六七八九十百千万]+(?:人|倍|年|km|m|メートル|キロ)", first):
        warnings.append("Cold open has no number: state the gap number the thumbnail shows within 15 s.")
    total = sum(len(str(s.get("narration") or "")) for s in intro)
    if total > prof.intro_max_chars * 1.2:
        warnings.append(
            f"Intro (chapter 0) is {total} chars ≈ {total / per_sec:.0f} s; budget {prof.intro_max_chars} chars "
            f"(≈{prof.intro_max_chars / per_sec:.0f} s) — chapter 1 should start before ~1:00."
        )
    if not (prof.intro_scenes_min <= len(intro) <= prof.intro_scenes_max):
        warnings.append(
            f"Intro has {len(intro)} scenes; use {prof.intro_scenes_min}–{prof.intro_scenes_max} short scenes "
            "(a visual change every ≤ 20 s)."
        )
    long_scenes = [
        str(s.get("scene_id")) for s in intro if len(str(s.get("narration") or "")) > prof.intro_scene_max_chars * 1.3
    ]
    if long_scenes:
        warnings.append(
            f"Intro scene(s) {', '.join(long_scenes)} exceed {prof.intro_scene_max_chars} chars (≈20 s per visual)."
        )
    vtypes = [str(s.get("visual_type") or "") for s in intro]
    if len(set(vtypes)) < len(vtypes):
        warnings.append("Intro scenes repeat a visual_type; give each intro scene a different visual.")
    if any(_ROSTER_RE.search(str(s.get("narration") or "")) for s in intro):
        warnings.append(
            "Intro lists the clues as an answer roster (「1つ目は…2つ目は…」); ask them as questions and keep the answers for the chapters."
        )
    return warnings


def validate_open_loops(script_data: dict[str, Any], min_ratio: float = 0.6) -> list[str]:
    """Body chapters should end on an open question (the hit: 4/5, the other 23 runs: median ~45 %).

    The last body chapter hands over to the conclusion and is not counted.
    """
    scenes = [s for s in (script_data.get("scenes") or []) if isinstance(s, dict)]
    ends: list[tuple[Any, bool]] = []
    for i, sc in enumerate(scenes[:-1]):
        ch = sc.get("chapter_no")
        if ch in (0, 99, None) or scenes[i + 1].get("chapter_no") == ch:
            continue
        if scenes[i + 1].get("chapter_no") == 99:
            continue
        sents = [s.strip() for s in _SENTENCE_SPLIT_RE.split(str(sc.get("narration") or "")) if s.strip()]
        ends.append((ch, any(_QUESTION_TAIL_RE.search(s) for s in sents[-2:])))
    if len(ends) < 2:
        return []
    open_count = sum(1 for _, ok in ends if ok)
    if open_count / len(ends) < min_ratio:
        closed = [str(ch) for ch, ok in ends if not ok]
        return [
            f"Only {open_count}/{len(ends)} body chapters end on an open question (chapters {', '.join(closed)} close flat); "
            "end each with the plan's bridge_question as a spoken question."
        ]
    return []


def validate_story_beats(scenes: list[dict[str, Any]], prof: DurationProfile) -> list[str]:
    """Check the cold open → re-hooks → aha reveal → viewer question retention structure."""
    errors: list[str] = []
    beats = [str(s.get("story_beat") or "") for s in scenes]
    if not any(beats):
        return [
            "No scene has 'story_beat'. Tag every scene (cold_open, clue, evidence, episode, rehook, "
            "aha_reveal, payoff, viewer_question, conclusion …)."
        ]
    if beats[0] != "cold_open":
        errors.append("The first scene must have story_beat='cold_open' (mystery/paradox first, no greeting).")
    if "aha_reveal" not in beats:
        errors.append("Add at least one story_beat='aha_reveal' scene where overlaid maps/data resolve the mystery.")
    rehooks = beats.count("rehook")
    if rehooks < prof.retention_beats:
        errors.append(
            f"Need {prof.retention_beats} story_beat='rehook' scene(s) in the middle of the video (got {rehooks})."
        )
    if rehooks and prof.retention_beats >= 2:
        n = len(beats)
        positions = [i / max(1, n - 1) for i, b in enumerate(beats) if b == "rehook"]
        if not any(0.2 <= pos <= 0.5 for pos in positions) or not any(0.5 < pos <= 0.85 for pos in positions):
            errors.append(
                "Place re-hooks around 1/3 and 2/3 of the video (story_beat='rehook' in both halves of the body)."
            )
    if "viewer_question" not in beats:
        errors.append("Add a story_beat='viewer_question' scene that invites viewers to comment (near the end).")
    return errors


def _resolve_script_profile(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    plan: dict[str, Any],
    duration_minutes: float | None,
    length_preset: str | None,
) -> DurationProfile:
    if duration_minutes is None and not length_preset:
        meta_minutes = load_run_meta(run_paths).get("target_duration_minutes")
        if meta_minutes:
            duration_minutes = float(meta_minutes)
    target = resolve_target_minutes(cfg.planning, duration_minutes, length_preset)
    theme = plan.get("theme", {}) if isinstance(plan, dict) else {}
    fmt = str(theme.get("format_type") or "")
    item_count: int | None = None
    if fmt == "multi_city_list":
        item_count = len([c for c in plan.get("chapters", []) or [] if isinstance(c, dict)]) or len(
            theme.get("featured_places") or []
        ) or None
    return compute_duration_profile(target, cfg.planning, format_type=fmt, item_count=item_count)


def run_script_stage(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    duration_minutes: float | None = None,
    agy_runner: BaseLLMRunner | None = None,
    length_preset: str | None = None,
) -> dict[str, Any]:
    """Generate and validate 02_script.json from 01_plan.json."""
    if not run_paths.plan_file.exists():
        raise FileNotFoundError(f"01_plan.json not found in {run_paths.root}. Run 'plan' stage first.")

    plan_text = run_paths.plan_file.read_text(encoding="utf-8")
    plan_obj = json.loads(plan_text)
    style_ref = load_stage_style_reference(cfg, "script")
    profile = _resolve_script_profile(cfg, run_paths, plan_obj, duration_minutes, length_preset)
    (run_paths.logs_dir / "duration_profile.json").write_text(
        json.dumps(profile.as_prompt_vars(), ensure_ascii=False, indent=2), encoding="utf-8"
    )

    from src.script_compaction import format_source_catalog

    # primary_sources reach the model once, as a numbered catalog without URLs / notes; scenes
    # cite them by index (`source_ids`) and autofix expands the full refs from the plan.
    plan_for_prompt = compact_plan_for_script(plan_obj)
    closing_cta = select_closing_cta(cfg.planning if isinstance(cfg.planning, dict) else {}, seed=run_paths.run_id)
    prompt_text = render_prompt_template(
        cfg.resolve_path(cfg.prompts["script"]),
        {
            "style_reference": style_ref,
            # Minified: the plan is ~30% smaller without indentation; content is unchanged.
            "plan_json": compact_json(plan_for_prompt),
            "source_catalog": format_source_catalog(plan_obj),
            "closing_cta": closing_cta,
            **profile.as_prompt_vars(),
        },
    )
    allowance = int(cfg.planning.get("max_unverified_sentences", 1))

    enforce_gates = bool(cfg.planning.get("enforce_quality_gates", True))
    validator = (
        (lambda data: validate_script_quality(data, cfg, profile.target_minutes, profile))
        if enforce_gates
        else None
    )

    runner = agy_runner or create_llm_runner(cfg)
    script_data = runner.run_json_prompt(
        stage="script",
        prompt_text=prompt_text,
        schema_path=cfg.resolve_path(cfg.schemas["script"]),
        logs_dir=run_paths.logs_dir,
        extra_validator=validator,
        timeout_override=scale_timeout(runner.base_timeout(), profile, "script"),
        autofix=lambda data: autofix_script(data, plan_obj, allowance, closing_cta),
    )
    run_paths.script_file.write_text(
        json.dumps(script_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    total_chars = sum(len((s.get("narration") or "").strip()) for s in script_data["scenes"])
    # Soft checks: logged (and visible in run_meta) instead of forcing a full Opus regeneration.
    warnings = [
        *validate_list_variety(script_data),
        *validate_opening_pace(script_data, profile),
        *validate_open_loops(script_data, float((cfg.planning.get("opening") or {}).get("open_loop_min_ratio", 0.6))),
    ]
    for w in warnings:
        print(f"[script] warning: {w}", flush=True)
    save_run_meta(
        run_paths,
        {
            "last_completed_stage": "script",
            "scene_count": len(script_data["scenes"]),
            "narration_chars": total_chars,
            "target_duration_minutes": profile.target_minutes,
            "duration_tier": profile.tier,
            "estimated_duration_minutes": round(total_chars / profile.chars_per_minute, 1),
            "script_warnings": warnings,
        },
    )
    return script_data
