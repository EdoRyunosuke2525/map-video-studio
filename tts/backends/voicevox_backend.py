"""Free local VOICEVOX Engine HTTP API TTS backend."""

from __future__ import annotations

from pathlib import Path

import requests

from tts.base import TTSBackend, TTSBackendError, TTSResult


class VoicevoxBackend(TTSBackend):
    """Synthesize Japanese narration via a locally running VOICEVOX Engine."""

    name = "voicevox"
    file_extension = ".wav"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:50021",
        speaker_id: int = 13,
        speed_scale: float = 0.96,
        pitch_scale: float = -0.02,
        intonation_scale: float = 1.08,
        timeout_sec: int = 30,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.speaker_id = speaker_id
        self.speed_scale = speed_scale
        self.pitch_scale = pitch_scale
        self.intonation_scale = intonation_scale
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

            synth_resp = requests.post(
                f"{self.base_url}/synthesis",
                params={"speaker": self.speaker_id},
                json=audio_query,
                timeout=self.timeout_sec * 2,
            )
            synth_resp.raise_for_status()
        except requests.RequestException as exc:
            raise TTSBackendError(
                f"VOICEVOX engine request failed at {self.base_url}: {exc}"
            ) from exc

        output_path.write_bytes(synth_resp.content)
        if output_path.stat().st_size == 0:
            raise TTSBackendError("VOICEVOX returned an empty WAV payload.")

        return TTSResult(
            backend_name=self.name,
            audio_path=output_path,
            voice_id=f"speaker:{self.speaker_id}",
            extra={"speed_scale": self.speed_scale},
        )
