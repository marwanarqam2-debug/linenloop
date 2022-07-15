"""Commercial command groups: tax, escalation, deposits, statements,
claims and credit."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    claims,
    commercial_reports,
    credit,
    deposits,
    escalation,
    profitability,
    statements,
    tax,
)
from linenloop.cli import common as c
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _register_tax(groups: SubParsers) -> None:
    group = c.add_group(groups, "tax", "tax jurisdictions and rates")
    c.leaf(
        group,
        "add-jurisdiction",
        "add a tax jurisdiction",
        lambda db, a: (tax.add_jurisdiction(db, c.actor_from(a), a.code, a.name, a.country), 0),
        c.required("--code"),
        c.required("--name"),
        c.defaulted("--country", ""),
    )
    c.list_leaf(group, "list jurisdictions", lambda db, a: (tax.list_jurisdictions(db), 0))
    c.leaf(
        group,
        "set-rate",
        "set a rate effective from a date",
        lambda db, a: (
            tax.set_rate(db, c.actor_from(a), a.jurisdiction, a.rate_bps, a.effective_from),
            0,
        ),
        c.required("--jurisdiction"),
        c.integer("--rate-bps"),
        c.required("--effective-from"),
    )
    c.leaf(
        group,
        "rates",
        "rate history for a jurisdiction",
        lambda db, a: (tax.list_rates(db, a.jurisdiction), 0),
        c.required("--jurisdiction"),
    )
    c.leaf(
        group,
        "assign-site",
        "assign a site to a jurisdiction from a date",
        lambda db, a: (
            tax.assign_site(
                db, c.actor_from(a), a.customer, a.site, a.jurisdiction, a.effective_from
            ),
            0,
        ),
        c.required("--customer"),
        c.required("--site"),
        c.required("--jurisdiction"),
        c.required("--effective-from"),
    )
    c.period_leaf(
        group, "liability", "tax invoiced per jurisdiction", commercial_reports.tax_liability
    )
    c.leaf(
        group,
        "site-rate",
        "rate applying to a site on a date",
        lambda db, a: (tax.site_rate_on(db, a.customer, a.site, a.on), 0),
        c.required("--customer"),
        c.required("--site"),
        c.required("--on"),
    )


def _register_escalation(groups: SubParsers) -> None:
    group = c.add_group(groups, "escalation", "price indices, escalation, renewals")
    c.leaf(
        group,
        "add-index",
        "add a price index",
        lambda db, a: (escalation.add_index(db, c.actor_from(a), a.code, a.name, a.publisher), 0),
        c.required("--code"),
        c.required("--name"),
        c.defaulted("--publisher", ""),
    )
    c.leaf(
        group,
        "record-value",
        "publish an index value for a period",
        lambda db, a: (
            escalation.record_index_value(db, c.actor_from(a), a.index, a.period, a.value_milli),
            0,
        ),
        c.required("--index"),
        c.required("--period"),
        c.integer("--value-milli"),
    )
    c.leaf(
        group,
        "set-clause",
        "set a contract escalation clause",
        lambda db, a: (
            escalation.set_escalation_clause(
                db, c.actor_from(a), a.contract, a.index, a.base_period, a.cap_bps, a.floor_bps
            ),
            0,
        ),
        c.required("--contract"),
        c.required("--index"),
        c.required("--base-period"),
        c.integer("--cap-bps", 0),
        c.integer("--floor-bps", 0),
    )
    c.leaf(
        group,
        "apply",
        "apply escalation for a period",
        lambda db, a: (escalation.apply_escalation(db, c.actor_from(a), a.contract, a.period), 0),
        c.required("--contract"),
        c.required("--period"),
    )
    c.leaf(
        group,
        "history",
        "escalation events for a contract",
        lambda db, a: (escalation.escalation_history(db, a.contract), 0),
        c.required("--contract"),
    )
    c.leaf(
        group,
        "propose-renewal",
        "propose a contract renewal",
        lambda db, a: (
            escalation.propose_renewal(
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
        c.required("--code"),
        c.required("--contract"),
        c.required("--new-contract"),
        c.integer("--price-change-bps", 0),
        c.integer("--term-months", 12),
    )
    c.list_leaf(
        group,
        "list renewals",
        lambda db, a: (escalation.list_renewals(db, a.status), 0),
        "--status",
    )
    c.leaf(
        group,
        "decide-renewal",
        "approve, reject or withdraw a renewal",
        lambda db, a: (
            escalation.decide_renewal(db, c.actor_from(a), a.code, a.decision, a.new_contract),
            0,
        ),
        "code",
        c.required("--decision"),
        "--new-contract",
    )
    c.leaf(
        group,
        "pipeline",
        "renewal pipeline by contract value",
        lambda db, a: (commercial_reports.renewal_pipeline(db, a.within_days), 0),
        c.integer("--within-days", 180),
    )
    c.leaf(
        group,
        "expiring",
        "contracts expiring soon (exit 1 when any lack a renewal)",
        lambda db, a: (
            (rows := escalation.expiring_contracts(db, a.within_days)),
            1 if any(not row["proposed_renewals"] for row in rows) else 0,
        ),
        c.integer("--within-days", 90),
    )


def _register_deposits(groups: SubParsers) -> None:
    group = c.add_group(groups, "deposit", "deposits and bonds held")
    c.leaf(
        group,
        "receive",
        "receive a deposit",
        lambda db, a: (
            deposits.receive_deposit(
                db,
                c.actor_from(a),
                a.code,
                a.customer,
                parse_cents(a.amount),
                a.received_on,
                contract_code=a.contract,
                method=a.method,
            ),
            0,
        ),
        c.required("--code"),
        c.required("--customer"),
        c.required("--amount"),
        c.required("--received-on"),
        "--contract",
        c.defaulted("--method", "bank"),
    )
    c.list_leaf(
        group,
        "list deposits",
        lambda db, a: (deposits.list_deposits(db, a.customer, a.status, a.limit), 0),
        "--customer",
        "--status",
    )
    c.show_leaf(group, "deposit", deposits.get_deposit)
    c.leaf(
        group,
        "apply",
        "apply held money to an invoice",
        lambda db, a: (
            deposits.apply_deposit(
                db, c.actor_from(a), a.code, a.invoice, parse_cents(a.amount), a.on
            ),
            0,
        ),
        "code",
        c.required("--invoice"),
        c.required("--amount"),
        c.required("--on"),
    )
    c.leaf(
        group,
        "refund",
        "refund held money",
        lambda db, a: (
            deposits.refund_deposit(db, c.actor_from(a), a.code, parse_cents(a.amount), a.on),
            0,
        ),
        "code",
        c.required("--amount"),
        c.required("--on"),
    )
    c.leaf(
        group,
        "forfeit",
        "forfeit held money (second-person approval)",
        lambda db, a: (
            deposits.forfeit_deposit(
                db, c.actor_from(a), a.code, parse_cents(a.amount), a.on, a.approved_by
            ),
            0,
        ),
        "code",
        c.required("--amount"),
        c.required("--on"),
        c.required("--approved-by"),
    )
    c.leaf(
        group,
        "ageing",
        "held deposits by age bucket",
        lambda db, a: (commercial_reports.deposit_ageing(db, a.as_of), 0),
        "--as-of",
    )
    c.leaf(
        group,
        "position",
        "held liability per customer",
        lambda db, a: (deposits.deposit_position(db, a.customer), 0),
        "--customer",
    )


def _register_statements(groups: SubParsers) -> None:
    group = c.add_group(groups, "statement", "customer statement runs")
    c.leaf(
        group,
        "generate",
        "generate a statement run for a period",
        lambda db, a: (
            statements.generate_statement_run(
                db, c.actor_from(a), a.code, a.period_start, a.period_end
            ),
            0,
        ),
        c.required("--code"),
        c.required("--period-start"),
        c.required("--period-end"),
    )
    c.list_leaf(
        group, "list statement runs", lambda db, a: (statements.list_statement_runs(db, a.limit), 0)
    )
    c.show_leaf(group, "statement run", statements.get_statement_run)
    c.leaf(
        group,
        "list-for-run",
        "statements in a run",
        lambda db, a: (statements.list_statements(db, a.code), 0),
        "code",
    )
    c.leaf(
        group,
        "customer",
        "one customer's statement with detail",
        lambda db, a: (statements.customer_statement(db, a.code, a.customer), 0),
        "code",
        c.required("--customer"),
    )
    c.code_leaf(group, "send", "mark a run sent", statements.send_statement_run)


def _register_claims(groups: SubParsers) -> None:
    group = c.add_group(groups, "claim", "insurance and loss claims")
    c.leaf(
        group,
        "open",
        "open a claim",
        lambda db, a: (
            claims.open_claim(
                db,
                c.actor_from(a),
                a.code,
                a.customer,
                a.kind,
                parse_cents(a.amount),
                a.opened_on,
                description=a.description,
                excess_cents=parse_cents(a.excess),
                incident_code=a.incident,
                delivery_code=a.delivery,
                insurer=a.insurer,
            ),
            0,
        ),
        c.required("--code"),
        c.required("--customer"),
        c.required("--kind"),
        c.required("--amount"),
        c.required("--opened-on"),
        c.defaulted("--description", ""),
        c.defaulted("--excess", "0"),
        "--incident",
        "--delivery",
        c.defaulted("--insurer", ""),
    )
    c.list_leaf(
        group,
        "list claims",
        lambda db, a: (claims.list_claims(db, a.status, a.customer, a.limit), 0),
        "--status",
        "--customer",
    )
    c.show_leaf(group, "claim", claims.get_claim)
    c.leaf(
        group,
        "submit",
        "submit to the insurer",
        lambda db, a: (claims.submit_claim(db, c.actor_from(a), a.code, a.insurer, a.reference), 0),
        "code",
        c.required("--insurer"),
        c.required("--reference"),
    )
    c.leaf(
        group,
        "settle",
        "record a settlement",
        lambda db, a: (
            claims.settle_claim(db, c.actor_from(a), a.code, parse_cents(a.amount), a.on),
            0,
        ),
        "code",
        c.required("--amount"),
        c.required("--on"),
    )
    c.register_status_verbs(
        group,
        "claim",
        (("assess", "assessing"), ("reject", "rejected"), ("withdraw", "withdrawn")),
        claims.set_claim_status,
    )
    c.leaf(
        group,
        "ageing",
        "claims by status and age",
        lambda db, a: (claims.claim_ageing(db, a.as_of), 0),
        "--as-of",
    )
    c.period_leaf(group, "recovery", "settlement recovery rate", claims.recovery_rate)


def _register_credit(groups: SubParsers) -> None:
    group = c.add_group(groups, "credit", "customer credit scoring")
    c.leaf(
        group,
        "behaviour",
        "payment behaviour facts for a customer",
        lambda db, a: (credit.behaviour(db, a.customer), 0),
        c.required("--customer"),
    )
    c.leaf(
        group,
        "assess",
        "record a credit assessment",
        lambda db, a: (credit.assess_credit(db, c.actor_from(a), a.code, a.customer, a.on), 0),
        c.required("--code"),
        c.required("--customer"),
        c.required("--on"),
    )
    c.show_leaf(group, "credit assessment", credit.get_assessment)
    c.leaf(
        group,
        "latest",
        "latest assessment for a customer",
        lambda db, a: (credit.latest_assessment(db, a.customer) or {"assessment": "none"}, 0),
        c.required("--customer"),
    )
    c.code_leaf(
        group,
        "apply-limit",
        "apply the recommended limit (second person)",
        credit.apply_recommended_limit,
    )
    c.period_leaf(
        group,
        "profitability",
        "customer contribution by period",
        profitability.customer_profitability,
    )
    c.period_leaf(group, "unit-costs", "consumable cost per plant", profitability.plant_unit_costs)
    c.leaf(
        group,
        "exposure",
        "net exposure after deposits held (exit 1 when over limit)",
        lambda db, a: (
            (rows := commercial_reports.net_exposure(db)),
            1 if any(row["over_limit"] for row in rows) else 0,
        ),
    )
    c.leaf(
        group,
        "watchlist",
        "watch/restricted or over-limit customers (exit 1 when any)",
        lambda db, a: ((rows := credit.credit_watchlist(db)), 1 if rows else 0),
    )


def register(groups: SubParsers) -> None:
    _register_tax(groups)
    _register_escalation(groups)
    _register_deposits(groups)
    _register_statements(groups)
    _register_claims(groups)
    _register_credit(groups)
