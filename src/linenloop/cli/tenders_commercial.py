"""Commercial-depth command groups beside ``tender``.

``price-experiment`` (guardrailed rate-card tests), ``margin``
(approval bands, discount authority, quote approvals), ``variation``
(contract variation orders) and ``abc`` (activity-based costing).
Registrations are tables; every rule lives in the domain modules.
Negative answers exit 1: results that are not adoptable yet, an
approval queue with exceptions waiting, variations due to apply, and
ABC reports that do not reconcile.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import margin_guardrails as guard
from linenloop import margin_quotes as quotes
from linenloop import price_experiment_results as pxr
from linenloop import price_experiments as px
from linenloop.cli import common as c
from linenloop.cli import tenders_abc
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted


def _money(value: str | None, field: str) -> int:
    return parse_cents(value, field) if value else 0


def _register_price_experiments(groups: SubParsers) -> None:
    group = c.add_group(groups, "price-experiment", "guardrailed price tests on rate cards")
    c.leaves(
        group,
        (
            "add",
            "register a guardrailed price experiment",
            lambda db, a: (
                px.create_price_experiment(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.control_card,
                    a.treatment_card,
                    _money(a.unit_cost, "unit cost"),
                    a.margin_floor_bps,
                    a.max_discount_bps,
                    a.item,
                    a.min_observations,
                    a.max_breaches,
                    a.max_revenue_drop_bps,
                    a.allocation_bps,
                ),
                0,
            ),
            (
                req("--code"),
                req("--control-card"),
                req("--treatment-card"),
                req("--unit-cost"),
                int_arg("--margin-floor-bps", 1500),
                int_arg("--max-discount-bps", 1000),
                "--item",
                int_arg("--min-observations", 5),
                int_arg("--max-breaches", 1),
                int_arg("--max-revenue-drop-bps", 500),
                int_arg("--allocation-bps", 5000),
            ),
        ),
        (
            "show",
            "show one price experiment",
            lambda db, a: (px.get_price_experiment(db, a.code), 0),
            ("code",),
        ),
        (
            "list",
            "list price experiments",
            lambda db, a: (px.list_price_experiments(db, a.status, a.limit), 0),
            ("--status", c.LIMIT_ARG),
        ),
        (
            "guardrails",
            "check treatment prices against floor and cap",
            lambda db, a: (
                (
                    row := px.guardrail_check(
                        db,
                        a.control_card,
                        a.treatment_card,
                        _money(a.unit_cost, "unit cost"),
                        a.margin_floor_bps,
                        a.max_discount_bps,
                        a.item,
                    )
                ),
                0 if row["passes"] else 1,
            ),
            (
                req("--control-card"),
                req("--treatment-card"),
                req("--unit-cost"),
                int_arg("--margin-floor-bps", 1500),
                int_arg("--max-discount-bps", 1000),
                "--item",
            ),
        ),
        (
            "start",
            "start a price experiment",
            lambda db, a: (
                px.set_price_experiment_status(db, c.actor_from(a), a.code, "running"),
                0,
            ),
            ("code",),
        ),
        (
            "stop",
            "stop a price experiment",
            lambda db, a: (
                px.set_price_experiment_status(db, c.actor_from(a), a.code, "stopped"),
                0,
            ),
            ("code",),
        ),
        (
            "assign",
            "assign a contract to its arm",
            lambda db, a: (px.assign_contract(db, c.actor_from(a), a.code, a.contract), 0),
            ("code", req("--contract")),
        ),
        (
            "observe",
            "record revenue/cost/pieces for an assigned contract",
            lambda db, a: (
                (
                    row := px.record_price_observation(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.contract,
                        _money(a.revenue, "revenue"),
                        _money(a.cost, "cost"),
                        a.pieces,
                        a.on,
                    )
                ),
                1 if row["breach"] else 0,
            ),
            (
                "code",
                req("--contract"),
                req("--revenue"),
                req("--cost"),
                int_arg("--pieces"),
                "--on",
            ),
        ),
        (
            "results",
            "treatment vs control (exit 1 unless adoption is supported)",
            lambda db, a: (
                (row := pxr.price_experiment_results(db, a.code)),
                0 if row["verdict"] == "adopt_supported" else 1,
            ),
            ("code",),
        ),
        (
            "observations",
            "list money observations for a price test",
            lambda db, a: (pxr.list_price_observations(db, a.code, a.variant, a.limit), 0),
            ("code", "--variant", c.LIMIT_ARG),
        ),
        (
            "decide",
            "decide adopt, reject or extend",
            lambda db, a: (pxr.decide_price_experiment(db, c.actor_from(a), a.code, a.decision), 0),
            ("code", req("--decision")),
        ),
    )


def _register_margin(groups: SubParsers) -> None:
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


def register(groups: SubParsers) -> None:
    _register_price_experiments(groups)
    _register_margin(groups)
    tenders_abc.register_variations(groups)
    tenders_abc.register_abc(groups)
