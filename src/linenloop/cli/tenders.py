"""Tender command group: opportunities, scoring, intel, pricing.

Registrations are tables; rules live in the domain modules. The
sibling :mod:`linenloop.cli.tenders_commercial` registers the
price-experiment, margin, variation and ABC groups. Negative answers
exit 1: a pipeline with overdue deadlines, a checklist not ready, a
win/loss report with outcomes closed without evidence.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import tender_documents, tenders
from linenloop.cli import common as c
from linenloop.cli import tenders_commercial, tenders_pricing

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted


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
                    tenders_pricing.money_arg(a.annual_value, "annual value"),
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
    tenders_pricing.register_intel(group)
    tenders_pricing.register_pricing(group)


def _register_documents(group: SubParsers) -> None:
    c.leaves(
        group,
        (
            "doc-add",
            "add a checklist document",
            lambda db, a: (
                tender_documents.add_document(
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
                tender_documents.set_document_status(
                    db, c.actor_from(a), a.code, a.doc, a.status, a.on, a.note
                ),
                0,
            ),
            ("code", req("--doc"), req("--status"), "--on", dft("--note", "")),
        ),
        (
            "docs",
            "list checklist documents",
            lambda db, a: (tender_documents.list_documents(db, a.code), 0),
            ("code",),
        ),
        (
            "doc-standard",
            "seed the standard checklist documents",
            lambda db, a: (
                tender_documents.add_standard_documents(db, c.actor_from(a), a.code, a.due),
                0,
            ),
            ("code", "--due"),
        ),
        (
            "checklist",
            "checklist readiness (exit 1 when not ready)",
            lambda db, a: (
                (row := tender_documents.checklist_summary(db, a.code, a.as_of)),
                0 if row["ready_to_submit"] else 1,
            ),
            ("code", "--as-of"),
        ),
    )


def register(groups: SubParsers) -> None:
    _register_opportunities(groups)
    tenders_commercial.register(groups)
