"""Pure-Python deterministic offline WAV backend for offline dev and testing."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

from tts.base import TTSBackend, TTSResult


class ToneStubBackend(TTSBackend):
    """Generate a valid WAV track whose duration matches estimated Japanese narration speed."""

    name = "tone_stub"
    file_extension = ".wav"

    def __init__(self, chars_per_sec: float = 7.5, sample_rate: int = 24000) -> None:
        self.chars_per_sec = max(chars_per_sec, 1.0)
        self.sample_rate = sample_rate

    def synthesize(self, text: str, output_stem: Path) -> TTSResult:
        output_path = output_stem.with_suffix(self.file_extension)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        cleaned = "".join(ch for ch in text if not ch.isspace())
        duration_sec = max(1.5, len(cleaned) / self.chars_per_sec)
        total_samples = int(duration_sec * self.sample_rate)

        # Gentle low-volume documentary pulse in the first 0.25s, then clean quiet bed
        frames = bytearray()
        fade_samples = min(total_samples, int(0.25 * self.sample_rate))
        for i in range(total_samples):
            if i < fade_samples:
                env = math.sin(math.pi * (i / fade_samples))
                sample_val = int(1200 * env * math.sin(2.0 * math.pi * 440.0 * (i / self.sample_rate)))
            else:
                sample_val = 0
            frames.extend(struct.pack("<h", sample_val))

        with wave.open(str(output_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(bytes(frames))

        return TTSResult(
            backend_name=self.name,
            audio_path=output_path,
            duration_sec=total_samples / float(self.sample_rate),
            voice_id="tone_stub",
            extra={"chars": len(cleaned), "sample_rate": self.sample_rate},
        )
