"""Doctor checks for the electric-fleet round.

Failures are broken invariants the domain enforces on write -- an
EV whose usable window exceeds its battery, a session whose
energy is not its meter delta or whose cost and carbon do not
recompute from its tariff, a confirmed plan that was infeasible,
a battery check whose health does not recompute from nameplate,
a route plan whose energy, carbon or cost does not recompute, an
assignment whose compliance flag disagrees with its violations.
Warnings are states an operator should clear: infeasible plans
still on the board, flagged packs, draft EVs, chargers and
tariffs never finished, non-compliant assignments.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "efleet_evs",
        "efleet_ev_bounds",
        "SELECT COUNT(*) AS n FROM efleet_evs"
        " WHERE usable_wh > battery_wh OR battery_wh <= 0 OR usable_wh <= 0"
        " OR consumption_wh_per_km <= 0 OR max_charge_w <= 0"
        " OR current_soc_bps < 0 OR current_soc_bps > 10000",
        "ev usable windows sit inside their batteries",
        "{n} ev(s) with impossible battery bounds",
    ),
    fail(
        "efleet_evs",
        "efleet_ev_vehicle_unique",
        "SELECT COUNT(*) AS n FROM (SELECT vehicle_code FROM efleet_evs"
        " WHERE status != 'retired' GROUP BY vehicle_code HAVING COUNT(*) > 1)",
        "each vehicle carries at most one live ev record",
        "{n} vehicle(s) with duplicate live ev records",
    ),
    fail(
        "efleet_sessions",
        "efleet_session_energy",
        "SELECT COUNT(*) AS n FROM efleet_sessions"
        " WHERE energy_wh <> meter_end_wh - meter_start_wh OR energy_wh <= 0"
        " OR end_soc_bps < start_soc_bps",
        "session energy is exactly its meter delta",
        "{n} charging session(s) whose energy is not the meter delta",
    ),
    fail(
        "efleet_sessions",
        "efleet_session_cost_carbon",
        "SELECT COUNT(*) AS n FROM efleet_sessions s"
        " JOIN efleet_tariffs t ON t.id = s.tariff_id"
        " WHERE s.cost_cents <> CAST(ROUND(s.energy_wh * t.cents_per_kwh / 1000.0)"
        "  AS INTEGER)"
        " OR s.carbon_g <> CAST(ROUND(s.energy_wh * t.carbon_g_per_kwh / 1000.0)"
        "  AS INTEGER)",
        "session cost and carbon recompute from their tariffs",
        "{n} charging session(s) with inexact cost or carbon",
    ),
    fail(
        "efleet_charge_plans",
        "efleet_plan_feasibility",
        "SELECT COUNT(*) AS n FROM efleet_charge_plans"
        " WHERE (feasible = 1) <> (minutes_needed <= minutes_available)"
        " OR (status IN ('confirmed', 'completed') AND feasible = 0)"
        " OR needed_wh <= 0 OR allocated_power_w <= 0",
        "confirmed charge plans were feasible for their windows",
        "{n} charge plan(s) with broken feasibility",
    ),
    fail(
        "efleet_battery_checks",
        "efleet_battery_soh",
        "SELECT COUNT(*) AS n FROM efleet_battery_checks x"
        " JOIN efleet_evs e ON e.id = x.ev_id"
        " WHERE x.capacity_wh > e.battery_wh"
        " OR x.soh_bps <> CAST(ROUND(x.capacity_wh * 10000.0 / e.battery_wh)"
        "  AS INTEGER)"
        " OR (x.soh_bps < 8000) <> (x.status = 'flagged')",
        "battery health recomputes from nameplate capacity",
        "{n} battery check(s) with inexact state of health",
    ),
    fail(
        "efleet_route_plans",
        "efleet_route_plan_arithmetic",
        "SELECT COUNT(*) AS n FROM efleet_route_plans p"
        " JOIN efleet_evs e ON e.id = p.ev_id"
        " JOIN efleet_tariffs t ON t.id = p.tariff_id"
        " WHERE p.energy_wh <> CAST(ROUND(p.distance_m"
        "   * e.consumption_wh_per_km / 1000.0) AS INTEGER)"
        " OR p.carbon_g <> CAST(ROUND(p.energy_wh * t.carbon_g_per_kwh / 1000.0)"
        "  AS INTEGER)"
        " OR p.cost_cents <> CAST(ROUND(p.energy_wh * t.cents_per_kwh / 1000.0)"
        "  AS INTEGER)"
        " OR (p.within_range = 1) <> (p.energy_wh <= e.usable_wh)",
        "route plan energy, carbon and cost recompute exactly",
        "{n} route plan(s) with inexact energy arithmetic",
    ),
    fail(
        "efleet_route_plans",
        "efleet_route_plan_winners",
        "SELECT COUNT(*) AS n FROM (SELECT plan_group FROM efleet_route_plans"
        " WHERE status = 'selected' GROUP BY plan_group HAVING COUNT(*) > 1)",
        "each plan group has at most one selected plan",
        "{n} plan group(s) with multiple selected plans",
    ),
    fail(
        "efleet_assignments",
        "efleet_assignment_compliance",
        "SELECT COUNT(*) AS n FROM efleet_assignments"
        " WHERE (compliant = 1) <> (violations = '')"
        " OR shift_minutes <= 0 OR break_minutes + driving_minutes > shift_minutes"
        " OR night_minutes > shift_minutes",
        "assignment compliance agrees with its violations",
        "{n} assignment(s) with broken compliance flags",
    ),
    warn(
        "efleet_charge_plans",
        "efleet_plans_infeasible",
        "SELECT COUNT(*) AS n FROM efleet_charge_plans"
        " WHERE status IN ('draft', 'confirmed') AND feasible = 0",
        "no infeasible charge plans on the board",
        "{n} infeasible charge plan(s) on the board",
    ),
    warn(
        "efleet_battery_checks",
        "efleet_batteries_flagged",
        "SELECT COUNT(*) AS n FROM efleet_battery_checks x"
        " WHERE x.status = 'flagged' AND x.id ="
        " (SELECT y.id FROM efleet_battery_checks y WHERE y.ev_id = x.ev_id"
        "  ORDER BY y.checked_on DESC, y.id DESC LIMIT 1)",
        "no packs below the replace threshold",
        "{n} pack(s) below the replace threshold",
    ),
    warn(
        "efleet_evs",
        "efleet_registry_draft",
        "SELECT (SELECT COUNT(*) FROM efleet_evs WHERE status = 'draft')"
        " + (SELECT COUNT(*) FROM efleet_chargers WHERE status = 'draft')"
        " + (SELECT COUNT(*) FROM efleet_tariffs WHERE status = 'draft') AS n",
        "no evs, chargers or tariffs left in draft",
        "{n} ev/charger/tariff record(s) left in draft",
    ),
    warn(
        "efleet_assignments",
        "efleet_assignments_noncompliant",
        "SELECT COUNT(*) AS n FROM efleet_assignments WHERE status = 'recorded' AND compliant = 0",
        "no non-compliant driver assignments",
        "{n} non-compliant driver assignment(s)",
    ),
)


def efleet_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
