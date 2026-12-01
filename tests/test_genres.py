"""--genre: genre catalog, CLI resolution, strict theme validation and genre-aware re-ranking."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

import pipeline
from src.config import load_config
from src.schema_validator import validate_json
from src.stages import theme_stage
from src.stages.theme_stage import rerank_theme_selection, run_theme_stage, validate_theme_selection
from src.theme_genres import (
    candidate_genre_errors,
    genre_directive,
    infer_genre,
    load_genres,
    resolve_genre,
)

REPO = Path(__file__).resolve().parents[1]
SCORES = {"gap": 4, "myth_bust": 4, "map_reveal": 4, "relatability": 4, "verifiability": 4, "freshness": 4}


@pytest.fixture()
def cfg(tmp_path):
    c = load_config(load_env=False)
    c.raw = copy.deepcopy(c.raw)
    c.raw["project"]["runs_dir"] = str(tmp_path / "runs")
    return c


def _cand(title: str, fmt: str, angle: str, places: list[str], **scores: int) -> dict[str, Any]:
    return {
        "title": title,
        "theme_slug": "x-" + str(abs(hash(title)) % 10000),
        "region": "東北",
        "target_place": places[0],
        "core_paradox": "p",
        "hypothesis_hook": "h",
        "primary_sources_hint": "国勢調査",
        "novelty_reason": "n",
        "format_type": fmt,
        "hook_angle": angle,
        "featured_places": places,
        "scores": {**SCORES, **scores},
    }


def test_catalog_covers_every_format_type_and_is_well_formed(cfg):
    genres = load_genres(cfg)
    assert {"why_paradox", "ranking_list", "versus", "border_mystery"} <= set(genres)
    schema = json.loads((REPO / "schemas/theme.schema.json").read_text(encoding="utf-8"))
    fmt_enum = set(schema["$defs"]["format_type"]["enum"])
    angle_enum = set(schema["$defs"]["hook_angle"]["enum"])
    covered = set()
    for g in genres.values():
        assert g.label and g.brief and g.structure and g.aliases
        assert set(g.format_types) <= fmt_enum and set(g.hook_angles) <= angle_enum
        covered |= set(g.format_types)
    assert covered == fmt_enum


@pytest.mark.parametrize(
    "value,slug",
    [("ranking_list", "ranking_list"), ("〇選", "ranking_list"), ("なぜ", "why_paradox"), ("VS", "versus"),
     ("飛び地", "border_mystery"), ("rise-fall", "rise_and_fall"), ("新幹線", "infrastructure_fork"), ("暗渠", "hidden_terrain")],
)
def test_resolve_genre_accepts_slugs_and_japanese_aliases(cfg, value, slug):
    assert resolve_genre(cfg, value).slug == slug


def test_resolve_genre_auto_and_unknown(cfg):
    assert resolve_genre(cfg, None) is None and resolve_genre(cfg, "auto") is None
    with pytest.raises(ValueError, match="ranking_list"):
        resolve_genre(cfg, "cooking")


def test_candidate_genre_checks_format_angle_title_and_place_count(cfg):
    ranking = resolve_genre(cfg, "ranking_list")
    ok = _cand("県庁所在地じゃないのに最大都市5選", "multi_city_list", "counterintuitive_stat", ["郡山", "浜松", "倉敷", "高岡", "久留米"])
    assert candidate_genre_errors(ok, ranking) == []
    bad = _cand("なぜ豪雪地帯に27万人？", "single_deep_dive", "extreme_site_big_city", ["青森市"])
    errs = candidate_genre_errors(bad, ranking)
    assert any("format_type" in e for e in errs) and any("pattern" in e for e in errs) and any("featured_places" in e for e in errs)
    assert infer_genre(ok, load_genres(cfg)) == "ranking_list"
    assert infer_genre(bad, load_genres(cfg)) == "why_paradox"


def test_strict_validation_rejects_mixed_genres_and_skips_format_mix_rule(cfg):
    versus = resolve_genre(cfg, "versus")
    cands = [
        _cand(f"なぜ{a}は伸びて{b}は止まった？", "versus_compare", "fallen_number_one", [a, b])
        for a, b in [("松山", "高松"), ("新潟", "長岡"), ("盛岡", "秋田"), ("静岡", "浜松"), ("福井", "金沢")]
    ]
    result = {"candidates": cands, "selected_index": 0, "selected_theme": {k: cands[0][k] for k in ("title", "theme_slug", "region", "target_place", "core_paradox", "format_type", "hook_angle", "featured_places")} | {"key_question": "q"}}
    assert validate_theme_selection(result, versus) == []
    # Without a genre the same 5 one-format candidates violate the "mix 3 formats" rule.
    assert any("format_type values" in e for e in validate_theme_selection(result))
    mixed = copy.deepcopy(result)
    mixed["candidates"][3] = _cand("なぜ豪雪地帯に27万人？", "single_deep_dive", "extreme_site_big_city", ["青森市"])
    errs = validate_theme_selection(mixed, versus)
    assert any("candidates[3] is outside genre 'versus'" in e for e in errs)


def test_rerank_never_keeps_an_off_genre_pick(cfg):
    versus = resolve_genre(cfg, "versus")
    off = _cand("なぜ豪雪地帯に27万人？", "single_deep_dive", "extreme_site_big_city", ["青森市"], gap=5, map_reveal=5)
    on = _cand("なぜ松山は伸びて高松は止まった？", "versus_compare", "fallen_number_one", ["松山", "高松"], gap=2)
    result = {"candidates": [off, on], "selected_index": 0, "selected_theme": {"title": off["title"]}}
    out = rerank_theme_selection(result, [], versus)
    assert out["selected_index"] == 1 and out["selected_theme"]["format_type"] == "versus_compare"


def test_auto_mode_rotates_away_from_recent_genres(cfg):
    a = _cand("なぜ豪雪地帯に27万人？", "single_deep_dive", "extreme_site_big_city", ["青森市"])
    b = _cand("なぜ沼津は抜かれた？", "single_deep_dive", "fallen_number_one", ["沼津市"])
    a["genre"], b["genre"] = "why_paradox", "rise_and_fall"
    past = [{"title": f"t{i}", "genre": "why_paradox", "region": "九州"} for i in range(3)]
    assert theme_stage.candidate_score(a, past) < theme_stage.candidate_score(b, past)


def test_genre_directive_text(cfg):
    genres = load_genres(cfg)
    strict = genre_directive(genres["ranking_list"], genres)
    assert "ranking_list" in strict and "multi_city_list" in strict and "5〜7" in strict
    free = genre_directive(None, genres)
    assert "ジャンル指定なし" in free and "border_mystery" in free


class _FakeRunner:
    name = "fake"

    def __init__(self, payload):
        self.payload = payload
        self.prompts: list[str] = []

    def run_json_prompt(self, stage, prompt_text, schema_path, logs_dir, extra_validator=None, **_kw):
        self.prompts.append(prompt_text)
        data = copy.deepcopy(self.payload)
        assert validate_json(data, schema_path) == []
        assert extra_validator(data) == []
        return data


def test_run_theme_stage_with_genre_records_it(cfg, tmp_path):
    cands = [
        _cand(f"{n}な都市5選", "multi_city_list", "counterintuitive_stat", ["a", "b", "c", "d", "e"]) for n in ("意外", "孤立", "坂", "雪", "港")
    ]
    sel = {k: cands[0][k] for k in ("title", "theme_slug", "region", "target_place", "core_paradox", "format_type", "hook_angle", "featured_places")}
    runner = _FakeRunner({"candidates": cands, "selected_index": 0, "selected_theme": {**sel, "key_question": "q"}})
    out = run_theme_stage(cfg, None, tmp_path / "logs", agy_runner=runner, genre=resolve_genre(cfg, "〇選"))
    assert "`ranking_list`" in runner.prompts[0] and "{{genre_directive}}" not in runner.prompts[0]
    assert out["genre"] == "ranking_list" and out["selected_theme"]["genre"] == "ranking_list"
    assert all(c["genre"] == "ranking_list" for c in out["candidates"])
    saved = json.loads((tmp_path / "logs/theme_selection.json").read_text(encoding="utf-8"))
    assert saved["selected_theme"]["genre"] == "ranking_list"


def test_explicit_theme_with_genre_fixes_format(cfg, tmp_path):
    out = run_theme_stage(cfg, "北海道の港町", tmp_path / "logs", genre=resolve_genre(cfg, "versus"))
    assert out["selected_theme"]["format_type"] == "versus_compare" and out["genre"] == "versus"


def test_cli_genre_flags(cfg, monkeypatch, capsys):
    args = pipeline.build_parser().parse_args(["theme", "--genre", "〇選"])
    assert args.genre == "〇選"
    assert pipeline.build_parser().parse_args(["all", "--format", "vs"]).genre == "vs"
    monkeypatch.setattr(pipeline, "load_config", lambda *_a, **_k: cfg)
    assert pipeline.main(["--list-genres"]) == 0
    assert "ranking_list" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        pipeline.main(["theme", "--genre", "cooking"])
