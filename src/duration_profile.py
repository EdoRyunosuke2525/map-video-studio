"""Duration-aware planning profile shared by plan/script/LLM/render stages.

A single function turns a target duration (minutes) into every derived budget: chapter count,
scene range, narration character targets, per-chapter scene range, key-fact depth, retention
beats, LLM timeouts and render timeouts. Keeping it in one place lets 15–18 minute long-form
videos scale consistently instead of stretching a 12-minute template.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class DurationProfile:
    target_minutes: float
    min_minutes: float
    max_minutes: float
    tier: str  # "short" | "standard" | "long"
    chapter_count: int
    min_scenes: int
    max_scenes: int
    target_scenes: int
    scenes_per_chapter_min: int
    scenes_per_chapter_max: int
    chars_per_minute: float
    min_narration_chars: int
    target_narration_chars: int
    max_narration_chars: int
    scene_chars_min: int
    scene_chars_max: int
    key_facts_min: int
    key_facts_max: int
    retention_beats: int
    min_distinct_visual_types: int
    min_distinct_map_styles: int
    llm_timeout_multiplier: float
    # Opening budget (planning.opening). The measured hit lost most viewers in 0:00–1:00 with a
    # 84 s, 3-scene intro (one cut at 0:30); every run had 58–88 s intros because the per-scene
    # minimum also applied to chapter 0. The intro is now budgeted on its own.
    cold_open_max_chars: int = 80
    intro_max_chars: int = 250
    intro_scene_max_chars: int = 100
    intro_scenes_min: int = 3
    intro_scenes_max: int = 4

    def as_prompt_vars(self) -> dict[str, Any]:
        data = asdict(self)
        data["target_duration_minutes"] = _fmt_minutes(self.target_minutes)
        data["min_duration_minutes"] = _fmt_minutes(self.min_minutes)
        data["max_duration_minutes"] = _fmt_minutes(self.max_minutes)
        data["long_form_guidance"] = long_form_guidance(self)
        return data


def _fmt_minutes(value: float) -> str:
    return f"{value:g}"


def _planning_float(planning: dict[str, Any], key: str, default: float) -> float:
    try:
        return float(planning.get(key, default))
    except (TypeError, ValueError):
        return default


def resolve_target_minutes(
    planning: dict[str, Any],
    duration_minutes: float | None = None,
    preset: str | None = None,
) -> float:
    """Resolve the effective target duration from CLI override, preset, or config default."""
    presets = planning.get("duration_presets") or {}
    if duration_minutes is not None:
        target = float(duration_minutes)
    elif preset:
        if preset not in presets:
            raise ValueError(f"Unknown duration preset '{preset}'. Available: {', '.join(sorted(presets)) or '(none)'}")
        target = float(presets[preset])
    else:
        target = _planning_float(planning, "target_duration_minutes", 12.0)
    lo = _planning_float(planning, "allowed_min_minutes", 3.0)
    hi = _planning_float(planning, "allowed_max_minutes", 20.0)
    if not (lo <= target <= hi):
        raise ValueError(f"Target duration {target} min is outside the supported range {lo:g}–{hi:g} min.")
    return target


def compute_duration_profile(
    target_minutes: float,
    planning: dict[str, Any] | None = None,
    *,
    format_type: str | None = None,
    item_count: int | None = None,
) -> DurationProfile:
    """Derive all length budgets for a target duration.

    `format_type`/`item_count` let `multi_city_list` plans use one chapter per featured city.
    """
    planning = planning or {}
    target = max(1.0, float(target_minutes))
    cpm = _planning_float(planning, "estimated_chars_per_minute", 300.0)
    long_threshold = _planning_float(planning, "long_form_threshold_minutes", 14.0)
    scenes_per_min = _planning_float(planning, "scenes_per_minute", 2.35)
    hard_max_minutes = _planning_float(planning, "allowed_max_minutes", 20.0)

    if target < 8:
        tier = "short"
    elif target >= long_threshold:
        tier = "long"
    else:
        tier = "standard"

    # Duration tolerance window: tighter for long-form so a "16 min" request does not drift to 11.
    if tier == "short":
        min_minutes = max(1.0, target * 0.8)
        max_minutes = target * 1.3
    elif tier == "standard":
        min_minutes = min(target, max(_planning_float(planning, "min_duration_minutes", 8.0), target * 0.78))
        max_minutes = min(_planning_float(planning, "max_duration_minutes", 19.5), target * 1.3)
    else:
        min_minutes = target * 0.86
        max_minutes = target * 1.12
    max_minutes = min(max_minutes, hard_max_minutes)

    # Chapters: depth over padding. Long-form adds a chapter rather than inflating each one.
    base_chapters = int(planning.get("chapter_count", 5))
    if format_type == "multi_city_list" and item_count:
        chapter_count = max(3, min(9, int(item_count)))
    elif tier == "long":
        chapter_count = base_chapters + (2 if target >= 16.5 else 1)
    elif tier == "short":
        chapter_count = max(2, min(base_chapters, int(math.ceil(target / 2.0))))
    else:
        chapter_count = base_chapters

    target_scenes = int(round(target * scenes_per_min))
    if tier == "short":
        min_scenes = max(4, int(target * 2.0))
        max_scenes = max(min_scenes + 4, int(target * 3.2))
    else:
        min_scenes = max(int(planning.get("min_scenes", 22)) if tier == "standard" else 0, int(round(target * 1.85)))
        cfg_max = int(planning.get("max_scenes", 36))
        max_scenes = max(cfg_max if tier == "standard" else 0, int(round(target * 2.9)))
    target_scenes = min(max(target_scenes, min_scenes), max_scenes)

    # Intro (2–3) + outro (1–2) are outside chapters.
    body_scenes = max(chapter_count, target_scenes - 4)
    per_ch = body_scenes / float(chapter_count)
    scenes_per_chapter_min = max(2, int(math.floor(per_ch * 0.7)))
    scenes_per_chapter_max = max(scenes_per_chapter_min + 2, int(math.ceil(per_ch * 1.4)))

    target_chars = int(round(target * cpm))
    min_chars = int(round(min_minutes * cpm))
    max_chars = int(round(max_minutes * cpm))
    avg_scene_chars = target_chars / float(max(1, target_scenes))
    scene_chars_min = max(70, int(avg_scene_chars * 0.7))
    scene_chars_max = max(scene_chars_min + 40, int(avg_scene_chars * 1.35))

    if tier == "long":
        key_facts_min, key_facts_max = 4, 6
        retention_beats = 3 if target >= 16.5 else 2
        min_visual_types, min_map_styles = 7, 5
    elif tier == "standard":
        key_facts_min, key_facts_max = 3, 5
        retention_beats = 2 if target >= 10 else 1
        min_visual_types, min_map_styles = 5, 3
    else:
        key_facts_min, key_facts_max = 2, 4
        retention_beats = 1
        min_visual_types, min_map_styles = 3, 2

    llm_mult = max(1.0, min(3.0, target / 12.0)) if tier == "long" else 1.0
    opening = opening_budget(planning, target, cpm)

    return DurationProfile(
        target_minutes=target,
        min_minutes=round(min_minutes, 2),
        max_minutes=round(max_minutes, 2),
        tier=tier,
        chapter_count=chapter_count,
        min_scenes=min_scenes,
        max_scenes=max_scenes,
        target_scenes=target_scenes,
        scenes_per_chapter_min=scenes_per_chapter_min,
        scenes_per_chapter_max=scenes_per_chapter_max,
        chars_per_minute=cpm,
        min_narration_chars=min_chars,
        target_narration_chars=target_chars,
        max_narration_chars=max_chars,
        scene_chars_min=scene_chars_min,
        scene_chars_max=scene_chars_max,
        key_facts_min=key_facts_min,
        key_facts_max=key_facts_max,
        retention_beats=retention_beats,
        min_distinct_visual_types=min_visual_types,
        min_distinct_map_styles=min_map_styles,
        llm_timeout_multiplier=round(llm_mult, 2),
        **opening,
    )


def opening_budget(planning: dict[str, Any], target_minutes: float, cpm: float) -> dict[str, int]:
    """Chapter-0 budget in narration characters from `planning.opening` (seconds × chars/min).

    The intro is capped at ``intro_max_sec`` but never more than ~9 % of the runtime (short
    videos get a proportionally shorter intro), and never below 30 s.
    """
    cfg = planning.get("opening") if isinstance(planning.get("opening"), dict) else {}

    def _f(key: str, default: float) -> float:
        try:
            return float(cfg.get(key, default))
        except (TypeError, ValueError):
            return default

    per_sec = cpm / 60.0
    intro_sec = max(30.0, min(_f("intro_max_sec", 50.0), target_minutes * 60.0 * 0.09))
    scenes = cfg.get("intro_scenes") if isinstance(cfg.get("intro_scenes"), (list, tuple)) else (3, 4)
    lo, hi = (int(scenes[0]), int(scenes[-1])) if scenes else (3, 4)
    # Every scene also plays a narration lead-in + tail padding that is not speech (measured
    # 1.7 s/scene on 20261203_*): without it the 50 s intro budget rendered as 54–59 s.
    overhead = max(0.0, _f("scene_overhead_sec", 0.0))
    return {
        "cold_open_max_chars": int(round(max(5.0, _f("cold_open_max_sec", 16.0) - overhead) * per_sec)),
        "intro_max_chars": int(round(max(20.0, intro_sec - overhead * max(lo, hi)) * per_sec)),
        "intro_scene_max_chars": int(round(max(8.0, _f("intro_scene_max_sec", 20.0) - overhead) * per_sec)),
        "intro_scenes_min": max(2, min(lo, hi)),
        "intro_scenes_max": max(lo, hi),
    }


def long_form_guidance(profile: DurationProfile) -> str:
    """Prompt snippet explaining how to fill a long runtime with depth instead of padding."""
    if profile.tier != "long":
        return (
            "標準尺のため、各章は1つの謎→証拠→小さな回収で簡潔にまとめ、同じ論点の言い換えで尺を延ばさないこと。"
        )
    return "\n".join(
        [
            f"この回は **{profile.target_minutes:g}分の長尺回** です。水増し（同じ事実の言い換え・冗長な前置き・まとめの繰り返し）で尺を満たすことは禁止し、次の『深掘り手段』で密度を上げてください：",
            "- **具体事例の追加**: 各章に、地名・年・人物・数値が揃った具体的エピソードを最低1つ（例: 特定の洪水年の被害額、特定の駅の開業日と乗降客数）。",
            "- **資料検証パート**: 一次資料の記述を読み、何が言えて何が言えないかを確かめる場面（`literature_quote` / `document_archive`）を通常回より多く入れる。",
            "- **比較の深掘り**: 似た条件の他都市・他時代との比較（`mesh_chart` / `comparison_split` / `map_choropleth`）で『なぜここだけ？』を検証する。",
            "- **反証・別解の検討**: 有力な別の説明を一度立ててから、データで棄却または保留する章を1つ設ける。",
            f"- **中盤の再フック（{profile.retention_beats}回）**: 動画の約1/3・約2/3地点に、新しい謎・意外な数字・予告の回収を置き、視聴者の興味を再点火する（詳細は脚本ルール参照）。",
        ]
    )


def scale_timeout(base_seconds: float, profile: DurationProfile | None, stage: str) -> int:
    """Scale LLM CLI timeouts for long-form outputs (script stage emits the largest JSON)."""
    if profile is None:
        return int(base_seconds)
    mult = profile.llm_timeout_multiplier
    if stage in {"script"}:
        return int(base_seconds * mult)
    if stage in {"plan"}:
        return int(base_seconds * max(1.0, (mult + 1.0) / 2.0))
    return int(base_seconds)


def render_timeout_seconds(video_cfg: dict[str, Any], total_duration_sec: float | None) -> int:
    """Remotion render timeout: max(config floor, per-video-minute budget)."""
    floor = int(video_cfg.get("render_timeout_sec", 7200))
    per_min = float(video_cfg.get("render_timeout_per_video_minute_sec", 480))
    if not total_duration_sec:
        return floor
    return int(max(floor, (total_duration_sec / 60.0) * per_min + 600))
