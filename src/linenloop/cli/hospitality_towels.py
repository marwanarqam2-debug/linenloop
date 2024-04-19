"""Towel leaves for the hospitality group.

Exit-1 negatives: a pool below minimum clean and a loss-rate
breach. Status moves take ``--to`` so one leaf carries the
programme state machine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import towel_counts, towel_exchanges, towel_points, towel_programmes, towel_reports
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
PERIOD = c.PERIOD_ARGS


_programme_create = c.call_handler(
    towel_programmes.create_programme,
    "code",
    "customer",
    "site",
    "plant",
    "name",
    "kind",
    "max_loss_bps",
    "expected_daily_issues",
    "exchange_cadence_days",
    "starts_on",
    actor=True,
    kw={"ends_on": "ends_on"},
)


_exchange = c.call_handler(
    towel_exchanges.record_exchange,
    "point",
    "item",
    "on",
    "clean_issued",
    "soiled_returned",
    "damaged_returned",
    "lost_reported",
    "guests_served",
    actor=True,
)


_balances = c.call_handler(towel_reports.pool_balances, "code", negative_key="below_min_items")


_loss = c.call_handler(
    towel_reports.loss_report, "period_start", "period_end", "programme", negative_key="breaches"
)


def _count_decide(db: Database, a: Args) -> Result:
    if a.decision not in ("approve", "reject"):
        raise ValidationError(f"decision must be approve or reject: {a.decision!r}")
    return towel_counts.decide_count(
        db, c.actor_from(a), a.code, a.decision == "approve", a.reason or ""
    ), 0


def register_into(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "towel-programme-create": (
                "create a spa/pool towel programme",
                _programme_create,
                (
                    "code",
                    req("--customer"),
                    req("--site"),
                    req("--plant"),
                    req("--name"),
                    req("--kind"),
                    int_arg("--max-loss-bps"),
                    int_arg("--expected-daily-issues"),
                    int_arg("--exchange-cadence-days"),
                    req("--starts-on"),
                    "--ends-on",
                ),
            ),
            "towel-pool-item": (
                "allocate or resize a towel pool item",
                lambda db, a: (
                    towel_programmes.set_pool_item(
                        db, c.actor_from(a), a.code, a.item, a.allocated_qty, a.min_clean
                    ),
                    0,
                ),
                ("code", req("--item"), int_arg("--allocated-qty"), int_arg("--min-clean")),
            ),
            "towel-programme-status": (
                "move a towel programme draft/active/paused/ended",
                lambda db, a: (
                    towel_programmes.set_programme_status(db, c.actor_from(a), a.code, a.to),
                    0,
                ),
                ("code", req("--to")),
            ),
            "towel-point-create": (
                "add a towel exchange point",
                lambda db, a: (
                    towel_points.add_exchange_point(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.programme,
                        a.name,
                        a.location,
                        a.capacity_pieces,
                        a.opened_on,
                    ),
                    0,
                ),
                (
                    "code",
                    req("--programme"),
                    req("--name"),
                    req("--location"),
                    int_arg("--capacity-pieces"),
                    req("--opened-on"),
                ),
            ),
            "towel-exchange": (
                "record a clean-for-soiled towel exchange",
                _exchange,
                (
                    req("--point"),
                    req("--item"),
                    req("--on"),
                    int_arg("--clean-issued"),
                    int_arg("--soiled-returned"),
                    int_arg("--damaged-returned"),
                    int_arg("--lost-reported"),
                    int_arg("--guests-served"),
                ),
            ),
            "towel-replenish": (
                "collect soiled, deliver washed, or add new towels",
                lambda db, a: (
                    towel_exchanges.replenish(
                        db, c.actor_from(a), a.code, a.item, a.kind, a.quantity, a.on
                    ),
                    0,
                ),
                ("code", req("--item"), req("--kind"), int_arg("--quantity"), req("--on")),
            ),
            "towel-balances": ("towel pool conservation and clean cover", _balances, ("code",)),
            "towel-loss": (
                "towel loss/damage rates against ceilings",
                _loss,
                (*PERIOD, "--programme"),
            ),
            "towel-count": (
                "count a towel pool against the book",
                lambda db, a: (
                    towel_counts.record_count(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.item,
                        a.on,
                        a.counted_clean,
                        a.counted_in_use,
                        a.counted_soiled,
                        a.reason or "",
                    ),
                    0,
                ),
                (
                    "code",
                    req("--item"),
                    req("--on"),
                    int_arg("--counted-clean"),
                    int_arg("--counted-in-use"),
                    int_arg("--counted-soiled"),
                    "--reason",
                ),
            ),
            "towel-count-decide": (
                "approve or reject a towel count (second person)",
                _count_decide,
                ("code", req("--decision"), "--reason"),
            ),
        },
    )
