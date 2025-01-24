"""Commercial command groups: tax and escalation.

Deposits, statements, claims and credit live in
:mod:`linenloop.cli.commercial_money`. Registrations are tables;
rules live in the domain.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import commercial_reports, escalation, renewals, tax
from linenloop.cli import commercial_money
from linenloop.cli import common as c

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted


def _register_tax(groups: SubParsers) -> None:
    group = c.add_group(groups, "tax", "tax jurisdictions and rates")
    c.leaves(
        group,
        (
            "add-jurisdiction",
            "add a tax jurisdiction",
            lambda db, a: (tax.add_jurisdiction(db, c.actor_from(a), a.code, a.name, a.country), 0),
            (req("--code"), req("--name"), dft("--country", "")),
        ),
        (
            "set-rate",
            "set a rate effective from a date",
            lambda db, a: (
                tax.set_rate(db, c.actor_from(a), a.jurisdiction, a.rate_bps, a.effective_from),
                0,
            ),
            (req("--jurisdiction"), int_arg("--rate-bps"), req("--effective-from")),
        ),
        (
            "rates",
            "rate history for a jurisdiction",
            lambda db, a: (tax.list_rates(db, a.jurisdiction), 0),
            (req("--jurisdiction"),),
        ),
        (
            "assign-site",
            "assign a site to a jurisdiction from a date",
            lambda db, a: (
                tax.assign_site(
                    db, c.actor_from(a), a.customer, a.site, a.jurisdiction, a.effective_from
                ),
                0,
            ),
            (req("--customer"), req("--site"), req("--jurisdiction"), req("--effective-from")),
        ),
        (
            "site-rate",
            "rate applying to a site on a date",
            lambda db, a: (tax.site_rate_on(db, a.customer, a.site, a.on), 0),
            (req("--customer"), req("--site"), req("--on")),
        ),
    )
    c.list_leaf(group, "list jurisdictions", lambda db, a: (tax.list_jurisdictions(db), 0))
    c.period_leaf(
        group, "liability", "tax invoiced per jurisdiction", commercial_reports.tax_liability
    )


def _register_escalation(groups: SubParsers) -> None:
    group = c.add_group(groups, "escalation", "price indices, escalation, renewals")
    c.leaves(
        group,
        (
            "add-index",
            "add a price index",
            lambda db, a: (
                escalation.add_index(db, c.actor_from(a), a.code, a.name, a.publisher),
                0,
            ),
            (req("--code"), req("--name"), dft("--publisher", "")),
        ),
        (
            "record-value",
            "publish an index value for a period",
            lambda db, a: (
                escalation.record_index_value(
                    db, c.actor_from(a), a.index, a.period, a.value_milli
                ),
                0,
            ),
            (req("--index"), req("--period"), int_arg("--value-milli")),
        ),
        (
            "set-clause",
            "set a contract escalation clause",
            lambda db, a: (
                escalation.set_escalation_clause(
                    db, c.actor_from(a), a.contract, a.index, a.base_period, a.cap_bps, a.floor_bps
                ),
                0,
            ),
            (
                req("--contract"),
                req("--index"),
                req("--base-period"),
                int_arg("--cap-bps", 0),
                int_arg("--floor-bps", 0),
            ),
        ),
        (
            "apply",
            "apply escalation for a period",
            lambda db, a: (
                escalation.apply_escalation(db, c.actor_from(a), a.contract, a.period),
                0,
            ),
            (req("--contract"), req("--period")),
        ),
        (
            "history",
            "escalation events for a contract",
            lambda db, a: (escalation.escalation_history(db, a.contract), 0),
            (req("--contract"),),
        ),
        (
            "propose-renewal",
            "propose a contract renewal",
            lambda db, a: (
                renewals.propose_renewal(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.contract,
                    a.new_contract,
                    a.price_change_bps,
                    a.term_months,
                ),
                0,
            ),
            (
                req("--code"),
                req("--contract"),
                req("--new-contract"),
                int_arg("--price-change-bps", 0),
                int_arg("--term-months", 12),
            ),
        ),
        (
            "decide-renewal",
            "approve, reject or withdraw a renewal",
            lambda db, a: (
                renewals.decide_renewal(db, c.actor_from(a), a.code, a.decision, a.new_contract),
                0,
            ),
            ("code", req("--decision"), "--new-contract"),
        ),
        (
            "pipeline",
            "renewal pipeline by contract value",
            lambda db, a: (commercial_reports.renewal_pipeline(db, a.within_days), 0),
            (int_arg("--within-days", 180),),
        ),
        (
            "expiring",
            "contracts expiring soon (exit 1 when any lack a renewal)",
            lambda db, a: (
                (rows := renewals.expiring_contracts(db, a.within_days)),
                1 if any(not row["proposed_renewals"] for row in rows) else 0,
            ),
            (int_arg("--within-days", 90),),
        ),
    )
    c.list_leaf(
        group,
        "list renewals",
        lambda db, a: (renewals.list_renewals(db, a.status), 0),
        "--status",
    )


def register(groups: SubParsers) -> None:
    _register_tax(groups)
    _register_escalation(groups)
    commercial_money.register_deposits(groups)
    commercial_money.register_statements(groups)
    commercial_money.register_claims(groups)
    commercial_money.register_credit(groups)
