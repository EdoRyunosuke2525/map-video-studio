"""Run directory isolation, slug generation, and past-run indexing."""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

JST = timezone(timedelta(hours=9))


@dataclass
class RunPaths:
    """Standardized artifact paths within a single isolated run folder."""

    run_id: str
    root: Path

    @property
    def plan_file(self) -> Path:
        return self.root / "01_plan.json"

    @property
    def script_file(self) -> Path:
        return self.root / "02_script.json"

    @property
    def audio_dir(self) -> Path:
        return self.root / "03_audio"

    @property
    def assets_dir(self) -> Path:
        return self.root / "04_assets"

    @property
    def images_dir(self) -> Path:
        return self.assets_dir / "images"

    @property
    def maps_dir(self) -> Path:
        return self.assets_dir / "maps"

    @property
    def earth_dir(self) -> Path:
        return self.assets_dir / "earth"

    @property
    def assets_audio_dir(self) -> Path:
        return self.assets_dir / "audio"

    @property
    def credits_file(self) -> Path:
        return self.assets_dir / "credits.json"

    @property
    def sources_file(self) -> Path:
        return self.assets_dir / "sources.json"

    @property
    def assets_description_file(self) -> Path:
        return self.assets_dir / "description.txt"

    @property
    def map_data_file(self) -> Path:
        return self.assets_dir / "map_data.json"

    @property
    def timings_file(self) -> Path:
        return self.root / "05_timings.json"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def out_dir(self) -> Path:
        return self.root / "out"

    @property
    def video_file(self) -> Path:
        return self.out_dir / "video.mp4"

    @property
    def thumbnail_spec_file(self) -> Path:
        return self.root / "06_thumbnail.json"

    @property
    def thumbnail_file(self) -> Path:
        return self.out_dir / "thumbnail.png"

    @property
    def description_file(self) -> Path:
        return self.out_dir / "description.txt"

    @property
    def youtube_metadata_file(self) -> Path:
        return self.out_dir / "youtube_metadata.json"

    @property
    def youtube_post_file(self) -> Path:
        return self.out_dir / "youtube_post.txt"

    @property
    def shorts_dir(self) -> Path:
        """Intermediate Shorts artifacts: 07_shorts/shorts.json + <short_id>/{audio,timeline.json}."""
        return self.root / "07_shorts"

    @property
    def shorts_spec_file(self) -> Path:
        return self.shorts_dir / "shorts.json"

    @property
    def shorts_out_dir(self) -> Path:
        """Final Shorts deliverables: out/shorts/<short_id>/{video.mp4,thumbnail.png,youtube_*}."""
        return self.out_dir / "shorts"

    def short_work_dir(self, short_id: str) -> Path:
        return self.shorts_dir / short_id

    def short_out_dir(self, short_id: str) -> Path:
        return self.shorts_out_dir / short_id

    @property
    def publish_ledger_file(self) -> Path:
        """YouTube upload ledger (run root, so fetch-render's out/ refresh never clobbers it)."""
        return self.root / "publish_ledger.json"

    @property
    def meta_file(self) -> Path:
        return self.logs_dir / "run_meta.json"

    def ensure_dirs(self) -> None:
        for directory in (
            self.root,
            self.audio_dir,
            self.assets_dir,
            self.images_dir,
            self.maps_dir,
            self.earth_dir,
            self.assets_audio_dir,
            self.logs_dir,
            self.out_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


def slugify_theme(text: str, preferred_slug: str | None = None) -> str:
    """Filesystem-safe, human-readable ASCII slug from preferred_slug or the (Japanese) theme text.

    A usable ``preferred_slug`` (LLM theme stage / ``--slug``) wins. Otherwise the theme text is
    turned into ``place-keyword[-N]`` words via ``src/theme_slug.py`` (dictionary based, no LLM),
    e.g. 「なぜ駅が1つもない？ 14万人の街5選」 → ``no-station-towns-5``.
    """
    from src.theme_slug import readable_slug

    candidate = (preferred_slug or "").strip().lower()
    candidate = re.sub(r"[^a-z0-9-]+", "-", candidate)
    candidate = re.sub(r"-{2,}", "-", candidate).strip("-")
    if candidate and re.search(r"[a-z]{3,}", candidate):
        return candidate[:48].strip("-")
    return readable_slug(text)


def create_run(runs_dir: Path, slug: str, date_str: str | None = None) -> RunPaths:
    """Create a fresh runs/<YYYYMMDD>_<slug>/ directory atomically avoiding parallel collisions."""
    runs_dir.mkdir(parents=True, exist_ok=True)
    today = date_str or datetime.now(JST).strftime("%Y%m%d")
    base_id = f"{today}_{slug}"
    suffix = 1
    while True:
        name = base_id if suffix == 1 else f"{base_id}-{suffix}"
        candidate = runs_dir / name
        try:
            candidate.mkdir(parents=False, exist_ok=False)
            break
        except FileExistsError:
            suffix += 1
    run_paths = RunPaths(run_id=candidate.name, root=candidate)
    run_paths.ensure_dirs()
    return run_paths


def open_run(runs_dir: Path, run_id: str) -> RunPaths:
    """Open an existing run directory by run_id (or relative/absolute path)."""
    direct = Path(run_id)
    root = direct if direct.is_dir() else (runs_dir / run_id)
    if not root.is_dir():
        raise FileNotFoundError(f"Run directory not found: {root}")
    run_paths = RunPaths(run_id=root.name, root=root.resolve())
    run_paths.ensure_dirs()
    return run_paths


def list_past_runs(
    runs_dir: Path,
    exclude_run_id: str | None = None,
    archive_dir: Path | None | bool = None,
) -> list[dict[str, Any]]:
    """Collect metadata from prior runs to avoid repeating themes.

    Archived runs (``archive/theme_index.json``, written by ``scripts/archive_runs.py``) are
    merged in, so a theme stays known after its media — or the whole run folder — is deleted.
    ``archive_dir=None`` uses ``<runs_dir>/../archive``; ``False`` disables the archive.
    """
    from src.theme_registry import default_archive_dir, load_archive_index, merge_records

    if archive_dir is None:
        archive_dir = default_archive_dir(runs_dir)
    archived = load_archive_index(archive_dir) if archive_dir else []
    if exclude_run_id:
        archived = [r for r in archived if r.get("run_id") != exclude_run_id]
    if not runs_dir.exists():
        return merge_records([], archived)
    entries: list[dict[str, Any]] = []
    for item in sorted(runs_dir.iterdir()):
        if not item.is_dir() or item.name.startswith("."):
            continue
        if exclude_run_id and item.name == exclude_run_id:
            continue
        record: dict[str, Any] = {"run_id": item.name, "title": "", "theme_slug": "", "target_place": ""}
        plan_path = item / "01_plan.json"
        meta_path = item / "logs" / "run_meta.json"
        meta: dict[str, Any] = {}
        if meta_path.exists():
            try:
                loaded = json.loads(meta_path.read_text(encoding="utf-8"))
                meta = loaded if isinstance(loaded, dict) else {}
            except (OSError, json.JSONDecodeError):
                meta = {}
        if plan_path.exists():
            try:
                plan = json.loads(plan_path.read_text(encoding="utf-8"))
                theme = plan.get("theme", {})
                record["title"] = theme.get("title", "")
                record["theme_slug"] = theme.get("theme_slug", "")
                record["target_place"] = theme.get("target_place", "")
                record["format_type"] = theme.get("format_type", "")
                record["region"] = theme.get("region", "")
                for key in ("featured_places", "core_question", "core_paradox", "key_question", "hook_angle"):
                    if theme.get(key):
                        record[key] = theme[key]
            except (OSError, json.JSONDecodeError):
                pass
        elif meta:
            record["title"] = meta.get("theme_title", "")
            record["theme_slug"] = meta.get("theme_slug", "")
            record["target_place"] = meta.get("target_place", "")
        for key in ("format_type", "hook_angle", "genre", "region"):
            if not record.get(key) and meta.get(key):
                record[key] = meta.get(key)
        entries.append(record)
    return merge_records(entries, archived)


_RUN_META_LOCK = threading.RLock()


def save_run_meta(run_paths: RunPaths, updates: dict[str, Any]) -> None:
    """Merge metadata updates into logs/run_meta.json (thread-safe: voice + assets run in parallel)."""
    with _RUN_META_LOCK:
        existing: dict[str, Any] = {}
        if run_paths.meta_file.exists():
            try:
                existing = json.loads(run_paths.meta_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                existing = {}
        existing.update(updates)
        existing["updated_at"] = datetime.now(JST).isoformat()
        run_paths.meta_file.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")


def load_run_meta(run_paths: RunPaths) -> dict[str, Any]:
    """Read logs/run_meta.json (empty dict when missing or unreadable)."""
    if not run_paths.meta_file.exists():
        return {}
    try:
        data = json.loads(run_paths.meta_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _norm_theme_text(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).lower()


def find_theme_conflict(
    runs_dir: Path,
    selected: dict[str, Any],
    known_run_ids: set[str] | None = None,
    archive_dir: Path | None | bool = None,
) -> dict[str, Any] | None:
    """Return a run (live or archived) that `selected` would completely duplicate, else None.

    A complete duplicate is decided by :func:`src.theme_registry.duplicate_reason` (same title,
    same readable slug, or the same places + format + story). Similar themes pass. Runs created
    after `known_run_ids` was snapshotted (i.e. parallel pipeline processes) also conflict when
    they target the same place, so concurrent runs never cover the same subject. The returned
    entry carries ``duplicate_reason``.
    """
    from src.theme_registry import duplicate_reason

    place = _norm_theme_text(selected.get("target_place"))
    for entry in list_past_runs(runs_dir, archive_dir=archive_dir):
        reason = duplicate_reason(selected, entry)
        if reason:
            return {**entry, "duplicate_reason": reason}
        is_concurrent = known_run_ids is not None and entry["run_id"] not in known_run_ids
        if is_concurrent and place and _norm_theme_text(entry.get("target_place")) == place:
            return {**entry, "duplicate_reason": "same place as a run started in parallel"}
    return None
