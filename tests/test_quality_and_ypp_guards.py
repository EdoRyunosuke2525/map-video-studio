"""Tests for 2026-12-13 quality, YouTube metrics, and YPP repetitive-content safeguards."""

from __future__ import annotations

from pathlib import Path

from src.assets.audio_fetcher import _find_user_bgm_file, list_user_bgm_files
from src.assets.geo_processor import resolve_profile_endpoint_labels
from src.assets.image_relevance import is_acceptable, score_candidate
from src.stages.script_stage import select_closing_cta
from src.stages.shorts_stage import (
    DEFAULT_SHORTS_SETTINGS,
    char_budget,
    find_ungrounded_short_numbers,
    validate_shorts,
)


def test_profile_endpoint_labels_match_nearest_markers_not_blind_order() -> None:
    # Route runs from Kurashiki (west) to Okayama (east), while markers are listed Okayama first.
    markers = [
        {"name": "岡山駅", "lat": 34.6663, "lon": 133.9181},
        {"name": "倉敷駅", "lat": 34.6020, "lon": 133.7654},
    ]
    start_lbl, end_lbl = resolve_profile_endpoint_labels(
        34.6020, 133.7654, 34.6663, 133.9181, markers=markers
    )
    assert start_lbl == "倉敷駅"
    assert end_lbl == "岡山駅"


def test_profile_endpoint_labels_never_emit_placeholder_b() -> None:
    # Only one marker exists near start; end should fall back to compass or route name, never "地点B".
    markers = [{"name": "岡山駅", "lat": 34.6663, "lon": 133.9181}]
    start_lbl, end_lbl = resolve_profile_endpoint_labels(
        34.6663, 133.9181, 34.6663, 134.15, markers=markers
    )
    assert start_lbl == "岡山駅"
    assert end_lbl == "東端"
    assert end_lbl != "地点B"


def test_profile_endpoint_labels_parse_route_name_when_markers_absent() -> None:
    start_lbl, end_lbl = resolve_profile_endpoint_labels(
        34.60, 133.70, 34.70, 133.95, route={"name": "吉備高原〜児島湾"}, markers=[]
    )
    assert start_lbl == "吉備高原"
    assert end_lbl == "児島湾"


def test_archive_relevance_rejects_modern_camera_street_photo() -> None:
    scored = score_candidate(
        query="Okayama census record",
        caption="岡山の統計記録",
        title="DSC_20230514_Okayama_Street.jpg",
        description="Modern street view in Okayama",
        categories="Streets in Okayama",
        media_kind="archive",
    )
    assert not is_acceptable(scored, 0.34)
    assert scored["reject"] == "archive_modern_photo"


def test_archive_relevance_accepts_historical_map_document() -> None:
    scored = score_candidate(
        query="Okayama historic map",
        caption="岡山の古地図",
        title="Okayama_historic_map_1890_Meiji.jpg",
        description="Meiji period topographic map of Okayama",
        categories="Old maps of Okayama",
        media_kind="archive",
    )
    assert scored["reject"] == ""


def test_bgm_rotates_deterministically_across_multiple_tracks(tmp_path: Path) -> None:
    for name in ("01_track.mp3", "02_track.mp3", "03_track.mp3", "04_track.mp3"):
        (tmp_path / name).write_bytes(b"ID3" + b"\x00" * 200)
    assert len(list_user_bgm_files(tmp_path)) == 4
    picked = {_find_user_bgm_file(tmp_path, selection_key=f"20261213_run_{i}").name for i in range(12)}
    assert len(picked) >= 2
    assert _find_user_bgm_file(tmp_path, selection_key="run_a") == _find_user_bgm_file(
        tmp_path, selection_key="run_a"
    )


def test_closing_cta_rotates_across_variants() -> None:
    cfg = {
        "closing_cta": "default",
        "closing_cta_variants": ["CTA A", "CTA B", "CTA C", "CTA D"],
    }
    picked = {select_closing_cta(cfg, seed=f"run_{i}") for i in range(16)}
    assert len(picked) >= 2
    assert select_closing_cta(cfg, seed="same") == select_closing_cta(cfg, seed="same")


def test_shorts_char_budget_calibrated_to_measured_speaking_rate() -> None:
    lo, hi = char_budget(DEFAULT_SHORTS_SETTINGS)
    assert 165 <= lo <= 185
    assert 230 <= hi <= 255


def test_shorts_number_grounding_allows_spoken_and_differenced_numbers_and_rejects_ungrounded() -> None:
    script = {
        "scenes": [
            {
                "scene_id": "s01",
                "narration": "姫路市は約51万8,000人。神戸市は約149万5,000人です。",
            }
        ]
    }
    # 98万人 ≈ 149.5万 - 51.8万 = 97.7万 -> grounded via difference!
    ok_short = {
        "hook_text": "姫路より神戸が98万人多い謎",
        "cover_bottom": "98万人差",
        "segments": [{"narration": "姫路52万人に対し神戸は150万人。なぜ98万人も違う？"}],
    }
    assert find_ungrounded_short_numbers(ok_short, script) == []

    # 300万人 is neither spoken nor a difference -> ungrounded!
    bad_short = {
        "hook_text": "300万人が集まる謎",
        "cover_bottom": "300万人",
        "segments": [{"narration": "なぜ300万人も集まるのでしょうか？"}],
    }
    assert "300万人" in find_ungrounded_short_numbers(bad_short, script)


def test_validate_shorts_rejects_premise_denial_hooks() -> None:
    script = {
        "scenes": [
            {"scene_id": "s01", "narration": "浜松市は79万人、静岡市は69万人。約10万人の差があります。"},
            {"scene_id": "s02", "narration": "鉄道と工業の集積が背景にあります。"},
        ]
    }
    body = "県庁所在地の静岡市69万人より、隣の浜松市79万人の方が約10万人も多い理由を地図で確かめます。江戸時代の宿場町から明治の鉄道開通を経て、楽器や二輪車の産業が根付き、周囲の町村とも合併しながら都市圏を広げました。地形と交通網が分けた歴史の分岐点とは。続きは本編で。"
    payload = {
        "shorts": [
            {
                "short_id": "short_01",
                "angle": "comparison",
                "title": "浜松が静岡より10万人多いのは広いだけ？ #Shorts",
                "hook_text": "広いだけ？10万人差",
                "cover_top": "浜松と静岡",
                "cover_bottom": "10万人差の謎",
                "description_lead": "浜松と静岡の人口差を地図で比較。",
                "segments": [
                    {"narration": "浜松が10万人多いのは広いだけ？", "visual_scene_id": "s01"},
                    {"narration": body[:165], "visual_scene_id": "s02"},
                ],
            }
        ]
    }
    errs = validate_shorts(payload, script, count=1, settings=DEFAULT_SHORTS_SETTINGS)
    assert any("premise-denial" in e or "広いだけ" in e for e in errs)
