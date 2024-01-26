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


def _programme_create(db: Database, a: Args) -> Result:
    return towel_programmes.create_programme(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.site,
        a.plant,
        a.name,
        a.kind,
        a.max_loss_bps,
        a.expected_daily_issues,
        a.exchange_cadence_days,
        a.starts_on,
        ends_on=a.ends_on,
    ), 0


def _exchange(db: Database, a: Args) -> Result:
    return towel_exchanges.record_exchange(
        db,
        c.actor_from(a),
        a.point,
        a.item,
        a.on,
        a.clean_issued,
        a.soiled_returned,
        a.damaged_returned,
        a.lost_reported,
        a.guests_served,
    ), 0


def _balances(db: Database, a: Args) -> Result:
    result = towel_reports.pool_balances(db, a.code)
    return result, 1 if result["below_min_items"] else 0


def _loss(db: Database, a: Args) -> Result:
    result = towel_reports.loss_report(db, a.period_start, a.period_end, a.programme)
    return result, 1 if result["breaches"] else 0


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
