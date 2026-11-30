"""Pluggable non-interactive LLM CLI runners (`agy`, `claude`) with a shared JSON contract.

Every runner shares the same pipeline-facing behaviour:

* render a prompt → invoke a local CLI non-interactively
* extract the JSON payload from the CLI envelope (structured output, fenced or bare JSON)
* validate against a JSON Schema in `schemas/` plus an optional stage-specific quality gate
* retry with the validation errors appended to the prompt
* record every attempt (command with the prompt redacted, stdout/stderr, parsed JSON, errors)
  under `runs/<run_id>/logs/`

Only command construction and envelope parsing differ per backend, so stages never need to
know which CLI is used. Select a backend with `llm.backend` in config/pipeline.yaml or the
`--llm-backend {agy,claude}` CLI option.
"""

from __future__ import annotations

import inspect
import json
import re
import subprocess
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable

from src.schema_validator import validate_json

SUPPORTED_LLM_BACKENDS = ("agy", "claude")


class LLMExecutionError(RuntimeError):
    """Raised when an LLM CLI invocation fails after all configured retries."""


# Backwards-compatible name used across stages and tests.
AgyExecutionError = LLMExecutionError


# --------------------------------------------------------------------------------------------
# JSON extraction
# --------------------------------------------------------------------------------------------


def _parse_embedded_json(text: str) -> Any:
    cleaned = (text or "").strip()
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


def extract_json_payload(stdout_text: str) -> Any:
    """Parse a CLI `--output-format json` envelope and return the structured JSON content.

    Handles `agy` (`structured_output` / `response`) and `claude` (`structured_output` /
    `result`) envelopes, as well as raw JSON or fenced JSON text.
    """
    stripped = (stdout_text or "").strip()
    if not stripped:
        raise ValueError("Empty stdout from LLM CLI")

    try:
        envelope = json.loads(stripped)
    except json.JSONDecodeError:
        return _parse_embedded_json(stripped)

    if isinstance(envelope, dict):
        if envelope.get("is_error") is True:
            raise ValueError(f"LLM CLI reported an error: {str(envelope.get('result') or envelope)[:500]}")
        if envelope.get("structured_output") is not None:
            structured = envelope["structured_output"]
            if isinstance(structured, str):
                return _parse_embedded_json(structured)
            return structured
        for key in ("response", "result"):
            if key in envelope and isinstance(envelope[key], str):
                return _parse_embedded_json(envelope[key])
    return envelope


# --------------------------------------------------------------------------------------------
# Command execution
# --------------------------------------------------------------------------------------------

CommandExecutor = Callable[..., subprocess.CompletedProcess[str]]


def _default_executor(
    cmd: list[str],
    timeout_seconds: int,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        check=False,
    )


def _executor_accepts_stdin(executor: CommandExecutor) -> bool:
    try:
        params = list(inspect.signature(executor).parameters.values())
    except (TypeError, ValueError):  # pragma: no cover - builtins without signature
        return True
    if any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params):
        return True
    return len(params) >= 3


class BaseLLMRunner(ABC):
    """Shared retry / validation / logging loop for non-interactive LLM CLIs."""

    name: str = "llm"
    #: Prompts longer than this are handed over as a file (agy) or stdin (claude).
    inline_prompt_limit: int = 20000

    def __init__(
        self,
        cfg: Any,
        executor: CommandExecutor | None = None,
        executable: str | None = None,
    ) -> None:
        self.cfg = cfg
        self.executor = executor or _default_executor
        self._executable = executable

    # ---- backend hooks -------------------------------------------------------------------

    @property
    @abstractmethod
    def settings(self) -> dict[str, Any]:
        """Backend-specific config section (e.g. `cfg.raw['agy']`)."""

    @abstractmethod
    def resolve_executable(self) -> str:
        """Locate the CLI binary or raise FileNotFoundError."""

    @abstractmethod
    def build_command(
        self,
        *,
        stage: str,
        attempt: int,
        prompt_text: str,
        schema_path: Path,
        timeout_sec: int,
        logs_dir: Path,
    ) -> tuple[list[str], str | None]:
        """Return (argv, stdin_text) for one attempt."""

    def parse_stdout(self, stdout: str) -> Any:
        return extract_json_payload(stdout)

    # ---- shared behaviour ----------------------------------------------------------------

    def _get_executable(self) -> str:
        if not self._executable:
            self._executable = self.resolve_executable()
        return self._executable

    def _invoke(self, cmd: list[str], timeout: int, stdin_text: str | None) -> subprocess.CompletedProcess[str]:
        if stdin_text is not None and _executor_accepts_stdin(self.executor):
            return self.executor(cmd, timeout, stdin_text)
        return self.executor(cmd, timeout)

    def base_timeout(self) -> int:
        return int(self.settings.get("timeout_seconds", 300))

    def run_json_prompt(
        self,
        stage: str,
        prompt_text: str,
        schema_path: Path,
        logs_dir: Path,
        extra_validator: Callable[[dict[str, Any]], list[str]] | None = None,
        timeout_override: int | None = None,
    ) -> dict[str, Any]:
        """Run the CLI non-interactively, validate the JSON output and log every attempt."""
        logs_dir.mkdir(parents=True, exist_ok=True)
        (logs_dir / f"{stage}_prompt.txt").write_text(prompt_text, encoding="utf-8")

        settings = self.settings
        max_retries = int(settings.get("max_retries", 2))
        backoff_sec = float(settings.get("retry_backoff_seconds", 3))
        timeout_sec = int(timeout_override or self.base_timeout())

        last_error = ""
        for attempt in range(1, max_retries + 2):
            effective_prompt = prompt_text
            if last_error:
                effective_prompt = (
                    f"{prompt_text}\n\n"
                    f"## 前回出力の修正指示（Attempt {attempt}）\n"
                    f"前回の出力は次の検証エラーで不合格になりました。必ず修正して有効なJSONのみを返してください:\n"
                    f"{last_error}\n"
                )

            started = time.monotonic()
            returncode = -1
            stdout = ""
            stderr = ""
            parsed: Any = None
            validation_errors: list[str] = []
            cmd: list[str] = []

            try:
                cmd, stdin_text = self.build_command(
                    stage=stage,
                    attempt=attempt,
                    prompt_text=effective_prompt,
                    schema_path=schema_path,
                    timeout_sec=timeout_sec,
                    logs_dir=logs_dir,
                )
                proc = self._invoke(cmd, timeout_sec + 15, stdin_text)
                returncode = proc.returncode
                stdout = proc.stdout or ""
                stderr = proc.stderr or ""
                if returncode != 0:
                    last_error = f"{self.name} exited with code {returncode}: {stderr.strip() or stdout.strip()[:2000]}"
                else:
                    parsed = self.parse_stdout(stdout)
                    validation_errors = validate_json(parsed, schema_path)
                    if not validation_errors and extra_validator is not None:
                        validation_errors = extra_validator(parsed)
                    if not validation_errors:
                        self._write_attempt_log(
                            logs_dir, stage, attempt, cmd, returncode, stdout, stderr, parsed, [],
                            time.monotonic() - started,
                        )
                        return parsed
                    last_error = "\n".join(validation_errors[:40])
            except FileNotFoundError:
                raise
            except Exception as exc:  # noqa: BLE001
                last_error = f"{type(exc).__name__}: {exc}"

            self._write_attempt_log(
                logs_dir, stage, attempt, cmd, returncode, stdout, stderr, parsed,
                validation_errors or [last_error], time.monotonic() - started,
            )
            if attempt <= max_retries:
                time.sleep(backoff_sec * attempt)

        raise LLMExecutionError(
            f"Stage '{stage}' failed after {max_retries + 1} attempt(s) via {self.name}. Last error: {last_error}"
        )

    def _write_attempt_log(
        self,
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
            "<prompt>" if i > 0 and cmd[i - 1] in {"-p", "--print"} and not part.startswith("-") else part
            for i, part in enumerate(cmd)
        ]
        redacted_cmd = [
            "<json-schema>" if i > 0 and cmd[i - 1] == "--json-schema" and part.lstrip().startswith("{") else part
            for i, part in enumerate(redacted_cmd)
        ]
        log_record = {
            "stage": stage,
            "runner": self.name,
            "attempt": attempt,
            "elapsed_sec": round(elapsed_sec, 3),
            "command": redacted_cmd,
            "returncode": returncode,
            "errors": errors,
            "stderr": stderr,
            "stdout": stdout,
            "parsed": parsed,
        }
        log_path = logs_dir / f"{stage}_{self.name}_attempt_{attempt}.json"
        log_path.write_text(json.dumps(log_record, ensure_ascii=False, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------------------------
# agy
# --------------------------------------------------------------------------------------------


class AgyRunner(BaseLLMRunner):
    """Antigravity `agy` CLI (`-p`, `--output-format json`, `--json-schema <file>`)."""

    name = "agy"

    def __init__(
        self,
        cfg: Any,
        executor: CommandExecutor | None = None,
        agy_executable: str | None = None,
    ) -> None:
        super().__init__(cfg, executor=executor, executable=agy_executable)

    @property
    def settings(self) -> dict[str, Any]:
        return dict(self.cfg.agy)

    def resolve_executable(self) -> str:
        from src.config import resolve_agy_executable

        return resolve_agy_executable(self.cfg)

    def build_command(
        self,
        *,
        stage: str,
        attempt: int,
        prompt_text: str,
        schema_path: Path,
        timeout_sec: int,
        logs_dir: Path,
    ) -> tuple[list[str], str | None]:
        agy_cfg = self.settings
        cli_prompt = prompt_text
        if len(prompt_text) > self.inline_prompt_limit:
            prompt_file = logs_dir / f"{stage}_prompt_attempt_{attempt}.txt"
            prompt_file.write_text(prompt_text, encoding="utf-8")
            cli_prompt = (
                "次のファイルに書かれた指示とデータに従って作業し、指定されたJSONスキーマに厳密一致するJSONのみを出力してください: "
                f"{prompt_file}"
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
        cmd.extend(str(arg) for arg in agy_cfg.get("extra_args", []) or [])
        return cmd, None


# --------------------------------------------------------------------------------------------
# claude (Claude Code CLI)
# --------------------------------------------------------------------------------------------


def resolve_claude_executable(cfg: Any) -> str:
    """Find the Claude Code CLI (`claude`) or raise FileNotFoundError."""
    import os

    from src.config import find_executable

    claude_cfg = (cfg.raw.get("claude") or {}) if isinstance(getattr(cfg, "raw", None), dict) else {}
    home = Path.home()
    candidates = [
        home / ".local" / "bin" / "claude.exe",
        home / ".local" / "bin" / "claude",
        Path(os.environ.get("APPDATA", "")) / "npm" / "claude.cmd",
        home / ".claude" / "local" / "claude",
    ]
    exe = find_executable(claude_cfg.get("executable") or None, ["claude", "claude.exe"], candidates)
    if not exe:
        raise FileNotFoundError(
            "claude CLI executable was not found. Install Claude Code, add `claude` to PATH, "
            "or set `claude.executable` in config/pipeline.yaml."
        )
    return exe


class ClaudeRunner(BaseLLMRunner):
    """Claude Code CLI in print mode.

    Uses `claude -p --output-format json` with the prompt on **stdin** (no command-line length
    limits on Windows), tools disabled (`--tools ""`), no session persistence, and the JSON
    Schema passed inline via `--json-schema` when it fits on the command line. The schema is
    always embedded in the prompt as well, so oversized schemas still constrain the output and
    local validation remains the source of truth.
    """

    name = "claude"

    @property
    def settings(self) -> dict[str, Any]:
        raw = getattr(self.cfg, "raw", {}) or {}
        merged = dict(raw.get("agy") or {})  # inherit retry defaults
        merged.update(raw.get("claude") or {})
        return merged

    def stage_settings(self, stage: str) -> dict[str, Any]:
        """`claude:` settings with `claude.stage_overrides.<stage>` applied (model / effort / ...)."""
        merged = dict(self.settings)
        overrides = merged.pop("stage_overrides", None) or {}
        stage_cfg = overrides.get(stage) if isinstance(overrides, dict) else None
        if isinstance(stage_cfg, dict):
            merged.update(stage_cfg)
        return merged

    def resolve_executable(self) -> str:
        return resolve_claude_executable(self.cfg)

    def build_command(
        self,
        *,
        stage: str,
        attempt: int,
        prompt_text: str,
        schema_path: Path,
        timeout_sec: int,
        logs_dir: Path,
    ) -> tuple[list[str], str | None]:
        st = self.stage_settings(stage)
        schema_obj = json.loads(schema_path.read_text(encoding="utf-8"))
        # The CLI's validator rejects unknown meta-schema URIs (e.g. draft 2020-12), so the
        # inline copy drops `$schema` / `$id`. Local validation still uses the full schema file.
        cli_schema = {k: v for k, v in schema_obj.items() if k not in {"$schema", "$id"}}
        schema_min = json.dumps(cli_schema, ensure_ascii=False, separators=(",", ":"))
        max_inline = int(st.get("max_inline_schema_chars", 16000))
        pass_inline = bool(st.get("use_json_schema_flag", True)) and len(schema_min) <= max_inline

        stdin_prompt = (
            f"{prompt_text}\n\n"
            "## 出力フォーマット（厳守）\n"
            "次の JSON Schema に厳密に一致する JSON オブジェクトを1つだけ出力してください。"
            "前置き・説明文・Markdown のコードフェンスは付けないでください。\n"
            f"```json\n{schema_min}\n```\n"
        )
        cmd = [
            self._get_executable(),
            "-p",
            "--output-format",
            "json",
            "--tools",
            str(st.get("tools", "")),
            "--no-session-persistence",
        ]
        if pass_inline:
            cmd.extend(["--json-schema", schema_min])
        if st.get("model"):
            cmd.extend(["--model", str(st["model"])])
        if st.get("fallback_model") and str(st.get("fallback_model")) != str(st.get("model") or ""):
            cmd.extend(["--fallback-model", str(st["fallback_model"])])
        if st.get("effort"):
            cmd.extend(["--effort", str(st["effort"])])
        if st.get("max_budget_usd"):
            cmd.extend(["--max-budget-usd", str(st["max_budget_usd"])])
        if st.get("append_system_prompt"):
            cmd.extend(["--append-system-prompt", str(st["append_system_prompt"])])
        if st.get("disable_slash_commands", True):
            cmd.append("--disable-slash-commands")
        cmd.extend(str(arg) for arg in st.get("extra_args", []) or [])

        if len(stdin_prompt) > self.inline_prompt_limit:
            # Keep a copy of very large prompts next to the attempt logs for debugging.
            (logs_dir / f"{stage}_prompt_attempt_{attempt}.txt").write_text(stdin_prompt, encoding="utf-8")
        return cmd, stdin_prompt


# --------------------------------------------------------------------------------------------
# factory
# --------------------------------------------------------------------------------------------


def resolve_llm_backend_name(cfg: Any, override: str | None = None) -> str:
    raw = getattr(cfg, "raw", {}) or {}
    name = (override or (raw.get("llm") or {}).get("backend") or "agy").strip().lower()
    if name not in SUPPORTED_LLM_BACKENDS:
        raise ValueError(f"Unknown LLM backend '{name}'. Supported: {', '.join(SUPPORTED_LLM_BACKENDS)}")
    return name


def create_llm_runner(
    cfg: Any,
    backend: str | None = None,
    executor: CommandExecutor | None = None,
    executable: str | None = None,
) -> BaseLLMRunner:
    """Instantiate the configured LLM runner (`llm.backend`, overridable via CLI)."""
    name = resolve_llm_backend_name(cfg, backend)
    if name == "claude":
        return ClaudeRunner(cfg, executor=executor, executable=executable)
    return AgyRunner(cfg, executor=executor, agy_executable=executable)


def llm_backend_available(cfg: Any, backend: str | None = None) -> bool:
    name = resolve_llm_backend_name(cfg, backend)
    try:
        create_llm_runner(cfg, name).resolve_executable()
        return True
    except FileNotFoundError:
        return False


__all__ = [
    "AgyExecutionError",
    "AgyRunner",
    "BaseLLMRunner",
    "ClaudeRunner",
    "LLMExecutionError",
    "SUPPORTED_LLM_BACKENDS",
    "create_llm_runner",
    "extract_json_payload",
    "resolve_claude_executable",
    "llm_backend_available",
    "resolve_llm_backend_name",
]
