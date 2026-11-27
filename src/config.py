"""Configuration loader and executable discovery."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

try:
    from dotenv import dotenv_values
except ImportError:  # pragma: no cover - fallback when python-dotenv is not installed
    dotenv_values = None  # type: ignore[assignment]

REPO_ROOT = Path(__file__).resolve().parent.parent


def _parse_env_file_fallback(env_path: Path) -> dict[str, str]:
    """Minimal .env parser supporting comments, export prefix, and quoted values."""
    parsed: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, raw_val = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        val = raw_val.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            quote = val[0]
            val = val[1:-1]
            if quote == '"':
                val = val.replace('\\"', '"').replace("\\n", "\n")
        else:
            if " #" in val:
                val = val.split(" #", 1)[0].rstrip()
        parsed[key] = val
    return parsed


def _apply_env_mapping(mapping: dict[str, str], *, override: bool = False) -> None:
    for key, value in mapping.items():
        if not key:
            continue
        if override or key not in os.environ:
            os.environ[key] = value


def load_local_env(repo_root: Path = REPO_ROOT, *, override: bool = False) -> list[Path]:
    """Load local .env files and optional config/secrets.local.yaml without overwriting OS env."""
    loaded: list[Path] = []
    for env_name in (".env", ".env.local"):
        env_path = repo_root / env_name
        if not env_path.is_file():
            continue
        if dotenv_values is not None:
            raw_values = dotenv_values(env_path)
            cleaned = {str(k): str(v) for k, v in raw_values.items() if k and v is not None}
        else:
            cleaned = _parse_env_file_fallback(env_path)
        _apply_env_mapping(cleaned, override=override)
        loaded.append(env_path)

    secrets_yaml = repo_root / "config" / "secrets.local.yaml"
    if secrets_yaml.is_file():
        with secrets_yaml.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
        if isinstance(data, dict):
            yaml_env: dict[str, str] = {}
            for k, v in data.items():
                if v is None or isinstance(v, (dict, list)):
                    continue
                yaml_env[str(k)] = str(v)
            _apply_env_mapping(yaml_env, override=override)
            loaded.append(secrets_yaml)

    return loaded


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


def load_config(config_path: str | Path | None = None, *, load_env: bool = True) -> PipelineConfig:
    """Load YAML config from config/pipeline.yaml or custom path."""
    if load_env:
        load_local_env(REPO_ROOT)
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


def resolve_aivisspeech_executable(cfg: PipelineConfig) -> str | None:
    """Locate the local AivisSpeech Engine executable (`run.exe` / `run`) if installed."""
    aivis_cfg = cfg.tts.get("aivisspeech", {}) if isinstance(cfg.tts, dict) else {}
    configured = (
        aivis_cfg.get("engine_executable")
        or os.environ.get("AIVISSPEECH_ENGINE_EXE")
        or ""
    ).strip() or None

    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    program_files_x86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    home = Path.home()

    candidates = [
        local_app / "AivisSpeech-Engine" / "Windows-x64" / "run.exe",
        local_app / "AivisSpeech-Engine" / "run.exe",
        local_app / "Programs" / "AivisSpeech" / "AivisSpeech-Engine" / "run.exe",
        program_files / "AivisSpeech" / "AivisSpeech-Engine" / "run.exe",
        program_files_x86 / "AivisSpeech" / "AivisSpeech-Engine" / "run.exe",
        cfg.repo_root / "tools" / "aivisspeech-engine" / "Windows-x64" / "run.exe",
        cfg.repo_root / "tools" / "aivisspeech-engine" / "run.exe",
        Path("/Applications/AivisSpeech.app/Contents/Resources/AivisSpeech-Engine/run"),
        home / ".local" / "share" / "AivisSpeech-Engine" / "run",
    ]
    return find_executable(
        configured,
        ["aivisspeech-engine", "aivisspeech-engine.exe"],
        candidates,
    )
