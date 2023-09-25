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


def _hours_list(db: Database, a: Args) -> Result:
    return (driver_hours.list_shifts(db, a.driver, a.period_start, a.period_end, a.limit), 0)


def _hours_violations(db: Database, a: Args) -> Result:
    rows = driver_hours_reports.violations(db, a.period_start, a.period_end, a.driver)
    return rows, 1 if rows else 0


def _hours_summary(db: Database, a: Args) -> Result:
    return driver_hours_reports.hours_summary(db, a.period_start, a.period_end, a.driver), 0


def _hours_rest(db: Database, a: Args) -> Result:
    result = driver_hours_reports.rest_requirement(db, a.driver, a.as_of)
    return result, 0 if result["may_start"] else 1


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


def _pod_record(db: Database, a: Args) -> Result:
    return (
        proof_of_delivery.record_pod(
            db,
            c.actor_from(a),
            a.code,
            a.delivery,
            a.received_by,
            a.received_at,
            a.signature,
            a.method,
            a.photo_ref,
            a.photo_hash,
            a.photo_taken_at,
            a.latitude,
            a.longitude,
            a.notes,
            a.exception,
        ),
        0,
    )


def _pod_list(db: Database, a: Args) -> Result:
    return proof_of_delivery.list_pods(db, a.delivery, a.exception, a.limit), 0


def _pod_verify(db: Database, a: Args) -> Result:
    result = proof_of_delivery.verify_signature(db, a.code, a.signature)
    return result, 0 if result["verified"] else 1


def _pod_coverage(db: Database, a: Args) -> Result:
    result = proof_of_delivery.coverage_report(db, a.period_start, a.period_end)
    return result, 1 if result["without_clean_pod"] else 0


def _pod_exceptions(db: Database, a: Args) -> Result:
    result = proof_of_delivery.exception_summary(db, a.period_start, a.period_end)
    return result, 1 if result["exception_records"] else 0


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


def _reroute_report(db: Database, a: Args) -> Result:
    return (
        rerouting.report_exception(
            db, c.actor_from(a), a.code, a.route, a.kind, a.reported_at, a.detail
        ),
        0,
    )


def _reroute_exceptions(db: Database, a: Args) -> Result:
    rows = rerouting.list_exceptions(db, a.route, a.status, a.limit)
    return rows, 1 if any(row["status"] == "open" for row in rows) else 0


def _reroute_resolve(db: Database, a: Args) -> Result:
    return (
        rerouting.resolve_exception(db, c.actor_from(a), a.code, a.resolution, a.resolved_at),
        0,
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


def _reroute_move(db: Database, a: Args) -> Result:
    return reroute_planning.move_stop(db, c.actor_from(a), a.delivery, a.from_route, a.to_route), 0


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


def _digest(db: Database, a: Args) -> Result:
    result = logistics_digest.digest(db, a.as_of, a.period_start, a.period_end)
    return result, 1 if result["critical_findings"] else 0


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
