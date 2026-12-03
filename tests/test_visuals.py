"""Visual/graphics contract tests: schema ↔ Remotion type sync for scene transitions,
story-beat badges, camera motions, and the Remotion props wiring."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from src.schema_validator import validate_json
from tests.test_pipeline import _sample_script_dict

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_SCHEMA = ROOT / "schemas" / "script.schema.json"
TYPES_TS = ROOT / "remotion" / "src" / "types.ts"
STORY_BEATS_TS = ROOT / "remotion" / "src" / "utils" / "storyBeats.ts"
TRANSITION_TSX = ROOT / "remotion" / "src" / "components" / "SceneTransition.tsx"


def _scene_props() -> dict:
    schema = json.loads(SCRIPT_SCHEMA.read_text(encoding="utf-8"))
    return schema["properties"]["scenes"]["items"]["properties"]


def _ts_union(type_name: str) -> set[str]:
    text = TYPES_TS.read_text(encoding="utf-8")
    m = re.search(rf"export type {type_name}\s*=([^;]+);", text)
    assert m, f"type {type_name} not found in types.ts"
    return set(re.findall(r'"([a-z0-9_]+)"', m.group(1)))


def _ts_inline_union(field: str) -> set[str]:
    text = TYPES_TS.read_text(encoding="utf-8")
    m = re.search(rf"\b{field}\s*:\s*([^;]+);", text)
    assert m, f"field {field} not found in types.ts"
    return set(re.findall(r'"([a-z0-9_]+)"', m.group(1)))


def test_transition_enum_matches_types_ts() -> None:
    vspec = _scene_props()["visual_spec"]["properties"]
    assert set(vspec["transition"]["enum"]) == _ts_union("SceneTransitionType")
    # every concrete transition has a duration entry in the Remotion component
    tsx = TRANSITION_TSX.read_text(encoding="utf-8")
    for name in _ts_union("SceneTransitionType") - {"auto"}:
        assert re.search(rf"\b{name}:\s*\d+", tsx), f"TRANSITION_FRAMES lacks {name}"


def test_new_visual_fields_are_optional_and_validated() -> None:
    script = _sample_script_dict()
    assert validate_json(script, SCRIPT_SCHEMA) == []  # old scripts stay valid

    ok = copy.deepcopy(script)
    ok["scenes"][0]["visual_spec"]["transition"] = "flash"
    ok["scenes"][0]["visual_spec"]["beat_badge"] = "Q. 考えてみよう"
    ok["scenes"][1]["visual_spec"]["beat_badge"] = ""  # empty hides the badge
    assert validate_json(ok, SCRIPT_SCHEMA) == []

    bad = copy.deepcopy(script)
    bad["scenes"][0]["visual_spec"]["transition"] = "spin"
    assert any("transition" in e for e in validate_json(bad, SCRIPT_SCHEMA))

    too_long = copy.deepcopy(script)
    too_long["scenes"][0]["visual_spec"]["beat_badge"] = "あ" * 13
    assert any("beat_badge" in e for e in validate_json(too_long, SCRIPT_SCHEMA))


def test_story_beat_enum_and_badges_in_sync() -> None:
    schema_beats = set(_scene_props()["story_beat"]["enum"])
    assert schema_beats == _ts_union("StoryBeat")
    text = STORY_BEATS_TS.read_text(encoding="utf-8")
    block = text.split("STORY_BEAT_BADGES", 1)[1].split("};", 1)[0]
    badges = dict(re.findall(r'(\w+):\s*"([^"]+)"', block))
    assert badges, "no default badges defined"
    assert set(badges) <= schema_beats
    for beat in ("viewer_question", "aha_reveal", "rehook"):
        assert beat in badges
    for label in badges.values():
        assert len(label) <= 12  # same cap as visual_spec.beat_badge.maxLength


def test_visual_type_enum_subset_of_types_ts() -> None:
    schema_types = set(_scene_props()["visual_type"]["enum"])
    ts_types = _ts_union("VisualType")
    assert schema_types <= ts_types
    # summary_card is render-only backward compatibility (not offered to the LLM)
    assert ts_types - schema_types <= {"summary_card"}


def test_camera_motion_enum_synced_and_prompt_uses_only_valid_values() -> None:
    schema_motions = set(_scene_props()["visual_spec"]["properties"]["map_view"]["properties"]["camera_motion"]["enum"])
    assert schema_motions == _ts_inline_union("camera_motion")
    prompt = (ROOT / "prompts" / "script.md").read_text(encoding="utf-8")
    # e.g. "pull_out" used to be suggested by the prompt but rejected by the schema (forced retries)
    for motion in re.findall(r'camera_motion[^\n]*?"([a-z_]+)"', prompt):
        assert motion in schema_motions, motion
    assert "pull_out" not in prompt


def test_render_props_include_chapter_progress_toggle() -> None:
    src = (ROOT / "src" / "stages" / "render_stage.py").read_text(encoding="utf-8")
    assert '"showChapterProgress"' in src
    assert "showChapterProgress?: boolean" in TYPES_TS.read_text(encoding="utf-8")
    import yaml

    cfg = yaml.safe_load((ROOT / "config" / "pipeline.yaml").read_text(encoding="utf-8"))
    assert cfg["video"]["show_chapter_progress"] is True


@pytest.mark.parametrize(
    "path",
    [
        "remotion/src/components/NumericCounter.tsx",
        "remotion/src/components/ChapterCard.tsx",
        "remotion/src/ShortVideo.tsx",
    ],
)
def test_text_plates_use_fit_helper(path: str) -> None:
    """Headlines, chapter titles and Shorts fact pills must be fitted (no fixed-size overflow)."""
    assert "fitTextToBox(" in (ROOT / path).read_text(encoding="utf-8")


def test_shorts_fact_pill_and_credit_stay_in_safe_column() -> None:
    text = (ROOT / "remotion" / "src" / "ShortVideo.tsx").read_text(encoding="utf-8")
    fact = text.split("const FactPill", 1)[1].split("const StoryProgress", 1)[0]
    assert 'whiteSpace: "nowrap"' not in fact
    assert "left: SAFE_X0" in fact
    panel = text.split("const ScenePanel", 1)[1].split("const Background", 1)[0]
    assert "fontSize: 17" not in panel
    assert "FONT_SIZES.minCaption" in panel


def _run_textfit_node(tmp_path: Path, script: str) -> list:
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    (tmp_path / "textFit.mts").write_text(
        (ROOT / "remotion" / "src" / "utils" / "textFit.ts").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (tmp_path / "check.mts").write_text(
        'import * as tf from "./textFit.mts";\n' + script, encoding="utf-8"
    )
    proc = subprocess.run(
        [node, "--experimental-strip-types", "--no-warnings", "check.mts"],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    if proc.returncode != 0:
        pytest.skip(f"node cannot run TypeScript directly: {proc.stderr[:200]}")
    return json.loads(proc.stdout)


def test_textfit_keeps_numbers_with_counters_and_avoids_orphans(tmp_path: Path) -> None:
    out = _run_textfit_node(
        tmp_path,
        "console.log(JSON.stringify(["
        "tf.tokenizeForWrap('湿地に4県6市町、700個分と1594年。'),"
        "tf.fitTextToBox('川のない湿地に4県の線', {maxWidthPx: 870, maxLines: 2, maxFontPx: 104, minFontPx: 64}),"
        "tf.fitTextToBox('4つの県の境が集まるのは、', {maxWidthPx: 870, maxLines: 2, maxFontPx: 74, minFontPx: 54}),"
        "]));",
    )
    tokens, hook, caption = out
    for unit in ("4県", "6市町", "700個分", "1594年"):
        assert unit in tokens
    # The Shorts hook used to break as "…湿地に4 / 県の線".
    assert hook["lines"] == ["川のない湿地に", "4県の線"]
    # A 1–2 glyph last line ("… / は、") is avoided: the break moves to the phrase boundary.
    assert caption["lines"] == ["4つの県の境が", "集まるのは、"] and caption["fontSize"] >= 54


def test_textfit_breaks_at_phrase_boundaries_not_inside_words(tmp_path: Path) -> None:
    # Measured on the Shorts covers: a particle opening a line or a split kanji compound.
    out = _run_textfit_node(
        tmp_path,
        "const o = {maxWidthPx: 900, maxLines: 2, maxFontPx: 150, minFontPx: 80};"
        "console.log(JSON.stringify(['密度は大阪が1.4倍','通勤圏は山口が5.3万人逆転','なぜ鉄道が県庁を外した？','地元反対は俗説！']"
        ".map((t) => tf.fitTextToBox(t, o).lines)));",
    )
    for lines in out:
        for prev, line in zip(lines, lines[1:]):
            assert not re.match(r"[ぁ-ゖ、。？！]", line), lines
            assert not (re.match(r"[一-龥]", line) and re.search(r"[一-龥]$", prev)), lines


def test_end_card_wired_through_config_timings_and_remotion(tmp_path: Path) -> None:
    """The channel end card is appended to the LAST scene only and reaches Remotion props."""
    import yaml

    from src.config import load_config
    from src.run_manager import create_run
    from src.stages.render_stage import end_card_props
    from src.stages.voice_stage import run_voice_stage

    cfg = load_config()
    ec = yaml.safe_load((ROOT / "config" / "pipeline.yaml").read_text(encoding="utf-8"))["video"]["end_card"]
    assert ec["enabled"] is False  # new videos end with the spoken closing_cta instead
    assert 5 <= ec["duration_sec"] <= 20  # YouTube end screens: 5-20 s
    props = end_card_props(cfg)
    assert props["subscribeLabel"] == ec["subscribe_label"] and props["likeLabel"] == ec["like_label"]
    assert props["channelName"]

    run_paths = create_run(tmp_path, "test-endcard", date_str="20261203")
    run_paths.script_file.write_text(json.dumps(_sample_script_dict(), ensure_ascii=False), encoding="utf-8")
    off = run_voice_stage(cfg, run_paths, tts_backend_override="tone_stub")
    assert all("end_card_frames" not in s for s in off["scenes"])  # disabled by default

    cfg.video["end_card"]["enabled"] = True
    timings = run_voice_stage(cfg, run_paths, tts_backend_override="tone_stub")
    fps = timings["fps"]
    *others, last = timings["scenes"]
    assert last["end_card_frames"] == round(ec["duration_sec"] * fps)
    assert all("end_card_frames" not in s for s in others)
    assert last["duration_frames"] > last["end_card_frames"]

    ts = TYPES_TS.read_text(encoding="utf-8")
    assert "end_card_frames?: number" in ts and "endCard?: Partial<EndCardConfig>" in ts
    main = (ROOT / "remotion" / "src" / "MainVideo.tsx").read_text(encoding="utf-8")
    assert "<EndCard config={endCard} />" in main
