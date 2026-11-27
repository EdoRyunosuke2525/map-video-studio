"""Offline Windows SAPI (`System.Speech`) TTS backend."""

from __future__ import annotations

import subprocess
from pathlib import Path

from tts.base import TTSBackend, TTSBackendError, TTSResult


class WindowsSapiBackend(TTSBackend):
    """Synthesize WAV narration using Windows built-in System.Speech synthesizer."""

    name = "sapi"
    file_extension = ".wav"

    def __init__(self, voice_name: str = "", rate: int = 0) -> None:
        self.voice_name = voice_name
        self.rate = rate

    def synthesize(self, text: str, output_stem: Path) -> TTSResult:
        output_path = output_stem.with_suffix(self.file_extension)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        escaped_text = text.replace("'", "''")
        escaped_path = str(output_path).replace("'", "''")
        voice_clause = ""
        if self.voice_name:
            escaped_voice = self.voice_name.replace("'", "''")
            voice_clause = f"$synth.SelectVoice('{escaped_voice}');"

        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"{voice_clause} "
            f"$synth.Rate = {int(self.rate)}; "
            f"$synth.SetOutputToWaveFile('{escaped_path}'); "
            f"$synth.Speak('{escaped_text}'); "
            "$synth.Dispose();"
        )

        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        if proc.returncode != 0 or not output_path.exists() or output_path.stat().st_size <= 44:
            raise TTSBackendError(
                f"Windows SAPI failed (code={proc.returncode}): {proc.stderr.strip()}"
            )

        return TTSResult(
            backend_name=self.name,
            audio_path=output_path,
            voice_id=self.voice_name or "default",
            extra={"rate": self.rate},
        )
