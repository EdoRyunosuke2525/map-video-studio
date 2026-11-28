"""Plan stage: generate 01_plan.json using external prompt and agy CLI."""

from __future__ import annotations

import json
from typing import Any

from src.agy_runner import AgyRunner
from src.config import PipelineConfig
from src.prompt_loader import render_prompt_template
from src.run_manager import RunPaths, save_run_meta
from src.stages.script_stage import find_forbidden_channel_phrases


def validate_plan_quality(plan_data: dict[str, Any]) -> list[str]:
    """Reject third-party channel names/catchphrases in generated plan fields."""
    errors: list[str] = []
    theme = plan_data.get("theme", {}) if isinstance(plan_data, dict) else {}
    for key in ("title", "core_question", "hook_paradox", "yardstick_rule"):
        for hit in find_forbidden_channel_phrases(str(theme.get(key) or "")):
            errors.append(
                f"Plan theme.{key} contains forbidden channel phrase '{hit}'; use channel-neutral documentary phrasing."
            )
    for idx, ch in enumerate(plan_data.get("chapters", []) or []):
        if not isinstance(ch, dict):
            continue
        for key in ("title", "hypothesis_to_test", "bridge_question"):
            for hit in find_forbidden_channel_phrases(str(ch.get(key) or "")):
                errors.append(
                    f"Plan chapters[{idx}].{key} contains forbidden channel phrase '{hit}'; use channel-neutral documentary phrasing."
                )
    return errors


def run_plan_stage(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    theme_title: str,
    theme_slug: str,
    duration_minutes: float | None = None,
    agy_runner: AgyRunner | None = None,
) -> dict[str, Any]:
    """Generate and validate 01_plan.json inside run_paths."""
    style_ref = cfg.resolve_path(cfg.prompts["style_reference"]).read_text(encoding="utf-8")
    target_minutes = duration_minutes or cfg.planning.get("target_duration_minutes", 8)
    chapter_count = int(cfg.planning.get("chapter_count", 5))

    prompt_text = render_prompt_template(
        cfg.resolve_path(cfg.prompts["plan"]),
        {
            "style_reference": style_ref,
            "theme_title": theme_title,
            "theme_slug": theme_slug,
            "target_duration_minutes": target_minutes,
            "chapter_count": chapter_count,
        },
    )

    runner = agy_runner or AgyRunner(cfg)
    plan = runner.run_json_prompt(
        stage="plan",
        prompt_text=prompt_text,
        schema_path=cfg.resolve_path(cfg.schemas["plan"]),
        logs_dir=run_paths.logs_dir,
        extra_validator=validate_plan_quality if bool(cfg.planning.get("enforce_quality_gates", True)) else None,
    )
    run_paths.plan_file.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    save_run_meta(
        run_paths,
        {
            "theme_title": plan["theme"]["title"],
            "theme_slug": plan["theme"]["theme_slug"],
            "target_place": plan["theme"]["target_place"],
            "format_type": plan["theme"].get("format_type", "single_deep_dive"),
            "featured_places": plan["theme"].get("featured_places", []),
            "last_completed_stage": "plan",
        },
    )
    return plan
