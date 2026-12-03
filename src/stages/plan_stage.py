"""Plan stage: generate 01_plan.json using external prompt and the configured LLM CLI."""

from __future__ import annotations

import json
import re
from typing import Any

from src.config import PipelineConfig
from src.duration_profile import DurationProfile, compute_duration_profile, resolve_target_minutes, scale_timeout
from src.llm_context import compact_json, load_stage_style_reference
from src.llm_runner import BaseLLMRunner, create_llm_runner
from src.prompt_loader import render_prompt_template
from src.run_manager import RunPaths, save_run_meta
from src.stages.script_stage import find_forbidden_channel_phrases


def detect_list_item_count(title: str) -> int | None:
    """Return N for 「〜N選」 style titles (half/full-width digits)."""
    match = re.search(r"([0-9０-９]+)\s*選", title or "")
    if not match:
        return None
    digits = match.group(1).translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    try:
        return int(digits)
    except ValueError:
        return None


def validate_plan_quality(plan_data: dict[str, Any], profile: DurationProfile | None = None) -> list[str]:
    """Reject forbidden channel phrases and (when a profile is given) under-built long-form plans."""
    errors: list[str] = []
    theme = plan_data.get("theme", {}) if isinstance(plan_data, dict) else {}
    for key in ("title", "core_question", "hook_paradox", "yardstick_rule"):
        for hit in find_forbidden_channel_phrases(str(theme.get(key) or "")):
            errors.append(
                f"Plan theme.{key} contains forbidden channel phrase '{hit}'; use channel-neutral documentary phrasing."
            )
    chapters = [ch for ch in (plan_data.get("chapters", []) or []) if isinstance(ch, dict)]
    for idx, ch in enumerate(chapters):
        for key in ("title", "hypothesis_to_test", "bridge_question", "mini_mystery", "concrete_episode"):
            for hit in find_forbidden_channel_phrases(str(ch.get(key) or "")):
                errors.append(
                    f"Plan chapters[{idx}].{key} contains forbidden channel phrase '{hit}'; use channel-neutral documentary phrasing."
                )

    arc = plan_data.get("narrative_arc") if isinstance(plan_data, dict) else None
    if isinstance(arc, dict):
        for key in ("cold_open_mystery", "myth_to_bust", "aha_reveal", "viewer_question", "present_day_link"):
            for hit in find_forbidden_channel_phrases(str(arc.get(key) or "")):
                errors.append(f"Plan narrative_arc.{key} contains forbidden channel phrase '{hit}'.")

    if profile is None:
        return errors

    if not isinstance(arc, dict):
        errors.append(
            "Plan is missing 'narrative_arc' (cold_open_mystery / myth_to_bust / aha_reveal / rehook_points / viewer_question)."
        )
    else:
        rehooks = [r for r in (arc.get("rehook_points") or []) if isinstance(r, dict)]
        if len(rehooks) < profile.retention_beats:
            errors.append(
                f"narrative_arc.rehook_points has {len(rehooks)} item(s); {profile.retention_beats} mid-video re-hooks are required for a {profile.target_minutes:g} min video."
            )

    if len(chapters) < profile.chapter_count:
        errors.append(
            f"Plan has {len(chapters)} chapters; a {profile.target_minutes:g} min {profile.tier} video needs at least {profile.chapter_count}."
        )
    if profile.tier == "long":
        thin = [
            str(ch.get("chapter_no", i + 1))
            for i, ch in enumerate(chapters)
            if len(ch.get("key_facts") or []) < profile.key_facts_min
        ]
        if thin:
            errors.append(
                f"Long-form chapters {', '.join(thin)} have fewer than {profile.key_facts_min} key_facts; add concrete dated/numbered evidence instead of padding."
            )
        no_episode = [
            str(ch.get("chapter_no", i + 1))
            for i, ch in enumerate(chapters)
            if not str(ch.get("concrete_episode") or "").strip()
        ]
        if len(no_episode) > max(1, len(chapters) // 3):
            errors.append(
                f"Long-form chapters {', '.join(no_episode)} lack 'concrete_episode'; give each chapter a specific dated episode."
            )
    return errors


def theme_brief_for_plan(run_paths: RunPaths, cfg: PipelineConfig | None = None) -> str:
    """Compact theme-selection memo (angle, reveal layers, question) for the plan prompt."""
    sel_file = run_paths.logs_dir / "theme_selection.json"
    if not sel_file.exists():
        return "（なし。テーマ名から設計すること）"
    try:
        sel = json.loads(sel_file.read_text(encoding="utf-8")).get("selected_theme") or {}
    except (OSError, json.JSONDecodeError):
        return "（なし）"
    keys = ("core_paradox", "key_question", "format_type", "hook_angle", "reveal_layers", "featured_places", "thumbnail_hook")
    brief = {k: sel[k] for k in keys if sel.get(k)}
    if sel.get("genre") and cfg is not None:
        from src.theme_genres import load_genres

        genre = load_genres(cfg).get(str(sel["genre"]))
        if genre is not None:
            brief.update(genre.as_brief())
    return compact_json(brief) if brief else "（なし）"


def selected_format_type(run_paths: RunPaths) -> str:
    """format_type chosen by the theme stage (genre-aware), or '' when unknown."""
    sel_file = run_paths.logs_dir / "theme_selection.json"
    try:
        sel = json.loads(sel_file.read_text(encoding="utf-8")).get("selected_theme") or {}
    except (OSError, json.JSONDecodeError):
        return ""
    return str(sel.get("format_type") or "")


def build_plan_profile(
    cfg: PipelineConfig,
    theme_title: str,
    duration_minutes: float | None = None,
    length_preset: str | None = None,
    format_type: str = "",
) -> DurationProfile:
    from src.stages.theme_stage import _detect_format_type

    target = resolve_target_minutes(cfg.planning, duration_minutes, length_preset)
    fmt = format_type or _detect_format_type(theme_title)
    return compute_duration_profile(
        target,
        cfg.planning,
        format_type=fmt,
        item_count=detect_list_item_count(theme_title) if fmt == "multi_city_list" else None,
    )


_BRIDGE_QUESTION_RE = re.compile(r"(でしょうか|ますか|のか|だろうか)[。.]?$")


def autofix_plan(plan_data: dict[str, Any]) -> dict[str, Any]:
    """Make every chapter's ``bridge_question`` end with 「？」 (the script reads it verbatim at the
    chapter end; the hit's 「？」 chapter endings were visible in the burned-in subtitles)."""
    if not isinstance(plan_data, dict):
        return plan_data
    for ch in plan_data.get("chapters") or []:
        if not isinstance(ch, dict):
            continue
        bq = str(ch.get("bridge_question") or "").strip()
        if bq and not re.search(r"[？?]\s*$", bq) and _BRIDGE_QUESTION_RE.search(bq):
            ch["bridge_question"] = re.sub(r"[。.]?$", "？", bq, count=1)
    return plan_data


def run_plan_stage(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    theme_title: str,
    theme_slug: str,
    duration_minutes: float | None = None,
    agy_runner: BaseLLMRunner | None = None,
    length_preset: str | None = None,
) -> dict[str, Any]:
    """Generate and validate 01_plan.json inside run_paths."""
    style_ref = load_stage_style_reference(cfg, "plan")
    profile = build_plan_profile(
        cfg, theme_title, duration_minutes, length_preset, format_type=selected_format_type(run_paths)
    )

    prompt_vars: dict[str, Any] = {
        "style_reference": style_ref,
        "theme_title": theme_title,
        "theme_slug": theme_slug,
        "theme_brief": theme_brief_for_plan(run_paths, cfg),
        **profile.as_prompt_vars(),
    }
    prompt_text = render_prompt_template(cfg.resolve_path(cfg.prompts["plan"]), prompt_vars)

    runner = agy_runner or create_llm_runner(cfg)
    enforce = bool(cfg.planning.get("enforce_quality_gates", True))
    plan = runner.run_json_prompt(
        stage="plan",
        prompt_text=prompt_text,
        schema_path=cfg.resolve_path(cfg.schemas["plan"]),
        logs_dir=run_paths.logs_dir,
        extra_validator=(lambda data: validate_plan_quality(data, profile)) if enforce else None,
        timeout_override=scale_timeout(runner.base_timeout(), profile, "plan"),
        autofix=autofix_plan,
    )
    run_paths.plan_file.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    save_run_meta(
        run_paths,
        {
            "theme_title": plan["theme"]["title"],
            "theme_slug": plan["theme"]["theme_slug"],
            "target_place": plan["theme"]["target_place"],
            "format_type": plan["theme"].get("format_type", "single_deep_dive"),
            "region": plan["theme"].get("region", ""),
            "featured_places": plan["theme"].get("featured_places", []),
            "target_duration_minutes": profile.target_minutes,
            "duration_tier": profile.tier,
            "llm_backend": runner.name,
            "last_completed_stage": "plan",
        },
    )
    return plan
