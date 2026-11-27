"""Script stage: generate 02_script.json from 01_plan.json using agy CLI."""

from __future__ import annotations

import json
from typing import Any

from src.agy_runner import AgyRunner
from src.config import PipelineConfig
from src.prompt_loader import render_prompt_template
from src.run_manager import RunPaths, save_run_meta


def run_script_stage(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    duration_minutes: float | None = None,
    agy_runner: AgyRunner | None = None,
) -> dict[str, Any]:
    """Generate and validate 02_script.json from 01_plan.json."""
    if not run_paths.plan_file.exists():
        raise FileNotFoundError(f"01_plan.json not found in {run_paths.root}. Run 'plan' stage first.")

    plan_text = run_paths.plan_file.read_text(encoding="utf-8")
    style_ref = cfg.resolve_path(cfg.prompts["style_reference"]).read_text(encoding="utf-8")
    target_minutes = duration_minutes or cfg.planning.get("target_duration_minutes", 8)

    prompt_text = render_prompt_template(
        cfg.resolve_path(cfg.prompts["script"]),
        {
            "style_reference": style_ref,
            "plan_json": plan_text,
            "target_duration_minutes": target_minutes,
            "chapter_count": int(cfg.planning.get("chapter_count", 5)),
            "min_scenes": int(cfg.planning.get("min_scenes", 8)),
            "max_scenes": int(cfg.planning.get("max_scenes", 20)),
        },
    )

    runner = agy_runner or AgyRunner(cfg)
    script_data = runner.run_json_prompt(
        stage="script",
        prompt_text=prompt_text,
        schema_path=cfg.resolve_path(cfg.schemas["script"]),
        logs_dir=run_paths.logs_dir,
    )
    run_paths.script_file.write_text(
        json.dumps(script_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    save_run_meta(run_paths, {"last_completed_stage": "script", "scene_count": len(script_data["scenes"])})
    return script_data
