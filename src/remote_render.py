"""Helpers for offloading heavy Remotion rendering to GitHub Actions."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from src.run_manager import RunPaths

_EXCLUDED_ASSET_FILENAMES = {"fetch_assets.py"}
_EXCLUDED_RUN_SUBDIRS = {"out", "logs", ".tile_cache", ".tts_cache"}


def collect_remote_render_files(
    run_paths: RunPaths,
    repo_root: Path,
    include_assets: bool = False,
) -> dict[str, Any]:
    """Collect run files needed for GitHub Actions rendering while excluding heavy/local artifacts."""
    for required in (run_paths.script_file, run_paths.timings_file):
        if not required.exists():
            raise FileNotFoundError(
                f"Required file '{required.name}' is missing in {run_paths.root}. Run earlier stages first."
            )

    audio_files = sorted(
        p for p in run_paths.audio_dir.rglob("*") if p.is_file()
    ) if run_paths.audio_dir.exists() else []
    if not audio_files:
        raise FileNotFoundError(
            f"No synthesized audio files found in {run_paths.audio_dir}. Run 'voice' stage first."
        )

    selected: list[Path] = []
    if run_paths.plan_file.exists():
        selected.append(run_paths.plan_file)
    selected.append(run_paths.script_file)
    selected.append(run_paths.timings_file)
    selected.extend(audio_files)

    warnings: list[str] = []
    earth_mp4s = (
        sorted(run_paths.earth_dir.glob("*.mp4"))
        if run_paths.earth_dir.exists()
        else []
    )
    if not include_assets and earth_mp4s:
        warnings.append(
            "Custom 3D Earth MP4 files exist in 04_assets/earth/; pass --include-assets if you want to upload them."
        )

    if include_assets and run_paths.assets_dir.exists():
        for asset_file in sorted(run_paths.assets_dir.rglob("*")):
            if not asset_file.is_file():
                continue
            if asset_file.name in _EXCLUDED_ASSET_FILENAMES:
                continue
            rel_parts = set(asset_file.relative_to(run_paths.root).parts)
            if rel_parts & _EXCLUDED_RUN_SUBDIRS:
                continue
            if asset_file.suffix.lower() == ".mp4" and asset_file.parent != run_paths.earth_dir:
                continue
            selected.append(asset_file)

    resolved_root = repo_root.resolve()
    rel_paths: list[str] = []
    total_bytes = 0
    seen: set[str] = set()
    for file_path in selected:
        resolved = file_path.resolve()
        try:
            rel = resolved.relative_to(resolved_root).as_posix()
        except ValueError:
            rel = resolved.as_posix()
        if rel in seen:
            continue
        seen.add(rel)
        rel_paths.append(rel)
        total_bytes += resolved.stat().st_size

    total_mb = round(total_bytes / (1024 * 1024), 2)
    if total_mb > 80.0:
        warnings.append(
            f"Staged payload is {total_mb} MB (>80 MB). Prefer omitting --include-assets so GitHub Actions regenerates GSI/image assets."
        )

    return {
        "run_id": run_paths.run_id,
        "include_assets": include_assets,
        "files": rel_paths,
        "file_count": len(rel_paths),
        "total_bytes": total_bytes,
        "total_mb": total_mb,
        "warnings": warnings,
    }


def _run_git(repo_root: Path, args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=check,
    )


def prepare_remote_render(
    run_paths: RunPaths,
    repo_root: Path,
    *,
    include_assets: bool = False,
    branch: str | None = None,
    push: bool = False,
    trigger: bool = False,
    dry_run: bool = False,
    crf: int = 22,
    concurrency: int = 2,
) -> dict[str, Any]:
    """Stage run inputs onto a dedicated render/<run_id> branch for GitHub Actions rendering."""
    manifest = collect_remote_render_files(run_paths, repo_root, include_assets=include_assets)
    target_branch = branch or f"render/{run_paths.run_id}"

    result: dict[str, Any] = {
        **manifest,
        "branch": target_branch,
        "dry_run": dry_run,
        "pushed": False,
        "triggered": False,
    }

    if dry_run:
        return result

    status = _run_git(repo_root, ["status", "--porcelain"]).stdout.strip()
    if status:
        raise RuntimeError(
            "Working tree has uncommitted changes. Commit or stash your code changes before running prepare-remote without --dry-run."
        )

    current_branch = _run_git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    branch_exists = _run_git(
        repo_root, ["show-ref", "--verify", f"refs/heads/{target_branch}"], check=False
    ).returncode == 0
    if current_branch != target_branch:
        if branch_exists:
            _run_git(repo_root, ["checkout", target_branch])
        else:
            _run_git(repo_root, ["checkout", "-b", target_branch])

    _run_git(repo_root, ["add", "-f", "--", *manifest["files"]])
    staged_diff = _run_git(repo_root, ["diff", "--cached", "--name-only"]).stdout.strip()
    if staged_diff:
        _run_git(
            repo_root,
            ["commit", "-m", f"chore(render): stage run inputs for {run_paths.run_id}"],
        )

    if push:
        _run_git(repo_root, ["push", "-u", "origin", target_branch])
        result["pushed"] = True

    if trigger:
        gh_exe = shutil.which("gh")
        if not gh_exe:
            result["warnings"].append(
                "`gh` CLI not found; trigger workflow manually or push branch `render/<run_id>`."
            )
        else:
            subprocess.run(
                [
                    gh_exe,
                    "workflow",
                    "run",
                    "render.yml",
                    "--ref",
                    target_branch,
                    "-f",
                    f"run_id={run_paths.run_id}",
                    "-f",
                    f"refresh_assets={'false' if include_assets else 'true'}",
                    "-f",
                    f"crf={crf}",
                    "-f",
                    f"concurrency={concurrency}",
                ],
                cwd=str(repo_root),
                check=True,
            )
            result["triggered"] = True

    return result


def fetch_remote_render(
    run_paths: RunPaths,
    repo_root: Path,
    workflow_run_id: str | None = None,
) -> dict[str, Any]:
    """Download rendered video.mp4 & description.txt from GitHub Actions artifacts via `gh`."""
    gh_exe = shutil.which("gh")
    artifact_name = f"render-{run_paths.run_id}"
    if not gh_exe:
        return {
            "downloaded": False,
            "artifact_name": artifact_name,
            "out_dir": str(run_paths.out_dir),
            "message": (
                f"`gh` CLI not installed. Download artifact '{artifact_name}' from GitHub Actions UI "
                f"and extract video.mp4 / description.txt into {run_paths.out_dir}"
            ),
        }

    wf_id = workflow_run_id
    if not wf_id:
        list_proc = subprocess.run(
            [
                gh_exe,
                "run",
                "list",
                "--workflow",
                "render.yml",
                "--status",
                "completed",
                "--limit",
                "15",
                "--json",
                "databaseId,headBranch,conclusion,displayTitle,createdAt",
            ],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        runs = json.loads(list_proc.stdout or "[]")
        expected_branch = f"render/{run_paths.run_id}"
        matched = [
            r for r in runs
            if r.get("conclusion") == "success"
            and (
                r.get("headBranch") == expected_branch
                or run_paths.run_id in (r.get("displayTitle") or "")
            )
        ]
        if not matched:
            matched = [r for r in runs if r.get("conclusion") == "success"]
        if not matched:
            raise RuntimeError(
                f"No successful render.yml workflow run found for '{run_paths.run_id}'."
            )
        wf_id = str(matched[0]["databaseId"])

    run_paths.out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            gh_exe,
            "run",
            "download",
            wf_id,
            "-n",
            artifact_name,
            "-D",
            str(run_paths.out_dir),
        ],
        cwd=str(repo_root),
        check=True,
    )
    return {
        "downloaded": True,
        "workflow_run_id": wf_id,
        "artifact_name": artifact_name,
        "out_dir": str(run_paths.out_dir),
        "video_exists": run_paths.video_file.exists(),
        "description_exists": run_paths.description_file.exists(),
    }
