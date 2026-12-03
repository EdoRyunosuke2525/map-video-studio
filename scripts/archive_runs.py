"""Archive runs into git and free disk space by deleting their media.

    # what is using space, and what is archived / uploaded / pruned
    .venv\\Scripts\\python.exe scripts/archive_runs.py status

    # copy plan / script / specs / metadata (redacted) of every run to archive/runs/ + theme index
    .venv\\Scripts\\python.exe scripts/archive_runs.py archive --all

    # archive, then delete videos / narration / downloaded images of runs whose main video is on
    # YouTube (add --include-unpublished to also prune runs that were never uploaded)
    .venv\\Scripts\\python.exe scripts/archive_runs.py prune --all --dry-run
    .venv\\Scripts\\python.exe scripts/archive_runs.py prune --all

    # bring a pruned / deleted run back for a re-render (voice → assets → render)
    .venv\\Scripts\\python.exe scripts/archive_runs.py restore --run-id 20261128_matsuyama-vs-takamatsu-shikoku

    # regenerable caches: Remotion staging, GSI raster tiles, TTS audio cache
    .venv\\Scripts\\python.exe scripts/archive_runs.py caches --run-assets --tiles --tts --dry-run

The archive (archive/runs/<run_id>/ + archive/theme_index.json) is tracked in git, so commit it
after archiving. archive/private/ (publish ledgers with YouTube ids) stays local (gitignored).
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from src.config import load_config  # noqa: E402
from src.theme_registry import default_archive_dir  # noqa: E402
from src.run_archive import (  # noqa: E402
    archive_run,
    load_index,
    mark_pruned,
    prune_blockers,
    prune_candidates,
    prune_run_media,
    restore_run,
    upload_state,
)

CACHE_DIRS = {
    "run_assets": "remotion/public/run_assets",
    "tiles": "runs/.tile_cache",
    "tts": "runs/.tts_cache",
}


def _size(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _mb(n: int) -> str:
    return f"{n / 1024 / 1024:,.1f} MB"


def _run_dirs(runs_dir: Path, run_ids: list[str] | None) -> list[Path]:
    if run_ids:
        out = []
        for rid in run_ids:
            path = runs_dir / rid
            if not path.is_dir():
                raise SystemExit(f"run not found: {path}")
            out.append(path)
        return out
    return sorted(p for p in runs_dir.iterdir() if p.is_dir() and not p.name.startswith("."))


def cmd_status(cfg, args) -> int:
    archive = default_archive_dir(cfg.runs_dir)
    index = {r["run_id"]: r for r in load_index(archive)["runs"]}
    total = 0
    print(f"{'run_id':48} {'size':>11} {'media':>11}  archived uploaded pruned")
    for run in _run_dirs(cfg.runs_dir, None):
        size = _size(run)
        media = sum(_size(p) for p in prune_candidates(run))
        total += size
        rec = index.get(run.name, {})
        state = upload_state(run)
        print(
            f"{run.name[:48]:48} {_mb(size):>11} {_mb(media):>11}  "
            f"{'yes' if rec else 'no':8} {state['main']:8} {'yes' if (run / 'MEDIA_PRUNED.json').exists() else ''}"
        )
    only_archived = [rid for rid in index if not (cfg.runs_dir / rid).exists()]
    for rid in only_archived:
        print(f"{rid[:48]:48} {'(archive only)':>11}")
    print(f"runs total: {_mb(total)}")
    for name, rel in CACHE_DIRS.items():
        print(f"cache {name:10} {_mb(_size(cfg.repo_root / rel)):>11}  ({rel})")
    return 0


def cmd_archive(cfg, args) -> int:
    archive = default_archive_dir(cfg.runs_dir)
    for run in _run_dirs(cfg.runs_dir, args.run_id if not args.all else None):
        try:
            rec = archive_run(run, archive)
        except FileNotFoundError as exc:
            print(f"[archive] skip {run.name}: {exc}")
            continue
        print(f"[archive] {run.name}: {rec['archived_files']} files 「{rec.get('title', '')[:40]}」")
    return 0


def cmd_prune(cfg, args) -> int:
    archive = default_archive_dir(cfg.runs_dir)
    min_age = args.min_age_hours
    if min_age is None:
        min_age = float((cfg.raw.get("archive") or {}).get("prune_min_age_hours", 6))
    freed_total = 0
    for run in _run_dirs(cfg.runs_dir, args.run_id if not args.all else None):
        if not prune_candidates(run):
            continue
        try:
            archive_run(run, archive)  # always refresh the archive right before deleting media
        except FileNotFoundError as exc:
            print(f"[prune] skip {run.name}: {exc}")
            continue
        blockers = prune_blockers(run, archive, include_unpublished=args.include_unpublished, min_age_hours=min_age)
        if blockers:
            print(f"[prune] skip {run.name}: " + "; ".join(blockers))
            continue
        result = prune_run_media(run, dry_run=args.dry_run)
        freed_total += result["freed_bytes"]
        if not args.dry_run:
            mark_pruned(archive, run.name)
        verb = "would free" if args.dry_run else "freed"
        print(f"[prune] {run.name}: {verb} {_mb(result['freed_bytes'])} ({len(result['paths'])} paths)")
    print(f"[prune] {'would free' if args.dry_run else 'freed'} {_mb(freed_total)} in total")
    return 0


def cmd_restore(cfg, args) -> int:
    archive = default_archive_dir(cfg.runs_dir)
    for rid in args.run_id or []:
        dest = restore_run(archive, cfg.runs_dir, rid, overwrite=args.overwrite)
        print(
            f"[restore] {rid} → {dest}\n  re-render: .venv\\Scripts\\python.exe pipeline.py voice --run-id {rid}; "
            f".venv\\Scripts\\python.exe pipeline.py assets --run-id {rid}; "
            f".venv\\Scripts\\python.exe pipeline.py render --run-id {rid}"
        )
    return 0


def cmd_caches(cfg, args) -> int:
    chosen = [name for name in CACHE_DIRS if getattr(args, name)]
    if not chosen:
        print("choose at least one of --run-assets --tiles --tts")
        return 1
    for name in chosen:
        path = cfg.repo_root / CACHE_DIRS[name]
        size = _size(path)
        if args.dry_run:
            print(f"[caches] would clear {CACHE_DIRS[name]} ({_mb(size)})")
            continue
        locked: list[str] = []
        if path.exists():
            # Best effort: a running engine keeps its log open (runs/.tts_cache/aivisspeech_engine.log).
            shutil.rmtree(path, onexc=lambda _fn, p, _exc: locked.append(Path(p).name))
            path.mkdir(parents=True, exist_ok=True)
        freed = size - _size(path)
        note = f"; kept {len(locked)} file(s) in use: {', '.join(locked[:3])}" if locked else ""
        print(f"[caches] cleared {CACHE_DIRS[name]} ({_mb(freed)}{note})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="sizes and archive / upload / prune state of every run")
    for name in ("archive", "prune", "restore"):
        p = sub.add_parser(name)
        p.add_argument("--run-id", action="append", help="run id (repeatable)")
        if name != "restore":
            p.add_argument("--all", action="store_true", help="every run under runs/")
    prune = sub.choices["prune"]
    prune.add_argument("--dry-run", action="store_true")
    prune.add_argument("--include-unpublished", action="store_true", help="also prune runs never uploaded to YouTube")
    prune.add_argument("--min-age-hours", type=float, default=None)
    sub.choices["restore"].add_argument("--overwrite", action="store_true")
    caches = sub.add_parser("caches", help="clear regenerable caches")
    caches.add_argument("--run-assets", dest="run_assets", action="store_true")
    caches.add_argument("--tiles", action="store_true")
    caches.add_argument("--tts", action="store_true")
    caches.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.command in {"archive", "prune"} and not (args.all or args.run_id):
        parser.error("pass --run-id <id> or --all")
    if args.command == "restore" and not args.run_id:
        parser.error("pass --run-id <id>")
    cfg = load_config(load_env=False)
    return {"status": cmd_status, "archive": cmd_archive, "prune": cmd_prune, "restore": cmd_restore, "caches": cmd_caches}[
        args.command
    ](cfg, args)


if __name__ == "__main__":
    sys.exit(main())
