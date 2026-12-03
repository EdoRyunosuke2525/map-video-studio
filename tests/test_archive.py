"""Run archive (src/run_archive.py) and theme de-duplication (src/theme_registry.py)."""

from __future__ import annotations

import gzip
import json
import os
import time
from pathlib import Path

from src.run_archive import archive_run, load_index, prune_blockers, prune_run_media, redact_json, redact_text, restore_run
from src.run_manager import find_theme_conflict, list_past_runs
from src.stages.theme_stage import candidate_score, rerank_theme_selection, validate_theme_selection
from src.theme_registry import duplicate_reason, explicit_title_duplicate, place_key

AOMORI = {
    "title": "なぜ世界有数の豪雪都市に26万人も住む？ 地図と港湾史で解く青森市の立地戦略",
    "theme_slug": "26-3d21b6",
    "target_place": "青森県青森市",
    "format_type": "single_deep_dive",
    "featured_places": ["青森県青森市", "青森港", "青森駅", "八甲田山"],
    "core_question": "年間の累計降雪量が約7mにもなる青森市に、なぜ県庁所在地として約26万人もの人口が集まったのか。",
}
TOKYO_A = {
    "title": "なぜ東京は都心30分でも家賃が割れる？ 地形と鉄道で見る路線5選",
    "theme_slug": "5-1ad0a6",
    "target_place": "東京圏の5路線（中央線・井の頭線・田園都市線・東西線・つくばエクスプレス）",
    "format_type": "multi_city_list",
    "featured_places": [
        "JR中央線（新宿〜国分寺〜立川）",
        "京王井の頭線（渋谷〜吉祥寺）",
        "東急田園都市線（渋谷〜中央林間）",
        "東京メトロ東西線（大手町〜西葛西〜西船橋）",
        "つくばエクスプレス（秋葉原〜六町〜流山おおたかの森）",
    ],
}
TOKYO_B = {
    "title": "東京の家賃と都心45分は両立する？ 地形と鉄道で見る路線5選",
    "theme_slug": "tokyo-rent-akusesu-5",
    "target_place": "東京都心45分圏を走る鉄道5路線",
    "format_type": "multi_city_list",
    "featured_places": [
        "JR中央線（新宿〜立川）",
        "京王井の頭線（渋谷〜吉祥寺）",
        "東急田園都市線（渋谷〜中央林間）",
        "東京メトロ東西線（中野〜西船橋）",
        "つくばエクスプレス（秋葉原〜つくば）",
    ],
}
MATSUYAMA = {
    "title": "なぜ四国の玄関口・高松より松山の方が人口が多い？ 51万人と42万人を分けた地形と交通の差",
    "theme_slug": "matsuyama-vs-takamatsu-shikoku",
    "target_place": "愛媛県松山市・香川県高松市",
    "format_type": "versus_compare",
    "featured_places": ["愛媛県松山市", "香川県高松市"],
}


def test_place_key_normalises_prefecture_suffix_and_notes() -> None:
    assert place_key("岐阜県羽島市（岐阜羽島駅）") == "羽島"
    assert place_key("北海道札幌市") == "札幌"
    assert place_key("JR中央線（新宿〜立川）") == "jr中央線"
    assert place_key("和歌山県東牟婁郡北山村") == "北山"


def test_complete_duplicates_are_detected() -> None:
    assert duplicate_reason(dict(AOMORI, featured_places=["青森市", "弘前市"]), AOMORI) == "same title"
    assert "same places" in (duplicate_reason(TOKYO_B, TOKYO_A) or "")
    reworded = {
        "title": "なぜ青森市は豪雪なのに26万人が暮らす？ 港と鉄道が決めた県都の立地",
        "target_place": "青森県青森市",
        "format_type": "single_deep_dive",
        "core_paradox": "世界有数の豪雪地なのに人口が集まる",
    }
    assert "same subject" in (duplicate_reason(reworded, AOMORI) or "")
    versus_again = {
        "title": "なぜ高松より松山の方が人口が多い？ 地形と鉄道の差",
        "target_place": "松山市・高松市",
        "format_type": "versus_compare",
        "featured_places": ["松山市", "高松市"],
    }
    assert duplicate_reason(versus_again, MATSUYAMA)


def test_similar_themes_are_allowed() -> None:
    # Same city, different mystery.
    nebuta = {
        "title": "なぜ青森ねぶた祭は巨大化した？ 港町の夏祭りの謎",
        "target_place": "青森県青森市",
        "format_type": "single_deep_dive",
        "core_paradox": "祭りの灯籠が巨大化した理由",
    }
    assert duplicate_reason(nebuta, AOMORI) is None
    # Same winning pattern (status reversal × versus) on other cities.
    shizuoka = {
        "title": "なぜ県庁所在地・静岡より浜松の方が人口が多い？",
        "target_place": "静岡県静岡市・浜松市",
        "format_type": "versus_compare",
        "featured_places": ["静岡県静岡市", "静岡県浜松市"],
    }
    assert duplicate_reason(shizuoka, MATSUYAMA) is None
    # Same places, different format.
    assert duplicate_reason(dict(MATSUYAMA, title="松山の城下町", theme_slug="matsuyama-castle-town", format_type="single_deep_dive"), MATSUYAMA) is None


def test_explicit_theme_title_check() -> None:
    assert explicit_title_duplicate(AOMORI["title"].replace(" ", ""), [AOMORI])
    assert explicit_title_duplicate("なぜ県庁所在地・津市より四日市市の方が人口が多い？", [AOMORI, MATSUYAMA]) is None


def _write_run(runs: Path, run_id: str, theme: dict, *, uploaded: bool = True) -> Path:
    root = runs / run_id
    (root / "logs").mkdir(parents=True)
    (root / "out" / "shorts" / "short_01").mkdir(parents=True)
    (root / "03_audio").mkdir()
    (root / "04_assets" / "images").mkdir(parents=True)
    (root / "01_plan.json").write_text(json.dumps({"theme": theme}, ensure_ascii=False), encoding="utf-8")
    (root / "02_script.json").write_text(
        json.dumps({"chapters": [{"scenes": [{"scene_id": "s01"}]}]}, ensure_ascii=False), encoding="utf-8"
    )
    (root / "04_assets" / "map_data.json").write_text(json.dumps({"scenes": {"s01": [1, 2]}}), encoding="utf-8")
    (root / "logs" / "run_meta.json").write_text(
        json.dumps({"theme_title": theme["title"], "pid": 1234, "thumbnail_file": r"C:\Users\someone\proj\map-video-studio\runs\x.png"}),
        encoding="utf-8",
    )
    (root / "out" / "youtube_metadata.json").write_text(
        json.dumps(
            {"title": theme["title"], "youtube_video_id": "abcdefghijk", "youtube_url": "https://youtu.be/abcdefghijk"}
        ),
        encoding="utf-8",
    )
    (root / "out" / "shorts" / "short_01" / "youtube_post.txt").write_text(
        "本編はこちら https://www.youtube.com/watch?v=abcdefghijk\n", encoding="utf-8"
    )
    (root / "out" / "video.mp4").write_bytes(b"0" * 2048)
    (root / "out" / "shorts" / "short_01" / "video.mp4").write_bytes(b"0" * 512)
    (root / "03_audio" / "s01.wav").write_bytes(b"0" * 256)
    (root / "04_assets" / "images" / "a.jpg").write_bytes(b"0" * 128)
    status = "uploaded" if uploaded else "failed"
    (root / "publish_ledger.json").write_text(
        json.dumps({"entries": {"main": {"status": status, "video_id": "abcdefghijk"}}}), encoding="utf-8"
    )
    old = time.time() - 48 * 3600
    for path in root.rglob("*"):
        os.utime(path, (old, old))
    return root


def test_archive_redacts_and_indexes(tmp_path: Path) -> None:
    runs, archive = tmp_path / "runs", tmp_path / "archive"
    root = _write_run(runs, "20261201_aomori", AOMORI)
    record = archive_run(root, archive)
    dest = archive / "runs" / "20261201_aomori"
    assert (dest / "02_script.json").exists()
    with gzip.open(dest / "04_assets" / "map_data.json.gz", "rt", encoding="utf-8") as fh:
        assert json.load(fh)["scenes"]["s01"] == [1, 2]
    text = "".join(p.read_text(encoding="utf-8") for p in dest.rglob("*") if p.suffix in {".json", ".txt"})
    assert "abcdefghijk" not in text and "someone" not in text and "1234" not in text
    assert (archive / "private" / "20261201_aomori" / "publish_ledger.json").exists()
    assert record["upload"]["main"] == "uploaded"
    assert load_index(archive)["runs"][0]["title"] == AOMORI["title"]


def test_archived_theme_stays_known_after_run_folder_is_deleted(tmp_path: Path) -> None:
    runs, archive = tmp_path / "runs", tmp_path / "archive"
    root = _write_run(runs, "20261201_tokyo", TOKYO_A)
    archive_run(root, archive)
    import shutil

    shutil.rmtree(root)
    history = list_past_runs(runs)
    assert [h["run_id"] for h in history] == ["20261201_tokyo"]
    conflict = find_theme_conflict(runs, TOKYO_B, None)
    assert conflict and conflict["run_id"] == "20261201_tokyo" and "same places" in conflict["duplicate_reason"]


def test_prune_only_archived_uploaded_and_idle_runs(tmp_path: Path) -> None:
    runs, archive = tmp_path / "runs", tmp_path / "archive"
    done = _write_run(runs, "20261201_done", AOMORI)
    draft = _write_run(runs, "20261201_draft", MATSUYAMA, uploaded=False)
    assert prune_blockers(done, archive)  # not archived yet
    archive_run(done, archive)
    archive_run(draft, archive)
    assert prune_blockers(done, archive) == []
    assert any("not uploaded" in b for b in prune_blockers(draft, archive))
    assert prune_blockers(draft, archive, include_unpublished=True) == []
    result = prune_run_media(done)
    assert result["freed_bytes"] == 2048 + 512 + 256 + 128
    assert not (done / "out" / "video.mp4").exists() and not (done / "03_audio").exists()
    assert (done / "02_script.json").exists() and (done / "publish_ledger.json").exists()
    assert (done / "MEDIA_PRUNED.json").exists()
    (done / "04_assets" / "map_data.json").unlink()
    restore_run(archive, runs, "20261201_done")
    assert json.loads((done / "04_assets" / "map_data.json").read_text(encoding="utf-8"))["scenes"]["s01"] == [1, 2]


def test_redaction_keeps_source_urls() -> None:
    data = {"sources": [{"url": "https://www.stat.go.jp/data/kokusei/2020/"}], "url": "https://youtu.be/abcdefghijk"}
    out = redact_json(data)
    assert out["sources"][0]["url"].startswith("https://www.stat.go.jp")
    assert "url" not in out
    assert redact_text("see https://www.youtube.com/shorts/abcdefghijk now") == "see <youtube-url> now"


def test_theme_stage_never_selects_a_duplicate_candidate() -> None:
    fresh = dict(MATSUYAMA, title="なぜ県庁所在地・津より四日市の方が人口が多い？", featured_places=["津市", "四日市市"],
                 target_place="三重県津市・四日市市", scores={k: 3 for k in ("gap", "myth_bust", "map_reveal", "relatability", "verifiability", "freshness")})
    dup = dict(TOKYO_B, scores={k: 5 for k in ("gap", "myth_bust", "map_reveal", "relatability", "verifiability", "freshness")})
    past = [dict(TOKYO_A, run_id="20261201_tokyo")]
    assert candidate_score(dup, past) < candidate_score(fresh, past)
    result = rerank_theme_selection({"candidates": [dup, fresh], "selected_index": 0, "selected_theme": dup}, past)
    assert result["selected_theme"]["title"] == fresh["title"]
    assert result["ranking"][-1]["duplicate_of"] == "20261201_tokyo"
    errors = validate_theme_selection({"candidates": [dup], "selected_index": 0}, None, past)
    assert any("duplicates past run" in e for e in errors)
    assert not any("duplicates" in e for e in validate_theme_selection({"candidates": [dup, fresh]}, None, past))
