"""Theme stage: use explicit --theme or select a non-duplicate theme via `agy`."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from src.llm_runner import BaseLLMRunner, create_llm_runner
from src.config import PipelineConfig
from src.prompt_loader import render_prompt_template
from src.run_manager import list_past_runs, slugify_theme


def format_past_runs(entries: list[dict[str, Any]]) -> str:
    """Format prior runs into a readable bulleted list for the theme selection prompt."""
    if not entries:
        return "（過去の実行履歴はまだありません）"
    lines = []
    for item in entries:
        title = item.get("title") or "(タイトル未記録)"
        place = item.get("target_place") or ""
        slug = item.get("theme_slug") or ""
        lines.append(f"- {item['run_id']}: {title} [場所: {place}, slug: {slug}]")
    return "\n".join(lines)


def _detect_format_type(title: str) -> str:
    clean = (title or "").strip()
    if re.search(r"([0-9０-９]+選|ランキング|まとめ|一覧)", clean):
        return "multi_city_list"
    if re.search(r"(vs|VS|対決|比較|違い|格差)", clean):
        return "versus_compare"
    if re.search(r"(県境|飛び地|境界|国境)", clean):
        return "boundary_mystery"
    return "single_deep_dive"


def run_theme_stage(
    cfg: PipelineConfig,
    theme_arg: str | None,
    logs_dir: Path,
    agy_runner: BaseLLMRunner | None = None,
) -> dict[str, Any]:
    """Resolve theme either directly from CLI --theme or automatically via agy CLI."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    if theme_arg and theme_arg.strip():
        clean_theme = theme_arg.strip()
        slug = slugify_theme(clean_theme)
        selection = {
            "mode": "explicit",
            "selected_theme": {
                "title": clean_theme,
                "theme_slug": slug,
                "region": "日本",
                "target_place": clean_theme,
                "core_paradox": clean_theme,
                "key_question": clean_theme,
                "format_type": _detect_format_type(clean_theme),
                "featured_places": [],
            },
            "candidates": [],
        }
        (logs_dir / "theme_selection.json").write_text(
            json.dumps(selection, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return selection

    past_runs = list_past_runs(cfg.runs_dir)
    style_ref = cfg.resolve_path(cfg.prompts["style_reference"]).read_text(encoding="utf-8")
    prompt_text = render_prompt_template(
        cfg.resolve_path(cfg.prompts["theme"]),
        {
            "style_reference": style_ref,
            "past_runs": format_past_runs(past_runs),
        },
    )
    runner = agy_runner or create_llm_runner(cfg)
    result = runner.run_json_prompt(
        stage="theme",
        prompt_text=prompt_text,
        schema_path=cfg.resolve_path(cfg.schemas["theme"]),
        logs_dir=logs_dir,
    )
    selected = result["selected_theme"]
    selected["theme_slug"] = slugify_theme(
        selected.get("title", "auto-theme"),
        preferred_slug=selected.get("theme_slug"),
    )
    payload = {"mode": f"auto_{runner.name}", **result}
    (logs_dir / "theme_selection.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return payload
