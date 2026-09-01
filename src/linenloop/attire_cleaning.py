"""The cleaning turnaround queue between hires.

Every returned garment goes through cleaning before it can be
promised again; that is what the booking buffer is buying time
for. A cleaning job is queued on return (one per piece for an
ensemble), due by the end of the buffer window, and worked through
``queued`` -> ``in_progress`` -> ``done`` (or ``failed``, which
sends the piece to repair instead of back to the rail). Cost is
recorded at completion in exact cents, because turnaround cost per
hire is how the counter learns whether a category earns its rail
space. The queue report is the morning list: everything unfinished,
overdue first, with days overdue stated rather than implied.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.attire_common import CLEANING_KINDS, require_cents
from linenloop.attire_garments import get_garment
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    stamp,
)

CLEANING_STATUSES = ("queued", "in_progress", "done", "failed")
_CLEANING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "queued": ("in_progress", "done", "failed"),
    "in_progress": ("done", "failed"),
    "done": (),
    "failed": ("queued",),
}
_SELECT = (
    "SELECT x.*, g.code AS garment_code, b.code AS booking_code"
    " FROM attire_cleaning x JOIN attire_garments g ON g.id = x.garment_id"
    " LEFT JOIN attire_bookings b ON b.id = x.booking_id"
)


def queue_cleaning(
    db: Database,
    actor: str,
    garment: Row,
    booking_id: int | None,
    booking_code: str,
    queued_on: date,
) -> Row:
    """Queue one returned piece; called inside the return mutation.

    The job code derives from the booking and garment codes, so a
    piece can never be queued twice for the same return -- the
    uniqueness refusal would surface a double return immediately.
    Due date is the end of the garment's cleaning buffer, at least
    the next day: same-day turnaround is a promise, not a plan.
    """
    kind = "costume" if garment["category"] == "costume" else "standard"
    due = queued_on + timedelta(days=max(1, int(garment["cleaning_buffer_days"])))
    code = f"CLN-{booking_code}-{garment['code']}"
    create_coded(
        db,
        actor,
        "attire_cleaning",
        "attire_cleaning",
        "cleaning job",
        {
            "code": code,
            "garment_id": garment["id"],
            "booking_id": booking_id,
            "kind": kind,
            "queued_on": queued_on.isoformat(),
            "due_on": due.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_cleaning(db, code)


@mutation
def add_cleaning(
    db: Database,
    actor: str,
    code: str,
    garment_code: str,
    kind: str,
    queued_on: str,
    due_on: str,
) -> Row:
    """Queue a manual deep clean for a piece on the rail."""
    garment = get_garment(db, garment_code)
    if garment["status"] not in ("available", "cleaning"):
        raise StateError(f"garment {garment_code} is {garment['status']}; it cannot be cleaned")
    queued = v.parse_date(queued_on, "queued on")
    due = v.parse_date(due_on, "due on")
    if due < queued:
        raise StateError("cleaning due on must not be before queued on")
    code = v.require_code(code, "cleaning code")
    create_coded(
        db,
        actor,
        "attire_cleaning",
        "attire_cleaning",
        "cleaning job",
        {
            "code": code,
            "garment_id": garment["id"],
            "kind": v.require_choice(kind, CLEANING_KINDS, "cleaning kind"),
            "queued_on": queued.isoformat(),
            "due_on": due.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    db.execute("UPDATE attire_garments SET status = 'cleaning' WHERE id = ?", (garment["id"],))
    return get_cleaning(db, code)


def get_cleaning(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "cleaning job")


def list_cleaning(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, CLEANING_STATUSES)
    return list_select(db, _SELECT, "x.due_on, x.code", limit, ("x.status", cleaned))


def cleaning_queue(db: Database, as_of: str) -> list[Row]:
    """Unfinished jobs, overdue first, with days overdue stated."""
    day = v.parse_date(as_of, "as of date")
    rows = db.query(
        f"{_SELECT} WHERE x.status IN ('queued', 'in_progress') ORDER BY x.due_on, x.code"
    )
    for row in rows:
        row["days_overdue"] = max(0, (day - date.fromisoformat(str(row["due_on"]))).days)
        row["overdue"] = row["days_overdue"] > 0
    return rows


@mutation
def move_cleaning(
    db: Database,
    actor: str,
    code: str,
    status: str,
    *,
    on: str = "",
    cost_cents: int = 0,
) -> Row:
    """Start, finish or fail a job; finishing returns the piece.

    Completion needs an explicit date and the exact cost. A failed
    clean sends the garment to repair -- it does not quietly go
    back on the rail smelling of the last wedding. Requeueing a
    failed job is allowed once the piece is back from repair, and
    clears the completion stamps so the record stays honest.
    """
    job = get_cleaning(db, code)
    target = v.require_choice(status, CLEANING_STATUSES, "status")
    extra: dict[str, object] = {}
    if target in ("done", "failed"):
        if not on:
            raise StateError(f"cleaning {target} needs an explicit date")
        completed = v.parse_date(on, "completed on")
        if completed < date.fromisoformat(str(job["queued_on"])):
            raise StateError("cleaning cannot complete before it was queued")
        extra["completed_on"] = completed.isoformat()
        extra["cost_cents"] = require_cents(cost_cents, "cleaning cost")
    elif cost_cents:
        raise StateError("cleaning cost is recorded at completion, not before")
    if target == "queued":
        extra["completed_on"] = ""
        extra["cost_cents"] = 0
    move_status(
        db,
        actor,
        "attire_cleaning",
        "attire_cleaning",
        "cleaning job",
        job,
        target,
        _CLEANING_TRANSITIONS,
        extra=extra,
    )
    if target == "done":
        db.execute(
            "UPDATE attire_garments SET status = 'available' WHERE id = ? AND status = 'cleaning'",
            (job["garment_id"],),
        )
    elif target == "failed":
        db.execute(
            "UPDATE attire_garments SET status = 'repair' WHERE id = ? AND status = 'cleaning'",
            (job["garment_id"],),
        )
    elif target == "queued":
        db.execute(
            "UPDATE attire_garments SET status = 'cleaning'"
            " WHERE id = ? AND status IN ('repair', 'available')",
            (job["garment_id"],),
        )
    return get_cleaning(db, code)
