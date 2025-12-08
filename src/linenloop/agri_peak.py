"""Harvest peak demand plans: scarce capacity, apportioned exactly.

A plan states the shape of a season -- base daily pieces, peak
daily pieces (uplift derived in basis points, never typed in),
and the total capacity the laundry can actually give the holding
across the period. Week lines carry the forecast. Approval is
second-person against the planner and fixes the economics: the
lesser of capacity and total forecast is apportioned across weeks
pro-rata to forecast with largest remainder, so allocated pieces
sum to the capacity exactly and every week's shortfall is its
forecast less its allocation. A plan that cannot cover the
harvest says so in pieces, week by week, before the harvest.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.agri_common import (
    allocate_exact,
    insert_child_row,
    ratio_bps,
    require_count,
    require_second_person,
    stamp,
)
from linenloop.agri_holdings import get_holding
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    check_transition,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
    require_active_row,
)

PLAN_STATUSES = ("draft", "approved", "active", "completed", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("active", "cancelled"),
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT x.*, h.code AS holding_code FROM agri_peak_plans x"
    " JOIN agri_holdings h ON h.id = x.holding_id"
)


@mutation
def add_plan(
    db: Database,
    actor: str,
    code: str,
    holding_code: str,
    name: str,
    season: str,
    period_start: str,
    period_end: str,
    base_daily_pieces: int,
    peak_daily_pieces: int,
    capacity_pieces: int,
) -> Row:
    code = v.require_code(code, "peak plan code")
    start, end = v.parse_period(period_start, period_end)
    base = require_count(base_daily_pieces, "base daily pieces", 1)
    peak = require_count(peak_daily_pieces, "peak daily pieces", 1)
    if peak < base:
        raise ValidationError(
            f"peak daily pieces {peak} is below base daily pieces {base};"
            " a peak plan whose peak is its trough plans nothing"
        )
    holding = get_holding(db, holding_code)
    require_active_row(holding, "holding", holding_code)
    create_coded(
        db,
        actor,
        "agri_peak_plans",
        "agri_peak_plan",
        "peak plan",
        {
            "code": code,
            "holding_id": int(holding["id"]),
            "name": v.require_text(name, "peak plan name"),
            "season": v.require_text(season, "season"),
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "base_daily_pieces": base,
            "peak_daily_pieces": peak,
            "uplift_bps": ratio_bps(peak - base, base),
            "capacity_pieces": require_count(capacity_pieces, "capacity pieces", 1),
            "planned_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_plan(db, code)


def _plan_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "peak plan")


def plan_lines(db: Database, plan_id: int, limit: int = 10000) -> list[Row]:
    return list_child_rows(db, "agri_peak_lines", "plan_id", plan_id, limit)


def get_plan(db: Database, code: str) -> Row:
    plan = _plan_row(db, code)
    plan["lines"] = plan_lines(db, int(plan["id"]))
    return plan


def list_plans(
    db: Database,
    holding_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PLAN_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.period_start, x.code",
        limit,
        ("h.code", holding_code or None),
        ("x.status", cleaned),
    )


@mutation
def add_line(
    db: Database, actor: str, plan_code: str, week_start: str, forecast_pieces: int
) -> Row:
    week = v.parse_date(week_start, "week start")
    forecast = require_count(forecast_pieces, "forecast pieces", 1)
    plan = _plan_row(db, plan_code)
    if plan["status"] != "draft":
        raise StateError(f"peak plan {plan_code} is {plan['status']}; week lines need a draft plan")
    if not str(plan["period_start"]) <= week.isoformat() <= str(plan["period_end"]):
        raise ValidationError(
            f"week {week} sits outside plan {plan_code} period"
            f" {plan['period_start']}..{plan['period_end']}"
        )
    duplicate = db.query_one(
        "SELECT id FROM agri_peak_lines WHERE plan_id = ? AND week_start = ?",
        (plan["id"], week.isoformat()),
    )
    if duplicate:
        raise ConflictError(f"peak plan {plan_code} already forecasts week {week}")
    insert_child_row(
        db,
        "agri_peak_lines",
        {"plan_id": int(plan["id"]), "week_start": week.isoformat(), "forecast_pieces": forecast},
    )
    db.execute(
        "UPDATE agri_peak_plans SET forecast_pieces = forecast_pieces + ? WHERE id = ?",
        (forecast, plan["id"]),
    )
    audit_row(
        db,
        actor,
        "agri_peak_plan.line_add",
        "agri_peak_plan",
        int(plan["id"]),
        {"code": plan_code, "week_start": week.isoformat(), "forecast_pieces": forecast},
    )
    return get_plan(db, plan_code)


@mutation
def approve_plan(db: Database, actor: str, code: str, on: str) -> Row:
    """Apportion capacity across weeks exactly; second-person."""
    day = v.parse_date(on, "approved on").isoformat()
    plan = _plan_row(db, code)
    check_transition(str(plan["status"]), "approved", _TRANSITIONS, "peak plan", code)
    require_second_person(actor, str(plan["planned_by"]), f"peak plan {code} approval")
    lines = plan_lines(db, int(plan["id"]))
    if not lines:
        raise StateError(f"peak plan {code} has no week lines; there is nothing to approve")
    forecast = sum(int(line["forecast_pieces"]) for line in lines)
    allocated_total = min(int(plan["capacity_pieces"]), forecast)
    weights = [(str(line["week_start"]), int(line["forecast_pieces"])) for line in lines]
    allocations = allocate_exact(allocated_total, weights)
    for line in lines:
        allocated = allocations[str(line["week_start"])]
        db.execute(
            "UPDATE agri_peak_lines SET allocated_pieces = ?, shortfall_pieces = ? WHERE id = ?",
            (allocated, int(line["forecast_pieces"]) - allocated, line["id"]),
        )
    db.execute(
        "UPDATE agri_peak_plans SET forecast_pieces = ?, allocated_pieces = ?,"
        " shortfall_pieces = ? WHERE id = ?",
        (forecast, allocated_total, forecast - allocated_total, plan["id"]),
    )
    move_status(
        db,
        actor,
        "agri_peak_plans",
        "agri_peak_plan",
        "peak plan",
        plan,
        "approved",
        _TRANSITIONS,
        {
            "code": code,
            "forecast_pieces": forecast,
            "allocated_pieces": allocated_total,
            "shortfall_pieces": forecast - allocated_total,
        },
        extra={"approved_by": actor, "approved_on": day},
    )
    return get_plan(db, code)


@mutation
def set_plan_status(db: Database, actor: str, code: str, status: str) -> Row:
    plan = _plan_row(db, code)
    if status == "approved":
        raise StateError(f"peak plan {code} is approved through plan-approve, not plan-status")
    move_status(
        db, actor, "agri_peak_plans", "agri_peak_plan", "peak plan", plan, status, _TRANSITIONS
    )
    return get_plan(db, code)
