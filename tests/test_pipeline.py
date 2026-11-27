"""Unit and integration tests for map-video-studio Python pipeline."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from src.agy_runner import AgyExecutionError, AgyRunner, extract_json_payload
from src.assets.image_fetcher import fetch_scene_image
from src.config import load_config
from src.run_manager import create_run, list_past_runs, slugify_theme
from src.schema_validator import validate_json
from src.stages.assets_stage import run_assets_stage
from src.stages.theme_stage import run_theme_stage
from src.stages.voice_stage import run_voice_stage
from tts.audio_probe import measure_audio_duration
from tts.factory import create_tts_backend


def test_slugify_theme_produces_ascii_safe_slug() -> None:
    assert slugify_theme("任意のテーマ", preferred_slug="Asahikawa Basin!") == "asahikawa-basin"
    pure_ja = slugify_theme("なぜ盆地に人が住むのか")
    assert pure_ja.startswith("theme-")
    assert pure_ja.isascii()
    mixed_ja = slugify_theme("なぜ周りに何もない盆地に31万人？")
    assert mixed_ja.startswith("31-")
    assert mixed_ja.isascii()


def test_run_manager_creates_isolated_dirs_and_indexes_history(tmp_path: Path) -> None:
    r1 = create_run(tmp_path, "asahikawa-basin", date_str="20261127")
    r2 = create_run(tmp_path, "asahikawa-basin", date_str="20261127")
    assert r1.run_id == "20261127_asahikawa-basin"
    assert r2.run_id == "20261127_asahikawa-basin-2"
    assert r1.audio_dir.is_dir()
    assert r1.images_dir.is_dir()
    assert r1.logs_dir.is_dir()
    assert r1.out_dir.is_dir()

    r1.plan_file.write_text(
        json.dumps(
            {
                "theme": {
                    "title": "なぜ周りに何もない盆地に31万人？ 旭川",
                    "theme_slug": "asahikawa-basin",
                    "target_place": "北海道旭川市",
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    history = list_past_runs(tmp_path)
    assert len(history) == 2
    assert history[0]["target_place"] == "北海道旭川市"


def test_extract_json_payload_handles_structured_output_and_fences() -> None:
    envelope = json.dumps(
        {
            "status": "SUCCESS",
            "structured_output": {"status": "ok", "message": "ready"},
            "response": "",
        }
    )
    assert extract_json_payload(envelope) == {"status": "ok", "message": "ready"}

    fenced = json.dumps({"response": "```json\n{\"hello\": 123}\n```"})
    assert extract_json_payload(fenced) == {"hello": 123}


def test_agy_runner_retries_on_schema_validation_error_and_logs(tmp_path: Path) -> None:
    cfg = load_config()
    schema_path = cfg.resolve_path(cfg.schemas["theme"])
    valid_payload = {
        "candidates": [
            {
                "title": f"なぜ極寒の地に街？ 候補{i}",
                "theme_slug": f"candidate-{i}",
                "region": "北海道",
                "target_place": f"都市{i}",
                "core_paradox": "逆説",
                "hypothesis_hook": "仮説",
                "primary_sources_hint": "国勢調査",
                "novelty_reason": "未制作",
            }
            for i in range(3)
        ],
        "selected_index": 0,
        "selected_theme": {
            "title": "なぜ極寒の地に街？ 候補0",
            "theme_slug": "candidate-0",
            "region": "北海道",
            "target_place": "都市0",
            "core_paradox": "逆説",
            "key_question": "なぜ人が暮らすのか",
        },
    }

    attempts = {"count": 0}

    def fake_exec(cmd: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
        attempts["count"] += 1
        if attempts["count"] == 1:
            stdout = json.dumps({"structured_output": {"bad": "shape"}})
        else:
            stdout = json.dumps({"structured_output": valid_payload})
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

    runner = AgyRunner(cfg, executor=fake_exec, agy_executable="agy-mock")
    result = runner.run_json_prompt("theme", "pick theme", schema_path, tmp_path / "logs")
    assert result["selected_theme"]["theme_slug"] == "candidate-0"
    assert attempts["count"] == 2
    assert (tmp_path / "logs" / "theme_agy_attempt_1.json").exists()
    assert (tmp_path / "logs" / "theme_agy_attempt_2.json").exists()


def test_agy_runner_raises_after_max_retries(tmp_path: Path) -> None:
    cfg = load_config()
    schema_path = cfg.resolve_path(cfg.schemas["theme"])

    def failing_exec(cmd: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")

    runner = AgyRunner(cfg, executor=failing_exec, agy_executable="agy-mock")
    with pytest.raises(AgyExecutionError):
        runner.run_json_prompt("theme", "pick theme", schema_path, tmp_path / "logs")


def test_theme_stage_explicit_and_auto(tmp_path: Path) -> None:
    cfg = load_config()
    explicit = run_theme_stage(cfg, "なぜ帯広に16万人？", tmp_path / "logs")
    assert explicit["mode"] == "explicit"
    assert explicit["selected_theme"]["title"] == "なぜ帯広に16万人？"


def _sample_script_dict() -> dict:
    return {
        "video_title": "なぜ周りに何もない盆地に31万人？ 旭川テスト",
        "theme_slug": "asahikawa-test",
        "target_place": "北海道旭川市",
        "map_center": {"lat": 43.7706, "lon": 142.365, "zoom": 8},
        "scenes": [
            {
                "scene_id": "s01",
                "chapter_no": 0,
                "chapter_title": "導入",
                "show_chapter_card": False,
                "chapter_subtitle": "",
                "narration": "北海道の旭川市には、およそ31万人が暮らしています。",
                "subtitle_lines": ["北海道の旭川市には、", "およそ31万人が暮らしています。"],
                "highlight_tokens": ["31万人", "旭川市"],
                "visual_type": "map_elevation",
                "visual_spec": {
                    "headline": "周囲に何もない内陸盆地の31万人",
                    "callout_value": "31万人",
                    "callout_label": "札幌に次ぐ北海道第2の都市",
                    "highlight_region_name": "上川盆地（旭川市）",
                    "image_query": "",
                    "image_caption": "",
                    "source_citation": "出典: 総務省 国勢調査",
                    "map_credit": "地図: 国土地理院 地理院タイルをもとに作成",
                    "markers": [{"name": "旭川", "lat": 43.7706, "lon": 142.365, "kind": "city"}],
                    "routes": [],
                    "chart_data": {"chart_type": "none", "title": "", "unit": "", "items": []},
                    "timeline_events": [],
                    "counter": {
                        "enabled": True,
                        "start_value": 0,
                        "end_value": 31,
                        "prefix": "",
                        "suffix": "万人",
                        "decimals": 0,
                    },
                },
            },
            {
                "scene_id": "s02",
                "chapter_no": 1,
                "chapter_title": "① 港も広い平野もない盆地",
                "show_chapter_card": True,
                "chapter_subtitle": "標高と歴史記録でたどる",
                "narration": "1898年、陸軍の師団が置かれ、鉄道が延びました。",
                "subtitle_lines": ["1898年、陸軍の師団が置かれ、", "鉄道が延びました。"],
                "highlight_tokens": ["1898年", "鉄道"],
                "visual_type": "photo_archive",
                "visual_spec": {
                    "headline": "鉄道と屯田兵・師団の集積",
                    "callout_value": "1898年",
                    "callout_label": "第七師団の設置決定",
                    "highlight_region_name": "旭川市",
                    "image_query": "Asahikawa Station Hokkaido",
                    "image_caption": "旭川駅周辺",
                    "source_citation": "出典: アジア歴史資料センター",
                    "map_credit": "写真: Wikimedia Commons",
                    "markers": [{"name": "旭川駅", "lat": 43.7627, "lon": 142.3587, "kind": "station"}],
                    "routes": [
                        {
                            "label": "函館本線",
                            "kind": "rail",
                            "mode_label": "幹線鉄道",
                            "waypoints": [
                                {"lat": 43.0686, "lon": 141.3507},
                                {"lat": 43.7627, "lon": 142.3587},
                            ],
                        }
                    ],
                    "chart_data": {"chart_type": "none", "title": "", "unit": "", "items": []},
                    "timeline_events": [
                        {"year": "1898年", "title": "第七師団設置", "detail": "上川への配置を決定", "highlight": True}
                    ],
                    "counter": {
                        "enabled": False,
                        "start_value": 0,
                        "end_value": 0,
                        "prefix": "",
                        "suffix": "",
                        "decimals": 0,
                    },
                },
            },
        ],
    }


def test_tone_stub_tts_and_voice_stage_produces_valid_timings(tmp_path: Path) -> None:
    cfg = load_config()
    run_paths = create_run(tmp_path, "test-voice", date_str="20261127")
    script = _sample_script_dict()
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")

    timings = run_voice_stage(cfg, run_paths, tts_backend_override="tone_stub")
    assert timings["total_frames"] > 0
    assert len(timings["scenes"]) == 2
    for sc in timings["scenes"]:
        audio_path = run_paths.root / sc["audio_file"]
        assert audio_path.exists()
        assert measure_audio_duration(audio_path) > 0
        assert sc["subtitle_chunks"]

    errors = validate_json(timings, cfg.resolve_path(cfg.schemas["timings"]))
    assert errors == []


def test_tts_factory_supports_all_backends() -> None:
    cfg = load_config()
    for name in ("edge_tts", "voicevox", "sapi", "tone_stub"):
        backend = create_tts_backend(cfg.tts, backend_override=name)
        assert backend.name == name


def test_assets_stage_offline_and_mocked_wikimedia(tmp_path: Path) -> None:
    cfg = load_config()
    run_paths = create_run(tmp_path, "test-assets", date_str="20261127")
    script = _sample_script_dict()
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")

    # Offline fallback produces map_data.json, fetch_assets.py, schematic image, and valid credits.json
    credits = run_assets_stage(cfg, run_paths, enable_network_override=False)
    assert run_paths.map_data_file.exists()
    assert (run_paths.assets_dir / "fetch_assets.py").exists()
    assert len(credits["images"]) == 1
    assert credits["images"][0]["status"] == "fallback_generated"
    assert (run_paths.root / credits["images"][0]["local_path"]).exists()
    assert validate_json(credits, cfg.resolve_path(cfg.schemas["credits"])) == []

    # Mocked Wikimedia response downloads image with license/author metadata
    api_payload = {
        "query": {
            "pages": {
                "123": {
                    "index": 1,
                    "title": "File:Asahikawa_Station_2020.jpg",
                    "imageinfo": [
                        {
                            "mime": "image/jpeg",
                            "width": 1600,
                            "url": "https://upload.wikimedia.org/test/asahikawa.jpg",
                            "descriptionurl": "https://commons.wikimedia.org/wiki/File:Asahikawa_Station_2020.jpg",
                            "extmetadata": {
                                "LicenseShortName": {"value": "CC BY-SA 4.0"},
                                "Artist": {"value": "<a href='#'>Test Author</a>"},
                            },
                        }
                    ],
                }
            }
        }
    }

    class DummyResp:
        def __init__(self, json_data=None, content=b""):
            self._json = json_data
            self.content = content
            self.status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return self._json

    def fake_get(url, **kwargs):
        if "api.php" in url:
            return DummyResp(json_data=api_payload)
        return DummyResp(content=b"\xff\xd8\xff\xe0MOCKJPEG")

    with patch("src.assets.image_fetcher.requests.get", side_effect=fake_get):
        rec = fetch_scene_image(
            scene_id="s02",
            query="Asahikawa Station",
            caption="旭川駅",
            images_dir=run_paths.images_dir,
            assets_config=cfg.assets,
        )
    assert rec["status"] == "downloaded"
    assert rec["author"] == "Test Author"
    assert rec["license"] == "CC BY-SA 4.0"
    assert (run_paths.root / rec["local_path"]).exists()
