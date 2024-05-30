"""Fleet command groups: driver-hours, pod, reroute and logistics.

Negative reports exit 1: hours violations, a driver who may not yet
start, missing or mismatched proof, open exceptions, window misses
and unpaid carrier settlement.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    driver_hours,
    driver_hours_reports,
    fleet_costs,
    logistics_digest,
    proof_of_delivery,
    reroute_planning,
    rerouting,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS
AS_OF = req("--as-of")


def _hours_record(db: Database, a: Args) -> Result:
    return (
        driver_hours.record_shift(
            db,
            c.actor_from(a),
            a.code,
            a.driver,
            a.starts_at,
            a.ends_at,
            a.break_minutes,
            a.driving_minutes if a.driving_minutes >= 0 else None,
            a.other_work_minutes,
            a.route,
            a.staff,
        ),
        0,
    )


def _hours_route_shift(db: Database, a: Args) -> Result:
    return (
        driver_hours.record_route_shift(
            db,
            c.actor_from(a),
            a.code,
            a.route,
            a.starts_at,
            a.ends_at,
            a.break_minutes,
            a.driving_minutes if a.driving_minutes >= 0 else None,
            a.other_work_minutes,
        ),
        0,
    )


_hours_list = c.call_handler(
    driver_hours.list_shifts, "driver", "period_start", "period_end", "limit"
)


def _hours_violations(db: Database, a: Args) -> Result:
    rows = driver_hours_reports.violations(db, a.period_start, a.period_end, a.driver)
    return rows, 1 if rows else 0


_hours_summary = c.call_handler(
    driver_hours_reports.hours_summary, "period_start", "period_end", "driver"
)


_hours_rest = c.call_handler(
    driver_hours_reports.rest_requirement, "driver", "as_of", negative_unless_key="may_start"
)


def _register_driver_hours(groups: SubParsers) -> None:
    g = c.add_group(groups, "driver-hours", "driver shifts and compliance")
    c.register_table(
        g,
        {
            "record": (
                "record a driver shift",
                _hours_record,
                (
                    req("--code"),
                    req("--driver"),
                    req("--starts-at"),
                    req("--ends-at"),
                    int_arg("--break-minutes", 0),
                    int_arg("--driving-minutes", -1),
                    int_arg("--other-work-minutes", 0),
                    "--route",
                    "--staff",
                ),
            ),
            "route-shift": (
                "record the shift for a route's named driver",
                _hours_route_shift,
                (
                    req("--code"),
                    req("--route"),
                    req("--starts-at"),
                    req("--ends-at"),
                    int_arg("--break-minutes", 0),
                    int_arg("--driving-minutes", -1),
                    int_arg("--other-work-minutes", 0),
                ),
            ),
            "void": (
                "void a recorded shift",
                lambda db, a: (driver_hours.void_shift(db, c.actor_from(a), a.code, a.reason), 0),
                ("code", dft("--reason", "")),
            ),
            "violations": (
                "violations (exit 1 when any)",
                _hours_violations,
                (*PERIOD, "--driver"),
            ),
            "summary": ("hours totals by driver", _hours_summary, (*PERIOD, "--driver")),
            "rest": (
                "next start (exit 1 while resting)",
                _hours_rest,
                (req("--driver"), req("--as-of")),
            ),
        },
    )
    c.list_leaf(g, "list driver shifts", _hours_list, "--driver", "--period-start", "--period-end")
    c.show_leaf(g, "driver shift", driver_hours.get_shift)


_pod_record = c.call_handler(
    proof_of_delivery.record_pod,
    "code",
    "delivery",
    "received_by",
    "received_at",
    "signature",
    "method",
    "photo_ref",
    "photo_hash",
    "photo_taken_at",
    "latitude",
    "longitude",
    "notes",
    "exception",
    actor=True,
)


_pod_list = c.call_handler(proof_of_delivery.list_pods, "delivery", "exception", "limit")


_pod_verify = c.call_handler(
    proof_of_delivery.verify_signature, "code", "signature", negative_unless_key="verified"
)


_pod_coverage = c.call_handler(
    proof_of_delivery.coverage_report,
    "period_start",
    "period_end",
    negative_key="without_clean_pod",
)


_pod_exceptions = c.call_handler(
    proof_of_delivery.exception_summary,
    "period_start",
    "period_end",
    negative_key="exception_records",
)


def _register_pod(groups: SubParsers) -> None:
    g = c.add_group(groups, "pod", "proof of delivery")
    c.register_table(
        g,
        {
            "record": (
                "record proof of delivery",
                _pod_record,
                (
                    req("--code"),
                    req("--delivery"),
                    dft("--received-by", ""),
                    req("--received-at"),
                    dft("--signature", ""),
                    dft("--method", "typed"),
                    dft("--photo-ref", ""),
                    dft("--photo-hash", ""),
                    "--photo-taken-at",
                    c.floating("--latitude"),
                    c.floating("--longitude"),
                    dft("--notes", ""),
                    dft("--exception", "none"),
                ),
            ),
            "verify": (
                "verify signature (exit 1 on mismatch)",
                _pod_verify,
                ("code", req("--signature")),
            ),
            "coverage": (
                "proof coverage (exit 1 when missing)",
                _pod_coverage,
                PERIOD,
            ),
            "exceptions": ("exceptions by kind (exit 1 when any)", _pod_exceptions, PERIOD),
        },
    )
    c.list_leaf(g, "list proof records", _pod_list, "--delivery", "--exception")
    c.show_leaf(g, "proof record", proof_of_delivery.get_pod)


_reroute_report = c.call_handler(
    rerouting.report_exception, "code", "route", "kind", "reported_at", "detail", actor=True
)


def _reroute_exceptions(db: Database, a: Args) -> Result:
    rows = rerouting.list_exceptions(db, a.route, a.status, a.limit)
    return rows, 1 if any(row["status"] == "open" for row in rows) else 0


_reroute_resolve = c.call_handler(
    rerouting.resolve_exception, "code", "resolution", "resolved_at", actor=True
)


def _reroute_plan(db: Database, a: Args) -> Result:
    result = reroute_planning.plan_reroute(
        db,
        a.route,
        a.exception,
        a.latitude,
        a.longitude,
        a.depart_at,
        a.speed_kmh_milli,
        a.service_minutes,
    )
    return result, 1 if result["window_misses"] or result["unplaced"] else 0


def _reroute_apply(db: Database, a: Args) -> Result:
    codes = [code.strip() for code in a.stops.split(",") if code.strip()]
    return reroute_planning.apply_reroute(db, c.actor_from(a), a.route, codes, a.reason), 0


_reroute_move = c.call_handler(
    reroute_planning.move_stop, "delivery", "from_route", "to_route", actor=True
)


def _register_reroute(groups: SubParsers) -> None:
    g = c.add_group(groups, "reroute", "route exceptions and dynamic rerouting")
    c.register_table(
        g,
        {
            "report": (
                "report a route exception",
                _reroute_report,
                (
                    req("--code"),
                    req("--route"),
                    req("--kind"),
                    req("--reported-at"),
                    dft("--detail", ""),
                ),
            ),
            "exceptions": (
                "exceptions (exit 1 while open)",
                _reroute_exceptions,
                ("--route", "--status", LIMIT),
            ),
            "resolve": (
                "resolve a route exception",
                _reroute_resolve,
                ("code", dft("--resolution", ""), "--resolved-at"),
            ),
            "plan": (
                "plan reroute (exit 1 on misses)",
                _reroute_plan,
                (
                    req("--route"),
                    "--exception",
                    c.floating("--latitude"),
                    c.floating("--longitude"),
                    "--depart-at",
                    int_arg("--speed-kmh-milli", reroute_planning.DEFAULT_SPEED_KMH_MILLI),
                    int_arg("--service-minutes", reroute_planning.DEFAULT_SERVICE_MINUTES),
                ),
            ),
            "apply": (
                "apply a pending-stop order",
                _reroute_apply,
                (req("--route"), req("--stops"), req("--reason")),
            ),
            "move-stop": (
                "move a pending stop to another route",
                _reroute_move,
                (req("--delivery"), req("--from-route"), req("--to-route")),
            ),
        },
    )
    c.show_leaf(g, "route exception", rerouting.get_exception)


_digest = c.call_handler(
    logistics_digest.digest, "as_of", "period_start", "period_end", negative_key="critical_findings"
)


def _register_digest(groups: SubParsers) -> None:
    g = c.add_group(groups, "logistics", "logistics readiness digest")
    c.register_table(
        g,
        {
            "digest": (
                "readiness findings across logistics (exit 1 on critical)",
                _digest,
                (AS_OF, *PERIOD),
            ),
            "costs": (
                "all-in fleet running cost per vehicle",
                lambda db, a: (
                    fleet_costs.fleet_cost_report(db, a.period_start, a.period_end),
                    0,
                ),
                PERIOD,
            ),
        },
    )


def register(groups: SubParsers) -> None:
    _register_driver_hours(groups)
    _register_pod(groups)
    _register_reroute(groups)
    _register_digest(groups)
