"""2026-12-13 audit: viewer-facing text must not leak production notes; small output fixes."""

from src.assets.description_builder import (
    build_youtube_description,
    description_lead_from_script,
    public_chapter_title,
)
from src.public_text import has_editorial_note, strip_editorial_notes
from src.script_compaction import derive_subtitle_lines
from src.stages.shorts_stage import _HOOK_TENSION_RE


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
