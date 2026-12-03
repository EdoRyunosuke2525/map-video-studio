"""Guards from the audit of the 2026-12-03 runs (kitakyushu / osaka-yokohama / yamaguchi)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from PIL import Image

from src.assets.geo_verifier import snap_rejection, verify_scene_markers
from src.assets.image_relevance import score_candidate
from src.assets.title_optimizer import select_titles
from src.duration_profile import compute_duration_profile
from src.fact_consistency import narration_event_years, reconcile_event_years
from src.stages.script_stage import measure_opening
from src.stages.shorts_stage import autofix_shorts, choose_cover_backdrop

KF_NARRATION = (
    "1975年、北九州市は約106万人、福岡市は約100万人でした。逆転は、次の5年で起きます。1980年、福岡市は108万人。"
    "1975年に上だった北九州が抜かれたのは、公害の時代に人が減ったからではありませんでした。"
)


def test_marker_is_not_snapped_to_a_far_homonym() -> None:
    # 小郡駅 (山口市, 34.15/131.40) → GSI AddressSearch returned 福岡県小郡市, 110 km away.
    markers = [{"name": "小郡駅", "kind": "station", "lat": 34.1495, "lon": 131.3966}]
    with patch("src.assets.geo_verifier.geocode_japan_place", return_value=(33.396, 130.555)), patch(
        "src.assets.geo_verifier.classify_land_water", return_value="land"
    ):
        verified, diag = verify_scene_markers(
            markers, scene_id="sc13", view_lat=34.0, view_lon=131.2, eff_z=9, target_place="山口県山口市",
            gsi_config={}, tile_cache_dir=None, vector_cache_dir=None, enable_network=True,
        )
    assert verified[0]["lat"] == 34.1495 and verified[0]["coord_status"] == "verified"
    assert diag["snapped_count"] == 0
    assert any(w["issue"] == "snap_rejected" for w in diag["warnings"])


def test_small_drift_is_still_snapped() -> None:
    assert snap_rejection(34.150, 131.400, 34.170, 131.420, "gsi_geocoder", view_lat=34.15, view_lon=131.41, eff_z=11) is None
    assert "cap" in (snap_rejection(34.15, 131.40, 33.43, 133.23, "gsi_geocoder", view_lat=34.0, view_lon=131.5, eff_z=8) or "")


def test_reversal_year_in_copy_follows_the_narration() -> None:
    assert dict(narration_event_years(KF_NARRATION)) == {"1980": 1}
    fixed, notes = reconcile_event_years("北九州vs福岡 1975年に逆転した九州の大都市", KF_NARRATION)
    assert fixed == "北九州vs福岡 1980年に逆転した九州の大都市" and notes
    # The census year of a statistic is not an event year; unrelated years stay untouched.
    assert reconcile_event_years("1920年は小樽が札幌より大きかった", "2020年国勢調査で逆転が見えます。")[1] == []
    ambiguous = "1960年に逆転した。その後1990年に再び逆転した。"
    text, notes = reconcile_event_years("1975年の逆転", ambiguous)
    assert text == "1975年の逆転" and any("不一致" in n for n in notes)


def test_titles_and_shorts_get_the_narrated_year() -> None:
    script = {"scenes": [{"scene_id": "s06", "narration": KF_NARRATION}], "target_place": "北九州市"}
    spec = {"youtube_titles": {"options": [{"title": "北九州vs福岡 1975年に逆転した九州の大都市、物差しを変えると再逆転"}], "recommended_index": 0}}
    title, _cands, rows = select_titles({"theme": {"target_place": "福岡県北九州市・福岡市"}}, script, spec)
    assert "1975年に逆転" not in title and all("1975年に逆転" not in r["title"] for r in rows)
    shorts = autofix_shorts(
        {"shorts": [{"title": "北九州が福岡に抜かれた1975年の逆転", "hook_text": "1975年の逆転", "segments": [], "hashtags": []}]},
        script,
    )
    assert "1980年" in shorts["shorts"][0]["title"] and shorts["shorts"][0]["hook_text"] == "1980年の逆転"


def test_relevance_rejects_other_city_other_country_and_other_era() -> None:
    assert score_candidate("Yamaguchi city hall Yamaguchi", title="File:Shimonoseki City Hall.jpg")["reject"].startswith("city_conflict")
    assert score_candidate("commuter train rush hour Tokyo", title="File:Parsons Blvd; Rush Hour E train to 179th St.jpg")["reject"]
    assert score_candidate("Yamaguchi townscape", title="File:Shinsyu, Suwa.jpg")["reject"]
    assert score_candidate("Kanpo 1959 official gazette", title="File:Kanpo 2017 Naha Tomigusuku.jpg")["score"] < 0.34
    assert not score_candidate("Yamaguchi station Yamaguchi city", title="File:JR Yamaguchi Station.jpg")["reject"]


def test_opening_budget_subtracts_scene_overhead_and_measures_render() -> None:
    plain = compute_duration_profile(12, {"estimated_chars_per_minute": 300})
    padded = compute_duration_profile(12, {"estimated_chars_per_minute": 300, "opening": {"scene_overhead_sec": 1.7}})
    assert padded.intro_max_chars == 216 < plain.intro_max_chars and padded.cold_open_max_chars == 72
    timings = {
        "total_duration_sec": 900,
        "intro_lead_in_sec": 1.0,
        "scenes": [{"chapter_no": 0, "scene_duration_sec": d} for d in (17.2, 14.0, 14.1, 14.1)] + [{"chapter_no": 1, "scene_duration_sec": 30}],
    }
    m = measure_opening(timings, {"opening": {"cold_open_max_sec": 16, "intro_max_sec": 50}})
    assert m["intro_sec"] == 59.4 and m["chapter1_start_sec"] == 60.4 and len(m["warnings"]) == 1


def test_short_cover_skips_blank_backdrops(tmp_path: Path) -> None:
    (tmp_path / "04_assets" / "maps").mkdir(parents=True)
    (tmp_path / "04_assets" / "images").mkdir(parents=True)
    Image.new("RGB", (200, 120), (236, 236, 232)).save(tmp_path / "04_assets" / "maps" / "blank.png")
    photo = Image.new("RGB", (200, 120), (30, 90, 160))
    for x in range(0, 200, 20):
        for y in range(120):
            photo.putpixel((x, y), (240, 200, 40))
    photo.save(tmp_path / "04_assets" / "images" / "s02.jpg")
    map_data = {"scenes": {"s02": {"backdrop_path": "04_assets/maps/blank.png"}}}
    credits = {"images": [{"scene_id": "s02", "role": "primary", "media_kind": "photo", "local_path": "04_assets/images/s02.jpg"}]}
    assert choose_cover_backdrop(tmp_path, {"source_scene_ids": ["s02"]}, map_data, credits) == ("s02", "04_assets/images/s02.jpg")
    assert choose_cover_backdrop(tmp_path, {"source_scene_ids": ["s02"]}, map_data, {"images": []}) is None
