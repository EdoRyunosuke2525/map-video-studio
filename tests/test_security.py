"""Security regression tests for GitHub Actions workflow and remote render hygiene."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from unittest.mock import patch

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "render.yml"


def test_render_workflow_security_invariants() -> None:
    raw = WORKFLOW_PATH.read_text(encoding="utf-8")
    doc = yaml.safe_load(raw)

    # 1. Least-privilege top-level permissions
    assert doc.get("permissions") == {"contents": "read"}

    # 2. retention_days defaults to 1
    on_cfg = doc.get("on") or doc.get(True)
    inputs = on_cfg["workflow_dispatch"]["inputs"]
    assert str(inputs["retention_days"]["default"]) == "1"

    jobs = doc["jobs"]
    render_job = jobs["render-video"]
    assert "permissions" not in render_job  # inherits contents: read

    # 3. Every third-party Action is pinned to a 40-char commit SHA
    sha_pin_re = re.compile(r"^[^@]+@[0-9a-f]{40}$")
    for job_name, job in jobs.items():
        for step in job.get("steps", []):
            uses = step.get("uses")
            if uses:
                assert sha_pin_re.match(uses), f"{job_name}: unpinned action '{uses}'"
            # 4. No raw ${{ inputs.* }} / ${{ steps.* }} / ${{ github.event.* }} inside run: blocks
            run_script = step.get("run")
            if isinstance(run_script, str):
                assert "${{ inputs." not in run_script, f"{job_name}/{step.get('name')}: raw inputs interpolation"
                assert "${{ steps." not in run_script, f"{job_name}/{step.get('name')}: raw steps interpolation"
                assert "${{ github.event." not in run_script, f"{job_name}/{step.get('name')}: raw event interpolation"
            # 5. Failure log artifact retention is 1 day
            if step.get("name") == "Upload render log on failure":
                assert int(step["with"]["retention-days"]) == 1


def test_delete_remote_render_artifacts_filters_and_handles_errors(tmp_path: Path) -> None:
    from src.remote_render import delete_remote_render_artifacts

    deleted_urls: list[str] = []

    def fake_run(cmd, **kwargs):
        if cmd[1:3] == ["api", "repos/:owner/:repo/actions/runs/12345/artifacts"]:
            lines = [
                json.dumps({"id": 101, "name": "render-20261209_test", "expired": False}),
                json.dumps({"id": 102, "name": "render-20261209_test", "expired": True}),
                json.dumps({"id": 103, "name": "render-other", "expired": False}),
            ]
            return subprocess.CompletedProcess(cmd, 0, stdout="\n".join(lines) + "\n", stderr="")
        if cmd[1:4] == ["api", "-X", "DELETE"]:
            deleted_urls.append(cmd[4])
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    with patch("src.remote_render.subprocess.run", side_effect=fake_run):
        res = delete_remote_render_artifacts(
            tmp_path, "12345", artifact_name="render-20261209_test", gh_exe="gh"
        )

    assert res["deleted_ids"] == [101]
    assert res["deleted_count"] == 1
    assert res["errors"] == []
    assert deleted_urls == ["repos/:owner/:repo/actions/artifacts/101"]

    # API failure must not raise
    def fake_fail(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="HTTP 403")

    with patch("src.remote_render.subprocess.run", side_effect=fake_fail):
        err_res = delete_remote_render_artifacts(tmp_path, "12345", gh_exe="gh")

    assert err_res["deleted_count"] == 0
    assert len(err_res["errors"]) == 1
