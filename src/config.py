"""Configuration loader and executable discovery."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class PipelineConfig:
    """Loaded pipeline configuration with resolved repository paths."""

    raw: dict[str, Any]
    repo_root: Path

    @property
    def runs_dir(self) -> Path:
        return self.resolve_path(self.raw["project"]["runs_dir"])

    @property
    def agy(self) -> dict[str, Any]:
        return self.raw["agy"]

    @property
    def prompts(self) -> dict[str, Any]:
        return self.raw["prompts"]

    @property
    def schemas(self) -> dict[str, Any]:
        return self.raw["schemas"]

    @property
    def planning(self) -> dict[str, Any]:
        return self.raw["planning"]

    @property
    def tts(self) -> dict[str, Any]:
        return self.raw["tts"]

    @property
    def assets(self) -> dict[str, Any]:
        return self.raw["assets"]

    @property
    def video(self) -> dict[str, Any]:
        return self.raw["video"]

    def resolve_path(self, value: str | Path) -> Path:
        path = Path(value)
        return path if path.is_absolute() else (self.repo_root / path).resolve()


def load_config(config_path: str | Path | None = None) -> PipelineConfig:
    """Load YAML config from config/pipeline.yaml or custom path."""
    path = Path(config_path) if config_path else REPO_ROOT / "config" / "pipeline.yaml"
    if not path.is_absolute():
        path = (REPO_ROOT / path).resolve()
    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    return PipelineConfig(raw=raw, repo_root=REPO_ROOT)


def find_executable(configured: str | None, names: list[str], extra_paths: list[Path]) -> str | None:
    """Locate an executable by configured path, PATH lookup, or known fallback paths."""
    if configured:
        cfg_path = Path(configured)
        if cfg_path.exists():
            return str(cfg_path)
        found = shutil.which(configured)
        if found:
            return found

    for name in names:
        found = shutil.which(name)
        if found:
            return found

    for candidate in extra_paths:
        if candidate.exists():
            return str(candidate)
    return None


def resolve_agy_executable(cfg: PipelineConfig) -> str:
    """Find the agy CLI executable or raise FileNotFoundError."""
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    roaming_app = Path(os.environ.get("APPDATA", ""))
    candidates = [
        local_app / "agy" / "bin" / "agy.exe",
        local_app / "agy" / "bin" / "agy",
        roaming_app / "Antigravity" / "bin" / "agy.exe",
    ]
    exe = find_executable(cfg.agy.get("executable"), ["agy", "agy.exe"], candidates)
    if not exe:
        raise FileNotFoundError(
            "agy CLI executable was not found. Configure `agy.executable` in config/pipeline.yaml or add agy to PATH."
        )
    return exe


def resolve_ffmpeg_executables(cfg: PipelineConfig) -> tuple[str | None, str | None]:
    """Locate ffmpeg and ffprobe executables if installed."""
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    user_profile = Path(os.environ.get("USERPROFILE", ""))
    ffpyplayer_bin = local_app / "Programs" / "Python" / "Python310" / "share" / "ffpyplayer" / "ffmpeg" / "bin"
    docs_bin = user_profile / "Documents" / "FFmpeg" / "bin"

    ffmpeg = find_executable(
        cfg.video.get("ffmpeg_executable"),
        ["ffmpeg", "ffmpeg.exe"],
        [ffpyplayer_bin / "ffmpeg.exe", docs_bin / "ffmpeg.exe"],
    )
    ffprobe = find_executable(
        None,
        ["ffprobe", "ffprobe.exe"],
        [ffpyplayer_bin / "ffprobe.exe", docs_bin / "ffprobe.exe"],
    )
    return ffmpeg, ffprobe


def resolve_browser_executable(cfg: PipelineConfig) -> str | None:
    """Locate Chrome or Edge for Remotion headless rendering."""
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    candidates = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        local_app / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ]
    return find_executable(
        cfg.video.get("browser_executable"),
        ["chrome", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "msedge"],
        candidates,
    )
