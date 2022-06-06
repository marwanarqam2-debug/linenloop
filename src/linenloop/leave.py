"""Staff leave: requests, decisions and the annual-leave balance.

Leave is roster-relevant state, not an HR nicety: an approved absence is
a hard conflict for rostering, and a pending request is a warning. Annual
leave draws on the member's allowance in the calendar year it starts;
sick and unpaid leave are recorded but do not consume the allowance.
Weekends inside a range do not consume allowance either -- the balance
counts weekdays, which is how the allowance was granted.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.records import check_transition
from linenloop.staff import get_staff

LEAVE_KINDS = ("annual", "sick", "unpaid", "parental", "training")
LEAVE_STATUSES = ("requested", "approved", "rejected", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "requested": ("approved", "rejected", "cancelled"),
    "approved": ("cancelled",),
    "rejected": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT l.*, s.code AS staff_code, s.name AS staff_name FROM staff_leave l"
    " JOIN staff s ON s.id = l.staff_id"
)


def weekday_count(start: date, end: date) -> int:
    """Weekdays in the inclusive range; the allowance unit."""
    if end < start:
        raise ValidationError("leave end must not be before its start")
    days = (end - start).days + 1
    whole_weeks, remainder = divmod(days, 7)
    count = whole_weeks * 5
    first = start + timedelta(days=whole_weeks * 7)
    for offset in range(remainder):
        if (first + timedelta(days=offset)).weekday() < 5:
            count += 1
    return count


@mutation
def request_leave(
    db: Database,
    actor: str,
    staff_code: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    reason: str = "",
) -> Row:
    member = get_staff(db, staff_code)
    if member["status"] == "left":
        raise StateError(f"{staff_code} has left; leave cannot be requested for them")
    kind = v.require_choice(kind, LEAVE_KINDS, "leave kind")
    start = v.parse_date(starts_on, "leave start")
    end = v.parse_date(ends_on, "leave end")
    weekday_count(start, end)  # validates ordering with a named message
    clash = db.query_one(
        "SELECT id, kind, starts_on, ends_on FROM staff_leave WHERE staff_id = ?"
        " AND status IN ('requested', 'approved')"
        " AND starts_on <= ? AND ends_on >= ? ORDER BY starts_on LIMIT 1",
        (member["id"], end.isoformat(), start.isoformat()),
    )
    if clash:
        raise ConflictError(
            f"{staff_code} already has {clash['kind']} leave"
            f" {clash['starts_on']} to {clash['ends_on']} overlapping this request"
        )
    cursor = db.execute(
        "INSERT INTO staff_leave (staff_id, kind, starts_on, ends_on, reason, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            member["id"],
            kind,
            start.isoformat(),
            end.isoformat(),
            v.optional_text(reason, "reason"),
            utc_now(),
        ),
    )
    leave_id = int(cursor.lastrowid or 0)
    db.audit(actor, "leave.request", "staff_leave", leave_id, {"staff": staff_code, "kind": kind})
    return get_leave(db, leave_id)


def get_leave(db: Database, leave_id: int) -> Row:
    row = db.query_one(f"{_SELECT} WHERE l.id = ?", (leave_id,))
    if row is None:
        raise NotFoundError(f"no such leave record: {leave_id}")
    return {**row, "weekdays": _row_weekdays(row)}


def _row_weekdays(row: Row) -> int:
    return weekday_count(
        date.fromisoformat(str(row["starts_on"])), date.fromisoformat(str(row["ends_on"]))
    )


def list_leave(
    db: Database,
    staff_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = v.require_choice(status, LEAVE_STATUSES, "status")
    rows = db.query(
        f"{_SELECT} WHERE (? IS NULL OR s.code = ?) AND (? IS NULL OR l.status = ?)"
        " ORDER BY l.starts_on, s.code LIMIT ?",
        (staff_code, staff_code, status, status, limit),
    )
    return [{**row, "weekdays": _row_weekdays(row)} for row in rows]


@mutation
def decide_leave(db: Database, actor: str, leave_id: int, status: str) -> Row:
    """Approve, reject or cancel; approval re-checks the allowance."""
    status = v.require_choice(status, LEAVE_STATUSES, "status")
    if status == "requested":
        raise ValidationError("a decision cannot move leave back to requested")
    record = get_leave(db, leave_id)
    check_transition(str(record["status"]), status, _TRANSITIONS, "leave", str(leave_id))
    if status == "approved" and record["kind"] == "annual":
        balance = leave_balance(db, str(record["staff_code"]), int(str(record["starts_on"])[:4]))
        if int(record["weekdays"]) > int(balance["remaining_days"]):
            raise ConflictError(
                f"approving {record['weekdays']} day(s) exceeds the remaining"
                f" allowance of {balance['remaining_days']} day(s) for {record['staff_code']}"
            )
    db.execute(
        "UPDATE staff_leave SET status = ?, decided_by = ? WHERE id = ?",
        (status, actor, leave_id),
    )
    db.audit(actor, "leave.decide", "staff_leave", leave_id, {"to": status})
    return get_leave(db, leave_id)


def leave_balance(db: Database, staff_code: str, year: int) -> Row:
    """Allowance, approved annual weekdays taken, and what remains."""
    member = get_staff(db, staff_code)
    v.require_int(year, "year", 2000, 2100)
    rows = db.query(
        "SELECT starts_on, ends_on FROM staff_leave WHERE staff_id = ?"
        " AND kind = 'annual' AND status = 'approved'"
        " AND substr(starts_on, 1, 4) = ?",
        (member["id"], str(year)),
    )
    taken = sum(
        weekday_count(
            date.fromisoformat(str(r["starts_on"])), date.fromisoformat(str(r["ends_on"]))
        )
        for r in rows
    )
    allowance = int(member["annual_leave_days"])
    return {
        "staff_code": staff_code,
        "year": year,
        "allowance_days": allowance,
        "taken_days": taken,
        "remaining_days": allowance - taken,
    }


def leave_on(db: Database, staff_id: int, day: date) -> Row | None:
    """Approved leave covering ``day`` for a member, if any (roster gate)."""
    return db.query_one(
        "SELECT * FROM staff_leave WHERE staff_id = ? AND status = 'approved'"
        " AND starts_on <= ? AND ends_on >= ? ORDER BY starts_on LIMIT 1",
        (staff_id, day.isoformat(), day.isoformat()),
    )


def absence_calendar(db: Database, starts_on: str, ends_on: str) -> list[Row]:
    """Approved absences overlapping a window, for roster planning."""
    start = v.parse_date(starts_on, "window start")
    end = v.parse_date(ends_on, "window end")
    if end < start:
        raise ValidationError("window end must not be before its start")
    rows = db.query(
        f"{_SELECT} WHERE l.status = 'approved' AND l.starts_on <= ? AND l.ends_on >= ?"
        " ORDER BY l.starts_on, s.code",
        (end.isoformat(), start.isoformat()),
    )
    return [{**row, "weekdays": _row_weekdays(row)} for row in rows]
