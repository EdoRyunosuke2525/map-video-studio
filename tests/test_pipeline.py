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
from src.run_manager import RunPaths, create_run, list_past_runs, slugify_theme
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
    assert pure_ja == "basin-population" or pure_ja.startswith("basin")
    assert pure_ja.isascii()
    mixed_ja = slugify_theme("なぜ周りに何もない盆地に31万人？ 旭川の成り立ち")
    assert mixed_ja == "asahikawa-basin"
    # hash-like LLM slugs are not "preferred": the readable fallback wins
    assert slugify_theme("長野vs松本", preferred_slug="5-1ad0a6") == "nagano-vs-matsumoto"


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
                "narration": "こうして地形と歴史が重なり合い、現在の街の姿が形づくられました。",
                "subtitle_lines": ["こうして現在の街の姿が形づくられました。"],
                "highlight_tokens": ["地形", "歴史"],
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
    sents = split_japanese_sentences("これは地形の話です。なぜここに街があるのでしょうか？こうして、現在の街が形づくられました。")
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
    text = "なぜこの盆地に街ができたのでしょうか？こうして、現在の街が形づくられました。"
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
            "こうして、現在の街が形づくられました。",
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
    assert "【目次】" in desc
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

    # Mocked NDL Digital Collections item search + IIIF manifest
    def ndl_item(pid, title, rule="internet", rights="pdm", material="Map"):
        return {
            "content": {
                "itemId": pid,
                "permission": {"rule": rule},
                "rights": {"code": rights},
                "meta": {"0001Dtct": [title], "0078Dk": [material], "0059Dk": ["1910"], "0010Dtct": ["北海道庁"]},
            }
        }

    search_payload = {
        "searchHits": [
            ndl_item("111", "旭川市街図", rule="ndl_only"),  # in-library only
            ndl_item("222", "旭川市街図", rights=None),  # online by permission, not public domain
            ndl_item("333", "札幌区全図"),  # off-topic title
            ndl_item("1234567", "旭川市街全図"),
        ]
    }
    iiif_manifest = {
        "label": "旭川市街全図",
        "sequences": [
            {
                "canvases": [
                    {"images": [{"resource": {"service": {"@id": "https://dl.ndl.go.jp/api/iiif/1234567/R0000001"}}}]},
                    {"images": [{"resource": {"service": {"@id": "https://dl.ndl.go.jp/api/iiif/1234567/R0000002"}}}]},
                ]
            }
        ],
    }
    manifest_requests: list[str] = []

    def fake_ndl_post(url, **kwargs):
        assert kwargs["json"]["permission_facet"] == ["internet"]
        return DummyResp(json_data=search_payload)

    def fake_ndl_get(url, **kwargs):
        manifest_requests.append(url)
        return DummyResp(json_data=iiif_manifest)

    with patch("src.assets.ndl_fetcher._MIN_INTERVAL_SEC", 0.0), patch(
        "src.assets.ndl_fetcher.requests.post", side_effect=fake_ndl_post
    ), patch("src.assets.ndl_fetcher.requests.get", side_effect=fake_ndl_get):
        ndl_hit = search_ndl_digital("旭川市街図", caption="旭川の市街地図")
    assert ndl_hit is not None
    assert ndl_hit["source_platform"] == "国立国会図書館デジタルコレクション"
    assert ndl_hit["page_url"].endswith("/1234567") and manifest_requests == [
        "https://dl.ndl.go.jp/api/iiif/1234567/manifest.json"
    ]
    assert "R0000001" in ndl_hit["download_url"]  # single sheet map → first canvas
    assert ndl_hit["year"] == "1910" and ndl_hit["author"] == "北海道庁"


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
    assert "actions/upload-artifact@" in wf_text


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
        captured_cmd.setdefault("cmd", list(cmd))  # later calls: post-render loudnorm (src/loudness.py)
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
        if cmd[1] == "api" and "/actions/runs/998877/artifacts" in " ".join(cmd):
            art_line = json.dumps({"id": 777001, "name": f"render-{run_paths.run_id}", "expired": False})
            return subprocess.CompletedProcess(cmd, 0, stdout=art_line + "\n", stderr="")
        if cmd[1:4] == ["api", "-X", "DELETE"] and "/actions/artifacts/777001" in " ".join(cmd):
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
    assert result["artifact_deleted"] is True
    assert result["deleted_artifact_ids"] == [777001]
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

    # Verify artifact flattening for actions/upload-artifact@v4 multi-path layout and auto-deletion
    deleted_api_calls: list[list[str]] = []

    def fake_nested_download(cmd, **kwargs):
        if cmd[1] == "api" and "/actions/runs/555111/artifacts" in " ".join(cmd):
            art_line = json.dumps({"id": 888001, "name": f"render-{run_paths.run_id}", "expired": False})
            return subprocess.CompletedProcess(cmd, 0, stdout=art_line + "\n", stderr="")
        if cmd[1:4] == ["api", "-X", "DELETE"]:
            deleted_api_calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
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
    assert dl["artifact_deleted"] is True
    assert dl["deleted_artifact_ids"] == [888001]
    assert len(deleted_api_calls) == 1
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
    shared_dir = tmp_path / "shared_audio_root"
    cfg.assets["audio"]["shared_dir"] = str(shared_dir)
    run_paths = create_run(tmp_path / "runs", "test-audio", date_str="20261127")
    script = _sample_script_dict()
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")

    # 1. Offline fallback writes once to shared audio dir (no per-run duplication!) and validates credits/sources/description
    credits = run_assets_stage(cfg, run_paths, enable_network_override=False)
    audio_list = credits.get("audio", [])
    assert len(audio_list) == 13
    roles = {a["role"] for a in audio_list}
    assert roles == {
        "bgm",
        "se_chapter",
        "se_page_turn",
        "se_zoom",
        "se_map_pan",
        "se_map_reveal",
        "se_chart",
        "se_counter_tick",
        "se_card_pop",
        "se_emphasis",
        "se_conclusion",
        "se_document",
        "se_timeline",
    }
    # Zero audio files duplicated inside run's 04_assets/audio/
    assert list(run_paths.assets_audio_dir.glob("*")) == []
    for aud in audio_list:
        assert aud["status"] == "fallback_generated"
        assert aud["shared"] is True
        assert aud["local_path"].startswith("shared_audio/")
        assert aud["duration_sec"] > 0
        rel_sub = aud["local_path"][len("shared_audio/") :]
        audio_file = shared_dir / rel_sub
        assert audio_file.exists()
        assert measure_audio_duration(audio_file) > 0
    assert validate_json(credits, cfg.resolve_path(cfg.schemas["credits"])) == []
    desc = run_paths.description_file.read_text(encoding="utf-8")
    assert "BGM・効果音" in desc
    assert "見えてくる地理" in desc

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
        audio_cfg["audio"]["shared_dir"] = str(tmp_path / "shared_audio_dl")
        audio_cfg["audio"]["bgm"]["min_duration_sec"] = 0.05
        records = fetch_audio_assets(
            None,
            audio_cfg,
            shared_audio_dir=tmp_path / "shared_audio_dl",
            enable_network_fetch=True,
        )
        bgm_rec = next(r for r in records if r["role"] == "bgm")
        assert bgm_rec["status"] == "downloaded"
        assert bgm_rec["license"] == "CC BY 4.0"
        assert bgm_rec["local_path"].startswith("shared_audio/bgm/")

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
    assert "・イラスト：" in desc
    assert "模式図" in desc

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


def test_japan_geo_prefectures_douglas_peucker_and_bbox() -> None:
    from src.assets.japan_geo import (
        canvas_bbox_latlon,
        douglas_peucker_pixels,
        load_japan_prefectures,
        normalize_prefecture_name,
        project_prefectures_for_choropleth,
    )

    prefs = load_japan_prefectures()
    assert len(prefs) == 47
    assert normalize_prefecture_name("新潟") == "新潟県"
    assert normalize_prefecture_name("大阪") == "大阪府"
    assert normalize_prefecture_name("Tokyo") == "東京都"
    assert normalize_prefecture_name("北海道") == "北海道"

    projected = project_prefectures_for_choropleth(1920, 1080)
    assert len(projected) == 47
    okinawa = next(p for p in projected if p["code"] == "47")
    assert okinawa["is_okinawa"] is True
    assert "inset_box" in okinawa
    box = okinawa["inset_box"]
    assert box["x"] <= okinawa["centroid_x"] <= box["x"] + box["w"]
    assert box["y"] <= okinawa["centroid_y"] <= box["y"] + box["h"]

    # Douglas-Peucker keeps endpoints and collinear middle point is pruned
    pts = [
        {"lat": 37.0, "lon": 138.0, "x": 0.0, "y": 0.0},
        {"lat": 37.1, "lon": 138.1, "x": 50.0, "y": 0.4},
        {"lat": 37.2, "lon": 138.2, "x": 100.0, "y": 0.0},
        {"lat": 37.3, "lon": 138.3, "x": 150.0, "y": 40.0},
    ]
    simp = douglas_peucker_pixels(pts, epsilon_px=2.0)
    assert len(simp) == 3
    assert simp[0]["x"] == 0.0 and simp[-1]["x"] == 150.0

    s, w, n, e = canvas_bbox_latlon(37.65, 138.85, 10, 1920, 1080)
    assert s < 37.65 < n
    assert w < 138.85 < e


def test_vector_fetcher_stitch_clip_and_overpass_cache(tmp_path: Path) -> None:
    from src.assets.vector_fetcher import (
        clip_polyline_to_waypoints,
        fetch_overpass_feature,
        resolve_region_polygons,
        stitch_way_segments,
    )

    # Stitching handles reversed segments cleanly
    seg1 = [(37.50, 138.80), (37.55, 138.82)]
    seg2 = [(37.60, 138.84), (37.55, 138.82)]  # reversed relative to seg1 end
    stitched = stitch_way_segments([seg1, seg2])
    assert len(stitched) == 1
    assert stitched[0][0] == (37.50, 138.80)
    assert stitched[0][-1] == (37.60, 138.84)

    poly = [(37.40 + i * 0.05, 138.80) for i in range(8)]
    clipped = clip_polyline_to_waypoints(poly, [(37.65, 138.80), (37.45, 138.80)])
    assert clipped[0][0] == pytest.approx(37.65, abs=0.01)
    assert clipped[-1][0] == pytest.approx(37.45, abs=0.01)

    # Mocked Overpass response + disk cache hit
    calls = {"n": 0}

    class DummyOverpassResp:
        status_code = 200

        def json(self):
            return {
                "elements": [
                    {
                        "type": "way",
                        "geometry": [
                            {"lat": 37.62, "lon": 138.81},
                            {"lat": 37.65, "lon": 138.82},
                            {"lat": 37.69, "lon": 138.80},
                        ],
                    }
                ]
            }

    def fake_post(url, **kwargs):
        calls["n"] += 1
        return DummyOverpassResp()

    cache_dir = tmp_path / "vec_cache"
    with patch("src.assets.vector_fetcher.requests.post", side_effect=fake_post):
        res1 = fetch_overpass_feature("river", "信濃川", (37.5, 138.6, 37.9, 139.1), cache_dir=cache_dir)
        res2 = fetch_overpass_feature("river", "信濃川", (37.5, 138.6, 37.9, 139.1), cache_dir=cache_dir)
    assert calls["n"] == 1
    assert len(res1) == 1 and res1 == res2

    # Region polygon resolution for Hokkaido works offline via bundled Natural Earth data
    rings, src = resolve_region_polygons("北海道", (41.0, 139.0, 46.0, 146.0), enable_network=False)
    assert src == "natural_earth_japan"
    assert len(rings) >= 1 and len(rings[0]) >= 4


def test_four_new_map_visual_types_schema_and_geo_processor(tmp_path: Path) -> None:
    from src.assets.geo_processor import build_map_data

    cfg = load_config(load_env=False)
    script = _sample_script_dict()
    script["scenes"] = [
        {
            "scene_id": "s_coast",
            "chapter_no": 1,
            "chapter_title": "日本海側の長い海岸線",
            "show_chapter_card": False,
            "chapter_subtitle": "",
            "narration": "日本海側には長い海岸線が続いています。",
            "subtitle_lines": ["日本海側には長い海岸線が続いています。"],
            "highlight_tokens": ["海岸線"],
            "visual_type": "map_coastline_glow",
            "visual_spec": _make_visual_spec(
                headline="日本海側の長い海岸線",
                map_style="satellite_dark",
                map_view={
                    "lat": 37.2,
                    "lon": 136.5,
                    "zoom": 6,
                    "pitch": 0,
                    "bearing_start": 0,
                    "bearing_end": 0,
                    "camera_motion": "static",
                },
                routes=[
                    {
                        "label": "日本海側海岸線",
                        "kind": "coastline",
                        "mode_label": "",
                        "waypoints": [
                            {"lat": 34.4, "lon": 131.4},
                            {"lat": 37.5, "lon": 137.0},
                            {"lat": 41.2, "lon": 140.4},
                        ],
                    }
                ],
                map_overlay={"eyebrow": "SEA OF JAPAN", "show_coastline_highlight": True},
            ),
        },
        {
            "scene_id": "s_vec",
            "chapter_no": 2,
            "chapter_title": "北海道の開拓戦略",
            "show_chapter_card": False,
            "chapter_subtitle": "",
            "narration": "函館から石狩平野の札幌へ拠点が移されました。",
            "subtitle_lines": ["函館から石狩平野の札幌へ拠点が移されました。"],
            "highlight_tokens": ["函館", "札幌"],
            "visual_type": "map_vector_compare",
            "visual_spec": _make_visual_spec(
                headline="広い島を開拓し北からの脅威に備えるため",
                map_style="satellite_dark",
                map_view={
                    "lat": 42.6,
                    "lon": 141.6,
                    "zoom": 7,
                    "pitch": 0,
                    "bearing_start": 0,
                    "bearing_end": 0,
                    "camera_motion": "static",
                },
                markers=[
                    {"name": "函館（南に偏る）", "lat": 41.7687, "lon": 140.7288, "kind": "port"},
                    {"name": "石狩平野の中央・札幌", "lat": 43.0618, "lon": 141.3545, "kind": "city"},
                ],
                routes=[
                    {
                        "label": "開拓ルート",
                        "kind": "vector_arrow",
                        "mode_label": "",
                        "curved": False,
                        "waypoints": [
                            {"lat": 41.7687, "lon": 140.7288},
                            {"lat": 43.0618, "lon": 141.3545},
                        ],
                    }
                ],
                map_overlay={
                    "banner_text": "広い島を開拓し 北からの脅威に備えるため",
                    "highlight_regions": [{"name": "北海道", "style": "coral_contour"}],
                },
            ),
        },
        {
            "scene_id": "s_hydro",
            "chapter_no": 3,
            "chapter_title": "越後平野と信濃川",
            "show_chapter_card": False,
            "chapter_subtitle": "",
            "narration": "大河津分水路が信濃川の洪水を日本海へ逃がしました。",
            "subtitle_lines": ["大河津分水路が信濃川の洪水を日本海へ逃がしました。"],
            "highlight_tokens": ["大河津分水路", "約9km"],
            "visual_type": "map_hydrology",
            "visual_spec": _make_visual_spec(
                headline="越後平野と信濃川",
                map_style="shaded_relief_hydro",
                map_view={
                    "lat": 37.75,
                    "lon": 138.92,
                    "zoom": 10,
                    "pitch": 0,
                    "bearing_start": 0,
                    "bearing_end": 0,
                    "camera_motion": "static",
                },
                routes=[
                    {
                        "label": "信濃川",
                        "kind": "river",
                        "mode_label": "日本一長い川",
                        "waypoints": [
                            {"lat": 37.55, "lon": 138.85},
                            {"lat": 37.92, "lon": 139.05},
                        ],
                    },
                    {
                        "label": "大河津分水",
                        "kind": "diversion",
                        "mode_label": "約9km",
                        "highlight_band": True,
                        "waypoints": [
                            {"lat": 37.60, "lon": 138.82},
                            {"lat": 37.65, "lon": 138.73},
                        ],
                    },
                ],
                map_overlay={
                    "eyebrow": "ECHIGO PLAIN",
                    "info_cards": [
                        {
                            "title": "大河津分水",
                            "stat_value": "約9km",
                            "subtext": "日本海へ直接放流",
                            "accent_color": "orange",
                            "lat": 37.63,
                            "lon": 138.77,
                        }
                    ],
                },
            ),
        },
        {
            "scene_id": "s_choro",
            "chapter_no": 4,
            "chapter_title": "都道府県別の比較",
            "show_chapter_card": False,
            "chapter_subtitle": "",
            "narration": "福岡や愛知、千葉で干拓が進みました。",
            "subtitle_lines": ["福岡や愛知、千葉で干拓が進みました。"],
            "highlight_tokens": ["福岡", "千葉"],
            "visual_type": "map_choropleth",
            "visual_spec": _make_visual_spec(
                headline="都道府県別の特徴比較",
                map_style="choropleth_grid",
                map_view={
                    "lat": 37.5,
                    "lon": 137.5,
                    "zoom": 5,
                    "pitch": 0,
                    "bearing_start": 0,
                    "bearing_end": 0,
                    "camera_motion": "static",
                },
                map_overlay={
                    "eyebrow": "PREFECTURE RANKING",
                    "choropleth_data": {
                        "unit": "件",
                        "items": [
                            {"prefecture": "新潟", "value": 4700, "rank": 1, "note": "最大の保有数", "highlight": True},
                            {"prefecture": "福岡", "value": 3400, "rank": 3, "note": "有明海の干拓", "highlight": True, "side": "left"},
                            {"prefecture": "沖縄", "value": 120},
                        ],
                    },
                },
            ),
        },
    ]
    assert validate_json(script, cfg.resolve_path(cfg.schemas["script"])) == []

    map_data, geo_sources = build_map_data(
        script_data=script,
        assets_dir=tmp_path / "assets",
        gsi_config=cfg.assets["gsi"],
        enable_network_fetch=False,
    )
    assert map_data["scenes"]["s_vec"]["regions"][0]["name"] == "北海道"
    assert map_data["scenes"]["s_hydro"]["info_cards"][0]["stat_value"] == "約9km"
    assert len(map_data["scenes"]["s_choro"]["choropleth"]["prefectures"]) == 47
    # Ensure all geo_sources entries strictly satisfy credits.schema.json
    credits = {"generated_at": "2026-11-27T00:00:00+09:00", "images": [], "geo_sources": geo_sources}
    assert validate_json(credits, cfg.resolve_path(cfg.schemas["credits"])) == []


def test_thumbnail_stage_spec_cli_and_remote_render(tmp_path: Path) -> None:
    import pipeline as cli_pipeline
    from src.remote_render import collect_remote_render_files
    from src.stages.thumbnail_stage import (
        build_fallback_thumbnail_spec,
        generate_thumbnail_spec,
        validate_thumbnail_spec,
    )

    cfg = load_config(load_env=False)
    schema_path = cfg.resolve_path(cfg.schemas["thumbnail"])
    run_paths = create_run(tmp_path / "runs", "thumb-test", date_str="20261127")
    script = _sample_script_dict()
    plan = {
        "theme": {
            "title": "なぜ海面より低い平野に77万人？ 新潟の秘密",
            "theme_slug": "niigata-test",
            "region": "北陸",
            "target_place": "新潟市",
            "core_question": "なぜ低湿地に大都市？",
            "hook_paradox": "海抜0m未満が4分の1",
            "yardstick_rule": "現市域",
        }
    }
    run_paths.plan_file.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    (run_paths.audio_dir / "s01.wav").write_bytes(b"RIFF")

    fb = build_fallback_thumbnail_spec(plan, script, None)
    assert validate_json(fb, schema_path) == []
    assert validate_thumbnail_spec(fb) == []
    assert len(fb["top_hook"]) + len(fb["bottom_impact"]) <= 22

    # Mocked agy runner generates 06_thumbnail.json
    mock_spec = {
        "top_hook": "なぜ海面より低い街に",
        "bottom_impact": "77万人の大都市",
        "emphasis_word": "77万人",
        "badge_text": "海抜-5m",
        "question_mark_accent": True,
        "selected_scene_id": "s01",
        "visual_style": "hydrology",
        "color_scheme": "yellow_red",
        "map_callout": "新潟市・鳥屋野潟",
    }
    mock_variants = {
        "variants": [
            {**mock_spec, "variant_id": "v1", "concept": "map_focus", "rationale": "地図で場所を伝える"},
            {
                **mock_spec,
                "variant_id": "v2",
                "concept": "hook_banner",
                "visual_style": "banner_impact",
                "text_layout": "banner",
                "top_hook": "海面より低い",
                "bottom_impact": "77万人都市",
                "rationale": "数字で殴る",
            },
        ],
        "recommended_index": 0,
    }

    def fake_exec(cmd: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps({"structured_output": mock_variants}), stderr=""
        )

    runner = AgyRunner(cfg, executor=fake_exec, agy_executable="agy-mock")
    gen = generate_thumbnail_spec(cfg, run_paths, offline=False, force=True, agy_runner=runner)
    assert gen["emphasis_word"] == "77万人"
    # Dark 'hydrology' style is mapped back to the concept's bright illustrated layout
    assert gen["visual_style"] == "illustrated_map"
    assert [v["concept"] for v in gen["variants"]] == ["map_focus", "hook_banner"]
    assert gen["recommended_index"] == 0
    assert validate_json(gen, schema_path) == []
    assert run_paths.thumbnail_spec_file.exists()

    # Check remote_render includes 06_thumbnail.json
    run_paths.timings_file.write_text("{}", encoding="utf-8")
    manifest = collect_remote_render_files(run_paths, tmp_path, include_assets=False)
    assert any(p.endswith("06_thumbnail.json") for p in manifest["files"])

    # Check CLI parser accepts `thumbnail` stage
    parsed = cli_pipeline.build_parser().parse_args(["thumbnail", "--run-id", "20261127_test", "--offline"])
    assert parsed.stage == "thumbnail" and parsed.offline is True


def test_gsi_vector_mvt_decode_tracing_and_archipelago_coastline() -> None:
    from src.assets.gsi_vector import decode_mvt_layer_lines, trace_path_along_segments
    from src.assets.japan_geo import load_japan_coastlines
    from src.assets.vector_fetcher import resolve_route_geometry

    # Verify MVT protobuf encoder -> decoder round-trip for a river LineString
    def enc_varint(n: int) -> bytes:
        out = bytearray()
        while True:
            b = n & 0x7F
            n >>= 7
            if n:
                out.append(b | 0x80)
            else:
                out.append(b)
                return bytes(out)

    def zz(v: int) -> int:
        return (v << 1) ^ (v >> 31)

    def field_bytes(fn: int, payload: bytes) -> bytes:
        return enc_varint((fn << 3) | 2) + enc_varint(len(payload)) + payload

    def field_uint(fn: int, v: int) -> bytes:
        return enc_varint((fn << 3) | 0) + enc_varint(v)

    # MoveTo(100, 100), LineTo(+200, +300) -> commands [9, zz(100), zz(100), 10, zz(200), zz(300)]
    geom_cmds = b"".join(enc_varint(x) for x in [9, zz(100), zz(100), 10, zz(200), zz(300)])
    feat = field_uint(3, 2) + field_bytes(4, geom_cmds)
    layer = field_bytes(1, b"river") + field_bytes(2, feat) + field_uint(5, 4096)
    pbf = field_bytes(3, layer)

    decoded = decode_mvt_layer_lines(pbf, "river", tx=907, ty=398, zoom=10)
    assert len(decoded) == 1 and len(decoded[0]) == 2
    assert 37.0 < decoded[0][0][0] < 38.5 and 138.0 < decoded[0][0][1] < 139.5

    # Shortest-path tracing across multi-segment river network with minor gap
    segs = [
        [(37.60, 138.80), (37.65, 138.85), (37.70, 138.90)],
        [(37.702, 138.901), (37.78, 138.96), (37.85, 139.02)],
        [(37.65, 138.85), (37.66, 138.75)],  # branch
    ]
    traced = trace_path_along_segments(segs, [(37.60, 138.80), (37.85, 139.02)], snap_deg=0.04)
    assert len(traced) >= 5
    assert traced[0] == (37.60, 138.80)
    assert traced[-1] == (37.85, 139.02)

    # Archipelago coastline clipping traces Sea of Japan coast (includes Noto Peninsula ~136.9E), not a single prefecture
    coastlines = load_japan_coastlines()
    assert len(coastlines) >= 5
    polylines, src = resolve_route_geometry(
        {
            "label": "日本海側海岸線",
            "kind": "coastline",
            "waypoints": [
                {"lat": 34.40, "lon": 131.40},
                {"lat": 37.40, "lon": 136.90},
                {"lat": 41.20, "lon": 140.38},
            ],
        },
        (33.0, 129.0, 42.5, 142.0),
        6,
        enable_network=False,
    )
    assert src == "natural_earth_japan"
    assert len(polylines) == 1 and len(polylines[0]) > 80
    # Verify it passes near Noto (~37.4N, 136.9E), NOT Tokyo Bay (139.7E, 35.6N)
    assert any(abs(lat - 37.4) < 0.4 and abs(lon - 136.9) < 0.4 for lat, lon in polylines[0])
    assert not any(abs(lat - 35.5) < 0.3 and abs(lon - 139.8) < 0.3 for lat, lon in polylines[0])


def test_night_lights_dataset_texture_schema_and_sources(tmp_path: Path) -> None:
    from PIL import Image
    from src.assets.geo_processor import build_map_data
    from src.assets.japan_geo import normalize_prefecture_name, project_to_canvas
    from src.assets.night_lights import (
        DEFAULT_NIGHT_LIGHT_DISCLAIMER,
        build_night_light_texture,
        load_japan_cities,
        lookup_city,
    )

    cities = load_japan_cities()
    assert len(cities) >= 160
    tokyo = lookup_city("東京")
    niigata = lookup_city("新潟市")
    kanazawa = lookup_city("金沢")
    assert tokyo is not None and tokyo["prefecture"] == "東京都" and tokyo["pop"] > 9_000_000
    assert niigata is not None and niigata["prefecture"] == "新潟県"
    assert kanazawa is not None and kanazawa["prefecture"] == "石川県"
    for c in cities:
        assert normalize_prefecture_name(c["prefecture"]) == c["prefecture"]

    # Offline night-light texture renders deep dark ocean + warm radiance around real cities
    tex_path = tmp_path / "nl_tex.png"
    center_lat, center_lon, zoom = 36.6, 137.4, 6
    build_night_light_texture(
        center_lat=center_lat,
        center_lon=center_lon,
        zoom=zoom,
        width=1920,
        height=1080,
        output_path=tex_path,
        highlight_prefectures=["新潟県", "石川県"],
        dim_non_highlighted=False,
    )
    assert tex_path.exists()
    with Image.open(tex_path) as img:
        assert img.size == (1920, 1080)
        sea_px = img.getpixel((40, 40))
        assert max(sea_px[:3]) < 25  # open sea stays deep dark
        tx, ty = project_to_canvas(tokyo["lat"], tokyo["lon"], center_lat, center_lon, zoom, 1920, 1080)
        tokyo_px = img.getpixel((int(round(tx)), int(round(ty))))
        assert tokyo_px[0] > 180 and tokyo_px[0] > tokyo_px[2]  # strong warm glow at Tokyo

    # Schema + build_map_data + credits.schema.json + sources.schema.json validation
    cfg = load_config()
    script = _sample_script_dict()
    script["scenes"].append(
        {
            "scene_id": "s_night",
            "chapter_no": 4,
            "chapter_title": "都市の光と格差",
            "show_chapter_card": False,
            "chapter_subtitle": "",
            "narration": "夜の光を見ると、太平洋側と日本海側の都市集積の差がはっきり分かります。",
            "subtitle_lines": ["夜の光を見ると、都市集積の差が分かります。"],
            "highlight_tokens": ["太平洋側", "日本海側"],
            "visual_type": "map_night_lights",
            "visual_spec": _make_visual_spec(
                headline="夜の光が映す都市分布",
                map_style="night_lights",
                map_view={
                    "lat": 36.6,
                    "lon": 137.4,
                    "zoom": 6,
                    "pitch": 0,
                    "bearing_start": 0,
                    "bearing_end": 0,
                    "camera_motion": "zoom_in",
                },
                night_lights={
                    "eyebrow": "NIGHT LIGHTS COMPARISON",
                    "highlight_prefectures": ["青森", "秋田", "山形", "新潟", "富山", "石川", "福井", "鳥取", "島根"],
                    "highlight_region_label": "日本海側エリア",
                    "dim_non_highlighted": False,
                    "definition_note": "人口50万人以上の都市を比較（2020年国勢調査）",
                    "comparison_stats": [
                        {
                            "label": "日本海側（本州）",
                            "value": "1市",
                            "subtext": "新潟市のみ（約79万人）",
                            "accent_color": "gold",
                            "highlight": True,
                        },
                        {
                            "label": "太平洋側・瀬戸内",
                            "value": "19市",
                            "subtext": "三大都市圏・県庁所在地など",
                            "accent_color": "cyan",
                            "highlight": False,
                        },
                    ],
                    "featured_cities": [
                        {"name": "新潟市", "population_label": "約79万人", "note": "日本海側最大の都市", "highlight": True, "reveal_order": 0},
                        {"name": "金沢市", "population_label": "約46万人", "note": "北陸の中核拠点", "highlight": False, "reveal_order": 1},
                        {"name": "東京特別区部", "population_label": "約973万人", "note": "首都圏の巨大光域", "highlight": False, "reveal_order": 2},
                    ],
                },
            ),
        }
    )
    assert validate_json(script, cfg.resolve_path(cfg.schemas["script"])) == []

    map_data, geo_sources = build_map_data(
        script_data=script,
        assets_dir=tmp_path / "assets",
        gsi_config=cfg.assets["gsi"],
        enable_network_fetch=False,
    )
    nl_scene = map_data["scenes"]["s_night"]
    assert nl_scene["backdrop_path"] == "04_assets/maps/nightlights_s_night.png"
    assert (tmp_path / "assets" / "maps" / "nightlights_s_night.png").exists()
    nl = nl_scene["night_lights"]
    assert nl["imagery_disclaimer"] == DEFAULT_NIGHT_LIGHT_DISCLAIMER
    assert "新潟県" in nl["highlight_prefectures"]
    assert len(nl["featured_cities"]) == 3
    assert any(p["is_highlighted"] and p["name"] == "新潟県" for p in nl["prefecture_outlines"])

    credits = {"generated_at": "2026-11-27T00:00:00+09:00", "images": [], "geo_sources": geo_sources}
    assert validate_json(credits, cfg.resolve_path(cfg.schemas["credits"])) == []

    sources_data = build_sources_registry(
        plan_data=None,
        script_data=script,
        image_records=[],
        geo_sources=geo_sources,
    )
    assert validate_json(sources_data, cfg.resolve_path(cfg.schemas["sources"])) == []


def test_extended_thumbnail_patterns_and_youtube_metadata_export(tmp_path: Path) -> None:
    from src.assets.description_builder import extract_chapters
    from src.assets.youtube_metadata import write_youtube_metadata_outputs

    cfg = load_config(load_env=False)
    thumb_schema = cfg.resolve_path(cfg.schemas["thumbnail"])
    yt_schema = cfg.resolve_path(cfg.schemas["youtube_metadata"])

    # 1. Validate new illustrated and banner thumbnail patterns against schema
    for spec in [
        {
            "top_hook": "なぜ平地なき急斜面に",
            "bottom_impact": "長崎40万人都市",
            "emphasis_word": "40万人",
            "badge_text": "急斜面43%",
            "question_mark_accent": True,
            "selected_scene_id": "s01",
            "visual_style": "satellite_hook",
            "color_scheme": "yellow_red",
            "map_callout": "長崎港 水深45m",
            "text_layout": "outlined",
        },
        {
            "top_hook": "高台 vs 低地",
            "bottom_impact": "家賃が高いのは",
            "emphasis_word": "家賃",
            "badge_text": "5万件比較",
            "question_mark_accent": True,
            "selected_scene_id": "s01",
            "visual_style": "illustrated_compare",
            "color_scheme": "yellow_red",
            "map_callout": "東京23区",
            "text_layout": "outlined",
            "illustration_elements": {
                "motif": "compare_buildings",
                "pointer_arrow": True,
                "neighbor_labels": ["埼玉", "千葉"],
                "compare_items": [
                    {"label": "高台エリア", "tag_text": "¥？", "scale": "large", "icon": "building", "position": "left", "highlight": True},
                    {"label": "低地エリア", "tag_text": "¥？", "scale": "large", "icon": "building", "position": "right", "highlight": False},
                ],
            },
        },
        {
            "top_hook": "雪の壁の町々に",
            "bottom_impact": "1824万人も住む",
            "emphasis_word": "1824万人",
            "badge_text": "",
            "question_mark_accent": True,
            "selected_scene_id": "s01",
            "visual_style": "banner_impact",
            "color_scheme": "yellow_red",
            "map_callout": "日本海側",
            "text_layout": "banner",
            "illustration_elements": {"motif": "bullseye_pins"},
        },
    ]:
        assert validate_json(spec, thumb_schema) == []

    # 2. Run assets stage and verify youtube_metadata.json, description.txt, youtube_post.txt
    run_paths = create_run(tmp_path / "runs", "nagasaki-meta-test", date_str="20261127")
    script = _sample_script_dict()
    plan = {
        "theme": {
            "title": "なぜ平地なき急斜面に40万人？ 長崎の秘密",
            "theme_slug": "nagasaki-meta-test",
            "region": "九州",
            "target_place": "長崎市",
            "core_question": "なぜ急斜面だらけの港町に40万人が集まったのか？",
            "hook_paradox": "市街地の43%が傾斜10度以上の急斜面なのに人口40万人。",
            "yardstick_rule": "現長崎市域（2020年国勢調査）",
        },
        "epistemic_caveats": ["戦国期開港時の細かい住民数は一次史料に欠落があります。"],
        "primary_sources": [
            {
                "title": "長崎市史",
                "publisher_or_institution": "長崎市",
                "year": "1925",
                "category": "local_history",
                "url": "https://www.city.nagasaki.lg.jp/",
                "notes": "公式自治体史",
            }
        ],
    }
    timings = {
        "fps": 30,
        "width": 1920,
        "height": 1080,
        "audio_backend": "aivisspeech",
        "total_duration_sec": 40.0,
        "total_frames": 1200,
        "scenes": [
            {
                "scene_id": sc["scene_id"],
                "chapter_no": sc["chapter_no"],
                "show_chapter_card": False,
                "chapter_card_frames": 0,
                "audio_file": "",
                "audio_duration_sec": 10.0,
                "scene_duration_sec": 10.0,
                "start_frame": idx * 300,
                "duration_frames": 300,
                "subtitle_chunks": [],
            }
            for idx, sc in enumerate(script["scenes"])
        ],
    }
    run_paths.plan_file.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    run_paths.timings_file.write_text(json.dumps(timings, ensure_ascii=False), encoding="utf-8")

    run_assets_stage(cfg, run_paths, enable_network_override=False)
    assert run_paths.youtube_metadata_file.exists()
    assert run_paths.youtube_post_file.exists()
    assert run_paths.description_file.exists()

    # Re-write with thumbnail_spec to check thumbnail hook integration
    thumb_spec = {
        "top_hook": "なぜ平地なき急斜面に",
        "bottom_impact": "長崎40万人都市",
        "emphasis_word": "40万人",
        "badge_text": "急斜面43%",
        "question_mark_accent": True,
        "selected_scene_id": script["scenes"][0]["scene_id"],
        "visual_style": "illustrated_map",
        "color_scheme": "yellow_red",
        "map_callout": "長崎港",
    }
    meta = write_youtube_metadata_outputs(cfg, run_paths, thumbnail_spec=thumb_spec)
    assert validate_json(meta, yt_schema) == []
    assert len(meta["title_candidates"]) == 3
    assert 5 <= len(meta["tags"]) <= 10
    assert 3 <= len(meta["hashtags"]) <= 4
    assert len(", ".join(meta["tags"])) <= 300
    assert meta["chapters"][0]["time"] == "00:00"
    assert meta["ai_disclosure"] is True
    assert "AivisSpeech" in meta["credits_summary"]["tts_engine"]

    chapters = extract_chapters(script, timings)
    assert chapters[0]["seconds"] == 0

    desc = run_paths.description_file.read_text(encoding="utf-8")
    assert len(desc) < 5000
    assert "【目次】" in desc
    assert "AI の支援" in desc
    assert "【クレジット】" in desc
    assert "阿井田 茂" in desc
    assert "Remotion" in desc

    post_txt = run_paths.youtube_post_file.read_text(encoding="utf-8")
    assert "【推奨タイトル】" in post_txt
    assert "【タグ（5〜10個・YouTube Studio貼り付け用）】" in post_txt
    assert "【ハッシュタグ】" in post_txt


def test_thumbnail_faithful_map_projection_and_municipality_highlight(tmp_path: Path) -> None:
    from src.assets.japan_geo import project_to_canvas
    from src.assets.vector_fetcher import resolve_region_polygons
    from src.stages.thumbnail_stage import build_thumbnail_props

    # 1. Municipality suffix ('長崎市') must NOT fall back to prefecture polygon ('長崎県') offline
    muni_rings, muni_src = resolve_region_polygons("長崎市", (32.5, 129.5, 33.2, 130.2), enable_network=False)
    assert muni_rings == [] and muni_src == "none"
    pref_rings, pref_src = resolve_region_polygons("長崎県", (32.5, 129.5, 33.2, 130.2), enable_network=False)
    assert pref_src == "natural_earth_japan" and len(pref_rings) >= 1

    # 2. build_thumbnail_props keeps backdrop, focus, neighbors, compare_items & region polygons on one shared frame
    cfg = load_config(load_env=False)
    run_paths = create_run(tmp_path / "runs", "nagasaki-thumb-proj", date_str="20261127")
    script = _sample_script_dict()
    script["target_place"] = "長崎市"
    script["map_center"] = {"lat": 32.7503, "lon": 129.8777, "zoom": 9}
    script["scenes"][0]["visual_spec"]["map_style"] = "relief"
    script["scenes"][0]["visual_spec"]["map_view"] = {
        "lat": 32.85,
        "lon": 129.85,
        "zoom": 9,
        "pitch": 0,
        "bearing_start": 0,
        "bearing_end": 0,
        "camera_motion": "static",
    }
    script["scenes"][0]["visual_spec"]["markers"] = [
        {"name": "長崎市", "lat": 32.7503, "lon": 129.8777, "kind": "city"}
    ]
    run_paths.maps_dir.mkdir(parents=True, exist_ok=True)
    relief_rel = "04_assets/maps/gsi_relief_z9_32_850_129_850.png"
    (run_paths.root / relief_rel).write_bytes(b"PNGDATA")
    map_data = {
        "width": 1920,
        "height": 1080,
        "map_center": {"lat": 32.85, "lon": 129.85, "zoom": 9},
        "gsi_backdrop": relief_rel,
        "islands": [],
        "scenes": {
            script["scenes"][0]["scene_id"]: {
                "map_style": "relief",
                "map_view": script["scenes"][0]["visual_spec"]["map_view"],
                "effective_zoom": 9,
                "backdrop_path": relief_rel,
                "markers": [
                    {"name": "長崎市", "kind": "city", "lat": 32.7503, "lon": 129.8777, "x": 100.0, "y": 100.0}
                ],
                "routes": [],
            }
        },
    }
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    run_paths.map_data_file.write_text(json.dumps(map_data, ensure_ascii=False), encoding="utf-8")

    mock_poly = [[(32.72, 129.82), (32.80, 129.82), (32.80, 129.92), (32.72, 129.92), (32.72, 129.82)]]
    spec = {
        "top_hook": "平地なき急斜面に",
        "bottom_impact": "なぜ40万人集中",
        "emphasis_word": "40万人",
        "badge_text": "",
        "question_mark_accent": True,
        "selected_scene_id": script["scenes"][0]["scene_id"],
        "visual_style": "illustrated_compare",
        "color_scheme": "yellow_red",
        "map_callout": "長崎市",
        "illustration_elements": {
            "motif": "compare_buildings",
            "highlight_region_name": "長崎市",
            "neighbor_labels": ["佐世保市"],
            "compare_items": [
                {"label": "出島・埋立地", "tag_text": "¥？", "lat": 32.7435, "lon": 129.8731, "highlight": True},
                {"label": "立山・急斜面", "tag_text": "¥？", "lat": 32.7565, "lon": 129.8860, "highlight": False},
            ],
        },
    }
    with patch("src.stages.thumbnail_stage.resolve_region_polygons", return_value=(mock_poly, "osm_nominatim")):
        props = build_thumbnail_props(cfg, run_paths, spec, enable_network=False)

    # The backdrop is the seamless map rendered at the thumbnail's OWN viewport (never a reused
    # scene backdrop with a different framing), so every overlay shares that projection.
    mv = props["mapView"]
    assert props["fallbackReliefBackdrop"].startswith(f"04_assets/maps/thumb_seamless_z{mv['zoom']}_")
    assert (run_paths.root / props["fallbackReliefBackdrop"]).is_file()
    assert len(props["targetRegionPolygons"]) == 1
    assert len(props["projectedCompareItems"]) == 2
    # decorative neighbour labels are only kept when they fall inside the subject framing
    assert len(props["projectedNeighborCities"]) <= 1

    exp_x, exp_y = project_to_canvas(32.7435, 129.8731, mv["lat"], mv["lon"], mv["zoom"], 1920, 1080)
    assert props["projectedCompareItems"][0]["x"] == pytest.approx(exp_x, abs=0.05)
    assert props["projectedCompareItems"][0]["y"] == pytest.approx(exp_y, abs=0.05)
    for nb in props["projectedNeighborCities"]:
        nb_x, nb_y = project_to_canvas(nb["lat"], nb["lon"], mv["lat"], mv["lon"], mv["zoom"], 1920, 1080)
        assert nb["x"] == pytest.approx(nb_x, abs=0.05) and nb["y"] == pytest.approx(nb_y, abs=0.05)


def test_earth_3d_projection_alignment_and_zoom_sync(tmp_path: Path) -> None:
    from src.assets.earth_renderer import project_earth_3d_point_to_screen, resolve_earth_3d_zoom
    from src.assets.geo_processor import build_map_data

    cfg = load_config(load_env=False)
    gsi_cfg = cfg.assets["gsi"]

    # 1. Zoom sync clamps high/low zooms consistently for Earth3D
    assert resolve_earth_3d_zoom(12, gsi_cfg) == 12
    assert resolve_earth_3d_zoom(17, gsi_cfg) == 15
    assert resolve_earth_3d_zoom(6, gsi_cfg) == 10

    # 2. CSS 3D projection center invariance and rotation/foreshortening behavior
    center_pt = project_earth_3d_point_to_screen(
        960.0,
        540.0,
        tilt_deg=52.0,
        bearing_deg=110.0,
        scale=1.25 * (2400.0 / 2560.0),
        pan_y=72.0,
    )
    assert center_pt["visible"] is True
    assert center_pt["x"] == pytest.approx(960.0, abs=0.1)
    assert center_pt["y"] > 540.0  # shifted down by panY=72 with perspective around 42%

    # With bearing=90deg, a point south of center (+Y on map) rotates toward -X (screen left)
    south_rot = project_earth_3d_point_to_screen(
        960.0,
        640.0,
        tilt_deg=35.0,
        bearing_deg=90.0,
        scale=1.0,
        pan_y=0.0,
    )
    assert south_rot["x"] < 960.0

    # 3. Shifted scene view does NOT inherit mismatched global_backdrop_rel offline
    script = _sample_script_dict()
    script["map_center"] = {"lat": 32.7503, "lon": 129.8777, "zoom": 12}
    script["scenes"][0]["visual_spec"]["map_view"]["zoom"] = 16  # clamps to 15
    script["scenes"][1]["visual_type"] = "map_standard"
    script["scenes"][1]["visual_spec"]["map_view"] = {
        "lat": 33.3698,
        "lon": 129.5532,
        "zoom": 9,
        "pitch": 0,
        "bearing_start": 0,
        "bearing_end": 0,
        "camera_motion": "static",
    }
    map_data, _ = build_map_data(
        script_data=script,
        assets_dir=tmp_path / "assets",
        gsi_config=gsi_cfg,
        enable_network_fetch=False,
    )
    assert map_data["scenes"]["s01"]["effective_zoom"] == 15
    assert map_data["scenes"]["s01"]["backdrop_path"] == ""
    assert map_data["scenes"]["s02"]["backdrop_path"] == ""
    assert "verification" in map_data


def test_geo_verifier_coordinate_snapping_and_land_water(tmp_path: Path) -> None:
    from PIL import Image
    from src.assets.geo_verifier import classify_land_water, verify_scene_markers
    from src.assets.japan_geo import latlon_to_tile, latlon_to_world_pixel

    cfg = load_config(load_env=False)
    gsi_cfg = cfg.assets["gsi"]

    # 1. City DB snapping fixes drifted city marker while preserving accurate landmark
    drifted_markers = [
        {"name": "長崎市", "kind": "city", "lat": 32.7200, "lon": 129.9300},  # ~6km drifted into bay/peninsula
        {"name": "稲佐山 333m", "kind": "mountain", "lat": 32.7525, "lon": 129.8492},
    ]
    with patch("src.assets.geo_verifier.geocode_japan_place", return_value=None):
        verified, diag = verify_scene_markers(
            drifted_markers,
            scene_id="S01",
            view_lat=32.7503,
            view_lon=129.8777,
            eff_z=12,
            target_place="長崎市",
            gsi_config=gsi_cfg,
            tile_cache_dir=None,
            vector_cache_dir=None,
            enable_network=False,
        )
    assert diag["snapped_count"] == 1
    assert verified[0]["coord_status"] == "snapped_japan_cities_db"
    assert verified[0]["lat"] == pytest.approx(32.7503, abs=1e-4)
    assert verified[0]["lon"] == pytest.approx(129.8777, abs=1e-4)
    assert verified[1]["coord_status"] == "verified"

    # 2. Land/water classification via cached GSI pale tile (blue sea vs warm land)
    cache_dir = tmp_path / "tile_cache"
    lat, lon, zoom = 32.7503, 129.8777, 12
    wx, wy = latlon_to_world_pixel(lat, lon, zoom)
    tx, ty = latlon_to_tile(lat, lon, zoom)
    px_x, px_y = int(wx) % 256, int(wy) % 256
    tile_path = cache_dir / "pale" / str(zoom) / str(tx) / f"{ty}.png"
    tile_path.parent.mkdir(parents=True, exist_ok=True)
    # Paint entire tile water-blue, then paint a 10x10 land patch around (px_x, px_y)
    tile_img = Image.new("RGBA", (256, 256), (170, 204, 240, 255))
    for dy in range(-5, 6):
        for dx in range(-5, 6):
            sx = min(255, max(0, px_x + dx))
            sy = min(255, max(0, px_y + dy))
            tile_img.putpixel((sx, sy), (242, 239, 233, 255))
    tile_img.save(tile_path, format="PNG")

    assert classify_land_water(lat, lon, zoom, gsi_cfg, cache_dir, enable_network=False) == "land"

    # 3. Script quality gate rejects out-of-Japan coordinates
    bad_script = _sample_script_dict()
    bad_script["scenes"][0]["visual_spec"]["markers"][0]["lat"] = 10.0
    errors = validate_script_quality(bad_script, cfg, target_minutes=2.0)
    assert any("outside Japan" in e for e in errors)


def test_simplified_youtube_description_credits_tags_and_metadata(tmp_path: Path) -> None:
    from src.assets.description_builder import select_key_sources
    from src.assets.youtube_metadata import write_youtube_metadata_outputs

    cfg = load_config(load_env=False)
    yt_schema = cfg.resolve_path(cfg.schemas["youtube_metadata"])
    run_paths = create_run(tmp_path / "runs", "nagasaki-clean-meta", date_str="20261127")

    script = _sample_script_dict()
    script["target_place"] = "長崎市"
    plan = {
        "theme": {
            "title": "なぜ平地がほぼない急斜面に40万人？ 長崎市",
            "theme_slug": "nagasaki-clean-meta",
            "region": "九州地方（長崎県）",
            "target_place": "長崎市",
            "core_question": "なぜ平地の少ない急斜面の入江に40万都市が生まれたのか？",
            "hook_paradox": "既成市街地の約43%が傾斜10度以上の急斜面でありながら、約40万人が暮らす長崎市。",
            "yardstick_rule": "現長崎市域の国勢調査人口",
        },
        "primary_sources": [
            {
                "title": "国勢調査 時系列人口統計（1920年〜2025年）",
                "publisher_or_institution": "総務省統計局（e-Stat）",
                "year": "1920-2025",
                "category": "statistics",
                "url": "https://www.e-stat.go.jp/",
                "notes": "人口比較データ",
            },
            {
                "title": "長崎市史（地誌編・通交貿易編）",
                "publisher_or_institution": "長崎市役所",
                "year": "1923-1938",
                "category": "local_history",
                "url": "https://dl.ndl.go.jp/",
                "notes": "公式市史",
            },
        ],
    }
    sources = {
        "generated_at": "2026-11-27T00:00:00+09:00",
        "video_title": plan["theme"]["title"],
        "target_place": "長崎市",
        "sources": [
            {
                "source_id": "SRC-001",
                "category": "statistics",
                "title": "国勢調査 時系列人口統計（1920年〜2025年）",
                "publisher_or_institution": "総務省統計局（e-Stat）",
                "year": "1920-2025",
                "url": "https://www.e-stat.go.jp/",
                "license": "政府標準利用規約",
                "retrieved_at": "2026-11-27",
                "scene_ids": ["s01"],
                "local_path": "",
                "notes": "主要人口統計",
            },
            {
                "source_id": "SRC-002",
                "category": "statistics",
                "title": "国勢調査 2020年・2025年 長崎県市区町村別人口",
                "publisher_or_institution": "総務省統計局（e-Stat）",
                "year": "2025",
                "url": "https://www.e-stat.go.jp/",
                "license": "一次資料参照",
                "retrieved_at": "2026-11-27",
                "scene_ids": ["s02"],
                "local_path": "",
                "notes": "",
            },
            {
                "source_id": "SRC-003",
                "category": "local_history",
                "title": "長崎市史（地誌編・通交貿易編）",
                "publisher_or_institution": "長崎市役所",
                "year": "1923-1938",
                "url": "https://dl.ndl.go.jp/",
                "license": "一次資料参照",
                "retrieved_at": "2026-11-27",
                "scene_ids": ["s02"],
                "local_path": "",
                "notes": "",
            },
            {
                "source_id": "SRC-004",
                "category": "local_history",
                "title": "長崎市史（通交貿易編）",
                "publisher_or_institution": "長崎市役所（国立国会図書館デジタルコレクション所蔵）",
                "year": "1923-1938",
                "url": "https://dl.ndl.go.jp/",
                "license": "一次資料参照",
                "retrieved_at": "2026-11-27",
                "scene_ids": ["s03"],
                "local_path": "",
                "notes": "",
            },
            {
                "source_id": "SRC-005",
                "category": "modern_map",
                "title": "国土地理院 地理院タイル（色別標高図 / relief）",
                "publisher_or_institution": "国土交通省 国土地理院",
                "year": "",
                "url": "https://maps.gsi.go.jp/development/ichiran.html",
                "license": "国土地理院コンテンツ利用規約",
                "retrieved_at": "2026-11-27",
                "scene_ids": ["s01"],
                "local_path": "",
                "notes": "",
            },
        ],
    }

    selected = select_key_sources(sources, plan, max_items=8)
    # Near-duplicate 長崎市史 entries merge cleanly
    assert sum(1 for s in selected if "長崎市史" in s["title"]) == 1

    run_paths.plan_file.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    run_paths.sources_file.write_text(json.dumps(sources, ensure_ascii=False), encoding="utf-8")

    meta = write_youtube_metadata_outputs(cfg, run_paths)
    assert validate_json(meta, yt_schema) == []
    assert 5 <= len(meta["tags"]) <= 10
    assert all("（" not in t and "三つの手がかり" not in t for t in meta["tags"])
    assert 3 <= len(meta["hashtags"]) <= 4
    assert all(h.startswith("#") for h in meta["hashtags"])
    assert "九州地方（長崎県）" not in meta["title_candidates"][2]

    desc = meta["description"]
    assert len(desc) < 2500
    for required_fragment in (
        "AI の支援",
        "合成音声",
        "調査時点",
        "コメント欄",
        "【目次】",
        "【主な出典】",
        "【クレジット】",
        "・声：",
        "・地図：",
        "・写真：",
        "・肖像・資料画像：",
        "・イラスト：",
        "・サムネイル：",
    ):
        assert required_fragment in desc
    assert desc.index("【目次】") < desc.index("※ 本動画の台本作成には")
    assert desc.index("※ 内容に誤りや不足") < desc.index("【主な出典】") < desc.index("【クレジット】")


def test_earth_3d_label_stability_across_camera_motions(tmp_path: Path) -> None:
    import shutil

    cfg = load_config(load_env=False)
    remotion_dir = cfg.resolve_path("remotion")
    tsc_cmd = remotion_dir / "node_modules" / ".bin" / "tsc.cmd"
    if not tsc_cmd.exists():
        tsc_cmd = remotion_dir / "node_modules" / ".bin" / "tsc"
    node_exe = shutil.which("node")
    if not tsc_cmd.exists() or not node_exe:
        pytest.skip("Node/tsc unavailable for Remotion label stability verification")

    out_js_dir = tmp_path / "js_out"
    comp = subprocess.run(
        [
            str(tsc_cmd),
            str(remotion_dir / "src" / "utils" / "earthProjection.ts"),
            str(remotion_dir / "src" / "utils" / "layout.ts"),
            "--target",
            "ES2022",
            "--module",
            "commonjs",
            "--moduleResolution",
            "node",
            "--esModuleInterop",
            "--skipLibCheck",
            "--outDir",
            str(out_js_dir),
        ],
        cwd=str(remotion_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert comp.returncode == 0, f"tsc failed: {comp.stdout}\n{comp.stderr}"

    (tmp_path / "package.json").write_text('{"type": "commonjs"}\n', encoding="utf-8")
    (out_js_dir / "package.json").write_text('{"type": "commonjs"}\n', encoding="utf-8")
    probe_js = tmp_path / "check_3d_labels.js"
    probe_js.write_text(
        """
const assert = require("assert");
const path = require("path");
const {
  planStableEarth3DMarkerOffsets,
  solveStableEarth3DLabels,
} = require(path.join(process.argv[2], "utils", "earthProjection.js"));

const markers = [
  { name: "旭川中心部", kind: "city", x: 960, y: 540 },
  { name: "神居古潭", kind: "peak", x: 760, y: 510 },
  { name: "大雪山旭岳", kind: "mountain", x: 1180, y: 600 },
  { name: "石狩川合流点", kind: "port", x: 930, y: 470 },
];
const obstacles = [
  { x: 36, y: 20, w: 1120, h: 196 },
  { x: 1320, y: 24, w: 560, h: 210 },
];
const bounds = { x: 84, y: 152, w: 1752, h: 686 };

for (const motion of ["fly_in", "orbit", "zoom_out", "pan", "static"]) {
  const view = {
    lat: 43.77,
    lon: 142.36,
    zoom: 10,
    pitch: 52,
    bearing_start: -24,
    bearing_end: 24,
    camera_motion: motion,
  };
  const planned = planStableEarth3DMarkerOffsets({
    markers,
    durationFrames: 120,
    view,
    hasEarthTex: true,
    earthTextureSize: 2560,
    obstacles,
    bounds,
  });
  assert.strictEqual(planned.length, markers.length);

  let prevBoxes = null;
  let maxJump = 0;
  for (let f = 0; f <= 120; f++) {
    const solved = solveStableEarth3DLabels({
      frame: f,
      durationFrames: 120,
      markers,
      plannedOffsets: planned,
      view,
      hasEarthTex: true,
      earthTextureSize: 2560,
      obstacles,
      bounds,
    });
    assert.strictEqual(solved.length, markers.length);
    for (let i = 0; i < solved.length; i++) {
      const b = solved[i].box;
      assert(b.x >= bounds.x - 0.2 && b.x + b.w <= bounds.x + bounds.w + 0.2, `X out of bounds on ${motion} f=${f}`);
      assert(b.y >= bounds.y - 0.2 && b.y + b.h <= bounds.y + bounds.h + 0.2, `Y out of bounds on ${motion} f=${f}`);
      for (let j = i + 1; j < solved.length; j++) {
        const b2 = solved[j].box;
        const overlaps = !(
          b.x + b.w <= b2.x ||
          b2.x + b2.w <= b.x ||
          b.y + b.h <= b2.y ||
          b2.y + b2.h <= b.y
        );
        assert(!overlaps, `Overlap on ${motion} f=${f} between ${i} and ${j}`);
      }
      if (prevBoxes) {
        const jump = Math.hypot(b.x - prevBoxes[i].x, b.y - prevBoxes[i].y);
        if (jump > maxJump) maxJump = jump;
      }
    }
    prevBoxes = solved.map((s) => s.box);
  }
  assert(maxJump < 18, `Excessive frame-to-frame label jump (${maxJump}) for ${motion}`);
}
console.log("3D_LABELS_OK");
""",
        encoding="utf-8",
    )
    import os

    node_env = os.environ.copy()
    node_env["NODE_PATH"] = str(remotion_dir / "node_modules")
    run_node = subprocess.run(
        [node_exe, str(probe_js), str(out_js_dir)],
        cwd=str(remotion_dir),
        env=node_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run_node.returncode == 0, f"3D label probe failed: {run_node.stdout}\n{run_node.stderr}"
    assert "3D_LABELS_OK" in run_node.stdout


def test_regional_choropleth_scope_crop_and_schema(tmp_path: Path) -> None:
    from src.assets.geo_processor import build_map_data
    from src.assets.japan_geo import (
        JAPAN_REGION_PREFECTURES,
        project_prefectures_for_choropleth,
        resolve_choropleth_scope,
    )

    # 1. Scope inference & Okinawa inset defaults
    scope_tohoku, focus_tohoku, label_tohoku, ok_tohoku = resolve_choropleth_scope(
        region_name="東北地方"
    )
    assert scope_tohoku == "region"
    assert focus_tohoku == set(JAPAN_REGION_PREFECTURES["tohoku"][1])
    assert label_tohoku == "東北地方"
    assert ok_tohoku is False

    scope_kyushu, focus_kyushu, label_kyushu, ok_kyushu = resolve_choropleth_scope(
        scope="region", region_name="九州"
    )
    assert scope_kyushu == "region"
    assert len(focus_kyushu) == 7
    assert "福岡県" in focus_kyushu and "鹿児島県" in focus_kyushu
    assert ok_kyushu is False

    # 2. Projected Tohoku region is cropped & magnified inside central corridor without Okinawa inset
    japan_prefs = project_prefectures_for_choropleth(1920, 1080)
    tohoku_prefs = project_prefectures_for_choropleth(
        1920,
        1080,
        scope="region",
        region_name="東北",
        show_context_prefectures=True,
    )
    assert all(not p["is_okinawa"] for p in tohoku_prefs)
    in_scope = [p for p in tohoku_prefs if p["in_scope"]]
    assert len(in_scope) == 6
    assert any(not p["in_scope"] for p in tohoku_prefs)  # Neighboring context prefectures included

    # Compare Y span of Tohoku in nationwide vs regional mode (regional should be substantially magnified)
    jp_miyagi = next(p for p in japan_prefs if p["name"] == "宮城県")
    rg_miyagi = next(p for p in tohoku_prefs if p["name"] == "宮城県")
    jp_span = max(pt[1] for pt in jp_miyagi["polygons"][0]) - min(pt[1] for pt in jp_miyagi["polygons"][0])
    rg_span = max(pt[1] for pt in rg_miyagi["polygons"][0]) - min(pt[1] for pt in rg_miyagi["polygons"][0])
    assert rg_span > jp_span * 1.8

    # 3. Schema & build_map_data integration for regional choropleth
    cfg = load_config(load_env=False)
    script = _sample_script_dict()
    script["scenes"].append(
        {
            "scene_id": "s_tohoku_choro",
            "chapter_no": 2,
            "chapter_title": "東北主要県の比較",
            "show_chapter_card": False,
            "chapter_subtitle": "",
            "narration": "東北地方6県の人口を比較してみましょう。",
            "subtitle_lines": ["東北地方6県の人口を比較してみましょう。"],
            "highlight_tokens": ["宮城県", "福島県"],
            "visual_type": "map_choropleth",
            "visual_spec": _make_visual_spec(
                headline="東北6県の人口分布",
                map_style="choropleth_grid",
                map_view={
                    "lat": 39.2,
                    "lon": 140.8,
                    "zoom": 7,
                    "pitch": 0,
                    "bearing_start": 0,
                    "bearing_end": 0,
                    "camera_motion": "static",
                },
                map_overlay={
                    "eyebrow": "TOHOKU COMPARISON",
                    "choropleth_data": {
                        "unit": "万人",
                        "value_label": "人口",
                        "scope": "region",
                        "region_name": "東北地方",
                        "scope_label": "東北6県",
                        "show_context_prefectures": True,
                        "show_okinawa_inset": False,
                        "items": [
                            {"prefecture": "宮城", "value": 230, "rank": 1, "note": "仙台都市圏", "highlight": True},
                            {"prefecture": "福島", "value": 183, "rank": 2, "note": "郡山・いわき", "highlight": True},
                            {"prefecture": "青森", "value": 124, "highlight": False},
                            {"prefecture": "岩手", "value": 121, "highlight": False},
                            {"prefecture": "山形", "value": 107, "highlight": False},
                            {"prefecture": "秋田", "value": 96, "rank": 6, "note": "減少顕著", "highlight": True},
                        ],
                    },
                },
            ),
        }
    )
    assert validate_json(script, cfg.resolve_path(cfg.schemas["script"])) == []

    map_data, _ = build_map_data(
        script_data=script,
        assets_dir=tmp_path / "assets",
        gsi_config=cfg.assets["gsi"],
        enable_network_fetch=False,
    )
    choro = map_data["scenes"]["s_tohoku_choro"]["choropleth"]
    assert choro["scope"] == "region"
    assert choro["scope_label"] == "東北6県"
    assert choro["show_okinawa_inset"] is False
    assert choro["min_value"] == 96.0 and choro["max_value"] == 230.0
    assert choro["map_bounds"]["w"] > 100 and choro["map_bounds"]["h"] > 100


def test_municipality_and_multi_municipality_outlining(tmp_path: Path) -> None:
    from src.assets.geo_processor import build_map_data
    from src.assets.municipality_geo import (
        extract_municipality_polygons_from_geojson,
        parse_japanese_admin_name,
    )
    from src.assets.vector_fetcher import resolve_region_polygons

    # 1. Admin name parsing handles prefecture + city + designated-city ward + county
    p1 = parse_japanese_admin_name("新潟県長岡市")
    assert p1["admin_level"] == "municipality"
    assert p1["prefecture"] == "新潟県"
    assert p1["pref_code"] == "15"
    assert p1["municipality"] == "長岡市"

    p2 = parse_japanese_admin_name("新潟市中央区", prefecture_hint="新潟県")
    assert p2["admin_level"] == "municipality"
    assert p2["city"] == "新潟市"
    assert p2["ward"] == "中央区"

    p3 = parse_japanese_admin_name("福島県双葉郡浪江町")
    assert p3["admin_level"] == "municipality"
    assert p3["pref_code"] == "07"
    assert p3["municipality"] == "浪江町"

    # 2. Local N03 GeoJSON fixture supports single municipality, ward, full designated city & multi-municipality
    n03_dir = tmp_path / "n03"
    n03_dir.mkdir(parents=True)
    n03_sample = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"N03_001": "新潟県", "N03_003": "", "N03_004": "長岡市", "N03_007": "15202"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[138.80, 37.42], [138.90, 37.42], [138.90, 37.50], [138.80, 37.50], [138.80, 37.42]]],
                },
            },
            {
                "type": "Feature",
                "properties": {"N03_001": "新潟県", "N03_003": "新潟市", "N03_004": "中央区", "N03_007": "15103"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[139.02, 37.90], [139.07, 37.90], [139.07, 37.93], [139.02, 37.93], [139.02, 37.90]]],
                },
            },
            {
                "type": "Feature",
                "properties": {"N03_001": "新潟県", "N03_003": "新潟市", "N03_004": "西区", "N03_007": "15107"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[138.92, 37.84], [139.00, 37.84], [139.00, 37.89], [138.92, 37.89], [138.92, 37.84]]],
                },
            },
        ],
    }
    (n03_dir / "N03-21_15_210101.json").write_text(json.dumps(n03_sample, ensure_ascii=False), encoding="utf-8")

    # Designated city aggregates its ward polygons when queried at city level
    niigata_city_rings = extract_municipality_polygons_from_geojson(n03_sample, "新潟市", prefecture_name="新潟県")
    assert len(niigata_city_rings) == 2

    # resolve_region_polygons uses local N03 cache even offline
    nagaoka_rings, src_nagaoka = resolve_region_polygons(
        "長岡市",
        (37.2, 138.5, 38.1, 139.2),
        enable_network=False,
        prefecture_hint="新潟県",
        n03_dir=n03_dir,
    )
    assert src_nagaoka == "mlit_n03"
    assert len(nagaoka_rings) == 1 and len(nagaoka_rings[0]) == 5

    # build_map_data handles multi-municipality highlight (N03 + approximate fallback when N03 unavailable)
    cfg = load_config(load_env=False)
    gsi_cfg = dict(cfg.assets["gsi"])
    gsi_cfg["municipality_geojson_dir"] = str(n03_dir)
    gsi_cfg["vector_cache_dir"] = str(tmp_path / "vec_cache")

    script = _sample_script_dict()
    script["scenes"].append(
        {
            "scene_id": "s_multi_muni",
            "chapter_no": 1,
            "chapter_title": "対象自治体の境界",
            "show_chapter_card": False,
            "chapter_subtitle": "",
            "narration": "長岡市、新潟市中央区、そして小千谷市を地図上で確認します。",
            "subtitle_lines": ["複数の自治体を地図上で枠取りします。"],
            "highlight_tokens": ["長岡市", "新潟市中央区"],
            "visual_type": "map_coastline_glow",
            "visual_spec": _make_visual_spec(
                headline="複数自治体の枠取り表示",
                map_style="satellite_dark",
                map_view={
                    "lat": 37.65,
                    "lon": 138.92,
                    "zoom": 9,
                    "pitch": 0,
                    "bearing_start": 0,
                    "bearing_end": 0,
                    "camera_motion": "static",
                },
                map_overlay={
                    "highlight_regions": [
                        {
                            "name": "新潟県長岡市",
                            "style": "coral_contour",
                            "label": "長岡市",
                            "show_label": True,
                        },
                        {
                            "name": "新潟市中央区",
                            "prefecture": "新潟県",
                            "admin_level": "municipality",
                            "style": "blue_contour",
                            "label": "新潟市中央区",
                            "show_label": True,
                        },
                        {
                            "name": "小千谷市",
                            "prefecture": "新潟県",
                            "admin_level": "municipality",
                            "lat": 37.3142,
                            "lon": 138.7981,
                            "style": "dashed_outline",
                            "label": "小千谷市",
                            "show_label": True,
                        },
                    ]
                },
            ),
        }
    )
    assert validate_json(script, cfg.resolve_path(cfg.schemas["script"])) == []

    map_data, geo_sources = build_map_data(
        script_data=script,
        assets_dir=tmp_path / "assets",
        gsi_config=gsi_cfg,
        enable_network_fetch=False,
    )
    regs = map_data["scenes"]["s_multi_muni"]["regions"]
    assert len(regs) == 3
    assert regs[0]["geometry_source"] == "mlit_n03" and regs[0]["is_approximate"] is False
    assert regs[1]["geometry_source"] == "mlit_n03" and regs[1]["show_label"] is True
    assert regs[2]["geometry_source"] == "approximate_fallback" and regs[2]["is_approximate"] is True
    assert any(gs.get("layer") == "mlit_n03" for gs in geo_sources)


def test_forbidden_channel_phrase_validation_and_clean_endings() -> None:
    from src.assets.youtube_metadata import build_youtube_metadata
    from src.stages.plan_stage import validate_plan_quality

    cfg = load_config(load_env=False)

    # 1. Script quality gate rejects forbidden phrases in narration, subtitles, title, headline
    for bad_phrase in (
        "それが、この土地の理由です。",
        "それがこの土地の理由です。",
        "この土地の理由を探ります。",
        "土地の理由チャンネル",
        "@tochinoriyuu",
    ):
        bad_script = _sample_script_dict()
        bad_script["scenes"][-1]["narration"] = bad_phrase
        errors = validate_script_quality(bad_script, cfg, target_minutes=2.0)
        assert any("forbidden channel phrase" in e for e in errors), f"Failed to catch: {bad_phrase}"

    bad_title_script = _sample_script_dict()
    bad_title_script["video_title"] = "旭川【土地の理由】"
    assert any("video_title" in e for e in validate_script_quality(bad_title_script, cfg, target_minutes=2.0))

    # 2. Plan quality gate rejects forbidden phrases too
    bad_plan = {
        "theme": {
            "title": "なぜ旭川に31万人？ 土地の理由",
            "core_question": "なぜ人が集まったのか",
            "hook_paradox": "極寒の盆地",
            "yardstick_rule": "現市域人口",
        },
        "chapters": [
            {"title": "第1章", "hypothesis_to_test": "地形の制約", "bridge_question": "次は歴史へ"}
        ],
    }
    plan_errs = validate_plan_quality(bad_plan)
    assert len(plan_errs) >= 1

    # 3. Clean natural ending passes quality check (no forbidden errors)
    clean_script = _sample_script_dict()
    clean_errs = validate_script_quality(clean_script, cfg, target_minutes=2.0)
    assert not any("forbidden channel phrase" in e for e in clean_errs)

    # 4. Metadata & Remotion MainVideo.tsx do not emit "土地の理由"
    run_paths = RunPaths(run_id="20261128_test", root=Path("."))
    meta = build_youtube_metadata(
        run_paths=run_paths,
        plan_data=None,
        script_data=clean_script,
        timings_data=None,
        sources_data={"sources": []},
        credits_data=None,
        thumbnail_spec={
            "top_hook": "なぜ盆地に",
            "bottom_impact": "旭川31万人",
            "emphasis_word": "31万人",
            "badge_text": "内陸都市",
            "question_mark_accent": True,
            "selected_scene_id": "s01",
            "visual_style": "satellite_hook",
            "color_scheme": "yellow_red",
            "map_callout": "旭川",
        },
        cfg=cfg,
    )
    assert all("土地の理由" not in t for t in meta["title_candidates"])
    assert "土地の理由" not in meta["tags"]
    assert "#土地の理由" not in meta["hashtags"]

    main_video_tsx = cfg.resolve_path("remotion/src/MainVideo.tsx").read_text(encoding="utf-8")
    assert "土地の理由" not in main_video_tsx


def test_bgm_mood_scoring_loudness_and_eight_se_variations(tmp_path: Path) -> None:
    import io
    import wave

    from src.assets.audio_fetcher import (
        fetch_audio_assets,
        search_wikimedia_audio,
        synthesize_bright_bgm_wav,
        synthesize_se_wav,
    )

    cfg = load_config(load_env=False)
    mix_cfg = cfg.assets["audio"]["mix"]
    assert float(mix_cfg["bgm_volume"]) >= 0.20
    # narration is finished to -16.5 dBFS speech RMS (tts.finish); ducked BGM follows (~-1.5 dB)
    assert 0.09 <= float(mix_cfg["bgm_ducked_volume"]) <= 0.13

    # 1. Mood scoring rejects sad/horror/vocal tracks and picks brighter upbeat track even if indexed later
    wiki_payload = {
        "query": {
            "pages": {
                "1": {
                    "index": 1,
                    "title": "File:Sad_Funeral_Requiem.wav",
                    "imageinfo": [
                        {
                            "mediatype": "AUDIO",
                            "mime": "audio/wav",
                            "duration": 45.0,
                            "url": "https://upload.wikimedia.org/test/sad.wav",
                            "descriptionurl": "https://commons.wikimedia.org/wiki/File:Sad_Funeral_Requiem.wav",
                            "extmetadata": {
                                "LicenseShortName": {"value": "CC0"},
                                "Artist": {"value": "Anon"},
                            },
                        }
                    ],
                },
                "2": {
                    "index": 2,
                    "title": "File:Neutral_Background_Loop.wav",
                    "imageinfo": [
                        {
                            "mediatype": "AUDIO",
                            "mime": "audio/wav",
                            "duration": 45.0,
                            "url": "https://upload.wikimedia.org/test/neutral.wav",
                            "descriptionurl": "https://commons.wikimedia.org/wiki/File:Neutral_Background_Loop.wav",
                            "extmetadata": {
                                "LicenseShortName": {"value": "CC0"},
                                "Artist": {"value": "Anon"},
                            },
                        }
                    ],
                },
                "3": {
                    "index": 3,
                    "title": "File:Bright_Upbeat_Acoustic_Marimba_Documentary.wav",
                    "imageinfo": [
                        {
                            "mediatype": "AUDIO",
                            "mime": "audio/wav",
                            "duration": 50.0,
                            "url": "https://upload.wikimedia.org/test/bright_upbeat.wav",
                            "descriptionurl": "https://commons.wikimedia.org/wiki/File:Bright_Upbeat_Acoustic_Marimba_Documentary.wav",
                            "extmetadata": {
                                "LicenseShortName": {"value": "CC BY 4.0"},
                                "Artist": {"value": "Bright Studio"},
                                "ImageDescription": {"value": "Cheerful uplifting instrumental"},
                            },
                        }
                    ],
                },
            }
        }
    }

    class DummyResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return wiki_payload

    with patch("src.assets.audio_fetcher.requests.get", return_value=DummyResp()):
        hit = search_wikimedia_audio(
            query="upbeat bright documentary",
            api_url="https://commons.wikimedia.org/w/api.php",
            user_agent="MapVideoStudio/1.0",
            allowed_licenses=["Public domain", "CC0", "CC BY"],
            min_duration_sec=25.0,
        )
    assert hit is not None
    assert hit["title"] == "Bright_Upbeat_Acoustic_Marimba_Documentary.wav"

    # 2. Procedural bright BGM has fuller normalized loudness (> 0.45 peak) and 8 distinct SE WAVs synthesize cleanly
    bgm_wav = tmp_path / "bgm.wav"
    bgm_dur = synthesize_bright_bgm_wav(bgm_wav, duration_sec=4.0)
    assert bgm_dur == pytest.approx(4.0, abs=0.05)
    with wave.open(str(bgm_wav), "rb") as wf:
        frames = wf.readframes(wf.getnframes())
    import struct

    samples = struct.unpack(f"<{len(frames) // 2}h", frames)
    peak_norm = max(abs(s) for s in samples) / 32767.0
    assert peak_norm >= 0.45

    se_bytes: dict[str, bytes] = {}
    all_se_cues = (
        "chapter",
        "page_turn",
        "zoom",
        "map_pan",
        "map_reveal",
        "chart",
        "counter_tick",
        "card_pop",
        "emphasis",
        "conclusion",
        "document",
        "timeline",
    )
    for cue in all_se_cues:
        se_path = tmp_path / f"se_{cue}.wav"
        dur = synthesize_se_wav(se_path, cue_type=cue)
        assert dur > 0.15
        assert measure_audio_duration(se_path) > 0.15
        se_bytes[cue] = se_path.read_bytes()
    assert len(set(se_bytes.values())) == 12  # All 12 SE cues are acoustically distinct

    # 3. fetch_audio_assets returns 13 records (bgm + 12 SE roles) in shared dir and passes credits schema
    records = fetch_audio_assets(
        None,
        cfg.assets,
        shared_audio_dir=tmp_path / "shared_audio_all",
        enable_network_fetch=False,
    )
    assert len(records) == 13
    credits = {"generated_at": "2026-11-28T00:00:00+09:00", "images": [], "geo_sources": [], "audio": records}
    assert validate_json(credits, cfg.resolve_path(cfg.schemas["credits"])) == []


def test_coastline_gating_blank_map_and_arrow_label_avoidance(tmp_path: Path) -> None:
    from src.assets.geo_processor import build_map_data

    cfg = load_config(load_env=False)
    script = _sample_script_dict()
    # Add two vector/coastline scenes: one WITHOUT show_coastline_highlight, one WITH it
    script["scenes"].extend(
        [
            {
                "scene_id": "s_inland_no_coast",
                "chapter_no": 1,
                "chapter_title": "内陸盆地の地図",
                "show_chapter_card": False,
                "chapter_subtitle": "",
                "narration": "内陸盆地では海岸線ラインを出しません。",
                "subtitle_lines": ["内陸盆地では海岸線ラインを出しません。"],
                "highlight_tokens": ["内陸盆地"],
                "visual_type": "map_coastline_glow",
                "visual_spec": _make_visual_spec(
                    headline="内陸盆地テスト",
                    map_style="blank",
                    routes=[
                        {
                            "label": "不要な海岸線",
                            "kind": "coastline",
                            "mode_label": "",
                            "waypoints": [{"lat": 37.5, "lon": 137.0}, {"lat": 38.0, "lon": 139.0}],
                        }
                    ],
                ),
            },
            {
                "scene_id": "s_port_with_coast",
                "chapter_no": 2,
                "chapter_title": "港湾と海岸線",
                "show_chapter_card": False,
                "chapter_subtitle": "",
                "narration": "港湾の発展を海岸線とともに見ます。",
                "subtitle_lines": ["港湾の発展を海岸線とともに見ます。"],
                "highlight_tokens": ["港湾"],
                "visual_type": "map_coastline_glow",
                "visual_spec": _make_visual_spec(
                    headline="港湾の海岸線",
                    map_style="satellite_dark",
                    routes=[
                        {
                            "label": "日本海側海岸線",
                            "kind": "coastline",
                            "mode_label": "",
                            "waypoints": [{"lat": 34.4, "lon": 131.4}, {"lat": 37.5, "lon": 137.0}],
                        }
                    ],
                    map_overlay={"show_coastline_highlight": True},
                ),
            },
        ]
    )

    # Validation rejects kind='coastline' when show_coastline_highlight is omitted
    q_errors = validate_script_quality(script, cfg, target_minutes=2.0)
    assert any("s_inland_no_coast" in e and "show_coastline_highlight" in e for e in q_errors)

    # geo_processor strips unflagged coastline routes and provides smooth land polygons instead of coarse islands
    map_data, _ = build_map_data(
        script_data=script,
        assets_dir=tmp_path / "assets",
        gsi_config=cfg.assets["gsi"],
        enable_network_fetch=False,
    )
    assert map_data["islands"] == []
    assert map_data["scenes"]["s_inland_no_coast"]["show_coastline_highlight"] is False
    assert map_data["scenes"]["s_inland_no_coast"]["routes"] == []
    assert len(map_data["scenes"]["s_inland_no_coast"].get("smooth_land_polygons") or []) > 0
    assert map_data["scenes"]["s_port_with_coast"]["show_coastline_highlight"] is True
    assert len(map_data["scenes"]["s_port_with_coast"]["routes"]) == 1

    # MapLayer.tsx must not contain the old jagged showCoarseCoastline polygon renderer
    map_layer_tsx = cfg.resolve_path("remotion/src/components/MapLayer.tsx").read_text(encoding="utf-8")
    assert "showCoarseCoastline" not in map_layer_tsx
    assert "smoothLandPolygons" in map_layer_tsx


def test_bright_illustrated_thumbnail_default_and_offline_map(tmp_path: Path) -> None:
    from PIL import Image
    from src.stages.thumbnail_stage import (
        build_fallback_thumbnail_spec,
        build_thumbnail_props,
        generate_thumbnail_spec,
    )

    cfg = load_config(load_env=False)
    run_paths = create_run(tmp_path / "runs", "thumb-bright", date_str="20261128")
    script = _sample_script_dict()
    plan = {
        "theme": {
            "title": "地形が極端すぎる日本の都市7選！ 地図で見える共通点",
            "theme_slug": "extreme-cities-7",
            "region": "全国",
            "target_place": "日本の都市7選",
            "core_question": "なぜ極端な地形に大都市が？",
            "hook_paradox": "危険や不便を抱えながら栄えた7都市",
            "yardstick_rule": "人口10万人以上・地形制約指標",
            "format_type": "multi_city_list",
            "featured_places": ["旭川市", "新潟市", "長崎市", "金沢市", "甲府市", "松本市", "青森市"],
        }
    }
    run_paths.plan_file.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    run_paths.map_data_file.write_text(
        json.dumps({"width": 1920, "height": 1080, "map_center": script["map_center"], "gsi_backdrop": "", "islands": [], "scenes": {}}, ensure_ascii=False),
        encoding="utf-8",
    )

    fb = build_fallback_thumbnail_spec(plan, script, None)
    assert fb["visual_style"] in {"illustrated_map", "illustrated_compare"}
    assert fb["badge_text"] == "7選"
    assert fb["illustration_elements"]["motif"] == "compare_buildings"
    assert validate_json(fb, cfg.resolve_path(cfg.schemas["thumbnail"])) == []

    # Even if agy outputs satellite_hook, prefer_illustrated converts it to bright illustrated style
    def fake_exec(cmd: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps(
                {
                    "structured_output": {
                        "variants": [
                            {
                                "variant_id": "v1",
                                "concept": "map_focus",
                                "top_hook": "地形がヤバすぎる",
                                "bottom_impact": "日本の都市7選",
                                "emphasis_word": "7選",
                                "badge_text": "7選",
                                "question_mark_accent": False,
                                "selected_scene_id": "s01",
                                "visual_style": "satellite_hook",
                                "color_scheme": "yellow_red",
                                "map_callout": "旭川・長崎",
                            },
                            {
                                "variant_id": "v2",
                                "concept": "illustration_compare",
                                "top_hook": "極端な地形なのに",
                                "bottom_impact": "なぜ大都市？",
                                "emphasis_word": "大都市",
                                "badge_text": "7選",
                                "question_mark_accent": True,
                                "selected_scene_id": "s01",
                                "visual_style": "illustrated_compare",
                                "color_scheme": "yellow_red",
                                "map_callout": "旭川",
                            },
                        ],
                        "recommended_index": 0,
                    }
                }
            ),
            stderr="",
        )

    runner = AgyRunner(cfg, executor=fake_exec, agy_executable="agy-mock")
    gen = generate_thumbnail_spec(cfg, run_paths, offline=False, force=True, agy_runner=runner)
    assert gen["visual_style"] in {"illustrated_map", "illustrated_compare"}
    assert gen.get("illustration_elements")

    props = build_thumbnail_props(cfg, run_paths, gen, enable_network=False)
    assert props["fallbackReliefBackdrop"].startswith("04_assets/maps/thumb_seamless_")
    bg_path = run_paths.root / props["fallbackReliefBackdrop"]
    assert bg_path.is_file()
    with Image.open(bg_path) as im:
        assert im.size == (1920, 1080)


def test_intro_lead_in_subtitle_sync_and_shared_bgm_staging(tmp_path: Path) -> None:
    import wave
    from src.remote_render import collect_remote_render_files
    from src.stages.render_stage import stage_assets_for_remotion
    from tts.subtitle_sync import align_subtitles_to_audio, detect_wav_speech_envelope

    cfg = load_config(load_env=False)
    run_paths = create_run(tmp_path / "runs", "sync-leadin-test", date_str="20261128")
    script = _sample_script_dict()
    script["scenes"].append(
        {
            "scene_id": "s02",
            "chapter_no": 1,
            "chapter_title": "第1章 地形の確認",
            "show_chapter_card": True,
            "chapter_subtitle": "周囲の山々と盆地",
            "narration": "周囲を山に囲まれた盆地です。冬は厳しい寒さになります。",
            "subtitle_lines": [
                "周囲を山に囲まれた盆地です。",
                "冬は厳しい寒さになります。",
            ],
            "highlight_tokens": ["盆地"],
            "visual_type": "map_elevation",
            "visual_spec": _make_visual_spec(),
        }
    )
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")

    # 1. Verify ~1s intro lead-in on scene 0 & subtitle offset alignment
    timings = run_voice_stage(cfg, run_paths, tts_backend_override="tone_stub", allow_fallback=False)
    assert timings["intro_lead_in_sec"] == pytest.approx(1.0, abs=0.01)
    assert timings["intro_lead_in_frames"] == 30
    s0, s1 = timings["scenes"][:2]
    assert s0["narration_offset_frames"] == 30
    assert s0["subtitle_chunks"][0]["start_frame"] >= 30
    assert s1["start_frame"] == s0["duration_frames"]
    assert s1["narration_offset_frames"] == s1["chapter_card_frames"]

    # 2. Verify M:N subtitle-to-segment alignment preserves sentence pause boundaries without drift
    seg_timings = [
        {"text": "北海道の旭川市には、およそ31万人が暮らしています。", "start_sec": 0.0, "end_sec": 2.4},
        {"text": "なぜこの盆地が選ばれたのでしょうか。", "start_sec": 2.9, "end_sec": 4.8},
    ]
    chunks = align_subtitles_to_audio(
        subtitle_lines=[
            "北海道の旭川市には、",
            "およそ31万人が暮らしています。",
            "なぜこの盆地が選ばれたのでしょうか。",
        ],
        highlight_tokens=["31万人"],
        audio_duration_sec=4.8,
        start_offset_frames=30,
        audio_frames=144,
        fps=30,
        segment_timings=seg_timings,
    )
    assert len(chunks) == 3
    assert chunks[0]["start_frame"] == 30
    assert chunks[1]["end_frame"] <= 30 + round(2.9 * 30)
    assert chunks[2]["start_frame"] >= 30 + round(2.85 * 30)
    assert chunks[2]["end_frame"] == 30 + 144

    # 3. Verify WAV envelope speech detector finds leading/trailing silence and mid pause
    wav_p = tmp_path / "env_test.wav"
    import struct

    sr = 16000
    tone = [int(12000 * __import__("math").sin(2 * 3.14159 * 440 * i / sr)) for i in range(int(0.4 * sr))]
    sil_200 = [0] * int(0.25 * sr)
    pcm = sil_200 + tone + sil_200 + tone + sil_200
    with wave.open(str(wav_p), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{len(pcm)}h", *pcm))
    env = detect_wav_speech_envelope(wav_p)
    assert env is not None
    assert 0.15 <= env["speech_start_sec"] <= 0.30
    assert 1.15 <= env["speech_end_sec"] <= 1.38
    assert any(0.60 <= p <= 0.95 for p in env["pauses"])

    # 4. Verify user-placed BGMer file in shared folder is picked up, staged for Remotion, and included for remote render
    shared_dir = tmp_path / "shared_audio"
    (shared_dir / "bgm").mkdir(parents=True)
    bgmer_file = shared_dir / "bgm" / "BGMer_sunny_doc.wav"
    with wave.open(str(bgmer_file), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x00\x00" * (sr * 2))
    (shared_dir / "credits.json").write_text(
        json.dumps({"bgm": {"title": "Sunny Doc", "author": "BGMer", "source_platform": "BGMer"}}, ensure_ascii=False),
        encoding="utf-8",
    )
    cfg.assets["audio"]["shared_dir"] = str(shared_dir)
    credits = run_assets_stage(cfg, run_paths, enable_network_override=False)
    bgm_cred = next(a for a in credits["audio"] if a["role"] == "bgm")
    assert bgm_cred["status"] == "user_local"
    assert bgm_cred["title"] == "Sunny Doc"
    assert bgm_cred["local_path"] == "shared_audio/bgm/BGMer_sunny_doc.wav"

    remotion_dir = tmp_path / "remotion_mock"
    remotion_dir.mkdir()
    staged = stage_assets_for_remotion(run_paths, remotion_dir, shared_audio_dir=shared_dir)
    assert (staged / "shared_audio" / "bgm" / "BGMer_sunny_doc.wav").is_file()
    assert (staged / "shared_audio" / "se" / "se_page_turn.wav").is_file()

    # Default stages user_local BGM; include_user_bgm=False excludes it when desired
    manifest = collect_remote_render_files(run_paths, tmp_path, include_assets=False)
    assert any("BGMer_sunny_doc.wav" in p for p in manifest["files"])

    manifest_no_bgm = collect_remote_render_files(
        run_paths, tmp_path, include_assets=False, include_user_bgm=False
    )
    assert not any("BGMer_sunny_doc.wav" in p for p in manifest_no_bgm["files"])
    assert any("BGM_DOWNLOAD_URL" in w for w in manifest_no_bgm["warnings"])


def test_channel_identity_and_multi_city_list_format(tmp_path: Path) -> None:
    from src.assets.youtube_metadata import build_youtube_metadata

    cfg = load_config(load_env=False)
    theme_payload = {
        "candidates": [
            {
                "title": "県庁所在地じゃないのに県内最大都市5選！ 地図で見える逆転の法則",
                "theme_slug": "non-capital-largest-cities-5",
                "region": "全国",
                "target_place": "日本の都市5選",
                "core_paradox": "県庁所在地ではないのに人口1位",
                "hypothesis_hook": "交通結節点と産業立地が行政中心を上回った",
                "primary_sources_hint": "国勢調査・鉄道史",
                "novelty_reason": "複数都市比較",
                "format_type": "multi_city_list",
                "featured_places": ["郡山市", "浜松市", "高崎市", "姫路市", "北九州市"],
            }
            for _ in range(3)
        ],
        "selected_index": 0,
        "selected_theme": {
            "title": "県庁所在地じゃないのに県内最大都市5選！ 地図で見える逆転の法則",
            "theme_slug": "non-capital-largest-cities-5",
            "region": "全国",
            "target_place": "日本の都市5選",
            "core_paradox": "県庁所在地ではないのに人口1位",
            "key_question": "なぜ県庁のない街が最大都市になったのか",
            "format_type": "multi_city_list",
            "featured_places": ["郡山市", "浜松市", "高崎市", "姫路市", "北九州市"],
        },
    }
    assert validate_json(theme_payload, cfg.resolve_path(cfg.schemas["theme"])) == []

    script = _sample_script_dict()
    script["video_title"] = "県庁所在地じゃないのに県内最大都市5選！ 地図で見える逆転の法則"
    script["format_type"] = "multi_city_list"
    script["featured_places"] = ["郡山市", "浜松市", "高崎市", "姫路市", "北九州市"]
    script["scenes"][0]["item_index"] = 1
    script["scenes"][0]["item_total"] = 5
    script["scenes"][0]["item_label"] = "第1選 / 郡山市"
    assert validate_json(script, cfg.resolve_path(cfg.schemas["script"])) == []

    run_paths = create_run(tmp_path / "runs", "non-capital-5", date_str="20261128")
    meta = build_youtube_metadata(
        run_paths=run_paths,
        plan_data={"theme": {**theme_payload["selected_theme"], "hook_paradox": "県庁所在地ではないのに人口1位の街", "core_question": "なぜ逆転が起きたのか"}},
        script_data=script,
        timings_data=None,
        sources_data={"sources": []},
        credits_data=None,
        cfg=cfg,
    )
    assert "見えてくる地理" in meta["description"]
    assert "#見えてくる地理" in meta["hashtags"]
    assert any("郡山市" in t for t in meta["tags"])
    assert all("なぜ日本の都市5選に" not in c for c in meta["title_candidates"])


def test_condensed_subtitle_dp_alignment_and_no_early_cutoff(tmp_path: Path) -> None:
    import math
    import struct
    import wave

    from tts.subtitle_sync import align_subtitles_to_audio, detect_wav_speech_envelope

    # 1. Condensed 6-line subtitles aligned to 4 spoken segments (no mid-scene blackout gaps)
    seg_timings = [
        {"text": "1965年、北九州市の人口は104万人を超え、九州で圧倒的な1位でした。", "start_sec": 0.0, "end_sec": 7.288},
        {"text": "一方、同じ県の福岡市は75万人。", "start_sec": 7.628, "end_sec": 11.387},
        {"text": "ところが60年後、福岡市は約166万人へ倍増し、北九州市は約90万人へ減少しました。", "start_sec": 11.727, "end_sec": 20.13},
        {"text": "直線距離わずか60キロの隣り合う2大都市で、なぜ76万人もの大逆転が起きたのでしょうか。", "start_sec": 20.47, "end_sec": 27.863},
    ]
    sub_lines = [
        "1965年、北九州市は104万人超で九州1位でした",
        "一方、同じ県の福岡市は75万人でした",
        "60年後、福岡市は約166万人へ倍増します",
        "北九州市は約90万人まで減少しました",
        "直線距離わずか60キロの隣り合う2大都市で",
        "なぜ76万人もの大逆転が起きたのでしょうか",
    ]
    fps = 30
    dur_sec = 27.92
    aud_frames = math.ceil(dur_sec * fps)
    chunks = align_subtitles_to_audio(
        subtitle_lines=sub_lines,
        highlight_tokens=["1965年", "104万人", "75万人"],
        audio_duration_sec=dur_sec,
        start_offset_frames=30,
        audio_frames=aud_frames,
        fps=fps,
        segment_timings=seg_timings,
        trailing_hold_frames=6,
    )
    assert len(chunks) == 6
    assert chunks[0]["start_frame"] == 30
    for i in range(len(chunks) - 1):
        gap = chunks[i + 1]["start_frame"] - chunks[i]["end_frame"]
        assert 0 <= gap <= 5, f"Unexpected subtitle blackout gap {gap} after chunk {i}: {chunks[i]}"
        assert chunks[i]["end_frame"] > chunks[i]["start_frame"]
    # Chunk 1 ("一方、同じ県の福岡市は75万人でした") must span segment 1 (~7.6s..11.4s), not end at 6.2s
    assert chunks[1]["start_frame"] >= 30 + int(7.4 * fps)
    assert chunks[1]["end_frame"] >= 30 + int(11.2 * fps)
    # Final subtitle end_frame never cuts off before measured audio finishes
    assert chunks[-1]["end_frame"] >= 30 + math.ceil(dur_sec * fps)

    # 2. Quiet trailing syllable in WAV is still preserved inside speech_end_sec
    wav_p = tmp_path / "quiet_tail.wav"
    sr = 16000
    loud = [int(18000 * math.sin(2 * math.pi * 440 * i / sr)) for i in range(int(0.8 * sr))]
    quiet_tail = [int(1100 * math.sin(2 * math.pi * 440 * i / sr)) for i in range(int(0.5 * sr))]
    pcm = loud + quiet_tail
    with wave.open(str(wav_p), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{len(pcm)}h", *pcm))
    env = detect_wav_speech_envelope(wav_p)
    assert env is not None
    assert env["speech_end_sec"] >= 1.24


def test_map_arrow_and_region_label_zero_collision(tmp_path: Path) -> None:
    import shutil

    cfg = load_config(load_env=False)
    remotion_dir = cfg.resolve_path("remotion")
    tsc_cmd = remotion_dir / "node_modules" / ".bin" / "tsc.cmd"
    if not tsc_cmd.exists():
        tsc_cmd = remotion_dir / "node_modules" / ".bin" / "tsc"
    node_exe = shutil.which("node")
    if not tsc_cmd.exists() or not node_exe:
        pytest.skip("Node/tsc unavailable for map arrow/label collision check")

    out_js_dir = tmp_path / "js_out"
    comp = subprocess.run(
        [
            str(tsc_cmd),
            str(remotion_dir / "src" / "utils" / "geoPath.ts"),
            str(remotion_dir / "src" / "utils" / "layout.ts"),
            "--target",
            "ES2022",
            "--module",
            "commonjs",
            "--moduleResolution",
            "node",
            "--esModuleInterop",
            "--skipLibCheck",
            "--outDir",
            str(out_js_dir),
        ],
        cwd=str(remotion_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert comp.returncode == 0, f"tsc failed: {comp.stdout}\n{comp.stderr}"
    (tmp_path / "package.json").write_text('{"type": "commonjs"}\n', encoding="utf-8")
    (out_js_dir / "package.json").write_text('{"type": "commonjs"}\n', encoding="utf-8")

    probe_js = tmp_path / "check_map_collisions.js"
    probe_js.write_text(
        """
const assert = require("assert");
const path = require("path");
const { curvedArrowPath, segIntersectsRectGeo } = require(path.join(process.argv[2], "utils", "geoPath.js"));
const {
  solveMapLabels,
  resolveRegionLabelPlacements,
  extractRouteGeometrySegments,
  rectsOverlap,
  segmentIntersectsRect,
} = require(path.join(process.argv[2], "utils", "layout.js"));

function verifyScene(name, { markers, routes, regions, uiObstacles }) {
  const bounds = { x: 84, y: 120, w: 1752, h: 738 };
  const pinRects = markers.map((mk, idx) => {
    const r = idx === 0 ? 22 : 16;
    return { x: mk.x - r, y: mk.y - r, w: r * 2, h: r * 2 };
  });

  const pass1Routes = routes.map((rt) => {
    const pts = rt.points || [];
    if (rt.kind === "vector_arrow" && pts.length >= 2) {
      const res = curvedArrowPath(pts[0], pts[pts.length - 1], Boolean(rt.curved), { obstacles: uiObstacles });
      return { ...rt, sampledPoints: res.samplePoints };
    }
    return rt;
  });

  let solved = solveMapLabels({ markers, routes: pass1Routes, obstacles: uiObstacles, bounds });
  const geom1 = extractRouteGeometrySegments(pass1Routes, uiObstacles);
  let regLabels = resolveRegionLabelPlacements(
    regions,
    [...uiObstacles, ...solved.markers.map((m) => m.box), ...solved.routes.map((r) => r.box)],
    { ...geom1, pinRects, bounds }
  );

  const arrowObs = [
    ...uiObstacles,
    ...solved.markers.map((m) => m.box),
    ...solved.routes.map((r) => r.box),
    ...regLabels.map((p) => p.box),
  ];

  const finalRoutes = routes.map((rt) => {
    const pts = rt.points || [];
    if (rt.kind === "vector_arrow" && pts.length >= 2) {
      const res = curvedArrowPath(pts[0], pts[pts.length - 1], Boolean(rt.curved), { obstacles: arrowObs });
      return { ...rt, sampledPoints: res.samplePoints };
    }
    return rt;
  });

  // Safety re-solve if any finalized arrow shifted near a box
  const checkBoxes = [
    ...solved.markers.map((m) => m.box),
    ...solved.routes.map((r) => r.box),
    ...regLabels.map((p) => p.box),
  ];
  const needResolve = finalRoutes.some((rt) => {
    if (rt.kind !== "vector_arrow") return false;
    const pts = rt.sampledPoints || rt.points || [];
    for (let i = 0; i < pts.length - 1; i++) {
      for (const b of checkBoxes) {
        if (segIntersectsRectGeo(pts[i], pts[i + 1], b, 8)) return true;
      }
    }
    return false;
  });
  if (needResolve) {
    solved = solveMapLabels({ markers, routes: finalRoutes, obstacles: uiObstacles, bounds });
    const geom2 = extractRouteGeometrySegments(finalRoutes, arrowObs);
    regLabels = resolveRegionLabelPlacements(
      regions,
      [...uiObstacles, ...solved.markers.map((m) => m.box), ...solved.routes.map((r) => r.box)],
      { ...geom2, pinRects, bounds }
    );
  }

  const allBoxes = [
    ...solved.markers.map((m) => ({ kind: "marker", box: m.box })),
    ...solved.routes.map((r) => ({ kind: "route", box: r.box })),
    ...regLabels.map((p) => ({ kind: "region", box: p.box })),
  ];

  // Assert zero box-vs-box overlaps
  for (let i = 0; i < allBoxes.length; i++) {
    for (let j = i + 1; j < allBoxes.length; j++) {
      assert(!rectsOverlap(allBoxes[i].box, allBoxes[j].box, 4),
        `${name}: box overlap between ${allBoxes[i].kind}[${i}] and ${allBoxes[j].kind}[${j}]`);
    }
  }

  // Assert zero arrow/route segment vs label box intersections
  const finalGeom = extractRouteGeometrySegments(finalRoutes, uiObstacles);
  for (const seg of [...finalGeom.arrowSegments, ...finalGeom.routeSegments]) {
    for (const item of allBoxes) {
      assert(!segmentIntersectsRect(seg[0], seg[1], item.box, 4),
        `${name}: route/arrow segment intersects ${item.kind} box ${JSON.stringify(item.box)}`);
    }
  }
}

// Scenario 1: Kimitsu steel transfer (2 vector arrows + 3 markers + 2 region labels)
verifyScene("kimitsu", {
  uiObstacles: [{ x: 36, y: 20, w: 1140, h: 196 }],
  markers: [
    { name: "八幡製鉄所", kind: "factory", x: 550, y: 590 },
    { name: "大分製鉄所", kind: "factory", x: 630, y: 640 },
    { name: "君津製鉄所", kind: "factory", x: 1330, y: 390 },
  ],
  routes: [
    {
      label: "君津製鉄所への配置転換",
      kind: "vector_arrow",
      curved: true,
      points: [{ x: 550, y: 590 }, { x: 1330, y: 390 }],
    },
    {
      label: "大分製鉄所への展開",
      kind: "vector_arrow",
      curved: true,
      points: [{ x: 550, y: 590 }, { x: 630, y: 640 }],
    },
  ],
  regions: [
    { name: "北九州市", label: "北九州市（八幡）", show_label: true, centroid_x: 550, centroid_y: 590, polygons: [] },
    { name: "千葉県君津市", label: "千葉県君津市", show_label: true, centroid_x: 1330, centroid_y: 390, polygons: [] },
  ],
});

// Scenario 2: Fukuoka vs Kitakyushu (rail polyline + 2 markers + 2 region labels)
verifyScene("fukuoka_kitakyushu", {
  uiObstacles: [{ x: 36, y: 20, w: 1140, h: 196 }],
  markers: [
    { name: "博多（福岡市）", kind: "city", x: 460, y: 690 },
    { name: "小倉（北九州市）", kind: "city", x: 890, y: 400 },
  ],
  routes: [
    {
      label: "山陽新幹線・鹿児島本線（約60km）",
      kind: "rail",
      mode_label: "幹線軸",
      points: [
        { x: 460, y: 690 },
        { x: 560, y: 610 },
        { x: 690, y: 530 },
        { x: 790, y: 460 },
        { x: 890, y: 400 },
      ],
    },
  ],
  regions: [
    { name: "福岡市", label: "福岡市（単核）", show_label: true, centroid_x: 460, centroid_y: 690, polygons: [] },
    { name: "北九州市", label: "北九州市（多核）", show_label: true, centroid_x: 890, centroid_y: 400, polygons: [] },
  ],
});

console.log("MAP_COLLISIONS_OK");
""",
        encoding="utf-8",
    )
    run_node = subprocess.run([node_exe, str(probe_js), str(out_js_dir)], capture_output=True, text=True, check=False)
    assert run_node.returncode == 0, f"Map collision check failed:\n{run_node.stdout}\n{run_node.stderr}"
    assert "MAP_COLLISIONS_OK" in run_node.stdout


def test_municipality_polygon_union_inland_river_and_thumbnail_props(tmp_path: Path) -> None:
    from PIL import Image, ImageDraw
    from src.assets.municipality_geo import (
        dissolve_adjacent_polygon_rings,
        extract_municipality_polygons_from_geojson,
    )
    from src.stages.thumbnail_stage import _build_land_clipped_region_overlay, build_thumbnail_props

    # 1. Adjacent wards dissolve cleanly into a single outer ring without internal shared edges
    ward_a = [(33.50, 130.30), (33.50, 130.40), (33.60, 130.40), (33.60, 130.30), (33.50, 130.30)]
    ward_b = [(33.50, 130.40), (33.50, 130.50), (33.60, 130.50), (33.60, 130.40), (33.50, 130.40)]
    dissolved = dissolve_adjacent_polygon_rings([ward_a, ward_b])
    assert len(dissolved) == 1
    assert len(dissolved[0]) == 5  # Unified outer rectangle (4 corners + closing point)

    ward_gj = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"N03_001": "福岡県", "N03_003": "福岡市", "N03_004": "中央区"},
                "geometry": {"type": "Polygon", "coordinates": [[[p[1], p[0]] for p in ward_a]]},
            },
            {
                "type": "Feature",
                "properties": {"N03_001": "福岡県", "N03_003": "福岡市", "N03_004": "博多区"},
                "geometry": {"type": "Polygon", "coordinates": [[[p[1], p[0]] for p in ward_b]]},
            },
        ],
    }
    extracted = extract_municipality_polygons_from_geojson(ward_gj, "福岡市", prefecture_name="福岡県")
    assert len(extracted) == 1

    # 2. Land-clipped overlay clips exterior sea while preserving narrow inland blue rivers inside polygon
    pale_tile = Image.new("RGBA", (1920, 1080), (242, 240, 232, 255))
    draw = ImageDraw.Draw(pale_tile)
    draw.rectangle([0, 0, 1919, 320], fill=(120, 175, 235, 255))  # Exterior northern sea
    draw.line([(960, 200), (960, 760)], fill=(120, 175, 235, 255), width=4)  # Narrow inland river

    ov_path = tmp_path / "ov_test.png"
    with patch("src.stages.thumbnail_stage._assemble_mosaic_rgba", return_value=(pale_tile, 0)):
        ok = _build_land_clipped_region_overlay(
            polygons_px=[[[760, 260], [1160, 260], [1160, 720], [760, 720], [760, 260]]],
            view_lat=33.6,
            view_lon=130.4,
            view_zoom=9,
            gsi_cfg={"layers": {"pale": {"ext": "png", "min_zoom": 5, "max_zoom": 16}}},
            tile_cache_dir=None,
            output_path=ov_path,
        )
    assert ok is True
    with Image.open(ov_path) as ov_im:
        # Exterior sea pixel inside polygon top (y=275) is clipped transparent; inland river (960, 500) remains filled!
        assert ov_im.getpixel((900, 275))[3] == 0
        r_in, g_in, b_in, a_in = ov_im.getpixel((960, 500))
        assert a_in > 180 and r_in > b_in

    # 3. compare_buildings strips stray scene routes (no mystery blue line) & disables pointer_arrow
    cfg = load_config(load_env=False)
    run_paths = create_run(tmp_path / "runs", "cmp-thumb-clean", date_str="20261128")
    script = _sample_script_dict()
    script["target_place"] = "福岡市"
    script["scenes"][0]["visual_spec"]["routes"] = [
        {
            "label": "鹿児島本線",
            "kind": "rail",
            "mode_label": "新幹線",
            "waypoints": [{"lat": 33.59, "lon": 130.40}, {"lat": 33.88, "lon": 130.87}],
        }
    ]
    run_paths.script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    run_paths.map_data_file.write_text(
        json.dumps(
            {
                "width": 1920,
                "height": 1080,
                "map_center": {"lat": 33.7, "lon": 130.6, "zoom": 9},
                "gsi_backdrop": "",
                "islands": [],
                "scenes": {
                    "s01": {
                        "map_style": "pale",
                        "map_view": {"lat": 33.7, "lon": 130.6, "zoom": 9},
                        "effective_zoom": 9,
                        "markers": [
                            {"name": "福岡市", "kind": "city", "lat": 33.59, "lon": 130.40, "x": 700, "y": 600},
                            {"name": "北九州市", "kind": "city", "lat": 33.88, "lon": 130.87, "x": 1100, "y": 480},
                        ],
                        "routes": [
                            {
                                "label": "鹿児島本線",
                                "kind": "rail",
                                "mode_label": "新幹線",
                                "points": [
                                    {"lat": 33.59, "lon": 130.40, "x": 700, "y": 600},
                                    {"lat": 33.88, "lon": 130.87, "x": 1100, "y": 480},
                                ],
                            }
                        ],
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    thumb_spec = {
        "top_hook": "なぜ福岡だけ倍増",
        "bottom_impact": "北九州と76万人差",
        "emphasis_word": "76万人差",
        "badge_text": "距離60km",
        "question_mark_accent": True,
        "selected_scene_id": "s01",
        "visual_style": "illustrated_compare",
        "color_scheme": "yellow_red",
        "map_callout": "60km",
        "text_layout": "outlined",
        "illustration_elements": {
            "motif": "compare_buildings",
            "highlight_region_name": "福岡市・北九州市",
            "pointer_arrow": True,
            "compare_items": [
                {"label": "福岡市", "tag_text": "166万人 倍増", "scale": "large", "icon": "skyscraper", "highlight": True, "lat": 33.59, "lon": 130.40},
                {"label": "北九州市", "tag_text": "90万人 減少", "scale": "small", "icon": "port", "highlight": False, "lat": 33.88, "lon": 130.87},
            ],
        },
    }
    props = build_thumbnail_props(cfg, run_paths, thumb_spec, enable_network=False)
    assert props["sceneGeo"]["routes"] == []
    assert props["spec"]["illustration_elements"]["pointer_arrow"] is False
    assert all(440.0 <= item["y"] <= 900.0 for item in props["projectedCompareItems"])


def test_se_volume_boost_and_normalized_synthesis(tmp_path: Path) -> None:
    import wave
    import struct
    from src.assets.audio_fetcher import synthesize_se_wav

    cfg = load_config(load_env=False)
    mix_cfg = cfg.assets["audio"]["mix"]
    assert float(mix_cfg["se_volume"]) >= 0.50
    assert float(mix_cfg["se_during_narration_volume"]) >= 0.30
    assert all(float(v) >= 0.80 for v in mix_cfg["se_role_volumes"].values())

    wav_path = tmp_path / "se_zoom.wav"
    dur = synthesize_se_wav(wav_path, "zoom")
    assert dur > 0.2
    with wave.open(str(wav_path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    samples = struct.unpack(f"<{len(raw) // 2}h", raw)
    peak_norm = max(abs(s) for s in samples) / 32767.0
    assert 0.70 <= peak_norm <= 0.85


def test_parallel_create_run_file_lock_and_atomic_write(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from src.file_lock import atomic_write_text, file_lock

    runs_dir = tmp_path / "runs"
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(
                lambda _: create_run(runs_dir, "same-slug", date_str="20261128").run_id,
                range(8),
            )
        )
    assert len(set(results)) == 8
    assert sorted(results) == [
        "20261128_same-slug",
        "20261128_same-slug-2",
        "20261128_same-slug-3",
        "20261128_same-slug-4",
        "20261128_same-slug-5",
        "20261128_same-slug-6",
        "20261128_same-slug-7",
        "20261128_same-slug-8",
    ]

    lock_file = tmp_path / "shared.lock"
    target_file = tmp_path / "shared.json"
    with file_lock(lock_file, timeout_sec=5.0):
        atomic_write_text(target_file, '{"ok": true}')
    assert json.loads(target_file.read_text(encoding="utf-8")) == {"ok": True}












