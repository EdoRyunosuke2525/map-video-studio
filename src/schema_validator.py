"""JSON Schema validation helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, Draft7Validator


class SchemaValidationError(Exception):
    """Raised when a JSON payload fails schema validation."""

    def __init__(self, schema_name: str, errors: list[str]) -> None:
        self.schema_name = schema_name
        self.errors = errors
        summary = "; ".join(errors[:5])
        super().__init__(f"Schema validation failed for {schema_name}: {summary}")


def load_schema(schema_path: Path) -> dict[str, Any]:
    """Load a UTF-8 JSON schema file without BOM."""
    return json.loads(schema_path.read_text(encoding="utf-8"))


def validate_json(data: Any, schema_path: Path) -> list[str]:
    """Return a list of validation error descriptions (empty when valid)."""
    schema = load_schema(schema_path)
    validator_cls = Draft202012Validator if "2020-12" in schema.get("$schema", "") else Draft7Validator
    validator = validator_cls(schema)
    errors = sorted(validator.iter_errors(data), key=lambda err: list(err.absolute_path))
    formatted: list[str] = []
    for err in errors:
        path = ".".join(str(part) for part in err.absolute_path) or "<root>"
        formatted.append(f"{path}: {err.message}")
    return formatted


def assert_valid_json(data: Any, schema_path: Path) -> None:
    """Validate data against schema_path, raising SchemaValidationError on failure."""
    errors = validate_json(data, schema_path)
    if errors:
        raise SchemaValidationError(schema_path.name, errors)
