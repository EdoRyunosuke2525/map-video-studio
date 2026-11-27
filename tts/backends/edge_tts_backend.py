"""Free Microsoft Edge neural TTS backend (`edge-tts`)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from tts.base import TTSBackend, TTSBackendError, TTSResult


class EdgeTtsBackend(TTSBackend):
    """Synthesize Japanese speech via the free `edge-tts` package."""

    name = "edge_tts"
    file_extension = ".mp3"

    def __init__(
        self,
        voice: str = "ja-JP-KeitaNeural",
        rate: str = "+0%",
        pitch: str = "+0Hz",
    ) -> None:
        self.voice = voice
        self.rate = rate
        self.pitch = pitch

    def synthesize(self, text: str, output_stem: Path) -> TTSResult:
        try:
            import edge_tts
        except ImportError as exc:
            raise TTSBackendError("`edge-tts` package is not installed.") from exc

        output_path = output_stem.with_suffix(self.file_extension)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        async def _save() -> None:
            communicate = edge_tts.Communicate(
                text=text,
                voice=self.voice,
                rate=self.rate,
                pitch=self.pitch,
            )
            await communicate.save(str(output_path))

        try:
            asyncio.run(_save())
        except Exception as exc:  # noqa: BLE001
            raise TTSBackendError(f"edge-tts failed for voice '{self.voice}': {exc}") from exc

        if not output_path.exists() or output_path.stat().st_size == 0:
            raise TTSBackendError(f"edge-tts produced empty output at {output_path}")

        return TTSResult(
            backend_name=self.name,
            audio_path=output_path,
            voice_id=self.voice,
            extra={"rate": self.rate, "pitch": self.pitch},
        )
