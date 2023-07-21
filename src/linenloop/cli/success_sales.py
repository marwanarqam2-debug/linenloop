"""Customer-success growth command groups: whitespace, qbr, reference.

Split from :mod:`linenloop.cli.success` so neither CLI module grows
past the size where a reader can hold it; ``success.register``
registers both halves. Exit 1 is the negative answer: whitespace
found, ineligible or fatigued references.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import qbr_packs, reference_visits, references, whitespace
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


# --- whitespace ------------------------------------------------------------


def _gaps(db: Database, a: Args) -> Result:
    result = whitespace.customer_gaps(db, a.customer, a.min_adoption_bps)
    return result, 1 if result["gaps"] else 0


def _register_whitespace(groups: SubParsers) -> None:
    g = c.add_group(groups, "whitespace", "upsell/cross-sell gaps versus peer customers")
    c.register_table(
        g,
        {
            "gaps": (
                "service gaps for one customer (exit 1 when gaps exist)",
                _gaps,
                (req("--customer"), int_arg("--min-adoption-bps", 3000)),
            ),
            "matrix": (
                "customers x categories whitespace matrix",
                lambda db, a: (whitespace.whitespace_matrix(db, a.kind, a.min_adoption_bps), 0),
                ("--kind", int_arg("--min-adoption-bps", 3000)),
            ),
            "adoption": (
                "category adoption across active customers",
                lambda db, a: (whitespace.category_adoption(db, a.kind), 0),
                ("--kind",),
            ),
            "opportunities": (
                "ranked gaps across customers (exit 1 when any)",
                lambda db, a: c.negative(
                    whitespace.top_opportunities(db, a.kind, a.limit, a.min_adoption_bps)
                ),
                ("--kind", int_arg("--limit", 20), int_arg("--min-adoption-bps", 3000)),
            ),
        },
    )


# --- qbr -------------------------------------------------------------------


def _register_qbr(groups: SubParsers) -> None:
    g = c.add_group(groups, "qbr", "quarterly business review packs")
    c.register_table(
        g,
        {
            "preview": (
                "assemble and render a pack without storing it",
                lambda db, a: (qbr_packs.preview_qbr(db, a.customer, a.quarter, a.format), 0),
                (req("--customer"), req("--quarter"), dft("--format", "text")),
            ),
            "generate": (
                "generate and store a QBR pack",
                lambda db, a: (
                    qbr_packs.generate_qbr(
                        db, c.actor_from(a), a.code, a.customer, a.quarter, a.format
                    ),
                    0,
                ),
                (req("--code"), req("--customer"), req("--quarter"), dft("--format", "text")),
            ),
            "generate-all": (
                "generate a quarter pack for every active customer",
                lambda db, a: (
                    qbr_packs.generate_all(
                        db, c.actor_from(a), a.code_prefix, a.quarter, a.format, a.kind
                    ),
                    0,
                ),
                (req("--code-prefix"), req("--quarter"), dft("--format", "text"), "--kind"),
            ),
            "show": (
                "show a stored QBR pack with its content",
                lambda db, a: (qbr_packs.get_pack(db, a.code), 0),
                ("code",),
            ),
            "list": (
                "list stored QBR packs",
                lambda db, a: (qbr_packs.list_packs(db, a.customer, a.quarter, a.limit), 0),
                ("--customer", "--quarter", LIMIT),
            ),
        },
    )


# --- reference -------------------------------------------------------------


def _reference_add(db: Database, a: Args) -> Result:
    return references.add_reference(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.consent,
        a.consent_on,
        a.consent_expires,
        a.max_visits,
        a.cooldown_days,
        a.contact or "",
        a.notes or "",
    ), 0


def _eligibility(db: Database, a: Args) -> Result:
    result = references.eligibility(db, a.code, a.on)
    return result, 0 if result["eligible"] else 1


def _visit_request(db: Database, a: Args) -> Result:
    return reference_visits.request_visit(
        db,
        c.actor_from(a),
        a.code,
        a.reference,
        a.requested_on,
        a.prospect_customer,
        a.prospect_name or "",
        a.visitors,
    ), 0


def _visit_complete(db: Database, a: Args) -> Result:
    return reference_visits.complete_visit(
        db,
        c.actor_from(a),
        a.code,
        a.feedback_score or None,
        a.feedback or "",
        a.outcome or "",
        a.on,
    ), 0


def _register_reference(groups: SubParsers) -> None:
    g = c.add_group(groups, "reference", "reference customers, consent and site visits")
    c.register_table(
        g,
        {
            "add": (
                "add a reference customer",
                _reference_add,
                (
                    req("--code"),
                    req("--customer"),
                    dft("--consent", "pending"),
                    "--consent-on",
                    "--consent-expires",
                    int_arg("--max-visits", 2),
                    int_arg("--cooldown-days", 30),
                    "--contact",
                    "--notes",
                ),
            ),
            "show": (
                "show a reference with usage counts",
                lambda db, a: (references.get_reference(db, a.code), 0),
                ("code",),
            ),
            "list": (
                "list reference customers",
                lambda db, a: (references.list_references(db, a.consent, a.status, a.limit), 0),
                ("--consent", "--status", LIMIT),
            ),
            "consent": (
                "move consent status",
                lambda db, a: (
                    references.set_consent(
                        db, c.actor_from(a), a.code, a.status, a.consent_on, a.consent_expires
                    ),
                    0,
                ),
                ("code", req("--status"), "--consent-on", "--consent-expires"),
            ),
            "pause": (
                "pause a reference",
                c.status_handler(references.set_reference_status, "paused"),
                ("code",),
            ),
            "resume": (
                "resume a reference",
                c.status_handler(references.set_reference_status, "active"),
                ("code",),
            ),
            "eligibility": (
                "can this reference host a visit (exit 1 when not)",
                _eligibility,
                ("code", "--on"),
            ),
            "fatigue": (
                "fatigue and consent-expiry report (exit 1 when flagged)",
                lambda db, a: c.negative(references.fatigue_report(db, a.as_of, a.within_days)),
                ("--as-of", int_arg("--within-days", 60)),
            ),
            "visit-request": (
                "request a site visit (consent + fatigue checked)",
                _visit_request,
                (
                    req("--code"),
                    req("--reference"),
                    "--requested-on",
                    "--prospect-customer",
                    "--prospect-name",
                    int_arg("--visitors", 1),
                ),
            ),
            "visit-schedule": (
                "schedule a requested visit",
                lambda db, a: (
                    reference_visits.schedule_visit(db, c.actor_from(a), a.code, a.on),
                    0,
                ),
                ("code", req("--on")),
            ),
            "visit-complete": (
                "complete a visit with feedback and outcome",
                _visit_complete,
                ("code", int_arg("--feedback-score", 0), "--feedback", "--outcome", "--on"),
            ),
            "visit-cancel": (
                "cancel a visit",
                c.status_handler(reference_visits.set_visit_status, "cancelled"),
                ("code",),
            ),
            "visit-decline": (
                "decline a visit request",
                c.status_handler(reference_visits.set_visit_status, "declined"),
                ("code",),
            ),
            "visit-show": (
                "show a visit",
                lambda db, a: (reference_visits.get_visit(db, a.code), 0),
                ("code",),
            ),
            "visit-list": (
                "list visits",
                lambda db, a: (reference_visits.list_visits(db, a.reference, a.status, a.limit), 0),
                ("--reference", "--status", LIMIT),
            ),
            "feedback": (
                "feedback summary per reference",
                lambda db, a: (reference_visits.feedback_summary(db, a.reference), 0),
                ("--reference",),
            ),
        },
    )


def register_groups(groups: SubParsers) -> None:
    _register_whitespace(groups)
    _register_qbr(groups)
    _register_reference(groups)
