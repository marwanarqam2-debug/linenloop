"""The ``margin`` command group: bands, authority, quote approvals.

Split out of :mod:`linenloop.cli.tenders_commercial` (round CA), which
keeps price experiments and the group registration order. ``_money``
lives here because both modules parse optional money arguments the
same way; tenders_commercial imports it rather than duplicating the
empty-means-zero convention. Registrations are tables; every rule
lives in the domain modules. Negative answers exit 1: an approval
queue with exceptions waiting, stale quotes, uncovered bands.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import margin_guardrails as guard
from linenloop import margin_quotes as quotes
from linenloop.cli import common as c
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted

__all__ = ["register_margin"]


def _money(value: str | None, field: str) -> int:
    return parse_cents(value, field) if value else 0


def register_margin(groups: SubParsers) -> None:
    group = c.add_group(groups, "margin", "margin bands, discount authority, quote approvals")
    c.leaves(
        group,
        (
            "band-add",
            "add a margin approval band",
            lambda db, a: (
                guard.add_margin_band(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.name,
                    a.min_margin_bps,
                    a.max_margin_bps,
                    a.approver_role,
                    a.max_discount_bps,
                    a.requires_second,
                ),
                0,
            ),
            (
                req("--code"),
                req("--name"),
                int_arg("--min-margin-bps"),
                int_arg("--max-margin-bps"),
                req("--approver-role"),
                int_arg("--max-discount-bps", 0),
                c.flag("--requires-second"),
            ),
        ),
        (
            "bands",
            "list margin bands",
            lambda db, a: (guard.list_margin_bands(db, a.status, a.limit), 0),
            ("--status", c.LIMIT_ARG),
        ),
        (
            "band-retire",
            "retire a margin band",
            lambda db, a: (guard.retire_margin_band(db, c.actor_from(a), a.code), 0),
            ("code",),
        ),
        (
            "authority-set",
            "set a role's discount authority",
            lambda db, a: (
                guard.set_discount_authority(
                    db,
                    c.actor_from(a),
                    a.role,
                    a.max_discount_bps,
                    _money(a.max_value, "maximum value"),
                    a.min_margin_bps,
                ),
                0,
            ),
            (
                req("--role"),
                int_arg("--max-discount-bps"),
                "--max-value",
                int_arg("--min-margin-bps", 0),
            ),
        ),
        (
            "authorities",
            "list the discount authority matrix",
            lambda db, a: (guard.list_discount_authorities(db), 0),
            (),
        ),
        (
            "evaluate",
            "evaluate a quote against the guardrails (exit 1 if exception)",
            lambda db, a: (
                (
                    row := quotes.evaluate_quote(
                        db,
                        _money(a.revenue, "revenue"),
                        _money(a.cost, "cost"),
                        a.discount_bps,
                        a.requester_role,
                    )
                ),
                1 if row["exception_required"] else 0,
            ),
            (
                req("--revenue"),
                req("--cost"),
                int_arg("--discount-bps", 0),
                dft("--requester-role", "rep"),
            ),
        ),
        (
            "quote-request",
            "request quote approval",
            lambda db, a: (
                (
                    row := quotes.request_quote_approval(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.subject_kind,
                        a.subject,
                        _money(a.revenue, "revenue"),
                        _money(a.cost, "cost"),
                        a.discount_bps,
                        a.requester_role,
                        a.customer,
                    )
                ),
                1 if row["exception_required"] else 0,
            ),
            (
                req("--code"),
                req("--subject-kind"),
                req("--subject"),
                req("--revenue"),
                req("--cost"),
                int_arg("--discount-bps", 0),
                dft("--requester-role", "rep"),
                "--customer",
            ),
        ),
        (
            "quote-show",
            "show one quote approval",
            lambda db, a: (quotes.get_quote_approval(db, a.code), 0),
            ("code",),
        ),
        (
            "quotes",
            "list quote approvals",
            lambda db, a: (quotes.list_quote_approvals(db, a.status, a.limit), 0),
            ("--status", c.LIMIT_ARG),
        ),
        (
            "quote-approve",
            "approve a quote (exceptions need a second approver)",
            lambda db, a: (quotes.approve_quote(db, c.actor_from(a), a.code, a.role, a.note), 0),
            ("code", req("--role"), dft("--note", "")),
        ),
        (
            "quote-reject",
            "reject a quote",
            lambda db, a: (quotes.reject_quote(db, c.actor_from(a), a.code, a.note), 0),
            ("code", dft("--note", "")),
        ),
        (
            "queue",
            "approval queue (exit 1 when exceptions wait)",
            lambda db, a: (
                (rows := quotes.approval_queue(db)),
                1 if any(r["exception_required"] for r in rows) else 0,
            ),
            (),
        ),
        (
            "stale",
            "pending quotes older than N days (exit 1 when any)",
            lambda db, a: c.negative(quotes.stale_quotes(db, a.older_than_days)),
            (int_arg("--older-than-days", 14),),
        ),
        (
            "band-gaps",
            "margin ranges no active band covers (exit 1 when any)",
            lambda db, a: c.negative(quotes.band_coverage_gaps(db)),
            (),
        ),
        (
            "summary",
            "guardrail coverage and quote outcomes",
            lambda db, a: (quotes.guardrail_summary(db), 0),
            (),
        ),
    )
