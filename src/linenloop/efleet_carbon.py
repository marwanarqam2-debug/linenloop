"""Route carbon optimisation: compare plans by energy and carbon.

A route plan prices one way of running a route on one EV: energy
is distance times the vehicle's consumption as one exact
division, carbon and cost follow from the named tariff's grid
intensity and price, and the share of usable battery the route
consumes is stated in basis points with a within-range flag.
Plans sharing a group are alternatives for the same work; one
may be marked baseline, and the comparison reports the lowest-
carbon plan's saving against that baseline in grams, cents and
basis points. Selecting a plan rejects the group's other live
plans, so a group never claims two winners.
"""

from __future__ import annotations

from fractions import Fraction

from linenloop import validation as v
from linenloop.arithmetic import round_fraction
from linenloop.db import Database, Row, mutation
from linenloop.efleet_common import (
    carbon_grams,
    energy_cost_cents,
    ratio_bps,
    require_count,
    require_metres,
    resolve_route_code,
    stamp,
)
from linenloop.efleet_registry import require_active_ev
from linenloop.efleet_tariffs import get_tariff
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select, move_status

PLAN_STATUSES = ("draft", "selected", "rejected")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("selected", "rejected"),
    "selected": ("rejected",),
    "rejected": (),
}
_SELECT = (
    "SELECT x.*, e.code AS ev_code, t.code AS tariff_code"
    " FROM efleet_route_plans x"
    " JOIN efleet_evs e ON e.id = x.ev_id"
    " JOIN efleet_tariffs t ON t.id = x.tariff_id"
)


def route_energy_wh(distance_m: int, consumption_wh_per_km: int) -> int:
    """Exact route energy: metres x Wh/km / 1000, rounded once."""
    return round_fraction(Fraction(distance_m * consumption_wh_per_km, 1000))


@mutation
def add_route_plan(
    db: Database,
    actor: str,
    code: str,
    plan_group: str,
    ev_code: str,
    tariff_code: str,
    distance_m: int,
    *,
    route_code: str = "",
    stops: int = 0,
    payload_grams: int = 0,
    baseline: bool = False,
) -> Row:
    code = v.require_code(code, "route plan code")
    group = v.require_code(plan_group, "plan group")
    ev = require_active_ev(db, ev_code)
    tariff = get_tariff(db, tariff_code)
    if str(tariff["status"]) != "active":
        raise ConflictError(f"tariff {tariff_code} is {tariff['status']}, not active")
    distance = require_metres(distance_m, "distance m", 1)
    if baseline:
        existing = db.query_one(
            "SELECT code FROM efleet_route_plans"
            " WHERE plan_group = ? AND is_baseline = 1 AND status != 'rejected'",
            (group,),
        )
        if existing:
            raise ConflictError(f"plan group {group} already has baseline {existing['code']}")
    energy = route_energy_wh(distance, int(ev["consumption_wh_per_km"]))
    create_coded(
        db,
        actor,
        "efleet_route_plans",
        "efleet_route_plan",
        "route plan",
        {
            "code": code,
            "plan_group": group,
            "route_code": resolve_route_code(db, route_code),
            "ev_id": int(ev["id"]),
            "tariff_id": int(tariff["id"]),
            "distance_m": distance,
            "stops": require_count(stops, "stops", 0, 10000),
            "payload_grams": require_count(payload_grams, "payload grams", 0, 10**8),
            "energy_wh": energy,
            "carbon_g": carbon_grams(energy, int(tariff["carbon_g_per_kwh"])),
            "cost_cents": energy_cost_cents(energy, int(tariff["cents_per_kwh"])),
            "soc_used_bps": ratio_bps(energy, int(ev["usable_wh"])),
            "within_range": 1 if energy <= int(ev["usable_wh"]) else 0,
            "is_baseline": 1 if baseline else 0,
            "status": "draft",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_route_plan(db, code)


def get_route_plan(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "route plan")


def list_route_plans(
    db: Database,
    plan_group: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PLAN_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.plan_group, x.carbon_g, x.code",
        limit,
        ("x.plan_group", plan_group or None),
        ("x.status", cleaned),
    )


@mutation
def select_route_plan(db: Database, actor: str, code: str) -> Row:
    plan = get_route_plan(db, code)
    if not int(plan["within_range"]):
        raise ConflictError(
            f"route plan {code} needs {plan['energy_wh']} wh, beyond the vehicle's usable battery"
        )
    others = db.query(
        "SELECT id, code FROM efleet_route_plans"
        " WHERE plan_group = ? AND id != ? AND status IN ('draft', 'selected')",
        (plan["plan_group"], plan["id"]),
    )
    move_status(
        db,
        actor,
        "efleet_route_plans",
        "efleet_route_plan",
        "route plan",
        plan,
        "selected",
        _TRANSITIONS,
    )
    for other in others:
        db.execute(
            "UPDATE efleet_route_plans SET status = 'rejected' WHERE id = ?",
            (int(other["id"]),),
        )
        audit_row(
            db,
            actor,
            "efleet_route_plan.status",
            "efleet_route_plan",
            int(other["id"]),
            {"code": str(other["code"]), "from": "live", "to": "rejected"},
        )
    return get_route_plan(db, code)


@mutation
def reject_route_plan(db: Database, actor: str, code: str) -> Row:
    plan = get_route_plan(db, code)
    move_status(
        db,
        actor,
        "efleet_route_plans",
        "efleet_route_plan",
        "route plan",
        plan,
        "rejected",
        _TRANSITIONS,
    )
    return get_route_plan(db, code)


def compare_plans(db: Database, plan_group: str) -> Row:
    """Rank a group's live plans; saving is best vs baseline."""
    group = v.require_code(plan_group, "plan group")
    plans = db.query(
        f"{_SELECT} WHERE x.plan_group = ? AND x.status != 'rejected'"
        " ORDER BY x.carbon_g, x.cost_cents, x.code",
        (group,),
    )
    if not plans:
        raise ValidationError(f"plan group {group} has no live route plans")
    best = plans[0]
    baseline = next((p for p in plans if int(p["is_baseline"])), None)
    carbon_saving = int(baseline["carbon_g"]) - int(best["carbon_g"]) if baseline else 0
    return {
        "plan_group": group,
        "plans": plans,
        "best_code": str(best["code"]),
        "baseline_code": str(baseline["code"]) if baseline else "",
        "carbon_saving_g": carbon_saving,
        "cost_saving_cents": (
            int(baseline["cost_cents"]) - int(best["cost_cents"]) if baseline else 0
        ),
        "carbon_saving_bps": (
            ratio_bps(carbon_saving, int(baseline["carbon_g"])) if baseline else 0
        ),
        "saving": carbon_saving > 0,
    }


def carbon_report(db: Database) -> Row:
    """Selected plans' totals and their saving over baselines."""
    row = (
        db.query_one(
            "SELECT COUNT(*) AS plans, COALESCE(SUM(energy_wh), 0) AS energy_wh,"
            " COALESCE(SUM(carbon_g), 0) AS carbon_g,"
            " COALESCE(SUM(cost_cents), 0) AS cost_cents"
            " FROM efleet_route_plans WHERE status = 'selected'"
        )
        or {}
    )
    saving = (
        db.query_one(
            "SELECT COALESCE(SUM(b.carbon_g - s.carbon_g), 0) AS carbon_saving_g,"
            " COALESCE(SUM(b.cost_cents - s.cost_cents), 0) AS cost_saving_cents"
            " FROM efleet_route_plans s"
            " JOIN efleet_route_plans b ON b.plan_group = s.plan_group"
            "  AND b.is_baseline = 1 AND b.id != s.id"
            " WHERE s.status = 'selected'"
        )
        or {}
    )
    return {
        "selected_plans": int(row.get("plans") or 0),
        "energy_wh": int(row.get("energy_wh") or 0),
        "carbon_g": int(row.get("carbon_g") or 0),
        "cost_cents": int(row.get("cost_cents") or 0),
        "carbon_saving_g": int(saving.get("carbon_saving_g") or 0),
        "cost_saving_cents": int(saving.get("cost_saving_cents") or 0),
    }
