"""Validation records: IQ/OQ/PQ protocols and their steps.

A protocol is drafted, approved by a second person (never its
author), executed step by step, and completed only when every step
passes. A failed step does not quietly disappear: the protocol can
be marked failed, and completing over a failure is refused, so the
deviation/CAPA route is the only way forward. Steps are added while
draft or approved, executed only while executing, each with an
expected and an actual result on record.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.pharma_common import (
    audit_row,
    create_row,
    fetch_coded,
    insert_audited_child,
    list_rows,
    move_row_status,
    require_count,
    require_second_person,
    resolve_plant,
    stamp,
)
from linenloop.pharma_programmes import get_programme

PROTOCOL_KINDS = ("iq", "oq", "pq")
PROTOCOL_STATUSES = ("draft", "approved", "executing", "completed", "failed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "failed"),
    "approved": ("executing", "failed"),
    "executing": ("completed", "failed"),
    "completed": (),
    "failed": (),
}
_SELECT = (
    "SELECT x.*, p.code AS plant_code, pr.code AS programme_code"
    " FROM pharma_validation_protocols x"
    " JOIN plants p ON p.id = x.plant_id"
    " LEFT JOIN pharma_programmes pr ON pr.id = x.programme_id"
)


@mutation
def add_protocol(
    db: Database,
    actor: str,
    code: str,
    name: str,
    protocol_kind: str,
    plant_code: str,
    equipment_code: str,
    programme_code: str = "",
) -> Row:
    code = v.require_code(code, "protocol code")
    kind = v.require_choice(protocol_kind, PROTOCOL_KINDS, "protocol kind")
    plant = resolve_plant(db, plant_code)
    programme_id = int(get_programme(db, programme_code)["id"]) if programme_code else None
    create_row(
        db,
        actor,
        "pharma_validation_protocols",
        "pharma_protocol",
        "protocol",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "protocol_kind": kind,
            "plant_id": int(plant["id"]),
            "programme_id": programme_id,
            "equipment_code": v.require_code(equipment_code, "equipment code"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_protocol(db, code)


def get_protocol(db: Database, code: str) -> Row:
    row = fetch_coded(db, _SELECT, code, "protocol")
    steps = db.query(
        "SELECT * FROM pharma_validation_steps WHERE protocol_id = ? ORDER BY sequence",
        (row["id"],),
    )
    row["steps"] = steps
    row["step_count"] = len(steps)
    row["passed_steps"] = sum(1 for s in steps if s["result"] == "pass")
    row["failed_steps"] = sum(1 for s in steps if s["result"] == "fail")
    return row


def list_protocols(
    db: Database,
    status: str | None = None,
    protocol_kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PROTOCOL_STATUSES)
    kind = (
        v.require_choice(protocol_kind, PROTOCOL_KINDS, "protocol kind") if protocol_kind else None
    )
    return list_rows(
        db,
        _SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("x.protocol_kind", kind),
    )


@mutation
def add_step(
    db: Database,
    actor: str,
    protocol_code: str,
    sequence: int,
    description: str,
    expected: str,
) -> Row:
    protocol = get_protocol(db, protocol_code)
    if str(protocol["status"]) not in ("draft", "approved"):
        raise ConflictError(
            f"protocol {protocol_code} is {protocol['status']};"
            " steps are added before execution begins"
        )
    sequence = require_count(sequence, "sequence", 1, 10_000)
    existing = db.query_one(
        "SELECT id FROM pharma_validation_steps WHERE protocol_id = ? AND sequence = ?",
        (protocol["id"], sequence),
    )
    if existing:
        raise ConflictError(f"protocol {protocol_code} already has a step {sequence}")
    insert_audited_child(
        db,
        actor,
        "pharma_validation_steps",
        "pharma_protocol",
        "pharma_protocol.step_add",
        int(protocol["id"]),
        {
            "protocol_id": int(protocol["id"]),
            "sequence": sequence,
            "description": v.require_text(description, "description", 500),
            "expected": v.require_text(expected, "expected result", 500),
        },
        {"code": protocol_code, "sequence": sequence},
    )
    return get_protocol(db, protocol_code)


@mutation
def execute_step(
    db: Database,
    actor: str,
    protocol_code: str,
    sequence: int,
    result: str,
    actual: str,
    executed_on: str,
) -> Row:
    protocol = get_protocol(db, protocol_code)
    if str(protocol["status"]) != "executing":
        raise ConflictError(
            f"protocol {protocol_code} is {protocol['status']};"
            " steps execute only while the protocol is executing"
        )
    outcome = v.require_choice(result, ("pass", "fail"), "step result")
    day = v.parse_date(executed_on, "executed on")
    step = db.query_one(
        "SELECT * FROM pharma_validation_steps WHERE protocol_id = ? AND sequence = ?",
        (protocol["id"], sequence),
    )
    if step is None:
        raise ConflictError(f"protocol {protocol_code} has no step {sequence}")
    if str(step["result"]) != "pending":
        raise ConflictError(
            f"step {sequence} of {protocol_code} already executed"
            f" with result {step['result']}; re-execution is a new protocol"
        )
    db.execute(
        "UPDATE pharma_validation_steps SET result = ?, actual = ?,"
        " executed_by = ?, executed_on = ? WHERE id = ?",
        (outcome, v.require_text(actual, "actual result", 500), actor, day.isoformat(), step["id"]),
    )
    audit_row(
        db,
        actor,
        "pharma_protocol.step_execute",
        "pharma_protocol",
        int(protocol["id"]),
        {"code": protocol_code, "sequence": sequence, "result": outcome},
    )
    return get_protocol(db, protocol_code)


@mutation
def set_protocol_status(db: Database, actor: str, code: str, status: str, on_date: str = "") -> Row:
    """Approve (second person), start, complete (all steps pass), fail."""
    protocol = get_protocol(db, code)
    target = status.strip().lower()
    extra: dict[str, object] = {}
    if target == "approved":
        require_second_person(actor, str(protocol["created_by"]), "protocol approval")
        if not protocol["steps"]:
            raise ConflictError(f"protocol {code} has no steps; an empty protocol approves nothing")
        day = v.parse_date(on_date, "approved on") if on_date else None
        extra = {"approved_by": actor, "approved_on": day.isoformat() if day else ""}
    if target == "completed":
        if not protocol["steps"]:
            raise ConflictError(f"protocol {code} has no steps to complete")
        pending = (
            int(protocol["step_count"])
            - int(protocol["passed_steps"])
            - int(protocol["failed_steps"])
        )
        if pending:
            raise ConflictError(f"protocol {code} has {pending} unexecuted step(s)")
        if int(protocol["failed_steps"]):
            raise ConflictError(
                f"protocol {code} has {protocol['failed_steps']} failed step(s);"
                " mark it failed and raise a deviation instead of completing"
            )
        day = v.parse_date(on_date, "completed on") if on_date else None
        extra = {"completed_on": day.isoformat() if day else ""}
    move_row_status(
        db,
        actor,
        "pharma_validation_protocols",
        "pharma_protocol",
        "protocol",
        protocol,
        status,
        _TRANSITIONS,
        extra=extra,
    )
    return get_protocol(db, code)
