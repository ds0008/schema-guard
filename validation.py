"""Schema-based input validation and structured error response helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FieldRule:
    """Validation rule for a single payload field."""

    expected_type: type | tuple[type, ...]
    required: bool = True
    min_length: int | None = None
    max_length: int | None = None
    min_value: int | float | None = None
    max_value: int | float | None = None
    fields: dict[str, FieldRule] | None = None
    items: FieldRule | None = None
    min_items: int | None = None
    max_items: int | None = None


def error_response(
    code: str, message: str, details: list[dict[str, str]] | None = None, status: int = 400
) -> tuple[int, dict[str, Any]]:
    """Return a consistent, machine-readable error response tuple (status, body)."""
    return status, {
        "error": {
            "code": code,
            "message": message,
            "details": details or [],
        }
    }


def validate_payload(
    payload: Any,
    schema: dict[str, FieldRule],
    *,
    allow_extra: bool = False,
    max_depth: int = 16,
) -> tuple[bool, dict[str, Any]]:
    """Validate a mapping payload against field rules.

    Returns (True, sanitized_payload) on success, or (False, error_body) on failure.
    """
    if not isinstance(payload, dict):
        _, body = error_response("invalid_payload", "Request payload must be a JSON object.")
        return False, body

    details: list[dict[str, str]] = []

    def clean(value, rule, path, depth):
        def fail(issue):
            details.append({"field": path, "issue": issue})

        types = (
            rule.expected_type if isinstance(rule.expected_type, tuple) else (rule.expected_type,)
        )
        if not isinstance(value, types) or (isinstance(value, bool) and bool not in types):
            return fail("invalid_type")
        if isinstance(value, str):
            value = value.strip()
            if rule.min_length is not None and len(value) < rule.min_length:
                return fail(f"min_length_{rule.min_length}")
            if rule.max_length is not None and len(value) > rule.max_length:
                return fail(f"max_length_{rule.max_length}")
        if type(value) in (int, float):
            if rule.min_value is not None and value < rule.min_value:
                return fail(f"min_value_{rule.min_value}")
            if rule.max_value is not None and value > rule.max_value:
                return fail(f"max_value_{rule.max_value}")
        if isinstance(value, (dict, list)) and depth > max_depth:
            return fail("max_depth_exceeded")
        if isinstance(value, dict) and rule.fields is not None:
            return visit(value, rule.fields, path + ".", depth)
        if isinstance(value, list):
            if rule.min_items is not None and len(value) < rule.min_items:
                return fail(f"min_items_{rule.min_items}")
            if rule.max_items is not None and len(value) > rule.max_items:
                return fail(f"max_items_{rule.max_items}")
            if rule.items is not None:
                return [
                    clean(v, rule.items, f"{path}[{i}]", depth + 1) for i, v in enumerate(value)
                ]
        return value

    def visit(obj, fields, prefix, depth):
        result = {}
        for name, rule in fields.items():
            path = prefix + name
            if obj.get(name) is None:
                if rule.required:
                    details.append({"field": path, "issue": "missing_required_field"})
            else:
                result[name] = clean(obj[name], rule, path, depth + 1)
        if not allow_extra:
            for name in sorted(obj.keys() - fields.keys(), key=str):
                details.append({"field": prefix + str(name), "issue": "unexpected_field"})
        return result

    sanitized = visit(payload, schema, "", 0)
    if details:
        _, body = error_response(
            "validation_error", "One or more fields failed validation.", details
        )
        return False, body
    return True, sanitized


def to_json_schema(schema: dict[str, FieldRule], *, allow_extra=False):
    """Export structural constraints. Runtime string trimming is separate."""
    names = {
        int: "integer",
        float: "number",
        bool: "boolean",
        str: "string",
        dict: "object",
        list: "array",
        type(None): "null",
    }

    def export(rule):
        types = (
            rule.expected_type if isinstance(rule.expected_type, tuple) else (rule.expected_type,)
        )
        try:
            labels = sorted({names[t] for t in types})
        except KeyError as exc:
            raise ValueError("Unsupported JSON type") from exc
        node = {"type": labels[0] if len(labels) == 1 else labels}
        for key, bound in (
            ("minLength", rule.min_length),
            ("maxLength", rule.max_length),
            ("minimum", rule.min_value),
            ("maximum", rule.max_value),
            ("minItems", rule.min_items),
            ("maxItems", rule.max_items),
        ):
            if bound is not None:
                node[key] = bound
        if rule.fields is not None:
            node.update(properties(rule.fields))
        if rule.items is not None:
            node["items"] = export(rule.items)
        return node

    def properties(fields):
        return {
            "properties": {k: export(fields[k]) for k in sorted(fields)},
            "required": sorted(k for k, v in fields.items() if v.required),
            "additionalProperties": allow_extra,
        }

    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        **properties(schema),
    }
