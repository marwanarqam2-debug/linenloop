"""Import connectors: file-based definitions and mapping specs.

A connector is a stored, reviewable answer to "how does this
supplier's spreadsheet become customers?" -- a target entity from a
closed list, a source format, and a mapping from target fields to
source columns with transformations from a closed catalogue. The
mapping is validated when the connector is defined, not when the
file arrives at 2 a.m.: unknown target fields, unmapped required
fields and transform/kind mismatches (``cents`` into a text field)
are definition errors.

Targets reuse the CSV interchange column specs, so a connector and
a CSV import agree on what a customer row is; the ``status`` column
is deliberately not mappable, because imported records start life
through the domain creators, not in a state the file chose.
Execution (dry-run, apply, row errors) lives in
:mod:`linenloop.connector_runs`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from linenloop import validation as v
from linenloop.csv_specs import ENTITIES
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.platform_common import (
    canonical_json,
    check_keys,
    parse_json_object,
    read_bounded_text,
    refuse_control_characters,
)
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, list_coded

SOURCE_FORMATS = ("csv", "json")
CONNECTOR_STATUSES = ("active", "disabled", "retired")
# Entities whose domain creator a connector may drive. Contracts,
# deliveries and invoices are derived from operations, not imported
# from a file that could invent balances.
TARGET_ENTITIES = ("customers", "items", "plants", "vehicles")
# transform -> column kinds it may feed.
TRANSFORM_KINDS: dict[str, tuple[str, ...]] = {
    "trim": ("text",),
    "upper": ("text",),
    "lower": ("text",),
    "int": ("int",),
    "cents": ("cents",),
    "date": ("date",),
    "bool": ("bool",),
}
_DEFINITION_KEYS = ("code", "name", "target_entity", "source_format", "mapping", "description")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("disabled", "retired"),
    "disabled": ("active", "retired"),
    "retired": (),
}


def target_fields(entity: str) -> dict[str, tuple[str, bool]]:
    """Mappable target fields: name -> (kind, required)."""
    spec = ENTITIES[entity]
    return {
        column.name: (column.kind, column.required)
        for column in spec.columns
        if column.name != "status"
    }


def _source_name(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 64:
        raise ValidationError(f"mapping for {field} needs a source column name")
    return refuse_control_characters(value.strip(), f"mapping source for {field}")


def validate_mapping(entity: str, mapping: Any) -> dict[str, dict[str, Any]]:
    """Validate a mapping spec; return its canonical form.

    Each entry is a source column name, or an object with ``source``
    and optional ``transform``/``default``. A default with no source
    is a constant column (every imported customer is a hotel); a
    required field with neither is a definition that can never
    succeed, refused now rather than per-row forever.
    """
    entity = v.require_choice(entity, TARGET_ENTITIES, "target entity")
    if not isinstance(mapping, dict) or not mapping:
        raise ValidationError("connector mapping must be a non-empty JSON object")
    fields = target_fields(entity)
    cleaned: dict[str, dict[str, Any]] = {}
    for field, entry in mapping.items():
        if field not in fields:
            known = ", ".join(sorted(fields))
            raise ValidationError(
                f"mapping names unknown {entity} field {field!r}; mappable: {known}"
            )
        kind, _required = fields[field]
        if isinstance(entry, str):
            entry = {"source": entry}
        if not isinstance(entry, dict):
            raise ValidationError(f"mapping for {field} must be a column name or object")
        check_keys(entry, ("source", "transform", "default"), f"mapping for {field}")
        spec: dict[str, Any] = {}
        if "source" in entry:
            spec["source"] = _source_name(entry["source"], field)
        transform = str(entry.get("transform", "")).strip().lower()
        if transform:
            if transform not in TRANSFORM_KINDS:
                known = ", ".join(sorted(TRANSFORM_KINDS))
                raise ValidationError(
                    f"mapping for {field} names unknown transform {transform!r}; catalogue: {known}"
                )
            if kind not in TRANSFORM_KINDS[transform]:
                raise ValidationError(f"transform {transform} cannot feed {kind} field {field}")
            spec["transform"] = transform
        if "default" in entry:
            default = entry["default"]
            if isinstance(default, (dict, list, float)):
                raise ValidationError(f"default for {field} must be a scalar")
            if isinstance(default, str):
                refuse_control_characters(default, f"default for {field}")
                if len(default) > 500:
                    raise ValidationError(f"default for {field} is longer than 500 chars")
            spec["default"] = default
        if "source" not in spec and "default" not in spec:
            raise ValidationError(f"mapping for {field} needs a source or a default")
        cleaned[field] = spec
    unmapped = [
        field for field, (_kind, required) in fields.items() if required and field not in cleaned
    ]
    if unmapped:
        raise ValidationError(
            f"mapping leaves required {entity} field(s) unmapped: {', '.join(unmapped)}"
        )
    return cleaned


def validate_definition(document: Any) -> dict[str, Any]:
    """Validate a connector definition document (file or CLI JSON)."""
    if not isinstance(document, dict):
        raise ValidationError("connector definition must be a JSON object")
    check_keys(document, _DEFINITION_KEYS, "connector definition")
    entity = v.require_choice(
        str(document.get("target_entity", "")), TARGET_ENTITIES, "target entity"
    )
    name = document.get("name", "")
    if not isinstance(name, str) or not name.strip():
        raise ValidationError("connector name must not be blank")
    description = document.get("description", "")
    if not isinstance(description, str):
        raise ValidationError("connector description must be text")
    return {
        "code": v.require_code(str(document.get("code", "")), "connector code"),
        "name": refuse_control_characters(v.require_text(name, "name"), "name"),
        "target_entity": entity,
        "source_format": v.require_choice(
            str(document.get("source_format", "")), SOURCE_FORMATS, "source format"
        ),
        "mapping": validate_mapping(entity, document.get("mapping")),
        "description": v.optional_text(description, "description", 1000),
    }


@mutation
def create_connector(db: Database, actor: str, definition: dict[str, Any]) -> Row:
    cleaned = validate_definition(definition)
    ensure_new_code(db, "connectors", cleaned["code"], "connector")
    now = utc_now()
    cursor = db.execute(
        "INSERT INTO connectors (code, name, target_entity, source_format, mapping,"
        " description, status, created_by, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
        (
            cleaned["code"],
            cleaned["name"],
            cleaned["target_entity"],
            cleaned["source_format"],
            canonical_json(cleaned["mapping"]),
            cleaned["description"],
            actor,
            now,
            now,
        ),
    )
    db.audit(
        actor,
        "connector.create",
        "connector",
        int(cursor.lastrowid or 0),
        {"code": cleaned["code"], "target": cleaned["target_entity"]},
    )
    return get_connector(db, cleaned["code"])


@mutation
def create_connector_file(
    db: Database, actor: str, path: str | Path, base_dir: str | Path | None = None
) -> Row:
    text = read_bounded_text(path, "connector definition", base_dir)
    return create_connector(db, actor, parse_json_object(text, "connector definition"))


def get_connector(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, "SELECT * FROM connectors WHERE code = ?", code, "connector", "connector code"
    )


def list_connectors(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, CONNECTOR_STATUSES)
    return list_coded(db, "connectors", limit, ("status", status))


@mutation
def update_connector_mapping(db: Database, actor: str, code: str, mapping: dict[str, Any]) -> Row:
    """Replace a disabled connector's mapping.

    An active connector's mapping is what the next scheduled import
    will do; changing it mid-flight is how a file that imported
    cleanly yesterday corrupts today with no record of the change
    of meaning. Disable, remap, re-enable: each step audited.
    """
    connector = get_connector(db, code)
    if connector["status"] != "disabled":
        raise StateError(f"connector {code} is {connector['status']}; disable it before remapping")
    cleaned = validate_mapping(str(connector["target_entity"]), mapping)
    db.execute(
        "UPDATE connectors SET mapping = ?, updated_at = ? WHERE id = ?",
        (canonical_json(cleaned), utc_now(), connector["id"]),
    )
    db.audit(actor, "connector.remap", "connector", int(connector["id"]), {"code": code})
    return get_connector(db, code)


@mutation
def set_connector_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, CONNECTOR_STATUSES, "connector status")
    connector = get_connector(db, code)
    check_transition(str(connector["status"]), status, _TRANSITIONS, "connector", code)
    db.execute(
        "UPDATE connectors SET status = ?, updated_at = ? WHERE id = ?",
        (status, utc_now(), connector["id"]),
    )
    db.audit(
        actor,
        "connector.status",
        "connector",
        int(connector["id"]),
        {"code": code, "from": connector["status"], "to": status},
    )
    return get_connector(db, code)


def connector_mapping(connector: Row) -> dict[str, dict[str, Any]]:
    """The stored mapping, re-validated on the way out.

    A database restored from an older export could carry a mapping
    this build no longer accepts; re-validating at use time fails
    loudly at the connector, not mysteriously per row.
    """
    stored = json.loads(str(connector["mapping"]))
    return validate_mapping(str(connector["target_entity"]), stored)
