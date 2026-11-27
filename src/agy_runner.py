"""Non-interactive `agy` CLI wrapper with JSON schema validation, retries, and logging."""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from src.config import PipelineConfig, resolve_agy_executable
from src.schema_validator import validate_json


class AgyExecutionError(RuntimeError):
    """Raised when agy CLI invocation fails after all configured retries."""


def extract_json_payload(stdout_text: str) -> Any:
    """Parse agy --output-format json stdout and extract structured JSON content."""
    stripped = stdout_text.strip()
    if not stripped:
        raise ValueError("Empty stdout from agy CLI")

    envelope = json.loads(stripped)
    if isinstance(envelope, dict):
        if envelope.get("structured_output") is not None:
            structured = envelope["structured_output"]
            if isinstance(structured, str):
                return json.loads(structured)
            return structured
        if "response" in envelope and isinstance(envelope["response"], str):
            return _parse_embedded_json(envelope["response"])
    return envelope


def _parse_embedded_json(text: str) -> Any:
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        first_obj = cleaned.find("{")
        last_obj = cleaned.rfind("}")
        if first_obj != -1 and last_obj > first_obj:
            return json.loads(cleaned[first_obj : last_obj + 1])
        raise


CommandExecutor = Callable[[list[str], int], subprocess.CompletedProcess[str]]


def _default_executor(cmd: list[str], timeout_seconds: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        check=False,
    )


class AgyRunner:
    """Executes non-interactive agy prompts with schema validation and run logs."""

    def __init__(
        self,
        cfg: PipelineConfig,
        executor: CommandExecutor | None = None,
        agy_executable: str | None = None,
    ) -> None:
        self.cfg = cfg
        self.executor = executor or _default_executor
        self._agy_executable = agy_executable

    def _get_executable(self) -> str:
        if not self._agy_executable:
            self._agy_executable = resolve_agy_executable(self.cfg)
        return self._agy_executable

    def run_json_prompt(
        self,
        stage: str,
        prompt_text: str,
        schema_path: Path,
        logs_dir: Path,
        extra_validator: Callable[[dict[str, Any]], list[str]] | None = None,
    ) -> dict[str, Any]:
        """Run agy non-interactively, validate output against schema_path, and log attempts."""
        logs_dir.mkdir(parents=True, exist_ok=True)
        prompt_file = logs_dir / f"{stage}_prompt.txt"
        prompt_file.write_text(prompt_text, encoding="utf-8")

        agy_cfg = self.cfg.agy
        max_retries = int(agy_cfg.get("max_retries", 2))
        backoff_sec = float(agy_cfg.get("retry_backoff_seconds", 3))
        timeout_sec = int(agy_cfg.get("timeout_seconds", 300))

        last_error: str = ""
        for attempt in range(1, max_retries + 2):
            effective_prompt = prompt_text
            if last_error:
                effective_prompt = (
                    f"{prompt_text}\n\n"
                    f"## 前回出力の修正指示（Attempt {attempt}）\n"
                    f"前回の出力は次の検証エラーで不合格になりました。必ず修正して有効なJSONのみを返してください:\n"
                    f"{last_error}\n"
                )

            cli_prompt = effective_prompt
            if len(effective_prompt) > 20000:
                retry_note_file = logs_dir / f"{stage}_prompt_attempt_{attempt}.txt"
                retry_note_file.write_text(effective_prompt, encoding="utf-8")
                cli_prompt = (
                    f"次のファイルに書かれた指示とデータに従って作業し、指定されたJSONスキーマに厳密一致するJSONのみを出力してください: "
                    f"{retry_note_file}"
                )

            cmd = [
                self._get_executable(),
                "-p",
                cli_prompt,
                "--output-format",
                "json",
                "--json-schema",
                str(schema_path),
                "--print-timeout",
                f"{timeout_sec}s",
            ]
            if agy_cfg.get("disable_slash_commands", True):
                cmd.append("--disable-slash-commands")
            if agy_cfg.get("model"):
                cmd.extend(["--model", str(agy_cfg["model"])])
            if agy_cfg.get("effort"):
                cmd.extend(["--effort", str(agy_cfg["effort"])])
            if agy_cfg.get("dangerously_skip_permissions", False):
                cmd.append("--dangerously-skip-permissions")
            for arg in agy_cfg.get("extra_args", []):
                cmd.append(str(arg))

            started = time.monotonic()
            returncode = -1
            stdout = ""
            stderr = ""
            parsed: Any = None
            validation_errors: list[str] = []

            try:
                proc = self.executor(cmd, timeout_sec + 15)
                returncode = proc.returncode
                stdout = proc.stdout or ""
                stderr = proc.stderr or ""
                if returncode != 0:
                    last_error = f"agy exited with code {returncode}: {stderr.strip() or stdout.strip()}"
                else:
                    parsed = extract_json_payload(stdout)
                    validation_errors = validate_json(parsed, schema_path)
                    if not validation_errors and extra_validator is not None:
                        validation_errors = extra_validator(parsed)
                    if not validation_errors:
                        self._write_attempt_log(
                            logs_dir,
                            stage,
                            attempt,
                            cmd,
                            returncode,
                            stdout,
                            stderr,
                            parsed,
                            [],
                            time.monotonic() - started,
                        )
                        return parsed
                    last_error = "\n".join(validation_errors)
            except Exception as exc:  # noqa: BLE001
                last_error = f"{type(exc).__name__}: {exc}"

            self._write_attempt_log(
                logs_dir,
                stage,
                attempt,
                cmd,
                returncode,
                stdout,
                stderr,
                parsed,
                validation_errors or [last_error],
                time.monotonic() - started,
            )

            if attempt <= max_retries:
                time.sleep(backoff_sec * attempt)

        raise AgyExecutionError(
            f"Stage '{stage}' failed after {max_retries + 1} attempt(s). Last error: {last_error}"
        )

    @staticmethod
    def _write_attempt_log(
        logs_dir: Path,
        stage: str,
        attempt: int,
        cmd: list[str],
        returncode: int,
        stdout: str,
        stderr: str,
        parsed: Any,
        errors: list[str],
        elapsed_sec: float,
    ) -> None:
        redacted_cmd = [
            "<prompt>" if i > 0 and cmd[i - 1] == "-p" else part
            for i, part in enumerate(cmd)
        ]
        log_record = {
            "stage": stage,
            "attempt": attempt,
            "elapsed_sec": round(elapsed_sec, 3),
            "command": redacted_cmd,
            "returncode": returncode,
            "errors": errors,
            "stderr": stderr,
            "stdout": stdout,
            "parsed": parsed,
        }
        log_path = logs_dir / f"{stage}_agy_attempt_{attempt}.json"
        log_path.write_text(json.dumps(log_record, ensure_ascii=False, indent=2), encoding="utf-8")
