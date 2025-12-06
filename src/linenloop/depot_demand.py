"""Peak agency demand plans and the period charge run.

A peak plan prices the seasonal surge: base and peak headcount
state the uplift in basis points, weekly lines derive sets and
charge from the agency kit the plan draws on (same depot, active).
Confirming is second-person; :func:`peak_check` compares the peak
week with physical kit stock. The charge run splits one period
total across depots by weight, apportioning cents and share basis
points by largest remainder so lines sum exactly; finalising is
second-person.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.depot_agency import kit_row
from linenloop.depot_common import (
    allocate_exact,
    insert_child_row,
    ratio_bps,
    require_cents,
    require_count,
    require_second_person,
    stamp,
)
from linenloop.depot_sites import depot_row, require_active_depot
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    move_status,
    require_active_row,
)

PEAK_STATUSES = ("draft", "confirmed", "completed", "cancelled")
# Confirmation goes through confirm_plan (second-person); the generic
# status move only cancels or completes.
_PEAK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("cancelled",),
    "confirmed": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
CHARGE_STATUSES = ("draft", "finalised")

_PLAN_SELECT = (
    "SELECT x.*, d.code AS depot_code, k.code AS kit_code,"
    " k.agency_code AS agency_code, k.stock_count AS kit_stock_count,"
    " k.kit_charge_cents AS kit_charge_cents FROM depot_peak_plans x"
    " JOIN depot_sites d ON d.id = x.depot_id"
    " JOIN depot_agency_kits k ON k.id = x.kit_id"
)
_RUN_SELECT = "SELECT x.* FROM depot_charge_runs x"


@mutation
def add_plan(
    db: Database,
    actor: str,
    code: str,
    depot_code: str,
    kit_code: str,
    name: str,
    period_start: str,
    period_end: str,
    base_headcount: int,
    peak_headcount: int,
    sets_per_person: int = 1,
) -> Row:
    start, end = v.parse_period(period_start, period_end)
    base = require_count(base_headcount, "base headcount", 1)
    peak = require_count(peak_headcount, "peak headcount", 1)
    if peak < base:
        raise ValidationError(
            f"peak headcount {peak} is below base headcount {base}; that is a trough"
        )
    depot = require_active_depot(db, depot_code)
    kit = kit_row(db, kit_code)
    require_active_row(kit, "agency kit", kit_code)
    if int(kit["depot_id"]) != int(depot["id"]):
        raise ValidationError(
            f"agency kit {kit_code} belongs to depot {kit['depot_code']},"
            f" not {depot_code}; a peak plan draws on its own depot's kits"
        )
    create_coded(
        db,
        actor,
        "depot_peak_plans",
        "depot_peak_plan",
        "peak plan",
        {
            "code": v.require_code(code, "peak plan code"),
            "depot_id": int(depot["id"]),
            "kit_id": int(kit["id"]),
            "name": v.require_text(name, "plan name"),
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "base_headcount": base,
            "peak_headcount": peak,
            "uplift_bps": ratio_bps(peak - base, base),
            "sets_per_person": require_count(sets_per_person, "sets per person", 1, 14),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_plan(db, code)


def plan_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _PLAN_SELECT, code, "peak plan")


def get_plan(db: Database, code: str) -> Row:
    plan = plan_row(db, code)
    plan["lines"] = list_child_rows(db, "depot_peak_lines", "plan_id", int(plan["id"]), 500)
    return plan


@mutation
def add_plan_line(
    db: Database, actor: str, plan_code: str, week_start: str, agency_workers: int
) -> Row:
    week = v.parse_date(week_start, "week start").isoformat()
    workers = require_count(agency_workers, "agency workers", 1)
    plan = plan_row(db, plan_code)
    if plan["status"] != "draft":
        raise StateError(f"peak plan {plan_code} is {plan['status']}; lines need a draft plan")
    if not str(plan["period_start"]) <= week <= str(plan["period_end"]):
        raise ValidationError(
            f"peak week {week} sits outside plan {plan_code} period"
            f" {plan['period_start']}..{plan['period_end']}"
        )
    if workers > int(plan["peak_headcount"]):
        raise ValidationError(
            f"peak week of {workers} agency workers exceeds the plan's"
            f" {plan['peak_headcount']} peak headcount"
        )
    if db.query_one(
        "SELECT id FROM depot_peak_lines WHERE plan_id = ? AND week_start = ?",
        (plan["id"], week),
    ):
        raise ConflictError(f"peak plan {plan_code} already carries week {week}")
    sets = workers * int(plan["sets_per_person"])
    charge = workers * int(plan["kit_charge_cents"])
    insert_child_row(
        db,
        "depot_peak_lines",
        {
            "plan_id": int(plan["id"]),
            "week_start": week,
            "agency_workers": workers,
            "sets_needed": sets,
            "charge_cents": charge,
        },
    )
    db.execute(
        "UPDATE depot_peak_plans SET worker_weeks = worker_weeks + ?,"
        " peak_workers = MAX(peak_workers, ?), total_sets = total_sets + ?,"
        " total_charge_cents = total_charge_cents + ? WHERE id = ?",
        (workers, workers, sets, charge, plan["id"]),
    )
    audit_row(
        db,
        actor,
        "depot_peak_plan.line_add",
        "depot_peak_plan",
        int(plan["id"]),
        {"code": plan_code, "week_start": week, "agency_workers": workers},
    )
    return get_plan(db, plan_code)


@mutation
def confirm_plan(db: Database, actor: str, code: str, on: str) -> Row:
    day = v.parse_date(on, "confirmed on").isoformat()
    plan = plan_row(db, code)
    if plan["status"] != "draft":
        raise StateError(f"peak plan {code} is {plan['status']}; only a draft confirms")
    if int(plan["worker_weeks"]) == 0:
        raise StateError(f"peak plan {code} has no weekly lines; there is no demand to confirm")
    require_second_person(actor, str(plan["created_by"]), f"confirming peak plan {code}")
    db.execute(
        "UPDATE depot_peak_plans SET status = 'confirmed', confirmed_by = ?,"
        " confirmed_on = ? WHERE id = ?",
        (actor, day, plan["id"]),
    )
    audit_row(
        db,
        actor,
        "depot_peak_plan.confirm",
        "depot_peak_plan",
        int(plan["id"]),
        {"code": code, "on": day, "worker_weeks": int(plan["worker_weeks"])},
    )
    return get_plan(db, code)


@mutation
def set_plan_status(db: Database, actor: str, code: str, status: str) -> Row:
    plan = plan_row(db, code)
    move_status(
        db,
        actor,
        "depot_peak_plans",
        "depot_peak_plan",
        "peak plan",
        plan,
        status,
        _PEAK_TRANSITIONS,
    )
    return get_plan(db, code)


def peak_check(db: Database, code: str) -> Row:
    """Peak-week demand against physical kit stock, in kits."""
    plan = plan_row(db, code)
    peak_workers = int(plan["peak_workers"])
    stock = int(plan["kit_stock_count"])
    shortfall = max(0, peak_workers - stock)
    return {
        "plan_code": code,
        "depot_code": str(plan["depot_code"]),
        "kit_code": str(plan["kit_code"]),
        "status": str(plan["status"]),
        "peak_workers": peak_workers,
        "kit_stock_count": stock,
        "shortfall_kits": shortfall,
        "total_sets": int(plan["total_sets"]),
        "total_charge_cents": int(plan["total_charge_cents"]),
        "ready": shortfall == 0 and int(plan["worker_weeks"]) > 0,
    }


@mutation
def add_charge_run(
    db: Database,
    actor: str,
    code: str,
    name: str,
    period_start: str,
    period_end: str,
    total_cents: int,
) -> Row:
    start, end = v.parse_period(period_start, period_end)
    create_coded(
        db,
        actor,
        "depot_charge_runs",
        "depot_charge_run",
        "depot charge run",
        {
            "code": v.require_code(code, "charge run code"),
            "name": v.require_text(name, "charge run name"),
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "total_cents": require_cents(total_cents, "total cents", 1),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_charge_run(db, code)


def charge_run_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _RUN_SELECT, code, "depot charge run")


def get_charge_run(db: Database, code: str) -> Row:
    run = charge_run_row(db, code)
    run["lines"] = list_child_rows(db, "depot_charge_lines", "run_id", int(run["id"]), 500)
    return run


@mutation
def add_charge_line(db: Database, actor: str, run_code: str, depot_code: str, weight: int) -> Row:
    weight_clean = require_count(weight, "charge weight", 1)
    run = charge_run_row(db, run_code)
    if run["status"] != "draft":
        raise StateError(f"charge run {run_code} is {run['status']}; lines need a draft run")
    depot = depot_row(db, depot_code)
    if db.query_one(
        "SELECT id FROM depot_charge_lines WHERE run_id = ? AND depot_id = ?",
        (run["id"], depot["id"]),
    ):
        raise ConflictError(f"charge run {run_code} already carries depot {depot_code}")
    insert_child_row(
        db,
        "depot_charge_lines",
        {
            "run_id": int(run["id"]),
            "depot_id": int(depot["id"]),
            "depot_code": depot_code,
            "weight": weight_clean,
        },
    )
    audit_row(
        db,
        actor,
        "depot_charge_run.line_add",
        "depot_charge_run",
        int(run["id"]),
        {"code": run_code, "depot_code": depot_code, "weight": weight_clean},
    )
    return get_charge_run(db, run_code)


@mutation
def finalise_charge_run(db: Database, actor: str, code: str, on: str) -> Row:
    """Apportion cents and share bps across depots, exactly."""
    day = v.parse_date(on, "finalised on").isoformat()
    run = charge_run_row(db, code)
    if run["status"] != "draft":
        raise StateError(f"charge run {code} is {run['status']}; only a draft finalises")
    require_second_person(actor, str(run["created_by"]), f"finalising charge run {code}")
    lines = list_child_rows(db, "depot_charge_lines", "run_id", int(run["id"]), 500)
    if not lines:
        raise StateError(f"charge run {code} has no depot lines; nothing to apportion")
    weights = [(str(line["depot_code"]), int(line["weight"])) for line in lines]
    amounts = allocate_exact(int(run["total_cents"]), weights)
    shares = allocate_exact(10_000, weights)
    for line in lines:
        depot_code = str(line["depot_code"])
        db.execute(
            "UPDATE depot_charge_lines SET share_bps = ?, amount_cents = ? WHERE id = ?",
            (shares[depot_code], amounts[depot_code], line["id"]),
        )
    db.execute(
        "UPDATE depot_charge_runs SET status = 'finalised', finalised_by = ?,"
        " finalised_on = ? WHERE id = ?",
        (actor, day, run["id"]),
    )
    audit_row(
        db,
        actor,
        "depot_charge_run.finalise",
        "depot_charge_run",
        int(run["id"]),
        {"code": code, "on": day, "total_cents": int(run["total_cents"])},
    )
    return get_charge_run(db, code)
