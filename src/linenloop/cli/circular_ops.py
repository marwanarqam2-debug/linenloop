"""Circular operations leaves: shipments to claims and reports.

Shares the ``circular`` group registered in
:mod:`linenloop.cli.circular`. Money flags are decimal amounts
parsed exactly to integer cents -- transport cost on a shipment,
the per-kilogram EPR rate, the settlement payment. Exit 1 is the
negative answer: a receipt discrepancy beyond the note threshold,
a rejected output batch or claim, diversion below its target,
overdue EPR obligations, a partner scorecard below threshold, an
overview that is not ready. Receipt, batch and claim decisions
and EPR settlement are second-person acts, so the actor flag
matters on those leaves; every date is an explicit flag.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    circular_claims,
    circular_custody,
    circular_dispatch,
    circular_epr,
    circular_outputs,
    circular_overview,
    circular_reports,
    circular_scorecards,
    circular_shipments,
)
from linenloop.cli import common as c

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
sh, di, cu = circular_shipments, circular_dispatch, circular_custody
ou, ep, cl = circular_outputs, circular_epr, circular_claims
rp, sc, ov = circular_reports, circular_scorecards, circular_overview


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "shipment-add": (
                "promise one sorted stream to a partner inside capacity",
                call(
                    sh.add_shipment,
                    "code",
                    "lot",
                    "partner",
                    "stream_kind",
                    "grams",
                    "planned_on",
                    "due_on",
                    actor=True,
                    money_kw={"transport_cost_cents": ("transport_cost", "transport cost")},
                ),
                c.spec(
                    "code! lot! partner! stream-kind! grams:int! planned-on!",
                    "due-on! transport-cost:default=0",
                ),
            ),
            "shipment-show": (
                "one shipment with custody chain and discrepancy rate",
                call(sh.shipment_detail, "code"),
                c.spec("=code"),
            ),
            "shipment-dispatch": (
                "dispatch a planned shipment with custody and vehicle",
                call(di.dispatch_shipment, "code", "on", "vehicle_ref", actor=True),
                c.spec("=code on! vehicle-ref!"),
            ),
            "shipment-receive": (
                "record partner receipt in grams (second person, exit 1 if short)",
                call(
                    di.receive_shipment,
                    "code",
                    "on",
                    "received_grams",
                    actor=True,
                    kw={"discrepancy_note": "discrepancy_note"},
                    negative_key="discrepancy_flagged",
                ),
                c.spec("=code on! received-grams:int! discrepancy-note:default="),
            ),
            "shipment-abandon": (
                "cancel a planned shipment or record a partner rejection",
                call(di.abandon_shipment, "code", "reason", actor=True),
                c.spec("=code reason!"),
            ),
            "custody-add": (
                "append the next chain-of-custody handover under seal",
                call(
                    cu.add_handover,
                    "shipment",
                    "from_party",
                    "to_party",
                    "handed_on",
                    "grams",
                    "seal_ref",
                    actor=True,
                ),
                c.spec(
                    "shipment! from-party! to-party! handed-on! grams:int!",
                    "seal-ref!",
                ),
            ),
            "custody-list": (
                "the full custody chain for one shipment in sequence",
                call(cu.list_handovers, "shipment"),
                c.spec("shipment!"),
            ),
            "output-add": (
                "record a fibre-to-fibre output batch net of contamination",
                call(
                    ou.add_output_batch,
                    "code",
                    "shipment",
                    "fibre_kind",
                    "produced_on",
                    "input_grams",
                    "gross_grams",
                    "contamination_grams",
                    "evidence_ref",
                    actor=True,
                ),
                c.spec(
                    "code! shipment! fibre-kind! produced-on! input-grams:int!",
                    "gross-grams:int! contamination-grams:int! evidence-ref!",
                ),
            ),
            "output-decide": (
                "verify or reject an output batch (second person, exit 1 if rejected)",
                call(
                    ou.decide_output_batch,
                    "code",
                    "decision",
                    "on",
                    actor=True,
                    kw={"reason": "reason"},
                    negative_key="rejected",
                ),
                c.spec("=code decision! on! reason:default="),
            ),
            "output-show": (
                "one output batch with claim drawdown against net grams",
                call(ou.output_detail, "code"),
                c.spec("=code"),
            ),
            "epr-add": (
                "open an EPR obligation for a market, category and period",
                call(
                    ep.add_obligation,
                    "code",
                    "market_code",
                    "category_name",
                    "period_start_on",
                    "period_end_on",
                    actor=True,
                    money_kw={"rate_cents_per_kg": ("rate_per_kg", "rate per kg")},
                    kw={"recycled_share_bps": "recycled_share_bps"},
                ),
                c.spec(
                    "code! market-code! category-name! period-start-on!",
                    "period-end-on! rate-per-kg! recycled-share-bps:int=0",
                ),
            ),
            "epr-placement-add": (
                "record placed-on-market grams and re-accrue the exact fee",
                call(
                    ep.add_placement,
                    "obligation",
                    "placed_on",
                    "grams",
                    "reference",
                    actor=True,
                ),
                c.spec("obligation! placed-on! grams:int! reference!"),
            ),
            "epr-accrue": (
                "freeze an open obligation fee for settlement",
                call(ep.accrue_obligation, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "epr-settle": (
                "settle an accrued obligation exactly (second person)",
                call(
                    ep.settle_obligation,
                    "code",
                    "on",
                    "paid",
                    "settlement_ref",
                    actor=True,
                    money=("paid",),
                ),
                c.spec("=code on! paid! settlement-ref!"),
            ),
            "epr-show": (
                "one EPR obligation with placements and outstanding fee",
                call(ep.obligation_detail, "code"),
                c.spec("=code"),
            ),
            "claim-add": (
                "draft a recycled-content claim against verified output",
                call(
                    cl.add_claim,
                    "code",
                    "output_batch",
                    "claim_kind",
                    "product_ref",
                    "period_start_on",
                    "period_end_on",
                    "product_grams",
                    "claimed_grams",
                    "evidence_ref",
                    actor=True,
                ),
                c.spec(
                    "code! output-batch! claim-kind! product-ref!",
                    "period-start-on! period-end-on! product-grams:int!",
                    "claimed-grams:int! evidence-ref!",
                ),
            ),
            "claim-decide": (
                "verify or reject a claim (second person, exit 1 if rejected)",
                call(
                    cl.decide_claim,
                    "code",
                    "decision",
                    "on",
                    actor=True,
                    kw={"reason": "reason"},
                    negative_key="rejected",
                ),
                c.spec("=code decision! on! reason:default="),
            ),
            "claim-publish": (
                "publish a verified claim on an explicit date",
                call(cl.publish_claim, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "claim-show": (
                "one claim with the batch drawdown it sits inside",
                call(cl.claim_detail, "code"),
                c.spec("=code"),
            ),
            "report-diversion": (
                "stream grams and diversion rate (exit 1 below target)",
                call(
                    rp.diversion_report,
                    "period_start_on",
                    "period_end_on",
                    "target_bps",
                    negative_key="below_target",
                ),
                c.spec("period-start-on! period-end-on! target-bps:int=9000"),
            ),
            "report-circularity": (
                "verified output and claims against placed-on-market grams",
                call(rp.circularity_report, "period_start_on", "period_end_on"),
                c.spec("period-start-on! period-end-on!"),
            ),
            "report-epr": (
                "EPR duties by market and category (exit 1 when overdue)",
                call(
                    rp.epr_report,
                    "as_of",
                    negative_key="has_overdue",
                    kw={"market_code": "market", "category_name": "category"},
                ),
                c.spec("as-of! market category"),
            ),
            "scorecard": (
                "partner yield, on-time and accuracy score (exit 1 below threshold)",
                call(
                    sc.partner_scorecard,
                    "partner",
                    "period_start_on",
                    "period_end_on",
                    "threshold_bps",
                    negative_key="below_threshold",
                ),
                c.spec("partner! period-start-on! period-end-on! threshold-bps:int=7000"),
            ),
            "overview": (
                "circular readiness digest (exit 1 when not ready)",
                call(
                    ov.circular_overview,
                    "as_of",
                    "window_days",
                    negative_unless_key="ready",
                ),
                c.spec("as-of! window-days:int=30"),
            ),
        },
    )
