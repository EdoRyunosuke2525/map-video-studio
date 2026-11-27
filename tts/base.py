"""Abstract base classes, exceptions, and data models for narration TTS backends."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class TTSBackendError(RuntimeError):
    """Raised when a TTS backend fails to synthesize audio."""


class TTSAuthError(TTSBackendError):
    """Raised when required API credentials are missing or rejected."""


class TTSQuotaExceededError(TTSBackendError):
    """Raised when free-tier RPM/RPD or account quota limits are exhausted."""


class TTSUnavailableError(TTSBackendError):
    """Raised when a local or remote TTS engine/service is unavailable or unreachable."""


@dataclass
class TTSResult:
    """Metadata returned by a TTS backend after generating an audio file."""

    backend_name: str
    audio_path: Path
    duration_sec: float | None = None
    voice_id: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class TTSBackend(ABC):
    """Common interface for pluggable free/local/API TTS implementations."""

    name: str = "base"
    file_extension: str = ".wav"

    @abstractmethod
    def synthesize(self, text: str, output_stem: Path) -> TTSResult:
        """Synthesize `text` to an audio file at `output_stem.with_suffix(file_extension)`."""
        raise NotImplementedError

    def close(self) -> None:
        """Release any managed resources or subprocesses held by this backend."""
        return None
