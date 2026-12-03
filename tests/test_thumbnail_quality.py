"""Thumbnails: seamless backdrops, remote-cluster insets, distinct variants, CTR pick → upload.

Also covers the title optimizer's genre rules and the 〇選 script variety check.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from src.assets.thumbnail_backdrop import build_seamless_backdrop, detect_backdrop_defects
from src.assets.thumbnail_ctr import pick_best, rule_score, score_variant
from src.assets.thumbnail_framing import SafeBox, plan_inset_framing, validate_thumbnail_geometry
from src.assets.title_optimizer import score_title, select_titles
from src.stages.script_stage import validate_list_variety
from src.stages.thumbnail_stage import _inset_label, concept_safe_box, diversify_variants

OKINAWA = [(26.334, 127.806), (26.281, 127.778), (26.379, 127.857)]
KANTO = [(35.89, 140.664), (35.437, 139.426)]
SAFE = SafeBox(x0=140, y0=470, x1=1780, y1=1000)


# ------------------------------------------------------------------------------------------
# backdrop pixel QA
# ------------------------------------------------------------------------------------------


def _banded(tmp_path: Path) -> Path:
    img = Image.new("RGB", (1280, 720), (60, 140, 220))
    d = ImageDraw.Draw(img)
    for x in range(0, 1280, 9):  # textured "relief" (varies along x AND y) so only the band is flat
        for y in range(0, 720, 9):
            d.rectangle((x, y, x + 8, y + 8), fill=(60 + (x * 7 + y * 3) % 60, 120 + (y % 50), 190 + (x % 45)))
    d.rectangle((0, 0, 240, 720), fill=(18, 42, 82))  # the old missing-tile fill
    p = tmp_path / "banded.png"
    img.save(p)
    return p


def test_detects_missing_tile_band_and_seam(tmp_path):
    qa = detect_backdrop_defects(_banded(tmp_path))
    assert not qa["ok"] and qa["bands"]["left"] > 0.15


def test_seamless_backdrop_offline_has_no_bands_or_seams(tmp_path):
    out = tmp_path / "bg.png"
    rep = build_seamless_backdrop(view_lat=33.0, view_lon=134.0, zoom=5, output_path=out, enable_network=False)
    assert rep["ok"] and rep["mode"] == "offline_land_mask"
    with Image.open(out) as im:
        assert im.size == (1920, 1080)
    assert detect_backdrop_defects(out)["ok"]


def test_relief_is_restricted_to_land_when_tiles_are_missing(tmp_path, monkeypatch):
    from src.assets import thumbnail_backdrop as tb

    def partial_tiles(**kw):  # right half covered, left half missing (like relief at z5)
        img = Image.new("RGBA", (kw["width"], kw["height"]), (0, 0, 0, 0))
        ImageDraw.Draw(img).rectangle((kw["width"] // 2, 0, kw["width"], kw["height"]), fill=(150, 200, 120, 255))
        return img, 0.5

    monkeypatch.setattr(tb, "_assemble_mosaic_rgba", partial_tiles)
    out = tmp_path / "bg.png"
    rep = build_seamless_backdrop(view_lat=33.0, view_lon=134.0, zoom=5, output_path=out)
    assert rep["mode"] == "relief_on_land"
    assert detect_backdrop_defects(out)["ok"]  # the straight tile edge never reaches the sea


# ------------------------------------------------------------------------------------------
# inset framing
# ------------------------------------------------------------------------------------------


def test_okinawa_goes_to_an_inset_and_main_map_zooms_in():
    plan = plan_inset_framing(OKINAWA + KANTO, safe=SAFE)
    assert plan.inset_box is not None
    assert sorted(plan.inset_indices) in ([0, 1, 2], [3, 4])
    assert plan.main.zoom >= 8  # vs zoom 5 for everything in one frame
    x, y, w, h = plan.inset_box
    assert x + w <= 1920 and y + h <= 1080 and y >= SAFE.y0  # never under the headline
    assert plan.main_safe.x1 < x  # main subjects are framed away from the inset


def test_no_inset_when_subjects_are_close():
    plan = plan_inset_framing(KANTO + [(35.68, 139.76)], safe=SAFE)
    assert plan.inset_box is None


def test_inset_labels():
    assert _inset_label(KANTO) == "関東"
    assert _inset_label(OKINAWA) == "沖縄"


def test_geometry_check_accepts_inset_pins_and_rejects_hidden_ones():
    inset = {"x": 1324, "y": 636, "w": 560, "h": 380, "imagePath": "x.png", "label": "沖縄", "zoom": 9}
    props = {
        "spec": {"visual_style": "illustrated_map", "illustration_elements": {"motif": "bullseye_pins"}},
        "insetMap": inset,
        "projectedPins": [
            {"name": "沖縄市", "x": 1500, "y": 800, "rank": 1, "in_inset": True},
            {"name": "神栖市", "x": 900, "y": 700, "rank": 2},
            {"name": "隠れ", "x": 1400, "y": 700, "rank": 3},
        ],
    }
    issues = validate_thumbnail_geometry(props, SAFE)
    assert issues == ["pin '隠れ' is hidden under the inset"]


# ------------------------------------------------------------------------------------------
# distinct variants + CTR
# ------------------------------------------------------------------------------------------


def _variant(concept: str, top: str, bottom: str, **kw) -> dict:
    return {"concept": concept, "top_hook": top, "bottom_impact": bottom, "emphasis_word": kw.pop("emph", ""),
            "badge_text": kw.pop("badge", ""), "visual_style": "illustrated_map", "color_scheme": "yellow_red", **kw}


def test_diversify_gives_three_different_art_directions():
    vs = diversify_variants([_variant("map_focus", "a", "b"), _variant("map_focus", "c", "d"), _variant("hook_banner", "e", "f")])
    assert [v["concept"] for v in vs] == ["map_focus", "illustration_compare", "hook_banner"]
    assert len({(v["visual_style"], v["color_scheme"], v["text_layout"]) for v in vs}) == 3
    assert concept_safe_box(SAFE, "illustration_compare").x0 > SAFE.x0  # left side keeps the data cards


def test_rule_score_rewards_numbers_gaps_and_genre():
    good, _ = rule_score(
        _variant("map_focus", "なぜ駅が1つもない？", "14万人も駅ゼロ", emph="14万人", badge="5選"), genre="ranking_list", places=["沖縄市"]
    )
    weak, notes = rule_score(_variant("map_focus", "とても不思議な街の話について", "全国の街を紹介します", badge="5選"), genre="ranking_list")
    assert good > weak + 12
    assert "no number in the copy" in notes and "〇選 count missing" not in notes  # badge carries the count


def test_badge_duplicate_and_render_defects_lower_the_score(tmp_path):
    spec = _variant("map_focus", "なぜ駅が1つもない？", "14万人の街5選", badge="5選", ctr_estimate=8)
    clean = score_variant(spec, {"projectedPins": [{"x": 1, "y": 1}] * 3, "mapView": {"zoom": 9}}, None, genre="ranking_list")
    broken = score_variant(spec, {"projectedPins": [{"x": 1, "y": 1}] * 3, "mapView": {"zoom": 5}}, _banded(tmp_path), genre="ranking_list")
    assert clean["score"] > broken["score"] + 15
    assert any("band" in n or "seam" in n for n in broken["notes"])
    assert "llm" in clean["breakdown"]


def test_pick_best_prefers_llm_on_ties():
    scores = {0: {"score": 80.0}, 1: {"score": 80.6}, 2: {"score": 70.0}}
    assert pick_best(scores, llm_recommended=0) == 0
    assert pick_best(scores, llm_recommended=2) == 0  # LLM pick only wins inside the tie band
    assert pick_best({0: {"score": 50.0}, 1: {"score": 90.0}}, llm_recommended=0) == 1


def test_upload_sends_the_ctr_selected_thumbnail(tmp_path):
    from src.config import load_config
    from src.run_manager import RunPaths
    from src.stages.upload_stage import run_upload_stage, selected_main_thumbnail
    from src.youtube_ledger import load_ledger

    cfg = load_config(load_env=False)
    cfg.raw = copy.deepcopy(cfg.raw)
    cfg.raw["project"]["runs_dir"] = str(tmp_path / "runs")
    rp = RunPaths(run_id="20261202_t", root=tmp_path / "runs" / "20261202_t")
    rp.out_dir.mkdir(parents=True)
    rp.video_file.write_bytes(b"\0" * 64)
    for i in (1, 2, 3):
        (rp.out_dir / f"thumbnail_{i}.png").write_bytes(f"PNG{i}".encode())
    rp.thumbnail_file.write_bytes(b"PNG-stale")
    rp.thumbnail_spec_file.write_text(json.dumps({"recommended_index": 1, "variants": [{}, {"concept": "illustration_compare", "ctr": {"score": 91.5}}, {}]}), encoding="utf-8")
    rp.youtube_metadata_file.write_text(json.dumps({"title": "t", "description": "d", "tags": ["a"], "privacy_status": "unlisted"}), encoding="utf-8")
    path, info = selected_main_thumbnail(rp)
    assert path.name == "thumbnail_2.png" and info["ctr_score"] == 91.5

    class Client:
        sent: list[Path] = []

        def related_video_field(self, c):
            return None

        def insert_video(self, video, body, *, notify_subscribers):
            return {"id": "VID1"}

        def set_thumbnail(self, vid, p):
            Client.sent.append(Path(p))

    run_upload_stage(cfg, rp, client=Client(), include_shorts=False)
    assert Client.sent and Client.sent[0].read_bytes() == b"PNG2"
    entry = load_ledger(rp.root, rp.run_id)["entries"]["main"]
    assert entry["thumbnail_file"] == "thumbnail_2.png" and entry["thumbnail_ctr_score"] == 91.5


# ------------------------------------------------------------------------------------------
# titles
# ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "genre,good,bad",
    [
        ("ranking_list", "駅が1つもない14万人の街5選 線路が来なかった共通点", "なぜ駅がない？ 全国の駅のない街を地図で解説"),
        ("versus", "長野vs松本 なぜ50kmで県庁と商都に分かれた？", "長野と松本の歴史について徹底解説"),
        ("border_mystery", "川を渡らず県境を越える？ 渡良瀬遊水地の4県境", "渡良瀬遊水地の歴史と自然を地図で見る"),
    ],
)
def test_title_score_follows_genre_syntax(genre, good, bad):
    places = ["長野", "松本", "渡良瀬遊水地", "沖縄市"]
    assert score_title(good, place_names=places, genre=genre)["score"] > score_title(bad, place_names=places, genre=genre)["score"]


def test_title_penalises_stiff_wording_and_symbol_spam():
    clean = score_title("なぜ駅がない？ 人口14万人の沖縄市", place_names=["沖縄市"])["score"]
    spam = score_title("【衝撃】駅がない街について徹底解説！？【地理】【歴史】", place_names=["沖縄市"])
    assert clean > spam["score"] + 30 and any("説明調" in n for n in spam["notes"])


def test_select_titles_infers_genre_from_plan():
    plan = {"theme": {"title": "なぜ駅が1つもない？ 14万人の街5選", "format_type": "multi_city_list", "target_place": "沖縄市",
                      "featured_places": ["沖縄市", "神栖市"]}}
    spec = {"youtube_titles": {"options": [
        {"title": "なぜ駅が1つもない？ 14万人の街を地図で解説", "pattern": "question"},
        {"title": "駅ゼロの街5選 沖縄市・神栖市に線路が来なかった理由", "pattern": "list"},
    ]}}
    title, _cands, rows = select_titles(plan, {"target_place": "沖縄市"}, spec)
    assert "5選" in title
    assert any("ジャンルの型" in " ".join(r["notes"]) for r in rows)


# ------------------------------------------------------------------------------------------
# 〇選 script variety + prompt rules
# ------------------------------------------------------------------------------------------


def _list_script(openings: list[str]) -> dict:
    scenes = [{"chapter_no": 0, "narration": "冒頭。"}]
    scenes += [{"chapter_no": i + 1, "narration": f"{o}。続き。"} for i, o in enumerate(openings)]
    return {"format_type": "multi_city_list", "scenes": scenes}


def test_list_variety_flags_template_openings():
    same = _list_script(["第1選は郡山市です", "第2選は浜松市です", "第3選は倉敷市です", "第4選は高岡市です"])
    varied = _list_script(["人口33万人", "1889年、ある決定が", "古地図を開くと", "駅前の商店街を歩くと"])
    assert validate_list_variety(same) and not validate_list_variety(varied)
    assert validate_list_variety({"format_type": "single_deep_dive", "scenes": same["scenes"]}) == []


def test_script_prompt_has_retention_rules_without_bloat():
    text = (Path(__file__).resolve().parents[1] / "prompts" / "script.md").read_text(encoding="utf-8")
    for needle in ("30秒以内の約束", "知的好奇心のうねり", "〇選の単調さ解消", "画面と一緒に覗き込む語り", "第N選は〜"):
        assert needle in text
    assert len(text) < 13500  # token budget guard
