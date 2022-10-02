"""Commercial money command groups: deposits, statements, claims, credit.

Split from :mod:`linenloop.cli.commercial` at the group seam; tax and
escalation stay there. Registrations are tables; rules live in the
domain.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import claims, commercial_reports, credit, deposits, profitability, statements
from linenloop.cli import common as c
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted


def register_deposits(groups: SubParsers) -> None:
    group = c.add_group(groups, "deposit", "deposits and bonds held")
    c.leaves(
        group,
        (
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
            (
                req("--code"),
                req("--customer"),
                req("--amount"),
                req("--received-on"),
                "--contract",
                dft("--method", "bank"),
            ),
        ),
        (
            "apply",
            "apply held money to an invoice",
            lambda db, a: (
                deposits.apply_deposit(
                    db, c.actor_from(a), a.code, a.invoice, parse_cents(a.amount), a.on
                ),
                0,
            ),
            ("code", req("--invoice"), req("--amount"), req("--on")),
        ),
        (
            "refund",
            "refund held money",
            lambda db, a: (
                deposits.refund_deposit(db, c.actor_from(a), a.code, parse_cents(a.amount), a.on),
                0,
            ),
            ("code", req("--amount"), req("--on")),
        ),
        (
            "forfeit",
            "forfeit held money (second-person approval)",
            lambda db, a: (
                deposits.forfeit_deposit(
                    db, c.actor_from(a), a.code, parse_cents(a.amount), a.on, a.approved_by
                ),
                0,
            ),
            ("code", req("--amount"), req("--on"), req("--approved-by")),
        ),
        (
            "ageing",
            "held deposits by age bucket",
            lambda db, a: (commercial_reports.deposit_ageing(db, a.as_of), 0),
            ("--as-of",),
        ),
        (
            "position",
            "held liability per customer",
            lambda db, a: (deposits.deposit_position(db, a.customer), 0),
            ("--customer",),
        ),
    )
    c.list_leaf(
        group,
        "list deposits",
        lambda db, a: (deposits.list_deposits(db, a.customer, a.status, a.limit), 0),
        "--customer",
        "--status",
    )
    c.show_leaf(group, "deposit", deposits.get_deposit)


def register_statements(groups: SubParsers) -> None:
    group = c.add_group(groups, "statement", "customer statement runs")
    c.leaves(
        group,
        (
            "generate",
            "generate a statement run for a period",
            lambda db, a: (
                statements.generate_statement_run(
                    db, c.actor_from(a), a.code, a.period_start, a.period_end
                ),
                0,
            ),
            (req("--code"), req("--period-start"), req("--period-end")),
        ),
        (
            "list-for-run",
            "statements in a run",
            lambda db, a: (statements.list_statements(db, a.code), 0),
            ("code",),
        ),
        (
            "customer",
            "one customer's statement with detail",
            lambda db, a: (statements.customer_statement(db, a.code, a.customer), 0),
            ("code", req("--customer")),
        ),
    )
    c.list_leaf(
        group, "list statement runs", lambda db, a: (statements.list_statement_runs(db, a.limit), 0)
    )
    c.show_leaf(group, "statement run", statements.get_statement_run)
    c.code_leaf(group, "send", "mark a run sent", statements.send_statement_run)


def register_claims(groups: SubParsers) -> None:
    group = c.add_group(groups, "claim", "insurance and loss claims")
    c.leaves(
        group,
        (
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
            (
                req("--code"),
                req("--customer"),
                req("--kind"),
                req("--amount"),
                req("--opened-on"),
                dft("--description", ""),
                dft("--excess", "0"),
                "--incident",
                "--delivery",
                dft("--insurer", ""),
            ),
        ),
        (
            "submit",
            "submit to the insurer",
            lambda db, a: (
                claims.submit_claim(db, c.actor_from(a), a.code, a.insurer, a.reference),
                0,
            ),
            ("code", req("--insurer"), req("--reference")),
        ),
        (
            "settle",
            "record a settlement",
            lambda db, a: (
                claims.settle_claim(db, c.actor_from(a), a.code, parse_cents(a.amount), a.on),
                0,
            ),
            ("code", req("--amount"), req("--on")),
        ),
        (
            "ageing",
            "claims by status and age",
            lambda db, a: (claims.claim_ageing(db, a.as_of), 0),
            ("--as-of",),
        ),
    )
    c.list_leaf(
        group,
        "list claims",
        lambda db, a: (claims.list_claims(db, a.status, a.customer, a.limit), 0),
        "--status",
        "--customer",
    )
    c.show_leaf(group, "claim", claims.get_claim)
    c.register_status_verbs(
        group,
        "claim",
        (("assess", "assessing"), ("reject", "rejected"), ("withdraw", "withdrawn")),
        claims.set_claim_status,
    )
    c.period_leaf(group, "recovery", "settlement recovery rate", claims.recovery_rate)


def register_credit(groups: SubParsers) -> None:
    group = c.add_group(groups, "credit", "customer credit scoring")
    c.leaves(
        group,
        (
            "behaviour",
            "payment behaviour facts for a customer",
            lambda db, a: (credit.behaviour(db, a.customer), 0),
            (req("--customer"),),
        ),
        (
            "assess",
            "record a credit assessment",
            lambda db, a: (credit.assess_credit(db, c.actor_from(a), a.code, a.customer, a.on), 0),
            (req("--code"), req("--customer"), req("--on")),
        ),
        (
            "latest",
            "latest assessment for a customer",
            lambda db, a: (credit.latest_assessment(db, a.customer) or {"assessment": "none"}, 0),
            (req("--customer"),),
        ),
        (
            "exposure",
            "net exposure after deposits held (exit 1 when over limit)",
            lambda db, a: (
                (rows := commercial_reports.net_exposure(db)),
                1 if any(row["over_limit"] for row in rows) else 0,
            ),
            (),
        ),
        (
            "watchlist",
            "watch/restricted or over-limit customers (exit 1 when any)",
            lambda db, a: ((rows := credit.credit_watchlist(db)), 1 if rows else 0),
            (),
        ),
    )
    c.show_leaf(group, "credit assessment", credit.get_assessment)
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
