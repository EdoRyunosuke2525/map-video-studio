"""Script stage: no "not verified" boilerplate, AVD prompt rules, and the compact output contract."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from src.config import load_config
from src.llm_context import estimate_tokens, slim_schema
from src.schema_validator import validate_json
from src.script_compaction import (
    compact_script_for_llm,
    default_map_credit,
    derive_subtitle_lines,
    fill_script_defaults,
    format_source_catalog,
)
from src.stages.script_stage import (
    autofix_script,
    find_unverified_disclaimers,
    is_unverified_disclaimer,
    strip_unverified_disclaimers,
    validate_script_quality,
)

REPO = Path(__file__).resolve().parents[1]
SCHEMA = REPO / "schemas" / "script.schema.json"

PLAN = {
    "primary_sources": [
        {"title": "地理院地図", "publisher_or_institution": "国土地理院", "year": "2026", "category": "modern_map", "url": "https://maps.gsi.go.jp/", "notes": "n"},
        {"title": "国勢調査", "publisher_or_institution": "総務省統計局", "year": "2020", "category": "statistics", "url": "https://www.e-stat.go.jp/", "notes": "n"},
        {"title": "館林市史", "publisher_or_institution": "館林市", "year": "2016", "category": "local_history", "url": "https://example.jp/", "notes": "n"},
    ]
}


def _scene(i: int, chapter: int, narration: str, *, vtype: str = "map_standard", style: str = "std", first: bool = False) -> dict:
    return {
        "scene_id": f"s{i:02d}",
        "chapter_no": chapter,
        "chapter_title": f"第{chapter}章",
        "show_chapter_card": first and chapter not in (0,),
        "chapter_subtitle": f"副題{chapter}",
        "story_beat": "evidence",
        "narration": narration,
        "subtitle_lines": derive_subtitle_lines(narration),
        "highlight_tokens": ["107キロ"],
        "visual_type": vtype,
        "visual_spec": {
            "headline": "川と県境",
            "callout_value": "",
            "callout_label": "",
            "highlight_region_name": "",
            "map_style": style,
            "map_view": {"lat": 36.2, "lon": 139.6, "zoom": 11, "pitch": 0, "bearing_start": 0, "bearing_end": 0, "camera_motion": "zoom_in"},
            "image_query": "",
            "image_caption": "",
            "secondary_image_query": "",
            "secondary_image_caption": "",
            "document_meta": {"title": "", "publisher": "", "year": "", "document_type": "none"},
            "source_citation": "出典: 地理院地図／国勢調査",
            "source_refs": [
                {k: PLAN["primary_sources"][0][k] for k in ("title", "publisher_or_institution", "year", "category", "url")},
                {k: PLAN["primary_sources"][1][k] for k in ("title", "publisher_or_institution", "year", "category", "url")},
            ],
            "map_credit": "地図: 国土地理院 地理院タイル（標準地図）",
            "markers": [],
            "routes": [],
            "chart_data": {"chart_type": "none", "title": "", "unit": "", "items": []},
            "timeline_events": [],
            "counter": {"enabled": False, "start_value": 0, "end_value": 0, "prefix": "", "suffix": "", "decimals": 0},
        },
    }


NARR = [
    "渡良瀬川は、国土交通省の公表値で、幹川流路延長がおよそ107キロ。東京駅から横浜駅までの約4倍です。",
    "ところが、地理院地図で拡大すると、境の線が川の流れから離れ、田畑や水路の間を通る区間が見えてきます。",
    "1954年、館林町は周りの村と合併して館林市になり、邑楽郡から外れました。郡の範囲は、このとき変わりました。",
    "重ねてみると、県境は明治の地図の川筋をなぞっていました。",
]


def make_script() -> dict:
    scenes = []
    prev = None
    for i, text in enumerate(NARR, start=1):
        chapter = 0 if i == 1 else 1
        scenes.append(_scene(i, chapter, text, first=chapter != prev))
        prev = chapter
    return {
        "video_title": "なぜ川を渡らずに県境を越える？",
        "theme_slug": "watarase",
        "target_place": "板倉町",
        "map_center": {"lat": 36.2, "lon": 139.6, "zoom": 10},
        "reading_overrides": [],
        "scenes": scenes,
    }


# ------------------------------------------------------------------------------------------
# "確かめられていません" boilerplate
# ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sentence,expected",
    [
        ("ただ、動機をはっきり書いた一次資料は、この動画では確かめられていません。", True),
        ("ここから先は、見方が分かれるところです。", True),
        ("それを示す一次文書は確認できません。", True),
        ("古地図を見ると、海沿いに整然と並ぶ町の骨格が確認できます。", False),
        ("少なくとも確かめられた区間では、県の線は昔の川筋を残しています。", False),
    ],
)
def test_disclaimer_detection(sentence, expected):
    assert is_unverified_disclaimer(sentence) is expected


def test_strip_removes_meta_disclaimers_and_keeps_one_contested_point():
    scenes = [
        {"scene_id": "s1", "narration": "洪水対策と説明されます。決定の経緯を直接書いた文書は、この動画では確かめられていません。地図を重ねます。"},
        {"scene_id": "s2", "narration": "説は2つあります。ここから先は、見方が分かれるところです。堤防の記録を見ます。"},
        {"scene_id": "s3", "narration": "その経緯を示す記録は確認できません。川筋は動きました。"},
        {"scene_id": "s4", "narration": "この動画では確かめられていません。"},  # never empties a scene
    ]
    removed = strip_unverified_disclaimers(scenes, allowance=1)
    assert len(removed) == 2
    assert "この動画" not in scenes[0]["narration"] and scenes[0]["narration"].endswith("地図を重ねます。")
    assert "見方が分かれる" in scenes[1]["narration"]  # first contested point kept (allowance 1)
    assert scenes[2]["narration"] == "川筋は動きました。"
    assert scenes[3]["narration"] == "この動画では確かめられていません。"
    assert scenes[0]["subtitle_lines"] == derive_subtitle_lines(scenes[0]["narration"])


def test_quality_gate_flags_remaining_disclaimers():
    cfg = load_config(load_env=False)
    script = make_script()
    assert not [e for e in validate_script_quality(script, cfg, 3) if "unverified" in e]
    script["scenes"][1]["narration"] += "その理由は、この動画では確かめられていません。"
    script["scenes"][2]["narration"] += "ここから先は、見方が分かれるところです。"
    errs = [e for e in validate_script_quality(script, cfg, 3) if "unverified" in e]
    assert errs and "この動画では" in errs[0]
    # autofix repairs it deterministically, so the expensive regeneration is not needed.
    fixed = autofix_script(copy.deepcopy(script), PLAN)
    assert find_unverified_disclaimers(fixed["scenes"]) == [("s03", "ここから先は、見方が分かれるところです。")]
    assert not [e for e in validate_script_quality(fixed, cfg, 3) if "unverified" in e]


def test_prompts_no_longer_ask_to_announce_unverified_points():
    script_md = (REPO / "prompts/script.md").read_text(encoding="utf-8")
    style = (REPO / "docs/style_reference.md").read_text(encoding="utf-8")
    plan_md = (REPO / "prompts/plan.md").read_text(encoding="utf-8")
    assert "未確認の告知は書かない" in script_md and "言及もしない" in script_md
    assert "読み上げない" in style and "読み上げず" in plan_md
    assert "と明示する" not in script_md.split("知的誠実性")[-1].split("\n")[0]
    # AVD rules: early hook within 30-45 s, staircase mysteries, spoken rhythm, no recap ending.
    for needle in ("冒頭30〜45秒", "階段状の謎", "耳で心地よいリズム", "終盤の離脱防止"):
        assert needle in script_md


# ------------------------------------------------------------------------------------------
# Compact output contract (output tokens)
# ------------------------------------------------------------------------------------------


def test_derive_subtitle_lines_is_lossless_and_sized():
    for text in NARR + ["国土地理院の色別標高図で東京湾岸の埋め立て地を見ると海抜ゼロメートル以下の土地が帯のように続いているのが分かります。"]:
        lines = derive_subtitle_lines(text)
        assert "".join(lines) == text
        assert all(len(line) <= 28 for line in lines)
        assert all(len(line) >= 4 for line in lines)


def test_fill_restores_the_canonical_script_from_the_compact_output():
    script = make_script()
    assert validate_json(script, SCHEMA) == []
    compact = compact_script_for_llm(script, PLAN)
    scene = compact["scenes"][1]
    assert "subtitle_lines" not in scene and "source_refs" not in scene["visual_spec"]
    assert scene["visual_spec"]["source_ids"] == [0, 1]
    assert "counter" not in scene["visual_spec"] and "map_credit" not in scene["visual_spec"]
    restored = fill_script_defaults(copy.deepcopy(compact), PLAN)
    assert validate_json(restored, SCHEMA) == []
    for a, b in zip(script["scenes"], restored["scenes"]):
        b["visual_spec"].pop("source_ids", None)
        assert a == b


def test_llm_schema_relaxes_only_x_llm_optional_fields():
    canonical = json.loads(SCHEMA.read_text(encoding="utf-8"))
    llm = slim_schema(canonical)
    scene = llm["properties"]["scenes"]["items"]
    vs = scene["properties"]["visual_spec"]
    assert "subtitle_lines" not in scene["required"] and "narration" in scene["required"]
    assert "counter" not in vs["required"] and "source_refs" not in vs["required"]
    assert {"headline", "map_style", "map_view", "source_citation"} <= set(vs["required"])
    assert "x-llm-optional" not in json.dumps(llm)
    # The canonical file contract stays strict: a compact script is NOT a valid 02_script.json.
    assert validate_json(compact_script_for_llm(make_script(), PLAN), SCHEMA)


def test_compact_contract_cuts_script_output_tokens():
    script = make_script()
    full = estimate_tokens(json.dumps(script, ensure_ascii=False, separators=(",", ":")))
    compact = estimate_tokens(json.dumps(compact_script_for_llm(script, PLAN), ensure_ascii=False, separators=(",", ":")))
    assert compact < full * 0.62, (full, compact)


def test_source_catalog_and_map_credit_defaults():
    cat = format_source_catalog(PLAN)
    assert cat.splitlines()[1].startswith("[1] 国勢調査｜総務省統計局｜2020") and "https" not in cat
    assert default_map_credit({"visual_type": "map_elevation", "visual_spec": {"map_style": "relief"}}).endswith("（色別標高図）")
    assert default_map_credit({"visual_type": "photo_archive", "visual_spec": {}}).startswith("写真:")
    out = fill_script_defaults({"scenes": [{"scene_id": "a", "chapter_no": 1, "narration": "x。", "visual_type": "map_standard",
                                            "visual_spec": {"source_ids": [2, 9], "map_style": "std"}}]}, PLAN)
    vs = out["scenes"][0]["visual_spec"]
    assert [r["title"] for r in vs["source_refs"]] == ["館林市史"] and vs["source_ids"] == [2]
    assert out["scenes"][0]["show_chapter_card"] is True


def test_script_prompt_sends_catalog_not_full_sources(tmp_path):
    from src.run_manager import RunPaths
    from src.stages.script_stage import run_script_stage

    cfg = load_config(load_env=False)
    rp = RunPaths(run_id="t", root=tmp_path / "t")
    rp.logs_dir.mkdir(parents=True)
    plan = {"theme": {"title": "t", "format_type": "single_deep_dive"}, "chapters": [], **PLAN}
    rp.plan_file.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    seen = {}

    class Stop(Exception):
        pass

    class Runner:
        name = "fake"

        def base_timeout(self):
            return 60

        def run_json_prompt(self, **kw):
            seen.update(kw)
            raise Stop

    with pytest.raises(Stop):
        run_script_stage(cfg, rp, duration_minutes=3, agy_runner=Runner())
    prompt = seen["prompt_text"]
    assert "[2] 館林市史｜館林市｜2016" in prompt and "https://example.jp/" not in prompt
    assert "{{source_catalog}}" not in prompt
    fixed = seen["autofix"]({"scenes": [{"scene_id": "a", "chapter_no": 1, "narration": "x。", "visual_type": "map_standard", "visual_spec": {"source_ids": [0]}}]})
    assert fixed["scenes"][0]["visual_spec"]["source_refs"][0]["url"] == "https://maps.gsi.go.jp/"


def test_closing_cta_is_ensured_on_last_scene_only() -> None:
    from src.config import load_config
    from src.stages.script_stage import autofix_script, ensure_closing_cta

    cta = load_config().planning["closing_cta"]
    assert "高評価" in cta and "チャンネル登録" in cta and "ご視聴" in cta

    base = {"narration": "こうして地形と歴史が重なり、今の街の姿が形づくられました。ご視聴ありがとうございました。", "subtitle_lines": []}
    sc = dict(base)
    assert ensure_closing_cta(sc, cta) is True
    assert sc["narration"].endswith(cta) and sc["narration"].count("ご視聴") == 1  # thanks replaced, not doubled
    assert sc["subtitle_lines"]
    assert ensure_closing_cta(sc, cta) is False  # idempotent

    data = {"scenes": [{"narration": "冒頭です。"}, dict(base)]}
    autofix_script(data, None, closing_cta=cta)
    assert "高評価" not in data["scenes"][0]["narration"]
    assert data["scenes"][1]["narration"].endswith(cta)
    assert "closing_cta" in (Path(__file__).resolve().parents[1] / "prompts" / "script.md").read_text(encoding="utf-8")
