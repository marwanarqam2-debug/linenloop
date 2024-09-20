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
                c.spec(
                    "=code customer! site! plant! name! kind! max-loss-bps:int!",
                    "expected-daily-issues:int! exchange-cadence-days:int! starts-on!",
                    "ends-on",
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
                c.spec("=code item! allocated-qty:int! min-clean:int!"),
            ),
            "towel-programme-status": (
                "move a towel programme draft/active/paused/ended",
                lambda db, a: (
                    towel_programmes.set_programme_status(db, c.actor_from(a), a.code, a.to),
                    0,
                ),
                c.spec("=code to!"),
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
                c.spec("=code programme! name! location! capacity-pieces:int! opened-on!"),
            ),
            "towel-exchange": (
                "record a clean-for-soiled towel exchange",
                _exchange,
                c.spec(
                    "point! item! on! clean-issued:int! soiled-returned:int!",
                    "damaged-returned:int! lost-reported:int! guests-served:int!",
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
                c.spec("=code item! kind! quantity:int! on!"),
            ),
            "towel-balances": (
                "towel pool conservation and clean cover",
                _balances,
                c.spec("=code"),
            ),
            "towel-loss": (
                "towel loss/damage rates against ceilings",
                _loss,
                c.spec("@period programme"),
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
                c.spec(
                    "=code item! on! counted-clean:int! counted-in-use:int!",
                    "counted-soiled:int! reason",
                ),
            ),
            "towel-count-decide": (
                "approve or reject a towel count (second person)",
                _count_decide,
                c.spec("=code decision! reason"),
            ),
        },
    )
