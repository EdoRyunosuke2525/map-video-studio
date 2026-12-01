"""Tests for: theme re-ranking, CTR titles, thumbnail boundary lines, Shorts, LLM token savings."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

import pipeline as cli_pipeline
from src.assets.admin_boundaries import (
    build_boundary_overlay,
    decide_boundary_overlay,
    extract_boundary_lines,
    municipality_unit_name,
)
from src.assets.municipality_geo import _find_local_n03_geojson
from src.assets.title_optimizer import score_title, select_titles
from src.config import load_config
from src.llm_context import (
    compact_json,
    format_past_runs_compact,
    load_stage_style_reference,
    select_style_sections,
    slim_schema,
    summarize_plan_for_thumbnail,
    summarize_script_for_shorts,
)
from src.llm_runner import AgyRunner, ClaudeRunner
from src.llm_usage import summarize_llm_usage
from src.remote_render import _normalize_downloaded_artifact, collect_remote_render_files
from src.run_manager import create_run
from src.schema_validator import validate_json
from src.stages.script_stage import autofix_script
from src.stages.shorts_stage import (
    autofix_shorts,
    build_fallback_shorts,
    char_budget,
    run_shorts_stage,
    shorts_settings,
    split_caption_lines,
    validate_shorts,
)
from src.stages.theme_stage import candidate_score, rerank_theme_selection, validate_theme_selection
from tests.test_pipeline import _sample_script_dict

REPO = Path(__file__).resolve().parents[1]


def _sample_plan() -> dict:
    return {
        "theme": {
            "title": "なぜ川を渡らずに県境を越える？ 渡良瀬遊水地に4県が集まる理由",
            "theme_slug": "watarase-test",
            "region": "北関東（群馬県・栃木県・埼玉県・茨城県）",
            "target_place": "渡良瀬遊水地",
            "core_question": "なぜ4県の県境が湿地に集まるのか",
            "hook_paradox": "川が県境のはずなのに県境が川から離れている",
            "yardstick_rule": "現河道から200m以上離れる県境区間",
            "format_type": "boundary_mystery",
            "featured_places": ["板倉町", "古河市", "加須市", "栃木市"],
        },
        "narrative_arc": {"cold_open_mystery": "川を渡らずに県境を越える", "aha_reveal": "旧河道をなぞる県境"},
        "chapters": [
            {"chapter_no": 1, "title": "4県の境", "key_facts": [{"topic": "面積", "metric_or_quote": "約33km²の遊水地"}]}
        ],
        "primary_sources": [{"title": "地理院地図", "publisher_or_institution": "国土地理院", "year": "2024"}],
    }


# --------------------------------------------------------------------------------------------
# 5. token / context reductions
# --------------------------------------------------------------------------------------------


def test_slim_schema_drops_annotations_inlines_refs_and_keeps_validation() -> None:
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "T",
        "description": "long annotation " * 20,
        "$defs": {"score": {"type": "integer", "minimum": 1, "maximum": 5, "description": "x"}},
        "type": "object",
        "properties": {
            "description": {"type": "string", "description": "a property literally called description"},
            "s": {"$ref": "#/$defs/score"},
        },
        "required": ["description", "s"],
    }
    slim = slim_schema(schema)
    assert "$schema" not in slim and "$defs" not in slim and "description" not in slim
    assert slim["properties"]["description"] == {"type": "string"}  # property kept, annotation dropped
    assert slim["properties"]["s"] == {"type": "integer", "minimum": 1, "maximum": 5}
    assert slim["required"] == ["description", "s"]
    real = json.loads((REPO / "schemas" / "theme.schema.json").read_text(encoding="utf-8"))
    assert "$ref" not in compact_json(slim_schema(real))


def test_stage_style_sections_are_much_smaller_than_full_guide() -> None:
    cfg = load_config(load_env=False)
    full = cfg.resolve_path(cfg.prompts["style_reference"]).read_text(encoding="utf-8")
    theme = load_stage_style_reference(cfg, "theme")
    script = load_stage_style_reference(cfg, "script")
    assert "土地の理由" in theme  # forbidden-phrase rules always travel with the excerpt
    assert "タイトル構造テンプレート" in theme and "## 4." not in theme
    assert "## 4." in script and "サムネイル視覚設計" not in script
    assert len(theme) < len(full) * 0.6
    assert select_style_sections(full, None) == full


def test_thumbnail_and_shorts_digests_are_compact() -> None:
    plan = _sample_plan()
    plan["chapters"] = plan["chapters"] * 6
    plan["research_notes"] = ["長い調査メモ" * 200]
    digest = compact_json(summarize_plan_for_thumbnail(plan))
    assert "渡良瀬遊水地" in digest and "長い調査メモ" not in digest
    assert len(digest) < len(json.dumps(plan, ensure_ascii=False, indent=2)) * 0.5
    rows = summarize_script_for_shorts(_sample_script_dict(), {"scenes": {"s01": {"backdrop_path": "x.png"}}}, narration_chars=30)
    assert rows[0]["id"] == "s01" and rows[0]["map"] is True
    assert all(len(r["narration"]) <= 30 for r in rows)


def test_claude_runner_sends_schema_once(tmp_path: Path) -> None:
    cfg = load_config(load_env=False)
    runner = ClaudeRunner(cfg, executable="claude-mock")
    schema = cfg.resolve_path(cfg.schemas["thumbnail_variants"])
    cmd, stdin = runner.build_command(
        stage="thumbnail", attempt=2, prompt_text="PROMPT", schema_path=schema, timeout_sec=60,
        logs_dir=tmp_path, retry_feedback="\n\n## 前回出力の修正指示（Attempt 2）\n- x\n",
    )
    inline = cmd[cmd.index("--json-schema") + 1]
    assert '"variants"' in inline and '"variants"' not in stdin  # schema NOT duplicated in the prompt
    assert '"description"' not in inline  # annotations stripped
    assert stdin.startswith("PROMPT") and stdin.rstrip().endswith("- x")  # feedback last → cacheable prefix


def test_agy_runner_passes_slim_schema_file_without_bom(tmp_path: Path) -> None:
    cfg = load_config(load_env=False)
    runner = AgyRunner(cfg, agy_executable="agy-mock")
    schema = cfg.resolve_path(cfg.schemas["thumbnail_variants"])
    cmd, _ = runner.build_command(stage="thumbnail", attempt=1, prompt_text="p", schema_path=schema, timeout_sec=60, logs_dir=tmp_path)
    slim_path = Path(cmd[cmd.index("--json-schema") + 1])
    raw = slim_path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert len(raw) < schema.stat().st_size and b'"description"' not in raw


def test_autofix_avoids_a_full_regeneration_and_usage_is_logged(tmp_path: Path) -> None:
    cfg = load_config(load_env=False)
    script = _sample_script_dict()
    script.pop("reading_overrides", None)
    script["scenes"][0]["visual_spec"]["diagram_callouts"] = [{"label": str(i), "detail": "d", "highlight": False} for i in range(5)]
    calls: list[list[str]] = []

    def fake_exec(cmd, timeout, stdin_text=None):
        calls.append(cmd)
        env = {"type": "result", "structured_output": script, "usage": {"input_tokens": 10, "output_tokens": 20}, "total_cost_usd": 0.01}
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(env, ensure_ascii=False), stderr="")

    def gate(data):
        return [] if "reading_overrides" in data else ["Missing top-level 'reading_overrides'."]

    runner = ClaudeRunner(cfg, executor=fake_exec, executable="claude-mock")
    out = runner.run_json_prompt(
        "script", "p", cfg.resolve_path(cfg.schemas["script"]), tmp_path, extra_validator=gate, autofix=autofix_script
    )
    assert len(calls) == 1 and out["reading_overrides"] == []
    assert out["scenes"][0]["story_beat"] == "cold_open"
    report = summarize_llm_usage(tmp_path)
    assert report["total"]["calls"] == 1 and report["total"]["output_tokens"] == 20
    ledger = (tmp_path / "llm_usage.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert json.loads(ledger[0])["output_tokens"] == 20


# --------------------------------------------------------------------------------------------
# 1. theme
# --------------------------------------------------------------------------------------------


def _cand(i: int, fmt: str, angle: str, place: str, **scores) -> dict:
    base = {"gap": 4, "myth_bust": 4, "map_reveal": 4, "relatability": 3, "verifiability": 4, "freshness": 3}
    base.update(scores)
    return {
        "title": f"候補{i} なぜ{place}に30万人？", "theme_slug": f"c{i}", "region": "東北", "target_place": place,
        "core_paradox": "逆説", "hypothesis_hook": "問い", "primary_sources_hint": "国勢調査", "novelty_reason": "新しい",
        "format_type": fmt, "hook_angle": angle, "scores": base,
    }


def test_theme_rerank_penalizes_repeating_recent_format_and_angle() -> None:
    past = [
        {"title": "A", "format_type": "boundary_mystery", "hook_angle": "unnatural_border", "target_place": "x", "region": "関東"},
        {"title": "B", "format_type": "boundary_mystery", "hook_angle": "unnatural_border", "target_place": "y", "region": "関東"},
    ]
    cands = [
        _cand(0, "boundary_mystery", "unnatural_border", "古河市"),
        _cand(1, "single_deep_dive", "extreme_site_big_city", "長崎市"),
        _cand(2, "multi_city_list", "counterintuitive_stat", "日本の都市", gap=3, map_reveal=3),
    ]
    result = {"candidates": cands, "selected_index": 0, "selected_theme": {"title": cands[0]["title"]}}
    assert candidate_score(cands[0], past) < candidate_score(cands[1], past)
    out = rerank_theme_selection(result, past)
    assert out["selected_index"] == 1 and out["selected_theme"]["target_place"] == "長崎市"
    assert out["selected_theme"]["key_question"] and "rerank_note" in out
    # Unverifiable themes never win on gap alone
    risky = _cand(3, "versus_compare", "fallen_number_one", "謎市", gap=5, verifiability=1)
    assert candidate_score(risky, []) < candidate_score(cands[1], [])


def test_theme_validator_requires_format_mix_and_bans_channel_phrases() -> None:
    cands = [_cand(i, "single_deep_dive", "other", f"市{i}") for i in range(5)]
    errs = validate_theme_selection({"candidates": cands, "selected_index": 0, "selected_theme": {"title": "x"}})
    assert any("format_type" in e for e in errs)
    cands[0]["title"] = "この土地の理由"
    errs = validate_theme_selection({"candidates": cands, "selected_index": 9, "selected_theme": {"title": "x"}})
    assert any("forbidden" in e for e in errs) and any("out of range" in e for e in errs)
    hist = format_past_runs_compact([{"run_id": "r", "title": "T", "target_place": "P", "format_type": "boundary_mystery"}] * 2)
    assert hist.count("- T") == 1 and "boundary_mystery×2" in hist


# --------------------------------------------------------------------------------------------
# 3. titles
# --------------------------------------------------------------------------------------------


def test_title_scoring_front_loads_gap_and_rejects_copy_and_clickbait() -> None:
    thumb = [{"top_hook": "川を渡らず県境？", "bottom_impact": "4県が湿地に集合"}]
    good = score_title("4県の境が湿地に集まる渡良瀬遊水地　川を渡らず県境を越える理由", place_names=["渡良瀬遊水地"], thumbnail_specs=thumb)
    copy_ = score_title("川を渡らず県境？4県が湿地に集合｜渡良瀬遊水地の歴史", place_names=["渡良瀬遊水地"], thumbnail_specs=thumb)
    bait = score_title("【衝撃】誰も知らない渡良瀬遊水地の4県の秘密", place_names=["渡良瀬遊水地"], thumbnail_specs=thumb)
    assert good["score"] > copy_["score"] and good["score"] > bait["score"]
    assert "冒頭に数字" in good["notes"] and good["head"] == good["title"][:28]


def test_select_titles_prefers_llm_options_and_returns_analysis() -> None:
    plan = _sample_plan()
    thumb = {
        "top_hook": "川を渡らず県境？",
        "bottom_impact": "4県が湿地に集合",
        "youtube_titles": {
            "options": [
                {"title": "なぜ4県の境が渡良瀬遊水地に集まる？ 川筋が動いても県境が残った理由", "pattern": "question"},
                {"title": "県境は旧河道の跡だった？ 渡良瀬遊水地で4県が接するまで", "pattern": "reveal"},
                {"title": "33km²の湿地に4県　渡良瀬遊水地の県境ミステリー", "pattern": "number_gap"},
            ],
            "recommended_index": 0,
        },
    }
    title, cands, rows = select_titles(plan, _sample_script_dict(), thumb, max_candidates=4)
    assert title.startswith("なぜ4県") and 3 <= len(cands) <= 4
    assert rows[0]["source"] == "llm" and len({r["pattern"] for r in rows[:3]}) == 3
    _, fallback_cands, _ = select_titles(plan, _sample_script_dict(), None)
    assert len(fallback_cands) >= 3 and all(len(c) <= 100 for c in fallback_cands)


# --------------------------------------------------------------------------------------------
# 2. boundary lines
# --------------------------------------------------------------------------------------------


def test_decide_boundary_overlay_from_theme_and_explicit_choice() -> None:
    plan = _sample_plan()
    spec = {"concept": "map_focus", "top_hook": "川を渡らず県境？", "bottom_impact": "4県が湿地に集合"}
    decided = decide_boundary_overlay(spec, plan_data=plan, script_data={})
    assert decided["mode"] == "on" and decided["level"] == "prefecture"
    assert decided["emphasize"][:4] == ["群馬県", "栃木県", "埼玉県", "茨城県"]
    assert decide_boundary_overlay({**spec, "concept": "illustration_compare"}, plan_data=plan)["mode"] == "off"
    off = decide_boundary_overlay({**spec, "boundary_overlay": {"mode": "off"}}, plan_data=plan)
    assert off["mode"] == "off"
    plain = {"theme": {"title": "なぜ豪雪地帯に27万人？", "format_type": "single_deep_dive", "target_place": "青森市"}}
    assert decide_boundary_overlay({"concept": "map_focus", "top_hook": "豪雪なのに", "bottom_impact": "27万人"}, plan_data=plain)["mode"] == "off"


def _square(x0: float, y0: float, size: float, jitter: float = 0.0) -> list[list[float]]:
    pts = [[x0, y0], [x0 + size, y0 + jitter], [x0 + size, y0 + size], [x0, y0 + size], [x0, y0]]
    return pts


def test_extract_boundary_lines_dedupes_shared_border_and_drops_coast() -> None:
    def feat(pref: str, name: str, ring: list[list[float]]) -> dict:
        return {"properties": {"N03_001": pref, "N03_004": name}, "geometry": {"type": "Polygon", "coordinates": [ring]}}

    # A: two municipalities side by side; B: one municipality east of A whose shared edge is
    # stored with slightly different vertices (independent simplification per prefecture file).
    a = [feat("A県", "a1市", _square(139.0, 36.0, 0.1)), feat("A県", "a2町", _square(139.0, 36.1, 0.1))]
    b_ring = [[139.1, 36.0], [139.2, 36.0], [139.2, 36.2], [139.1005, 36.2], [139.1002, 36.1], [139.1, 36.0]]
    b = [feat("B県", "b1市", b_ring)]
    lines = extract_boundary_lines({"01": a, "02": b}, level="both")
    pref_lines = [ln for ln in lines if ln["level"] == "prefecture"]
    muni_lines = [ln for ln in lines if ln["level"] == "municipality"]
    assert len(pref_lines) == 1 and pref_lines[0]["prefs"] == ["01", "02"]  # drawn once, coasts dropped
    assert all(abs(p[0] - 139.1) < 0.002 for p in pref_lines[0]["points"])
    assert len(muni_lines) == 1  # a1市|a2町 internal border
    assert municipality_unit_name({"N03_003": "さいたま市", "N03_004": "西区"}) == "さいたま市"


def test_find_local_n03_matches_prefecture_code_token_only(tmp_path: Path) -> None:
    (tmp_path / "N03-21_02_210101.json").write_text("{}", encoding="utf-8")
    assert _find_local_n03_geojson(tmp_path, "10") is None  # "210101" must not match Gunma (10)
    assert _find_local_n03_geojson(tmp_path, "21") is None  # nor "N03-21" match Gifu (21)
    assert _find_local_n03_geojson(tmp_path, "02") is not None


def test_boundary_overlay_offline_projects_clipped_lines_and_labels(tmp_path: Path) -> None:
    overlay = build_boundary_overlay(
        {"mode": "on", "level": "prefecture", "emphasize": ["群馬県", "栃木県", "埼玉県", "茨城県"]},
        view_lat=36.29, view_lon=139.62, view_zoom=9,
        n03_dir=tmp_path, enable_network=False,
    )
    assert overlay and overlay["source"] == "natural_earth" and overlay["lines"]
    for line in overlay["lines"]:
        assert len(line["points"]) >= 2
        assert all(-80 <= x <= 2000 and -80 <= y <= 1160 for x, y in line["points"])
    names = {lab["name"] for lab in overlay["labels"]}
    assert names and names <= {"群馬県", "栃木県", "埼玉県", "茨城県"}
    for lab in overlay["labels"]:
        assert 110 <= lab["x"] <= 1810 and 500 <= lab["y"] <= 990  # never under the headline band
    assert build_boundary_overlay({"mode": "off"}, view_lat=36.29, view_lon=139.62, view_zoom=9) is None


def test_thumbnail_schemas_accept_boundary_overlay_and_titles() -> None:
    cfg = load_config(load_env=False)
    variant = {
        "concept": "map_focus", "top_hook": "川を渡らず県境？", "bottom_impact": "4県が湿地に集合", "emphasis_word": "4県",
        "badge_text": "県境の謎", "question_mark_accent": True, "selected_scene_id": "s01", "visual_style": "illustrated_map",
        "color_scheme": "yellow_red", "map_callout": "渡良瀬遊水地",
        "boundary_overlay": {"mode": "on", "level": "prefecture", "emphasize": ["群馬県"], "line_style": "white_casing_dark_dash", "show_labels": True},
    }
    payload = {
        "variants": [variant, {**variant, "concept": "hook_banner", "top_hook": "なぜ川でない所に"}],
        "recommended_index": 0,
        "title_options": [{"title": "なぜ4県の境が渡良瀬遊水地に集まる？", "pattern": "question"}] * 3,
        "recommended_title_index": 0,
    }
    assert validate_json(payload, cfg.resolve_path(cfg.schemas["thumbnail_variants"])) == []
    stored = {**variant, "variants": [variant], "recommended_index": 0, "youtube_titles": {"options": payload["title_options"]}}
    assert validate_json(stored, cfg.resolve_path(cfg.schemas["thumbnail"])) == []
    types_ts = (REPO / "remotion" / "src" / "types.ts").read_text(encoding="utf-8")
    assert "boundaryOverlay?: ThumbnailBoundaryOverlay" in types_ts and "boundary_overlay?: ThumbnailBoundarySpec" in types_ts


# --------------------------------------------------------------------------------------------
# 4. shorts
# --------------------------------------------------------------------------------------------


def _shorts_run(tmp_path: Path):
    run_paths = create_run(tmp_path / "runs", "shorts-test", date_str="20261201")
    run_paths.plan_file.write_text(json.dumps(_sample_plan(), ensure_ascii=False), encoding="utf-8")
    script = _sample_script_dict()
    beats = ["cold_open", "clue", "aha_reveal", "evidence"]
    for sc, beat in zip(script["scenes"], beats):
        sc["story_beat"] = beat
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    return run_paths, script


def test_split_caption_lines_and_autofix() -> None:
    lines = split_caption_lines("北海道の旭川市には、およそ31万人が暮らしています。なぜでしょうか。")
    assert all(len(x) <= 18 for x in lines) and "".join(lines).replace("、", "") .startswith("北海道の旭川市には")
    fixed = autofix_shorts({"shorts": [{"title": "4県が湿地に集合", "hashtags": ["地理"], "segments": [{"narration": "あ" * 40, "caption_lines": ["い" * 40]}]}]})
    short = fixed["shorts"][0]
    assert short["title"].endswith("#Shorts") and short["hashtags"][0] == "#Shorts" and short["short_id"] == "short_01"
    assert all(len(x) <= 24 for x in short["segments"][0]["caption_lines"])


def test_fallback_shorts_validate_against_schema_and_gate(tmp_path: Path) -> None:
    cfg = load_config(load_env=False)
    settings = shorts_settings(cfg)
    script = _sample_script_dict()
    for sc, beat in zip(script["scenes"], ["cold_open", "clue", "aha_reveal", "evidence"]):
        sc["story_beat"] = beat
    spec = build_fallback_shorts(_sample_plan(), script, None, count=2, settings=settings)
    assert validate_json(spec, cfg.resolve_path(cfg.schemas["shorts"])) == []
    assert [s["short_id"] for s in spec["shorts"]] == ["short_01", "short_02"]
    assert spec["shorts"][0]["angle"] != spec["shorts"][1]["angle"]
    bad = json.loads(json.dumps(spec))
    bad["shorts"][1]["angle"] = bad["shorts"][0]["angle"]
    bad["shorts"][0]["segments"][0]["visual_scene_id"] = "s99"
    bad["shorts"][0]["segments"][0]["narration"] = "こんにちは。" + "あ" * 60
    errs = validate_shorts(bad, script, count=2, settings=settings)
    joined = "\n".join(errs)
    assert "different 'angle'" in joined and "s99" in joined and "greeting" in joined
    lo, hi = char_budget(settings)
    assert 150 <= lo < hi <= 400
    assert any("Return exactly 1" in e for e in validate_shorts(spec, script, count=1, settings=settings))


def test_shorts_stage_offline_writes_isolated_structure(tmp_path: Path) -> None:
    cfg = load_config(load_env=False)
    run_paths, _ = _shorts_run(tmp_path)
    summary = run_shorts_stage(cfg, run_paths, count=2, offline=True, tts_backend_override="tone_stub", render=False)
    assert summary["count"] == 2 and summary["source"] == "fallback"
    assert run_paths.shorts_spec_file.exists()
    for sid in ("short_01", "short_02"):
        timeline = json.loads((run_paths.short_work_dir(sid) / "timeline.json").read_text(encoding="utf-8"))
        assert timeline["width"] == 1080 and timeline["height"] == 1920
        assert timeline["end_card_start_frame"] + timeline["end_card_frames"] == timeline["total_frames"]
        for seg in timeline["segments"]:
            assert seg["audio_file"].startswith(f"07_shorts/{sid}/audio/")
            assert (run_paths.root / seg["audio_file"]).exists() and seg["subtitle_chunks"]
        meta = json.loads((run_paths.short_out_dir(sid) / "youtube_metadata.json").read_text(encoding="utf-8"))
        assert "#Shorts" in meta["title"] and meta["video_path"] == f"out/shorts/{sid}/video.mp4"
        assert "本編" in meta["description"] and validate_json(meta, cfg.resolve_path(cfg.schemas["short_metadata"])) == []
        assert (run_paths.short_out_dir(sid) / "youtube_post.txt").exists()
    # long-form outputs are untouched by the Shorts stage
    assert not run_paths.video_file.exists() and not run_paths.youtube_metadata_file.exists()


def test_shorts_spec_is_designed_in_one_llm_call(tmp_path: Path) -> None:
    cfg = load_config(load_env=False)
    run_paths, script = _shorts_run(tmp_path)
    spec = build_fallback_shorts(_sample_plan(), script, None, count=2, settings=shorts_settings(cfg))
    calls: list[str] = []

    def fake_exec(cmd, timeout, stdin_text=None):
        calls.append(stdin_text or "")
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"structured_output": spec}, ensure_ascii=False), stderr="")

    runner = ClaudeRunner(cfg, executor=fake_exec, executable="claude-mock")
    with patch("src.stages.shorts_stage.validate_shorts", return_value=[]):
        from src.stages.shorts_stage import generate_shorts_spec

        out = generate_shorts_spec(cfg, run_paths, count=2, agy_runner=runner)
    assert len(calls) == 1 and len(out["shorts"]) == 2 and out["source"] == "llm_claude"
    assert "2 本まとめて" in calls[0]
    # second invocation reuses 07_shorts/shorts.json (no LLM call)
    generate_shorts_spec(cfg, run_paths, count=2, agy_runner=runner)
    assert len(calls) == 1


def test_remote_render_collects_shorts_and_normalizes_nested_dirs(tmp_path: Path) -> None:
    cfg = load_config(load_env=False)
    run_paths, _ = _shorts_run(tmp_path)
    run_shorts_stage(cfg, run_paths, count=1, offline=True, tts_backend_override="tone_stub", render=False)
    run_paths.timings_file.write_text("{}", encoding="utf-8")
    manifest = collect_remote_render_files(run_paths, tmp_path, target="shorts")
    assert manifest["target"] == "shorts"
    assert any("07_shorts/shorts.json" in f for f in manifest["files"])
    assert any("07_shorts/short_01/audio/" in f for f in manifest["files"])
    with pytest.raises(FileNotFoundError):
        collect_remote_render_files(run_paths, tmp_path, target="main")  # long-form audio missing
    nested = run_paths.out_dir / "out" / "shorts" / "short_01"
    nested.mkdir(parents=True)
    (nested / "video.mp4").write_bytes(b"x")
    (run_paths.out_dir / "out" / "video.mp4").write_bytes(b"y")
    _normalize_downloaded_artifact(run_paths)
    assert (run_paths.shorts_out_dir / "short_01" / "video.mp4").exists() and run_paths.video_file.exists()


def test_cli_parses_shorts_options() -> None:
    parser = cli_pipeline.build_parser()
    args = parser.parse_args(["shorts", "--run-id", "x", "--count", "2", "--llm-backend", "claude", "--remote-render"])
    assert args.stage == "shorts" and args.shorts_count == 2 and args.remote_render
    assert parser.parse_args(["all", "--no-shorts"]).with_shorts is False
    assert parser.parse_args(["all", "--with-shorts", "--shorts-count", "1"]).shorts_count == 1
    assert parser.parse_args(["shorts", "--run-id", "x", "--render-only"]).render_only
    with pytest.raises(SystemExit):
        parser.parse_args(["all", "--with-shorts", "--no-shorts"])
    workflow = (REPO / ".github" / "workflows" / "render.yml").read_text(encoding="utf-8")
    assert "render_target" in workflow and "--render-only" in workflow and "out/shorts/" in workflow
    root_tsx = (REPO / "remotion" / "src" / "Root.tsx").read_text(encoding="utf-8")
    assert 'id="ShortVideo"' in root_tsx and 'id="ShortCover"' in root_tsx
