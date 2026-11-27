"""Free Microsoft Edge neural TTS backend (`edge-tts`) with sentence-level prosody & pauses."""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from tts.audio_probe import measure_audio_duration
from tts.base import TTSBackend, TTSBackendError, TTSResult


def split_japanese_sentences(text: str) -> list[str]:
    """Split Japanese narration cleanly on sentence-ending punctuation while keeping delimiters."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return []
    parts = re.split(r"(?<=[。！？!?])", cleaned)
    sentences = [part.strip() for part in parts if part and part.strip()]
    # Merge tiny trailing punctuation fragments if any
    merged: list[str] = []
    for seg in sentences:
        if merged and re.fullmatch(r"[。！？!?」』）\)]+", seg):
            merged[-1] += seg
        else:
            merged.append(seg)
    return merged or [cleaned]


class EdgeTtsBackend(TTSBackend):
    """Synthesize Japanese speech via the free `edge-tts` package with prosody variation."""

    name = "edge_tts"
    file_extension = ".mp3"

    def __init__(
        self,
        voice: str = "ja-JP-KeitaNeural",
        rate: str = "-4%",
        pitch: str = "-3Hz",
        enable_sentence_pauses: bool = True,
        sentence_pause_ms: int = 340,
        question_pause_ms: int = 520,
        question_rate: str = "-7%",
        question_pitch: str = "+0Hz",
        concluding_rate: str = "-8%",
        concluding_pitch: str = "-4Hz",
        ffmpeg_executable: str | None = None,
        ffprobe_executable: str | None = None,
    ) -> None:
        self.voice = voice
        self.rate = rate
        self.pitch = pitch
        self.enable_sentence_pauses = bool(enable_sentence_pauses)
        self.sentence_pause_ms = int(sentence_pause_ms)
        self.question_pause_ms = int(question_pause_ms)
        self.question_rate = question_rate
        self.question_pitch = question_pitch
        self.concluding_rate = concluding_rate
        self.concluding_pitch = concluding_pitch
        self.ffmpeg_executable = ffmpeg_executable or shutil.which("ffmpeg")
        self.ffprobe_executable = ffprobe_executable or shutil.which("ffprobe")

    def _classify_sentence_prosody(self, sentence: str, is_last: bool) -> tuple[str, str, int]:
        """Return (rate, pitch, trailing_pause_ms) tailored to documentary phrasing."""
        stripped = sentence.strip()
        is_question = (
            stripped.endswith("？")
            or stripped.endswith("?")
            or "でしょうか" in stripped
            or "ますか。" in stripped
        )
        is_concluding = (
            "この土地の理由" in stripped
            or "それが、" in stripped
            or (is_last and stripped.endswith("ます。"))
        )
        if is_question:
            return self.question_rate, self.question_pitch, self.question_pause_ms
        if is_concluding:
            return self.concluding_rate, self.concluding_pitch, self.question_pause_ms
        return self.rate, self.pitch, self.sentence_pause_ms

    @staticmethod
    def _save_clip(edge_tts_mod: Any, text: str, voice: str, rate: str, pitch: str, out_path: Path) -> None:
        async def _save() -> None:
            communicate = edge_tts_mod.Communicate(
                text=text,
                voice=voice,
                rate=rate,
                pitch=pitch,
            )
            await communicate.save(str(out_path))

        asyncio.run(_save())

    def _concat_with_pauses(
        self,
        clips: list[tuple[Path, int, float]],
        output_path: Path,
    ) -> None:
        assert self.ffmpeg_executable
        cmd: list[str] = [self.ffmpeg_executable, "-y"]
        for clip_path, _, _ in clips:
            cmd.extend(["-i", str(clip_path)])

        filter_parts: list[str] = []
        concat_inputs: list[str] = []
        stream_count = 0
        for idx, (_, pause_ms, _) in enumerate(clips):
            filter_parts.append(f"[{idx}:a]aresample=24000,aformat=channel_layouts=mono[a{idx}]")
            concat_inputs.append(f"[a{idx}]")
            stream_count += 1
            if idx < len(clips) - 1 and pause_ms > 0:
                pause_sec = pause_ms / 1000.0
                filter_parts.append(
                    f"anullsrc=r=24000:cl=mono:d={pause_sec:.3f}[s{idx}]"
                )
                concat_inputs.append(f"[s{idx}]")
                stream_count += 1

        filter_complex = ";".join(filter_parts) + f";{''.join(concat_inputs)}concat=n={stream_count}:v=0:a=1[outa]"
        cmd.extend(
            [
                "-filter_complex",
                filter_complex,
                "-map",
                "[outa]",
                "-c:a",
                "libmp3lame",
                "-q:a",
                "3",
                str(output_path),
            ]
        )
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
        if proc.returncode != 0 or not output_path.exists() or output_path.stat().st_size == 0:
            raise TTSBackendError(f"ffmpeg concat failed for edge-tts clips: {proc.stderr[-300:]}")

    def synthesize(self, text: str, output_stem: Path) -> TTSResult:
        try:
            import edge_tts
        except ImportError as exc:
            raise TTSBackendError("`edge-tts` package is not installed.") from exc

        output_path = output_stem.with_suffix(self.file_extension)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        sentences = split_japanese_sentences(text)
        use_segmented = (
            self.enable_sentence_pauses
            and len(sentences) > 1
            and bool(self.ffmpeg_executable)
        )

        if not use_segmented:
            try:
                self._save_clip(edge_tts, text, self.voice, self.rate, self.pitch, output_path)
            except Exception as exc:  # noqa: BLE001
                raise TTSBackendError(f"edge-tts failed for voice '{self.voice}': {exc}") from exc

            if not output_path.exists() or output_path.stat().st_size == 0:
                raise TTSBackendError(f"edge-tts produced empty output at {output_path}")

            return TTSResult(
                backend_name=self.name,
                audio_path=output_path,
                voice_id=self.voice,
                extra={"rate": self.rate, "pitch": self.pitch, "segmented": False},
            )

        segment_timings: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="edge_prosody_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            clips: list[tuple[Path, int, float]] = []
            cursor = 0.0
            for idx, sentence in enumerate(sentences):
                s_rate, s_pitch, pause_ms = self._classify_sentence_prosody(
                    sentence, is_last=(idx == len(sentences) - 1)
                )
                clip_path = tmp_root / f"seg_{idx:03d}.mp3"
                try:
                    self._save_clip(edge_tts, sentence, self.voice, s_rate, s_pitch, clip_path)
                    dur = measure_audio_duration(clip_path, ffprobe_executable=self.ffprobe_executable)
                except Exception as exc:  # noqa: BLE001
                    raise TTSBackendError(
                        f"edge-tts segmented synthesis failed at sentence {idx}: {exc}"
                    ) from exc

                clips.append((clip_path, pause_ms, dur))
                segment_timings.append(
                    {
                        "text": sentence,
                        "start_sec": round(cursor, 3),
                        "end_sec": round(cursor + dur, 3),
                        "rate": s_rate,
                        "pitch": s_pitch,
                    }
                )
                cursor += dur + (pause_ms / 1000.0 if idx < len(sentences) - 1 else 0.0)

            self._concat_with_pauses(clips, output_path)

        return TTSResult(
            backend_name=self.name,
            audio_path=output_path,
            voice_id=self.voice,
            extra={
                "rate": self.rate,
                "pitch": self.pitch,
                "segmented": True,
                "segment_count": len(sentences),
                "segment_timings": segment_timings,
            },
        )
