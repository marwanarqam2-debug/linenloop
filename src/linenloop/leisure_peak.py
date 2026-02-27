"""Peak demand plans: stock for the busiest week, proved exactly.

A plan starts from a venue's baseline daily towels, applies a
peak multiplier and a safety buffer in basis points, and
derives the required stock by exact ceiling arithmetic -- the
plan either covers the peak or states its shortfall, never a
rounded shrug. Named peak days detail the visitors behind the
multiplier, each day's towels the exact ceiling of visitors
times rate. Approval is a second person's act and is refused
while planned stock falls short of required: an approved plan
that cannot cover its own peak is worse than no plan.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.leisure_common import (
    ceil_div,
    insert_child_row,
    ratio_bps,
    require_bps,
    require_count,
    require_second_person,
    stamp,
)
from linenloop.leisure_venues import require_active_venue
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
)

PLAN_STATUSES = ("draft", "approved", "superseded")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "superseded"),
    "approved": ("superseded",),
    "superseded": (),
}

_SELECT = (
    "SELECT x.*, vn.code AS venue_code FROM leisure_peak_plans x"
    " JOIN leisure_venues vn ON vn.id = x.venue_id"
)


def required_stock(baseline: int, multiplier_bps: int, buffer_bps: int) -> int:
    """Baseline x peak multiplier x buffer, ceiling at each step."""
    peak = ceil_div(baseline * multiplier_bps, 10000)
    return ceil_div(peak * (10000 + buffer_bps), 10000)


@mutation
def add_peak_plan(
    db: Database,
    actor: str,
    code: str,
    venue_code: str,
    name: str,
    period_start: str,
    period_end: str,
    baseline_daily_towels: int,
    planned_stock: int,
    peak_multiplier_bps: int = 10000,
    buffer_bps: int = 0,
) -> Row:
    code = v.require_code(code, "peak plan code")
    start, end = v.parse_period(period_start, period_end)
    baseline = require_count(baseline_daily_towels, "baseline daily towels", 1)
    planned = require_count(planned_stock, "planned stock")
    multiplier = require_bps(peak_multiplier_bps, "peak multiplier bps", 100000)
    if multiplier < 10000:
        raise ValidationError(
            f"peak multiplier {multiplier} bps is below baseline;"
            " a peak plan plans for at least an ordinary day"
        )
    buffer = require_bps(buffer_bps, "buffer bps")
    venue = require_active_venue(db, venue_code)
    required = required_stock(baseline, multiplier, buffer)
    create_coded(
        db,
        actor,
        "leisure_peak_plans",
        "leisure_peak_plan",
        "peak plan",
        {
            "code": code,
            "venue_id": int(venue["id"]),
            "name": v.require_text(name, "plan name"),
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "baseline_daily_towels": baseline,
            "peak_multiplier_bps": multiplier,
            "buffer_bps": buffer,
            "required_stock": required,
            "planned_stock": planned,
            "shortfall": max(0, required - planned),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_peak_plan(db, code)


def get_peak_plan(db: Database, code: str) -> Row:
    row = fetch_coded_row(db, _SELECT, code, "peak plan")
    row["days"] = list_child_rows(db, "leisure_peak_days", "plan_id", int(row["id"]), 10000)
    row["peak_day_towels"] = max((int(day["expected_towels"]) for day in row["days"]), default=0)
    row["coverage_bps"] = ratio_bps(int(row["planned_stock"]), int(row["required_stock"]))
    row["ready"] = int(row["shortfall"]) == 0
    return row


def list_peak_plans(
    db: Database,
    venue_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PLAN_STATUSES)
    rows = list_select(
        db,
        _SELECT,
        "x.period_start, x.code",
        limit,
        ("vn.code", venue_code or None),
        ("x.status", cleaned),
    )
    for row in rows:
        row["coverage_bps"] = ratio_bps(int(row["planned_stock"]), int(row["required_stock"]))
        row["ready"] = int(row["shortfall"]) == 0
    return rows


@mutation
def add_peak_day(
    db: Database,
    actor: str,
    plan_code: str,
    plan_on: str,
    expected_visitors: int,
    towels_per_visitor_bps: int,
) -> Row:
    plan = get_peak_plan(db, plan_code)
    if plan["status"] != "draft":
        raise StateError(f"peak plan {plan_code} is {plan['status']}; its days are frozen")
    day = v.parse_date(plan_on, "peak day")
    if not str(plan["period_start"]) <= day.isoformat() <= str(plan["period_end"]):
        raise ValidationError(
            f"peak day {day} sits outside plan {plan_code}"
            f" period {plan['period_start']}..{plan['period_end']}"
        )
    visitors = require_count(expected_visitors, "expected visitors")
    rate = require_bps(towels_per_visitor_bps, "towels per visitor bps")
    if any(str(row["plan_on"]) == day.isoformat() for row in plan["days"]):
        raise ConflictError(f"peak plan {plan_code} already details {day}")
    insert_child_row(
        db,
        "leisure_peak_days",
        {
            "plan_id": int(plan["id"]),
            "plan_on": day.isoformat(),
            "expected_visitors": visitors,
            "towels_per_visitor_bps": rate,
            "expected_towels": ceil_div(visitors * rate, 10000),
        },
    )
    audit_row(
        db,
        actor,
        "leisure_peak_plan.day_add",
        "leisure_peak_plan",
        int(plan["id"]),
        {"code": plan_code, "plan_on": day.isoformat()},
    )
    return get_peak_plan(db, plan_code)


@mutation
def approve_peak_plan(db: Database, actor: str, code: str, on: str) -> Row:
    """Approve a covered plan; the drafter never approves their own."""
    plan = get_peak_plan(db, code)
    if plan["status"] != "draft":
        raise StateError(f"peak plan {code} is {plan['status']}; only a draft approves")
    require_second_person(actor, str(plan["created_by"]), f"peak plan {code} approval")
    if int(plan["shortfall"]) > 0:
        raise ConflictError(
            f"peak plan {code} is {plan['shortfall']} towels short of its"
            f" required {plan['required_stock']}; stock it before approving"
        )
    if int(plan["peak_day_towels"]) > int(plan["planned_stock"]):
        raise ConflictError(
            f"peak plan {code} details a day needing {plan['peak_day_towels']}"
            f" towels against planned stock {plan['planned_stock']}"
        )
    day = v.parse_date(on, "approval date")
    move_status(
        db,
        actor,
        "leisure_peak_plans",
        "leisure_peak_plan",
        "peak plan",
        plan,
        "approved",
        _TRANSITIONS,
        extra={"approved_by": actor, "approved_on": day.isoformat()},
    )
    return get_peak_plan(db, code)
