"""Tender intel and pricing leaves, split from cli.tenders at the seam
between managing opportunities and pricing/intelligence on them."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import tender_documents, tender_intel, tender_pricing
from linenloop.cli import common as c
from linenloop.money import parse_cents
from linenloop.tenders_common import parse_pairs

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted


def money_arg(value: str | None, field: str) -> int:
    return parse_cents(value, field) if value else 0


def register_intel(group: SubParsers) -> None:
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
                    money_arg(a.price, "estimated price"),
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
                tender_intel.competitor_position(db, a.code, money_arg(a.our_price, "our price")),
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
                    money_arg(a.our_price, "our price"),
                    money_arg(a.winning_price, "winning price"),
                    a.winner,
                    money_arg(a.annual_cost, "annual cost") if a.annual_cost else None,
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


def register_pricing(group: SubParsers) -> None:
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
                    money_arg(a.unit_cost, "unit cost"),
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
            lambda db, a: c.negative(tender_documents.expiring_tenders(db, a.within_days, a.as_of)),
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
