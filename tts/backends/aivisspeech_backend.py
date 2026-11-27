"""Free local AivisSpeech Engine HTTP API TTS backend (VOICEVOX-compatible API)."""

from __future__ import annotations

from pathlib import Path

import requests

from tts.base import TTSBackend, TTSBackendError, TTSResult


class AivisSpeechBackend(TTSBackend):
    """Synthesize natural Japanese narration via a locally running AivisSpeech Engine."""

    name = "aivisspeech"
    file_extension = ".wav"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:10101",
        speaker_id: int = 888753760,
        speed_scale: float = 0.96,
        pitch_scale: float = 0.0,
        intonation_scale: float = 1.05,
        tempo_dynamics_scale: float = 1.0,
        timeout_sec: int = 45,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.speaker_id = speaker_id
        self.speed_scale = speed_scale
        self.pitch_scale = pitch_scale
        self.intonation_scale = intonation_scale
        self.tempo_dynamics_scale = tempo_dynamics_scale
        self.timeout_sec = timeout_sec

    def synthesize(self, text: str, output_stem: Path) -> TTSResult:
        output_path = output_stem.with_suffix(self.file_extension)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        try:
            query_resp = requests.post(
                f"{self.base_url}/audio_query",
                params={"text": text, "speaker": self.speaker_id},
                timeout=self.timeout_sec,
            )
            query_resp.raise_for_status()
            audio_query = query_resp.json()
            audio_query["speedScale"] = self.speed_scale
            audio_query["pitchScale"] = self.pitch_scale
            audio_query["intonationScale"] = self.intonation_scale
            if "tempoDynamicsScale" in audio_query:
                audio_query["tempoDynamicsScale"] = self.tempo_dynamics_scale

            synth_resp = requests.post(
                f"{self.base_url}/synthesis",
                params={"speaker": self.speaker_id},
                json=audio_query,
                timeout=self.timeout_sec * 2,
            )
            synth_resp.raise_for_status()
        except requests.RequestException as exc:
            raise TTSBackendError(
                f"AivisSpeech engine request failed at {self.base_url}: {exc}"
            ) from exc

        output_path.write_bytes(synth_resp.content)
        if output_path.stat().st_size == 0:
            raise TTSBackendError("AivisSpeech returned an empty WAV payload.")

        return TTSResult(
            backend_name=self.name,
            audio_path=output_path,
            voice_id=f"aivis:{self.speaker_id}",
            extra={
                "speed_scale": self.speed_scale,
                "intonation_scale": self.intonation_scale,
            },
        )
