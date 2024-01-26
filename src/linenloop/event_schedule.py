"""Event setup/teardown scheduling and the venue calendar.

Confirming an event creates its four appointments; this module
works them -- completing, rescheduling, adding the extra hands a
large room needs -- and reads the calendar back: what is set up
where today, which venues are double-held in draft, and how much
crew a day demands. Task state is deliberately small
(pending/done/cancelled): a task is an appointment, not a project.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.event_orders import get_event
from linenloop.hospitality_common import derived_code, require_count, require_moment
from linenloop.records import fetch_by_code, list_select

TASK_KINDS = ("delivery", "setup", "teardown", "collection", "other")
TASK_STATUSES = ("pending", "done", "cancelled")

_SELECT = (
    "SELECT t.*, o.code AS event_code, o.venue, o.event_date,"
    " c.code AS customer_code, s.code AS site_code"
    " FROM event_tasks t JOIN event_orders o ON o.id = t.order_id"
    " JOIN customers c ON c.id = o.customer_id"
    " JOIN customer_sites s ON s.id = o.site_id"
)


def get_task(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE t.code = ?", code, "event task")


def list_tasks(
    db: Database,
    event_code: str | None = None,
    status: str | None = None,
    on_date: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, TASK_STATUSES)
    rows = list_select(
        db, _SELECT, "t.scheduled_at, t.code", limit, ("o.code", event_code), ("t.status", status)
    )
    if on_date is not None:
        day = v.parse_date(on_date, "date").isoformat()
        rows = [row for row in rows if str(row["scheduled_at"])[:10] == day]
    return rows


@mutation
def add_task(
    db: Database,
    actor: str,
    event_code: str,
    kind: str,
    scheduled_at: str,
    crew_size: int,
    notes: str = "",
) -> Row:
    order = get_event(db, event_code)
    if order["status"] in ("completed", "cancelled"):
        raise StateError(f"event {event_code} is {order['status']}; no new tasks")
    kind = v.require_choice(kind, TASK_KINDS, "kind")
    scheduled = require_moment(scheduled_at, "scheduled at")
    require_count(crew_size, "crew size", 1, 100)
    code = derived_code(db, "event_tasks", "TSK")
    cursor = db.execute(
        "INSERT INTO event_tasks (code, order_id, kind, scheduled_at, crew_size,"
        " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (code, order["id"], kind, scheduled, crew_size, v.optional_text(notes, "notes"), utc_now()),
    )
    db.audit(
        actor,
        "event_task.create",
        "event_task",
        int(cursor.lastrowid or 0),
        {"code": code, "event": event_code, "kind": kind},
    )
    return get_task(db, code)


@mutation
def complete_task(db: Database, actor: str, code: str, completed_at: str | None = None) -> Row:
    task = get_task(db, code)
    if task["status"] != "pending":
        raise StateError(f"task {code} is {task['status']}")
    stamp = require_moment(completed_at, "completed at") if completed_at else utc_now()[:16]
    db.execute(
        "UPDATE event_tasks SET status = 'done', completed_at = ?, completed_by = ? WHERE id = ?",
        (stamp, actor, task["id"]),
    )
    db.audit(
        actor,
        "event_task.complete",
        "event_task",
        int(task["id"]),
        {"code": code, "event": task["event_code"], "kind": task["kind"]},
    )
    return get_task(db, code)


@mutation
def reschedule_task(db: Database, actor: str, code: str, scheduled_at: str, reason: str) -> Row:
    task = get_task(db, code)
    if task["status"] != "pending":
        raise StateError(f"task {code} is {task['status']}; only pending reschedules")
    scheduled = require_moment(scheduled_at, "scheduled at")
    reason = v.require_text(reason, "reason")
    if scheduled == str(task["scheduled_at"]):
        raise ValidationError("reschedule changes nothing; the task already sits there")
    db.execute(
        "UPDATE event_tasks SET scheduled_at = ?, notes = ? WHERE id = ?",
        (scheduled, reason, task["id"]),
    )
    db.audit(
        actor,
        "event_task.reschedule",
        "event_task",
        int(task["id"]),
        {"code": code, "from": task["scheduled_at"], "to": scheduled, "reason": reason},
    )
    return get_task(db, code)


@mutation
def cancel_task(db: Database, actor: str, code: str, reason: str) -> Row:
    task = get_task(db, code)
    if task["status"] != "pending":
        raise StateError(f"task {code} is {task['status']}")
    reason = v.require_text(reason, "reason")
    db.execute(
        "UPDATE event_tasks SET status = 'cancelled', notes = ? WHERE id = ?", (reason, task["id"])
    )
    db.audit(
        actor, "event_task.cancel", "event_task", int(task["id"]), {"code": code, "reason": reason}
    )
    return get_task(db, code)


def event_calendar(
    db: Database, period_start: str, period_end: str, site_code: str | None = None
) -> list[Row]:
    """Open and completed events in a window, venue order."""
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT o.code, o.name, o.kind, o.venue, o.event_date, o.setup_at,"
        " o.starts_at, o.ends_at, o.teardown_at, o.guests, o.status,"
        " c.code AS customer_code, s.code AS site_code"
        " FROM event_orders o JOIN customers c ON c.id = o.customer_id"
        " JOIN customer_sites s ON s.id = o.site_id"
        " WHERE o.event_date BETWEEN ? AND ? AND o.status != 'cancelled'"
        " AND (? IS NULL OR s.code = ?) ORDER BY o.event_date, o.venue, o.starts_at",
        (start.isoformat(), end.isoformat(), site_code, site_code),
    )


def crew_demand(db: Database, on_date: str) -> dict[str, Any]:
    """Crew heads demanded by pending tasks on one day, by kind."""
    day = v.parse_date(on_date, "date")
    rows = db.query(
        "SELECT kind, COUNT(*) AS tasks, SUM(crew_size) AS crew FROM event_tasks"
        " WHERE status = 'pending' AND substr(scheduled_at, 1, 10) = ?"
        " GROUP BY kind ORDER BY kind",
        (day.isoformat(),),
    )
    return {
        "date": day.isoformat(),
        "by_kind": rows,
        "total_tasks": sum(int(row["tasks"]) for row in rows),
        "total_crew": sum(int(row["crew"]) for row in rows),
    }


def overdue_tasks(db: Database, as_of: str) -> list[Row]:
    """Pending tasks scheduled before a moment -- the slipped work."""
    moment = require_moment(as_of, "as of")
    return db.query(
        _SELECT + " WHERE t.status = 'pending' AND t.scheduled_at < ?"
        " ORDER BY t.scheduled_at, t.code",
        (moment,),
    )
