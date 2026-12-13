"""Shorts stage: cut 1-2 vertical YouTube Shorts (1080x1920, ~35-55 s) from a finished run.

Pipeline (all artifacts stay inside the run):

1. spec   – ONE LLM call designs every Short (hook, segments, captions, cover copy, title,
            hashtags) from compact digests of 01_plan.json / 02_script.json
            → runs/<run_id>/07_shorts/shorts.json  (deterministic fallback when offline)
2. voice  – per-segment TTS with the same backend chain and TTS-only reading dictionary as the
            long-form (config/pronunciation_dict.yaml + script + per-Short reading_overrides)
            → 07_shorts/<short_id>/audio/seg_NN.wav + timeline.json
3. render – Remotion `ShortVideo` (vertical, reuses the run's scene visuals) and `ShortCover`
            → out/shorts/<short_id>/video.mp4 + thumbnail.png
4. meta   – Shorts title (#Shorts), description with the link-back to the long-form video,
            short credits → out/shorts/<short_id>/youtube_metadata.json + youtube_post.txt

`pipeline.py shorts --run-id <id>` runs this on any existing run; `--render-only` (used by the
GitHub Actions workflow) skips steps 1-2 and renders the staged spec/audio.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.assets.description_builder import summarize_credits
from src.config import PipelineConfig, resolve_browser_executable, resolve_ffmpeg_executables
from src.llm_context import (
    compact_json,
    load_stage_style_reference,
    summarize_plan_for_shorts,
    summarize_script_for_shorts,
)
from src.llm_runner import BaseLLMRunner, LLMExecutionError, create_llm_runner
from src.prompt_loader import render_prompt_template
from src.run_manager import RunPaths, save_run_meta
from src.schema_validator import assert_valid_json, validate_json
from src.stages.render_stage import _resolve_remotion_cli, stage_assets_for_remotion
from src.stages.script_stage import (
    GREETING_OPENERS,
    find_forbidden_channel_phrases,
    is_kana_reading,
    mark_spoken_questions,
)
from tts.audio_probe import measure_audio_duration
from tts.text_utils import split_japanese_sentences

JST = timezone(timedelta(hours=9))

DEFAULT_SHORTS_SETTINGS: dict[str, Any] = {
    "enabled": True,
    "count": 2,
    "width": 1080,
    "height": 1920,
    "fps": 30,
    "composition_id": "ShortVideo",
    "cover_composition_id": "ShortCover",
    "min_seconds": 38,
    "max_seconds": 48,
    "chars_per_second": 5.2,
    "lead_in_sec": 0.15,
    "segment_padding_sec": 0.14,
    "end_card_sec": 1.5,
    "crf": 23,
    "bgm_volume": 0.09,
    "render_timeout_sec": 1800,
    "default_hashtags": ["#Shorts", "#地理", "#見えてくる地理"],
    "tts_overrides": {},
    "quality": {},
}

# Stayed-to-watch guards (docs/hit_analysis.md §9, 24 Shorts measured 2026-12-07). Overridable in
# config/pipeline.yaml → shorts.quality.
DEFAULT_SHORTS_QUALITY: dict[str, Any] = {
    # The first 2 seconds: words that made viewers swipe (DID 29.9 %, ゼロメートル 24.3 %, 暗渠 27.7 %).
    "opening_jargon": ["DID", "人口集中地区", "都市雇用圏", "パーミル", "ゼロメートル", "暗渠", "盛土", "密度"],
    # Segments 0-1: area units / criteria definitions (4 Shorts, mean stayed-to-watch 35 % vs 52 %).
    "early_heavy_terms": ["平方キロ", "平方メートル", "㎡", "㎢", "ヘクタール", "基準は", "とされます"],
    "early_segments": 2,
    # myth_bust lost to its sibling Short in 5/5 runs (mean stayed-to-watch 41.6 % vs 56.2 %).
    "discouraged_angles": ["myth_bust"],
    # Denial / premise-debunking phrasing in short_02 dropped stayed-to-watch to 22-30 %.
    "discouraged_hook_patterns": ["生まれつき", "広いだけ", "の事実", "だけ？", "のせい？"],
    # Hooks without a concrete number: 45.3 % vs 51.3 %; one number in segments 0-1: 42.7 %.
    "require_number_in_hook": True,
    # Flat declarative spoilers ("〜は155年前まで川でした。" 24.3 % stayed-to-watch) lose viewers.
    "require_hook_tension": True,
    # Ensure prominent population numbers in Short hooks/covers match or derive from the main script.
    "verify_hook_numbers_in_script": True,
}

ANGLE_ORDER = ("cold_open_mystery", "aha_reveal", "surprising_number", "comparison", "myth_bust")
_PREFERRED_VISUALS = (
    "map_elevation",
    "map_hydrology",
    "map_vector_compare",
    "map_historical_compare",
    "map_route",
    "map_standard",
    "map_choropleth",
    "earth_3d",
    "map_aerial",
)


# --------------------------------------------------------------------------------------------
# settings
# --------------------------------------------------------------------------------------------


def shorts_settings(cfg: PipelineConfig) -> dict[str, Any]:
    raw = (cfg.raw.get("shorts") or {}) if isinstance(cfg.raw, dict) else {}
    merged = copy.deepcopy(DEFAULT_SHORTS_SETTINGS)
    merged.update({k: v for k, v in raw.items() if v is not None})
    return merged


def char_budget(settings: dict[str, Any]) -> tuple[int, int]:
    cps = float(settings.get("chars_per_second", 6.6))
    end_card = float(settings.get("end_card_sec", 2.4))
    lo = int((float(settings["min_seconds"]) - end_card) * cps * 0.92)
    hi = int((float(settings["max_seconds"]) - end_card) * cps)
    return max(120, lo), max(lo + 40, hi)


def _load_json(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


# --------------------------------------------------------------------------------------------
# captions / normalisation helpers
# --------------------------------------------------------------------------------------------

_BREAK_AFTER = "、。！？!?」』）)"


def split_caption_lines(text: str, max_len: int = 16) -> list[str]:
    """Split narration into short caption lines at punctuation (never inside numbers)."""
    clean = " ".join((text or "").split())
    lines: list[str] = []
    cur = ""
    for ch in clean:
        cur += ch
        if ch in _BREAK_AFTER and len(cur) >= 5:
            lines.append(cur)
            cur = ""
        elif len(cur) >= max_len and not ch.isdigit():
            lines.append(cur)
            cur = ""
    if cur.strip():
        if lines and len(cur) <= 3:
            lines[-1] += cur
        else:
            lines.append(cur)
    out = [ln.strip().rstrip("、") for ln in lines if ln.strip()]
    return out or [clean[:max_len]]


SHORT_COPY_FIELDS = ("title", "hook_text", "cover_top", "cover_bottom", "cover_emphasis", "description_lead", "cta_text")


def reconcile_short_facts(short: dict[str, Any], narration: str) -> list[str]:
    """Make reversal years in the Short's copy / narration match the main video's narration."""
    from src.fact_consistency import reconcile_event_years

    notes: list[str] = []
    for key in SHORT_COPY_FIELDS:
        if isinstance(short.get(key), str):
            short[key], n = reconcile_event_years(short[key], narration)
            notes += n
    for seg in [s for s in short.get("segments") or [] if isinstance(s, dict)]:
        for key in ("narration", "on_screen_text"):
            if isinstance(seg.get(key), str):
                seg[key], n = reconcile_event_years(seg[key], narration)
                notes += n
        if isinstance(seg.get("caption_lines"), list):
            fixed = []
            for line in seg["caption_lines"]:
                line, n = reconcile_event_years(str(line), narration)
                fixed.append(line)
                notes += n
            seg["caption_lines"] = fixed
    return list(dict.fromkeys(notes))


def autofix_shorts(payload: dict[str, Any], script_data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Content-neutral repairs so trivial slips never cost a re-generation.

    With ``script_data``, reversal years in the Shorts copy follow the main narration
    (:mod:`src.fact_consistency`).
    """
    from src.fact_consistency import script_narration

    narration = script_narration(script_data) if script_data else ""
    for idx, short in enumerate([s for s in payload.get("shorts") or [] if isinstance(s, dict)]):
        if narration:
            fact_notes = reconcile_short_facts(short, narration)
            for note in fact_notes:
                print(f"[shorts] short_{idx + 1:02d}: {note}", flush=True)
        short["short_id"] = f"short_{idx + 1:02d}"
        title = " ".join(str(short.get("title") or "").split())
        if title and "#shorts" not in title.lower():
            title = f"{title} #Shorts"
        short["title"] = title[:100]
        tags = []
        for tag in short.get("hashtags") or []:
            t = "#" + re.sub(r"[\s#]+", "", str(tag))
            if len(t) > 1 and t.lower() not in {x.lower() for x in tags}:
                tags.append(t[:31])
        if "#shorts" not in {t.lower() for t in tags}:
            tags.insert(0, "#Shorts")
        short["hashtags"] = tags[:6]
        segs = [s for s in short.get("segments") or [] if isinstance(s, dict)]
        mark_spoken_questions(segs)
        if not short.get("source_scene_ids"):
            short["source_scene_ids"] = list(
                dict.fromkeys(str(s.get("visual_scene_id")) for s in segs if s.get("visual_scene_id"))
            )[:8]
        for seg in segs:
            lines = [str(x).strip() for x in (seg.get("caption_lines") or []) if str(x).strip()]
            if not lines or any(len(x) > 24 for x in lines) or len(lines) > 5:
                lines = split_caption_lines(str(seg.get("narration") or ""))[:5]
            seg["caption_lines"] = [x[:24] for x in lines]
            if seg.get("on_screen_text"):
                seg["on_screen_text"] = str(seg["on_screen_text"])[:14]
        if isinstance(short.get("reading_overrides"), list):
            short["reading_overrides"] = [
                r for r in short["reading_overrides"] if isinstance(r, dict) and is_kana_reading(str(r.get("reading") or ""))
            ][:12]
        short["cta_text"] = str(short.get("cta_text") or "続きは本編で")[:18]
    return payload


_HOOK_NUMBER_RE = re.compile(r"[0-9０-９]|[一二三四五六七八九十百千]+(?:万|倍|割|年|人|か所|県|市|駅|本|分の)")
_HOOK_TENSION_RE = re.compile(r"(なぜ|どうして|？|\?|のに|なのに|より|差|逆転|だけ|ゼロ|ない|実は|ところが|しかし|秘密|謎|矛盾|vs|VS|一番|最大|日本一|県内一|第[0-9０-９一二三四五]|[0-9０-９]+位|倍|かつて|当時)")
_FLAT_DECLARATIVE_END_RE = re.compile(r"(?:でした|だった|です|ます)[。．]?$")
_POP_NUM_RE = re.compile(
    r"(?P<man>[0-9０-９]+(?:\.[0-9０-９]+)?)\s*万(?:\s*(?P<sen>[0-9０-９]+)\s*千)?(?:\s*(?P<rem>[0-9０-９,，]+))?\s*人"
    r"|(?P<raw>[0-9０-９]{1,3}(?:[,，][0-9０-９]{3})+)\s*人"
)


def _to_ascii_digits(text: str) -> str:
    return text.translate(str.maketrans("０１２３４５６７８９，．", "0123456789,."))


def _extract_population_numbers(text: str) -> list[tuple[str, float]]:
    """Extract (surface, numeric_value) for population figures like '98万人' / '51万8,000人' / '518,000人'."""
    results: list[tuple[str, float]] = []
    for m in _POP_NUM_RE.finditer(text or ""):
        surf = m.group(0)
        if m.group("man"):
            val = float(_to_ascii_digits(m.group("man"))) * 10000.0
            if m.group("sen"):
                val += float(_to_ascii_digits(m.group("sen"))) * 1000.0
            elif m.group("rem"):
                rem = _to_ascii_digits(m.group("rem")).replace(",", "")
                if rem.isdigit():
                    val += float(rem)
            results.append((surf, val))
        elif m.group("raw"):
            raw = _to_ascii_digits(m.group("raw")).replace(",", "")
            if raw.isdigit():
                val = float(raw)
                if val >= 1000:
                    results.append((surf, val))
    return results


def find_ungrounded_short_numbers(short: dict[str, Any], script_data: dict[str, Any]) -> list[str]:
    """Return population numbers in Short hook/cover that neither appear in nor derive from main narration."""
    main_text = " ".join(str(sc.get("narration") or "") for sc in (script_data.get("scenes") or []))
    main_vals = [v for _, v in _extract_population_numbers(main_text)]
    if not main_vals:
        return []
    segs = [s for s in short.get("segments") or [] if isinstance(s, dict)]
    first_narr = str((segs[0] if segs else {}).get("narration") or "")
    probe_text = " ".join(
        [str(short.get("hook_text") or ""), str(short.get("cover_bottom") or ""), first_narr]
    )
    ungrounded: list[str] = []
    for surf, val in _extract_population_numbers(probe_text):
        tol = max(1500.0, val * 0.06)
        direct_hit = any(abs(mv - val) <= tol for mv in main_vals)
        if direct_hit:
            continue
        diff_hit = any(
            abs(abs(a - b) - val) <= tol
            for idx_a, a in enumerate(main_vals)
            for b in main_vals[idx_a + 1 :]
        )
        if not diff_hit and surf not in ungrounded:
            ungrounded.append(surf)
    return ungrounded


def shorts_quality(settings: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(DEFAULT_SHORTS_QUALITY)
    merged.update({k: v for k, v in (settings.get("quality") or {}).items() if v is not None})
    return merged


def validate_shorts(
    payload: dict[str, Any],
    script_data: dict[str, Any],
    *,
    count: int,
    settings: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    shorts = [s for s in payload.get("shorts") or [] if isinstance(s, dict)]
    if len(shorts) != count:
        errors.append(f"Return exactly {count} short(s) in 'shorts' (got {len(shorts)}).")
    scene_ids = {sc.get("scene_id") for sc in script_data.get("scenes") or []}
    lo, hi = char_budget(settings)
    quality = shorts_quality(settings)
    discouraged = set(quality.get("discouraged_angles") or [])
    early_n = max(1, int(quality.get("early_segments") or 2))
    angles: list[str] = []
    scene_sets: list[set[str]] = []
    for i, short in enumerate(shorts):
        segs = [s for s in short.get("segments") or [] if isinstance(s, dict)]
        total = sum(len(str(s.get("narration") or "").strip()) for s in segs)
        if total < lo or total > hi:
            errors.append(
                f"shorts[{i}] narration totals {total} chars; keep it within {lo}-{hi} chars "
                f"({settings['min_seconds']}-{settings['max_seconds']} s)."
            )
        first = str((segs[0] if segs else {}).get("narration") or "").strip()
        if len(first) > 40:
            errors.append(f"shorts[{i}].segments[0].narration is {len(first)} chars; the hook must be <= 28-40 chars.")
        jargon_hits = [w for w in quality.get("opening_jargon") or [] if w in first]
        if jargon_hits:
            errors.append(
                f"shorts[{i}].segments[0].narration uses jargon ({', '.join(jargon_hits)}) in the first 2 seconds; "
                "open with plain Japanese + well-known place/number instead."
            )
        if quality.get("require_number_in_hook") and first and not _HOOK_NUMBER_RE.search(first):
            errors.append(
                f"shorts[{i}].segments[0].narration has no concrete number; open with a gap the viewer can see "
                "(e.g. 「高松より松山の方が、9万4千人も人口が多い。なぜ？」)."
            )
        if (
            quality.get("require_hook_tension")
            and first
            and _FLAT_DECLARATIVE_END_RE.search(first)
            and not _HOOK_TENSION_RE.search(first)
        ):
            errors.append(
                f"shorts[{i}].segments[0].narration is a flat declarative spoiler without a question or contrast "
                "(e.g. 「〜でした。」 lost 75%+ viewers); add a paradox/contrast or end with a question."
            )
        early = "".join(str(s.get("narration") or "") for s in segs[:early_n])
        heavy = [w for w in quality.get("early_heavy_terms") or [] if w in early]
        if heavy:
            errors.append(
                f"shorts[{i}] segments 1-{early_n} use area units / definitions ({', '.join(heavy)}); "
                "keep the first 5 seconds on the contrast between two places and one rounded number."
            )
        if str(short.get("angle") or "") in discouraged:
            errors.append(
                f"shorts[{i}].angle '{short.get('angle')}' loses viewers (denying a premise they never held); "
                "use cold_open_mystery / comparison / surprising_number with two well-known places and a number gap."
            )
        hook_blob = f"{first} {short.get('hook_text') or ''} {short.get('title') or ''}"
        bad_patterns = [p for p in quality.get("discouraged_hook_patterns") or [] if p and p in hook_blob]
        if bad_patterns:
            errors.append(
                f"shorts[{i}] uses premise-denial/weak hook phrasing ({', '.join(bad_patterns)}); "
                "frame around two well-known places and a concrete number gap instead."
            )
        if quality.get("verify_hook_numbers_in_script"):
            ungrounded = find_ungrounded_short_numbers(short, script_data)
            if ungrounded:
                errors.append(
                    f"shorts[{i}] hook/cover uses population figure(s) not grounded in the main script "
                    f"({', '.join(ungrounded)}); use numbers spoken in (or directly differenced from) the main narration."
                )
        if any(first.startswith(g) for g in GREETING_OPENERS):
            errors.append(f"shorts[{i}] opens with a greeting/preamble; start with the question or number.")
        for j, seg in enumerate(segs):
            if seg.get("visual_scene_id") not in scene_ids:
                errors.append(f"shorts[{i}].segments[{j}].visual_scene_id '{seg.get('visual_scene_id')}' is not a scene id.")
        for field in ("title", "hook_text", "description_lead", "cover_top", "cover_bottom"):
            for hit in find_forbidden_channel_phrases(str(short.get(field) or "")):
                errors.append(f"shorts[{i}].{field} contains forbidden channel phrase '{hit}'.")
        for seg in segs:
            for hit in find_forbidden_channel_phrases(str(seg.get("narration") or "")):
                errors.append(f"shorts[{i}] narration contains forbidden channel phrase '{hit}'.")
        angles.append(str(short.get("angle") or ""))
        scene_sets.append({str(s.get("visual_scene_id")) for s in segs} | set(short.get("source_scene_ids") or []))
    if len(shorts) == 2:
        if angles[0] == angles[1]:
            errors.append("The two shorts must use different 'angle' values (one surprise per short).")
        inter = scene_sets[0] & scene_sets[1]
        if scene_sets[0] and len(inter) > max(1, len(scene_sets[0]) // 2):
            errors.append(f"The two shorts reuse too many of the same scenes ({sorted(inter)}); cut a different moment.")
    return errors


# --------------------------------------------------------------------------------------------
# deterministic fallback (offline / LLM failure)
# --------------------------------------------------------------------------------------------


def _scene_score_for_visual(sc: dict[str, Any], map_data: dict[str, Any] | None) -> int:
    geo = ((map_data or {}).get("scenes") or {}).get(sc.get("scene_id"), {})
    score = 0
    if sc.get("visual_type") in _PREFERRED_VISUALS:
        score += 3
    if geo.get("backdrop_path") or geo.get("earth_texture_path"):
        score += 2
    return score


def _trim_sentences(text: str, budget: int) -> str:
    out = ""
    for sent in split_japanese_sentences(text or ""):
        if len(out) + len(sent) > budget and out:
            break
        out += sent
    return out[: max(budget, 20)]


def build_fallback_shorts(
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    map_data: dict[str, Any] | None,
    *,
    count: int,
    settings: dict[str, Any],
) -> dict[str, Any]:
    scenes = [s for s in script_data.get("scenes") or [] if isinstance(s, dict)]
    theme = (plan_data or {}).get("theme") or {}
    place = str(theme.get("target_place") or script_data.get("target_place") or "").split("（")[0][:12]
    by_beat: dict[str, list[dict[str, Any]]] = {}
    for sc in scenes:
        by_beat.setdefault(str(sc.get("story_beat") or ""), []).append(sc)
    lo, hi = char_budget(settings)
    target = (lo + hi) // 2

    def pick(beats: tuple[str, ...], exclude: set[str]) -> list[dict[str, Any]]:
        chosen: list[dict[str, Any]] = []
        for beat in beats:
            for sc in by_beat.get(beat, []):
                if sc.get("scene_id") not in exclude and sc not in chosen:
                    chosen.append(sc)
        return chosen

    plans = [
        ("cold_open_mystery", ("cold_open", "clue", "rehook")),
        ("aha_reveal", ("aha_reveal", "evidence", "payoff", "episode")),
    ]
    used: set[str] = set()
    shorts = []
    for idx, (angle, beats) in enumerate(plans[: max(1, count)]):
        pool = pick(beats, used) or [s for s in scenes if s.get("scene_id") not in used]
        pool = pool[:5]
        if not pool:
            pool = scenes[:4]
        budget_each = max(40, target // max(3, len(pool)))
        segs = []
        total = 0
        for sc in pool:
            narr = _trim_sentences(str(sc.get("narration") or ""), min(70, budget_each + 15))
            if not narr:
                continue
            visual = sc
            if _scene_score_for_visual(sc, map_data) < 3:
                alt = max(scenes, key=lambda s: _scene_score_for_visual(s, map_data))
                visual = alt if _scene_score_for_visual(alt, map_data) > _scene_score_for_visual(sc, map_data) else sc
            segs.append(
                {
                    "narration": narr[:140],
                    "caption_lines": split_caption_lines(narr)[:5],
                    "visual_scene_id": visual.get("scene_id"),
                    **(
                        {"on_screen_text": str((sc.get("visual_spec") or {}).get("callout_value"))[:14]}
                        if (sc.get("visual_spec") or {}).get("callout_value")
                        else {}
                    ),
                }
            )
            total += len(narr)
            used.add(str(sc.get("scene_id")))
            if total >= target:
                break
        if segs and len(segs[0]["narration"]) > 40:
            first = segs[0]["narration"]
            segs[0]["narration"] = first[:39].rstrip("、") + "。" if not first[:40].endswith("。") else first[:40]
            segs[0]["caption_lines"] = split_caption_lines(segs[0]["narration"])
        segs.append(
            {
                "narration": "その答えは、地図を重ねると見えてきます。続きは本編で。",
                "caption_lines": ["その答えは、", "地図を重ねると見えてくる", "続きは本編で"],
                "visual_scene_id": segs[-1]["visual_scene_id"] if segs else scenes[0].get("scene_id"),
            }
        )
        while len(segs) < 3:
            segs.insert(1, dict(segs[0]))
        hook = str(theme.get("core_question") or theme.get("title") or script_data.get("video_title") or "")
        hook = re.split(r"[。？?、]", hook)[0]
        hook = (hook if len(hook) <= 14 else hook[:13]) + "？"
        # Cover: place on top, the first concrete number of this Short at the bottom.
        numbers = [str(seg.get("on_screen_text") or "") for seg in segs if seg.get("on_screen_text")]
        cover_bottom = (numbers[0] if numbers else hook)[:13]
        shorts.append(
            {
                "short_id": f"short_{idx + 1:02d}",
                "angle": angle,
                "source_scene_ids": [s.get("scene_id") for s in pool][:8],
                "hook_text": hook[:20],
                "cover_top": (place or "この街")[:12],
                "cover_bottom": cover_bottom,
                **({"cover_emphasis": cover_bottom[:10]} if numbers else {}),
                "title": f"{hook} {place} #Shorts".strip()[:100],
                "description_lead": f"{place}の地図に隠れた謎を1分で。"[:240],
                "hashtags": list(settings.get("default_hashtags") or ["#Shorts"])[:4],
                "segments": segs[:8],
                "cta_text": "続きは本編で",
            }
        )
    return autofix_shorts({"shorts": shorts})


# --------------------------------------------------------------------------------------------
# 1. spec
# --------------------------------------------------------------------------------------------


def generate_shorts_spec(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    *,
    count: int | None = None,
    agy_runner: BaseLLMRunner | None = None,
    offline: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Design every Short in ONE LLM call (or reuse 07_shorts/shorts.json)."""
    settings = shorts_settings(cfg)
    n = max(1, min(2, int(count if count is not None else settings.get("count", 2))))
    schema_path = cfg.resolve_path(cfg.schemas.get("shorts", "schemas/shorts.schema.json"))
    if not run_paths.script_file.exists():
        raise FileNotFoundError(f"02_script.json not found in {run_paths.root}. Run 'script' stage first.")
    existing = _load_json(run_paths.shorts_spec_file)
    if existing and not force and not validate_json(existing, schema_path) and len(existing.get("shorts") or []) >= n:
        existing["shorts"] = existing["shorts"][:n]
        return existing

    plan_data = _load_json(run_paths.plan_file)
    script_data = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
    map_data = _load_json(run_paths.map_data_file)
    payload: dict[str, Any] | None = None
    source = "fallback"
    prompt_path = cfg.resolve_path(cfg.prompts.get("shorts", "prompts/shorts.md"))
    if not offline and prompt_path.exists():
        lo, hi = char_budget(settings)
        prompt_text = render_prompt_template(
            prompt_path,
            {
                "count": n,
                "min_seconds": settings["min_seconds"],
                "max_seconds": settings["max_seconds"],
                "min_chars": lo,
                "max_chars": hi,
                "style_reference": load_stage_style_reference(cfg, "shorts"),
                "plan_digest": compact_json(summarize_plan_for_shorts(plan_data)),
                "scenes_digest": "\n".join(compact_json(r) for r in summarize_script_for_shorts(script_data, map_data)),
                "main_title": main_video_title(run_paths, plan_data, script_data),
            },
        )
        runner = agy_runner or create_llm_runner(cfg)
        try:
            payload = runner.run_json_prompt(
                stage="shorts",
                prompt_text=prompt_text,
                schema_path=schema_path,
                logs_dir=run_paths.logs_dir,
                extra_validator=lambda d: validate_shorts(d, script_data, count=n, settings=settings),
                autofix=lambda d: autofix_shorts(d, script_data),
            )
            source = f"llm_{runner.name}"
        except (LLMExecutionError, FileNotFoundError) as exc:
            print(f"[shorts] LLM design failed ({exc}); using deterministic fallback.", flush=True)
            payload = None
    if payload is None:
        payload = build_fallback_shorts(plan_data, script_data, map_data, count=n, settings=settings)
    payload = autofix_shorts(payload, script_data)
    payload["shorts"] = payload["shorts"][:n]
    payload["generated_at"] = datetime.now(JST).isoformat()
    payload["source"] = source
    assert_valid_json(payload, schema_path)
    run_paths.shorts_dir.mkdir(parents=True, exist_ok=True)
    run_paths.shorts_spec_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def main_video_title(run_paths: RunPaths, plan_data: dict[str, Any] | None, script_data: dict[str, Any]) -> str:
    meta = _load_json(run_paths.youtube_metadata_file)
    if isinstance(meta, dict) and meta.get("title"):
        return str(meta["title"])
    return str(((plan_data or {}).get("theme") or {}).get("title") or script_data.get("video_title") or "")


# --------------------------------------------------------------------------------------------
# 2. voice + timeline
# --------------------------------------------------------------------------------------------


def _tts_cfg_for_shorts(cfg: PipelineConfig, settings: dict[str, Any]) -> dict[str, Any]:
    tts_cfg = copy.deepcopy(cfg.tts)
    for backend, overrides in (settings.get("tts_overrides") or {}).items():
        if isinstance(overrides, dict):
            section = dict(tts_cfg.get(backend) or {})
            section.update(overrides)
            tts_cfg[backend] = section
    return tts_cfg


def _scene_credit_line(credits: dict[str, Any] | None, scene_id: str, map_data: dict[str, Any] | None) -> str:
    parts: list[str] = []
    geo = ((map_data or {}).get("scenes") or {}).get(scene_id) or {}
    if geo.get("backdrop_path") or geo.get("earth_texture_path"):
        parts.append("地図: 国土地理院")
    for img in (credits or {}).get("images") or []:
        if img.get("scene_id") == scene_id and img.get("role") != "secondary" and img.get("license"):
            who = str(img.get("source_platform") or img.get("author") or "").strip()
            if img.get("is_ai_generated"):
                parts.append("イラスト: AI生成（イメージ）")
            elif who:
                parts.append(f"資料: {who[:30]}（{img.get('license')}）")
            break
    return " / ".join(parts)


def synthesize_shorts_audio(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    spec: dict[str, Any],
    *,
    tts_backend_override: str | None = None,
    allow_fallback: bool = True,
) -> dict[str, dict[str, Any]]:
    """TTS every segment (readings applied to TTS input only) and write timeline.json per Short."""
    from src.stages.voice_stage import NarrationSynthesizer, _build_subtitle_chunks, restore_segment_texts

    settings = shorts_settings(cfg)
    script_data = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
    credits = _load_json(run_paths.credits_file)
    map_data = _load_json(run_paths.map_data_file)
    fps = int(settings["fps"])
    pad_frames = round(float(settings["segment_padding_sec"]) * fps)
    lead_frames = round(float(settings["lead_in_sec"]) * fps)
    end_frames = round(float(settings["end_card_sec"]) * fps)
    timelines: dict[str, dict[str, Any]] = {}

    for short in spec.get("shorts") or []:
        sid = short["short_id"]
        work = run_paths.short_work_dir(sid)
        audio_dir = work / "audio"
        if audio_dir.exists():
            shutil.rmtree(audio_dir)
        audio_dir.mkdir(parents=True, exist_ok=True)
        merged_script = {
            **script_data,
            "reading_overrides": list(script_data.get("reading_overrides") or []) + list(short.get("reading_overrides") or []),
        }
        synth = NarrationSynthesizer(
            cfg,
            merged_script,
            tts_backend_override=tts_backend_override,
            allow_fallback=allow_fallback,
            tts_cfg=_tts_cfg_for_shorts(cfg, settings),
        )
        segments: list[dict[str, Any]] = []
        logs: list[dict[str, Any]] = []
        cursor = lead_frames
        try:
            for idx, seg in enumerate(short.get("segments") or []):
                narration = str(seg.get("narration") or "").strip()
                result, tts_text, applied, backend = synth.synthesize(narration, audio_dir / f"seg_{idx + 1:02d}", label=f"{sid}/{idx + 1}")
                logs.extend(synth.warnings)
                synth.warnings.clear()
                measured = measure_audio_duration(result.audio_path, ffprobe_executable=synth.ffprobe_exe)
                audio_frames = max(int(fps * 0.6), math.ceil(measured * fps))
                duration = audio_frames + pad_frames
                chunks = _build_subtitle_chunks(
                    subtitle_lines=list(seg.get("caption_lines") or [narration]),
                    highlight_tokens=list(seg.get("emphasis") or []),
                    card_frames=0,
                    audio_frames=audio_frames,
                    fps=fps,
                    segment_timings=restore_segment_texts(result.extra.get("segment_timings"), narration, tts_text),
                    audio_path=result.audio_path,
                    audio_duration_sec=measured,
                    trailing_hold_frames=min(pad_frames, 6),
                )
                rel_audio = result.audio_path.resolve().relative_to(run_paths.root.resolve()).as_posix()
                segments.append(
                    {
                        "index": idx,
                        "start_frame": cursor,
                        "duration_frames": duration,
                        "audio_file": rel_audio,
                        "audio_duration_sec": round(measured, 3),
                        "visual_scene_id": seg.get("visual_scene_id"),
                        **({"on_screen_text": seg["on_screen_text"]} if seg.get("on_screen_text") else {}),
                        "credit_line": _scene_credit_line(credits, str(seg.get("visual_scene_id")), map_data),
                        "subtitle_chunks": chunks,
                    }
                )
                logs.append(
                    {
                        "segment": idx + 1,
                        "backend": backend.name,
                        "audio_duration_sec": round(measured, 3),
                        "applied_readings": applied,
                        **({"tts_text": tts_text} if tts_text != narration else {}),
                    }
                )
                cursor += duration
        finally:
            synth.close()
        if segments:
            segments[0]["start_frame"] = lead_frames
        timeline = {
            "short_id": sid,
            "fps": fps,
            "width": int(settings["width"]),
            "height": int(settings["height"]),
            "total_frames": cursor + end_frames,
            "total_duration_sec": round((cursor + end_frames) / fps, 3),
            "segments": segments,
            "end_card_start_frame": cursor,
            "end_card_frames": end_frames,
            "audio_backend": synth.used_backend_name,
        }
        (work / "timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
        (work / "voice_log.json").write_text(json.dumps(logs, ensure_ascii=False, indent=2), encoding="utf-8")
        timelines[sid] = timeline
    return timelines


# --------------------------------------------------------------------------------------------
# 3. metadata
# --------------------------------------------------------------------------------------------


# The upload stage replaces this line with the main video's URL once its videoId is known.
MAIN_URL_PLACEHOLDER_LINE = "　※ 本編のURLは公開後にここへ追記してください（関連動画にも設定推奨）"


def known_main_video_id(run_paths: RunPaths) -> str:
    """Main videoId from runs/<id>/publish_ledger.json (if the long-form video was uploaded)."""
    ledger_file = run_paths.root / "publish_ledger.json"
    if not ledger_file.is_file():
        return ""
    try:
        ledger = json.loads(ledger_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    main = (ledger.get("entries") or {}).get("main") or {}
    if main.get("status") == "uploaded" and main.get("video_id"):
        return str(main["video_id"])
    return str(ledger.get("main_video_id") or "")


def build_short_metadata(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    short: dict[str, Any],
    timeline: dict[str, Any] | None,
) -> dict[str, Any]:
    plan_data = _load_json(run_paths.plan_file)
    script_data = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
    yt_cfg = cfg.raw.get("youtube", {}) if isinstance(cfg.raw, dict) else {}
    settings = shorts_settings(cfg)
    sources = _load_json(run_paths.sources_file) or {"sources": []}
    credits = _load_json(run_paths.credits_file)
    timings = _load_json(run_paths.timings_file)
    credit = summarize_credits(sources, credits, timings, cfg, voice_log_path=run_paths.logs_dir / "voice_log.json")
    main_title = main_video_title(run_paths, plan_data, script_data)
    main_id = known_main_video_id(run_paths)
    main_url = f"https://www.youtube.com/watch?v={main_id}" if main_id else ""

    hashtags: list[str] = []
    for tag in list(short.get("hashtags") or []) + list(settings.get("default_hashtags") or []):
        t = "#" + re.sub(r"[\s#]+", "", str(tag))
        if len(t) > 1 and t.lower() not in {h.lower() for h in hashtags}:
            hashtags.append(t)
    hashtags = hashtags[:5]

    from src.assets.description_builder import _SKIP_SOURCE_TITLES, _resolve_series_playlists
    from src.public_text import strip_editorial_notes, strip_editorial_notes_multiline

    used_scene_ids = {str(s.get("visual_scene_id")) for s in short.get("segments") or []} | set(short.get("source_scene_ids") or [])
    key_sources = []
    for src in sources.get("sources") or []:
        raw_pub = str(src.get("publisher_or_institution") or "")
        raw_title = str(src.get("title") or "")
        if (
            set(src.get("scene_ids") or []) & used_scene_ids
            and raw_title
            and raw_title not in _SKIP_SOURCE_TITLES
            and "map-video-studio" not in raw_pub
            and "制作チーム" not in raw_pub
        ):
            clean_pub = strip_editorial_notes(raw_pub)
            clean_title = strip_editorial_notes(raw_title)
            if clean_title:
                key_sources.append(f"・{clean_pub}「{clean_title}」".replace("「」", ""))
        if len(key_sources) >= 3:
            break

    series_links = _resolve_series_playlists(plan_data, script_data, cfg)
    series_line = f"▶ {series_links[0][0]}: {series_links[0][1]}" if series_links else None
    lines = [
        strip_editorial_notes(str(short.get("description_lead") or "")),
        "",
        f"▶ 本編（フル解説）: {strip_editorial_notes(main_title)}",
        f"　{main_url}" if main_url else MAIN_URL_PLACEHOLDER_LINE,
        *( [series_line] if series_line else [] ),
        "",
        "【主な出典】",
        *(key_sources or ["・国土地理院 地理院タイル ほか（本編の概要欄に詳細）"]),
        "",
        f"【クレジット】地図: {credit.get('map_line', '国土地理院')} / ナレーション: {credit.get('voice_line', '')}",
        str(yt_cfg.get("ai_disclosure_text") or "").strip(),
        "",
        " ".join(hashtags),
    ]
    description = strip_editorial_notes_multiline("\n".join(line for line in lines if line is not None).strip())
    title = strip_editorial_notes(" ".join(str(short.get("title") or "").split()))
    if "#shorts" not in title.lower():
        title = f"{title} #Shorts"
    out_rel = f"out/shorts/{short['short_id']}"

    from src.assets.title_optimizer import place_tokens

    theme = (plan_data or {}).get("theme") if isinstance(plan_data, dict) else {}
    raw_places = [
        *(theme.get("featured_places") or []),
        theme.get("target_place") or script_data.get("target_place") or "",
    ]
    place_cands = [
        tok for tok in sorted(place_tokens(raw_places), key=len, reverse=True)
        if tok.endswith(("市", "町", "村", "区", "都", "道", "府", "県")) and len(tok) <= 12
    ]
    tag_pool = [
        *[t.lstrip("#") for t in hashtags if t.lower() != "#shorts"],
        *place_cands[:4],
        "見えてくる地理",
        "日本地理",
        "都市地理",
    ]
    tags: list[str] = []
    seen_tags: set[str] = set()
    for t in tag_pool:
        clean_t = " ".join(str(t or "").split()).strip()
        if not clean_t or clean_t.lower() in seen_tags:
            continue
        seen_tags.add(clean_t.lower())
        tags.append(clean_t)
        if len(tags) >= 8:
            break

    return {
        "generated_at": datetime.now(JST).isoformat(),
        "run_id": run_paths.run_id,
        "short_id": short["short_id"],
        "angle": short.get("angle", ""),
        "title": title[:100],
        "description": description,
        "hashtags": hashtags,
        "tags": tags,
        "category_id": str(yt_cfg.get("category_id") or "27"),
        "default_language": str(yt_cfg.get("default_language") or "ja"),
        "privacy_status": str(yt_cfg.get("privacy_status") or "private"),
        "duration_sec": float((timeline or {}).get("total_duration_sec") or 0.0),
        "video_path": f"{out_rel}/video.mp4",
        "thumbnail_path": f"{out_rel}/thumbnail.png",
        "main_video_title": main_title,
        "source_scene_ids": sorted(used_scene_ids),
        "ai_disclosure": True,
        **({"main_video_id": main_id, "main_video_url": main_url} if main_id else {}),
    }


def format_short_post_text(meta: dict[str, Any]) -> str:
    return "\n".join(
        [
            "========================================",
            f"YouTube Shorts 投稿用メタデータ（{meta['short_id']} / 見えてくる地理）",
            "========================================",
            "",
            "【タイトル】",
            meta["title"],
            "",
            "【投稿設定】",
            f"・動画: {meta['video_path']}（縦型 1080×1920, {meta.get('duration_sec', 0):.1f} 秒）",
            f"・カバー画像（縦型サムネイル）: {meta['thumbnail_path']}",
            f"・公開設定: {meta['privacy_status']} / カテゴリID: {meta['category_id']}",
            "・関連動画: 本編を「関連動画」に設定すると Shorts から本編へ直接誘導できます",
            "",
            "【ハッシュタグ】",
            " ".join(meta["hashtags"]),
            "",
            "========================================",
            "【概要欄（そのままコピー＆ペースト可）】",
            "========================================",
            "",
            meta["description"],
            "",
        ]
    )


def write_short_metadata(cfg: PipelineConfig, run_paths: RunPaths, short: dict[str, Any], timeline: dict[str, Any] | None) -> dict[str, Any]:
    meta = build_short_metadata(cfg, run_paths, short, timeline)
    schema_path = cfg.resolve_path(cfg.schemas.get("short_metadata", "schemas/short_metadata.schema.json"))
    if schema_path.is_file():
        assert_valid_json(meta, schema_path)
    out = run_paths.short_out_dir(short["short_id"])
    out.mkdir(parents=True, exist_ok=True)
    (out / "youtube_metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "youtube_post.txt").write_text(format_short_post_text(meta), encoding="utf-8")
    return meta


# --------------------------------------------------------------------------------------------
# 4. render
# --------------------------------------------------------------------------------------------


COVER_MIN_LUMA_STD = 22.0  # below: a blank / pale map (measured: blank GSI backdrops 8–15)


def _image_richness(path: Path) -> float | None:
    """Luminance std + ½ mean saturation of a 64×64 thumbnail; None when unreadable."""
    try:
        from PIL import Image, ImageStat

        with Image.open(path) as img:
            small = img.convert("RGB").resize((64, 64))
            luma = ImageStat.Stat(small.convert("L")).stddev[0]
            sat = ImageStat.Stat(small.convert("HSV").split()[1]).mean[0]
    except Exception:  # noqa: BLE001 - any unreadable image is simply not a candidate
        return None
    return float(luma) + 0.5 * float(sat)


def choose_cover_backdrop(
    run_root: Path, short: dict[str, Any], map_data: dict[str, Any], credits: dict[str, Any]
) -> tuple[str, str] | None:
    """(scene_id, run-relative path) of the richest image among the Short's scenes.

    ``sceneBackdrop`` in ShortVideo.tsx prefers the map backdrop over the scene's photo, so a photo
    scene's cover showed a blank pale map (KF short_02 s02, OY short_02 s09). Field photos and
    detailed maps compete on visual richness; blank / pale images are never chosen.
    """
    scenes = map_data.get("scenes") if isinstance(map_data.get("scenes"), dict) else {}
    best: tuple[float, str, str] | None = None
    for order, sid in enumerate(short.get("source_scene_ids") or []):
        cands: list[tuple[str, float]] = []
        for c in credits.get("images") or []:
            if (
                isinstance(c, dict)
                and c.get("scene_id") == sid
                and c.get("role") == "primary"
                and c.get("media_kind") == "photo"
                and str(c.get("local_path") or "").lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
            ):
                cands.append((str(c["local_path"]), 12.0))  # a real place photo reads best on a cover
        geo = scenes.get(sid) or {}
        if geo.get("backdrop_path"):
            cands.append((str(geo["backdrop_path"]), 0.0))
        for rel, bonus in cands:
            richness = _image_richness(run_root / rel)
            if richness is None or richness < COVER_MIN_LUMA_STD:
                continue
            score = richness + bonus - 2.0 * order  # earlier scenes match the hook better
            if best is None or score > best[0]:
                best = (score, sid, rel)
    return (best[1], best[2]) if best else None


def build_short_props(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    short: dict[str, Any],
    timeline: dict[str, Any],
) -> dict[str, Any]:
    settings = shorts_settings(cfg)
    script_data = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
    map_data = _load_json(run_paths.map_data_file) or {
        "width": 1920, "height": 1080, "map_center": {"lat": 35.68, "lon": 139.69, "zoom": 9},
        "gsi_backdrop": "", "islands": [], "scenes": {},
    }
    credits = _load_json(run_paths.credits_file) or {"generated_at": "", "images": [], "geo_sources": []}
    plan_data = _load_json(run_paths.plan_file)
    bgm = next(
        (a for a in credits.get("audio") or [] if isinstance(a, dict) and a.get("role") == "bgm" and a.get("local_path")),
        None,
    )
    yt_cfg = cfg.raw.get("youtube", {}) if isinstance(cfg.raw, dict) else {}
    cover = choose_cover_backdrop(run_paths.root, short, map_data, credits)
    return {
        **({"coverSceneId": cover[0], "coverBackdrop": cover[1]} if cover else {}),
        "short": short,
        "timeline": timeline,
        "script": script_data,
        "mapData": map_data,
        "credits": credits,
        "mainTitle": main_video_title(run_paths, plan_data, script_data),
        "channelName": str(yt_cfg.get("channel_name") or "見えてくる地理"),
        "assetBase": "run_assets",
        **({"bgmPath": bgm["local_path"], "bgmVolume": float(settings.get("bgm_volume", 0.09))} if bgm else {}),
    }


def _remotion_env(cfg: PipelineConfig) -> dict[str, str]:
    env = os.environ.copy()
    ffmpeg_exe, ffprobe_exe = resolve_ffmpeg_executables(cfg)
    extra = [str(Path(p).parent) for p in (ffmpeg_exe, ffprobe_exe) if p]
    if extra:
        env["PATH"] = os.pathsep.join(dict.fromkeys(extra)) + os.pathsep + env.get("PATH", "")
    return env


def _run_remotion(cfg: PipelineConfig, run_paths: RunPaths, args: list[str], log_name: str, timeout: int, managed: bool) -> None:
    remotion_dir = cfg.resolve_path(cfg.video.get("remotion_dir", "remotion"))
    cmd = [*_resolve_remotion_cli(remotion_dir), *args, "--log=info"]
    if not managed:
        browser = resolve_browser_executable(cfg)
        if browser:
            cmd.append(f"--browser-executable={browser}")
            if "headless-shell" not in browser.lower():
                cmd.append("--chrome-mode=chrome-for-testing")
    proc = subprocess.run(
        cmd, cwd=str(remotion_dir), env=_remotion_env(cfg), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout, check=False,
    )
    (run_paths.logs_dir / log_name).write_text(
        f"CMD: {' '.join(cmd)}\nRETURN: {proc.returncode}\n\n=== STDOUT ===\n{proc.stdout}\n\n=== STDERR ===\n{proc.stderr}\n",
        encoding="utf-8",
    )
    if proc.returncode != 0:
        if os.environ.get("CI") == "true":
            print((proc.stderr or proc.stdout or "")[-2500:], flush=True)
        raise RuntimeError(f"Remotion {args[0]} failed (code={proc.returncode}). Check {run_paths.logs_dir / log_name}")


def render_shorts(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    spec: dict[str, Any],
    *,
    use_managed_browser: bool | None = None,
    crf_override: int | None = None,
) -> dict[str, dict[str, str]]:
    """Render out/shorts/<id>/video.mp4 + thumbnail.png for every Short with a timeline."""
    settings = shorts_settings(cfg)
    remotion_dir = cfg.resolve_path(cfg.video.get("remotion_dir", "remotion"))
    if not (remotion_dir / "node_modules").exists():
        raise RuntimeError(f"Remotion dependencies are not installed in {remotion_dir}. Run `npm install`.")
    shared_audio_rel = str(cfg.assets.get("audio", {}).get("shared_dir") or "assets/audio")
    staging = stage_assets_for_remotion(run_paths, remotion_dir, shared_audio_dir=cfg.resolve_path(shared_audio_rel))
    if run_paths.shorts_dir.exists():
        shutil.copytree(run_paths.shorts_dir, staging / "07_shorts", dirs_exist_ok=True)
    managed = (
        use_managed_browser
        if use_managed_browser is not None
        else os.environ.get("REMOTION_USE_MANAGED_BROWSER", "") == "1"
    )
    crf = int(crf_override if crf_override is not None else settings.get("crf", 20))
    results: dict[str, dict[str, str]] = {}
    for short in spec.get("shorts") or []:
        sid = short["short_id"]
        timeline = _load_json(run_paths.short_work_dir(sid) / "timeline.json")
        if not timeline:
            raise FileNotFoundError(f"{sid}: timeline.json missing; run `pipeline.py shorts` without --render-only first.")
        out_dir = run_paths.short_out_dir(sid)
        out_dir.mkdir(parents=True, exist_ok=True)
        props = build_short_props(cfg, run_paths, short, timeline)
        props_file = run_paths.logs_dir / f"{sid}_props.json"
        props_file.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
        video = out_dir / "video.mp4"
        cover = out_dir / "thumbnail.png"
        _run_remotion(
            cfg, run_paths,
            ["render", "src/index.ts", str(settings["composition_id"]), str(video), f"--props={props_file}", f"--crf={crf}"],
            f"{sid}_render.log", int(settings.get("render_timeout_sec", 1800)), managed,
        )
        from src.loudness import normalize_loudness

        normalize_loudness(video, resolve_ffmpeg_executables(cfg)[0], cfg)
        _run_remotion(
            cfg, run_paths,
            ["still", "src/index.ts", str(settings["cover_composition_id"]), str(cover), f"--props={props_file}"],
            f"{sid}_cover.log", 300, managed,
        )
        results[sid] = {"video": str(video), "thumbnail": str(cover)}
    return results


# --------------------------------------------------------------------------------------------
# orchestration
# --------------------------------------------------------------------------------------------


def run_shorts_stage(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    *,
    count: int | None = None,
    agy_runner: BaseLLMRunner | None = None,
    offline: bool = False,
    tts_backend_override: str | None = None,
    allow_fallback: bool = True,
    render: bool = True,
    render_only: bool = False,
    force: bool = False,
    use_managed_browser: bool | None = None,
) -> dict[str, Any]:
    """Generate Shorts for an existing run (spec → voice → render → metadata)."""
    for required in (run_paths.plan_file, run_paths.script_file):
        if not required.exists():
            raise FileNotFoundError(f"{required.name} not found in {run_paths.root}; Shorts need an existing plan/script.")
    if render_only:
        spec = _load_json(run_paths.shorts_spec_file)
        if not spec:
            raise FileNotFoundError(f"{run_paths.shorts_spec_file} not found; run `pipeline.py shorts` first.")
        n = max(1, min(2, int(count))) if count else len(spec.get("shorts") or [])
        spec["shorts"] = (spec.get("shorts") or [])[:n]
    else:
        spec = generate_shorts_spec(cfg, run_paths, count=count, agy_runner=agy_runner, offline=offline, force=force)
        synthesize_shorts_audio(
            cfg, run_paths, spec, tts_backend_override=tts_backend_override, allow_fallback=allow_fallback
        )

    rendered: dict[str, dict[str, str]] = {}
    if render:
        rendered = render_shorts(cfg, run_paths, spec, use_managed_browser=use_managed_browser)
    metas = []
    for short in spec.get("shorts") or []:
        timeline = _load_json(run_paths.short_work_dir(short["short_id"]) / "timeline.json")
        metas.append(write_short_metadata(cfg, run_paths, short, timeline))
    summary = {
        "run_id": run_paths.run_id,
        "count": len(spec.get("shorts") or []),
        "source": spec.get("source", ""),
        "shorts": [
            {
                "short_id": m["short_id"],
                "title": m["title"],
                "duration_sec": m["duration_sec"],
                "out_dir": str(run_paths.short_out_dir(m["short_id"])),
                "rendered": m["short_id"] in rendered,
            }
            for m in metas
        ],
    }
    save_run_meta(run_paths, {"shorts": summary["shorts"], "shorts_source": summary["source"]})
    return summary
