"""Bootstrap helper for installing AivisSpeech Engine locally and pre-installing the configured model."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import requests

from src.config import PipelineConfig, resolve_aivisspeech_executable
from tts.backends.aivisspeech_backend import (
    DEFAULT_MODEL_UUID,
    DEFAULT_SPEAKER_ID,
    DEFAULT_SPEAKER_NAME,
    DEFAULT_STYLE_NAME,
    AivisSpeechBackend,
)

GITHUB_LATEST_RELEASE_API = "https://api.github.com/repos/Aivis-Project/AivisSpeech-Engine/releases/latest"


def _detect_release_target() -> str:
    sys_name = platform.system().lower()
    machine = platform.machine().lower()
    is_arm = machine in {"arm64", "aarch64"}
    if sys_name == "windows":
        return "Windows-x64"
    if sys_name == "darwin":
        return "macOS-arm64" if is_arm else "macOS-x64"
    if sys_name == "linux":
        return "Linux-arm64" if is_arm else "Linux-x64"
    raise RuntimeError(f"Unsupported OS for AivisSpeech Engine auto-install: {platform.system()}")


def _default_install_dir() -> Path:
    sys_name = platform.system().lower()
    if sys_name == "windows":
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local_app) / "AivisSpeech-Engine"
    if sys_name == "darwin":
        return Path.home() / "Applications" / "AivisSpeech-Engine"
    return Path.home() / ".local" / "share" / "AivisSpeech-Engine"


def _find_7z_executable() -> str | None:
    candidates = [
        shutil.which("7z"),
        shutil.which("7za"),
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ]
    for item in candidates:
        if item and Path(item).exists():
            return str(item)
    return None


def _extract_7z_archive(archive_path: Path, dest_dir: Path) -> None:
    seven_zip = _find_7z_executable()
    if seven_zip:
        proc = subprocess.run(
            [seven_zip, "x", str(archive_path), f"-o{dest_dir}", "-y"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"7z extraction failed: {proc.stderr or proc.stdout}")
        return

    try:
        import py7zr  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "7-Zip (`7z`) is required to extract AivisSpeech Engine archives. "
            "Install 7-Zip (https://www.7-zip.org/) or `pip install py7zr` and re-run."
        ) from exc

    with py7zr.SevenZipFile(archive_path, mode="r") as zf:
        zf.extractall(path=dest_dir)


def _find_run_binary(root_dir: Path) -> Path | None:
    exe_name = "run.exe" if platform.system().lower() == "windows" else "run"
    for candidate in (
        root_dir / exe_name,
        root_dir / _detect_release_target() / exe_name,
    ):
        if candidate.is_file():
            return candidate
    for match in root_dir.rglob(exe_name):
        if match.is_file():
            return match
    return None


def setup_aivisspeech(
    cfg: PipelineConfig,
    *,
    install_dir: Path | None = None,
    force_download: bool = False,
    install_model: bool = True,
) -> dict[str, Any]:
    """Ensure AivisSpeech Engine binary and configured documentary voice model are ready."""
    exe_path = None if force_download else resolve_aivisspeech_executable(cfg)
    downloaded_engine = False

    if not exe_path:
        target_dir = install_dir or _default_install_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        existing = None if force_download else _find_run_binary(target_dir)
        if existing is None:
            target_tag = _detect_release_target()
            rel = requests.get(
                GITHUB_LATEST_RELEASE_API,
                headers={"User-Agent": "map-video-studio/1.0"},
                timeout=30,
            )
            rel.raise_for_status()
            assets = rel.json().get("assets", [])
            txt_asset = next(
                (a for a in assets if target_tag in a["name"] and a["name"].endswith(".7z.txt")),
                None,
            )
            if txt_asset:
                part_names = [
                    line.strip()
                    for line in requests.get(txt_asset["browser_download_url"], timeout=30).text.splitlines()
                    if line.strip()
                ]
            else:
                part_names = sorted(
                    a["name"] for a in assets if target_tag in a["name"] and ".7z." in a["name"]
                )
            if not part_names:
                raise RuntimeError(f"No AivisSpeech Engine release assets found for target '{target_tag}'.")

            with tempfile.TemporaryDirectory(prefix="aivisspeech_dl_") as tmp_dir:
                tmp_root = Path(tmp_dir)
                first_part: Path | None = None
                for part_name in part_names:
                    asset = next((a for a in assets if a["name"] == part_name), None)
                    if asset is None:
                        raise RuntimeError(f"Release asset '{part_name}' not found.")
                    part_path = tmp_root / part_name
                    with requests.get(asset["browser_download_url"], stream=True, timeout=180) as resp:
                        resp.raise_for_status()
                        with part_path.open("wb") as fh:
                            for chunk in resp.iter_content(chunk_size=1024 * 1024):
                                if chunk:
                                    fh.write(chunk)
                    if first_part is None:
                        first_part = part_path
                assert first_part is not None
                _extract_7z_archive(first_part, target_dir)

            existing = _find_run_binary(target_dir)
            if existing is None:
                raise RuntimeError(f"Extracted AivisSpeech Engine to {target_dir}, but `run` binary was not found.")
            downloaded_engine = True
        exe_path = str(existing)

    aivis_cfg = cfg.tts.get("aivisspeech", {}) if isinstance(cfg.tts, dict) else {}
    cache_dir = Path(cfg.tts.get("cache_dir", "runs/.tts_cache"))
    summary: dict[str, Any] = {
        "executable": exe_path,
        "downloaded_engine": downloaded_engine,
        "base_url": aivis_cfg.get("base_url", "http://127.0.0.1:10101"),
        "model_uuid": str(aivis_cfg.get("model_uuid", DEFAULT_MODEL_UUID)),
        "speaker_name": str(aivis_cfg.get("speaker_name", DEFAULT_SPEAKER_NAME)),
        "style_name": str(aivis_cfg.get("style_name", DEFAULT_STYLE_NAME)),
        "speaker_id": int(aivis_cfg.get("speaker_id", DEFAULT_SPEAKER_ID)),
        "model_ready": False,
    }

    if install_model:
        backend = AivisSpeechBackend(
            base_url=summary["base_url"],
            speaker_id=summary["speaker_id"],
            model_uuid=summary["model_uuid"],
            speaker_name=summary["speaker_name"],
            style_name=summary["style_name"],
            startup_timeout_sec=max(int(aivis_cfg.get("startup_timeout_sec", 180)), 300),
            timeout_sec=int(aivis_cfg.get("timeout_sec", 120)),
            auto_start=True,
            auto_install_model=True,
            engine_executable=exe_path,
            engine_log_path=cache_dir / "aivisspeech_engine.log",
            cache_dir=cache_dir,
            enable_cache=False,
        )
        try:
            backend._ensure_ready()
            summary["model_ready"] = True
            summary["resolved_speaker_id"] = backend._resolved_speaker_id
            summary["resolved_voice_label"] = backend._resolved_voice_label
        finally:
            backend.close()

    return summary
