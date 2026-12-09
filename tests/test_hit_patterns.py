"""Rules learned from the measured hit run 20261128_matsuyama-vs-takamatsu-shikoku.

YouTube Studio (docs/hit_analysis.md): CTR 9.5 % (A/B 11.8 %), browse features 96.3 %, average
view 37 % with retention flat at ~40 % from 1:00 to the end, TV 40.9 % / phone 32.8 % of watch
time, captions off 71.1 %. These tests pin the scoring / validation rules derived from it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from src.assets.thumbnail_ctr import hit_formula, promise_kept, rule_score
from src.assets.title_optimizer import (
    parse_jp_quantities,
    place_tokens,
    score_title,
    select_titles,
    shares_quantity,
    status_reversal,
)
from src.duration_profile import compute_duration_profile
from src.stages.plan_stage import autofix_plan
from src.stages.script_stage import (
    autofix_script,
    mark_spoken_questions,
    validate_open_loops,
    validate_opening_pace,
)
from src.stages.theme_stage import candidate_score

ROOT = Path(__file__).resolve().parents[1]

HIT_TITLE = "なぜ四国の玄関口・高松より松山の方が人口が多い？ 51万人と42万人を分けた地形と交通の差"
HIT_THUMB = {
    "badge_text": "人口逆転",
    "top_hook": "なぜ高松より松山が",
    "bottom_impact": "9.4万人も多い謎",
    "emphasis_word": "9.4万人",
    "question_mark_accent": True,
    "concept": "map_focus",
}
HIT_PLACES = ["愛媛県松山市・香川県高松市", "愛媛県松山市", "香川県高松市"]
HIT_COLD_OPEN = (
    "本州と最短で結ばれ、国の四国機関や大企業の支店が集まる四国の玄関口、高松市。その人口は、約41万7千人です。"
    "ところが四国西部の松山市は、約51万1千人。市の人口では、松山が高松を約9万4千人も上回ります。"
)


def _hit_plan() -> dict:
    return {
        "theme": {
            "title": HIT_TITLE,
            "target_place": "愛媛県松山市・香川県高松市",
            "featured_places": ["愛媛県松山市", "香川県高松市"],
            "format_type": "versus_compare",
            "hook_paradox": "本州と最短で結ばれ、国の四国機関や大企業支店が集まる「四国の玄関口」高松市は人口約42万人。ところが松山市は約51万人と、約9.4万人も上回ります。",
            "core_question": "なぜ松山の方が多いのか？",
        },
        "chapters": [],
    }


# ------------------------------------------------------------------------------------------
# titles
# ------------------------------------------------------------------------------------------


def test_place_tokens_strip_prefecture_prefix():
    toks = place_tokens(["愛媛県松山市・香川県高松市"])
    assert {"松山", "高松", "松山市", "高松市"} <= toks


def test_hit_title_is_status_reversal_and_names_places():
    assert status_reversal(HIT_TITLE)
    row = score_title(HIT_TITLE, place_names=place_tokens(HIT_PLACES), thumbnail_specs=[HIT_THUMB], genre="versus")
    assert "地名がない" not in row["notes"]  # the old matcher only knew 「愛媛県松山」
    assert any("常識の肩書き" in n for n in row["notes"])


def test_status_reversal_recognises_common_status_labels():
    assert status_reversal("なぜ日本第2の都市・大阪より横浜の方が人口が多い？")
    assert status_reversal("なぜ県庁所在地・津市より四日市市の方が人口が多い？")
    assert status_reversal("なぜ九州の玄関口・北九州市は福岡市に抜かれた？")
    assert not status_reversal("松山と高松の人口を地図で比べる")


def test_hit_title_outranks_generic_fallback_templates():
    title, candidates, rows = select_titles(_hit_plan(), {"video_title": HIT_TITLE}, {"variants": [HIT_THUMB]})
    assert title == HIT_TITLE
    generic = [r for r in rows if "標高図と古地図で解く" in r["title"]]
    assert all(r["score"] < rows[0]["score"] for r in generic)
    # the old 30-char cut produced 「…集まる「四国？」 with an unbalanced bracket
    assert not any(c.count("「") != c.count("」") for c in candidates)


def test_title_repeating_the_thumbnail_gap_number_is_penalised():
    places = place_tokens(HIT_PLACES)
    same = score_title("9.4万人も多い松山 なぜ四国の玄関口・高松を超えた？", place_names=places, thumbnail_specs=[HIT_THUMB], genre="versus")
    split = score_title(HIT_TITLE, place_names=places, thumbnail_specs=[HIT_THUMB], genre="versus")
    assert any("強調数字" in n for n in same["notes"])
    assert split["score"] > same["score"]


def test_theme_score_rewards_status_reversal_titles():
    base = {"scores": {}, "format_type": "versus_compare"}
    plain = candidate_score({**base, "title": "松山と高松の人口を比べる"})
    hit = candidate_score({**base, "title": HIT_TITLE})
    assert hit > plain


# ------------------------------------------------------------------------------------------
# numbers
# ------------------------------------------------------------------------------------------


def test_parse_jp_quantities_handles_man_sen_forms():
    assert parse_jp_quantities("9.4万人") == [94000.0]
    assert parse_jp_quantities("約9万4千人") == [94000.0]
    assert parse_jp_quantities("93,696人") == [93696.0]
    assert shares_quantity("9.4万人", "約9万4千人も上回ります")
    assert not shares_quantity("9.4万人", "約51万1千人")


# ------------------------------------------------------------------------------------------
# thumbnail
# ------------------------------------------------------------------------------------------


def test_hit_thumbnail_has_all_four_parts():
    penalty, notes, parts = hit_formula(HIT_THUMB, genre="versus", places=HIT_PLACES)
    assert penalty == 0 and notes == []
    assert parts == {"concept_badge": True, "gap_number": True, "question": True, "both_sides": True}
    score, _ = rule_score(HIT_THUMB, genre="versus", places=HIT_PLACES, opening_text=HIT_COLD_OPEN)
    assert score == 100.0


def test_place_badge_raw_number_and_one_sided_copy_lose_points():
    weak = {
        "badge_text": "松山市",
        "top_hook": "松山はなぜ大きい",
        "bottom_impact": "51万人の街",
        "emphasis_word": "51万人",
        "question_mark_accent": False,
    }
    _, notes, parts = hit_formula(weak, genre="versus", places=HIT_PLACES)
    assert not parts["concept_badge"] and not parts["gap_number"] and not parts["both_sides"]
    good, _ = rule_score(HIT_THUMB, genre="versus", places=HIT_PLACES)
    bad, _ = rule_score(weak, genre="versus", places=HIT_PLACES)
    assert good - bad >= 12


def test_thumbnail_number_must_be_paid_off_in_the_cold_open():
    assert promise_kept(HIT_THUMB, HIT_COLD_OPEN) is True
    assert promise_kept(HIT_THUMB, "高松は四国の玄関口です。") is False
    assert promise_kept({"emphasis_word": "県境"}, HIT_COLD_OPEN) is None
    kept, _ = rule_score(HIT_THUMB, genre="versus", places=HIT_PLACES, opening_text=HIT_COLD_OPEN)
    broken, notes = rule_score(HIT_THUMB, genre="versus", places=HIT_PLACES, opening_text="高松は四国の玄関口です。")
    assert kept - broken == 5 and any("cold open" in n for n in notes)


def test_thumbnail_prompt_carries_the_hit_formula():
    text = (ROOT / "prompts" / "thumbnail.md").read_text(encoding="utf-8")
    for needle in ("実測で勝った型", "概念バッジ", "冒頭15秒で回収", "常識の肩書き＋逆転"):
        assert needle in text


# ------------------------------------------------------------------------------------------
# opening 60 s + open loops
# ------------------------------------------------------------------------------------------


def _scene(sid: str, ch: int, narration: str, vtype: str = "earth_3d") -> dict:
    return {"scene_id": sid, "chapter_no": ch, "narration": narration, "visual_type": vtype}


def test_opening_budget_is_derived_from_config_and_runtime():
    prof = compute_duration_profile(12, {"estimated_chars_per_minute": 300})
    assert (prof.cold_open_max_chars, prof.intro_max_chars, prof.intro_scene_max_chars) == (80, 250, 100)
    short = compute_duration_profile(6, {"estimated_chars_per_minute": 300})
    assert short.intro_max_chars < prof.intro_max_chars  # ≤ 9 % of the runtime
    custom = compute_duration_profile(12, {"opening": {"intro_max_sec": 40, "cold_open_max_sec": 12}})
    assert custom.intro_max_chars == 200 and custom.cold_open_max_chars == 60
    assert "intro_max_chars" in prof.as_prompt_vars()


def test_opening_pace_flags_the_hit_intro_and_passes_a_tight_one():
    prof = compute_duration_profile(12, {"estimated_chars_per_minute": 300})
    long_intro = {
        "scenes": [
            _scene("s01", 0, "あ" * 139 + "9万4千人"),
            _scene("s02", 0, "い" * 146, "map_night_lights"),
            _scene("s03", 0, "手がかりは3つ。1つ目は地形、2つ目は交通です。" + "う" * 100, "map_vector_compare"),
            _scene("s04", 1, "え" * 140, "map_elevation"),
        ]
    }
    warnings = " ".join(validate_opening_pace(long_intro, prof))
    for needle in ("Cold open", "Intro (chapter 0)", "answer roster", "exceed"):
        assert needle in warnings
    tight = {
        "scenes": [
            _scene("s01", 0, "四国の玄関口、高松は約42万人。ところが松山は約51万人。9万4千人も多いんです。"),
            _scene("s02", 0, "1920年、両市の差はわずか4,700人でした。では、なぜ差が開いたのでしょうか？", "mesh_chart"),
            _scene("s03", 0, "そして、数え方を変えると、大小はひっくり返ります。", "map_vector_compare"),
            _scene("s04", 1, "え" * 140, "map_elevation"),
        ]
    }
    assert validate_opening_pace(tight, prof) == []


def test_open_loops_measure_question_chapter_endings():
    flat = {
        "scenes": [
            _scene("s01", 0, "導入。"),
            _scene("s02", 1, "事実です。両面が見えてきます。"),
            _scene("s03", 2, "事実です。この動画では確定できません。"),
            _scene("s04", 3, "事実です。まとめです。"),
            _scene("s05", 4, "最後の本編章です。"),
            _scene("s06", 99, "結び。"),
        ]
    }
    assert validate_open_loops(flat)
    looped = {
        "scenes": [
            _scene("s01", 0, "導入。"),
            _scene("s02", 1, "事実です。では、なぜ差が開いたのでしょうか？"),
            _scene("s03", 2, "事実です。分岐点とは何だったのでしょうか。"),
            _scene("s04", 3, "事実です。本当にそう言い切れるでしょうか？ 次の物差しで逆転します。"),
            _scene("s05", 4, "最後の本編章です。"),
            _scene("s06", 99, "結び。"),
        ]
    }
    assert validate_open_loops(looped) == []


def test_spoken_questions_get_a_visible_question_mark():
    scenes = [
        {"narration": "分岐点とは何だったのでしょうか。差はわずかでした。", "subtitle_lines": ["分岐点とは何だったのでしょうか。"]},
        {"narration": "きっと豊かだったでしょう。なぜ東京になったのか。増えたのか、減ったのか。"},
    ]
    assert mark_spoken_questions(scenes) == 2
    assert scenes[0]["narration"] == "分岐点とは何だったのでしょうか？差はわずかでした。"
    assert scenes[0]["subtitle_lines"] == ["分岐点とは何だったのでしょうか？"]
    # conjecture 「でしょう。」 and a bare 「〜のか。」 list stay statements
    assert scenes[1]["narration"] == "きっと豊かだったでしょう。なぜ東京になったのか？増えたのか、減ったのか。"
    # sentence count unchanged (subtitle alignment)
    assert len(re.findall(r"[。！？]", scenes[0]["narration"])) == 2


def test_autofix_script_marks_questions_before_deriving_subtitles():
    data = {
        "scenes": [
            {
                "scene_id": "s01",
                "chapter_no": 0,
                "narration": "高松より松山が多いのはなぜでしょうか。",
                "visual_type": "earth_3d",
                "visual_spec": {},
            }
        ]
    }
    fixed = autofix_script(data)
    assert fixed["scenes"][0]["narration"].endswith("でしょうか？")
    assert any("？" in line for line in fixed["scenes"][0]["subtitle_lines"])


def test_plan_autofix_turns_bridge_questions_into_questions():
    plan = {
        "chapters": [
            {"bridge_question": "2都市を分けた分岐点とは何だったのでしょうか。"},
            {"bridge_question": "次は交通です。"},
            {"bridge_question": "なぜ逆転したのか？"},
        ]
    }
    autofix_plan(plan)
    assert [c["bridge_question"] for c in plan["chapters"]] == [
        "2都市を分けた分岐点とは何だったのでしょうか？",
        "次は交通です。",
        "なぜ逆転したのか？",
    ]


def test_script_prompt_has_the_opening_budget_placeholders():
    text = (ROOT / "prompts" / "script.md").read_text(encoding="utf-8")
    for needle in ("{{cold_open_max_chars}}", "{{intro_max_chars}}", "{{intro_scene_max_chars}}", "ダブル逆転", "仮説→証拠→意外な逆転→次への問い"):
        assert needle in text


# ------------------------------------------------------------------------------------------
# TV / phone legibility tokens
# ------------------------------------------------------------------------------------------


def test_remotion_type_floor_for_tv_and_phone():
    theme = (ROOT / "remotion" / "src" / "theme.ts").read_text(encoding="utf-8")
    sizes = dict(re.findall(r"(\w+): (\d+),", theme.split("export const FONT_SIZES", 1)[1].split("}", 1)[0]))
    assert int(sizes["minCaption"]) >= 22 and int(sizes["subtitle"]) >= 48
    offenders = []
    for path in (ROOT / "remotion" / "src").rglob("*.tsx"):
        if "Thumbnail" in path.name:
            continue  # 1280×720 still with its own type scale
        if re.search(r"fontSize: (1\d|2[01])\b", path.read_text(encoding="utf-8")):
            offenders.append(path.name)
    assert offenders == [], f"literal font sizes below the TV/phone floor: {offenders}"
    telop = (ROOT / "remotion" / "src" / "components" / "TelopSubtitle.tsx").read_text(encoding="utf-8")
    assert "SUBTITLE_SCRIM_HEIGHT" in telop and "linear-gradient(to top" in telop


# ------------------------------------------------------------------------------------------
# 2026-12-06 Yamaguchi / vidIQ improvements (titles, tags, pinned comments, Shorts)
# ------------------------------------------------------------------------------------------


def test_versus_bare_vs_and_jargon_titles_are_penalised():
    places = place_tokens(["山口県山口市・下関市", "山口県山口市", "山口県下関市"])
    yamaguchi_hit = score_title(
        "なぜ県都・山口より下関の方が人口が多い？ 23.8万人と19万人を分けた海峡と線路",
        place_names=places,
        thumbnail_specs=[{"top_hook": "なぜ山口より下関が", "bottom_impact": "4.7万人も多い謎", "emphasis_word": "4.7万人"}],
        genre="versus",
    )
    bare_vs = score_title("山口vs下関｜DID人口と都市雇用圏で2極の謎を再逆転", place_names=places, genre="versus")
    assert any("常識の肩書き" in n for n in yamaguchi_hit["notes"])
    assert any("両者の実数対比" in n for n in yamaguchi_hit["notes"])
    assert any("専門語・抽象語" in n for n in bare_vs["notes"])
    assert any("A vs B" in n for n in bare_vs["notes"])
    assert yamaguchi_hit["score"] > bare_vs["score"] + 15


def test_compound_target_place_tags_split_cleanly_and_keep_channel_defaults():
    from src.assets.youtube_metadata import generate_youtube_tags

    plan = {
        "theme": {
            "target_place": "山口県山口市・下関市",
            "featured_places": ["山口県山口市", "山口県下関市"],
            "region": "中国地方（山口県）",
        }
    }
    tags = generate_youtube_tags(plan, {"scenes": []}, max_tags=8)
    assert not any("・" in t for t in tags), tags
    assert "山口市" in tags and "下関市" in tags
    assert "見えてくる地理" in tags and "日本地理" in tags
    assert len(tags) <= 8


def test_pinned_comment_includes_viewer_question_first():
    from src.assets.description_builder import build_pinned_comment_memo

    plan = {"narrative_arc": {"viewer_question": "あなたの街では県庁所在地と最大都市が一致していますか？"}}
    credits = {"images": [{"scene_id": "s01", "status": "downloaded", "author": "A", "license": "CC0", "page_url": "https://example.org/1"}]}
    memo = build_pinned_comment_memo({"sources": []}, credits, plan_data=plan)
    assert "あなたの街では県庁所在地と最大都市が一致していますか？" in memo
    assert memo.index("コメントで教えてください") < memo.index("写真・図版の詳細クレジット")


def test_shorts_jargon_gate_compaction_and_enriched_metadata(tmp_path: Path):
    from src.config import load_config
    from src.llm_context import slim_schema
    from src.run_manager import RunPaths
    from src.schema_validator import validate_json
    from src.stages.shorts_stage import autofix_shorts, build_short_metadata, shorts_settings, validate_shorts

    cfg = load_config(load_env=False)
    settings = shorts_settings(cfg)
    assert settings["min_seconds"] == 30 and settings["max_seconds"] == 46 and settings["end_card_sec"] == 1.5

    raw_schema = json.loads(cfg.resolve_path(cfg.schemas["shorts"]).read_text(encoding="utf-8"))
    slim = slim_schema(raw_schema)
    short_item = slim["properties"]["shorts"]["items"]
    seg_item = short_item["properties"]["segments"]["items"]
    assert "source_scene_ids" not in short_item["required"]
    assert "caption_lines" not in seg_item["required"]

    compact_payload = {
        "shorts": [
            {
                "short_id": "short_01",
                "angle": "cold_open_mystery",
                "hook_text": "県都・山口より下関が多い謎",
                "cover_top": "なぜ県庁より多い？",
                "cover_bottom": "4.7万人も逆転",
                "title": "山口より下関が4.7万人多い謎",
                "description_lead": "山口市と下関市の人口逆転の謎を地図でたどります。",
                "hashtags": ["#Shorts", "#山口県"],
                "segments": [
                    {"narration": "県都の山口市より、下関市が4万7千人も多い。なぜでしょうか。", "visual_scene_id": "sc01"},
                    {"narration": "鍵は幕末の山口移鎮と、明治の鉄道が避けた急勾配でした。" + "あ" * 70, "visual_scene_id": "sc02"},
                    {"narration": "さらに、通勤圏で数え直すと順位が再び入れ替わります。" + "い" * 40, "visual_scene_id": "sc03"},
                    {"narration": "続きは本編で。", "visual_scene_id": "sc04"},
                ],
                "cta_text": "続きは本編で",
            }
        ]
    }
    fixed = autofix_shorts(compact_payload)
    assert fixed["shorts"][0]["source_scene_ids"] == ["sc01", "sc02", "sc03", "sc04"]
    assert fixed["shorts"][0]["segments"][0]["narration"].endswith("なぜでしょうか？")
    assert all(seg["caption_lines"] for seg in fixed["shorts"][0]["segments"])
    assert validate_json(fixed, cfg.resolve_path(cfg.schemas["shorts"])) == []

    script_data = {"target_place": "山口県山口市・下関市", "scenes": [{"scene_id": "sc01"}, {"scene_id": "sc02"}, {"scene_id": "sc03"}, {"scene_id": "sc04"}]}
    assert validate_shorts(fixed, script_data, count=1, settings=settings) == []

    jargon_bad = json.loads(json.dumps(fixed))
    jargon_bad["shorts"][0]["segments"][0]["narration"] = "松山のDID人口は高松の約2倍です。"
    assert any("jargon" in err for err in validate_shorts(jargon_bad, script_data, count=1, settings=settings))

    # Measured 2026-12-07 (docs/hit_analysis.md §9): number-less hooks, early area units/definitions
    # and myth_bust openings were the low stayed-to-watch Shorts.
    def errs_for(mutate):
        spec = json.loads(json.dumps(fixed))
        mutate(spec["shorts"][0])
        return "\n".join(validate_shorts(spec, script_data, count=1, settings=settings))

    no_number = errs_for(lambda s: s["segments"][0].update(narration="湖が消えたのは、水位が下がったから？"))
    assert "no concrete number" in no_number
    kanji_number = errs_for(lambda s: s["segments"][0].update(narration="高松より松山の方が、九万人も多い。なぜ？"))
    assert "no concrete number" not in kanji_number
    area = errs_for(lambda s: s["segments"][1].update(narration="面積48.20平方キロメートル、人口404人の村です。" + "あ" * 60))
    assert "area units" in area
    late_area = errs_for(lambda s: s["segments"][3].update(narration="面積は48平方キロ。続きは本編で。"))
    assert "area units" not in late_area
    assert "myth_bust" in errs_for(lambda s: s.update(angle="myth_bust"))
    relaxed = dict(settings, quality={"discouraged_angles": [], "require_number_in_hook": False})
    spec = json.loads(json.dumps(fixed))
    spec["shorts"][0]["angle"] = "myth_bust"
    spec["shorts"][0]["segments"][0]["narration"] = "湖が消えたのは、水位が下がったから？"
    assert validate_shorts(spec, script_data, count=1, settings=relaxed) == []

    rp = RunPaths(run_id="20261206_test", root=tmp_path / "r")
    rp.root.mkdir(parents=True, exist_ok=True)
    rp.script_file.write_text(json.dumps(script_data, ensure_ascii=False), encoding="utf-8")
    meta = build_short_metadata(
        cfg,
        rp,
        fixed["shorts"][0],
        {"total_duration_sec": 38.0},
    )
    assert "見えてくる地理" in meta["tags"] and "山口県" in meta["tags"] and "下関市" in meta["tags"]
    assert "playlist?list=" in meta["description"]


# ------------------------------------------------------------------------------------------
# 2026-12-08 3-hit analysis (Hiroshima vs Fukuyama, binge funnel, hashtags, Shorts tension)
# ------------------------------------------------------------------------------------------


def test_hiroshima_fukuyama_title_recognized_as_versus_and_stiff_niigata_penalised():
    places = place_tokens(["広島県広島市・福山市", "広島県広島市", "広島県福山市"])
    hit = score_title(
        "広島市117万人と福山市44万人を分けた決定的な差。県都ではないのに高松を超えた巨大工業都市の正体",
        place_names=places,
        genre="versus",
    )
    assert any("ジャンルの型（A vs B／明暗）" in n for n in hit["notes"]), hit["notes"]
    assert not any("ジャンルの型が弱い" in n for n in hit["notes"]), hit["notes"]
    assert hit["score"] >= 100.0

    niigata = score_title(
        "新潟市は標高0m以下の低地を含むのに、なぜ洪水で中心部が沈まないのか",
        place_names=["新潟県新潟市"],
        genre="why_paradox",
    )
    assert any("説明調" in n and "を含むのに" in n for n in niigata["notes"]), niigata["notes"]


def test_description_includes_series_playlist_links_and_pinned_comment_fallback():
    from src.assets.description_builder import build_pinned_comment_memo, build_youtube_description
    from src.config import load_config

    cfg = load_config(load_env=False)
    plan = {
        "theme": {
            "target_place": "広島県広島市・福山市",
            "format_type": "versus_compare",
            "hook_paradox": "広島117万人と福山44万人の差。",
        }
    }
    script = {
        "video_title": "広島市と福山市",
        "target_place": "広島県広島市・福山市",
        "format_type": "versus_compare",
        "scenes": [{"scene_id": "s01", "chapter_no": 0, "chapter_title": "導入"}],
    }
    desc = build_youtube_description(plan, script, {"fps": 30, "scenes": [{"scene_id": "s01", "start_frame": 0}]}, {"sources": []}, cfg=cfg)
    assert "【あわせて見たいシリーズ】" in desc
    assert "https://www.youtube.com/playlist?list=PLYl-XucxUXss" in desc

    memo = build_pinned_comment_memo({"sources": []}, None, plan_data=plan)
    assert "広島県広島市・福山市" in memo
    assert "リクエスト" in memo


def test_compound_place_hashtags_and_versus_bare_city_tags():
    from src.assets.youtube_metadata import generate_youtube_hashtags, generate_youtube_tags

    plan = {
        "theme": {
            "target_place": "広島県広島市・福山市",
            "featured_places": ["広島県広島市", "広島県福山市"],
            "format_type": "versus_compare",
            "region": "中国地方（広島県）",
        }
    }
    tags = generate_youtube_tags(plan, {"scenes": [], "format_type": "versus_compare"}, max_tags=10)
    assert "広島" in tags and "福山" in tags, tags
    assert "人口逆転" in tags or "都市比較" in tags, tags
    hashtags = generate_youtube_hashtags(plan, {"target_place": "広島県広島市・福山市"}, tags, max_hashtags=4)
    assert "#広島市" in hashtags and "#福山市" in hashtags, hashtags
    assert not any("・" in h for h in hashtags), hashtags


def test_shorts_rejects_flat_declarative_spoiler_hook():
    from src.config import load_config
    from src.stages.shorts_stage import autofix_shorts, shorts_settings, validate_shorts

    cfg = load_config(load_env=False)
    settings = shorts_settings(cfg)
    script_data = {"target_place": "兵庫県神戸市", "scenes": [{"scene_id": "sc01"}, {"scene_id": "sc02"}, {"scene_id": "sc03"}]}
    payload = autofix_shorts(
        {
            "shorts": [
                {
                    "short_id": "short_01",
                    "angle": "cold_open_mystery",
                    "hook_text": "神戸の大通りは昔川だった",
                    "cover_top": "神戸の大通りの謎",
                    "cover_bottom": "155年前は川",
                    "title": "神戸の大通りは155年前まで川だった？",
                    "description_lead": "神戸の旧生田川をたどります。",
                    "hashtags": ["#Shorts", "#神戸市"],
                    "segments": [
                        {"narration": "三宮の大通りは、155年前まで川でした。", "visual_scene_id": "sc01"},
                        {"narration": "明治の付け替え工事で流れが変わったのです。" + "あ" * 90, "visual_scene_id": "sc02"},
                        {"narration": "続きは本編で。" + "い" * 60, "visual_scene_id": "sc03"},
                    ],
                    "cta_text": "続きは本編で",
                }
            ]
        }
    )
    errs = validate_shorts(payload, script_data, count=1, settings=settings)
    assert any("flat declarative spoiler" in e for e in errs), errs


def test_theme_candidate_score_rewards_versus_and_penalises_off_persona_rent():
    from src.stages.theme_stage import candidate_score

    base_scores = {"gap": 4, "myth_bust": 4, "map_reveal": 4, "relatability": 4, "verifiability": 4, "freshness": 4}
    versus_cand = {
        "title": "なぜ県都・福島より郡山の方が人口が多い？ 33万人と28万人の差",
        "format_type": "versus_compare",
        "hook_angle": "counterintuitive_stat",
        "featured_places": ["福島県福島市", "福島県郡山市"],
        "target_place": "福島県福島市・郡山市",
        "region": "東北地方",
        "scores": base_scores,
    }
    rent_cand = {
        "title": "都心45分で家賃が割に合う東京の鉄道5選",
        "format_type": "multi_city_list",
        "hook_angle": "counterintuitive_stat",
        "featured_places": ["東京都"],
        "target_place": "東京都",
        "region": "関東地方",
        "scores": base_scores,
    }
    assert candidate_score(versus_cand) > candidate_score(rent_cand) + 4.0


def test_end_screen_recommendations_prioritize_same_and_adjacent_region():
    from src.assets.youtube_metadata import format_youtube_post_text, recommend_end_screen_videos

    plan_data = {
        "theme": {
            "title": "なぜ県都・岡山より倉敷が47万人も？",
            "format_type": "versus_compare",
            "region": "中国地方（岡山県）",
            "target_place": "岡山県岡山市・倉敷市",
        }
    }
    script_data = {"video_title": plan_data["theme"]["title"], "format_type": "versus_compare"}
    past_runs = [
        {
            "run_id": "20261208_okayama-vs-kurashiki",
            "title": plan_data["theme"]["title"],
            "format_type": "versus_compare",
            "region": "中国地方（岡山県）",
        },
        {
            "run_id": "20261206_hiroshima-vs-fukuyama",
            "title": "広島市117万人と福山市44万人を分けた決定的な差",
            "format_type": "versus_compare",
            "region": "中国地方（広島県）",
        },
        {
            "run_id": "20261128_matsuyama-vs-takamatsu-shikoku",
            "title": "なぜ四国の玄関口・高松より松山の方が人口が多い？",
            "format_type": "versus_compare",
            "region": "四国地方",
        },
        {
            "run_id": "20261201_aomori-snow",
            "title": "なぜ豪雪の青森市に26万人？",
            "format_type": "single_deep_dive",
            "region": "東北地方（青森県）",
        },
    ]
    recs = recommend_end_screen_videos(
        plan_data,
        script_data,
        past_runs,
        current_run_id="20261208_okayama-vs-kurashiki",
        max_items=2,
    )
    assert len(recs) == 2
    assert recs[0]["run_id"] == "20261206_hiroshima-vs-fukuyama"
    assert recs[1]["run_id"] == "20261128_matsuyama-vs-takamatsu-shikoku"
    post_text = format_youtube_post_text(
        {
            "title": plan_data["theme"]["title"],
            "title_candidates": [plan_data["theme"]["title"]],
            "tags": ["見えてくる地理"],
            "hashtags": ["#見えてくる地理"],
            "description": "test",
            "end_screen_recommendations": recs,
        }
    )
    assert "終了画面（ラスト20秒）おすすめリンク候補" in post_text
    assert "広島市117万人と福山市44万人" in post_text
