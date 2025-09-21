"""Electric-fleet operations leaves: plans, battery, carbon, wellbeing.

Shares the ``efleet`` group registered in
:mod:`linenloop.cli.efleet`. Exit 1 is the negative answer: an
infeasible charge plan or board, a flagged battery, a comparison
with no carbon saving, a non-compliant driver report, an
overview that is not ready.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    efleet_battery,
    efleet_carbon,
    efleet_overview,
    efleet_planning,
    efleet_wellbeing,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
pl, bt, cb, wb, ov = (
    efleet_planning,
    efleet_battery,
    efleet_carbon,
    efleet_wellbeing,
    efleet_overview,
)


def _plan_add(db: Database, a: Args) -> Result:
    result = pl.plan_charge(
        db,
        c.actor_from(a),
        a.code,
        a.ev,
        a.charger,
        a.planned_start,
        a.departure_at,
        a.current_soc_bps,
        a.target_soc_bps,
        route_code=a.route or "",
        peak_cap_w=a.peak_cap_w,
    )
    return result, 0 if result["feasible"] else 1


def _route_plan_add(db: Database, a: Args) -> Result:
    result = cb.add_route_plan(
        db,
        c.actor_from(a),
        a.code,
        a.group,
        a.ev,
        a.tariff,
        a.distance_m,
        route_code=a.route or "",
        stops=a.stops,
        payload_grams=a.payload_grams,
        baseline=a.baseline,
    )
    return result, 0 if result["within_range"] else 1


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "plan-add": (
                "plan a charge against a departure (exit 1 when infeasible)",
                _plan_add,
                c.spec(
                    "code! ev! charger! planned-start! departure-at!",
                    "current-soc-bps:int! target-soc-bps:int!",
                    "route peak-cap-w:int=0",
                ),
            ),
            "plan-list": (
                "charge plans",
                call(pl.list_plans, "status", "charger", "limit"),
                c.spec("status charger @limit"),
            ),
            "plan-confirm": (
                "confirm a feasible plan within the peak cap",
                call(pl.confirm_plan, "code", actor=True),
                c.spec("=code"),
            ),
            "plan-cancel": (
                "cancel a charge plan",
                call(pl.cancel_plan, "code", actor=True),
                c.spec("=code"),
            ),
            "plan-complete": (
                "complete a confirmed plan, updating ev charge",
                call(pl.complete_plan, "code", actor=True),
                c.spec("=code"),
            ),
            "plan-board": (
                "departures board for a day (exit 1 when not ready)",
                call(pl.plan_board, "on", negative_unless_key="ready"),
                c.spec("on!"),
            ),
            "battery-record": (
                "record a battery health check",
                call(
                    bt.record_check,
                    "code",
                    "ev",
                    "checked_on",
                    "odometer_m",
                    "capacity_wh",
                    actor=True,
                    kw={"cycles": "cycles", "note": "note"},
                ),
                c.spec(
                    "code! ev! checked-on! odometer-m:int! capacity-wh:int!",
                    "cycles:int=0 note:default=",
                ),
            ),
            "battery-list": (
                "battery health checks",
                call(bt.list_checks, "ev", "status", "limit"),
                c.spec("ev status @limit"),
            ),
            "battery-report": (
                "degradation report for one ev (exit 1 when flagged)",
                call(bt.battery_report, "ev", negative_key="flagged"),
                c.spec("ev!"),
            ),
            "battery-fleet": (
                "latest battery health across the fleet",
                call(bt.fleet_battery_report, "limit", negative_key="flagged"),
                c.spec("@limit"),
            ),
            "route-plan-add": (
                "price a route plan by energy and carbon (exit 1 out of range)",
                _route_plan_add,
                c.spec(
                    "code! group! ev! tariff! distance-m:int! route",
                    "stops:int=0 payload-grams:int=0 baseline:flag",
                ),
            ),
            "route-plan-list": (
                "route plans by group, lowest carbon first",
                call(cb.list_route_plans, "group", "status", "limit"),
                c.spec("group status @limit"),
            ),
            "route-plan-select": (
                "select a route plan, rejecting its group's alternatives",
                call(cb.select_route_plan, "code", actor=True),
                c.spec("=code"),
            ),
            "route-plan-reject": (
                "reject a route plan",
                call(cb.reject_route_plan, "code", actor=True),
                c.spec("=code"),
            ),
            "route-compare": (
                "compare a plan group (exit 1 when no carbon saving)",
                call(cb.compare_plans, "group", negative_unless_key="saving"),
                c.spec("group!"),
            ),
            "carbon-report": (
                "selected route plans' carbon and saving over baselines",
                call(cb.carbon_report),
                c.spec(),
            ),
            "assignment-record": (
                "record a driver shift assignment",
                call(
                    wb.record_assignment,
                    "code",
                    "driver",
                    "shift_start",
                    "shift_end",
                    actor=True,
                    kw={
                        "route_code": "route",
                        "ev_code": "ev",
                        "break_minutes": "break_minutes",
                        "driving_minutes": "driving_minutes",
                    },
                ),
                c.spec(
                    "code! driver! shift-start! shift-end!",
                    "route:default= ev:default=",
                    "break-minutes:int=0 driving-minutes:int=0",
                ),
            ),
            "assignment-list": (
                "driver shift assignments",
                call(wb.list_assignments, "driver", "status", "limit"),
                c.spec("driver status @limit"),
            ),
            "assignment-void": (
                "void a driver assignment",
                call(wb.void_assignment, "code", actor=True),
                c.spec("=code"),
            ),
            "wellbeing-report": (
                "one driver's wellbeing (exit 1 when non-compliant)",
                call(
                    wb.wellbeing_report,
                    "driver",
                    "period_start",
                    "period_end",
                    negative_unless_key="compliant",
                ),
                c.spec("driver! @period"),
            ),
            "wellbeing-fleet": (
                "fleet wellbeing by driver (exit 1 on violations)",
                call(
                    wb.fleet_wellbeing,
                    "period_start",
                    "period_end",
                    negative_unless_key="compliant",
                ),
                c.spec("@period"),
            ),
            "overview": (
                "electric-fleet readiness digest (exit 1 when not ready)",
                call(ov.efleet_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
