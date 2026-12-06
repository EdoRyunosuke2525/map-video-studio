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
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable

from src.llm_context import compact_json, slim_schema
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


_USAGE_LOCK = threading.Lock()


def _default_executor(
    cmd: list[str],
    timeout_seconds: int,
    stdin_text: str | None = None,
    cwd: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        input=stdin_text,
        cwd=cwd,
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


def _executor_accepts_cwd(executor: CommandExecutor) -> bool:
    try:
        params = inspect.signature(executor).parameters
    except (TypeError, ValueError):  # pragma: no cover
        return False
    return "cwd" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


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
        retry_feedback: str = "",
    ) -> tuple[list[str], str | None]:
        """Return (argv, stdin_text) for one attempt (`retry_feedback` goes at the very end)."""

    def parse_stdout(self, stdout: str) -> Any:
        return extract_json_payload(stdout)

    # ---- shared behaviour ----------------------------------------------------------------

    def _get_executable(self) -> str:
        if not self._executable:
            self._executable = self.resolve_executable()
        return self._executable

    def _invoke(
        self, cmd: list[str], timeout: int, stdin_text: str | None, cwd: Path | None = None
    ) -> subprocess.CompletedProcess[str]:
        kwargs: dict[str, Any] = {}
        if cwd is not None and _executor_accepts_cwd(self.executor):
            kwargs["cwd"] = str(cwd)
        if stdin_text is not None and _executor_accepts_stdin(self.executor):
            return self.executor(cmd, timeout, stdin_text, **kwargs)
        return self.executor(cmd, timeout, **kwargs)

    def working_dir(self, stage: str, logs_dir: Path) -> Path | None:
        """Directory the CLI runs in (None = inherit the pipeline's cwd)."""
        return None

    def base_timeout(self) -> int:
        return int(self.settings.get("timeout_seconds", 300))

    def stage_settings(self, stage: str) -> dict[str, Any]:
        """Backend settings with `<backend>.stage_overrides.<stage>` applied (model / effort / ...)."""
        merged = dict(self.settings)
        overrides = merged.pop("stage_overrides", None) or {}
        stage_cfg = overrides.get(stage) if isinstance(overrides, dict) else None
        if isinstance(stage_cfg, dict):
            merged.update(stage_cfg)
        return merged

    def slim_schema_text(self, schema_path: Path) -> str:
        """Minified schema without annotation keywords (`description`, `$schema`, `$id`, ...)."""
        schema_obj = json.loads(schema_path.read_text(encoding="utf-8"))
        return compact_json(slim_schema(schema_obj))

    @staticmethod
    def format_retry_feedback(errors: list[str] | str, attempt: int, limit: int = 25) -> str:
        """Deduplicated, capped validation feedback appended at the END of the prompt.

        Appending (instead of rewriting the prompt) keeps the long prompt prefix byte-identical
        between attempts, so Claude's automatic prompt cache serves the retry at ~10% input cost.
        """
        items = errors.splitlines() if isinstance(errors, str) else list(errors)
        uniq = list(dict.fromkeys(e.strip() for e in items if e and e.strip()))
        shown = uniq[:limit]
        more = f"\n- …ほか {len(uniq) - limit} 件（同種の問題をすべて直すこと）" if len(uniq) > limit else ""
        bullet = "\n".join(f"- {e}" for e in shown)
        return (
            f"\n\n## 前回出力の修正指示（Attempt {attempt}）\n"
            "前回の出力は次の検証エラーで不合格になりました。指摘箇所だけを直し、合格していた部分の内容・事実・構成は維持したうえで、"
            "有効なJSONのみを返してください:\n"
            f"{bullet}{more}\n"
        )

    @staticmethod
    def extract_usage(stdout: str) -> dict[str, Any]:
        """Token/cost usage reported by the CLI envelope (`claude` & `agy`)."""
        try:
            env = json.loads((stdout or "").strip())
        except (json.JSONDecodeError, ValueError):
            return {}
        if not isinstance(env, dict):
            return {}
        usage = env.get("usage") if isinstance(env.get("usage"), dict) else {}
        out: dict[str, Any] = {
            k: usage.get(k)
            for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
            if usage.get(k) is not None
        }
        if out.get("cache_read_input_tokens") is None and usage.get("cache_read_tokens") is not None:
            out["cache_read_input_tokens"] = usage.get("cache_read_tokens")
        thinking = usage.get("thinking_tokens")
        if thinking is None and isinstance(usage.get("output_tokens_details"), dict):
            thinking = usage["output_tokens_details"].get("thinking_tokens")
        if thinking is not None:
            out["thinking_tokens"] = thinking
        if isinstance(env.get("modelUsage"), dict):
            out["models"] = sorted(env["modelUsage"].keys())
        for key in ("total_cost_usd", "num_turns"):
            if env.get(key) is not None:
                out[key] = env[key]
        return out

    def run_json_prompt(
        self,
        stage: str,
        prompt_text: str,
        schema_path: Path,
        logs_dir: Path,
        extra_validator: Callable[[dict[str, Any]], list[str]] | None = None,
        timeout_override: int | None = None,
        autofix: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
    ) -> dict[str, Any]:
        """Run the CLI non-interactively, validate the JSON output and log every attempt.

        `autofix` deterministically repairs trivially fixable output (missing empty arrays,
        over-long callout lists, ...) BEFORE validation, so such slips never cost a full
        regeneration (a script retry re-runs the most expensive model call of the pipeline).
        """
        logs_dir.mkdir(parents=True, exist_ok=True)
        (logs_dir / f"{stage}_prompt.txt").write_text(prompt_text, encoding="utf-8")

        settings = self.stage_settings(stage)
        max_retries = int(settings.get("max_retries", 2))
        backoff_sec = float(settings.get("retry_backoff_seconds", 3))
        timeout_sec = int(timeout_override or self.base_timeout())

        last_error = ""
        for attempt in range(1, max_retries + 2):
            retry_feedback = self.format_retry_feedback(last_error, attempt) if last_error else ""
            effective_prompt = prompt_text + retry_feedback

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
                    prompt_text=prompt_text,
                    schema_path=schema_path,
                    timeout_sec=timeout_sec,
                    logs_dir=logs_dir,
                    retry_feedback=retry_feedback,
                )
                proc = self._invoke(cmd, timeout_sec + 15, stdin_text, cwd=self.working_dir(stage, logs_dir))
                returncode = proc.returncode
                stdout = proc.stdout or ""
                stderr = proc.stderr or ""
                if returncode != 0:
                    last_error = f"{self.name} exited with code {returncode}: {stderr.strip() or stdout.strip()[:2000]}"
                else:
                    parsed = self.parse_stdout(stdout)
                    if autofix is not None and isinstance(parsed, dict):
                        fixed = autofix(parsed)
                        if isinstance(fixed, dict):
                            parsed = fixed
                    validation_errors = validate_json(parsed, schema_path)
                    if not validation_errors and extra_validator is not None:
                        validation_errors = extra_validator(parsed)
                    if not validation_errors:
                        self._write_attempt_log(
                            logs_dir, stage, attempt, cmd, returncode, stdout, stderr, parsed, [],
                            time.monotonic() - started, prompt_chars=len(effective_prompt),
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
                prompt_chars=len(effective_prompt),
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
        prompt_chars: int = 0,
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
        usage = self.extract_usage(stdout)
        if usage:
            log_record["usage"] = usage
        log_path = logs_dir / f"{stage}_{self.name}_attempt_{attempt}.json"
        log_path.write_text(json.dumps(log_record, ensure_ascii=False, indent=2), encoding="utf-8")
        # One line per CLI call so `pipeline.py llm-usage` can total calls / tokens per run.
        stage_model = str(self.stage_settings(stage).get("model") or "")
        ledger = {
            "stage": stage,
            "runner": self.name,
            **({"model": stage_model} if stage_model else {}),
            "attempt": attempt,
            "ok": not errors,
            "elapsed_sec": round(elapsed_sec, 1),
            "prompt_chars": prompt_chars,
            **usage,
        }
        with _USAGE_LOCK, (logs_dir / "llm_usage.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(ledger, ensure_ascii=False) + "\n")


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

    def working_dir(self, stage: str, logs_dir: Path) -> Path | None:
        """Per-run/stage directory outside the repository (``agy.isolated_workspace``).

        agy is an agent: run from the repository it read src/, config/, past attempt logs and
        even executed Python before answering (measured 2026-12-04: thumbnail 28 file reads +
        10 commands → 7 min print timeout → full retry). The isolated workspace only holds the
        files of this call.
        """
        settings = self.stage_settings(stage)
        if not bool(settings.get("isolated_workspace", True)):
            return None
        root_cfg = str(settings.get("workspace_dir") or "").strip()
        root = Path(root_cfg).expanduser() if root_cfg else Path(tempfile.gettempdir()) / "map-video-studio-agy"
        run_id = Path(logs_dir).resolve().parent.name or "run"
        ws = root / f"{run_id}_{stage}"
        ws.mkdir(parents=True, exist_ok=True)
        return ws

    def build_command(
        self,
        *,
        stage: str,
        attempt: int,
        prompt_text: str,
        schema_path: Path,
        timeout_sec: int,
        logs_dir: Path,
        retry_feedback: str = "",
    ) -> tuple[list[str], str | None]:
        agy_cfg = self.stage_settings(stage)
        guard = str(agy_cfg.get("tool_guard") or "").strip()
        # The tool guard sits before the retry feedback so the feedback stays the last block.
        prompt_text = prompt_text + (f"\n\n{guard}\n" if guard else "") + retry_feedback
        cli_prompt = prompt_text
        workspace = self.working_dir(stage, logs_dir)
        # agy reads the schema from a file: hand it a slim copy (no annotations), UTF-8 w/o BOM.
        slim_schema_path = logs_dir / f"{stage}.schema.min.json"
        if bool(agy_cfg.get("slim_schema", True)):
            slim_schema_path.write_text(self.slim_schema_text(schema_path), encoding="utf-8")
            schema_arg = slim_schema_path
        else:
            schema_arg = schema_path
        if workspace is not None:
            ws_schema = workspace / "schema.json"
            ws_schema.write_text(Path(schema_arg).read_text(encoding="utf-8"), encoding="utf-8")
            schema_arg = ws_schema
        if len(prompt_text) > self.inline_prompt_limit:
            prompt_file = logs_dir / f"{stage}_prompt_attempt_{attempt}.txt"
            prompt_file.write_text(prompt_text, encoding="utf-8")
            if workspace is not None:
                prompt_file = workspace / "prompt.txt"
                prompt_file.write_text(prompt_text, encoding="utf-8")
            cli_prompt = (
                "次のファイルに書かれた指示とデータに従って作業し、指定されたJSONスキーマに厳密一致するJSONのみを出力してください"
                "（このファイル以外のファイルは読まず、コマンドも実行しないこと）: "
                f"{prompt_file}"
            )
        cmd = [
            self._get_executable(),
            "-p",
            cli_prompt,
            "--output-format",
            "json",
            "--json-schema",
            str(schema_arg),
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
        retry_feedback: str = "",
    ) -> tuple[list[str], str | None]:
        st = self.stage_settings(stage)
        # The CLI's validator rejects unknown meta-schema URIs (e.g. draft 2020-12), so the
        # inline copy drops `$schema` / `$id` (and other annotation-only keywords such as
        # `description`). Local validation still uses the full schema file.
        schema_min = self.slim_schema_text(schema_path)
        max_inline = int(st.get("max_inline_schema_chars", 16000))
        pass_inline = bool(st.get("use_json_schema_flag", True)) and len(schema_min) <= max_inline

        if pass_inline and not bool(st.get("embed_schema_in_prompt", False)):
            # The schema already reaches the model as the structured-output tool definition;
            # embedding it in the prompt too doubled the schema's input tokens on every call.
            format_block = (
                "## 出力フォーマット（厳守）\n"
                "--json-schema で渡した JSON Schema に厳密に一致する JSON オブジェクトを1つだけ、構造化出力として返してください。"
                "前置き・説明文・Markdown のコードフェンスは付けないでください。\n"
            )
        else:
            format_block = (
                "## 出力フォーマット（厳守）\n"
                "次の JSON Schema に厳密に一致する JSON オブジェクトを1つだけ出力してください。"
                "前置き・説明文・Markdown のコードフェンスは付けないでください。\n"
                f"```json\n{schema_min}\n```\n"
            )
        stdin_prompt = f"{prompt_text}\n\n{format_block}{retry_feedback}"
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
