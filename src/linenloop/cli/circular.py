"""Circular command group: partners, lots, sorting.

Mass is entered and reported in integer grams, money as decimal
amounts stored as integer cents, ratios in basis points. Dates
decisions depend on are explicit flags; nothing reads the clock.
Sealing a lot is a second-person act, so the actor flag matters
there. Shipments, custody, output batches, EPR obligations,
claims, reports, scorecards and the overview live in
:mod:`linenloop.cli.circular_ops`, sharing this group. Exit 1 is
the negative answer there: a flagged discrepancy, a rejected
batch or claim, diversion below target, overdue EPR duties, a
partner below threshold, an overview that is not ready.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import circular_lots, circular_partners, circular_sorting
from linenloop.cli import common as c
from linenloop.cli.circular_ops import register_ops

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
pa, lo, so = circular_partners, circular_lots, circular_sorting


def register(groups: SubParsers) -> None:
    group = c.add_group(groups, "circular", "recycling partners, textile lots, EPR and claims")
    c.register_table(
        group,
        {
            "partner-add": (
                "register a recycling partner with capacity and certification",
                call(
                    pa.add_partner,
                    "code",
                    "name",
                    "process_kind",
                    "country_code",
                    "capacity_grams",
                    "capacity_start_on",
                    "capacity_end_on",
                    "certification_ref",
                    "certified_until_on",
                    actor=True,
                ),
                c.spec(
                    "code! name! process-kind! country-code! capacity-grams:int!",
                    "capacity-start-on! capacity-end-on! certification-ref!",
                    "certified-until-on!",
                ),
            ),
            "partner-fibre-add": (
                "accept one fibre at a partner, with a maximum share cap",
                call(pa.add_partner_fibre, "partner", "fibre_kind", "max_share_bps", actor=True),
                c.spec("partner! fibre-kind! max-share-bps:int=10000"),
            ),
            "partner-list": (
                "recycling partners by status and process kind",
                call(pa.list_partners, "status", "process_kind", "limit"),
                c.spec("status process-kind @limit"),
            ),
            "partner-show": (
                "one partner with accepted fibres and capacity utilisation",
                call(pa.partner_detail, "code"),
                c.spec("=code"),
            ),
            "partner-status": (
                "activate (dated), suspend, retire or reinstate a partner",
                call(pa.set_partner_status, "code", "status", actor=True, kw={"on": "on"}),
                c.spec("=code status! on:default="),
            ),
            "partner-capacity": (
                "renew partner capacity into a fresh period",
                call(
                    pa.renew_capacity,
                    "code",
                    "capacity_grams",
                    "capacity_start_on",
                    "capacity_end_on",
                    actor=True,
                ),
                c.spec("=code capacity-grams:int! capacity-start-on! capacity-end-on!"),
            ),
            "lot-add": (
                "book in an end-of-life textile lot in grams",
                call(
                    lo.add_lot,
                    "code",
                    "source",
                    "origin_code",
                    "received_on",
                    "total_grams",
                    "item_count",
                    actor=True,
                ),
                c.spec(
                    "code! source! origin-code! received-on! total-grams:int!",
                    "item-count:int!",
                ),
            ),
            "lot-fibre-add": (
                "declare one fibre share of a lot in basis points",
                call(lo.add_lot_fibre, "lot", "fibre_kind", "share_bps", actor=True),
                c.spec("lot! fibre-kind! share-bps:int!"),
            ),
            "lot-list": (
                "textile lots by status and source kind",
                call(lo.list_lots, "status", "source", "limit"),
                c.spec("status source @limit"),
            ),
            "lot-show": (
                "one lot with composition and exact per-fibre grams",
                call(lo.lot_detail, "code"),
                c.spec("=code"),
            ),
            "lot-seal": (
                "seal a lot composition summing to 10000 bps (second person)",
                call(lo.seal_lot, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "lot-close": (
                "close a sorted lot once every stream gram has landed",
                call(lo.close_lot, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "sorting-add": (
                "open a sorting run on a sealed lot",
                call(so.add_sorting_run, "code", "lot", "sorted_on", "operator_code", actor=True),
                c.spec("code! lot! sorted-on! operator-code!"),
            ),
            "sorting-outcome-add": (
                "record one stream outcome in grams for an open run",
                call(
                    so.add_outcome,
                    "run",
                    "outcome_kind",
                    "grams",
                    actor=True,
                    kw={"destination_code": "destination"},
                ),
                c.spec("run! outcome-kind! grams:int! destination:default="),
            ),
            "sorting-complete": (
                "complete a run reconciling to the lot total to the gram",
                call(so.complete_sorting, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "sorting-show": (
                "one sorting run with outcomes and remaining grams",
                call(so.sorting_detail, "code"),
                c.spec("=code"),
            ),
        },
    )
    register_ops(group)
