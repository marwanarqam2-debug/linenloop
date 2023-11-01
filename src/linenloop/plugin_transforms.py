"""The closed catalogue of plugin hook transformations.

A plugin hook is *declared data*, never code: a manifest names one
transformation from this catalogue, the fields it may touch, and
bounded parameters. Applying a hook is therefore a pure function
over a flat record of scalars -- there is no import, no eval, no
attribute access and no way for a manifest to name anything outside
this file. Adding a transformation is a code change with tests,
which is exactly the review a new capability deserves.

Every transformation validates its parameters at manifest time
(:func:`validate_transform`) and its input at run time
(:func:`apply_transform`); a record carrying nested structures or
oversized strings is refused, not truncated into compliance.
"""

from __future__ import annotations

import re
from typing import Any

from linenloop import validation as v
from linenloop.errors import ValidationError
from linenloop.platform_common import check_keys, refuse_control_characters

MAX_RECORD_FIELDS = 64
MAX_FIELD_CHARS = 2000
_FIELD_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

# transform -> (parameter keys, what it does). The catalogue is the
# sandbox: a manifest can only ever name a key of this dict.
TRANSFORMS: dict[str, tuple[tuple[str, ...], str]] = {
    "trim_fields": (("fields",), "strip surrounding whitespace from text fields"),
    "lower_fields": (("fields",), "lowercase text fields (emails, codes)"),
    "upper_fields": (("fields",), "uppercase text fields (codes)"),
    "redact_fields": (("fields",), "replace field values with [redacted]"),
    "drop_fields": (("fields",), "remove fields from the record"),
    "default_field": (("field", "value"), "set a field only when absent or blank"),
    "rename_field": (("from", "to"), "rename one field, refusing to overwrite"),
    "clamp_int": (("field", "minimum", "maximum"), "clamp an integer into a range"),
    "prefix_field": (("field", "prefix"), "prepend a bounded literal prefix"),
    "suffix_field": (("field", "suffix"), "append a bounded literal suffix"),
}


def _field_name(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _FIELD_RE.match(value):
        raise ValidationError(f"{field} must be a plain field name: {value!r}")
    return value


def _field_list(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or not value or len(value) > MAX_RECORD_FIELDS:
        raise ValidationError(f"{field} must be a list of 1 to {MAX_RECORD_FIELDS} fields")
    fields = [_field_name(item, field) for item in value]
    if len(set(fields)) != len(fields):
        raise ValidationError(f"{field} names a field twice")
    return fields


def _literal(value: Any, field: str, max_length: int = 64) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be text: {value!r}")
    refuse_control_characters(value, field)
    if len(value) > max_length:
        raise ValidationError(f"{field} must be at most {max_length} characters")
    return value


def validate_transform(name: str, params: Any) -> dict[str, Any]:
    """Validate one declared transformation; return cleaned params."""
    cleaned_name = name.strip().lower() if isinstance(name, str) else ""
    if cleaned_name not in TRANSFORMS:
        known = ", ".join(sorted(TRANSFORMS))
        raise ValidationError(f"unknown transform {name!r}; catalogue: {known}")
    if not isinstance(params, dict):
        raise ValidationError(f"transform {cleaned_name} params must be a JSON object")
    allowed, _ = TRANSFORMS[cleaned_name]
    check_keys(params, allowed, f"transform {cleaned_name} params")
    missing = [key for key in allowed if key not in params]
    if missing:
        raise ValidationError(f"transform {cleaned_name} params missing {missing}")
    cleaned: dict[str, Any] = {}
    for key in allowed:
        value = params[key]
        if key == "fields":
            cleaned[key] = _field_list(value, "fields")
        elif key in ("field", "from", "to"):
            cleaned[key] = _field_name(value, key)
        elif key in ("minimum", "maximum"):
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValidationError(f"{key} must be a whole number: {value!r}")
            cleaned[key] = v.require_int(value, key, -(10**12), 10**12)
        elif key == "value":
            cleaned[key] = _scalar(value, "value")
        else:  # prefix / suffix literals
            cleaned[key] = _literal(value, key)
    if cleaned_name == "clamp_int" and cleaned["minimum"] > cleaned["maximum"]:
        raise ValidationError("clamp_int minimum must not exceed maximum")
    if cleaned_name == "rename_field" and cleaned["from"] == cleaned["to"]:
        raise ValidationError("rename_field from and to must differ")
    return cleaned


def _scalar(value: Any, field: str) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, int):
        return value
    if isinstance(value, float):
        raise ValidationError(f"{field} must not be a float; use integer cents or text")
    if isinstance(value, str):
        refuse_control_characters(value, field)
        if len(value) > MAX_FIELD_CHARS:
            raise ValidationError(f"{field} must be at most {MAX_FIELD_CHARS} characters")
        return value
    raise ValidationError(f"{field} must be a scalar (text, integer, boolean or null)")


def validate_record(record: Any) -> dict[str, Any]:
    """A hook record is a flat, bounded map of scalars. Nothing else."""
    if not isinstance(record, dict):
        raise ValidationError("hook record must be a JSON object")
    if len(record) > MAX_RECORD_FIELDS:
        raise ValidationError(f"hook record has more than {MAX_RECORD_FIELDS} fields")
    return {
        _field_name(key, "record field"): _scalar(value, f"record field {key}")
        for key, value in record.items()
    }


def _text_field(record: dict[str, Any], field: str) -> str | None:
    value = record.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"field {field} is not text: {value!r}")
    return value


def apply_transform(name: str, params: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    """Apply one catalogue transformation to a validated record.

    The input record is not mutated; the result is a new dict the
    caller may persist or hand on. Fields a transformation names but
    the record lacks are skipped (except ``default_field``, whose
    whole job is absence) -- a hook over optional fields must not
    fail every record that legitimately omits one.
    """
    cleaned = validate_transform(name, params)
    result = validate_record(record)
    transform = name.strip().lower()
    if transform in ("trim_fields", "lower_fields", "upper_fields"):
        for field in cleaned["fields"]:
            text = _text_field(result, field)
            if text is None:
                continue
            result[field] = {
                "trim_fields": text.strip(),
                "lower_fields": text.lower(),
                "upper_fields": text.upper(),
            }[transform]
    elif transform == "redact_fields":
        for field in cleaned["fields"]:
            if field in result:
                result[field] = "[redacted]"
    elif transform == "drop_fields":
        for field in cleaned["fields"]:
            result.pop(field, None)
    elif transform == "default_field":
        current = result.get(cleaned["field"])
        if current is None or (isinstance(current, str) and not current.strip()):
            result[cleaned["field"]] = cleaned["value"]
    elif transform == "rename_field":
        source, target = cleaned["from"], cleaned["to"]
        if source in result:
            if target in result:
                raise ValidationError(f"rename_field would overwrite field {target}")
            result[target] = result.pop(source)
    elif transform == "clamp_int":
        value = result.get(cleaned["field"])
        if value is not None:
            if not isinstance(value, int) or isinstance(value, bool):
                raise ValidationError(f"field {cleaned['field']} is not an integer")
            result[cleaned["field"]] = min(cleaned["maximum"], max(cleaned["minimum"], value))
    elif transform in ("prefix_field", "suffix_field"):
        field = cleaned["field"]
        text = _text_field(result, field)
        if text is not None:
            joined = (
                cleaned["prefix"] + text
                if transform == "prefix_field"
                else text + cleaned["suffix"]
            )
            if len(joined) > MAX_FIELD_CHARS:
                raise ValidationError(f"field {field} would exceed {MAX_FIELD_CHARS} chars")
            result[field] = joined
    return result


def transform_catalogue() -> list[dict[str, Any]]:
    """The catalogue as data, for CLI listing and documentation."""
    return [
        {"transform": name, "params": list(params), "description": description}
        for name, (params, description) in sorted(TRANSFORMS.items())
    ]
