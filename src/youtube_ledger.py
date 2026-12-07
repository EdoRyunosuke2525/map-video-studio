"""Per-run YouTube publish ledger (``runs/<run_id>/publish_ledger.json``).

The ledger lives in the run root (not ``out/``, which ``fetch-render`` overwrites from the
GitHub Actions artifact) and records, per upload kind (``main`` / ``short_01`` / ``short_02``):
video_id, publish_at, privacy, upload status, related-video link status and the main video id.
It never stores credentials. Scheduling scans every run's ledger, so no shared global file is
needed and run isolation is preserved.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from src.file_lock import atomic_write_text
from src.youtube_schedule import JST

LEDGER_NAME = "publish_ledger.json"
LEDGER_VERSION = 1

STATUS_UPLOADED = "uploaded"
STATUS_UPLOADING = "uploading"
STATUS_FAILED = "failed"
STATUS_PLANNED = "planned"

LINK_API = "api_linked"
LINK_DESCRIPTION = "description_linked"
LINK_PENDING = "pending_main_video"
LINK_FAILED = "failed"
LINK_NOT_APPLICABLE = "not_applicable"

PLAYLIST_ADDED = "added"
PLAYLIST_ALREADY_PRESENT = "already_in_playlist"
PLAYLIST_SKIPPED = "skipped"
PLAYLIST_FAILED = "failed"


def ledger_path(run_root: Path) -> Path:
    return run_root / LEDGER_NAME


def now_iso() -> str:
    return datetime.now(JST).replace(microsecond=0).isoformat()


def empty_ledger(run_id: str) -> dict[str, Any]:
    return {"version": LEDGER_VERSION, "run_id": run_id, "updated_at": now_iso(), "main_video_id": "", "entries": {}}


def load_ledger(run_root: Path, run_id: str) -> dict[str, Any]:
    path = ledger_path(run_root)
    if not path.is_file():
        return empty_ledger(run_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        backup = path.with_suffix(".corrupt.json")
        path.replace(backup)
        print(f"[upload] warning: unreadable ledger moved to {backup.name}; starting a new one", flush=True)
        return empty_ledger(run_id)
    data.setdefault("version", LEDGER_VERSION)
    data.setdefault("run_id", run_id)
    data.setdefault("main_video_id", "")
    data.setdefault("entries", {})
    return data


def save_ledger(run_root: Path, ledger: dict[str, Any], schema_path: Path | None = None) -> Path:
    ledger["updated_at"] = now_iso()
    if schema_path is not None and schema_path.is_file():
        from src.schema_validator import assert_valid_json

        assert_valid_json(ledger, schema_path)
    path = ledger_path(run_root)
    atomic_write_text(path, json.dumps(ledger, ensure_ascii=False, indent=2) + "\n")
    return path


def get_entry(ledger: dict[str, Any], kind: str) -> dict[str, Any] | None:
    entry = (ledger.get("entries") or {}).get(kind)
    return entry if isinstance(entry, dict) else None


def update_entry(ledger: dict[str, Any], kind: str, **fields: Any) -> dict[str, Any]:
    entries = ledger.setdefault("entries", {})
    entry = entries.setdefault(kind, {"kind": kind})
    for key, value in fields.items():
        if value is not None:
            entry[key] = value
    entry["updated_at"] = now_iso()
    return entry


def is_uploaded(entry: dict[str, Any] | None) -> bool:
    return bool(entry and entry.get("status") == STATUS_UPLOADED and entry.get("video_id"))


def file_fingerprint(path: Path, head_bytes: int = 8 * 1024 * 1024) -> dict[str, Any]:
    """Cheap fingerprint (size + sha256 of the first 8 MiB) to notice re-rendered files."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        digest.update(fh.read(head_bytes))
    return {"size": path.stat().st_size, "sha256_head": digest.hexdigest()}


def scheduled_main_times(runs_dir: Path, *, exclude_run_id: str | None = None) -> list[str]:
    """publish_at of every scheduled/uploaded main video across all runs (for date de-duplication)."""
    out: list[str] = []
    if not runs_dir.is_dir():
        return out
    for path in sorted(runs_dir.glob(f"*/{LEDGER_NAME}")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if exclude_run_id and data.get("run_id") == exclude_run_id:
            continue
        main = (data.get("entries") or {}).get("main") or {}
        if main.get("publish_at") and main.get("status") in {STATUS_UPLOADED, STATUS_UPLOADING}:
            out.append(str(main["publish_at"]))
    return out
