"""2026-12-13 audit: viewer-facing text must not leak production notes; small output fixes."""

from src.assets.description_builder import (
    build_youtube_description,
    description_lead_from_script,
    public_chapter_title,
    select_key_sources,
)
from src.public_text import (
    has_editorial_note,
    strip_editorial_notes,
    strip_editorial_notes_multiline,
)
from src.script_compaction import derive_subtitle_lines
from src.stages.shorts_stage import _HOOK_TENSION_RE
from src.stages.upload_stage import clip_description, clip_title


def test_strip_editorial_notes_removes_published_planning_notes():
    tsu = (
        "三重県の県庁所在地は津市（27.5万人）なのに、人口は北の四日市市（30.5万人）の方が約3万人も多い。"
        "広い県都が、狭い港町に抜かれている（人口数値は企画メモ値。台本段階で2025年国勢調査確定値・速報値と照合。"
        "参考: 2020年国勢調査は四日市311,031人／津276,127人）。"
    )
    out = strip_editorial_notes(tsu)
    assert "企画メモ" not in out and "照合" not in out
    assert "津市（27.5万人）" in out  # ordinary parentheses stay
    miyazaki = "宮崎県内には新幹線の駅が1つもない（2020年国勢調査。2025年確定値が揃えば差し替え）。"
    assert strip_editorial_notes(miyazaki) == "宮崎県内には新幹線の駅が1つもない。"
    hamamatsu = "差は約9.7万人。（企画メモの「11万人差」は住民基本台帳・推計ベースの可能性があり、台本とサムネの数字は同一基準・同一年に揃えて確定する）"
    assert not has_editorial_note(strip_editorial_notes(hamamatsu))
    assert strip_editorial_notes("なぜ高松より松山が多い？") == "なぜ高松より松山が多い？"


def test_description_lead_uses_cold_open_narration_not_plan_numbers():
    plan = {"theme": {"hook_paradox": "津市（27.5万人）より四日市市（30.5万人）が多い（人口数値は企画メモ値）。", "core_question": "なぜか。"}}
    script = {
        "target_place": "三重県津市・四日市市",
        "scenes": [
            {"scene_id": "s01", "chapter_no": 0, "story_beat": "cold_open", "narration": "津市の人口は27万6千人。ところが四日市市は31万1千人。なぜでしょうか？"},
            {"scene_id": "s02", "chapter_no": 1, "chapter_title": "起点の章：港と宿場", "narration": "本編です。"},
        ],
    }
    assert description_lead_from_script(script).startswith("津市の人口は27万6千人。")
    desc = build_youtube_description(plan, script, None, {"sources": []})
    first = desc.splitlines()[0]
    assert "27万6千人" in first and "27.5万人" not in desc and "企画メモ" not in desc
    assert "港と宿場" in desc and "起点の章" not in desc


def test_public_chapter_title_drops_structure_labels():
    assert public_chapter_title("決着の章：物差しを変えた再逆転") == "物差しを変えた再逆転"
    assert public_chapter_title("第3章：県庁と鉄道") == "県庁と鉄道"
    assert public_chapter_title("通説の検証") == "通説の検証"


def test_subtitles_never_split_at_thousands_separator():
    lines = derive_subtitle_lines("大阪市の人口はおよそ275万2,000人で、横浜市は377万7,000人を超えています。")
    assert "".join(lines).replace(" ", "") == "大阪市の人口はおよそ275万2,000人で、横浜市は377万7,000人を超えています。"
    assert not any(line.endswith(",") for line in lines)


def test_past_superlative_hook_counts_as_tension():
    assert _HOOK_TENSION_RE.search("1975年、九州で一番大きかった街は北九州でした。")
    assert _HOOK_TENSION_RE.search("江戸時代は全国4位の城下町でした。")


def test_select_key_sources_strips_editorial_notes_from_year_and_drops_internal_memos():
    sources_data = {
        "sources": [
            {
                "category": "statistics",
                "publisher_or_institution": "総務省統計局",
                "title": "国勢調査（人口等基本集計・時系列）",
                "year": "2020（2025年確定値が公表済みなら優先して差し替え）",
            },
            {
                "category": "primary_document",
                "publisher_or_institution": "名古屋市",
                "title": "名古屋市臨海部防災区域建築条例",
                "year": "伊勢湾台風後（制定年は要確認）",
            },
            {
                "category": "other",
                "publisher_or_institution": "見えてくる地理 制作チーム",
                "title": "本動画の検証メモ（企画・調査データ）",
                "year": "2026",
            },
        ]
    }
    curated = select_key_sources(sources_data)
    assert len(curated) == 2
    years = {item["publisher"]: item["year"] for item in curated}
    assert years["総務省統計局"] == "2020"
    assert years["名古屋市"] == "伊勢湾台風後"

    desc = build_youtube_description({}, {"scenes": []}, None, sources_data)
    assert not has_editorial_note(desc)
    assert "（2020）" in desc
    assert "（伊勢湾台風後）" in desc
    assert "検証メモ" not in desc


def test_strip_editorial_notes_multiline_preserves_layout_and_upload_gate_cleans_legacy_metadata():
    legacy_desc = (
        "三重県の県庁所在地は津市（27.5万人）なのに、人口は四日市市が多い（人口数値は企画メモ値。台本段階で照合）。\n"
        "\n"
        "▶ 本編（フル解説）: タイトル\n"
        "　https://www.youtube.com/watch?v=abc12345678\n"
        "\n"
        "【主な出典】\n"
        "・総務省統計局『国勢調査』（2005〜2020（2025年調査の公表値は要確認））\n"
        "・見えてくる地理 制作チーム『本動画の検証メモ（企画・調査データ）』（2026）\n"
    )
    cleaned = strip_editorial_notes_multiline(legacy_desc)
    assert not has_editorial_note(cleaned)
    assert "　https://www.youtube.com/watch?v=abc12345678" in cleaned
    assert "・総務省統計局『国勢調査』（2005〜2020）" in cleaned
    assert "検証メモ" not in cleaned
    assert "\n\n▶ 本編" in cleaned

    # Upload gate catches legacy cached metadata even if built before the fix
    assert not has_editorial_note(clip_description(legacy_desc))
    assert "（2005〜2020）" in clip_description(legacy_desc)
    assert clip_title("津市vs四日市市（タイトル案：要確認）") == "津市vs四日市市"
