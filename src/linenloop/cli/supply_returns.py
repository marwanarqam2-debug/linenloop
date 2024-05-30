"""Returns-centre leaves for the supply-chain group.

Exit-1 negative: ``returns-report`` with an overdue backlog.
Grading states all four grade counts explicitly and routing
states where the stock sits, including ``none``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import returns_centres, returns_grading, returns_intakes, returns_reports
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG


_centre_add = c.call_handler(
    returns_centres.add_centre,
    "code",
    "plant",
    "name",
    "daily_capacity_pieces",
    "wash_rate",
    "repair_rate",
    "downgrade_rate",
    "disposal_rate",
    actor=True,
    money=(
        ("wash_rate", "wash rate"),
        ("repair_rate", "repair rate"),
        ("downgrade_rate", "downgrade rate"),
        ("disposal_rate", "disposal rate"),
    ),
)


_intake_open = c.call_handler(
    returns_intakes.open_intake,
    "code",
    "centre",
    "source_kind",
    "received_at",
    "declared_pieces",
    actor=True,
    kw={
        "customer_code": "customer",
        "supplier_code": "supplier",
        "delivery_code": "delivery",
        "crossdock_shipment_code": "crossdock_shipment",
    },
)


def _intake_grade(db: Database, a: Args) -> Result:
    return returns_grading.grade_line(
        db,
        c.actor_from(a),
        a.code,
        a.item,
        {"a": a.grade_a, "b": a.grade_b, "c": a.grade_c, "d": a.grade_d},
        a.at,
        reason=a.reason or "",
        contaminated=a.contaminated,
    ), 0


_returns_report = c.call_handler(
    returns_reports.yield_report,
    "period_start",
    "period_end",
    "as_of",
    "max_age_days",
    "centre",
    negative_key="backlog",
)


def register_returns(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "centre-add": (
                "add a returns processing centre",
                _centre_add,
                (
                    req("--code"),
                    req("--plant"),
                    req("--name"),
                    int_arg("--daily-capacity-pieces"),
                    req("--wash-rate"),
                    req("--repair-rate"),
                    req("--downgrade-rate"),
                    req("--disposal-rate"),
                ),
            ),
            "centre-list": (
                "list returns centres",
                lambda db, a: (
                    returns_centres.list_centres(db, a.plant, a.status, a.limit),
                    0,
                ),
                ("--plant", "--status", LIMIT),
            ),
            "centre-show": (
                "show one returns centre",
                lambda db, a: (returns_centres.get_centre(db, a.code), 0),
                ("code",),
            ),
            "centre-status": (
                "move a returns centre to a status",
                lambda db, a: (
                    returns_centres.set_centre_status(db, c.actor_from(a), a.code, a.status),
                    0,
                ),
                ("code", "status"),
            ),
            "intake-open": (
                "open a returns intake",
                _intake_open,
                (
                    req("--code"),
                    req("--centre"),
                    req("--source-kind"),
                    req("--received-at"),
                    int_arg("--declared-pieces"),
                    "--customer",
                    "--supplier",
                    "--delivery",
                    "--crossdock-shipment",
                ),
            ),
            "intake-list": (
                "list returns intakes",
                lambda db, a: (
                    returns_intakes.list_intakes(db, a.centre, a.status, a.limit),
                    0,
                ),
                ("--centre", "--status", LIMIT),
            ),
            "intake-show": (
                "show one returns intake",
                lambda db, a: (returns_intakes.get_intake(db, a.code), 0),
                ("code",),
            ),
            "intake-line": (
                "declare a received item line on an intake",
                lambda db, a: (
                    returns_intakes.add_line(db, c.actor_from(a), a.code, a.item, a.quantity),
                    0,
                ),
                ("code", req("--item"), int_arg("--quantity")),
            ),
            "intake-count": (
                "record the counted piece total",
                lambda db, a: (
                    returns_intakes.count_intake(
                        db, c.actor_from(a), a.code, a.counted_pieces, a.at
                    ),
                    0,
                ),
                ("code", int_arg("--counted-pieces"), req("--at")),
            ),
            "intake-grade": (
                "grade one line a/b/c/d in full",
                _intake_grade,
                (
                    "code",
                    req("--item"),
                    int_arg("--grade-a"),
                    int_arg("--grade-b"),
                    int_arg("--grade-c"),
                    int_arg("--grade-d"),
                    req("--at"),
                    "--reason",
                    c.flag("--contaminated"),
                ),
            ),
            "intake-route": (
                "route graded pieces to wash/repair/downgrade/disposal",
                lambda db, a: (
                    returns_grading.route_dispositions(
                        db, c.actor_from(a), a.code, a.stock_from, a.at
                    ),
                    0,
                ),
                ("code", req("--stock-from"), req("--at")),
            ),
            "disposition-complete": (
                "complete one routed disposition",
                lambda db, a: (
                    returns_grading.complete_disposition(
                        db, c.actor_from(a), a.code, a.destination_ref, a.at
                    ),
                    0,
                ),
                ("code", req("--destination-ref"), req("--at")),
            ),
            "intake-advance": (
                "close or cancel an intake",
                lambda db, a: (
                    returns_reports.advance_intake(
                        db, c.actor_from(a), a.code, a.action, a.at, a.reason or ""
                    ),
                    0,
                ),
                ("code", "action", req("--at"), "--reason"),
            ),
            "returns-report": (
                "grade yield, recovery and backlog (exit 1 on overdue backlog)",
                _returns_report,
                (
                    req("--period-start"),
                    req("--period-end"),
                    req("--as-of"),
                    int_arg("--max-age-days"),
                    "--centre",
                ),
            ),
        },
    )
