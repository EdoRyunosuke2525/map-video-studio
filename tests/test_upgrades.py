"""Tests for the 2026-11 upgrade: card text fit, long-form profiles, TTS readings,
thumbnail framing/variants, claude CLI runner and story-beat quality gates."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

import pipeline as cli_pipeline
from src.assets.image_fetcher import PLATE_SAFE_X0, PLATE_SAFE_X1, _measure_with_font, create_schematic_placeholder, layout_placeholder_text
from src.assets.illustration_generator import create_editorial_svg_diagram
from src.assets.text_layout import estimate_text_em, fit_text_estimated, tokenize_for_wrap
from src.assets.thumbnail_framing import SafeBox, fit_viewport, project_point, validate_thumbnail_geometry
from src.config import load_config
from src.duration_profile import compute_duration_profile, render_timeout_seconds, resolve_target_minutes, scale_timeout
from src.llm_runner import (
    AgyRunner,
    ClaudeRunner,
    LLMExecutionError,
    create_llm_runner,
    extract_json_payload,
)
from src.remote_render import remote_wait_timeout_seconds
from src.run_manager import create_run
from src.schema_validator import validate_json
from src.stages.plan_stage import detect_list_item_count, validate_plan_quality
from src.stages.script_stage import validate_script_quality, validate_story_beats
from src.stages.thumbnail_stage import (
    build_fallback_thumbnail_variants,
    build_thumbnail_props,
    generate_thumbnail_spec,
    normalize_thumbnail_payload,
    validate_thumbnail_variants,
)
from src.stages.voice_stage import prepare_tts_text, restore_segment_texts, run_voice_stage
from tests.test_pipeline import _make_visual_spec, _sample_script_dict
from tts.backends.aivisspeech_backend import AivisSpeechBackend
from tts.pronunciation import (
    PronunciationDictionary,
    ReadingEntry,
    build_pronunciation_dictionary,
    entries_from_script,
    hiragana_to_katakana,
    load_dictionary_file,
    merge_entries,
    sentence_signature,
)

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------------------------
# 1. Two-card text overflow
# ---------------------------------------------------------------------------------------------


def test_wrap_keeps_numbers_whole_and_respects_width() -> None:
    assert "1,765" in tokenize_for_wrap("約1,765億円")
    fitted = fit_text_estimated("大河津分水路（1922年通水）", max_width_px=324, max_lines=2, max_size=34, min_size=24)
    assert fitted.lines == ["大河津分水路", "（1922年通水）"]
    for line in fitted.lines:
        assert estimate_text_em(line) * fitted.size <= 324
    long = fit_text_estimated(
        "2038年度予定・約1,765億円規模の大河津分水路改修と排水網維持（将来課題）",
        max_width_px=300,
        max_lines=2,
        max_size=26,
        min_size=20,
    )
    assert len(long.lines) <= 2 and long.truncated and long.lines[-1].endswith("…")


def test_placeholder_plate_text_stays_inside_card_safe_column(tmp_path: Path) -> None:
    long_title = "津市（27.5万人・10市町村合併で約711km²）の城下町と県庁街を一望する古地図資料と比較"
    layout = layout_placeholder_text(long_title, "機関・資料: 三重県 津市史編さん委員会 (2011)", "検索参照: Tsu castle town")
    max_w = PLATE_SAFE_X1 - PLATE_SAFE_X0
    for key in ("title", "publisher", "query"):
        fitted = layout[key]
        assert len(fitted.lines) <= 3
        for line in fitted.lines:
            assert _measure_with_font(line, fitted.size) <= max_w + fitted.size  # kinsoku hang tolerance
    out = tmp_path / "plate.png"
    meta = create_schematic_placeholder(out, caption=long_title, query="Tsu castle")
    assert meta["status"] == "fallback_generated"
    with Image.open(out) as im:
        assert im.size == (1280, 720)
        # Outer 10% columns (cropped first in narrow cards) carry no dark text pixels.
        gray = im.convert("L")
        w, h = gray.size
        for x in list(range(70, 150)) + list(range(w - 150, w - 70)):
            for y in range(180, h - 80, 4):
                assert gray.getpixel((x, y)) > 120


def test_schematic_svg_callouts_fit_card_width(tmp_path: Path) -> None:
    out = tmp_path / "diagram.svg"
    create_editorial_svg_diagram(
        out,
        title="大河津分水による越後平野の排水構造と穀倉地帯化の仕組みを一枚で示す模式図",
        caption="x",
        callouts=[
            {"label": "大河津分水路（1922年通水）", "detail": "信濃川の洪水を日本海へ直接逃がす約10kmの人工水路", "highlight": True},
            {"label": "排水機場", "detail": "海抜ゼロメートル地帯から常時排水"},
        ],
    )
    svg = out.read_text(encoding="utf-8")
    import re

    for size, text in re.findall(r'font-size="(\d+)" font-weight="(?:900|500)">([^<]+)</text>', svg):
        if text.startswith("大河津分水による"):
            continue
        assert estimate_text_em(text) * int(size) <= 324 + int(size), text


def test_comparison_split_uses_contain_and_text_fit() -> None:
    tsx = (REPO / "remotion/src/MainVideo.tsx").read_text(encoding="utf-8")
    assert "shouldContainImage" in tsx and 'objectFit: contain ? "contain" : "cover"' in tsx
    assert "fitTextToBox(title" in tsx and "fitTextToBox(body" in tsx
    assert (REPO / "remotion/src/utils/textFit.ts").is_file()


# ---------------------------------------------------------------------------------------------
# 2. Long-form 15-18 minute support
# ---------------------------------------------------------------------------------------------


def test_duration_profiles_scale_for_long_form() -> None:
    planning = load_config(load_env=False).planning
    std = compute_duration_profile(12, planning)
    long16 = compute_duration_profile(16, planning)
    long18 = compute_duration_profile(18, planning)
    assert std.tier == "standard" and std.chapter_count == 5 and std.min_scenes == 22
    assert long16.tier == long18.tier == "long"
    assert long16.chapter_count == 6 and long18.chapter_count == 7
    assert long18.target_narration_chars == 5400
    assert long18.min_narration_chars > std.target_narration_chars
    assert long18.min_scenes > std.max_scenes - 6 and long18.max_scenes >= 50
    assert long18.retention_beats == 3 and long16.key_facts_min == 4
    assert scale_timeout(420, long18, "script") == 630
    assert scale_timeout(420, std, "script") == 420
    # multi-city lists use one chapter per featured place
    assert compute_duration_profile(16, planning, format_type="multi_city_list", item_count=7).chapter_count == 7
    assert "長尺回" in long16.as_prompt_vars()["long_form_guidance"]


def test_duration_range_presets_and_cli_flags() -> None:
    planning = load_config(load_env=False).planning
    assert resolve_target_minutes(planning, None, "extended") == 18
    assert resolve_target_minutes(planning, 17.5, None) == 17.5
    with pytest.raises(ValueError):
        resolve_target_minutes(planning, 25, None)
    args = cli_pipeline.build_parser().parse_args(["all", "--length", "long", "--llm-backend", "claude"])
    assert args.length_preset == "long" and args.llm_backend == "claude"
    args2 = cli_pipeline.build_parser().parse_args(["plan", "--runner", "agy", "--duration-minutes", "16"])
    assert args2.llm_backend == "agy" and args2.duration_minutes == 16
    with pytest.raises(SystemExit):
        cli_pipeline.main(["plan", "--duration-minutes", "25", "--theme", "x"])


def test_render_and_remote_timeouts_scale_with_video_length(tmp_path: Path) -> None:
    video_cfg = load_config(load_env=False).video
    assert render_timeout_seconds(video_cfg, 12 * 60) == 7200
    assert render_timeout_seconds(video_cfg, 18 * 60) == int(18 * 480 + 600)
    rp = create_run(tmp_path, "timeouts", date_str="20261130")
    rp.timings_file.write_text(json.dumps({"total_duration_sec": 18 * 60}), encoding="utf-8")
    assert remote_wait_timeout_seconds(rp) > 5400
    workflow = (REPO / ".github/workflows/render.yml").read_text(encoding="utf-8")
    assert "timeout-minutes: 180" in workflow and "thumbnail_*.png" in workflow


def test_plan_quality_requires_narrative_arc_for_long_form() -> None:
    planning = load_config(load_env=False).planning
    profile = compute_duration_profile(16, planning)
    chapter = {
        "chapter_no": 1,
        "title": "章",
        "subtitle": "",
        "hypothesis_to_test": "仮説",
        "bridge_question": "次は？",
        "key_facts": [{"fact": "f", "value_label": "1", "source_name": "s", "year_or_period": "2020"}] * 2,
    }
    plan = {"theme": {"title": "テスト"}, "chapters": [dict(chapter, chapter_no=i) for i in range(1, 5)]}
    errors = validate_plan_quality(plan, profile)
    assert any("narrative_arc" in e for e in errors)
    assert any("chapters" in e and "at least 6" in e for e in errors)
    assert any("key_facts" in e for e in errors)
    # Legacy call without a profile only checks forbidden phrases
    assert validate_plan_quality(plan) == []
    assert detect_list_item_count("県庁所在地じゃないのに最大都市５選！") == 5


# ---------------------------------------------------------------------------------------------
# 6. Story-beat gates (engagement)
# ---------------------------------------------------------------------------------------------


def test_story_beat_gates_and_greeting_ban() -> None:
    cfg = load_config(load_env=False)
    profile = compute_duration_profile(12, cfg.planning)
    scenes = [{"scene_id": f"s{i}", "story_beat": "evidence"} for i in range(20)]
    errs = validate_story_beats(scenes, profile)
    assert any("cold_open" in e for e in errs) and any("aha_reveal" in e for e in errs)
    assert any("rehook" in e for e in errs) and any("viewer_question" in e for e in errs)

    good = [dict(s) for s in scenes]
    good[0]["story_beat"] = "cold_open"
    good[6]["story_beat"] = "rehook"
    good[13]["story_beat"] = "rehook"
    good[15]["story_beat"] = "aha_reveal"
    good[18]["story_beat"] = "viewer_question"
    assert validate_story_beats(good, profile) == []

    bad_pos = [dict(s) for s in good]
    bad_pos[13]["story_beat"] = "evidence"
    bad_pos[8]["story_beat"] = "rehook"
    assert any("1/3 and 2/3" in e for e in validate_story_beats(bad_pos, profile))

    sample = _sample_script_dict()
    sample["scenes"][0]["narration"] = "こんにちは。今回は旭川を紹介します。"
    sample["reading_overrides"] = [{"surface": "旭川", "reading": "asahikawa"}]
    errors = validate_script_quality(sample, cfg, target_minutes=2.0)
    assert any("greeting" in e for e in errors)
    assert any("hiragana/katakana" in e for e in errors)


def test_prompts_carry_story_drive_and_profile_placeholders() -> None:
    plan_md = (REPO / "prompts/plan.md").read_text(encoding="utf-8")
    script_md = (REPO / "prompts/script.md").read_text(encoding="utf-8")
    theme_md = (REPO / "prompts/theme.md").read_text(encoding="utf-8")
    for token in ("narrative_arc", "aha_reveal", "rehook_points", "scale_comparisons", "{{long_form_guidance}}"):
        assert token in plan_md
    for token in ("story_beat", "reading_overrides", "{{target_scenes}}", "{{retention_beats}}", "だから何？"):
        assert token in script_md
    assert "アハ体験" in theme_md
    for text in (plan_md, script_md, theme_md):
        assert "この土地の理由です" not in text.replace("「この土地の理由」", "").replace("「それがこの土地の理由です」", "").replace(
            "「それが、この土地の理由です」", ""
        ) or "禁止" in text


# ---------------------------------------------------------------------------------------------
# 3. Pronunciation (TTS-only readings)
# ---------------------------------------------------------------------------------------------


def _repo_dictionary() -> PronunciationDictionary:
    return PronunciationDictionary(load_dictionary_file(REPO / "config/pronunciation_dict.yaml"))


def test_pronunciation_dictionary_core_places_and_guards() -> None:
    d = _repo_dictionary()
    cases = {
        "弘前市は城下町です。": "ひろさき市は城下町です。",
        "大河津分水と大河津の堰。": "おおこうづぶんすいとおおこうづの堰。",
        "安積疏水が郡山を潤した。": "あさかそすいがこおりやまを潤した。",
        "直江津、酒田、帯広、稚内。": "なおえつ、さかた、おびひろ、わっかない。",
        "新宮から北山村へ。": "しんぐうからきたやまむらへ。",
        "大分県と大分類。": "おおいた県と大分類。",
        "神戸市と神戸町。": "こうべ市と神戸町。",
        "三重県津市と沼津市。": "三重県つしと沼津市。",
        "直方体と直方市。": "直方体とのおがた市。",
        "行方不明者と行方市。": "行方不明者となめがたし。",
        # viewer-reported misreadings in the Shikoku video (checked with AivisSpeech /audio_query)
        "伊予鉄道の松山駅は松山市駅へ改称。": "伊予鉄道のまつやまえきはまつやましえきへ改称。",
        "松山城の丘と松山城下町。": "まつやまじょうの丘と松山城下町。",
        "松山と三津の間、三津浜港。": "松山とみつの間、三津浜港。",
        "15万石の城下町。": "15まんごくの城下町。",
        "大坂への渡海と塩田の取引。塩田町。": "おおさかへの渡海とえんでんの取引。塩田町。",
        "横に開けた平野。窓を開けた。": "横にひらけた平野。窓を開けた。",
        "いわゆるDID人口、一点集中型。": "いわゆるディーアイディー人口、いってんしゅうちゅう型。",
        "日本有数の水城でした。": "日本ゆうすうのみずじろでした。",
        # measured AivisSpeech misreadings in 20261206/20261208 runs
        "神戸港と港町と旧港。": "コウベコウとミナトマチとキュウコウ。",
        "中心市街地が空洞化。": "チュウシンシガイチが空洞化。",
        "高潮の被害と湧水量の回復。": "タカシオの被害とユウスイリョウの回復。",
        "山陰道と県境と戦前・戦後期。": "サンインドウとケンザカイとセンゼン・センゴキ。",
        "外港として栄えた街。": "外港としてさかえた街。",
        "新幹線が通って20年。学校に通って3年。": "新幹線がとおって20年。学校に通って3年。",
        "神戸市北区や西区、南区と東区。港北区と城東区。": "こうべ市キタクやニシク、ミナミクとヒガシク。港北区と城東区。",
    }
    for src, expected in cases.items():
        result = d.apply(src)
        assert result.text == expected, src
        assert sentence_signature(result.text) == sentence_signature(src)


def test_script_overrides_win_and_invalid_readings_are_ignored() -> None:
    script = {
        "reading_overrides": [
            {"surface": "神戸", "reading": "かんべ", "kind": "place"},
            {"surface": "上川盆地", "reading": "カミカワボンチ"},
            {"surface": "播磨平野", "reading": "はりまへいや", "kind": "place"},
            {"surface": "広畑町", "reading": "ひろはたちょう", "kind": "place"},
            {"surface": "旭川", "reading": "Asahikawa"},
        ]
    }
    entries = entries_from_script(script)
    assert {e.surface for e in entries} == {"神戸", "上川盆地", "播磨平野", "広畑町"}
    by_surface = {e.surface: e.reading for e in entries}
    # hiragana は/へ inside noun overrides are normalised to katakana so TTS never reads them as ワ/エ
    assert by_surface["播磨平野"] == "ハリマヘイヤ"
    assert by_surface["広畑町"] == "ヒロハタチョウ"
    merged = PronunciationDictionary(merge_entries(load_dictionary_file(REPO / "config/pronunciation_dict.yaml"), entries))
    assert merged.apply("三重県の神戸。").text == "三重県のかんべ。"
    cfg = load_config(load_env=False)
    built = build_pronunciation_dictionary(cfg.tts, script, cfg.resolve_path)
    assert built is not None and built.entries["神戸"].reading == "かんべ"
    assert hiragana_to_katakana("ひろさき") == "ヒロサキ"


def test_tts_text_substitution_keeps_subtitle_text(tmp_path: Path) -> None:
    d = _repo_dictionary()
    narration = "弘前は城下町です。なぜ青森ではないのでしょうか？"
    tts_text, applied = prepare_tts_text(narration, d)
    assert tts_text.startswith("ひろさき") and applied[0]["surface"] == "弘前"
    segs = [
        {"text": "ひろさきは城下町です。", "start_sec": 0.0, "end_sec": 1.0},
        {"text": "なぜ青森ではないのでしょうか？", "start_sec": 1.3, "end_sec": 2.5},
    ]
    restored = restore_segment_texts(segs, narration, tts_text)
    assert restored[0]["text"] == "弘前は城下町です。" and restored[0]["tts_text"] == "ひろさきは城下町です。"

    cfg = load_config(load_env=False)
    rp = create_run(tmp_path, "reading-voice", date_str="20261130")
    script = _sample_script_dict()
    script["scenes"][0]["narration"] = "弘前と大河津分水。地図で見ると、意外な共通点があります。"
    script["scenes"][0]["subtitle_lines"] = ["弘前と大河津分水。", "地図で見ると、意外な共通点があります。"]
    script["reading_overrides"] = [{"surface": "上川盆地", "reading": "かみかわぼんち", "kind": "place"}]
    rp.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    run_voice_stage(cfg, rp, tts_backend_override="tone_stub", allow_fallback=False)
    log = json.loads((rp.logs_dir / "voice_log.json").read_text(encoding="utf-8"))
    first = next(item for item in log if item.get("scene_id") == script["scenes"][0]["scene_id"] and "backend" in item)
    assert first["tts_text"].startswith("ひろさきとおおこうづぶんすい")
    assert {r["surface"] for r in first["applied_readings"]} >= {"弘前", "大河津分水"}
    timings = json.loads(rp.timings_file.read_text(encoding="utf-8"))
    chunk_texts = "".join(c["text"] for c in timings["scenes"][0]["subtitle_chunks"])
    assert "弘前" in chunk_texts and "ひろさき" not in chunk_texts


def test_aivisspeech_user_dictionary_strategies() -> None:
    entries = [
        ReadingEntry(surface="弘前", reading="ひろさき"),
        ReadingEntry(surface="大分", reading="おおいた", not_before=("類",)),
    ]
    sub = AivisSpeechBackend(pronunciation_strategy="substitute")
    with patch("tts.backends.aivisspeech_backend.requests") as req:
        assert sub.register_pronunciations(entries) == set()
        req.post.assert_not_called()
    assert sub.keeps_kanji_for_registered is False

    ud = AivisSpeechBackend(pronunciation_strategy="user_dict")
    ud._ready_verified = True
    with patch("tts.backends.aivisspeech_backend.requests") as req:
        req.RequestException = Exception
        get_resp = MagicMock()
        get_resp.json.return_value = {}
        req.get.return_value = get_resp
        post_resp = MagicMock(status_code=200)
        req.post.return_value = post_resp
        registered = ud.register_pronunciations(entries)
    assert registered == {"弘前"}  # guarded entry is never registered engine-side
    params = req.post.call_args.kwargs["params"]
    assert params["surface"] == "弘前" and params["pronunciation"] == "ヒロサキ"
    assert ud.keeps_kanji_for_registered is True


# ---------------------------------------------------------------------------------------------
# 5. claude CLI runner
# ---------------------------------------------------------------------------------------------


def test_extract_json_payload_handles_claude_envelopes() -> None:
    assert extract_json_payload(json.dumps({"type": "result", "result": "", "structured_output": {"a": 1}})) == {"a": 1}
    assert extract_json_payload(json.dumps({"type": "result", "result": "```json\n{\"b\": 2}\n```"})) == {"b": 2}
    with pytest.raises(ValueError):
        extract_json_payload(json.dumps({"type": "result", "is_error": True, "result": "Credit balance too low"}))


def test_claude_runner_command_stdin_schema_and_logging(tmp_path: Path) -> None:
    cfg = load_config(load_env=False)
    theme_schema = cfg.resolve_path(cfg.schemas["theme"])
    script_schema = cfg.resolve_path(cfg.schemas["script"])
    calls: list[tuple[list[str], int, str | None]] = []
    payload = {
        "candidates": [
            {
                "title": f"候補{i}",
                "theme_slug": f"c-{i}",
                "region": "北海道",
                "target_place": "旭川市",
                "core_paradox": "逆説",
                "hypothesis_hook": "仮説",
                "primary_sources_hint": "国勢調査",
                "novelty_reason": "未制作",
            }
            for i in range(3)
        ],
        "selected_index": 0,
        "selected_theme": {
            "title": "候補0",
            "theme_slug": "c-0",
            "region": "北海道",
            "target_place": "旭川市",
            "core_paradox": "逆説",
            "key_question": "なぜ？",
        },
    }

    def fake_exec(cmd: list[str], timeout: int, stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
        calls.append((cmd, timeout, stdin_text))
        if len(calls) == 1:
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"type": "result", "result": "not json at all"}), stderr="")
        return subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps({"type": "result", "is_error": False, "structured_output": payload}), stderr=""
        )

    runner = create_llm_runner(cfg, "claude", executor=fake_exec, executable="claude-mock")
    assert isinstance(runner, ClaudeRunner) and runner.name == "claude"
    with patch("src.llm_runner.time.sleep"):
        result = runner.run_json_prompt("theme", "テーマを選んでください", theme_schema, tmp_path / "logs")
    assert result["selected_theme"]["theme_slug"] == "c-0"
    cmd, timeout, stdin_text = calls[0]
    assert cmd[0] == "claude-mock" and cmd[1] == "-p"
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert cmd[cmd.index("--tools") + 1] == ""
    assert "--no-session-persistence" in cmd and "--disable-slash-commands" in cmd
    inline_schema = json.loads(cmd[cmd.index("--json-schema") + 1])
    assert inline_schema["title"] == json.loads(theme_schema.read_text(encoding="utf-8"))["title"]
    # claude's validator rejects the draft-2020-12 meta-schema URI, so it must be stripped inline.
    assert "$schema" not in inline_schema
    assert cmd[cmd.index("--model") + 1] == cfg.raw["claude"]["model"]
    assert "テーマを選んでください" in stdin_text and "JSON Schema" in stdin_text
    assert timeout == int(cfg.raw["claude"]["timeout_seconds"]) + 15
    assert "前回出力の修正指示" in calls[1][2]  # retry carries the error back
    log = json.loads((tmp_path / "logs" / "theme_claude_attempt_2.json").read_text(encoding="utf-8"))
    assert log["runner"] == "claude" and "<json-schema>" in log["command"]

    raw = json.loads(json.dumps(cfg.raw))
    raw["claude"]["max_inline_schema_chars"] = 2000
    small_cfg = type(cfg)(raw=raw, repo_root=cfg.repo_root)
    small_runner = ClaudeRunner(small_cfg, executor=fake_exec, executable="claude-mock")
    big_cmd, stdin_big = small_runner.build_command(
        stage="script", attempt=1, prompt_text="p", schema_path=script_schema, timeout_sec=600, logs_dir=tmp_path / "logs"
    )
    assert "--json-schema" not in big_cmd  # oversized schema -> embedded in the stdin prompt only
    assert '"reading_overrides"' in stdin_big
    assert sum(len(part) for part in big_cmd) < 2000


def test_claude_runner_failure_and_backend_selection(tmp_path: Path) -> None:
    cfg = load_config(load_env=False)
    schema = cfg.resolve_path(cfg.schemas["theme"])

    def failing(cmd: list[str], timeout: int, stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="auth required")

    runner = ClaudeRunner(cfg, executor=failing, executable="claude-mock")
    with patch("src.llm_runner.time.sleep"), pytest.raises(LLMExecutionError, match="claude"):
        runner.run_json_prompt("theme", "x", schema, tmp_path / "logs")

    assert isinstance(create_llm_runner(cfg), AgyRunner)  # default stays agy
    raw = json.loads(json.dumps(cfg.raw))
    raw["llm"]["backend"] = "claude"
    cfg2 = type(cfg)(raw=raw, repo_root=cfg.repo_root)
    assert isinstance(create_llm_runner(cfg2), ClaudeRunner)
    assert isinstance(create_llm_runner(cfg2, "agy"), AgyRunner)
    with pytest.raises(ValueError):
        create_llm_runner(cfg, "gpt")

    with (
        patch("pipeline.create_llm_runner") as mock_factory,
        patch("pipeline.run_theme_stage", side_effect=RuntimeError("stop")),
    ):
        with pytest.raises(RuntimeError, match="stop"):
            cli_pipeline.main(["theme", "--llm-backend", "claude"])
    assert mock_factory.call_args.args[1] == "claude"


# ---------------------------------------------------------------------------------------------
# 4. Thumbnails: subject framing + variants
# ---------------------------------------------------------------------------------------------


def test_fit_viewport_places_all_subjects_in_safe_area() -> None:
    safe = SafeBox()
    yokohama = (35.4437, 139.6380)
    annaka = (36.3990, 138.8740)
    gifuhashima = (35.3159, 136.6855)
    framing = fit_viewport([yokohama, annaka, gifuhashima], safe=safe)
    assert framing.fits
    for lat, lon in (yokohama, annaka, gifuhashima):
        x, y = project_point(lat, lon, framing.lat, framing.lon, framing.zoom)
        assert safe.contains(x, y), (lat, lon, x, y)
    single = fit_viewport([yokohama], safe=safe, single_point_zoom=10)
    x, y = project_point(*yokohama, single.lat, single.lon, single.zoom)
    assert single.zoom == 10 and abs(x - safe.cx) < 1 and abs(y - safe.cy) < 1


def test_geometry_validator_flags_offscreen_targets() -> None:
    props = {
        "spec": {"visual_style": "illustrated_map", "illustration_elements": {"motif": "region_highlight"}},
        "targetFocusPoint": {"x": 2400.0, "y": 700.0},
        "targetRegionPolygons": [[[2300, 600], [2500, 600], [2500, 800], [2300, 800]]],
        "targetRegionCentroid": {"x": 2400.0, "y": 700.0},
    }
    issues = validate_thumbnail_geometry(props)
    assert any("focus point" in i for i in issues)
    assert any("highlight region" in i for i in issues)
    ok = {
        "spec": props["spec"],
        "targetFocusPoint": {"x": 960.0, "y": 720.0},
        "targetRegionPolygons": [[[900, 660], [1020, 660], [1020, 780], [900, 780]]],
        "targetRegionCentroid": {"x": 960.0, "y": 720.0},
    }
    assert validate_thumbnail_geometry(ok) == []


def _multi_city_run(tmp_path: Path):
    cfg = load_config(load_env=False)
    rp = create_run(tmp_path / "runs", "multi-city-thumb", date_str="20261130")
    plan = {
        "theme": {
            "title": "日本の孤立新幹線駅5選",
            "theme_slug": "isolated-stations-5",
            "region": "全国",
            "target_place": "横浜市",
            "core_question": "なぜ田んぼの中に新幹線駅が？",
            "hook_paradox": "1日269人の駅と36万人の駅",
            "yardstick_rule": "駅勢圏人口",
            "format_type": "multi_city_list",
            "featured_places": ["羽島市", "尾道市", "東広島市", "安中市", "横浜市"],
        }
    }
    script = _sample_script_dict()
    script["target_place"] = "横浜市"
    script["format_type"] = "multi_city_list"
    script["featured_places"] = plan["theme"]["featured_places"]
    # The best-scored map scene is centred on Nagoya (the original mismatch scenario).
    nagoya_view = {"lat": 35.1709, "lon": 136.8815, "zoom": 10, "pitch": 0, "bearing_start": 0, "bearing_end": 0, "camera_motion": "static"}
    script["scenes"][0]["visual_spec"] = _make_visual_spec(map_view=nagoya_view, markers=[{"name": "名古屋", "lat": 35.1709, "lon": 136.8815, "kind": "city"}])
    rp.plan_file.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    rp.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    sid = script["scenes"][0]["scene_id"]
    nagoya_bg = rp.maps_dir / "nagoya_relief.png"
    Image.new("RGB", (1920, 1080), (120, 180, 90)).save(nagoya_bg)
    map_data = {
        "width": 1920,
        "height": 1080,
        "map_center": {"lat": 35.17, "lon": 136.88, "zoom": 9},
        "gsi_backdrop": "",
        "islands": [],
        "scenes": {
            sid: {
                "map_style": "relief",
                "map_view": nagoya_view,
                "effective_zoom": 10,
                "backdrop_path": "04_assets/maps/nagoya_relief.png",
                "markers": [{"name": "名古屋", "lat": 35.1709, "lon": 136.8815, "x": 960, "y": 540}],
                "routes": [],
                "regions": [],
            }
        },
    }
    rp.map_data_file.write_text(json.dumps(map_data, ensure_ascii=False), encoding="utf-8")
    return cfg, rp, plan, script, map_data


def test_thumbnail_variants_fallback_schema_and_metadata(tmp_path: Path) -> None:
    cfg, rp, plan, script, map_data = _multi_city_run(tmp_path)
    payload = build_fallback_thumbnail_variants(plan, script, map_data)
    concepts = [v["concept"] for v in payload["variants"]]
    assert concepts == ["map_focus", "illustration_compare", "hook_banner"]
    assert [v["visual_style"] for v in payload["variants"]] == ["illustrated_map", "illustrated_compare", "banner_impact"]
    assert payload["variants"][0]["illustration_elements"]["motif"] == "bullseye_pins"
    assert validate_thumbnail_variants(payload) == []
    assert validate_json(payload, cfg.resolve_path(cfg.schemas["thumbnail_variants"])) == []

    stored = generate_thumbnail_spec(cfg, rp, offline=True, force=True)
    assert validate_json(stored, cfg.resolve_path(cfg.schemas["thumbnail"])) == []
    assert stored["top_hook"] == stored["variants"][stored["recommended_index"]]["top_hook"]
    legacy = normalize_thumbnail_payload({k: v for k, v in stored.items() if k not in {"variants", "recommended_index"}})
    assert len(legacy["variants"]) == 1

    dup = {"variants": [payload["variants"][0], dict(payload["variants"][0])], "recommended_index": 5}
    errs = validate_thumbnail_variants(dup)
    assert any("different concept" in e for e in errs) and any("recommended_index" in e for e in errs)

    from src.assets.youtube_metadata import write_youtube_metadata_outputs

    write_youtube_metadata_outputs(cfg, rp, thumbnail_spec=stored)
    meta = json.loads(rp.youtube_metadata_file.read_text(encoding="utf-8"))
    assert [v["path"] for v in meta["thumbnail_variants"]] == [f"out/thumbnail_{i}.png" for i in (1, 2, 3)]
    assert sum(1 for v in meta["thumbnail_variants"] if v["recommended"]) == 1
    assert validate_json(meta, cfg.resolve_path(cfg.schemas["youtube_metadata"])) == []


def test_multi_city_thumbnail_frames_its_own_subjects_not_scene_backdrop(tmp_path: Path) -> None:
    cfg, rp, plan, script, map_data = _multi_city_run(tmp_path)
    payload = build_fallback_thumbnail_variants(plan, script, map_data)
    map_focus = payload["variants"][0]
    props = build_thumbnail_props(cfg, rp, map_focus, enable_network=False)
    report = props["framingReport"]
    assert report["remaining_issues"] == []
    # Offline: the Nagoya backdrop cannot contain all five cities, so it must not be reused.
    assert props["fallbackReliefBackdrop"] != "04_assets/maps/nagoya_relief.png"
    pins = props["projectedPins"]
    # Offline, only places in the bundled census DB resolve; unresolved ones are dropped, never faked.
    names = {p["name"] for p in pins}
    assert names <= {"羽島市", "尾道市", "東広島市", "安中市", "横浜市"} and {"横浜市", "尾道市"} <= names
    safe = SafeBox.from_config(cfg.raw.get("thumbnail"))
    assert all(safe.contains(p["x"], p["y"], margin=40) for p in pins)
    assert props["sceneGeo"]["markers"] == []  # unrelated scene markers are never drawn

    # Region-focus variant: red region (if resolvable), arrow target and focus all inside the frame.
    focus_variant = dict(map_focus)
    focus_variant["illustration_elements"] = {
        "motif": "region_highlight",
        "highlight_region_name": "横浜市",
        "pointer_arrow": True,
        "neighbor_labels": ["川崎市"],
    }
    props2 = build_thumbnail_props(cfg, rp, focus_variant, enable_network=False)
    fp = props2["targetFocusPoint"]
    assert safe.contains(fp["x"], fp["y"], margin=40)
    assert props2["framingReport"]["remaining_issues"] == []
    assert abs(props2["mapView"]["lat"] - 35.17) > 0.05 or abs(props2["mapView"]["lon"] - 136.88) > 0.05

    # A compare item that cannot be resolved is dropped instead of borrowing a random marker.
    cmp_variant = dict(payload["variants"][1])
    cmp_variant["illustration_elements"] = {
        "motif": "compare_buildings",
        "highlight_region_name": "横浜市",
        "compare_items": [
            {"label": "存在しない架空駅XYZ", "tag_text": "269人", "scale": "small"},
            {"label": "横浜市", "tag_text": "36万人", "scale": "large"},
        ],
    }
    props3 = build_thumbnail_props(cfg, rp, cmp_variant, enable_network=False)
    assert props3["spec"]["illustration_elements"]["motif"] == "region_highlight"
    assert any("dropped unresolvable" in n for n in props3["framingReport"]["notes"])


# --------------------------------------------------------------------------------------------
# 7. parallel `pipeline.py all --llm-backend claude` runs
# --------------------------------------------------------------------------------------------


def test_claude_stage_overrides_pick_model_per_stage(tmp_path: Path) -> None:
    cfg = load_config(load_env=False)
    runner = ClaudeRunner(cfg, executable="claude-mock")
    schema = cfg.resolve_path(cfg.schemas["theme"])

    def model_args(stage: str) -> tuple[str, str, str | None]:
        cmd, _ = runner.build_command(
            stage=stage, attempt=1, prompt_text="p", schema_path=schema, timeout_sec=60, logs_dir=tmp_path
        )
        fallback = cmd[cmd.index("--fallback-model") + 1] if "--fallback-model" in cmd else None
        return cmd[cmd.index("--model") + 1], cmd[cmd.index("--effort") + 1], fallback

    overrides = cfg.raw["claude"]["stage_overrides"]
    assert model_args("theme") == (cfg.raw["claude"]["model"], cfg.raw["claude"]["effort"], None)
    assert model_args("plan")[1] == overrides["plan"]["effort"]
    assert model_args("script") == (
        overrides["script"]["model"], overrides["script"]["effort"], overrides["script"]["fallback_model"]
    )
    assert "stage_overrides" not in runner.stage_settings("script")


def _make_run(runs_dir: Path, run_id: str, title: str, slug: str, place: str) -> None:
    (runs_dir / run_id / "logs").mkdir(parents=True)
    (runs_dir / run_id / "logs" / "run_meta.json").write_text(
        json.dumps({"theme_title": title, "theme_slug": slug, "target_place": place}, ensure_ascii=False),
        encoding="utf-8",
    )


def test_find_theme_conflict_checks_slug_title_and_concurrent_place(tmp_path: Path) -> None:
    from src.run_manager import find_theme_conflict

    _make_run(tmp_path, "20261130_old", "旭川の謎", "asahikawa", "旭川市")
    sel = {"title": "別テーマ", "theme_slug": "other", "target_place": "旭川市"}
    # Same place as an *older* run is allowed (a new angle on a known city) ...
    assert find_theme_conflict(tmp_path, sel, {"20261130_old"}) is None
    # ... but not when that run was started concurrently with this selection.
    assert find_theme_conflict(tmp_path, sel, set())["run_id"] == "20261130_old"
    assert find_theme_conflict(tmp_path, {"title": "旭川 の謎", "theme_slug": "x"}, None)["run_id"] == "20261130_old"
    assert find_theme_conflict(tmp_path, {"title": "x", "theme_slug": "asahikawa"}, None) is not None


def test_theme_selection_reselects_when_parallel_run_claims_theme(tmp_path: Path) -> None:
    cfg = load_config(load_env=False)
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    raw = json.loads(json.dumps(cfg.raw))
    raw["project"]["runs_dir"] = str(runs_dir)
    cfg2 = type(cfg)(raw=raw, repo_root=cfg.repo_root)
    assert cfg2.runs_dir == runs_dir
    picks = iter([
        {"title": "旭川の謎", "theme_slug": "asahikawa", "target_place": "旭川市"},
        {"title": "函館の坂", "theme_slug": "hakodate", "target_place": "函館市"},
    ])

    def fake_theme_stage(_cfg, _theme, logs_dir, agy_runner=None, genre=None):
        logs_dir.mkdir(parents=True, exist_ok=True)
        selected = next(picks)
        if selected["theme_slug"] == "asahikawa":
            # A parallel process claims the same theme while this LLM call is in flight.
            _make_run(runs_dir, "20261130_asahikawa", "旭川の謎", "asahikawa", "旭川市")
        (logs_dir / "theme_selection.json").write_text("{}", encoding="utf-8")
        return {"selected_theme": selected}

    args = cli_pipeline.build_parser().parse_args(["theme"])
    with patch("pipeline.run_theme_stage", side_effect=fake_theme_stage):
        run_paths, title, slug = cli_pipeline._prepare_run_for_theme_and_plan(cfg2, args, None)
    assert (title, slug) == ("函館の坂", "hakodate")
    assert run_paths.root.parent == runs_dir and (run_paths.logs_dir / "theme_selection.json").exists()
    assert not list(runs_dir.glob(".tmp_theme_*"))
