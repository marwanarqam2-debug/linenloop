"""Carrier assignments: quoted work through completion, invoicing and settlement."""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.carriers import get_carrier
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.deliveries import get_delivery
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    ensure_new_code,
    fetch_by_code,
    list_coded,
)
from linenloop.routes import get_route

ASSIGNMENT_STATUSES = ("assigned", "completed", "invoiced", "paid", "cancelled")


@mutation
def assign_carrier(
    db: Database,
    actor: str,
    code: str,
    carrier_code: str,
    assigned_on: str,
    quoted_cents: int,
    route_code: str | None = None,
    delivery_code: str | None = None,
) -> Row:
    code = v.require_code(code, "carrier assignment code")
    assigned = v.parse_date(assigned_on, "assigned date")
    v.require_int(quoted_cents, "quoted amount", 0, 100_000_000)
    if (route_code is None) == (delivery_code is None):
        raise ValidationError("an assignment names exactly one route or one delivery")
    ensure_new_code(db, "carrier_assignments", code, "carrier assignment")
    carrier = get_carrier(db, carrier_code)
    if carrier["status"] != "active":
        raise StateError(f"carrier {carrier_code} is {carrier['status']}")
    route_id = int(get_route(db, route_code)["id"]) if route_code else None
    delivery_id = int(get_delivery(db, delivery_code)["id"]) if delivery_code else None
    clash = db.query_one(
        "SELECT code FROM carrier_assignments WHERE status = 'assigned'"
        " AND ((? IS NOT NULL AND route_id = ?) OR (? IS NOT NULL AND delivery_id = ?))",
        (route_id, route_id, delivery_id, delivery_id),
    )
    if clash is not None:
        raise ConflictError(f"this work is already assigned to a carrier as {clash['code']}")
    cursor = db.execute(
        "INSERT INTO carrier_assignments (code, carrier_id, route_id, delivery_id,"
        " assigned_on, quoted_cents, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (code, carrier["id"], route_id, delivery_id, assigned.isoformat(), quoted_cents, utc_now()),
    )
    assignment_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "carrier.assign",
        "carrier_assignment",
        assignment_id,
        {"code": code, "carrier": carrier_code, "quoted_cents": quoted_cents},
    )
    return get_assignment(db, code)


def get_assignment(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT a.*, c.code AS carrier_code, r.code AS route_code,"
        " d.code AS delivery_code FROM carrier_assignments a"
        " JOIN carriers c ON c.id = a.carrier_id"
        " LEFT JOIN routes r ON r.id = a.route_id"
        " LEFT JOIN deliveries d ON d.id = a.delivery_id WHERE a.code = ?",
        code,
        "carrier assignment",
        "carrier assignment code",
    )


def list_assignments(
    db: Database, carrier_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = v.require_choice(status, ASSIGNMENT_STATUSES, "status")
    rows = list_coded(db, "carrier_assignments", limit, ("status", status))
    result = [get_assignment(db, str(row["code"])) for row in rows]
    if carrier_code is not None:
        get_carrier(db, carrier_code)
        result = [row for row in result if row["carrier_code"] == carrier_code]
    result.sort(key=lambda row: (str(row["assigned_on"]), str(row["code"])))
    return result[:limit]


def _move_assignment(
    db: Database, actor: str, code: str, from_status: str, to_status: str, updates: dict[str, Any]
) -> Row:
    assignment = get_assignment(db, code)
    if assignment["status"] != from_status:
        raise StateError(
            f"assignment {code} is {assignment['status']}; it must be {from_status}"
            f" to become {to_status}"
        )
    assignments = ", ".join(f"{column} = ?" for column in updates)
    # Column names are literals from this module's own callers, never
    # input; values stay bound parameters.
    db.execute(
        f"UPDATE carrier_assignments SET status = ?, {assignments} WHERE id = ?",  # noqa: S608
        (to_status, *updates.values(), assignment["id"]),
    )
    db.audit(
        actor, f"carrier.{to_status}", "carrier_assignment", int(assignment["id"]), {"code": code}
    )
    return get_assignment(db, code)


@mutation
def complete_assignment(
    db: Database, actor: str, code: str, actual_cents: int, completed_on: str | None = None
) -> Row:
    v.require_int(actual_cents, "actual amount", 0, 100_000_000)
    assignment = get_assignment(db, code)
    completed = (
        v.parse_date(completed_on, "completed date")
        if completed_on
        else v.parse_date(str(assignment["assigned_on"]))
    )
    if completed.isoformat() < str(assignment["assigned_on"]):
        raise ValidationError("completed date must not be before the assigned date")
    return _move_assignment(
        db,
        actor,
        code,
        "assigned",
        "completed",
        {"actual_cents": actual_cents, "completed_on": completed.isoformat()},
    )


@mutation
def invoice_assignment(db: Database, actor: str, code: str, invoice_reference: str) -> Row:
    return _move_assignment(
        db,
        actor,
        code,
        "completed",
        "invoiced",
        {"invoice_reference": v.require_text(invoice_reference, "invoice reference", 100)},
    )


@mutation
def pay_assignment(db: Database, actor: str, code: str, paid_on: str) -> Row:
    assignment = get_assignment(db, code)
    paid = v.parse_date(paid_on, "paid date")
    if assignment["completed_on"] and paid.isoformat() < str(assignment["completed_on"]):
        raise ValidationError("paid date must not be before the completed date")
    return _move_assignment(db, actor, code, "invoiced", "paid", {"paid_on": paid.isoformat()})


@mutation
def cancel_assignment(db: Database, actor: str, code: str) -> Row:
    return _move_assignment(db, actor, code, "assigned", "cancelled", {"actual_cents": None})


def settlement_report(
    db: Database, period_start: str, period_end: str, carrier_code: str | None = None
) -> dict[str, Any]:
    """Quoted versus actual and unpaid balances by carrier.

    Assignments are counted in the period they were assigned.
    Variance is judged only on work with an actual amount; unpaid is
    completed or invoiced work not yet paid, at its actual amount.
    """
    start, end = v.parse_period(period_start, period_end)
    if carrier_code is not None:
        get_carrier(db, carrier_code)
    rows = db.query(
        "SELECT c.code AS carrier_code, COUNT(a.id) AS assignments,"
        " COALESCE(SUM(a.quoted_cents), 0) AS quoted_cents,"
        " COALESCE(SUM(a.actual_cents), 0) AS actual_cents,"
        " COALESCE(SUM(CASE WHEN a.actual_cents IS NOT NULL"
        "   THEN a.quoted_cents END), 0) AS quoted_for_actual_cents,"
        " COALESCE(SUM(CASE WHEN a.status IN ('completed', 'invoiced')"
        "   THEN a.actual_cents END), 0) AS unpaid_cents,"
        " COALESCE(SUM(CASE WHEN a.status = 'paid' THEN a.actual_cents END), 0)"
        "   AS paid_cents,"
        " COALESCE(SUM(CASE WHEN a.status = 'assigned' THEN a.quoted_cents END), 0)"
        "   AS open_quoted_cents"
        " FROM carriers c JOIN carrier_assignments a ON a.carrier_id = c.id"
        " WHERE a.assigned_on BETWEEN ? AND ? AND a.status <> 'cancelled'"
        " AND (? IS NULL OR c.code = ?) GROUP BY c.id ORDER BY c.code",
        (start.isoformat(), end.isoformat(), carrier_code, carrier_code),
    )
    result: list[dict[str, Any]] = []
    for row in rows:
        quoted_actual = int(row["quoted_for_actual_cents"])
        variance = int(row["actual_cents"]) - quoted_actual
        result.append(
            {
                **row,
                "variance_cents": variance,
                "variance_bps": variance * 10000 // quoted_actual if quoted_actual else 0,
            }
        )
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "carriers": result,
        "quoted_cents": sum(int(row["quoted_cents"]) for row in result),
        "actual_cents": sum(int(row["actual_cents"]) for row in result),
        "unpaid_cents": sum(int(row["unpaid_cents"]) for row in result),
        "paid_cents": sum(int(row["paid_cents"]) for row in result),
    }
