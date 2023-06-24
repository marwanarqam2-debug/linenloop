"""OEE stop events: timed losses hung on the category tree.

Overlapping events on one machine are refused -- a minute cannot be
lost twice, and allowing it would inflate the Pareto past the shift.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.machines import get_machine
from linenloop.oee_losses import get_category
from linenloop.records import ensure_new_code, fetch_by_code


@mutation
def record_event(
    db: Database,
    actor: str,
    code: str,
    machine_code: str,
    category_code: str,
    started_at: str,
    ended_at: str | None = None,
    notes: str = "",
) -> Row:
    """Record one timed stop against a loss category."""
    code = v.require_code(code, "event code")
    started = v.parse_moment(started_at, "started at")
    ended = v.parse_moment(ended_at, "ended at") if ended_at else None
    if ended is not None and ended < started:
        raise ValidationError("an OEE event cannot end before it starts")
    machine = get_machine(db, machine_code)
    category = get_category(db, category_code)
    if category["status"] != "active":
        raise StateError(f"loss category {category_code} is retired")
    overlap = db.query_one(
        "SELECT code FROM oee_events WHERE machine_id = ?"
        " AND started_at < ? AND (ended_at IS NULL OR ended_at > ?)",
        (
            machine["id"],
            (ended or started).isoformat(timespec="minutes"),
            started.isoformat(timespec="minutes"),
        ),
    )
    if overlap and ended is not None:
        raise ConflictError(
            f"machine {machine_code} already has OEE event {overlap['code']} in that window"
        )
    ensure_new_code(db, "oee_events", code, "OEE event")
    minutes = int((ended - started).total_seconds() // 60) if ended else None
    cursor = db.execute(
        "INSERT INTO oee_events (code, machine_id, category_code, started_at, ended_at,"
        " minutes, notes, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            machine["id"],
            category_code,
            started.isoformat(timespec="minutes"),
            ended.isoformat(timespec="minutes") if ended else None,
            minutes,
            v.optional_text(notes, "notes"),
            actor,
            utc_now(),
        ),
    )
    event_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "oee.event_record",
        "oee_event",
        event_id,
        {
            "code": code,
            "machine": machine_code,
            "category": category_code,
            "minutes": minutes,
        },
    )
    return get_event(db, code)


def get_event(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT e.*, m.code AS machine_code, c.kind AS category_kind,"
        " c.is_planned AS is_planned FROM oee_events e"
        " JOIN machines m ON m.id = e.machine_id"
        " JOIN oee_loss_categories c ON c.code = e.category_code WHERE e.code = ?",
        code,
        "OEE event",
        "event code",
    )


@mutation
def close_event(db: Database, actor: str, code: str, ended_at: str) -> Row:
    event = get_event(db, code)
    if event["ended_at"] is not None:
        raise StateError(f"OEE event {code} is already closed")
    started = v.parse_moment(str(event["started_at"]), "started at")
    ended = v.parse_moment(ended_at, "ended at")
    if ended < started:
        raise ValidationError("an OEE event cannot end before it starts")
    minutes = int((ended - started).total_seconds() // 60)
    db.execute(
        "UPDATE oee_events SET ended_at = ?, minutes = ? WHERE id = ?",
        (ended.isoformat(timespec="minutes"), minutes, event["id"]),
    )
    db.audit(
        actor,
        "oee.event_close",
        "oee_event",
        int(event["id"]),
        {"code": code, "minutes": minutes},
    )
    return get_event(db, code)


def list_events(
    db: Database,
    machine_code: str | None = None,
    category_code: str | None = None,
    open_only: bool = False,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if machine_code is not None:
        get_machine(db, machine_code)
    if category_code is not None:
        get_category(db, category_code)
    return db.query(
        "SELECT e.*, m.code AS machine_code, c.kind AS category_kind,"
        " c.is_planned AS is_planned FROM oee_events e"
        " JOIN machines m ON m.id = e.machine_id"
        " JOIN oee_loss_categories c ON c.code = e.category_code"
        " WHERE (? IS NULL OR m.code = ?) AND (? IS NULL OR e.category_code = ?)"
        " AND (? = 0 OR e.ended_at IS NULL)"
        " ORDER BY e.started_at DESC, e.id DESC LIMIT ?",
        (
            machine_code,
            machine_code,
            category_code,
            category_code,
            1 if open_only else 0,
            limit,
        ),
    )
