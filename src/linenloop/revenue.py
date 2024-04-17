"""Revenue recognition schedules: deferred revenue, spread exactly.

Money invoiced up front for service over time is not yet revenue.
A schedule spreads its total over calendar months by the days of
service in each month, using cumulative rounding so the lines sum
to the total to the cent -- a schedule that recognises 99.99 of a
100.00 contract has lost a cent nobody can find. Lines are
generated at creation and frozen with the schedule; amending means
cancelling a draft and stating a new one, not editing history.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.billing import get_invoice
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.finance2_common import cumulative_shares, month_bounds, require_cents
from linenloop.records import ensure_new_code, fetch_by_code, list_select

SCHEDULE_STATUSES = ("draft", "active", "completed", "cancelled")
METHODS = ("straight_line_days", "straight_line_months")
_SELECT = (
    "SELECT rs.*, cu.code AS customer_code, inv.code AS invoice_code"
    " FROM revenue_schedules rs"
    " LEFT JOIN customers cu ON cu.id = rs.customer_id"
    " LEFT JOIN invoices inv ON inv.id = rs.invoice_id"
)


def schedule_periods(
    starts: date, ends: date, total_cents: int, method: str
) -> list[tuple[date, date, int, int]]:
    """(period start, period end, days, amount) lines summing exactly.

    ``straight_line_days`` weights each month by its service days;
    ``straight_line_months`` weights every touched month equally.
    Both are cumulative-rounded, so the choice changes the shape,
    never the total.
    """
    method = v.require_choice(method, METHODS, "recognition method")
    periods: list[tuple[date, date, int]] = []
    cursor = starts
    while cursor <= ends:
        _first, month_end = month_bounds(cursor)
        period_end = min(month_end, ends)
        periods.append((cursor, period_end, (period_end - cursor).days + 1))
        cursor = period_end + timedelta(days=1)
    if len(periods) > 120:
        raise ValidationError("a revenue schedule spans at most 120 months")
    weights = (
        [days for _s, _e, days in periods]
        if method == "straight_line_days"
        else [1 for _ in periods]
    )
    amounts = cumulative_shares(total_cents, weights)
    return [
        (start, end, days, amount)
        for (start, end, days), amount in zip(periods, amounts, strict=True)
    ]


@mutation
def create_schedule(
    db: Database,
    actor: str,
    code: str,
    description: str,
    total_cents: int,
    starts_on: str,
    ends_on: str,
    method: str,
    customer_code: str | None = None,
    invoice_code: str | None = None,
) -> Row:
    """Create a draft schedule and its monthly lines.

    A linked invoice caps the schedule: schedules against one invoice
    may not defer more than the invoice total, because deferred
    revenue larger than what was billed is revenue invented twice.
    """
    code = v.require_code(code)
    total = require_cents(total_cents, "schedule total", minimum=1)
    starts, ends = v.parse_period(starts_on, ends_on)
    method = v.require_choice(method, METHODS, "recognition method")
    customer_id = int(get_customer(db, customer_code)["id"]) if customer_code else None
    invoice_id: int | None = None
    if invoice_code:
        invoice = get_invoice(db, invoice_code)
        if invoice["status"] == "void":
            raise StateError(f"invoice {invoice_code} is void")
        invoice_id = int(invoice["id"])
        if customer_id is not None and int(invoice["customer_id"]) != customer_id:
            raise ConflictError(
                f"invoice {invoice_code} belongs to {invoice['customer_code']}, not {customer_code}"
            )
        customer_id = int(invoice["customer_id"])
        existing = db.query_one(
            "SELECT COALESCE(SUM(total_cents), 0) AS total FROM revenue_schedules"
            " WHERE invoice_id = ? AND status <> 'cancelled'",
            (invoice_id,),
        )
        already = int(existing["total"]) if existing else 0
        if already + total > int(invoice["total_cents"]):
            raise ConflictError(
                f"schedules against {invoice_code} would defer {already + total} cents,"
                f" over the invoice total {invoice['total_cents']}"
            )
    lines = schedule_periods(starts, ends, total, method)
    ensure_new_code(db, "revenue_schedules", code, "revenue schedule")
    cursor = db.execute(
        "INSERT INTO revenue_schedules (code, customer_id, invoice_id, description,"
        " total_cents, starts_on, ends_on, method, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer_id,
            invoice_id,
            v.require_text(description, "description"),
            total,
            starts.isoformat(),
            ends.isoformat(),
            method,
            actor,
            utc_now(),
        ),
    )
    schedule_id = int(cursor.lastrowid or 0)
    for start, end, days, amount in lines:
        db.execute(
            "INSERT INTO revenue_schedule_lines (schedule_id, period_start, period_end,"
            " days, amount_cents) VALUES (?, ?, ?, ?, ?)",
            (schedule_id, start.isoformat(), end.isoformat(), days, amount),
        )
    db.audit(
        actor,
        "revenue_schedule.create",
        "revenue_schedule",
        schedule_id,
        {"code": code, "total_cents": total, "lines": len(lines)},
    )
    return get_schedule(db, code)


def get_schedule(db: Database, code: str) -> Row:
    schedule = fetch_by_code(db, _SELECT + " WHERE rs.code = ?", code, "revenue schedule")
    schedule["lines"] = db.query(
        "SELECT * FROM revenue_schedule_lines WHERE schedule_id = ? ORDER BY period_start",
        (schedule["id"],),
    )
    recognized = db.query_one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
        " FROM revenue_recognition_entries WHERE schedule_id = ? AND status = 'posted'",
        (schedule["id"],),
    )
    schedule["recognized_cents"] = int(recognized["total"]) if recognized else 0
    schedule["deferred_cents"] = int(schedule["total_cents"]) - schedule["recognized_cents"]
    schedule["lines_total_cents"] = sum(int(line["amount_cents"]) for line in schedule["lines"])
    return schedule


def list_schedules(
    db: Database,
    status: str | None = None,
    customer_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    checked = v.check_listing(limit, status, SCHEDULE_STATUSES)
    rows = list_select(
        db,
        _SELECT,
        "rs.code",
        limit,
        ("rs.status", checked),
        ("cu.code", customer_code),
    )
    return [get_schedule(db, str(row["code"])) for row in rows]


@mutation
def activate_schedule(db: Database, actor: str, code: str) -> Row:
    schedule = get_schedule(db, code)
    if schedule["status"] != "draft":
        raise StateError(f"revenue schedule {code} is {schedule['status']}, not draft")
    if int(schedule["lines_total_cents"]) != int(schedule["total_cents"]):
        raise StateError(f"revenue schedule {code} lines do not sum to its total")
    db.execute("UPDATE revenue_schedules SET status = 'active' WHERE id = ?", (schedule["id"],))
    db.audit(actor, "revenue_schedule.activate", "revenue_schedule", int(schedule["id"]), {})
    return get_schedule(db, code)


@mutation
def cancel_schedule(db: Database, actor: str, code: str, reason: str) -> Row:
    schedule = get_schedule(db, code)
    if schedule["status"] not in ("draft", "active"):
        raise StateError(f"revenue schedule {code} is {schedule['status']}")
    if int(schedule["recognized_cents"]) > 0:
        raise ConflictError(
            f"revenue schedule {code} has recognised {schedule['recognized_cents']}"
            " cents; reverse those entries before cancelling"
        )
    v.require_text(reason, "reason")
    db.execute(
        "UPDATE revenue_schedules SET status = 'cancelled' WHERE id = ?",
        (schedule["id"],),
    )
    db.execute(
        "UPDATE revenue_schedule_lines SET status = 'cancelled' WHERE schedule_id = ?",
        (schedule["id"],),
    )
    db.audit(
        actor,
        "revenue_schedule.cancel",
        "revenue_schedule",
        int(schedule["id"]),
        {"code": code, "reason": reason},
    )
    return get_schedule(db, code)
