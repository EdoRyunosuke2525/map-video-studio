"""Run archive: keep every video's data + generation script in git, delete the heavy media.

A finished run weighs 0.3–0.9 GB (``out/video.mp4`` alone 0.3–0.6 GB, plus narration WAVs,
downloaded images, map tiles and 3D Earth clips), while everything needed to know *what* was
made and to *re-make* it is ~1 MB of JSON. ``archive_run`` copies that allowlisted, lightweight
part to ``archive/runs/<run_id>/`` (tracked in git) and records the theme in
``archive/theme_index.json`` so theme de-duplication keeps working after the run folder is
emptied (:mod:`src.theme_registry`). ``prune_run_media`` then deletes only the regenerable /
already-published media.

The repository is public, so archived files are redacted: YouTube video ids / URLs (unlisted
review uploads must not leak) and process details are removed. The publish ledger, which needs
the ids for scheduling and re-linking, is copied to ``archive/private/<run_id>/`` (gitignored).

Restore: ``restore_run`` copies the archive back into ``runs/<run_id>/`` (map data un-gzipped),
after which ``pipeline.py voice`` → ``assets`` → ``render --run-id <run_id>`` rebuilds the video.
"""

from __future__ import annotations

import gzip
import json
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from src.theme_registry import INDEX_NAME

JST = timezone(timedelta(hours=9))
ARCHIVE_VERSION = 1

# Small text artifacts copied verbatim (after redaction). Globs are relative to the run root.
ARCHIVE_GLOBS: tuple[str, ...] = (
    "01_plan.json",
    "02_script.json",
    "05_timings.json",
    "06_thumbnail.json",
    "render_request.json",
    "04_assets/credits.json",
    "04_assets/sources.json",
    "04_assets/description.txt",
    "04_assets/fetch_assets.py",
    "04_assets/coastline_check.json",
    "07_shorts/shorts.json",
    "07_shorts/*/timeline.json",
    "out/description.txt",
    "out/youtube_metadata.json",
    "out/youtube_post.txt",
    "out/shorts/*/youtube_metadata.json",
    "out/shorts/*/youtube_post.txt",
    "logs/theme_selection.json",
    "logs/run_meta.json",
    "logs/llm_usage.jsonl",
)
# Larger JSON that is worth keeping (re-render without re-fetching GIS data) → gzip.
ARCHIVE_GZIP: tuple[str, ...] = ("04_assets/map_data.json",)
THUMBNAIL_SOURCE = "out/thumbnail.png"
THUMBNAIL_ARCHIVE = "thumbnail.jpg"
THUMBNAIL_WIDTH = 960

# Media deleted by prune_run_media (everything here is published or regenerable from the archive).
PRUNE_GLOBS: tuple[str, ...] = (
    "out/*.mp4",
    "out/shorts/*/*.mp4",
    "03_audio",
    "04_assets/images",
    "04_assets/maps",
    "04_assets/earth",
    "04_assets/audio",
    "07_shorts/*/audio",
)
PRUNE_MARKER = "MEDIA_PRUNED.json"

# JSON keys never written to the public archive.
REDACT_KEYS = frozenset(
    {"youtube_video_id", "youtube_url", "main_video_id", "main_video_url", "video_id", "url", "pid"}
)
_YT_URL = re.compile(
    r"https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?v=|shorts/|embed/)|youtu\.be/)[A-Za-z0-9_-]{6,}[^\s\"'<>)]*"
)
_URL_KEYS_KEEP_PATTERN = re.compile(r"(?:youtube\.com|youtu\.be)")


def now_iso() -> str:
    return datetime.now(JST).replace(microsecond=0).isoformat()


def archive_root(repo_root: Path) -> Path:
    return repo_root / "archive"


# Local absolute paths leak the Windows user name: C:\Users\<name>\... → <repo>/... or <home>/...
# `[\\/]+` also matches the doubled backslashes of JSON-encoded text (logs/*.jsonl).
_REPO_PATH = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+[^\\/\"'\s]+(?:[\\/]+[^\\/\"'\s]+)*?[\\/]+map-video-studio")
_HOME_PATH = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+[^\\/\"'\s]+")


def redact_text(text: str) -> str:
    text = _YT_URL.sub("<youtube-url>", text)
    text = _REPO_PATH.sub("<repo>", text)
    return _HOME_PATH.sub("<home>", text)


def redact_json(value: Any) -> Any:
    """Drop YouTube ids / URLs and process ids, keep every other field (sources' URLs stay)."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key in REDACT_KEYS:
                if key == "url" and not (isinstance(item, str) and _URL_KEYS_KEEP_PATTERN.search(item)):
                    out[key] = item  # a source / image URL, not a YouTube link
                continue
            out[key] = redact_json(item)
        return out
    if isinstance(value, list):
        return [redact_json(v) for v in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def _redacted_bytes(path: Path) -> bytes:
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix == ".json":
        try:
            return (json.dumps(redact_json(json.loads(text)), ensure_ascii=False, indent=1) + "\n").encode("utf-8")
        except json.JSONDecodeError:
            pass
    if path.suffix == ".jsonl":
        lines = []
        for line in text.splitlines():
            try:
                lines.append(json.dumps(redact_json(json.loads(line)), ensure_ascii=False))
            except json.JSONDecodeError:
                lines.append(redact_text(line))
        return ("\n".join(lines) + "\n").encode("utf-8")
    return redact_text(text).encode("utf-8")


def _expand(run_root: Path, patterns: Iterable[str]) -> list[Path]:
    found: list[Path] = []
    for pattern in patterns:
        found.extend(sorted(p for p in run_root.glob(pattern) if p.exists()))
    return found


def _load_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def upload_state(run_root: Path) -> dict[str, Any]:
    """{'main': 'uploaded'|..., 'shorts_uploaded': n, 'privacy': 'unlisted'} from the ledger (no ids)."""
    ledger = _load_json(run_root / "publish_ledger.json")
    entries = ledger.get("entries") if isinstance(ledger.get("entries"), dict) else {}
    main = entries.get("main") or {}
    shorts = [e for k, e in entries.items() if k.startswith("short") and isinstance(e, dict)]
    return {
        "main": str(main.get("status") or "none"),
        "privacy": str(main.get("privacy_status") or ""),
        "publish_at": str(main.get("publish_at") or ""),
        "shorts_uploaded": sum(1 for e in shorts if e.get("status") == "uploaded"),
    }


def theme_record(run_root: Path) -> dict[str, Any]:
    """Index entry for one run: theme fields used by de-duplication + a few stats (no ids)."""
    plan = _load_json(run_root / "01_plan.json")
    meta = _load_json(run_root / "logs" / "run_meta.json")
    theme = plan.get("theme") if isinstance(plan.get("theme"), dict) else {}
    rec: dict[str, Any] = {
        "run_id": run_root.name,
        "title": theme.get("title") or meta.get("theme_title", ""),
        "theme_slug": theme.get("theme_slug") or meta.get("theme_slug", ""),
        "target_place": theme.get("target_place") or meta.get("target_place", ""),
    }
    for key in ("featured_places", "format_type", "hook_angle", "region", "core_question", "key_question"):
        value = theme.get(key) or meta.get(key)
        if value:
            rec[key] = value
    if meta.get("genre"):
        rec["genre"] = meta["genre"]
    timings = _load_json(run_root / "05_timings.json")
    total = timings.get("total_duration_sec") or meta.get("total_duration_sec")
    if total:
        rec["duration_sec"] = round(float(total), 1)
    script = _load_json(run_root / "02_script.json")
    scenes = [s for s in (script.get("scenes") or []) if isinstance(s, dict)] if script else []
    if scenes:
        rec["scene_count"] = len(scenes)
    video_meta = _load_json(run_root / "out" / "youtube_metadata.json")
    if video_meta.get("title") and video_meta.get("title") != rec["title"]:
        rec["youtube_title"] = video_meta["title"]
    rec["upload"] = upload_state(run_root)
    return rec


def load_index(archive_dir: Path) -> dict[str, Any]:
    data = _load_json(archive_dir / INDEX_NAME)
    runs = data.get("runs") if isinstance(data.get("runs"), list) else []
    return {"version": ARCHIVE_VERSION, "runs": [r for r in runs if isinstance(r, dict) and r.get("run_id")]}


def save_index(archive_dir: Path, index: dict[str, Any]) -> None:
    archive_dir.mkdir(parents=True, exist_ok=True)
    index["runs"] = sorted(index["runs"], key=lambda r: str(r["run_id"]))
    index["updated_at"] = now_iso()
    (archive_dir / INDEX_NAME).write_text(json.dumps(index, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _save_thumbnail(src: Path, dst: Path) -> bool:
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - Pillow is a pipeline dependency
        return False
    with Image.open(src) as img:
        img = img.convert("RGB")
        if img.width > THUMBNAIL_WIDTH:
            img = img.resize((THUMBNAIL_WIDTH, round(img.height * THUMBNAIL_WIDTH / img.width)), Image.LANCZOS)
        img.save(dst, "JPEG", quality=82, optimize=True, progressive=True)
    return True


def archive_run(run_root: Path, archive_dir: Path) -> dict[str, Any]:
    """Copy the lightweight, redacted artifacts of one run into ``archive_dir`` and index it."""
    run_root = run_root.resolve()
    if not (run_root / "01_plan.json").exists() and not (run_root / "logs" / "run_meta.json").exists():
        raise FileNotFoundError(f"{run_root.name}: no 01_plan.json / run_meta.json — nothing to archive")
    dest = archive_dir / "runs" / run_root.name
    dest.mkdir(parents=True, exist_ok=True)
    files: list[str] = []
    for src in _expand(run_root, ARCHIVE_GLOBS):
        if not src.is_file():
            continue
        rel = src.relative_to(run_root).as_posix()
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(_redacted_bytes(src))
        files.append(rel)
    for src in _expand(run_root, ARCHIVE_GZIP):
        rel = src.relative_to(run_root).as_posix()
        out = dest / (rel + ".gz")
        out.parent.mkdir(parents=True, exist_ok=True)
        # mtime=0 → byte-identical output for unchanged input (no git churn on re-archive).
        with gzip.GzipFile(out, "wb", compresslevel=9, mtime=0) as fh:
            fh.write(_redacted_bytes(src))
        files.append(rel + ".gz")
    thumb = run_root / THUMBNAIL_SOURCE
    if thumb.is_file() and _save_thumbnail(thumb, dest / THUMBNAIL_ARCHIVE):
        files.append(THUMBNAIL_ARCHIVE)
    ledger = run_root / "publish_ledger.json"
    if ledger.is_file():
        private = archive_dir / "private" / run_root.name
        private.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ledger, private / "publish_ledger.json")

    record = theme_record(run_root)
    record["archived_at"] = now_iso()
    record["archived_files"] = len(files)
    marker = _load_json(run_root / PRUNE_MARKER)
    if marker.get("pruned_at"):
        record["media_pruned_at"] = marker["pruned_at"]
    index = load_index(archive_dir)
    previous = next((r for r in index["runs"] if r["run_id"] == record["run_id"]), {})
    if previous.get("media_pruned_at") and "media_pruned_at" not in record:
        record["media_pruned_at"] = previous["media_pruned_at"]
    index["runs"] = [r for r in index["runs"] if r["run_id"] != record["run_id"]] + [record]
    save_index(archive_dir, index)
    (dest / "ARCHIVE.json").write_text(
        json.dumps({"version": ARCHIVE_VERSION, "run_id": run_root.name, "files": files}, ensure_ascii=False, indent=1)
        + "\n",
        encoding="utf-8",
    )
    return record


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def prune_candidates(run_root: Path) -> list[Path]:
    return [p for p in _expand(run_root, PRUNE_GLOBS) if p.exists()]


def prune_blockers(
    run_root: Path,
    archive_dir: Path,
    *,
    include_unpublished: bool = False,
    min_age_hours: float = 6.0,
) -> list[str]:
    """Reasons not to delete this run's media (empty list → safe)."""
    reasons: list[str] = []
    index = {r["run_id"]: r for r in load_index(archive_dir)["runs"]}
    if run_root.name not in index or not (archive_dir / "runs" / run_root.name / "02_script.json").exists():
        reasons.append("not archived (or no 02_script.json in the archive)")
    state = upload_state(run_root)
    if not include_unpublished and state["main"] != "uploaded":
        reasons.append(f"main video not uploaded (ledger: {state['main']})")
    if state["main"] == "uploading":
        reasons.append("an upload is in progress / was interrupted")
    newest = max((p.stat().st_mtime for p in run_root.rglob("*") if p.is_file()), default=0.0)
    age_h = (datetime.now().timestamp() - newest) / 3600 if newest else 1e9
    if age_h < min_age_hours:
        reasons.append(f"modified {age_h:.1f} h ago (< {min_age_hours:g} h; may still be in use)")
    return reasons


def prune_run_media(run_root: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Delete the media listed in PRUNE_GLOBS; leave JSON, thumbnails and the ledger in place."""
    targets = prune_candidates(run_root)
    freed = sum(_size(p) for p in targets)
    rels = [p.relative_to(run_root).as_posix() for p in targets]
    if not dry_run:
        for path in targets:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        marker = _load_json(run_root / PRUNE_MARKER)
        history = marker.get("history") if isinstance(marker.get("history"), list) else []
        history.append({"pruned_at": now_iso(), "freed_bytes": freed, "paths": rels})
        (run_root / PRUNE_MARKER).write_text(
            json.dumps({"pruned_at": now_iso(), "history": history}, ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8",
        )
    return {"run_id": run_root.name, "freed_bytes": freed, "paths": rels, "dry_run": dry_run}


def mark_pruned(archive_dir: Path, run_id: str) -> None:
    index = load_index(archive_dir)
    for rec in index["runs"]:
        if rec["run_id"] == run_id:
            rec["media_pruned_at"] = now_iso()
    save_index(archive_dir, index)


def restore_run(archive_dir: Path, runs_dir: Path, run_id: str, *, overwrite: bool = False) -> Path:
    """Copy an archived run back to ``runs/<run_id>/`` (map data un-gzipped) for re-rendering."""
    src = archive_dir / "runs" / run_id
    if not src.is_dir():
        raise FileNotFoundError(f"archive has no run {run_id}")
    dest = runs_dir / run_id
    for path in sorted(p for p in src.rglob("*") if p.is_file()):
        rel = path.relative_to(src).as_posix()
        if rel in {"ARCHIVE.json", THUMBNAIL_ARCHIVE}:
            continue
        target = dest / (rel[:-3] if rel.endswith(".gz") else rel)
        if target.exists() and not overwrite:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if rel.endswith(".gz"):
            with gzip.open(path, "rb") as fh:
                target.write_bytes(fh.read())
        else:
            shutil.copy2(path, target)
    private_ledger = archive_dir / "private" / run_id / "publish_ledger.json"
    if private_ledger.is_file() and (overwrite or not (dest / "publish_ledger.json").exists()):
        shutil.copy2(private_ledger, dest / "publish_ledger.json")
    return dest


__all__ = [
    "ARCHIVE_GLOBS",
    "PRUNE_GLOBS",
    "archive_root",
    "archive_run",
    "load_index",
    "mark_pruned",
    "prune_blockers",
    "prune_candidates",
    "prune_run_media",
    "redact_json",
    "redact_text",
    "restore_run",
    "theme_record",
    "upload_state",
]
