"""Schema-based input validation and structured error response helpers."""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID
import math
import re
from typing import Callable
from dataclasses import dataclass, field
from typing import Any


_FORMATS = {"email": "email", "date": "date", "datetime": "date-time", "uuid": "uuid"}


def _valid_email(value: str) -> bool:
    local, _, domain = value.partition("@")
    if len(value) > 254 or len(local) > 64 or "." not in domain:
        return False
    if not all(re.fullmatch(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+", part)
               for part in local.split(".")):
        return False
    return all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
               for label in domain.split("."))


def _matches_format(value: str, kind: str) -> bool:
    if kind == "email":
        return _valid_email(value)
    try:
        if kind == "uuid":
            return len(value) == 36 and str(UUID(value)) == value.lower()
        if kind == "date":
            return date.fromisoformat(value).isoformat() == value
        if not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:[.][0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", value
        ):
            return False
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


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

    choices: tuple | None = None
    pattern: str | None = None
    validator: Callable[[Any], str | None] | None = None
    _regex: re.Pattern | None = field(init=False, default=None, repr=False, compare=False)

    deprecated: bool = False
    deprecation_note: str | None = None
    format: str | None = None

    def __post_init__(self):
        if self.format is not None:
            if not isinstance(self.format, str) or self.format not in _FORMATS:
                raise ValueError("Unsupported string format")
            types = self.expected_type if isinstance(self.expected_type, tuple) else (self.expected_type,)
            if str not in types:
                raise ValueError("format requires a string type")
        if self.pattern is not None:
            if not isinstance(self.pattern, str):
                raise ValueError("pattern must be a string")
            try:
                object.__setattr__(self, "_regex", re.compile(self.pattern))
            except re.error as exc:
                raise ValueError("Invalid field pattern") from exc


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


def coerce_strings(payload: dict[str, Any], schema: dict[str, FieldRule]) -> dict[str, Any]:
    """Copy query parameters, leaving failed conversions for validate_payload to report."""
    def convert(value, rule):
        if not isinstance(value, str):
            return value
        expected = rule.expected_type
        types = expected if isinstance(expected, tuple) else (expected,)
        if isinstance(value, types):
            return value
        text = value.strip()
        for kind in types:
            if kind is bool:
                normalized = text.lower()
                if normalized in ("true", "1", "false", "0"):
                    return normalized in ("true", "1")
            elif kind in (int, float) and "_" not in text:
                try:
                    number = kind(text)
                except ValueError:
                    continue
                if kind is int or math.isfinite(number):
                    return number
        return value

    result = payload.copy()
    for name, rule in schema.items():
        if name not in payload:
            continue
        value = payload[name]
        if isinstance(value, list) and rule.items is not None:
            result[name] = [convert(item, rule.items) for item in value]
        else:
            result[name] = convert(value, rule)
    return result


def _check_max_keys(max_keys):
    if max_keys is not None and (type(max_keys) is not int or max_keys < 0):
        raise ValueError("max_keys must be a nonnegative integer or None")


def validate_payload(
    payload: Any,
    schema: dict[str, FieldRule],
    *,
    allow_extra: bool = False,
    max_depth: int = 16,
    max_keys: int | None = None,
    warnings: list[dict] | None = None,
) -> tuple[bool, dict[str, Any]]:
    """Validate a mapping payload against field rules.

    max_keys bounds each validated object, counting even ignored keys.
    Supply a list via warnings to collect deprecated field paths separately.
    Returns (True, sanitized_payload) on success, or (False, error_body) on failure.
    """
    _check_max_keys(max_keys)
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
            if rule.format is not None and not _matches_format(value, rule.format):
                return fail(f"invalid_{rule.format}")
        if type(value) in (int, float):
            if rule.min_value is not None and value < rule.min_value:
                return fail(f"min_value_{rule.min_value}")
            if rule.max_value is not None and value > rule.max_value:
                return fail(f"max_value_{rule.max_value}")
        if isinstance(value, (dict, list)) and depth > max_depth:
            return fail("max_depth_exceeded")
        if isinstance(value, dict) and max_keys is not None and len(value) > max_keys:
            return fail("max_keys_exceeded")
        prior_errors = len(details)
        if isinstance(value, dict) and rule.fields is not None:
            value = visit(value, rule.fields, path + ".", depth)
        if isinstance(value, list):
            if rule.min_items is not None and len(value) < rule.min_items:
                return fail(f"min_items_{rule.min_items}")
            if rule.max_items is not None and len(value) > rule.max_items:
                return fail(f"max_items_{rule.max_items}")
            if rule.items is not None:
                value = [
                    clean(v, rule.items, f"{path}[{i}]", depth + 1) for i, v in enumerate(value)
                ]
        if len(details) != prior_errors:
            return None
        if rule.choices is not None and value not in rule.choices:
            return fail("invalid_choice")
        if isinstance(value, str) and rule._regex is not None and not rule._regex.fullmatch(value):
            return fail("pattern_mismatch")
        if rule.validator is not None:
            issue = rule.validator(value)
            if issue is not None:
                return fail(issue)
        return value

    def visit(obj, fields, prefix, depth):
        result = {}
        for name, rule in fields.items():
            path = prefix + name
            if rule.deprecated and name in obj and warnings is not None:
                warnings.append({"field": path, "issue": "deprecated", "note": rule.deprecation_note})
            if obj.get(name) is None:
                if rule.required:
                    details.append({"field": path, "issue": "missing_required_field"})
            else:
                result[name] = clean(obj[name], rule, path, depth + 1)
        if not allow_extra:
            for name in sorted(obj.keys() - fields.keys(), key=str):
                details.append({"field": prefix + str(name), "issue": "unexpected_field"})
        return result

    if max_keys is not None and len(payload) > max_keys:
        details.append({"field": "$", "issue": "max_keys_exceeded"})
    else:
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
        if rule.choices is not None:
            node["enum"] = list(rule.choices)
        if rule.pattern is not None:
            node["pattern"] = "^(?:" + rule.pattern + ")$"
        if rule.format is not None:
            node["format"] = _FORMATS[rule.format]
        if rule.deprecated:
            node["deprecated"] = True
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

def validate_batch(payloads, schema, allow_extra=False, *, warnings=None, max_keys=None):
    """Return cleaned items in order and errors keyed by zero-based input index."""
    _check_max_keys(max_keys)
    valid, errors = [], {}
    for index, payload in enumerate(payloads):
        notices = [] if warnings is not None else None
        ok, result = validate_payload(
            payload, schema, allow_extra=allow_extra, warnings=notices, max_keys=max_keys
        )
        if notices:
            warnings.extend(dict(entry, index=index) for entry in notices)
        if ok:
            valid.append(result)
        else:
            errors[index] = result
    return valid, errors
