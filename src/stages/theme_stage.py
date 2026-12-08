"""Theme stage: use explicit --theme or select a high-gap, non-repetitive theme via the LLM CLI.

The LLM proposes 5 candidates with a `hook_angle` (gap taxonomy), `reveal_layers` (which map
overlay makes the answer visible) and 6-axis `scores`. Python then re-ranks the candidates with
a history-aware freshness penalty (same genre / format / angle / region as the most recent runs),
so the channel does not drift into a run of near-identical videos even when the model is anchored.

``--genre`` (see :mod:`src.theme_genres`) narrows all 5 candidates to one video genre; candidates
outside it fail validation (one retry) and are never selected.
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
from src.theme_genres import Genre, candidate_genre_errors, genre_directive, infer_genre, load_genres
from src.theme_registry import find_duplicate

SCORE_KEYS = ("gap", "myth_bust", "map_reveal", "relatability", "verifiability", "freshness")
# Weighted: the cold-open gap and the map "aha" carry the channel; verifiability is a hard floor.
SCORE_WEIGHTS = {"gap": 1.4, "myth_bust": 1.0, "map_reveal": 1.3, "relatability": 0.9, "verifiability": 1.0, "freshness": 1.0}
CLICKBAIT_WORDS = ("衝撃", "ヤバい", "やばい", "驚愕", "絶対", "閲覧注意", "誰も知らない")
# Lifestyle / real-estate topics drift away from the measured audience (96 % male, 88.5 % age 45+ geography/history).
OFF_PERSONA_KEYWORDS = ("家賃", "住みやすい", "コスパ", "おすすめ駅", "賃貸", "引っ越し", "移住先")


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
    genre: Genre | None = None,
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
    cand_genre = str(candidate.get("genre") or "")
    for idx, run in enumerate(reversed(recent_runs)):
        weight = 1.0 if idx < 2 else 0.5
        if genre is None and cand_genre and cand_genre == str(run.get("genre") or ""):
            total -= 1.0 * weight  # auto mode: rotate genres (an explicit --genre is the user's call)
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
    if genre is not None and candidate_genre_errors(candidate, genre):
        total -= 50.0  # never select an off-genre candidate
    if past_runs and find_duplicate(candidate, past_runs):
        total -= 100.0  # complete overlap with a past / archived run: never select
    title = str(candidate.get("title") or "")
    if any(w in title for w in CLICKBAIT_WORDS):
        total -= 2.0
    if any(w in title for w in OFF_PERSONA_KEYWORDS):
        total -= 3.0
    head = title[:28]
    if re.search(r"[0-9０-９]", head) or re.search(r"(なぜ|？|\?|のに|vs|VS)", head):
        total += 0.5
    # Measured 3-hit streak (Matsuyama/Takamatsu 17k, Hiroshima/Fukuyama 16k/30h, Yamaguchi/Shimonoseki 8.6k):
    # 2-city versus + well-known status reversed by a number (23x avg views, 2.7x CTR vs other formats).
    from src.assets.title_optimizer import status_reversal

    if status_reversal(title):
        total += 1.0
    if fmt == "versus_compare" and len(candidate.get("featured_places") or []) >= 2:
        total += 0.75
    return round(total, 2)


def duplicate_candidate_errors(
    candidates: list[dict[str, Any]], past_runs: list[dict[str, Any]] | None
) -> list[str]:
    """One error when NO candidate is new: every proposal completely duplicates a past run.

    A few duplicates among the 5 are fine (the re-ranker drops them); a retry only when none is
    usable, naming each overlap so the model moves to a different subject.
    """
    if not past_runs or not candidates:
        return []
    hits = [(i, find_duplicate(c, past_runs)) for i, c in enumerate(candidates)]
    if any(hit is None for _, hit in hits):
        return []
    return [
        f"candidates[{i}] completely duplicates past run {rec['run_id']} 「{rec.get('title', '')}」 ({reason}); "
        "propose a different subject or a clearly different mystery."
        for i, (rec, reason) in hits  # type: ignore[misc]
    ]


def validate_theme_selection(
    result: dict[str, Any],
    genre: Genre | None = None,
    past_runs: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Hard rules only (soft preferences are handled by the re-ranker, not by retries)."""
    from src.stages.script_stage import find_forbidden_channel_phrases

    errors: list[str] = []
    candidates = [c for c in (result.get("candidates") or []) if isinstance(c, dict)]
    errors.extend(duplicate_candidate_errors(candidates, past_runs))
    for i, cand in enumerate(candidates):
        for hit in find_forbidden_channel_phrases(str(cand.get("title") or "")):
            errors.append(f"candidates[{i}].title contains forbidden channel phrase '{hit}'.")
    sel = result.get("selected_theme") or {}
    for hit in find_forbidden_channel_phrases(str(sel.get("title") or "")):
        errors.append(f"selected_theme.title contains forbidden channel phrase '{hit}'.")
    if genre is not None:
        for i, cand in enumerate(candidates):
            for err in candidate_genre_errors(cand, genre):
                errors.append(f"candidates[{i}] is outside genre '{genre.slug}': {err}.")
        if isinstance(sel, dict) and sel:
            for err in candidate_genre_errors(sel, genre):
                errors.append(f"selected_theme is outside genre '{genre.slug}': {err}.")
        if len(candidates) < 5:
            errors.append(f"Propose 5 candidates for genre '{genre.slug}' (got {len(candidates)}).")
        idx = result.get("selected_index")
        if isinstance(idx, int) and not (0 <= idx < len(candidates)):
            errors.append(f"selected_index {idx} is out of range for {len(candidates)} candidates.")
        return errors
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
    for key in ("format_type", "hook_angle", "genre", "reveal_layers", "featured_places", "thumbnail_hook"):
        if cand.get(key):
            selected[key] = cand[key]
    return selected


def tag_candidate_genres(result: dict[str, Any], genres: dict[str, Genre]) -> dict[str, Any]:
    """Annotate every candidate (and the LLM pick) with its inferred genre slug (deterministic)."""
    for cand in result.get("candidates") or []:
        if isinstance(cand, dict):
            cand["genre"] = infer_genre(cand, genres)
    sel = result.get("selected_theme")
    if isinstance(sel, dict):
        sel["genre"] = infer_genre(sel, genres)
    return result


def rerank_theme_selection(
    result: dict[str, Any],
    past_runs: list[dict[str, Any]],
    genre: Genre | None = None,
) -> dict[str, Any]:
    """Re-pick the best candidate by weighted score + freshness; keep the LLM pick on near-ties."""
    candidates = [c for c in (result.get("candidates") or []) if isinstance(c, dict)]
    if not candidates:
        return result
    has_dup = bool(past_runs) and any(find_duplicate(c, past_runs) for c in candidates)
    if genre is None and not has_dup and not any(isinstance(c.get("scores"), dict) for c in candidates):
        return result
    ranked = [(candidate_score(c, past_runs, genre=genre), i) for i, c in enumerate(candidates)]
    llm_idx = result.get("selected_index") if isinstance(result.get("selected_index"), int) else 0
    llm_idx = llm_idx if 0 <= llm_idx < len(candidates) else 0
    best_score, best_idx = max(ranked)
    llm_score = dict((i, s) for s, i in ranked)[llm_idx]
    out = dict(result)
    out["ranking"] = []
    for s, i in sorted(ranked, reverse=True):
        row: dict[str, Any] = {"index": i, "title": candidates[i].get("title", ""), "score": s}
        dup = find_duplicate(candidates[i], past_runs) if past_runs else None
        if dup:
            row["duplicate_of"] = dup[0].get("run_id")
            row["duplicate_reason"] = dup[1]
        out["ranking"].append(row)
    llm_dup = bool(past_runs) and find_duplicate(candidates[llm_idx], past_runs) is not None
    llm_off_genre = genre is not None and bool(candidate_genre_errors(candidates[llm_idx], genre))
    if best_idx != llm_idx and (best_score - llm_score >= 1.0 or llm_off_genre or llm_dup):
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
    genre: Genre | None = None,
) -> dict[str, Any]:
    """Resolve theme either directly from CLI --theme or automatically via the LLM CLI.

    ``genre`` (resolved from ``--genre``) restricts automatic selection to one video genre; with
    an explicit ``--theme`` it only fixes the recorded genre/format.
    """
    logs_dir.mkdir(parents=True, exist_ok=True)
    genres = load_genres(cfg)
    if theme_arg and theme_arg.strip():
        clean_theme = theme_arg.strip()
        slug = slugify_theme(clean_theme)
        fmt = _detect_format_type(clean_theme)
        if genre is not None and genre.format_types and fmt not in genre.format_types:
            fmt = genre.format_types[0]
        selection = {
            "mode": "explicit",
            "selected_theme": {
                "title": clean_theme,
                "theme_slug": slug,
                "region": "日本",
                "target_place": clean_theme,
                "core_paradox": clean_theme,
                "key_question": clean_theme,
                "format_type": fmt,
                "featured_places": [],
            },
            "candidates": [],
        }
        if genre is not None:
            selection["genre"] = genre.slug
            selection["selected_theme"]["genre"] = genre.slug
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
            "genre_directive": genre_directive(genre, genres),
        },
    )
    runner = agy_runner or create_llm_runner(cfg)
    result = runner.run_json_prompt(
        stage="theme",
        prompt_text=prompt_text,
        schema_path=cfg.resolve_path(cfg.schemas["theme"]),
        logs_dir=logs_dir,
        extra_validator=lambda data: validate_theme_selection(data, genre, past_runs),
    )
    result = tag_candidate_genres(result, genres)
    result = rerank_theme_selection(result, past_runs, genre)
    selected = result["selected_theme"]
    selected["theme_slug"] = slugify_theme(
        selected.get("title", "auto-theme"),
        preferred_slug=selected.get("theme_slug"),
    )
    payload = {"mode": f"auto_{runner.name}", **result}
    if genre is not None:
        payload["genre"] = genre.slug
        selected["genre"] = genre.slug
    (logs_dir / "theme_selection.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return payload
