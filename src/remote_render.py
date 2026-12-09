"""Helpers for offloading heavy Remotion rendering to GitHub Actions."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from src.file_lock import file_lock
from src.run_manager import RunPaths

_EXCLUDED_ASSET_FILENAMES = {"fetch_assets.py"}
_EXCLUDED_RUN_SUBDIRS = {"out", "logs", ".tile_cache", ".tts_cache"}
# Parallel `--remote-render` processes share one git repository; the lock covers staging and
# `git push`, which can take minutes for audio-heavy runs, so waiters need a generous timeout.
GIT_LOCK_TIMEOUT_SEC = 1800.0
RENDER_TARGETS = ("main", "shorts", "all")
RENDER_REQUEST_FILENAME = "render_request.json"


def write_render_request(run_paths: RunPaths, target: str) -> Path:
    """`runs/<run_id>/render_request.json` tells a push-triggered workflow what to render."""
    if target not in RENDER_TARGETS:
        raise ValueError(f"Unknown render target '{target}'. Use one of {RENDER_TARGETS}.")
    path = run_paths.root / RENDER_REQUEST_FILENAME
    path.write_text(json.dumps({"target": target}, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def collect_remote_render_files(
    run_paths: RunPaths,
    repo_root: Path,
    include_assets: bool = False,
    target: str = "main",
    include_user_bgm: bool = True,
) -> dict[str, Any]:
    """Collect run files needed for GitHub Actions rendering while excluding heavy/local artifacts.

    `target`: "main" (long-form video + thumbnails), "shorts" (07_shorts spec/audio only) or
    "all". Shorts are always narrated locally, so their audio + timelines are staged.
    """
    if target not in RENDER_TARGETS:
        raise ValueError(f"Unknown render target '{target}'. Use one of {RENDER_TARGETS}.")
    for required in (run_paths.script_file, run_paths.timings_file):
        if not required.exists():
            raise FileNotFoundError(
                f"Required file '{required.name}' is missing in {run_paths.root}. Run earlier stages first."
            )

    audio_files = sorted(
        p for p in run_paths.audio_dir.rglob("*") if p.is_file()
    ) if run_paths.audio_dir.exists() else []
    if target == "shorts":
        audio_files = []  # the long-form narration is not needed to render Shorts
    elif not audio_files:
        raise FileNotFoundError(
            f"No synthesized audio files found in {run_paths.audio_dir}. Run 'voice' stage first."
        )
    shorts_files: list[Path] = []
    if target in {"shorts", "all"}:
        if not run_paths.shorts_spec_file.exists():
            raise FileNotFoundError(
                f"{run_paths.shorts_spec_file} not found. Run `pipeline.py shorts --run-id {run_paths.run_id}` first."
            )
        shorts_files = sorted(p for p in run_paths.shorts_dir.rglob("*") if p.is_file())

    selected: list[Path] = []
    if run_paths.plan_file.exists():
        selected.append(run_paths.plan_file)
    selected.append(run_paths.script_file)
    selected.append(run_paths.timings_file)
    if run_paths.thumbnail_spec_file.exists():
        selected.append(run_paths.thumbnail_spec_file)
    selected.extend(audio_files)
    selected.extend(shorts_files)
    request_file = run_paths.root / RENDER_REQUEST_FILENAME
    if request_file.exists():
        selected.append(request_file)

    warnings: list[str] = []

    # User-placed shared audio tracks (e.g. BGMer) are excluded by default so third-party
    # BGM MP3s are not redistributed onto public Git branches (use secrets.BGM_DOWNLOAD_URL
    # on GitHub Actions or pass include_user_bgm=True / --include-user-bgm on private repos).
    if run_paths.credits_file.is_file():
        try:
            credits_obj = json.loads(run_paths.credits_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            credits_obj = {}
        skipped_bgm: list[str] = []
        for aud in credits_obj.get("audio") or []:
            if not isinstance(aud, dict) or aud.get("status") != "user_local":
                continue
            sf = str(aud.get("source_file") or "")
            if not sf:
                continue
            sf_path = Path(sf) if Path(sf).is_absolute() else (repo_root / sf)
            if sf_path.is_file() and sf_path.stat().st_size <= 20 * 1024 * 1024:
                if include_user_bgm:
                    selected.append(sf_path)
                else:
                    skipped_bgm.append(sf_path.name)
        if include_user_bgm:
            user_credits_file = repo_root / "assets" / "audio" / "credits.json"
            if user_credits_file.is_file():
                selected.append(user_credits_file)
        elif skipped_bgm:
            warnings.append(
                f"Skipped staging user_local BGM ({', '.join(skipped_bgm)}) to avoid redistributing "
                "third-party audio on public branches. Set GitHub Secret BGM_DOWNLOAD_URL or pass "
                "--include-user-bgm for private repos."
            )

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
        "target": target,
        "include_assets": include_assets,
        "files": rel_paths,
        "file_count": len(rel_paths),
        "total_bytes": total_bytes,
        "total_mb": total_mb,
        "warnings": warnings,
    }


def _git_lock_path(repo_root: Path) -> Path:
    git_dir = repo_root / ".git"
    if git_dir.is_dir():
        return git_dir / "remote_render.lock"
    return repo_root / ".remote_render.lock"


def _run_git(
    repo_root: Path,
    args: list[str],
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    retry_delays = (0.3, 0.7, 1.5)
    proc: subprocess.CompletedProcess[str] | None = None
    for attempt in range(len(retry_delays) + 1):
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo_root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0:
            return proc
        detail_lower = (proc.stderr or proc.stdout or "").lower()
        is_lock_err = any(
            tok in detail_lower
            for tok in ("index.lock", "cannot lock ref", "could not lock", "unable to create")
        )
        if not is_lock_err or attempt >= len(retry_delays):
            break
        time.sleep(retry_delays[attempt])
    assert proc is not None
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(
            f"git {' '.join(args)} failed (exit {proc.returncode})"
            + (f": {detail}" if detail else ".")
        )
    return proc


def _run_gh(
    repo_root: Path,
    gh_exe: str,
    args: list[str],
    *,
    capture_output: bool = True,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        [gh_exe, *args],
        cwd=str(repo_root),
        capture_output=capture_output,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(
            f"gh {' '.join(args)} failed (exit {proc.returncode})"
            + (f": {detail}" if detail else ".")
        )
    return proc


def preflight_remote_render(
    repo_root: Path,
    *,
    require_remote: bool = True,
    require_gh: bool = True,
    check_gh_auth: bool = False,
) -> dict[str, str]:
    """Validate git repository, remote 'origin', and GitHub CLI prerequisites early."""
    head_proc = _run_git(repo_root, ["rev-parse", "--verify", "HEAD"], check=False)
    if head_proc.returncode != 0:
        raise RuntimeError(
            "Repository has no commits yet. Make an initial commit before using remote render."
        )

    info: dict[str, str] = {"head_sha": head_proc.stdout.strip()}

    if require_remote:
        remote_proc = _run_git(repo_root, ["remote", "get-url", "origin"], check=False)
        if remote_proc.returncode != 0 or not remote_proc.stdout.strip():
            raise RuntimeError(
                "Git remote 'origin' is not configured. Add your GitHub repository remote "
                "(e.g. `git remote add origin https://github.com/<owner>/<repo>.git` and push your main branch) "
                "before using --remote-render / --push."
            )
        info["origin_url"] = remote_proc.stdout.strip()

    if require_gh:
        gh_exe = shutil.which("gh")
        if not gh_exe:
            raise RuntimeError(
                "`gh` CLI is required for remote rendering. Install GitHub CLI and run `gh auth login`."
            )
        info["gh_exe"] = gh_exe
        if check_gh_auth:
            auth_proc = subprocess.run(
                [gh_exe, "auth", "status"],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            combined = f"{auth_proc.stdout}\n{auth_proc.stderr}"
            if auth_proc.returncode != 0 and "not logged into" in combined.lower():
                raise RuntimeError(
                    "GitHub CLI (`gh`) is not authenticated. Run `gh auth login` before using --remote-render."
                )

    return info


def _stage_files_in_isolated_index(
    repo_root: Path,
    target_branch: str,
    files: list[str],
    commit_message: str,
    head_sha: str,
) -> tuple[str, bool]:
    """Create or update `target_branch` using a temporary index without switching working tree branch."""
    branch_exists = (
        _run_git(repo_root, ["show-ref", "--verify", f"refs/heads/{target_branch}"], check=False).returncode
        == 0
    )
    existing_branch_sha = ""
    if branch_exists:
        existing_branch_sha = _run_git(
            repo_root, ["rev-parse", f"refs/heads/{target_branch}"]
        ).stdout.strip()

    with tempfile.TemporaryDirectory(prefix="remote_render_idx_") as tmp_dir:
        tmp_index = Path(tmp_dir) / "index"
        idx_env = os.environ.copy()
        idx_env["GIT_INDEX_FILE"] = str(tmp_index)

        _run_git(repo_root, ["read-tree", head_sha], env=idx_env)
        chunk_size = 50
        for i in range(0, len(files), chunk_size):
            chunk = files[i : i + chunk_size]
            _run_git(repo_root, ["add", "-f", "--", *chunk], env=idx_env)

        new_tree_sha = _run_git(repo_root, ["write-tree"], env=idx_env).stdout.strip()

    if branch_exists:
        existing_tree_sha = _run_git(
            repo_root, ["rev-parse", f"{existing_branch_sha}^{{tree}}"]
        ).stdout.strip()
        if new_tree_sha == existing_tree_sha:
            return existing_branch_sha, False
        is_ancestor = (
            _run_git(
                repo_root,
                ["merge-base", "--is-ancestor", head_sha, existing_branch_sha],
                check=False,
            ).returncode
            == 0
        )
        parent_sha = existing_branch_sha if is_ancestor else head_sha
    else:
        parent_sha = head_sha

    commit_sha = _run_git(
        repo_root,
        ["commit-tree", new_tree_sha, "-p", parent_sha, "-m", commit_message],
    ).stdout.strip()
    _run_git(repo_root, ["update-ref", f"refs/heads/{target_branch}", commit_sha])
    return commit_sha, True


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
    target: str = "main",
    include_user_bgm: bool = True,
) -> dict[str, Any]:
    """Stage run inputs onto a dedicated render/<run_id> branch for GitHub Actions rendering."""
    if not dry_run:
        write_render_request(run_paths, target)
    manifest = collect_remote_render_files(
        run_paths,
        repo_root,
        include_assets=include_assets,
        target=target,
        include_user_bgm=include_user_bgm,
    )
    target_branch = branch or f"render/{run_paths.run_id}"

    result: dict[str, Any] = {
        **manifest,
        "branch": target_branch,
        "dry_run": dry_run,
        "pushed": False,
        "triggered": False,
        "commit_created": False,
    }

    if dry_run:
        return result

    with file_lock(_git_lock_path(repo_root), timeout_sec=GIT_LOCK_TIMEOUT_SEC):
        preflight = preflight_remote_render(
            repo_root,
            require_remote=push,
            require_gh=False,
        )
        head_sha = preflight["head_sha"]

        current_branch = _run_git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
        result["original_branch"] = current_branch
        status = _run_git(repo_root, ["status", "--porcelain"]).stdout.strip()
        commit_message = f"chore(render): stage run inputs for {run_paths.run_id}"

        if current_branch == target_branch:
            if status:
                raise RuntimeError(
                    f"Currently checked out on target branch '{target_branch}' with uncommitted changes. "
                    "Switch to your main branch or commit/stash changes before running prepare-remote."
                )
            _run_git(repo_root, ["add", "-f", "--", *manifest["files"]])
            staged_diff = _run_git(repo_root, ["diff", "--cached", "--name-only"]).stdout.strip()
            if staged_diff:
                _run_git(repo_root, ["commit", "-m", commit_message])
                result["commit_created"] = True
            result["head_sha"] = _run_git(repo_root, ["rev-parse", "HEAD"]).stdout.strip()
        else:
            if status:
                dirty_entries = [line.strip() for line in status.splitlines() if line.strip()]
                preview = ", ".join(dirty_entries[:5])
                if len(dirty_entries) > 5:
                    preview += f", ... (+{len(dirty_entries) - 5} more)"
                warning_msg = (
                    f"Working tree has uncommitted changes ({preview}). "
                    f"Staging onto '{target_branch}' from committed HEAD ({head_sha[:7]}); "
                    "uncommitted local edits will not be pushed to GitHub Actions."
                )
                result["warnings"].append(warning_msg)
                print(f"[remote-render] Warning: {warning_msg}", flush=True)

            commit_sha, commit_created = _stage_files_in_isolated_index(
                repo_root,
                target_branch,
                manifest["files"],
                commit_message,
                head_sha,
            )
            result["head_sha"] = commit_sha
            result["commit_created"] = commit_created

        if push:
            push_proc = _run_git(repo_root, ["push", "-u", "origin", target_branch], check=False)
            if push_proc.returncode != 0:
                detail = (push_proc.stderr or push_proc.stdout or "").strip()
                if target_branch.startswith("render/") and (
                    "non-fast-forward" in detail.lower() or "fetch first" in detail.lower()
                ):
                    _run_git(repo_root, ["push", "-u", "--force", "origin", target_branch])
                else:
                    raise RuntimeError(
                        f"git push -u origin {target_branch} failed (exit {push_proc.returncode})"
                        + (f": {detail}" if detail else ".")
                    )
            result["pushed"] = True

    if trigger:
        gh_exe = shutil.which("gh")
        if not gh_exe:
            result["warnings"].append(
                "`gh` CLI not found; trigger workflow manually or push branch `render/<run_id>`."
            )
        else:
            _run_gh(
                repo_root,
                gh_exe,
                [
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
                    "-f",
                    f"render_target={target}",
                ],
                capture_output=True,
            )
            result["triggered"] = True

    return result


def _normalize_downloaded_artifact(run_paths: RunPaths) -> None:
    """Flatten nested out/ or 04_assets/ directories produced by actions/upload-artifact@v4."""
    nested_out = run_paths.out_dir / "out"
    if nested_out.is_dir():
        for item in list(nested_out.iterdir()):
            dest = run_paths.out_dir / item.name
            if item.is_file():
                shutil.move(str(item), str(dest))
            elif item.is_dir():
                # e.g. out/shorts/<short_id>/... — merge into the existing tree
                shutil.copytree(item, dest, dirs_exist_ok=True)
        shutil.rmtree(nested_out, ignore_errors=True)

    nested_assets = run_paths.out_dir / "04_assets"
    if nested_assets.is_dir():
        run_paths.assets_dir.mkdir(parents=True, exist_ok=True)
        for item in list(nested_assets.iterdir()):
            if item.is_file():
                dest = run_paths.assets_dir / item.name
                shutil.move(str(item), str(dest))
        shutil.rmtree(nested_assets, ignore_errors=True)


def delete_remote_render_artifacts(
    repo_root: Path,
    workflow_run_id: str,
    *,
    artifact_name: str | None = None,
    gh_exe: str | None = None,
) -> dict[str, Any]:
    """Delete GitHub Actions artifacts for ``workflow_run_id`` (best-effort, never raises)."""
    exe = gh_exe or shutil.which("gh")
    if not exe:
        return {"deleted_ids": [], "deleted_count": 0, "errors": ["gh CLI not found"]}

    deleted_ids: list[int] = []
    errors: list[str] = []
    list_proc = subprocess.run(
        [
            exe,
            "api",
            f"repos/:owner/:repo/actions/runs/{workflow_run_id}/artifacts",
            "--paginate",
            "--jq",
            ".artifacts[] | {id: .id, name: .name, expired: .expired}",
        ],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if list_proc.returncode != 0:
        detail = (list_proc.stderr or list_proc.stdout or "").strip()
        return {
            "deleted_ids": [],
            "deleted_count": 0,
            "errors": [f"list artifacts failed (exit {list_proc.returncode}): {detail}"],
        }

    artifacts: list[dict[str, Any]] = []
    for line in (list_proc.stdout or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("id") is not None:
            artifacts.append(obj)

    for art in artifacts:
        if art.get("expired"):
            continue
        if artifact_name and art.get("name") != artifact_name:
            continue
        art_id = int(art["id"])
        del_proc = subprocess.run(
            [exe, "api", "-X", "DELETE", f"repos/:owner/:repo/actions/artifacts/{art_id}"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if del_proc.returncode == 0:
            deleted_ids.append(art_id)
        else:
            detail = (del_proc.stderr or del_proc.stdout or "").strip()
            errors.append(f"delete artifact {art_id} failed (exit {del_proc.returncode}): {detail}")

    return {"deleted_ids": deleted_ids, "deleted_count": len(deleted_ids), "errors": errors}


def fetch_remote_render(
    run_paths: RunPaths,
    repo_root: Path,
    workflow_run_id: str | None = None,
    *,
    delete_artifact: bool = True,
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
        list_proc = _run_gh(
            repo_root,
            gh_exe,
            [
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
            capture_output=True,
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
    _run_gh(
        repo_root,
        gh_exe,
        [
            "run",
            "download",
            wf_id,
            "-n",
            artifact_name,
            "-D",
            str(run_paths.out_dir),
        ],
        capture_output=True,
    )
    _normalize_downloaded_artifact(run_paths)
    del_res: dict[str, Any] = {"deleted_ids": [], "deleted_count": 0, "errors": []}
    if delete_artifact:
        del_res = delete_remote_render_artifacts(
            repo_root,
            wf_id,
            artifact_name=artifact_name,
            gh_exe=gh_exe,
        )
        if del_res["errors"]:
            print(
                f"[remote-render] Warning: artifact cleanup had errors: {'; '.join(del_res['errors'])}",
                flush=True,
            )
    result: dict[str, Any] = {
        "downloaded": True,
        "workflow_run_id": wf_id,
        "artifact_name": artifact_name,
        "artifact_deleted": del_res["deleted_count"] > 0,
        "deleted_artifact_ids": del_res["deleted_ids"],
        "out_dir": str(run_paths.out_dir),
        "video_exists": run_paths.video_file.exists(),
        "shorts_videos": sorted(
            p.relative_to(run_paths.root).as_posix() for p in run_paths.shorts_out_dir.glob("short_*/video.mp4")
        ),
        "thumbnail_exists": run_paths.thumbnail_file.exists(),
        "description_exists": run_paths.description_file.exists(),
    }
    if del_res["errors"]:
        result["artifact_delete_errors"] = del_res["errors"]
    return result


def wait_for_remote_render(
    run_paths: RunPaths,
    repo_root: Path,
    *,
    branch: str | None = None,
    head_sha: str | None = None,
    poll_interval_sec: float = 15.0,
    timeout_sec: float = 5400.0,
) -> dict[str, Any]:
    """Poll GitHub Actions `render.yml` until the matching workflow run completes."""
    gh_exe = shutil.which("gh")
    if not gh_exe:
        raise RuntimeError("`gh` CLI not found; cannot wait for remote render workflow.")

    target_branch = branch or f"render/{run_paths.run_id}"
    deadline = time.monotonic() + timeout_sec
    last_status: str | None = None

    while True:
        list_proc = subprocess.run(
            [
                gh_exe,
                "run",
                "list",
                "--workflow",
                "render.yml",
                "--branch",
                target_branch,
                "--limit",
                "10",
                "--json",
                "databaseId,headBranch,headSha,status,conclusion,url,createdAt",
            ],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if list_proc.returncode != 0:
            list_proc = _run_gh(
                repo_root,
                gh_exe,
                [
                    "run",
                    "list",
                    "--branch",
                    target_branch,
                    "--limit",
                    "10",
                    "--json",
                    "databaseId,workflowName,headBranch,headSha,status,conclusion,url,createdAt",
                ],
                capture_output=True,
            )
        runs = json.loads(list_proc.stdout or "[]")
        matched = [
            r for r in runs
            if (not head_sha or r.get("headSha") == head_sha)
        ]
        if matched:
            run_info = matched[0]
            wf_id = str(run_info["databaseId"])
            status = str(run_info.get("status") or "")
            conclusion = str(run_info.get("conclusion") or "")
            url = str(run_info.get("url") or "")
            if status != last_status:
                print(
                    f"[remote-render] workflow run {wf_id} status={status}",
                    flush=True,
                )
                last_status = status
            if status == "completed":
                if conclusion != "success":
                    raise RuntimeError(
                        f"Remote render workflow {wf_id} failed with conclusion={conclusion}. {url}"
                    )
                return {
                    "workflow_run_id": wf_id,
                    "status": status,
                    "conclusion": conclusion,
                    "url": url,
                }
        elif last_status is None:
            print(
                f"[remote-render] waiting for workflow run on branch {target_branch}...",
                flush=True,
            )
            last_status = "waiting"

        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Timed out waiting for remote render workflow on branch '{target_branch}'."
            )
        time.sleep(poll_interval_sec)


def cleanup_remote_render_branch(
    repo_root: Path,
    target_branch: str,
    restore_branch: str | None = None,
) -> None:
    """Restore the original branch (if checked out) and delete the temporary remote/local render branch."""
    with file_lock(_git_lock_path(repo_root), timeout_sec=GIT_LOCK_TIMEOUT_SEC):
        current_branch = _run_git(
            repo_root, ["rev-parse", "--abbrev-ref", "HEAD"], check=False
        ).stdout.strip()
        if (
            restore_branch
            and restore_branch not in {"HEAD", target_branch}
            and current_branch == target_branch
        ):
            _run_git(repo_root, ["checkout", restore_branch], check=False)
        _run_git(repo_root, ["push", "origin", "--delete", target_branch], check=False)
        _run_git(repo_root, ["branch", "-D", target_branch], check=False)


def remote_wait_timeout_seconds(run_paths: RunPaths) -> float:
    """Wait budget for the GitHub Actions render: 90 min floor, scaled for 15-18 min long-form videos.

    Mirrors `timeout-minutes` in .github/workflows/render.yml (180 min cap).
    """
    floor = 5400.0
    try:
        total_sec = float(json.loads(run_paths.timings_file.read_text(encoding="utf-8")).get("total_duration_sec") or 0)
    except (OSError, ValueError):
        total_sec = 0.0
    # ~7.5 min of CI wall-clock per video minute (concurrency=2) + 20 min setup/assets/upload.
    scaled = (total_sec / 60.0) * 450.0 + 1200.0
    if run_paths.shorts_spec_file.exists():
        scaled += 900.0  # 1-2 vertical Shorts (~1 min each) + covers
    return float(min(10800.0, max(floor, scaled)))


def run_remote_render(
    run_paths: RunPaths,
    repo_root: Path,
    *,
    include_assets: bool = False,
    branch: str | None = None,
    crf: int = 22,
    concurrency: int = 2,
    poll_interval_sec: float = 15.0,
    timeout_sec: float | None = None,
    cleanup_branch: bool = True,
    target: str = "main",
    delete_artifact: bool = True,
    include_user_bgm: bool = True,
) -> dict[str, Any]:
    """Stage & push run inputs, wait for GitHub Actions render, download outputs, and clean up."""
    if timeout_sec is None:
        timeout_sec = remote_wait_timeout_seconds(run_paths)
    gh_exe = preflight_remote_render(
        repo_root,
        require_remote=True,
        require_gh=True,
    )["gh_exe"]

    prep = prepare_remote_render(
        run_paths,
        repo_root,
        include_assets=include_assets,
        branch=branch,
        push=True,
        trigger=False,
        dry_run=False,
        crf=crf,
        concurrency=concurrency,
        target=target,
        include_user_bgm=include_user_bgm,
    )
    target_branch = prep["branch"]
    original_branch = prep.get("original_branch")

    try:
        if not prep.get("commit_created"):
            _run_gh(
                repo_root,
                gh_exe,
                [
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
                    "-f",
                    f"render_target={target}",
                ],
                capture_output=True,
            )
            prep["triggered"] = True

        wait_res = wait_for_remote_render(
            run_paths,
            repo_root,
            branch=target_branch,
            head_sha=prep.get("head_sha"),
            poll_interval_sec=poll_interval_sec,
            timeout_sec=timeout_sec,
        )
        fetch_res = fetch_remote_render(
            run_paths,
            repo_root,
            workflow_run_id=wait_res["workflow_run_id"],
            delete_artifact=delete_artifact,
        )
        if target in {"shorts", "all"} and not fetch_res.get("shorts_videos"):
            raise RuntimeError(
                f"Downloaded artifact '{fetch_res.get('artifact_name')}', but no Shorts were found under "
                f"{run_paths.shorts_out_dir}."
            )
        if target != "shorts" and not fetch_res.get("video_exists"):
            raise RuntimeError(
                f"Downloaded artifact '{fetch_res.get('artifact_name')}', "
                f"but expected video file was not found at {run_paths.video_file}."
            )
        return {
            **prep,
            "workflow_run_id": wait_res["workflow_run_id"],
            "workflow_url": wait_res.get("url", ""),
            "cleaned_up_branch": cleanup_branch,
            **fetch_res,
        }
    finally:
        if cleanup_branch:
            cleanup_remote_render_branch(repo_root, target_branch, restore_branch=original_branch)
        elif original_branch and original_branch not in {"HEAD", target_branch}:
            current_branch = _run_git(
                repo_root, ["rev-parse", "--abbrev-ref", "HEAD"], check=False
            ).stdout.strip()
            if current_branch == target_branch:
                _run_git(repo_root, ["checkout", original_branch], check=False)
