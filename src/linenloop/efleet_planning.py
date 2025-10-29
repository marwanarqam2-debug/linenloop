"""Charging schedule planning against the next departure.

A plan states the charge an EV must reach by a departure moment
(usually its next route), the window available to get there, and
the power it may draw: the lower of vehicle and charger limits,
further capped by the depot peak-load cap when one is named.
Needed energy is ceiling arithmetic on usable capacity, minutes
needed ceiling arithmetic on power, and feasibility is stated on
the plan, never implied -- an infeasible plan can be drafted and
inspected but not confirmed. Confirming re-checks the peak cap
against overlapping confirmed plans on the same charger and
refuses a second confirmed plan for the same EV in the window.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.efleet_common import (
    charge_minutes,
    minutes_between,
    moment,
    moment_out,
    require_bps,
    require_power_w,
    resolve_route_code,
    soc_needed_wh,
    stamp,
)
from linenloop.efleet_registry import (
    effective_power_w,
    require_active_charger,
    require_active_ev,
)
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select, move_status

PLAN_STATUSES = ("draft", "confirmed", "completed", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("confirmed", "cancelled"),
    "confirmed": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT x.*, e.code AS ev_code, c.code AS charger_code"
    " FROM efleet_charge_plans x"
    " JOIN efleet_evs e ON e.id = x.ev_id"
    " JOIN efleet_chargers c ON c.id = x.charger_id"
)


@mutation
def plan_charge(
    db: Database,
    actor: str,
    code: str,
    ev_code: str,
    charger_code: str,
    planned_start: str,
    departure_at: str,
    current_soc_bps: int,
    target_soc_bps: int,
    *,
    route_code: str = "",
    peak_cap_w: int = 0,
) -> Row:
    code = v.require_code(code, "charge plan code")
    ev = require_active_ev(db, ev_code)
    charger = require_active_charger(db, charger_code)
    if str(ev["connector"]) != str(charger["connector"]):
        raise ConflictError(
            f"ev {ev_code} connector {ev['connector']} does not match"
            f" charger {charger_code} connector {charger['connector']}"
        )
    start = moment(planned_start, "planned start")
    departure = moment(departure_at, "departure at")
    available = minutes_between(start, departure, "charge window")
    current = require_bps(current_soc_bps, "current soc bps")
    target = require_bps(target_soc_bps, "target soc bps")
    if target <= current:
        raise ValidationError("target soc bps must exceed current soc bps")
    cap = require_power_w(peak_cap_w, "peak cap w")
    if not cap:
        cap = int(charger["peak_cap_w"])
    power = effective_power_w(ev, charger)
    if cap:
        power = min(power, cap)
    needed = soc_needed_wh(int(ev["usable_wh"]), current, target)
    minutes = charge_minutes(needed, power)
    create_coded(
        db,
        actor,
        "efleet_charge_plans",
        "efleet_charge_plan",
        "charge plan",
        {
            "code": code,
            "ev_id": int(ev["id"]),
            "charger_id": int(charger["id"]),
            "route_code": resolve_route_code(db, route_code),
            "planned_start": moment_out(start),
            "departure_at": moment_out(departure),
            "current_soc_bps": current,
            "target_soc_bps": target,
            "needed_wh": needed,
            "allocated_power_w": power,
            "peak_cap_w": cap,
            "minutes_needed": minutes,
            "minutes_available": available,
            "latest_start": moment_out(departure - timedelta(minutes=minutes)),
            "feasible": 1 if minutes <= available else 0,
            "status": "draft",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_plan(db, code)


def get_plan(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "charge plan")


def list_plans(
    db: Database,
    status: str | None = None,
    charger_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PLAN_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.departure_at, x.code",
        limit,
        ("x.status", cleaned),
        ("c.code", charger_code or None),
    )


def _overlapping(db: Database, plan: Row) -> list[Row]:
    return db.query(
        "SELECT x.*, e.code AS ev_code FROM efleet_charge_plans x"
        " JOIN efleet_evs e ON e.id = x.ev_id"
        " WHERE x.status = 'confirmed' AND x.id != ?"
        " AND x.planned_start < ? AND ? < x.departure_at"
        " AND (x.charger_id = ? OR x.ev_id = ?)",
        (
            plan["id"],
            plan["departure_at"],
            plan["planned_start"],
            plan["charger_id"],
            plan["ev_id"],
        ),
    )


@mutation
def confirm_plan(db: Database, actor: str, code: str) -> Row:
    plan = get_plan(db, code)
    if str(plan["status"]) == "draft" and not int(plan["feasible"]):
        raise ConflictError(
            f"charge plan {code} is infeasible: needs"
            f" {plan['minutes_needed']} minutes, window has"
            f" {plan['minutes_available']}"
        )
    cap = int(plan["peak_cap_w"])
    charger_load = int(plan["allocated_power_w"])
    for other in _overlapping(db, plan):
        if int(other["ev_id"]) == int(plan["ev_id"]):
            raise ConflictError(
                f"ev {plan['ev_code']} already has confirmed plan"
                f" {other['code']} overlapping {code}"
            )
        charger_load += int(other["allocated_power_w"])
    if cap and charger_load > cap:
        raise ConflictError(
            f"confirming {code} draws {charger_load} w on charger"
            f" {plan['charger_code']}, over the {cap} w peak cap"
        )
    move_status(
        db,
        actor,
        "efleet_charge_plans",
        "efleet_charge_plan",
        "charge plan",
        plan,
        "confirmed",
        _TRANSITIONS,
    )
    return get_plan(db, code)


@mutation
def cancel_plan(db: Database, actor: str, code: str) -> Row:
    plan = get_plan(db, code)
    move_status(
        db,
        actor,
        "efleet_charge_plans",
        "efleet_charge_plan",
        "charge plan",
        plan,
        "cancelled",
        _TRANSITIONS,
    )
    return get_plan(db, code)


@mutation
def complete_plan(db: Database, actor: str, code: str) -> Row:
    plan = get_plan(db, code)
    move_status(
        db,
        actor,
        "efleet_charge_plans",
        "efleet_charge_plan",
        "charge plan",
        plan,
        "completed",
        _TRANSITIONS,
    )
    db.execute(
        "UPDATE efleet_evs SET current_soc_bps = ? WHERE id = ?",
        (int(plan["target_soc_bps"]), int(plan["ev_id"])),
    )
    audit_row(
        db,
        actor,
        "efleet_charge_plan.soc",
        "efleet_ev",
        int(plan["ev_id"]),
        {"code": str(plan["ev_code"]), "soc_bps": int(plan["target_soc_bps"])},
    )
    return get_plan(db, code)


def plan_board(db: Database, on_date: str) -> Row:
    """Plans departing on a day, with the peak confirmed load."""
    day = v.parse_date(on_date, "on date").isoformat()
    plans = db.query(
        f"{_SELECT} WHERE substr(x.departure_at, 1, 10) = ?"
        " AND x.status IN ('draft', 'confirmed')"
        " ORDER BY x.departure_at, x.code",
        (day,),
    )
    events: list[tuple[str, int]] = []
    for plan in plans:
        if str(plan["status"]) == "confirmed":
            events.append((str(plan["planned_start"]), int(plan["allocated_power_w"])))
            events.append((str(plan["departure_at"]), -int(plan["allocated_power_w"])))
    load = peak = 0
    for _, delta in sorted(events, key=lambda item: (item[0], item[1])):
        load += delta
        peak = max(peak, load)
    return {
        "on_date": day,
        "plans": plans,
        "plan_count": len(plans),
        "infeasible": sum(1 for plan in plans if not int(plan["feasible"])),
        "peak_confirmed_w": peak,
        "ready": all(int(plan["feasible"]) for plan in plans),
    }
