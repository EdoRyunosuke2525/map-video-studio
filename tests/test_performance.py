"""Pre-render speed-ups: isolated agy workspace, voice ‖ assets, thumbnail ‖ Shorts spec."""

from __future__ import annotations

import argparse
import json
import subprocess
import threading
import time
from pathlib import Path

import pytest

import pipeline
from src.config import load_config
from src.llm_runner import AgyRunner, ClaudeRunner
from src.run_manager import RunPaths, load_run_meta, save_run_meta


def _schema(tmp_path: Path) -> Path:
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}), encoding="utf-8")
    return p


def _agy_cfg(tmp_path: Path):
    cfg = load_config(load_env=False)
    cfg.raw = json.loads(json.dumps(cfg.raw))
    cfg.raw["agy"]["workspace_dir"] = str(tmp_path / "ws")
    return cfg


def test_agy_runs_in_isolated_workspace_outside_the_repo(tmp_path: Path) -> None:
    cfg = _agy_cfg(tmp_path)
    seen: dict = {}

    def fake_exec(cmd, timeout, stdin_text=None, cwd=None):
        seen["cwd"] = cwd
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"structured_output": {"a": "x"}}), stderr="")

    logs = tmp_path / "20261204_demo" / "logs"
    runner = AgyRunner(cfg, executor=fake_exec, agy_executable="agy-mock")
    assert runner.run_json_prompt(stage="thumbnail", prompt_text="P", schema_path=_schema(tmp_path), logs_dir=logs) == {"a": "x"}
    ws = Path(seen["cwd"])
    assert ws == tmp_path / "ws" / "20261204_demo_thumbnail"
    assert cfg.repo_root not in ws.parents
    # schema handed to agy lives in the workspace, not in the repository
    assert Path(seen["cmd"][seen["cmd"].index("--json-schema") + 1]).parent == ws


def test_agy_tool_guard_is_appended_before_retry_feedback(tmp_path: Path) -> None:
    cfg = _agy_cfg(tmp_path)
    runner = AgyRunner(cfg, agy_executable="agy-mock")
    (tmp_path / "logs").mkdir()
    cmd, _ = runner.build_command(
        stage="thumbnail", attempt=2, prompt_text="PROMPT", schema_path=_schema(tmp_path), timeout_sec=60,
        logs_dir=tmp_path / "logs", retry_feedback="\n\n## 前回出力の修正指示\n- x\n",
    )
    prompt = cmd[cmd.index("-p") + 1]
    assert prompt.startswith("PROMPT")
    assert "コマンドやスクリプトを実行しない" in prompt and "Web検索もしない" in prompt
    assert prompt.rstrip().endswith("- x")
    # theme / plan may verify facts on the web, with a cap
    cmd, _ = runner.build_command(
        stage="plan", attempt=1, prompt_text="PROMPT", schema_path=_schema(tmp_path), timeout_sec=60, logs_dir=tmp_path / "logs",
    )
    plan_prompt = cmd[cmd.index("-p") + 1]
    assert "Web検索は" in plan_prompt and "Web検索もしない" not in plan_prompt


def test_agy_long_prompt_file_is_written_into_the_workspace(tmp_path: Path) -> None:
    cfg = _agy_cfg(tmp_path)
    runner = AgyRunner(cfg, agy_executable="agy-mock")
    logs = tmp_path / "run" / "logs"
    logs.mkdir(parents=True)
    cmd, _ = runner.build_command(
        stage="script", attempt=1, prompt_text="x" * (runner.inline_prompt_limit + 10), schema_path=_schema(tmp_path),
        timeout_sec=60, logs_dir=logs,
    )
    ws_prompt = tmp_path / "ws" / "run_script" / "prompt.txt"
    assert ws_prompt.is_file() and str(ws_prompt) in cmd[cmd.index("-p") + 1]
    assert (logs / "script_prompt_attempt_1.txt").is_file()  # log copy kept


def test_isolation_can_be_disabled_and_claude_is_unaffected(tmp_path: Path) -> None:
    cfg = _agy_cfg(tmp_path)
    cfg.raw["agy"]["isolated_workspace"] = False
    assert AgyRunner(cfg, agy_executable="agy-mock").working_dir("plan", tmp_path) is None
    assert ClaudeRunner(load_config(load_env=False), executable="claude-mock").working_dir("plan", tmp_path) is None


def test_old_style_executors_without_cwd_still_work(tmp_path: Path) -> None:
    cfg = _agy_cfg(tmp_path)

    def fake_exec(cmd, timeout):
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"a": "y"}), stderr="")

    runner = AgyRunner(cfg, executor=fake_exec, agy_executable="agy-mock")
    assert runner.run_json_prompt(stage="shorts", prompt_text="P", schema_path=_schema(tmp_path), logs_dir=tmp_path / "logs") == {"a": "y"}


def test_run_parallel_waits_for_every_task_then_raises() -> None:
    done: list[str] = []

    def slow() -> str:
        time.sleep(0.2)
        done.append("slow")
        return "ok"

    def boom() -> None:
        raise RuntimeError("assets failed")

    with pytest.raises(RuntimeError, match="assets failed"):
        pipeline._run_parallel({"voice": slow, "assets": boom})
    assert done == ["slow"]  # the healthy stage was not abandoned half-way
    assert pipeline._run_parallel({"a": lambda: 1, "b": lambda: 2}) == {"a": 1, "b": 2}


def test_voice_and_assets_overlap_and_metadata_is_rewritten(tmp_path: Path, monkeypatch) -> None:
    cfg = load_config(load_env=False)
    rp = RunPaths(run_id="r", root=tmp_path / "r")
    rp.logs_dir.mkdir(parents=True)
    both_running = threading.Barrier(2, timeout=5)  # deadlocks (→ BrokenBarrierError) if run sequentially
    calls: list[str] = []

    def fake_voice(cfg_, run_paths, **kw):
        both_running.wait()
        save_run_meta(run_paths, {"last_completed_stage": "voice", "voice": 1})
        calls.append("voice")

    def fake_assets(cfg_, run_paths, **kw):
        both_running.wait()
        save_run_meta(run_paths, {"last_completed_stage": "assets", "assets": 1})
        calls.append("assets")

    import src.assets.youtube_metadata as ym

    monkeypatch.setattr(pipeline, "run_voice_stage", fake_voice)
    monkeypatch.setattr(pipeline, "run_assets_stage", fake_assets)
    monkeypatch.setattr(ym, "write_youtube_metadata_outputs", lambda c, r: calls.append("metadata"))
    args = argparse.Namespace(tts_backend=None, no_fallback_tts=False, offline=True)
    pipeline._run_voice_and_assets(cfg, rp, args)
    assert sorted(calls[:2]) == ["assets", "voice"] and calls[2] == "metadata"
    meta = load_run_meta(rp)
    assert meta["voice"] == 1 and meta["assets"] == 1 and meta["last_completed_stage"] == "assets"


def test_performance_switches_are_on_by_default() -> None:
    perf = pipeline._performance(load_config(load_env=False))
    assert perf["parallel_voice_assets"] is True and perf["parallel_llm_specs"] is True
