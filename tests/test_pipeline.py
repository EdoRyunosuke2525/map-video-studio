"""Unit and integration tests for map-video-studio Python pipeline."""

from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from src.agy_runner import AgyExecutionError, AgyRunner, extract_json_payload
from src.assets.audio_fetcher import fetch_audio_assets, search_wikimedia_audio
from src.assets.description_builder import build_youtube_description
from src.assets.earth_renderer import (
    decode_gsi_dem_rgb,
    extract_elevation_profile,
    generate_google_earth_kml,
)
from src.assets.image_fetcher import fetch_scene_image
from src.assets.ndl_fetcher import search_ndl_digital
from src.assets.source_registry import build_sources_registry
from src.config import load_config, load_local_env
from src.run_manager import create_run, list_past_runs, slugify_theme
from src.schema_validator import validate_json
from src.stages.assets_stage import run_assets_stage
from src.stages.script_stage import validate_script_quality
from src.stages.theme_stage import run_theme_stage
from src.stages.voice_stage import run_voice_stage
from tts.audio_probe import measure_audio_duration
from tts.backends.aivisspeech_backend import AivisSpeechBackend
from tts.backends.edge_tts_backend import EdgeTtsBackend, split_japanese_sentences
from tts.backends.gemini_tts_backend import GeminiTtsBackend
from tts.base import TTSQuotaExceededError
from tts.factory import create_tts_backend, list_available_backends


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
    assert r1.earth_dir.is_dir()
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


def _make_visual_spec(**overrides) -> dict:
    base = {
        "headline": "テスト見出し",
        "callout_value": "31万人",
        "callout_label": "テスト補足",
        "highlight_region_name": "上川盆地（旭川市）",
        "map_style": "relief",
        "map_view": {
            "lat": 43.7706,
            "lon": 142.365,
            "zoom": 9,
            "pitch": 0,
            "bearing_start": 0,
            "bearing_end": 0,
            "camera_motion": "zoom_in",
        },
        "image_query": "",
        "image_caption": "",
        "secondary_image_query": "",
        "secondary_image_caption": "",
        "document_meta": {
            "title": "",
            "publisher": "",
            "year": "",
            "document_type": "none",
        },
        "source_citation": "出典: 総務省 国勢調査",
        "source_refs": [
            {
                "title": "国勢調査",
                "publisher_or_institution": "総務省統計局",
                "year": "2020",
                "category": "statistics",
                "url": "https://www.stat.go.jp/",
            }
        ],
        "map_credit": "地図: 国土地理院 地理院タイルをもとに作成",
        "markers": [{"name": "旭川", "lat": 43.7706, "lon": 142.365, "kind": "city"}],
        "routes": [],
        "chart_data": {"chart_type": "none", "title": "", "unit": "", "items": []},
        "timeline_events": [],
        "counter": {
            "enabled": False,
            "start_value": 0,
            "end_value": 0,
            "prefix": "",
            "suffix": "",
            "decimals": 0,
        },
    }
    base.update(overrides)
    return base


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
                "narration": "北海道の旭川市には、およそ31万人が暮らしています。なぜこの盆地が選ばれたのでしょうか。",
                "subtitle_lines": [
                    "北海道の旭川市には、およそ31万人が暮らしています。",
                    "なぜこの盆地が選ばれたのでしょうか。",
                ],
                "highlight_tokens": ["31万人", "旭川市"],
                "visual_type": "earth_3d",
                "visual_spec": _make_visual_spec(
                    headline="周囲に何もない内陸盆地の31万人",
                    map_style="earth_3d",
                    map_view={
                        "lat": 43.7706,
                        "lon": 142.365,
                        "zoom": 10,
                        "pitch": 52,
                        "bearing_start": -15,
                        "bearing_end": 18,
                        "camera_motion": "fly_in",
                    },
                    counter={
                        "enabled": True,
                        "start_value": 0,
                        "end_value": 31,
                        "prefix": "",
                        "suffix": "万人",
                        "decimals": 0,
                    },
                ),
            },
            {
                "scene_id": "s02",
                "chapter_no": 1,
                "chapter_title": "① 港も広い平野もない盆地",
                "show_chapter_card": True,
                "chapter_subtitle": "標高と歴史記録でたどる",
                "narration": "1898年、陸軍の師団が置かれ、鉄道が延びました。",
                "subtitle_lines": ["1898年、陸軍の師団が置かれ、鉄道が延びました。"],
                "highlight_tokens": ["1898年", "鉄道"],
                "visual_type": "document_archive",
                "visual_spec": _make_visual_spec(
                    headline="鉄道と屯田兵・師団の集積",
                    callout_value="1898年",
                    callout_label="第七師団の設置決定",
                    map_style="pale",
                    image_query="Asahikawa Station Hokkaido",
                    image_caption="旭川駅周辺",
                    document_meta={
                        "title": "旭川市史",
                        "publisher": "旭川市",
                        "year": "1959",
                        "document_type": "official_record",
                    },
                    source_citation="出典: アジア歴史資料センター",
                    map_credit="写真: Wikimedia Commons",
                    markers=[{"name": "旭川駅", "lat": 43.7627, "lon": 142.3587, "kind": "station"}],
                    routes=[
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
                ),
            },
            {
                "scene_id": "s03",
                "chapter_no": 1,
                "chapter_title": "① 港も広い平野もない盆地",
                "show_chapter_card": False,
                "chapter_subtitle": "",
                "narration": "盆地の高低差を断面図で確認しましょう。",
                "subtitle_lines": ["盆地の高低差を断面図で確認しましょう。"],
                "highlight_tokens": ["断面図"],
                "visual_type": "terrain_profile",
                "visual_spec": _make_visual_spec(
                    headline="上川盆地の地形断面",
                    map_style="hillshade",
                    routes=[
                        {
                            "label": "断面測線",
                            "kind": "border",
                            "mode_label": "断面",
                            "waypoints": [
                                {"lat": 43.72, "lon": 142.25},
                                {"lat": 43.82, "lon": 142.48},
                            ],
                        }
                    ],
                ),
            },
            {
                "scene_id": "s04",
                "chapter_no": 99,
                "chapter_title": "まとめ",
                "show_chapter_card": False,
                "chapter_subtitle": "",
                "narration": "それが、この土地の理由です。",
                "subtitle_lines": ["それが、この土地の理由です。"],
                "highlight_tokens": ["この土地の理由"],
                "visual_type": "map_historical_compare",
                "visual_spec": _make_visual_spec(
                    headline="新旧の街並み比較",
                    map_style="historical_aerial",
                    map_view={
                        "lat": 43.7706,
                        "lon": 142.365,
                        "zoom": 13,
                        "pitch": 0,
                        "bearing_start": 0,
                        "bearing_end": 0,
                        "camera_motion": "static",
                    },
                ),
            },
        ],
    }


def test_script_schema_and_quality_gates(tmp_path: Path) -> None:
    cfg = load_config()
    sample = _sample_script_dict()
    assert validate_json(sample, cfg.resolve_path(cfg.schemas["script"])) == []

    # Quality gate rejects short/low-diversity script for 10-minute target
    errors = validate_script_quality(sample, cfg, target_minutes=10.0)
    assert any("Scene count" in e for e in errors)
    assert any("narration length" in e for e in errors)


def test_tone_stub_tts_and_sticky_fallback(tmp_path: Path) -> None:
    cfg = load_config()
    run_paths = create_run(tmp_path, "test-voice", date_str="20261127")
    script = _sample_script_dict()
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")

    # Test tone_stub directly
    timings = run_voice_stage(cfg, run_paths, tts_backend_override="tone_stub")
    assert timings["total_frames"] > 0
    assert len(timings["scenes"]) == 4
    for sc in timings["scenes"]:
        audio_path = run_paths.root / sc["audio_file"]
        assert audio_path.exists()
        assert measure_audio_duration(audio_path) > 0
        assert sc["subtitle_chunks"]
    assert validate_json(timings, cfg.resolve_path(cfg.schemas["timings"])) == []

    # Test sticky fallback from gemini_tts (missing key -> TTSAuthError) to tone_stub
    cfg_fb = load_config()
    cfg_fb.raw["tts"]["fallback_backends"] = ["tone_stub"]
    cfg_fb.raw["tts"]["fallback_backend"] = "tone_stub"
    with patch.dict("os.environ", {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""}, clear=False):
        timings_fb = run_voice_stage(cfg_fb, run_paths, tts_backend_override="gemini_tts", allow_fallback=True)
    assert timings_fb["audio_backend"] == "gemini_tts->tone_stub"
    voice_log = json.loads((run_paths.logs_dir / "voice_log.json").read_text(encoding="utf-8"))
    warnings = [item for item in voice_log if "warning" in item]
    assert len(warnings) == 1  # sticky after first failure


def test_gemini_tts_backend_cache_and_quota_rotation(tmp_path: Path) -> None:
    pcm = b"\x00\x00" * 1200  # 0.05s silent 16-bit mono PCM
    b64_pcm = base64.b64encode(pcm).decode("ascii")
    calls = {"models": []}

    class DummyResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self):
            return self._payload

    def fake_post(url, **kwargs):
        model = url.split("/")[-1].split(":")[0]
        calls["models"].append(model)
        if model == "gemini-2.5-flash-preview-tts":
            return DummyResp(429, {"error": "RESOURCE_EXHAUSTED"})
        return DummyResp(
            200,
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"inlineData": {"mimeType": "audio/L16;rate=24000", "data": b64_pcm}}
                            ]
                        }
                    }
                ]
            },
        )

    backend = GeminiTtsBackend(
        models=["gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts"],
        voice="Charon",
        min_request_interval_sec=0.0,
        max_rpd_per_model=2,
        cache_dir=tmp_path / "cache",
    )

    with patch.dict("os.environ", {"GEMINI_API_KEY": "fake-key"}, clear=False):
        with patch("tts.backends.gemini_tts_backend.requests.post", side_effect=fake_post):
            res1 = backend.synthesize("旭川の地形を検証します。", tmp_path / "out" / "s01")
            assert res1.audio_path.exists()
            assert res1.extra["model"] == "gemini-2.5-pro-preview-tts"
            assert calls["models"] == ["gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts"]

            # Second identical text hits disk cache without HTTP call
            res2 = backend.synthesize("旭川の地形を検証します。", tmp_path / "out" / "s01_copy")
            assert res2.extra["cache_hit"] is True
            assert len(calls["models"]) == 2

            # Exceeding RPD raises TTSQuotaExceededError
            backend.synthesize("二番目の文。", tmp_path / "out" / "s02")
            with pytest.raises(TTSQuotaExceededError):
                backend.synthesize("三番目の文。", tmp_path / "out" / "s03")


def test_edge_sentence_splitting_and_aivisspeech_mock(tmp_path: Path) -> None:
    sents = split_japanese_sentences("これは地形の話です。なぜここに街があるのでしょうか？それが、この土地の理由です。")
    assert len(sents) == 3
    edge = EdgeTtsBackend()
    rate_q, _, pause_q = edge._classify_sentence_prosody(sents[1], is_last=False)
    rate_c, _, pause_c = edge._classify_sentence_prosody(sents[2], is_last=True)
    assert rate_q == edge.question_rate
    assert pause_q == edge.question_pause_ms
    assert rate_c == edge.concluding_rate
    assert pause_c == edge.question_pause_ms

    class DummyAivisResp:
        def __init__(self, json_data=None, content=b""):
            self._json = json_data
            self.content = content

        def raise_for_status(self):
            return None

        def json(self):
            return self._json

    def fake_aivis_post(url, **kwargs):
        if "audio_query" in url:
            return DummyAivisResp(json_data={"speedScale": 1.0, "tempoDynamicsScale": 1.0})
        return DummyAivisResp(content=b"RIFFMOCKWAVDATA")

    aivis = AivisSpeechBackend()
    with patch("tts.backends.aivisspeech_backend.requests.post", side_effect=fake_aivis_post):
        res = aivis.synthesize("テスト音声", tmp_path / "aivis_test")
    assert res.backend_name == "aivisspeech"
    assert res.audio_path.exists()


def test_tts_factory_supports_all_backends() -> None:
    cfg = load_config()
    assert cfg.tts["backend"] == "aivisspeech"
    assert cfg.tts["aivisspeech"]["speaker_id"] == 1310138977
    assert cfg.tts["aivisspeech"]["model_uuid"] == "47e53151-a378-46f3-abee-ce13aa07feb1"
    assert cfg.tts["aivisspeech"]["license"] == "ACML 1.0"
    assert list_available_backends()[0] == "aivisspeech"
    for name in list_available_backends():
        backend = create_tts_backend(cfg.tts, backend_override=name)
        assert backend.name == name


def test_aivisspeech_segmented_concat_cache_auto_install_and_sticky_fallback(tmp_path: Path) -> None:
    import io
    import wave

    wav_buf = io.BytesIO()
    with wave.open(wav_buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\x01\x00" * 2400)  # 0.1s PCM
    sample_wav = wav_buf.getvalue()

    state = {"installed": False, "query_kanas": [], "synth_calls": 0}

    class DummyResp:
        def __init__(self, status_code: int = 200, json_data=None, content: bytes = b""):
            self.status_code = status_code
            self._json = json_data
            self.content = content

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self):
            return self._json

    def fake_get(url, **kwargs):
        if url.endswith("/speakers"):
            if not state["installed"]:
                return DummyResp(json_data=[{"name": "まお", "styles": [{"name": "ノーマル", "id": 888753760}]}])
            return DummyResp(
                json_data=[
                    {
                        "name": "阿井田 茂",
                        "styles": [
                            {"name": "ノーマル", "id": 1310138976},
                            {"name": "Calm", "id": 1310138977},
                        ],
                    }
                ]
            )
        return DummyResp(json_data={})

    def fake_post(url, **kwargs):
        if url.endswith("/aivm_models/install"):
            assert "47e53151-a378-46f3-abee-ce13aa07feb1" in kwargs["data"]["url"]
            state["installed"] = True
            return DummyResp(status_code=204)
        if url.endswith("/load"):
            return DummyResp(status_code=204)
        if "audio_query" in url:
            return DummyResp(
                json_data={
                    "speedScale": 1.0,
                    "pitchScale": 0.0,
                    "intonationScale": 1.0,
                    "tempoDynamicsScale": 1.0,
                    "volumeScale": 1.0,
                    "prePhonemeLength": 0.1,
                    "postPhonemeLength": 0.1,
                    "kana": "テスト",
                }
            )
        if "synthesis" in url:
            state["synth_calls"] += 1
            state["query_kanas"].append(kwargs["json"]["kana"])
            return DummyResp(content=sample_wav)
        raise AssertionError(f"Unexpected POST url: {url}")

    aivis = AivisSpeechBackend(
        auto_start=False,
        auto_install_model=True,
        cache_dir=tmp_path / "tts_cache",
        enable_cache=True,
        sentence_pause_ms=200,
        question_pause_ms=400,
    )
    text = "なぜこの盆地に街ができたのでしょうか？それが、この土地の理由です。"
    with (
        patch("tts.backends.aivisspeech_backend.requests.get", side_effect=fake_get),
        patch("tts.backends.aivisspeech_backend.requests.post", side_effect=fake_post),
    ):
        res1 = aivis.synthesize(text, tmp_path / "out" / "s01")
        assert res1.audio_path.exists()
        assert res1.voice_id == "aivis:阿井田 茂(Calm):1310138977"
        assert state["installed"] is True
        assert state["synth_calls"] == 2
        assert state["query_kanas"] == [
            "なぜこの盆地に街ができたのでしょうか？",
            "それが、この土地の理由です。",
        ]
        assert res1.extra["segmented"] is True
        assert len(res1.extra["segment_timings"]) == 2
        assert res1.extra["segment_timings"][0]["pause_ms"] == 400
        # 0.1s + 0.4s pause + 0.1s = 0.6s
        assert abs(measure_audio_duration(res1.audio_path) - 0.6) < 0.02

        # Second identical call hits disk cache with zero additional HTTP calls
        res2 = aivis.synthesize(text, tmp_path / "out" / "s01_cached")
        assert res2.extra["cache_hit"] is True
        assert state["synth_calls"] == 2
        assert len(res2.extra["segment_timings"]) == 2

    # Sticky fallback when AivisSpeech Engine is unavailable (no executable & unreachable)
    cfg = load_config()
    cfg.raw["tts"]["fallback_backends"] = ["tone_stub"]
    cfg.raw["tts"]["fallback_backend"] = "tone_stub"
    cfg.raw["tts"]["aivisspeech"]["auto_start"] = False
    cfg.raw["tts"]["aivisspeech"]["enable_cache"] = False
    run_paths = create_run(tmp_path / "runs", "test-aivis-fallback", date_str="20261127")
    run_paths.script_file.write_text(json.dumps(_sample_script_dict(), ensure_ascii=False), encoding="utf-8")

    import requests as req_mod

    with (
        patch("src.stages.voice_stage.resolve_aivisspeech_executable", return_value=None),
        patch(
            "tts.backends.aivisspeech_backend.requests.get",
            side_effect=req_mod.ConnectionError("Connection refused"),
        ),
    ):
        timings_fb = run_voice_stage(cfg, run_paths, tts_backend_override="aivisspeech", allow_fallback=True)
    assert timings_fb["audio_backend"] == "aivisspeech->tone_stub"
    voice_log = json.loads((run_paths.logs_dir / "voice_log.json").read_text(encoding="utf-8"))
    warnings = [item for item in voice_log if "warning" in item]
    assert len(warnings) == 1  # sticky promotion after scene 1 failure


def test_dem_decoding_profile_and_kml_export(tmp_path: Path) -> None:
    assert decode_gsi_dem_rgb(128, 0, 0) is None
    assert decode_gsi_dem_rgb(0, 39, 16) == 100.0  # 10000 * 0.01m
    assert decode_gsi_dem_rgb(255, 255, 156) == -1.0  # -100 * 0.01m

    cfg = load_config()
    profile = extract_elevation_profile(
        start_lat=43.72,
        start_lon=142.25,
        end_lat=43.82,
        end_lon=142.48,
        zoom=10,
        gsi_config=cfg.assets["gsi"],
        tile_cache_dir=None,
        enable_network_fetch=False,
        samples=16,
    )
    assert len(profile["points"]) == 16
    assert profile["total_dist_km"] > 10.0

    kml_path = generate_google_earth_kml(
        scene_id="s01",
        title="旭川盆地",
        target_lat=43.7706,
        target_lon=142.365,
        zoom=10,
        pitch=52,
        bearing_start=-15,
        bearing_end=18,
        camera_motion="fly_in",
        markers=[{"name": "旭川", "lat": 43.7706, "lon": 142.365}],
        output_path=tmp_path / "s01.kml",
    )
    kml_text = kml_path.read_text(encoding="utf-8")
    assert "<gx:Tour>" in kml_text
    assert "<Placemark>" in kml_text


def test_assets_stage_offline_sources_description_and_mocked_fetchers(tmp_path: Path) -> None:
    cfg = load_config()
    run_paths = create_run(tmp_path, "test-assets", date_str="20261127")
    script = _sample_script_dict()
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    plan = {
        "theme": {
            "title": script["video_title"],
            "theme_slug": "asahikawa-test",
            "region": "北海道",
            "target_place": "北海道旭川市",
            "core_question": "なぜ盆地に31万人？",
            "hook_paradox": "周囲に何もない盆地に31万人が暮らしています。",
            "yardstick_rule": "現市域の国勢調査人口",
        },
        "epistemic_caveats": ["一部動機は一次史料に直接記載がありません。"],
        "primary_sources": [
            {
                "title": "旭川市史",
                "publisher_or_institution": "旭川市",
                "year": "1959",
                "category": "local_history",
                "url": "https://www.city.asahikawa.hokkaido.jp/",
                "notes": "公式自治体史",
            }
        ],
    }
    run_paths.plan_file.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")

    credits = run_assets_stage(cfg, run_paths, enable_network_override=False)
    assert run_paths.map_data_file.exists()
    assert (run_paths.assets_dir / "fetch_assets.py").exists()
    assert (run_paths.earth_dir / "s01.kml").exists()
    assert run_paths.sources_file.exists()
    assert run_paths.description_file.exists()
    assert len(credits["images"]) == 1
    assert credits["images"][0]["status"] == "fallback_generated"
    assert validate_json(credits, cfg.resolve_path(cfg.schemas["credits"])) == []

    sources_data = json.loads(run_paths.sources_file.read_text(encoding="utf-8"))
    assert validate_json(sources_data, cfg.resolve_path(cfg.schemas["sources"])) == []
    desc = run_paths.description_file.read_text(encoding="utf-8")
    assert "■ チャプター（目次）" in desc
    assert "旭川市史" in desc

    # Mocked Wikimedia response with real PNG bytes
    from io import BytesIO
    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (64, 64), (10, 20, 30)).save(buf, format="PNG")
    valid_png = buf.getvalue()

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
                                "DateTimeOriginal": {"value": "2020-05-01"},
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

    def fake_wiki_get(url, **kwargs):
        if "api.php" in url:
            return DummyResp(json_data=api_payload)
        return DummyResp(content=valid_png)

    with patch("src.assets.image_fetcher.requests.get", side_effect=fake_wiki_get):
        rec = fetch_scene_image(
            scene_id="s02",
            query="Asahikawa Station",
            caption="旭川駅",
            images_dir=run_paths.images_dir,
            assets_config=cfg.assets,
        )
    assert rec["status"] == "downloaded"
    assert rec["author"] == "Test Author"
    assert rec["year"] == "2020"
    assert rec["license"] == "CC BY-SA 4.0"

    # Mocked NDL OpenSearch + IIIF manifest
    xml_feed = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss><channel><item>
      <title>Asahikawa Old Map</title>
      <link>https://dl.ndl.go.jp/pid/1234567</link>
      <author>Hokkaido Cho</author>
      <pubDate>1910</pubDate>
    </item></channel></rss>"""
    iiif_manifest = {
        "label": "Asahikawa Old Map",
        "license": "http://dl.ndl.go.jp/ja/iiif_license.html",
        "sequences": [
            {
                "canvases": [
                    {"images": [{"resource": {"service": {"@id": "https://www.dl.ndl.go.jp/api/iiif/1234567/R0000001"}}}]},
                    {"images": [{"resource": {"service": {"@id": "https://www.dl.ndl.go.jp/api/iiif/1234567/R0000002"}}}]},
                    {"images": [{"resource": {"service": {"@id": "https://www.dl.ndl.go.jp/api/iiif/1234567/R0000003"}}}]},
                ]
            }
        ],
    }

    def fake_ndl_get(url, **kwargs):
        if "opensearch" in url:
            return DummyResp(content=xml_feed)
        return DummyResp(json_data=iiif_manifest)

    with patch("src.assets.ndl_fetcher.requests.get", side_effect=fake_ndl_get):
        ndl_hit = search_ndl_digital("旭川")
    assert ndl_hit is not None
    assert ndl_hit["source_platform"] == "国立国会図書館デジタルコレクション"
    assert "R0000002" in ndl_hit["download_url"]


def test_literature_quote_schema_quality_sources_and_description() -> None:
    cfg = load_config()
    script = _sample_script_dict()
    lit_scene = {
        "scene_id": "s05",
        "chapter_no": 2,
        "chapter_title": "② 開拓と記録",
        "show_chapter_card": False,
        "chapter_subtitle": "",
        "narration": "市の公式記録には、庇付き防波堤の前例がなかったと記されています。",
        "subtitle_lines": ["公式記録には前例がなかったと記されています。"],
        "highlight_tokens": ["前例"],
        "visual_type": "literature_quote",
        "visual_spec": _make_visual_spec(
            headline="前例なき防波堤の記録",
            map_style="std",
            literature_card={
                "source_title": "選奨土木遺産 稚内港北防波堤ドームの解説シート",
                "author_or_institution": "土木学会",
                "publication_year": "2001",
                "accessed_year": "2026",
                "source_category": "primary_document",
                "excerpt_quote": "土谷は途方に暮れてしまった。なにしろ庇（ひさし）の付いた防波堤など、日本の誰も造った経験がなく、相談する相手もいない。",
                "key_points": ["国内初設計", "参照前例なし"],
                "highlight_phrases": ["日本の誰も造った経験がなく"],
                "commentary_focus": "技術的孤立と独自設計の背景",
                "citation_text": "資料:「選奨土木遺産 稚内港北防波堤ドームの解説シート」土木学会(閲覧 2026)",
                "source_url": "https://www.jsce.or.jp/",
                "page_or_section": "解説シート本文",
                "display_style": "highlight_strip",
            },
        ),
    }
    script["scenes"].append(lit_scene)
    assert validate_json(script, cfg.resolve_path(cfg.schemas["script"])) == []

    # Missing literature_card triggers validation error
    broken = json.loads(json.dumps(script))
    del broken["scenes"][-1]["visual_spec"]["literature_card"]
    errors = validate_script_quality(broken, cfg, target_minutes=2.0)
    assert any("literature_card" in e for e in errors)

    # Source registry & description integration
    sources_data = build_sources_registry(
        plan_data=None,
        script_data=script,
        image_records=[],
        geo_sources=[],
    )
    assert validate_json(sources_data, cfg.resolve_path(cfg.schemas["sources"])) == []
    matched = [s for s in sources_data["sources"] if "北防波堤ドーム" in s["title"]]
    assert len(matched) == 1
    assert matched[0]["citation_text"].startswith("資料:")

    desc = build_youtube_description(
        plan_data=None,
        script_data=script,
        timings_data=None,
        sources_data=sources_data,
    )
    assert "選奨土木遺産 稚内港北防波堤ドームの解説シート" in desc


def test_enhanced_chart_types_schema_validation() -> None:
    cfg = load_config()
    script = _sample_script_dict()
    script["scenes"] = [
        {
            "scene_id": "c_bar",
            "chapter_no": 1,
            "chapter_title": "統計",
            "show_chapter_card": False,
            "chapter_subtitle": "",
            "narration": "人口推移です。",
            "subtitle_lines": ["人口推移です。"],
            "highlight_tokens": ["31万人"],
            "visual_type": "mesh_chart",
            "visual_spec": _make_visual_spec(
                chart_data={
                    "chart_type": "bar",
                    "title": "郡山市の人口",
                    "subtitle": "市制施行から現在",
                    "unit": "人",
                    "x_axis_label": "調査年",
                    "y_axis_label": "人口",
                    "footnote": "棒は0人から・棒の間の年は等しくない",
                    "annotations": [{"label": "1965年", "text": "大合併", "color": "cyan"}],
                    "items": [
                        {"label": "1924年", "value": 39003, "highlight": False, "note": "市になる"},
                        {"label": "1965年", "value": 223183, "highlight": False, "note": "大合併"},
                        {"label": "1984年", "value": 300000, "highlight": False, "note": "超えた年", "dashed": True},
                        {"label": "2025年", "value": 312873, "highlight": True, "note": "確定値"},
                    ],
                }
            ),
        },
        {
            "scene_id": "c_line",
            "chapter_no": 2,
            "chapter_title": "転換",
            "show_chapter_card": False,
            "chapter_subtitle": "",
            "narration": "漁業規制の影響です。",
            "subtitle_lines": ["漁業規制の影響です。"],
            "highlight_tokens": ["200海里"],
            "visual_type": "mesh_chart",
            "visual_spec": _make_visual_spec(
                chart_data={
                    "chart_type": "line",
                    "title": "人の数（国勢調査）",
                    "unit": "人",
                    "x_axis_label": "年",
                    "y_axis_label": "人",
                    "annotations": [
                        {"label": "1975", "text": "200海里", "color": "yellow"},
                        {"label": "1990", "text": "鮭・鱒 禁止", "color": "yellow"},
                    ],
                    "items": [
                        {"label": "1947", "value": 26047, "highlight": False},
                        {"label": "1975", "value": 45817, "highlight": True},
                        {"label": "1990", "value": 36912, "highlight": False},
                    ],
                }
            ),
        },
        {
            "scene_id": "c_hbar",
            "chapter_no": 3,
            "chapter_title": "比較",
            "show_chapter_card": False,
            "chapter_subtitle": "",
            "narration": "都市比較です。",
            "subtitle_lines": ["都市比較です。"],
            "highlight_tokens": ["旭川"],
            "visual_type": "mesh_chart",
            "visual_spec": _make_visual_spec(
                chart_data={
                    "chart_type": "horizontal_bar",
                    "title": "北海道主要都市人口",
                    "unit": "万人",
                    "items": [
                        {"label": "旭川", "value": 31, "highlight": True},
                        {"label": "函館", "value": 24, "highlight": False},
                    ],
                }
            ),
        },
        {
            "scene_id": "c_mapbar",
            "chapter_no": 4,
            "chapter_title": "地理比較",
            "show_chapter_card": False,
            "chapter_subtitle": "",
            "narration": "根室の人口増加です。",
            "subtitle_lines": ["根室の人口増加です。"],
            "highlight_tokens": ["根室町"],
            "visual_type": "mesh_chart",
            "visual_spec": _make_visual_spec(
                highlight_region_name="根室",
                chart_data={
                    "chart_type": "map_bar",
                    "title": "根室町の人口",
                    "unit": "人",
                    "items": [
                        {"label": "1920年 根室町", "value": 15098, "highlight": True},
                        {"label": "1940年 根室町", "value": 22010, "highlight": True},
                    ],
                },
            ),
        },
    ]
    assert validate_json(script, cfg.resolve_path(cfg.schemas["script"])) == []


def test_remote_render_packaging_and_workflow_yaml(tmp_path: Path) -> None:
    import yaml
    from src.remote_render import collect_remote_render_files

    run_paths = create_run(tmp_path, "remote-test", date_str="20261127")
    run_paths.plan_file.write_text("{}", encoding="utf-8")
    run_paths.script_file.write_text("{}", encoding="utf-8")
    run_paths.timings_file.write_text("{}", encoding="utf-8")
    (run_paths.audio_dir / "s01.mp3").write_bytes(b"ID3MOCK")
    run_paths.map_data_file.write_text("{}", encoding="utf-8")
    (run_paths.maps_dir / "gsi_relief.png").write_bytes(b"PNGMOCK")
    (run_paths.assets_dir / "fetch_assets.py").write_text("# local only", encoding="utf-8")
    run_paths.video_file.write_bytes(b"MP4MOCK")
    (run_paths.logs_dir / "render.log").write_text("log", encoding="utf-8")

    light = collect_remote_render_files(run_paths, tmp_path, include_assets=False)
    assert any(f.endswith("02_script.json") for f in light["files"])
    assert any(f.endswith("05_timings.json") for f in light["files"])
    assert any(f.endswith("s01.mp3") for f in light["files"])
    assert not any("04_assets" in f or "out/" in f or "logs/" in f or f.endswith(".mp4") for f in light["files"])

    full = collect_remote_render_files(run_paths, tmp_path, include_assets=True)
    assert any(f.endswith("map_data.json") for f in full["files"])
    assert any(f.endswith("gsi_relief.png") for f in full["files"])
    assert not any(
        f.endswith("fetch_assets.py") or "out/" in f or "logs/" in f or f.endswith("video.mp4")
        for f in full["files"]
    )

    cfg = load_config()
    wf_path = cfg.repo_root / ".github" / "workflows" / "render.yml"
    assert wf_path.exists()
    wf_data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    on_block = wf_data.get("on") or wf_data.get(True)
    assert "workflow_dispatch" in on_block
    assert "push" in on_block
    assert "render/**" in on_block["push"]["branches"]
    wf_text = wf_path.read_text(encoding="utf-8")
    assert "fonts-noto-cjk" in wf_text
    assert "actions/upload-artifact@v4" in wf_text


def test_render_stage_cli_overrides(tmp_path: Path) -> None:
    from src.stages.render_stage import run_render_stage

    cfg = load_config()
    run_paths = create_run(tmp_path, "render-override", date_str="20261127")
    script = _sample_script_dict()
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    timings = {
        "fps": 30,
        "width": 1920,
        "height": 1080,
        "audio_backend": "tone_stub",
        "total_duration_sec": 4.0,
        "total_frames": 120,
        "scenes": [
            {
                "scene_id": "s01",
                "chapter_no": 0,
                "show_chapter_card": False,
                "chapter_card_frames": 0,
                "audio_file": "",
                "audio_duration_sec": 3.5,
                "scene_duration_sec": 4.0,
                "start_frame": 0,
                "duration_frames": 120,
                "subtitle_chunks": [],
            }
        ],
    }
    run_paths.timings_file.write_text(json.dumps(timings, ensure_ascii=False), encoding="utf-8")
    run_paths.map_data_file.write_text(
        json.dumps(
            {
                "width": 1920,
                "height": 1080,
                "map_center": {"lat": 43.77, "lon": 142.36, "zoom": 8},
                "gsi_backdrop": "",
                "islands": [],
                "view_islands": {},
                "scenes": {},
            }
        ),
        encoding="utf-8",
    )

    captured_cmd: dict[str, list[str]] = {}

    def fake_subprocess_run(cmd, **kwargs):
        captured_cmd["cmd"] = list(cmd)
        run_paths.video_file.parent.mkdir(parents=True, exist_ok=True)
        run_paths.video_file.write_bytes(b"MOCKMP4")
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    with patch("src.stages.render_stage.stage_assets_for_remotion", return_value=tmp_path / "staged"):
        with patch("src.stages.render_stage.subprocess.run", side_effect=fake_subprocess_run):
            out_video = run_render_stage(
                cfg,
                run_paths,
                crf_override=22,
                concurrency_override=2,
                use_managed_browser=True,
            )

    assert out_video.exists()
    cmd = captured_cmd["cmd"]
    assert "--crf=22" in cmd
    assert "--concurrency=2" in cmd
    assert not any(arg.startswith("--browser-executable=") for arg in cmd)


def test_single_command_remote_render_flow_and_cli_dispatch(tmp_path: Path) -> None:
    import pipeline as cli_pipeline
    from src.remote_render import run_remote_render

    run_paths = create_run(tmp_path, "single-remote", date_str="20261127")
    run_paths.plan_file.write_text("{}", encoding="utf-8")
    run_paths.script_file.write_text("{}", encoding="utf-8")
    run_paths.timings_file.write_text("{}", encoding="utf-8")
    (run_paths.audio_dir / "s01.mp3").write_bytes(b"ID3MOCK")

    git_calls: list[list[str]] = []

    def fake_git(
        repo_root: Path,
        args: list[str],
        check: bool = True,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        git_calls.append(args)
        if args == ["rev-parse", "--verify", "HEAD"]:
            return subprocess.CompletedProcess(args, 0, stdout="deadbeef1234\n", stderr="")
        if args == ["remote", "get-url", "origin"]:
            return subprocess.CompletedProcess(args, 0, stdout="https://github.com/example/repo.git\n", stderr="")
        if args == ["status", "--porcelain"]:
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        if args == ["rev-parse", "--abbrev-ref", "HEAD"]:
            return subprocess.CompletedProcess(args, 0, stdout="main\n", stderr="")
        if args[:2] == ["show-ref", "--verify"]:
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="")
        if args == ["write-tree"]:
            return subprocess.CompletedProcess(args, 0, stdout="tree999\n", stderr="")
        if args[:1] == ["commit-tree"]:
            return subprocess.CompletedProcess(args, 0, stdout="abc123def\n", stderr="")
        if args == ["rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(args, 0, stdout="abc123def\n", stderr="")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    poll_count = {"n": 0}

    def fake_subprocess_run(cmd, **kwargs):
        if cmd[1:3] == ["run", "list"]:
            poll_count["n"] += 1
            status = "in_progress" if poll_count["n"] == 1 else "completed"
            conclusion = "" if status == "in_progress" else "success"
            payload = [
                {
                    "databaseId": 998877,
                    "headBranch": f"render/{run_paths.run_id}",
                    "headSha": "abc123def",
                    "status": status,
                    "conclusion": conclusion,
                    "url": "https://github.com/example/repo/actions/runs/998877",
                    "createdAt": "2026-11-27T05:00:00Z",
                }
            ]
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
        if cmd[1:3] == ["run", "download"]:
            run_paths.out_dir.mkdir(parents=True, exist_ok=True)
            run_paths.video_file.write_bytes(b"MP4REMOTE")
            run_paths.description_file.write_text("desc", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected subprocess cmd: {cmd}")

    with (
        patch("src.remote_render.shutil.which", return_value="gh"),
        patch("src.remote_render._run_git", side_effect=fake_git),
        patch("src.remote_render.subprocess.run", side_effect=fake_subprocess_run),
        patch("src.remote_render.time.sleep"),
    ):
        result = run_remote_render(
            run_paths,
            tmp_path,
            poll_interval_sec=0.01,
            cleanup_branch=True,
        )

    assert result["downloaded"] is True
    assert result["workflow_run_id"] == "998877"
    assert result["video_exists"] is True
    assert ["push", "-u", "origin", f"render/{run_paths.run_id}"] in git_calls
    assert ["push", "origin", "--delete", f"render/{run_paths.run_id}"] in git_calls
    assert ["branch", "-D", f"render/{run_paths.run_id}"] in git_calls
    assert not any(call[:1] == ["checkout"] for call in git_calls)

    with (
        patch("pipeline.open_run", return_value=run_paths),
        patch("pipeline.run_remote_render", return_value={"downloaded": True}) as mock_remote,
        patch("pipeline.run_render_stage") as mock_local,
    ):
        rc = cli_pipeline.main(["render", "--run-id", run_paths.run_id, "--remote-render"])

    assert rc == 0
    mock_remote.assert_called_once()
    mock_local.assert_not_called()


def test_remote_render_isolated_index_dirty_tree_and_artifact_normalization(tmp_path: Path) -> None:
    import pipeline as cli_pipeline
    from src import remote_render as rr
    from src.remote_render import (
        cleanup_remote_render_branch,
        fetch_remote_render,
        preflight_remote_render,
        prepare_remote_render,
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=str(repo), check=True, capture_output=True)

    (repo / "README.md").write_text("initial\n", encoding="utf-8")
    (repo / ".gitignore").write_text("runs/*/\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md", ".gitignore"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)

    run_paths = create_run(repo / "runs", "dirty-tree-test", date_str="20261127")
    run_paths.plan_file.write_text("{}", encoding="utf-8")
    run_paths.script_file.write_text('{"scenes": []}', encoding="utf-8")
    run_paths.timings_file.write_text('{"total_frames": 30}', encoding="utf-8")
    (run_paths.audio_dir / "s01.mp3").write_bytes(b"ID3MOCK")

    # Missing origin fails fast in preflight and CLI all --remote-render before plan stage
    with pytest.raises(RuntimeError, match="origin"):
        preflight_remote_render(repo, require_remote=True, require_gh=False)

    fake_cfg = load_config()
    fake_cfg = type(fake_cfg)(raw=fake_cfg.raw, repo_root=repo)
    with (
        patch("pipeline.load_config", return_value=fake_cfg),
        patch("src.remote_render.shutil.which", return_value="gh"),
        patch("pipeline.run_plan_stage") as mock_plan,
    ):
        with pytest.raises(RuntimeError, match="origin"):
            cli_pipeline.main(["all", "--remote-render"])
    mock_plan.assert_not_called()

    # Configure origin and make working tree dirty (modified tracked + untracked file)
    subprocess.run(
        ["git", "remote", "add", "origin", "https://github.com/example/map-video-studio.git"],
        cwd=str(repo),
        check=True,
        capture_output=True,
    )
    (repo / "README.md").write_text("uncommitted local edit\n", encoding="utf-8")
    (repo / "scratch_note.txt").write_text("untracked\n", encoding="utf-8")

    real_run_git = rr._run_git
    push_calls: list[list[str]] = []

    def git_with_mocked_push(
        repo_root: Path,
        args: list[str],
        check: bool = True,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        if args and args[0] == "push":
            push_calls.append(args)
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        return real_run_git(repo_root, args, check=check, env=env)

    with patch("src.remote_render._run_git", side_effect=git_with_mocked_push):
        prep1 = prepare_remote_render(run_paths, repo, push=True, trigger=False, dry_run=False)
        assert prep1["commit_created"] is True
        assert prep1["pushed"] is True
        assert any("uncommitted changes" in w for w in prep1["warnings"])
        assert ["push", "-u", "origin", prep1["branch"]] in push_calls

        # Main branch and dirty working tree files must remain completely untouched
        current_branch = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert current_branch == "main"
        assert (repo / "README.md").read_text(encoding="utf-8") == "uncommitted local edit\n"
        assert (repo / "scratch_note.txt").exists()

        # Verify staged run inputs exist on render/<run_id>, while uncommitted README edit does not
        ls_tree = subprocess.run(
            ["git", "ls-tree", "-r", "--name-only", f"refs/heads/{prep1['branch']}"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        assert f"runs/{run_paths.run_id}/02_script.json" in ls_tree
        assert f"runs/{run_paths.run_id}/03_audio/s01.mp3" in ls_tree

        readme_on_branch = subprocess.run(
            ["git", "show", f"refs/heads/{prep1['branch']}:README.md"],
            cwd=str(repo),
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        assert readme_on_branch == "initial\n"

        # Re-running with unchanged inputs detects no tree diff
        prep2 = prepare_remote_render(run_paths, repo, push=True, trigger=False, dry_run=False)
        assert prep2["commit_created"] is False

        cleanup_remote_render_branch(repo, prep1["branch"], restore_branch=prep1["original_branch"])
        assert ["push", "origin", "--delete", prep1["branch"]] in push_calls

    local_branches = subprocess.run(
        ["git", "branch", "--list"],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert prep1["branch"] not in local_branches

    # Verify artifact flattening for actions/upload-artifact@v4 multi-path layout
    def fake_nested_download(cmd, **kwargs):
        dest_dir = Path(cmd[cmd.index("-D") + 1])
        (dest_dir / "out").mkdir(parents=True, exist_ok=True)
        (dest_dir / "04_assets").mkdir(parents=True, exist_ok=True)
        (dest_dir / "out" / "video.mp4").write_bytes(b"NESTEDMP4")
        (dest_dir / "out" / "description.txt").write_text("nested desc", encoding="utf-8")
        (dest_dir / "04_assets" / "sources.json").write_text('{"sources":[]}', encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    with (
        patch("src.remote_render.shutil.which", return_value="gh"),
        patch("src.remote_render.subprocess.run", side_effect=fake_nested_download),
    ):
        dl = fetch_remote_render(run_paths, repo, workflow_run_id="555111")

    assert dl["video_exists"] is True
    assert dl["description_exists"] is True
    assert run_paths.video_file.read_bytes() == b"NESTEDMP4"
    assert run_paths.description_file.read_text(encoding="utf-8") == "nested desc"
    assert run_paths.sources_file.read_text(encoding="utf-8") == '{"sources":[]}'
    assert not (run_paths.out_dir / "out").exists()
    assert not (run_paths.out_dir / "04_assets").exists()


def test_load_local_env_and_gitignore_secret_protection(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        '# comment line\n'
        'GEMINI_API_KEY="from-dotenv-key"\n'
        "export PEXELS_API_KEY='from-dotenv-pexels' # inline comment\n",
        encoding="utf-8",
    )
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "secrets.local.yaml").write_text(
        'UNSPLASH_ACCESS_KEY: "from-yaml-unsplash"\n'
        'GEMINI_API_KEY: "yaml-should-not-override-dotenv"\n',
        encoding="utf-8",
    )

    with patch.dict(
        "os.environ",
        {"GEMINI_API_KEY": "", "PEXELS_API_KEY": "os-already-set"},
        clear=False,
    ):
        import os

        os.environ.pop("UNSPLASH_ACCESS_KEY", None)
        loaded = load_local_env(tmp_path, override=False)
        assert (tmp_path / ".env") in loaded
        assert (tmp_path / "config" / "secrets.local.yaml") in loaded
        # Existing OS env vars (even empty string "") must NOT be overwritten when override=False
        assert os.environ["GEMINI_API_KEY"] == ""
        assert os.environ["PEXELS_API_KEY"] == "os-already-set"
        assert os.environ["UNSPLASH_ACCESS_KEY"] == "from-yaml-unsplash"

        os.environ.pop("GEMINI_API_KEY", None)
        load_local_env(tmp_path, override=False)
        assert os.environ["GEMINI_API_KEY"] == "from-dotenv-key"

    # Verify .gitignore protects real secret files while keeping .env.example trackable
    cfg = load_config(load_env=False)
    for ignored_name in (".env", ".env.local", "config/secrets.local.yaml"):
        proc = subprocess.run(
            ["git", "check-ignore", "-q", ignored_name],
            cwd=str(cfg.repo_root),
            check=False,
        )
        assert proc.returncode == 0, f"{ignored_name} must be ignored by .gitignore"

    example_proc = subprocess.run(
        ["git", "check-ignore", "-q", ".env.example"],
        cwd=str(cfg.repo_root),
        check=False,
    )
    assert example_proc.returncode != 0, ".env.example must NOT be ignored by .gitignore"


def test_audio_fetcher_offline_and_wikimedia_license_filtering(tmp_path: Path) -> None:
    cfg = load_config(load_env=False)
    run_paths = create_run(tmp_path, "test-audio", date_str="20261127")
    script = _sample_script_dict()
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")

    # 1. Offline fallback produces playable BGM + 4 SE WAVs and validates credits/sources/description
    credits = run_assets_stage(cfg, run_paths, enable_network_override=False)
    audio_list = credits.get("audio", [])
    assert len(audio_list) == 5
    roles = {a["role"] for a in audio_list}
    assert roles == {"bgm", "se_chapter", "se_zoom", "se_chart", "se_emphasis"}
    for aud in audio_list:
        assert aud["status"] == "fallback_generated"
        assert aud["duration_sec"] > 0
        audio_file = run_paths.root / aud["local_path"]
        assert audio_file.exists()
        assert measure_audio_duration(audio_file) > 0
    assert validate_json(credits, cfg.resolve_path(cfg.schemas["credits"])) == []
    desc = run_paths.description_file.read_text(encoding="utf-8")
    assert "BGM・効果音" in desc

    # 2. Mocked Wikimedia audio search rejects CC BY-NC and accepts CC BY / CC0
    import io
    import wave

    wav_buf = io.BytesIO()
    with wave.open(wav_buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\x00\x00" * 2400)  # 0.1s WAV
    dummy_wav = wav_buf.getvalue()

    wiki_audio_payload = {
        "query": {
            "pages": {
                "10": {
                    "index": 1,
                    "title": "File:NonCommercial_Track.wav",
                    "imageinfo": [
                        {
                            "mediatype": "AUDIO",
                            "mime": "audio/wav",
                            "duration": 35.0,
                            "url": "https://upload.wikimedia.org/test/nc.wav",
                            "descriptionurl": "https://commons.wikimedia.org/wiki/File:NonCommercial_Track.wav",
                            "extmetadata": {
                                "LicenseShortName": {"value": "CC BY-NC 4.0"},
                                "Artist": {"value": "NC Author"},
                            },
                        }
                    ],
                },
                "11": {
                    "index": 2,
                    "title": "File:Bright_Documentary_Theme.wav",
                    "imageinfo": [
                        {
                            "mediatype": "AUDIO",
                            "mime": "audio/wav",
                            "duration": 42.0,
                            "url": "https://upload.wikimedia.org/test/bright.wav",
                            "descriptionurl": "https://commons.wikimedia.org/wiki/File:Bright_Documentary_Theme.wav",
                            "extmetadata": {
                                "LicenseShortName": {"value": "CC BY 4.0"},
                                "Artist": {"value": "<a href='#'>Sound Maker</a>"},
                            },
                        }
                    ],
                },
            }
        }
    }

    class DummyAudioResp:
        def __init__(self, json_data=None, content=b""):
            self._json = json_data
            self.content = content
            self.status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return self._json

    def fake_audio_get(url, **kwargs):
        if "api.php" in url:
            return DummyAudioResp(json_data=wiki_audio_payload)
        return DummyAudioResp(content=dummy_wav)

    with patch("src.assets.audio_fetcher.requests.get", side_effect=fake_audio_get):
        hit = search_wikimedia_audio(
            query="bright documentary",
            api_url="https://commons.wikimedia.org/w/api.php",
            user_agent="MapVideoStudio/1.0",
            allowed_licenses=["Public domain", "CC0", "CC BY", "CC BY-SA"],
            min_duration_sec=25.0,
        )
        assert hit is not None
        assert hit["title"] == "Bright_Documentary_Theme.wav"
        assert hit["license"] == "CC BY 4.0"
        assert hit["author"] == "Sound Maker"

        # Verify fetch_audio_assets records downloaded audio into sources.json and description
        audio_cfg = json.loads(json.dumps(cfg.assets))
        audio_cfg["audio"]["cache_dir"] = str(tmp_path / "audio_cache")
        audio_cfg["audio"]["bgm"]["min_duration_sec"] = 0.05
        records = fetch_audio_assets(
            tmp_path / "audio_out",
            audio_cfg,
            enable_network_fetch=True,
        )
        bgm_rec = next(r for r in records if r["role"] == "bgm")
        assert bgm_rec["status"] == "downloaded"
        assert bgm_rec["license"] == "CC BY 4.0"

        sources_with_audio = build_sources_registry(
            plan_data=None,
            script_data=script,
            image_records=[],
            geo_sources=[],
            audio_records=records,
        )
        assert validate_json(sources_with_audio, cfg.resolve_path(cfg.schemas["sources"])) == []
        assert any(s["category"] == "audio" for s in sources_with_audio["sources"])


def test_illustration_diagram_schema_ai_fallback_and_credits(tmp_path: Path) -> None:
    from io import BytesIO
    from PIL import Image
    from src.assets.illustration_generator import generate_scene_illustration

    cfg = load_config(load_env=False)
    script = _sample_script_dict()
    ill_scene = {
        "scene_id": "s_ill",
        "chapter_no": 2,
        "chapter_title": "② 地形形成の仕組み",
        "show_chapter_card": False,
        "chapter_subtitle": "",
        "narration": "大河が運んだ土砂が砂丘にせき止められ、低湿地が広がりました。",
        "subtitle_lines": ["土砂が砂丘にせき止められ、低湿地が形成されました。"],
        "highlight_tokens": ["砂丘", "低湿地"],
        "visual_type": "illustration_diagram",
        "visual_spec": _make_visual_spec(
            headline="砂丘と低湿地の形成構造",
            callout_value="",
            callout_label="",
            media_kind="illustration",
            illustration_prompt="Cross-section of coastal sand dune blocking river sediment forming lowland lagoon",
            illustration_style="cross_section",
            diagram_callouts=[
                {"label": "海岸砂丘", "detail": "波と風で形成された自然堤防", "highlight": False},
                {"label": "排水停滞", "detail": "海へ抜ける流路が狭まる", "highlight": True},
                {"label": "低湿地帯", "detail": "泥炭と軟弱地盤が堆積", "highlight": False},
            ],
            image_query="river delta cross section diagram",
            image_caption="河口部の砂丘と低湿地の断面模式",
            map_credit="",
        ),
    }
    script["scenes"].append(ill_scene)
    assert validate_json(script, cfg.resolve_path(cfg.schemas["script"])) == []

    # summary_card must be rejected by both schema and validate_script_quality
    bad_script = json.loads(json.dumps(script))
    bad_script["scenes"][-1]["visual_type"] = "summary_card"
    assert validate_json(bad_script, cfg.resolve_path(cfg.schemas["script"])) != []
    q_errors = validate_script_quality(bad_script, cfg, target_minutes=2.0)
    assert any("summary_card" in e for e in q_errors)

    # 1. Mocked Gemini Flash Image -> 429 on Flash triggers fallback to Imagen -> PNG + disk cache
    buf = BytesIO()
    Image.new("RGB", (64, 64), (245, 243, 238)).save(buf, format="PNG")
    valid_png_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    api_calls: list[str] = []

    class DummyApiResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self):
            return self._payload

    def fake_ill_post(url, **kwargs):
        api_calls.append(url)
        if ":generateContent" in url:
            return DummyApiResp(429, {"error": "RESOURCE_EXHAUSTED"})
        if ":predict" in url:
            return DummyApiResp(200, {"predictions": [{"bytesBase64Encoded": valid_png_b64}]})
        raise AssertionError(f"Unexpected URL: {url}")

    ill_cfg = json.loads(json.dumps(cfg.assets))
    ill_cfg["enable_network_fetch"] = True
    ill_cfg["illustration"]["cache_dir"] = str(tmp_path / "ill_cache")
    ill_cfg["illustration"]["min_request_interval_sec"] = 0.0

    with patch.dict("os.environ", {"GEMINI_API_KEY": "fake-key"}, clear=False):
        with patch("src.assets.illustration_generator.requests.post", side_effect=fake_ill_post):
            rec_ai = generate_scene_illustration(
                scene_id="s_ill",
                prompt=ill_scene["visual_spec"]["illustration_prompt"],
                query=ill_scene["visual_spec"]["image_query"],
                caption=ill_scene["visual_spec"]["image_caption"],
                style="cross_section",
                callouts=ill_scene["visual_spec"]["diagram_callouts"],
                images_dir=tmp_path / "images_ai",
                assets_config=ill_cfg,
            )
            assert rec_ai["status"] == "ai_generated"
            assert rec_ai["is_ai_generated"] is True
            assert rec_ai["media_kind"] == "illustration"
            assert rec_ai["attribution_text"] == "イラスト: AI生成"
            assert (tmp_path / "images_ai" / "s_ill_illustration.png").exists()
            assert any(":predict" in u for u in api_calls)

            # Second identical Imagen call hits cache without extra HTTP requests
            prev_calls = len(api_calls)
            ill_cfg_imagen = json.loads(json.dumps(ill_cfg))
            ill_cfg_imagen["illustration"]["backend"] = "gemini_imagen"
            rec_cached = generate_scene_illustration(
                scene_id="s_ill_cached",
                prompt=ill_scene["visual_spec"]["illustration_prompt"],
                query=ill_scene["visual_spec"]["image_query"],
                caption=ill_scene["visual_spec"]["image_caption"],
                style="cross_section",
                callouts=ill_scene["visual_spec"]["diagram_callouts"],
                images_dir=tmp_path / "images_ai",
                assets_config=ill_cfg_imagen,
            )
            assert rec_cached["status"] == "ai_generated"
            assert len(api_calls) == prev_calls

    # 2. Without API key and offline -> falls back safely to clean editorial SVG diagram
    run_paths = create_run(tmp_path / "runs", "test-ill-svg", date_str="20261127")
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    with patch.dict("os.environ", {"GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""}, clear=False):
        credits = run_assets_stage(cfg, run_paths, enable_network_override=False)

    ill_credit = next(c for c in credits["images"] if c["scene_id"] == "s_ill")
    assert ill_credit["status"] == "fallback_generated"
    assert ill_credit["media_kind"] == "illustration"
    assert ill_credit["is_ai_generated"] is False
    assert ill_credit["local_path"].endswith(".svg")
    svg_text = (run_paths.root / ill_credit["local_path"]).read_text(encoding="utf-8")
    assert "<svg" in svg_text and "河口部の砂丘と低湿地の断面模式" in svg_text
    assert validate_json(credits, cfg.resolve_path(cfg.schemas["credits"])) == []

    sources_data = json.loads(run_paths.sources_file.read_text(encoding="utf-8"))
    assert validate_json(sources_data, cfg.resolve_path(cfg.schemas["sources"])) == []
    assert any(s["category"] == "ai_illustration" for s in sources_data["sources"])

    desc = run_paths.description_file.read_text(encoding="utf-8")
    assert "■ イラスト・図解クレジット" in desc

    # 3. Verify AI-generated record propagates cleanly into sources.json and credits schema
    ai_sources = build_sources_registry(
        plan_data=None,
        script_data=script,
        image_records=[rec_ai],
        geo_sources=[],
    )
    assert validate_json(ai_sources, cfg.resolve_path(cfg.schemas["sources"])) == []
    ai_entry = next(s for s in ai_sources["sources"] if s["category"] == "ai_illustration")
    assert "AI画像生成" in ai_entry["publisher_or_institution"]
    assert "イラスト: AI生成" in ai_entry["notes"]

