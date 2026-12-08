"""Narration naturalness: TTS text normalisation, pause plan, finishing, engine resilience, one voice."""

from __future__ import annotations

import copy
import json
import math
import struct
import wave
from pathlib import Path

import pytest

from src.config import load_config
from src.run_manager import create_run
from src.stages import voice_stage
from src.stages.voice_stage import prepare_tts_text, run_voice_stage
from tts.audio_metrics import analyze_wav
from tts.audio_post import finish_segments
from tts.backends.aivisspeech_backend import AivisSpeechBackend
from tts.backends.tone_stub_backend import ToneStubBackend
from tts.base import TTSUnavailableError
from tts.text_normalize import normalize_for_tts, sentence_enders
from tts.text_utils import plan_sentence_pauses


# ------------------------------------------------------------------------------------------
# text normalisation (TTS input only)
# ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("標高は-2mです。", "標高はマイナス2mです。"),
        ("海抜−3.5mの低地。", "海抜マイナス3.5mの低地。"),
        ("東京〜横浜は約29km。", "東京から横浜は約29km。"),
        ("1960〜70年代の写真。", "1960から70年代の写真。"),
        ("名前——それが手がかりです。", "名前、それが手がかりです。"),
        ("県境を越える……。", "県境を越える。"),
        ("明治22年（1889年）に村ができた。", "明治22年、1889年に村ができた。"),
        ("長野vs松本。", "長野たい松本。"),
        ("1-2番線です。", "1-2番線です。"),
        # measured AivisSpeech misreadings in 20261128_matsuyama-vs-takamatsu-shikoku
        ("約41.8万人となりました。", "約41万8千人となりました。"),
        ("約51.25万人。", "約51万2千5百人。"),
        ("約0.5万人、41.0万人。", "約5千人、41万人。"),
        ("1.25億人の国。", "1億2千5百万人の国。"),
        ("周辺6町を編入しました。", "周辺6ちょうを編入しました。"),
        ("3町村と2町目と6.5%。", "3町村と2ちょうめと6.5%。"),
        # area / volume / metric units (Edge TTS misread 「平方」 as 「ひらかた」; AivisSpeech misread ha/t)
        ("面積は560平方キロメートルです。", "面積は560ヘイホウキロメートルです。"),
        ("約556.93平方キロメートルと350平方キロ。", "約556.93ヘイホウキロメートルと350ヘイホウキロ。"),
        ("約1230平方メートル増えました。", "約1230ヘイホウメートル増えました。"),
        ("約871億立方メートルです。", "約871億リッポウメートルです。"),
        ("560km²と560㎢と1230m²と100㎡と50m³。", "560ヘイホウキロメートルと560ヘイホウキロメートルと1230ヘイホウメートルと100ヘイホウメートルと50リッポウメートル。"),
        ("5,000haと100万tと200tの貨物。", "5,000ヘクタールと100万トンと200トンの貨物。"),
    ],
)
def test_normalize_for_tts(text, expected):
    out = normalize_for_tts(text)
    assert out == expected
    assert sentence_enders(out) == sentence_enders(text)  # subtitle alignment depends on it


def test_prepare_tts_text_keeps_subtitle_alignment():
    narration = "標高は-2mです。東京〜横浜の話です？"
    tts_text, _ = prepare_tts_text(narration, None)
    assert "マイナス2m" in tts_text and "東京から横浜" in tts_text
    assert sentence_enders(tts_text) == sentence_enders(narration)
    assert prepare_tts_text(narration, None, normalize=False)[0] == narration


# ------------------------------------------------------------------------------------------
# pause plan
# ------------------------------------------------------------------------------------------


def test_pause_plan_questions_punchline_and_last_sentence():
    sents = ["なぜここに県境があるのでしょうか？", "地図を重ねてみます。", "答えは、昔の川でした。"]
    plan = plan_sentence_pauses(sents, beat="aha_reveal")
    assert plan[-1][0] == 0  # scene padding handles the end
    assert plan[0][1] == "question" and plan[0][0] >= 640
    assert plan[1][0] >= 760  # 溜め before the reveal sentence
    normal = plan_sentence_pauses(["川がゆっくりと低地を流れています。", "町が広がっています。", "終わりです。"])
    assert normal[0][0] == 360 and normal[0][0] < plan[1][0]
    assert normal[1][0] == 480  # short punch line gets a beat after it


# ------------------------------------------------------------------------------------------
# finishing: level, peaks, clicks
# ------------------------------------------------------------------------------------------


def _tone_pcm(sec: float, amp: int, sr: int = 24000, lead_silence: float = 0.3) -> bytes:
    n = int(sec * sr)
    lead = int(lead_silence * sr)
    vals = [0] * lead + [int(amp * math.sin(2 * math.pi * 220 * i / sr)) for i in range(n)] + [0] * lead
    return struct.pack(f"<{len(vals)}h", *vals)


def _write(path: Path, pcm: bytes, sr: int = 24000) -> Path:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)
    return path


def test_finish_segments_levels_peaks_and_safe_trim(tmp_path):
    loud = _tone_pcm(1.0, 32767)  # clipping input
    quiet = _tone_pcm(1.0, 2500)
    out, info = finish_segments([loud, quiet], 24000, {"target_rms_dbfs": -16.5, "peak_ceiling_dbfs": -1.5})
    assert info["applied"]
    m = analyze_wav(_write(tmp_path / "a.wav", b"".join(out)))
    assert m["clipped_samples"] == 0 and m["peak_dbfs"] <= -1.4
    # silence is trimmed only beyond the kept margins (word endings keep their decay)
    first = struct.unpack(f"<{len(out[0]) // 2}h", out[0])
    lead = next(i for i, v in enumerate(first) if abs(v) > 50)
    assert 0.03 * 24000 <= lead <= 0.09 * 24000
    assert abs(first[0]) <= 1 and abs(first[-1]) <= 1  # faded edges: no clicks at segment joins


def test_analyze_wav_reports_tail_cut(tmp_path):
    sr = 24000
    vals = [int(20000 * math.sin(2 * math.pi * 200 * i / sr)) for i in range(sr)]  # ends at full level
    m = analyze_wav(_write(tmp_path / "cut.wav", struct.pack(f"<{len(vals)}h", *vals)))
    assert m["tail_cut"] is True
    ok = analyze_wav(_write(tmp_path / "ok.wav", _tone_pcm(1.0, 20000)))
    assert ok["tail_cut"] is False and ok["lead_silence_ms"] >= 280


# ------------------------------------------------------------------------------------------
# AivisSpeech resilience + config
# ------------------------------------------------------------------------------------------


def test_engine_connection_loss_is_retried_not_voice_switched(monkeypatch):
    b = AivisSpeechBackend(engine_retries=2)
    calls = {"n": 0}

    def flaky(text, speaker_id, *, is_segmented=False, speed_mult=1.0):
        calls["n"] += 1
        if calls["n"] < 3:
            raise TTSUnavailableError("ConnectionResetError 10054")
        return b"RIFF"

    monkeypatch.setattr(b, "_synthesize_segment_once", flaky)
    monkeypatch.setattr(b, "_ensure_ready", lambda: None)
    monkeypatch.setattr("tts.backends.aivisspeech_backend.time.sleep", lambda s: None)
    assert b._synthesize_segment("テスト", 1) == b"RIFF" and calls["n"] == 3


def test_shared_engine_is_not_killed_on_close():
    class Proc:
        terminated = False

        def poll(self):
            return None

        def terminate(self):
            Proc.terminated = True

    b = AivisSpeechBackend(keep_engine_running=True)
    b._managed_process = Proc()  # type: ignore[assignment]
    b.close()
    assert Proc.terminated is False


def test_tuned_tts_config_is_wired():
    cfg = load_config(load_env=False)
    from tts.factory import create_tts_backend

    b = create_tts_backend(cfg.tts, backend_override="aivisspeech")
    assert b.speed_scale < 0.9 and b.pause_length_scale > 1.0 and b.finish and b.finish["peak_ceiling_dbfs"] < 0
    assert b.keep_engine_running is True and b.engine_retries >= 1
    assert cfg.tts["single_voice_per_video"] is True and cfg.tts["text_normalization"] is True
    assert cfg.tts["beat_padding_sec"]["viewer_question"] > cfg.tts["scene_padding_sec"]


# ------------------------------------------------------------------------------------------
# one narrator voice per video + beat-aware padding
# ------------------------------------------------------------------------------------------


class _FlakyPrimary(ToneStubBackend):
    name = "aivisspeech"

    def __init__(self, fail_from: int) -> None:
        super().__init__(chars_per_sec=40.0)
        self.count = 0
        self.fail_from = fail_from

    def synthesize(self, text, output_stem):
        self.count += 1
        if self.count >= self.fail_from:
            raise TTSUnavailableError("engine gone")
        return super().synthesize(text, output_stem)


class _Fallback(ToneStubBackend):
    name = "edge_tts"


def _script(n: int = 4) -> dict:
    beats = ["cold_open", "evidence", "aha_reveal", "viewer_question"]
    return {
        "video_title": "t",
        "theme_slug": "t",
        "target_place": "x",
        "map_center": {"lat": 35, "lon": 139, "zoom": 8},
        "scenes": [
            {"scene_id": f"s{i + 1:02d}", "chapter_no": 1, "story_beat": beats[i % 4], "narration": f"これは{i}番目の文です。次の文です？",
             "subtitle_lines": [f"これは{i}番目の文です。", "次の文です？"], "show_chapter_card": False}
            for i in range(n)
        ],
    }


def test_mixed_voices_are_revoiced_with_one_backend(tmp_path, monkeypatch):
    cfg = load_config(load_env=False)
    cfg.raw = copy.deepcopy(cfg.raw)
    cfg.raw["tts"]["fallback_backends"] = ["edge_tts"]
    primary = _FlakyPrimary(fail_from=3)
    fallback = _Fallback(chars_per_sec=40.0)

    def factory(tts_cfg, backend_override=None, **_kw):
        name = backend_override or tts_cfg.get("backend")
        return fallback if name == "edge_tts" else primary

    monkeypatch.setattr(voice_stage, "create_tts_backend", factory)
    rp = create_run(tmp_path / "runs", "voice-one", date_str="20261202")
    rp.script_file.write_text(json.dumps(_script(), ensure_ascii=False), encoding="utf-8")
    timings = run_voice_stage(cfg, rp)
    logs = json.loads((rp.logs_dir / "voice_log.json").read_text(encoding="utf-8"))
    backends = {l["backend"] for l in logs if l.get("backend")}
    assert backends == {"edge_tts"}
    assert any("re-synthesized every scene" in l.get("warning", "") for l in logs)
    assert timings["audio_backend"] == "edge_tts"
    # beat-aware padding: the viewer_question scene holds longer than an evidence scene
    by_id = {s["scene_id"]: s for s in timings["scenes"]}
    pad = lambda s: s["duration_frames"] - s["narration_offset_frames"] - math.ceil(s["audio_duration_sec"] * 30)
    assert pad(by_id["s04"]) > pad(by_id["s02"])
