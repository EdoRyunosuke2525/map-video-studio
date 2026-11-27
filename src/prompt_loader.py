"""External prompt template loading and rendering."""

from __future__ import annotations

from pathlib import Path
from typing import Mapping


def render_prompt_template(template_path: Path, variables: Mapping[str, object]) -> str:
    """Load a markdown prompt file and substitute {{key}} placeholders safely."""
    content = template_path.read_text(encoding="utf-8")
    for key, value in variables.items():
        content = content.replace(f"{{{{{key}}}}}", str(value))
    return content
