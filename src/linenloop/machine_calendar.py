"""Machine calendars: weekly shifts and blackout windows.

The scheduler reads these to know when a machine can actually run;
keeping them apart from schedule runs means calendar edits never touch
planning logic.
"""

from __future__ import annotations

from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.machines import get_machine
from linenloop.validation import optional_text, parse_moment, parse_weekdays, require_time


@mutation
def set_machine_shift(
    db: Database,
    actor: str,
    machine_code: str,
    weekdays: str,
    start_time: str,
    end_time: str,
) -> list[Row]:
    """Set (or replace) a machine's shift for each named weekday."""
    days = parse_weekdays(weekdays)
    start = require_time(start_time, "shift start")
    end = require_time(end_time, "shift end")
    if end <= start:
        raise ValidationError("shift end must be after shift start (no overnight shifts)")
    machine = get_machine(db, machine_code)
    for day in days:
        db.execute(
            "INSERT INTO machine_shifts (machine_id, weekday, start_time, end_time)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT(machine_id, weekday) DO UPDATE SET"
            " start_time = excluded.start_time, end_time = excluded.end_time",
            (machine["id"], day, start, end),
        )
    db.audit(
        actor,
        "machine.shift",
        "machine",
        int(machine["id"]),
        {"weekdays": list(days), "start": start, "end": end},
    )
    return list_machine_shifts(db, machine_code)


def list_machine_shifts(db: Database, machine_code: str) -> list[Row]:
    machine = get_machine(db, machine_code)
    names = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    rows = db.query(
        "SELECT weekday, start_time, end_time FROM machine_shifts"
        " WHERE machine_id = ? ORDER BY weekday",
        (machine["id"],),
    )
    for row in rows:
        row["machine_code"] = machine_code
        row["weekday_name"] = names[int(row["weekday"])]
    return rows


@mutation
def add_machine_blackout(
    db: Database,
    actor: str,
    machine_code: str,
    starts_at: str,
    ends_at: str,
    reason: str = "",
) -> Row:
    starts = parse_moment(starts_at, "blackout start")
    ends = parse_moment(ends_at, "blackout end")
    if ends <= starts:
        raise ValidationError("blackout must end after it starts")
    machine = get_machine(db, machine_code)
    cursor = db.execute(
        "INSERT INTO machine_blackouts (machine_id, starts_at, ends_at, reason, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (
            machine["id"],
            starts.isoformat(timespec="minutes"),
            ends.isoformat(timespec="minutes"),
            optional_text(reason, "reason", 200),
            utc_now(),
        ),
    )
    blackout_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "machine.blackout",
        "machine",
        int(machine["id"]),
        {"starts_at": starts_at, "ends_at": ends_at, "reason": reason},
    )
    row = db.query_one("SELECT * FROM machine_blackouts WHERE id = ?", (blackout_id,))
    if row is None:  # pragma: no cover - just inserted
        raise StateError("blackout vanished after insert")
    row["machine_code"] = machine_code
    return row


def list_machine_blackouts(db: Database, machine_code: str) -> list[Row]:
    machine = get_machine(db, machine_code)
    rows = db.query(
        "SELECT * FROM machine_blackouts WHERE machine_id = ? ORDER BY starts_at",
        (machine["id"],),
    )
    for row in rows:
        row["machine_code"] = machine_code
    return rows
