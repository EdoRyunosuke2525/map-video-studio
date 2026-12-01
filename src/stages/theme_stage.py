"""Theme stage: use explicit --theme or select a high-gap, non-repetitive theme via the LLM CLI.

The LLM proposes 5 candidates with a `hook_angle` (gap taxonomy), `reveal_layers` (which map
overlay makes the answer visible) and 6-axis `scores`. Python then re-ranks the candidates with
a history-aware freshness penalty (same format / angle / region as the most recent runs), so the
channel does not drift into a run of near-identical videos even when the model is anchored.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from src.config import PipelineConfig
from src.llm_context import format_past_runs_compact, load_stage_style_reference
from src.llm_runner import BaseLLMRunner, create_llm_runner
from src.prompt_loader import render_prompt_template
from src.run_manager import list_past_runs, slugify_theme

SCORE_KEYS = ("gap", "myth_bust", "map_reveal", "relatability", "verifiability", "freshness")
# Weighted: the cold-open gap and the map "aha" carry the channel; verifiability is a hard floor.
SCORE_WEIGHTS = {"gap": 1.4, "myth_bust": 1.0, "map_reveal": 1.3, "relatability": 0.9, "verifiability": 1.0, "freshness": 1.0}
CLICKBAIT_WORDS = ("衝撃", "ヤバい", "やばい", "驚愕", "絶対", "閲覧注意", "誰も知らない")


def format_past_runs(entries: list[dict[str, Any]]) -> str:
    """Format prior runs for the theme prompt (deduplicated, with recent format/angle histogram)."""
    return format_past_runs_compact(entries)


def _detect_format_type(title: str) -> str:
    clean = (title or "").strip()
    if re.search(r"([0-9０-９]+選|ランキング|まとめ|一覧)", clean):
        return "multi_city_list"
    if re.search(r"(vs|VS|対決|比較|違い|格差)", clean):
        return "versus_compare"
    if re.search(r"(県境|飛び地|境界|国境)", clean):
        return "boundary_mystery"
    return "single_deep_dive"


def _norm(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def candidate_score(
    candidate: dict[str, Any],
    past_runs: list[dict[str, Any]] | None = None,
    recent: int = 3,
) -> float:
    """Weighted LLM score minus a freshness penalty against the most recent runs."""
    scores = candidate.get("scores") if isinstance(candidate.get("scores"), dict) else {}
    total = sum(float(scores.get(k, 3)) * SCORE_WEIGHTS[k] for k in SCORE_KEYS)
    if float(scores.get("verifiability", 3)) <= 2:
        total -= 4.0  # unverifiable themes force speculation; never worth it
    recent_runs = [r for r in (past_runs or []) if r.get("title")][-recent:]
    fmt = str(candidate.get("format_type") or "")
    angle = str(candidate.get("hook_angle") or "")
    place = _norm(candidate.get("target_place"))
    region = _norm(candidate.get("region"))[:6]
    for idx, run in enumerate(reversed(recent_runs)):
        weight = 1.0 if idx < 2 else 0.5
        if fmt and fmt == str(run.get("format_type") or ""):
            total -= 1.5 * weight
        if angle and angle != "other" and angle == str(run.get("hook_angle") or ""):
            total -= 1.5 * weight
        if region and region == _norm(run.get("region"))[:6]:
            total -= 1.0 * weight
    for run in past_runs or []:
        if place and place == _norm(run.get("target_place")):
            total -= 6.0
            break
    title = str(candidate.get("title") or "")
    if any(w in title for w in CLICKBAIT_WORDS):
        total -= 2.0
    head = title[:28]
    if re.search(r"[0-9０-９]", head) or re.search(r"(なぜ|？|\?|のに|vs|VS)", head):
        total += 0.5
    return round(total, 2)


def validate_theme_selection(result: dict[str, Any]) -> list[str]:
    """Hard rules only (soft preferences are handled by the re-ranker, not by retries)."""
    from src.stages.script_stage import find_forbidden_channel_phrases

    errors: list[str] = []
    candidates = [c for c in (result.get("candidates") or []) if isinstance(c, dict)]
    for i, cand in enumerate(candidates):
        for hit in find_forbidden_channel_phrases(str(cand.get("title") or "")):
            errors.append(f"candidates[{i}].title contains forbidden channel phrase '{hit}'.")
    sel = result.get("selected_theme") or {}
    for hit in find_forbidden_channel_phrases(str(sel.get("title") or "")):
        errors.append(f"selected_theme.title contains forbidden channel phrase '{hit}'.")
    formats = {c.get("format_type") for c in candidates if c.get("format_type")}
    if len(candidates) >= 4 and formats and len(formats) < 3:
        errors.append(
            f"Candidates use only {len(formats)} format_type values ({sorted(formats)}); mix at least 3 of "
            "single_deep_dive / multi_city_list / versus_compare / boundary_mystery."
        )
    idx = result.get("selected_index")
    if isinstance(idx, int) and not (0 <= idx < len(candidates)):
        errors.append(f"selected_index {idx} is out of range for {len(candidates)} candidates.")
    return errors


def _candidate_to_selected(cand: dict[str, Any]) -> dict[str, Any]:
    selected = {
        "title": cand.get("title", ""),
        "theme_slug": cand.get("theme_slug", ""),
        "region": cand.get("region", ""),
        "target_place": cand.get("target_place", ""),
        "core_paradox": cand.get("core_paradox", ""),
        "key_question": cand.get("key_question") or cand.get("hypothesis_hook") or cand.get("core_paradox", ""),
    }
    for key in ("format_type", "hook_angle", "reveal_layers", "featured_places", "thumbnail_hook"):
        if cand.get(key):
            selected[key] = cand[key]
    return selected


def rerank_theme_selection(result: dict[str, Any], past_runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Re-pick the best candidate by weighted score + freshness; keep the LLM pick on near-ties."""
    candidates = [c for c in (result.get("candidates") or []) if isinstance(c, dict)]
    if not candidates or not any(isinstance(c.get("scores"), dict) for c in candidates):
        return result
    ranked = [(candidate_score(c, past_runs), i) for i, c in enumerate(candidates)]
    llm_idx = result.get("selected_index") if isinstance(result.get("selected_index"), int) else 0
    llm_idx = llm_idx if 0 <= llm_idx < len(candidates) else 0
    best_score, best_idx = max(ranked)
    llm_score = dict((i, s) for s, i in ranked)[llm_idx]
    out = dict(result)
    out["ranking"] = [
        {"index": i, "title": candidates[i].get("title", ""), "score": s} for s, i in sorted(ranked, reverse=True)
    ]
    if best_idx != llm_idx and best_score - llm_score >= 1.0:
        out["selected_index"] = best_idx
        out["selected_theme"] = _candidate_to_selected(candidates[best_idx])
        out["rerank_note"] = (
            f"Python re-rank switched from candidate {llm_idx} ({llm_score}) to {best_idx} ({best_score}) "
            "after the history-aware freshness penalty."
        )
    else:
        # Enrich the LLM's pick with candidate-only fields (angle, layers) for downstream stages.
        merged = _candidate_to_selected(candidates[llm_idx])
        merged.update({k: v for k, v in (result.get("selected_theme") or {}).items() if v})
        out["selected_theme"] = merged
    return out


def run_theme_stage(
    cfg: PipelineConfig,
    theme_arg: str | None,
    logs_dir: Path,
    agy_runner: BaseLLMRunner | None = None,
) -> dict[str, Any]:
    """Resolve theme either directly from CLI --theme or automatically via the LLM CLI."""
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
    prompt_text = render_prompt_template(
        cfg.resolve_path(cfg.prompts["theme"]),
        {
            "style_reference": load_stage_style_reference(cfg, "theme"),
            "past_runs": format_past_runs(past_runs),
        },
    )
    runner = agy_runner or create_llm_runner(cfg)
    result = runner.run_json_prompt(
        stage="theme",
        prompt_text=prompt_text,
        schema_path=cfg.resolve_path(cfg.schemas["theme"]),
        logs_dir=logs_dir,
        extra_validator=validate_theme_selection,
    )
    result = rerank_theme_selection(result, past_runs)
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
