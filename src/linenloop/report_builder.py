"""Saved report definitions: named, versioned, validated on write.

A definition is stored as JSON exactly as
:func:`linenloop.report_catalog.validate_definition` normalised it, so
what runs later is what was validated when it was saved -- the runner
re-validates anyway, because the catalogue may have narrowed since.
Editing bumps ``version`` so a schedule's output can be tied to the
definition revision that produced it. Retiring is the soft stop;
deleting is refused while schedules or run history reference the
definition, because that history must stay explainable.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.report_catalog import validate_dataset, validate_definition

DEFINITION_STATUSES = ("active", "retired")


def _present(row: Row) -> Row:
    """A stored row with its definition JSON parsed back to a dict."""
    presented = dict(row)
    presented["definition"] = json.loads(str(row["definition"]))
    return presented


@mutation
def create_report_definition(
    db: Database,
    actor: str,
    code: str,
    name: str,
    dataset: str,
    definition: dict[str, Any],
    owner: str = "",
) -> Row:
    """Save a new definition after full catalogue validation."""
    code = v.require_code(code, "report code")
    name = v.require_text(name, "report name")
    ds = validate_dataset(dataset)
    normalised = validate_definition(ds.key, definition)
    owner = v.optional_text(owner, "owner", 100) or actor
    ensure_new_code(db, "report_definitions", code, "report definition")
    now = utc_now()
    cursor = db.execute(
        "INSERT INTO report_definitions (code, name, dataset, definition, owner,"
        " status, version, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'active', 1, ?, ?)",
        (
            code,
            name,
            ds.key,
            json.dumps(normalised, sort_keys=True),
            owner,
            now,
            now,
        ),
    )
    db.audit(
        actor,
        "reportdef.create",
        "report_definition",
        int(cursor.lastrowid or 0),
        {"code": code, "dataset": ds.key, "owner": owner},
    )
    return get_report_definition(db, code)


def get_report_definition(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT * FROM report_definitions WHERE code = ?",
        code,
        "report definition",
        "report code",
    )
    return _present(row)


def list_report_definitions(
    db: Database,
    dataset: str | None = None,
    status: str | None = None,
    owner: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if dataset is not None:
        dataset = validate_dataset(dataset).key
    status = v.check_listing(limit, status, DEFINITION_STATUSES)
    rows = list_coded(
        db,
        "report_definitions",
        limit,
        ("dataset", dataset),
        ("status", status),
        ("owner", owner),
    )
    return [_present(row) for row in rows]


@mutation
def update_report_definition(
    db: Database,
    actor: str,
    code: str,
    definition: dict[str, Any] | None = None,
    name: str | None = None,
) -> Row:
    """Replace the definition and/or name; bumps ``version``.

    The dataset itself is immutable: pointing a saved report at a
    different table under the same code would make its run history
    lie, so that is a new definition (clone, then edit) instead.
    """
    current = get_report_definition(db, code)
    if current["status"] == "retired":
        raise StateError(f"report definition {code} is retired and cannot be edited")
    if definition is None and name is None:
        raise ValidationError("nothing to update: pass a definition and/or a name")
    new_name = v.require_text(name, "report name") if name is not None else str(current["name"])
    normalised = (
        validate_definition(str(current["dataset"]), definition)
        if definition is not None
        else current["definition"]
    )
    db.execute(
        "UPDATE report_definitions SET name = ?, definition = ?,"
        " version = version + 1, updated_at = ? WHERE id = ?",
        (
            new_name,
            json.dumps(normalised, sort_keys=True),
            utc_now(),
            int(current["id"]),
        ),
    )
    db.audit(
        actor,
        "reportdef.update",
        "report_definition",
        int(current["id"]),
        {"code": code, "version": int(current["version"]) + 1},
    )
    return get_report_definition(db, code)


@mutation
def clone_report_definition(
    db: Database,
    actor: str,
    code: str,
    new_code: str,
    name: str | None = None,
) -> Row:
    """Copy a definition under a new code, owned by the cloner.

    Cloning a retired definition is allowed and produces an active
    copy: that is the supported way to revive a retired report
    without rewriting its history.
    """
    source = get_report_definition(db, code)
    cloned = create_report_definition(
        db,
        actor,
        new_code,
        name if name is not None else f"{source['name']} (copy)",
        str(source["dataset"]),
        source["definition"],
        owner=actor,
    )
    db.audit(
        actor,
        "reportdef.clone",
        "report_definition",
        int(cloned["id"]),
        {"code": cloned["code"], "cloned_from": code},
    )
    return cloned


def _reference_counts(db: Database, definition_id: int) -> dict[str, int]:
    row = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM report_schedules WHERE definition_id = ?) AS schedules,"
        " (SELECT COUNT(*) FROM report_schedules"
        "   WHERE definition_id = ? AND status = 'active') AS active_schedules,"
        " (SELECT COUNT(*) FROM report_runs WHERE definition_id = ?) AS runs",
        (definition_id, definition_id, definition_id),
    )
    if row is None:  # pragma: no cover - aggregate without GROUP BY always returns a row
        return {"schedules": 0, "active_schedules": 0, "runs": 0}
    return {key: int(row[key]) for key in ("schedules", "active_schedules", "runs")}


@mutation
def retire_report_definition(db: Database, actor: str, code: str) -> Row:
    """Retire a definition; refused while a schedule still runs it."""
    current = get_report_definition(db, code)
    if current["status"] == "retired":
        raise StateError(f"report definition {code} is already retired")
    counts = _reference_counts(db, int(current["id"]))
    if counts["active_schedules"]:
        raise ConflictError(
            f"report definition {code} has {counts['active_schedules']} active"
            " schedule(s); pause them before retiring"
        )
    db.execute(
        "UPDATE report_definitions SET status = 'retired', updated_at = ? WHERE id = ?",
        (utc_now(), int(current["id"])),
    )
    db.audit(actor, "reportdef.retire", "report_definition", int(current["id"]), {"code": code})
    return get_report_definition(db, code)


@mutation
def delete_report_definition(db: Database, actor: str, code: str) -> Row:
    """Hard-delete a definition nothing references any more.

    Any schedule (even paused) or recorded run blocks deletion: the
    run history names the definition, and deleting it would orphan
    the explanation of files already produced. Retire instead.
    """
    current = get_report_definition(db, code)
    counts = _reference_counts(db, int(current["id"]))
    if counts["schedules"] or counts["runs"]:
        raise ConflictError(
            f"report definition {code} is referenced by {counts['schedules']} schedule(s)"
            f" and {counts['runs']} run(s); retire it instead of deleting"
        )
    db.execute("DELETE FROM report_definitions WHERE id = ?", (int(current["id"]),))
    db.audit(actor, "reportdef.delete", "report_definition", int(current["id"]), {"code": code})
    return {"code": code, "deleted": True}
