"""Per-run LLM usage report (`pipeline.py llm-usage --run-id <id>`).

Reads `logs/*_<runner>_attempt_<n>.json` (every CLI call, with the envelope's usage block for
`claude`) and totals calls, retries, prompt size, input/output tokens and cost per stage.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

_ATTEMPT_RE = re.compile(r"^(?P<stage>[a-z_]+)_(?P<runner>agy|claude)_attempt_(?P<n>\d+)\.json$")


def _usage_from_stdout(stdout: str) -> dict[str, Any]:
    try:
        env = json.loads((stdout or "").strip())
    except (json.JSONDecodeError, ValueError):
        return {}
    if not isinstance(env, dict):
        return {}
    usage = env.get("usage") if isinstance(env.get("usage"), dict) else {}
    out = {
        k: usage.get(k)
        for k in (
            "input_tokens",
            "cache_creation_input_tokens",
            "cache_read_input_tokens",
            "cache_read_tokens",
            "output_tokens",
            "thinking_tokens",
        )
    }
    if out.get("cache_read_input_tokens") is None and out.get("cache_read_tokens") is not None:
        out["cache_read_input_tokens"] = out["cache_read_tokens"]
    out.pop("cache_read_tokens", None)
    if out.get("thinking_tokens") is None and isinstance(usage.get("output_tokens_details"), dict):
        out["thinking_tokens"] = usage["output_tokens_details"].get("thinking_tokens")
    out["total_cost_usd"] = env.get("total_cost_usd")
    return {k: v for k, v in out.items() if v is not None}


def summarize_llm_usage(logs_dir: Path) -> dict[str, Any]:
    stages: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "calls": 0,
            "failed_attempts": 0,
            "prompt_chars": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "thinking_tokens": 0,
            "elapsed_sec": 0.0,
            "cost_usd": 0.0,
        }
    )
    for path in sorted(Path(logs_dir).glob("*_attempt_*.json")):
        m = _ATTEMPT_RE.match(path.name)
        if not m:
            continue
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        st = stages[f"{m.group('stage')} ({m.group('runner')})"]
        st["calls"] += 1
        if rec.get("errors"):
            st["failed_attempts"] += 1
        st["elapsed_sec"] += float(rec.get("elapsed_sec") or 0.0)
        usage = rec.get("usage") or _usage_from_stdout(str(rec.get("stdout") or ""))
        st["input_tokens"] += int(
            (usage.get("input_tokens") or 0)
            + (usage.get("cache_creation_input_tokens") or 0)
            + (usage.get("cache_read_input_tokens") or 0)
        )
        st["output_tokens"] += int(usage.get("output_tokens") or 0)
        st["thinking_tokens"] += int(usage.get("thinking_tokens") or 0)
        st["cost_usd"] += float(usage.get("total_cost_usd") or 0.0)
        prompt_file = Path(logs_dir) / f"{m.group('stage')}_prompt.txt"
        if prompt_file.exists() and not st["prompt_chars"]:
            st["prompt_chars"] = len(prompt_file.read_text(encoding="utf-8"))
    total = {
        "calls": sum(s["calls"] for s in stages.values()),
        "failed_attempts": sum(s["failed_attempts"] for s in stages.values()),
        "input_tokens": sum(s["input_tokens"] for s in stages.values()),
        "output_tokens": sum(s["output_tokens"] for s in stages.values()),
        "thinking_tokens": sum(s["thinking_tokens"] for s in stages.values()),
        "elapsed_sec": round(sum(s["elapsed_sec"] for s in stages.values()), 1),
        "cost_usd": round(sum(s["cost_usd"] for s in stages.values()), 4),
    }
    for s in stages.values():
        s["elapsed_sec"] = round(s["elapsed_sec"], 1)
        s["cost_usd"] = round(s["cost_usd"], 4)
    return {"logs_dir": str(logs_dir), "stages": dict(stages), "total": total}
