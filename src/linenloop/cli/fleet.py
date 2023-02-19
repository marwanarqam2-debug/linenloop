"""Fleet command groups: driver-hours, pod, reroute and carrier.

Negative reports exit 1: hours violations, a driver who may not yet
start, missing or mismatched proof, open exceptions, window misses
and unpaid carrier settlement.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    carriers,
    driver_hours,
    fleet_costs,
    logistics_digest,
    proof_of_delivery,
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
    rows = driver_hours.violations(db, a.period_start, a.period_end, a.driver)
    return rows, 1 if rows else 0


def _hours_summary(db: Database, a: Args) -> Result:
    return driver_hours.hours_summary(db, a.period_start, a.period_end, a.driver), 0


def _hours_rest(db: Database, a: Args) -> Result:
    result = driver_hours.rest_requirement(db, a.driver, a.as_of)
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
    result = rerouting.plan_reroute(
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
    return rerouting.apply_reroute(db, c.actor_from(a), a.route, codes, a.reason), 0


def _reroute_move(db: Database, a: Args) -> Result:
    return rerouting.move_stop(db, c.actor_from(a), a.delivery, a.from_route, a.to_route), 0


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
                    int_arg("--speed-kmh-milli", rerouting.DEFAULT_SPEED_KMH_MILLI),
                    int_arg("--service-minutes", rerouting.DEFAULT_SERVICE_MINUTES),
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


def _carrier_add(db: Database, a: Args) -> Result:
    return (
        carriers.add_carrier(
            db, c.actor_from(a), a.code, a.name, a.email, a.phone, a.payment_terms_days
        ),
        0,
    )


def _carrier_list(db: Database, a: Args) -> Result:
    return carriers.list_carriers(db, a.status, a.limit), 0


def _carrier_rate(db: Database, a: Args) -> Result:
    return (
        carriers.add_rate(
            db,
            c.actor_from(a),
            a.carrier,
            a.scope_kind,
            a.scope,
            a.kind,
            a.rate_cents,
            a.effective_from,
            a.effective_to,
        ),
        0,
    )


def _carrier_rates(db: Database, a: Args) -> Result:
    return carriers.list_rates(db, a.carrier), 0


def _carrier_quote(db: Database, a: Args) -> Result:
    return carriers.quote(db, a.carrier, a.scope_kind, a.scope, a.kind, a.quantity, a.on), 0


def _carrier_assign(db: Database, a: Args) -> Result:
    return (
        carriers.assign_carrier(
            db,
            c.actor_from(a),
            a.code,
            a.carrier,
            a.assigned_on,
            a.quoted_cents,
            a.route,
            a.delivery,
        ),
        0,
    )


def _carrier_assignments(db: Database, a: Args) -> Result:
    return carriers.list_assignments(db, a.carrier, a.status, a.limit), 0


def _carrier_complete(db: Database, a: Args) -> Result:
    return (
        carriers.complete_assignment(db, c.actor_from(a), a.code, a.actual_cents, a.completed_on),
        0,
    )


def _carrier_invoice(db: Database, a: Args) -> Result:
    return carriers.invoice_assignment(db, c.actor_from(a), a.code, a.reference), 0


def _carrier_pay(db: Database, a: Args) -> Result:
    return carriers.pay_assignment(db, c.actor_from(a), a.code, a.paid_on), 0


def _carrier_settlement(db: Database, a: Args) -> Result:
    result = carriers.settlement_report(db, a.period_start, a.period_end, a.carrier)
    return result, 1 if result["unpaid_cents"] else 0


def _register_carrier(groups: SubParsers) -> None:
    g = c.add_group(groups, "carrier", "subcontractor carriers and settlement")
    scope_args = (req("--scope-kind"), req("--scope"), req("--kind"))
    c.register_table(
        g,
        {
            "add": (
                "add a carrier",
                _carrier_add,
                (
                    req("--code"),
                    req("--name"),
                    dft("--email", ""),
                    dft("--phone", ""),
                    int_arg("--payment-terms-days", 30),
                ),
            ),
            "rate": (
                "add an effective-dated rate",
                _carrier_rate,
                (
                    req("--carrier"),
                    *scope_args,
                    int_arg("--rate-cents"),
                    req("--effective-from"),
                    "--effective-to",
                ),
            ),
            "rates": ("list a carrier's rates", _carrier_rates, (req("--carrier"),)),
            "quote": (
                "quote work at the rate in force",
                _carrier_quote,
                (req("--carrier"), *scope_args, int_arg("--quantity"), req("--on")),
            ),
            "assign": (
                "assign work to a carrier",
                _carrier_assign,
                (
                    req("--code"),
                    req("--carrier"),
                    req("--assigned-on"),
                    int_arg("--quoted-cents"),
                    "--route",
                    "--delivery",
                ),
            ),
            "assignment": (
                "show one assignment",
                lambda db, a: (carriers.get_assignment(db, a.code), 0),
                ("code",),
            ),
            "assignments": (
                "list assignments",
                _carrier_assignments,
                ("--carrier", "--status", LIMIT),
            ),
            "complete": (
                "complete at actual amount",
                _carrier_complete,
                ("code", int_arg("--actual-cents"), "--completed-on"),
            ),
            "invoice": (
                "record a carrier invoice reference",
                _carrier_invoice,
                ("code", req("--reference")),
            ),
            "pay": ("mark an assignment paid", _carrier_pay, ("code", req("--paid-on"))),
            "cancel": (
                "cancel an open assignment",
                lambda db, a: (carriers.cancel_assignment(db, c.actor_from(a), a.code), 0),
                ("code",),
            ),
            "settlement": (
                "settlement (exit 1 while unpaid)",
                _carrier_settlement,
                (*PERIOD, "--carrier"),
            ),
        },
    )
    c.list_leaf(g, "list carriers", _carrier_list, "--status")
    c.show_leaf(g, "carrier", carriers.get_carrier)
    c.register_status_verbs(
        g,
        "carrier",
        (("pause", "paused"), ("activate", "active"), ("retire", "retired")),
        carriers.set_carrier_status,
    )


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
    _register_carrier(groups)
    _register_digest(groups)
