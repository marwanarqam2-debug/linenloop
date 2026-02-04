"""Nonconformance records and their trending.

An NCR is one observed failure: where it surfaced (incoming,
process, customer, audit), which supplier or process it belongs
to, its defect category and severity, how much product it
touched and what it cost in cents. It moves open ->
containment -> corrective -> closed, and closing needs a root
cause recorded by a second person -- the raiser does not get to
declare their own problem solved.

Trending is the point of collecting them. The Pareto report
ranks categories in a period by count, with shares apportioned
by largest remainder so they sum to exactly 10000 basis points,
plus affected quantity and cost per category: the vital few
categories are where corrective action pays. The monthly trend
shows counts, quantity, cost and closures per month, and flags
recurrence -- a category and supplier combination appearing
three or more times in the window is a systemic failure, not
bad luck.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status
from linenloop.spc_common import (
    allocate_exact,
    process_code,
    require_cents,
    require_count,
    require_second_person,
    stamp,
    supplier_code,
)

NCR_SOURCES = ("incoming", "process", "customer", "audit")
NCR_SEVERITIES = ("critical", "major", "minor")
NCR_STATUSES = ("open", "containment", "corrective", "closed", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("containment", "corrective", "cancelled"),
    "containment": ("corrective", "cancelled"),
    "corrective": ("closed", "cancelled"),
    "closed": (),
    "cancelled": (),
}
RECURRENCE_THRESHOLD = 3

_SELECT = "SELECT x.* FROM spc_ncrs x"


@mutation
def add_ncr(
    db: Database,
    actor: str,
    code: str,
    source: str,
    category: str,
    opened_on: str,
    owner: str,
    supplier: str = "",
    process: str = "",
    severity: str = "major",
    qty_affected: int = 1,
    cost_cents: int = 0,
    due_on: str = "",
) -> Row:
    code = v.require_code(code, "NCR code")
    opened = v.parse_date(opened_on, "opened on")
    due = v.parse_date(due_on, "due on") if due_on else None
    if due is not None and due < opened:
        raise ValidationError("NCR due date precedes its opening date")
    if not supplier and not process:
        raise ValidationError("an NCR belongs to a supplier, a process, or both")
    create_coded(
        db,
        actor,
        "spc_ncrs",
        "spc_ncr",
        "nonconformance record",
        {
            "code": code,
            "source": v.require_choice(source, NCR_SOURCES, "NCR source"),
            "supplier_code": supplier_code(supplier) if supplier else "",
            "process_code": process_code(process) if process else "",
            "category": v.require_code(category, "defect category"),
            "severity": v.require_choice(severity, NCR_SEVERITIES, "severity"),
            "qty_affected": require_count(qty_affected, "quantity affected", 1),
            "cost_cents": require_cents(cost_cents, "NCR cost cents"),
            "opened_on": opened.isoformat(),
            "owner": v.require_text(owner, "owner", 80),
            "due_on": due.isoformat() if due else "",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_ncr(db, code)


def get_ncr(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "nonconformance record")


def list_ncrs(
    db: Database,
    status: str | None = None,
    supplier: str | None = None,
    category: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, NCR_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.opened_on, x.code",
        limit,
        ("x.status", cleaned),
        ("x.supplier_code", supplier or None),
        ("x.category", category or None),
    )


@mutation
def move_ncr(
    db: Database,
    actor: str,
    code: str,
    status: str,
    on: str,
    root_cause: str = "",
) -> Row:
    """Move an NCR; closing needs root cause and a second person."""
    day = v.parse_date(on, "moved on").isoformat()
    record = get_ncr(db, code)
    target = v.require_choice(status, NCR_STATUSES, "status")
    extra: dict[str, object] = {}
    if target == "closed":
        cause = root_cause.strip() or str(record["root_cause"])
        if not cause:
            raise ValidationError(f"closing NCR {code} needs a root cause")
        require_second_person(actor, str(record["created_by"]), f"NCR {code} closure")
        if day < str(record["opened_on"]):
            raise ValidationError("NCR cannot close before it opened")
        extra = {"root_cause": cause, "closed_by": actor, "closed_on": day}
    elif root_cause.strip():
        extra = {"root_cause": root_cause.strip()}
    move_status(
        db,
        actor,
        "spc_ncrs",
        "spc_ncr",
        "nonconformance record",
        record,
        target,
        _TRANSITIONS,
        extra=extra or None,
    )
    return get_ncr(db, code)


def ncr_pareto(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Categories ranked by count, shares summing to 10000 bps."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT category, COUNT(*) AS n, SUM(qty_affected) AS qty,"
        " SUM(cost_cents) AS cost FROM spc_ncrs"
        " WHERE opened_on >= ? AND opened_on <= ? AND status <> 'cancelled'"
        " GROUP BY category ORDER BY n DESC, category",
        (start.isoformat(), end.isoformat()),
    )
    if not rows:
        return []
    shares = allocate_exact(10000, [(str(row["category"]), int(row["n"])) for row in rows])
    result: list[Row] = []
    cumulative = 0
    for row in rows:
        share = shares[str(row["category"])]
        cumulative += share
        result.append(
            {
                "category": str(row["category"]),
                "ncrs": int(row["n"]),
                "qty_affected": int(row["qty"]),
                "cost_cents": int(row["cost"]),
                "share_bps": share,
                "cumulative_bps": cumulative,
            }
        )
    return result


def ncr_trend(db: Database, period_start: str, period_end: str) -> Row:
    """Monthly counts and cost, plus recurring category/supplier pairs."""
    start, end = v.parse_period(period_start, period_end)
    months = db.query(
        "SELECT substr(opened_on, 1, 7) AS month, COUNT(*) AS n,"
        " SUM(qty_affected) AS qty, SUM(cost_cents) AS cost,"
        " SUM(CASE WHEN status = 'closed' THEN 1 ELSE 0 END) AS closed"
        " FROM spc_ncrs WHERE opened_on >= ? AND opened_on <= ?"
        " AND status <> 'cancelled' GROUP BY month ORDER BY month",
        (start.isoformat(), end.isoformat()),
    )
    recurring = db.query(
        "SELECT category, supplier_code, COUNT(*) AS n FROM spc_ncrs"
        " WHERE opened_on >= ? AND opened_on <= ? AND status <> 'cancelled'"
        " AND supplier_code <> '' GROUP BY category, supplier_code"
        " HAVING COUNT(*) >= ? ORDER BY n DESC, category, supplier_code",
        (start.isoformat(), end.isoformat(), RECURRENCE_THRESHOLD),
    )
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "months": [
            {
                "month": str(row["month"]),
                "ncrs": int(row["n"]),
                "qty_affected": int(row["qty"]),
                "cost_cents": int(row["cost"]),
                "closed": int(row["closed"]),
            }
            for row in months
        ],
        "recurring": [
            {
                "category": str(row["category"]),
                "supplier_code": str(row["supplier_code"]),
                "ncrs": int(row["n"]),
            }
            for row in recurring
        ],
        "total_ncrs": sum(int(row["n"]) for row in months),
        "total_cost_cents": sum(int(row["cost"]) for row in months),
    }
