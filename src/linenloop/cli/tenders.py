"""Tender command group: opportunities, scoring, intel, pricing.

Registrations are tables; rules live in the domain modules. The
sibling :mod:`linenloop.cli.tenders_commercial` registers the
price-experiment, margin, variation and ABC groups. Negative answers
exit 1: a pipeline with overdue deadlines, a checklist not ready, a
win/loss report with outcomes closed without evidence.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import tender_intel, tender_pricing, tenders
from linenloop.cli import common as c
from linenloop.cli import tenders_commercial
from linenloop.money import parse_cents
from linenloop.tenders_common import parse_pairs

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted


def _money(value: str | None, field: str) -> int:
    return parse_cents(value, field) if value else 0


def _register_opportunities(groups: SubParsers) -> None:
    group = c.add_group(groups, "tender", "tender opportunities, bids and pricing")
    c.leaves(
        group,
        (
            "add",
            "add a tender opportunity",
            lambda db, a: (
                tenders.add_tender(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.title,
                    a.deadline,
                    a.customer,
                    a.prospect,
                    a.sector,
                    _money(a.annual_value, "annual value"),
                    a.pieces,
                    a.term_months,
                    a.incumbent,
                    a.source,
                    a.owner,
                ),
                0,
            ),
            (
                req("--code"),
                req("--title"),
                req("--deadline"),
                "--customer",
                dft("--prospect", ""),
                dft("--sector", "hotel"),
                "--annual-value",
                int_arg("--pieces", 0),
                int_arg("--term-months", 36),
                dft("--incumbent", ""),
                dft("--source", ""),
                dft("--owner", ""),
            ),
        ),
        ("show", "show one tender", lambda db, a: (tenders.get_tender(db, a.code), 0), ("code",)),
        (
            "list",
            "list tenders",
            lambda db, a: (tenders.list_tenders(db, a.status, a.sector, a.limit), 0),
            ("--status", "--sector", c.LIMIT_ARG),
        ),
        (
            "status",
            "move a tender to a status",
            lambda db, a: (
                tenders.set_tender_status(db, c.actor_from(a), a.code, a.status, a.on),
                0,
            ),
            ("code", req("--status"), "--on"),
        ),
        (
            "score",
            "score one bid/no-bid criterion",
            lambda db, a: (
                tenders.score_tender(
                    db, c.actor_from(a), a.code, a.criterion, a.weight_bps, a.score, a.rationale
                ),
                0,
            ),
            (
                "code",
                req("--criterion"),
                int_arg("--weight-bps"),
                int_arg("--score"),
                dft("--rationale", ""),
            ),
        ),
        (
            "assessment",
            "weighted bid/no-bid assessment (exit 1 if undecided)",
            lambda db, a: (
                (row := tenders.bid_assessment(db, a.code)),
                1 if row["recommendation"] == "undecided" else 0,
            ),
            ("code",),
        ),
        (
            "decide",
            "record the bid/no-bid decision",
            lambda db, a: (tenders.decide_bid(db, c.actor_from(a), a.code, a.decision), 0),
            ("code", req("--decision")),
        ),
        (
            "pipeline",
            "open tenders by deadline (exit 1 when any overdue)",
            lambda db, a: (
                (rows := tenders.tender_pipeline(db, a.as_of)),
                1 if any(r["overdue_deadline"] for r in rows) else 0,
            ),
            ("--as-of",),
        ),
    )
    _register_documents(group)
    _register_intel(group)
    _register_pricing(group)


def _register_documents(group: SubParsers) -> None:
    c.leaves(
        group,
        (
            "doc-add",
            "add a checklist document",
            lambda db, a: (
                tenders.add_document(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.doc,
                    a.name,
                    a.kind,
                    not a.optional,
                    a.owner,
                    a.due,
                ),
                0,
            ),
            (
                "code",
                req("--doc"),
                req("--name"),
                dft("--kind", "form"),
                c.flag("--optional"),
                dft("--owner", ""),
                "--due",
            ),
        ),
        (
            "doc-status",
            "move a checklist document",
            lambda db, a: (
                tenders.set_document_status(
                    db, c.actor_from(a), a.code, a.doc, a.status, a.on, a.note
                ),
                0,
            ),
            ("code", req("--doc"), req("--status"), "--on", dft("--note", "")),
        ),
        (
            "docs",
            "list checklist documents",
            lambda db, a: (tenders.list_documents(db, a.code), 0),
            ("code",),
        ),
        (
            "doc-standard",
            "seed the standard checklist documents",
            lambda db, a: (tenders.add_standard_documents(db, c.actor_from(a), a.code, a.due), 0),
            ("code", "--due"),
        ),
        (
            "checklist",
            "checklist readiness (exit 1 when not ready)",
            lambda db, a: (
                (row := tenders.checklist_summary(db, a.code, a.as_of)),
                0 if row["ready_to_submit"] else 1,
            ),
            ("code", "--as-of"),
        ),
    )


def _register_intel(group: SubParsers) -> None:
    c.leaves(
        group,
        (
            "competitor-add",
            "add a competitor",
            lambda db, a: (
                tender_intel.add_competitor(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.name,
                    a.strengths,
                    a.weaknesses,
                    a.typical_discount_bps,
                ),
                0,
            ),
            (
                req("--code"),
                req("--name"),
                dft("--strengths", ""),
                dft("--weaknesses", ""),
                int_arg("--typical-discount-bps", 0),
            ),
        ),
        (
            "competitors",
            "list competitors",
            lambda db, a: (tender_intel.list_competitors(db, a.status, a.limit), 0),
            ("--status", c.LIMIT_ARG),
        ),
        (
            "competitor-status",
            "activate or deactivate a competitor",
            lambda db, a: (
                tender_intel.set_competitor_status(db, c.actor_from(a), a.code, a.status),
                0,
            ),
            ("code", req("--status")),
        ),
        (
            "competitor-record",
            "one competitor's record against us",
            lambda db, a: (tender_intel.competitor_record(db, a.code), 0),
            ("code",),
        ),
        (
            "intel",
            "record competitor price intel",
            lambda db, a: (
                tender_intel.record_intel(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.competitor,
                    _money(a.price, "estimated price"),
                    a.confidence_bps,
                    a.source,
                    a.on,
                    a.note,
                ),
                0,
            ),
            (
                "code",
                req("--competitor"),
                req("--price"),
                int_arg("--confidence-bps", 5000),
                dft("--source", ""),
                "--on",
                dft("--note", ""),
            ),
        ),
        (
            "intel-list",
            "list competitor intel for a tender",
            lambda db, a: (tender_intel.list_intel(db, a.code), 0),
            ("code",),
        ),
        (
            "position",
            "our price against latest competitor intel",
            lambda db, a: (
                tender_intel.competitor_position(db, a.code, _money(a.our_price, "our price")),
                0,
            ),
            ("code", req("--our-price")),
        ),
        (
            "outcome",
            "record a tender outcome",
            lambda db, a: (
                tender_intel.record_outcome(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.outcome,
                    _money(a.our_price, "our price"),
                    _money(a.winning_price, "winning price"),
                    a.winner,
                    _money(a.annual_cost, "annual cost") if a.annual_cost else None,
                    a.reasons,
                    a.lessons,
                    a.on,
                ),
                0,
            ),
            (
                "code",
                req("--outcome"),
                "--our-price",
                "--winning-price",
                "--winner",
                "--annual-cost",
                dft("--reasons", ""),
                dft("--lessons", ""),
                "--on",
            ),
        ),
        (
            "outcome-show",
            "show a recorded outcome",
            lambda db, a: (tender_intel.get_outcome(db, a.code), 0),
            ("code",),
        ),
        (
            "intel-summary",
            "competitor intel across all tenders",
            lambda db, a: (tender_intel.intel_summary(db), 0),
            (),
        ),
        (
            "win-loss",
            "win/loss analysis (exit 1 when outcomes are missing)",
            lambda db, a: (
                (row := tender_intel.win_loss_analysis(db, a.period_start, a.period_end)),
                1 if row["closed_without_outcome"] else 0,
            ),
            c.PERIOD_ARGS,
        ),
    )


def _register_pricing(group: SubParsers) -> None:
    c.leaves(
        group,
        (
            "buildup-add",
            "start a price build-up",
            lambda db, a: (
                tender_pricing.create_buildup(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.tender,
                    a.contingency_bps,
                    a.target_margin_bps,
                    a.discount_bps,
                ),
                0,
            ),
            (
                req("--code"),
                req("--tender"),
                int_arg("--contingency-bps", 500),
                int_arg("--target-margin-bps", 2000),
                int_arg("--discount-bps", 0),
            ),
        ),
        (
            "buildup-show",
            "show a price build-up",
            lambda db, a: (tender_pricing.get_buildup(db, a.code), 0),
            ("code",),
        ),
        (
            "buildups",
            "list price build-ups",
            lambda db, a: (tender_pricing.list_buildups(db, a.tender, a.status, a.limit), 0),
            ("--tender", "--status", c.LIMIT_ARG),
        ),
        (
            "buildup-line",
            "add a cost-driver line",
            lambda db, a: (
                tender_pricing.add_cost_line(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.driver,
                    a.quantity,
                    _money(a.unit_cost, "unit cost"),
                    a.description,
                ),
                0,
            ),
            (
                "code",
                req("--driver"),
                int_arg("--quantity"),
                req("--unit-cost"),
                dft("--description", ""),
            ),
        ),
        (
            "buildup-line-remove",
            "remove a cost-driver line",
            lambda db, a: (
                tender_pricing.remove_cost_line(
                    db, c.actor_from(a), a.code, a.driver, a.description
                ),
                0,
            ),
            ("code", req("--driver"), dft("--description", "")),
        ),
        (
            "buildup-lines",
            "list cost-driver lines",
            lambda db, a: (tender_pricing.list_cost_lines(db, a.code), 0),
            ("code",),
        ),
        (
            "buildup-terms",
            "adjust contingency, margin or discount",
            lambda db, a: (
                tender_pricing.set_buildup_terms(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.contingency_bps if a.contingency_bps >= 0 else None,
                    a.target_margin_bps if a.target_margin_bps > -99999 else None,
                    a.discount_bps if a.discount_bps >= 0 else None,
                ),
                0,
            ),
            (
                "code",
                int_arg("--contingency-bps", -1),
                int_arg("--target-margin-bps", -99999),
                int_arg("--discount-bps", -1),
            ),
        ),
        (
            "buildup-finalise",
            "freeze a build-up as the tender price",
            lambda db, a: (tender_pricing.finalise_buildup(db, c.actor_from(a), a.code), 0),
            ("code",),
        ),
        (
            "buildup-summary",
            "build-up with driver shares and per-piece price",
            lambda db, a: (tender_pricing.buildup_summary(db, a.code), 0),
            ("code",),
        ),
        (
            "buildup-compare",
            "compare two price build-ups",
            lambda db, a: (tender_pricing.compare_buildups(db, a.code, a.other), 0),
            ("code", req("--other")),
        ),
        (
            "expiring",
            "tenders expiring soon (exit 1 when any)",
            lambda db, a: c.negative(tenders.expiring_tenders(db, a.within_days, a.as_of)),
            (int_arg("--within-days", 14), "--as-of"),
        ),
        (
            "buildup-sensitivity",
            "price/margin at candidate discounts (bps=0 list)",
            lambda db, a: (
                tender_pricing.price_sensitivity(
                    db, a.code, [value for _, value in parse_pairs(a.discounts, "discounts")]
                ),
                0,
            ),
            ("code", req("--discounts")),
        ),
    )


def register(groups: SubParsers) -> None:
    _register_opportunities(groups)
    tenders_commercial.register(groups)
