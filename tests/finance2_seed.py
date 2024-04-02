"""Shared seeding for the finance-II tests, in one place.

Invoices seed through the real billing path (contract, delivery,
generate, issue) so balances, due dates and statuses are the ones
production code produces; the amounts below are then exact:
10 pieces at 185 cents is an 1850-cent invoice, due 30 days after
issue on the default customer terms.
"""

from __future__ import annotations

from conftest import run_delivery, seed_contract_stock
from linenloop import currencies, gateways, receivables, treasury
from linenloop.billing import (
    add_invoice_line,
    generate_invoice,
    issue_invoice,
    mark_overdue,
)
from linenloop.db import Database, Row

ACTOR = "sam"


def issued_invoice(
    db: Database,
    code: str = "INV-1",
    quantity: int = 10,
    issued_on: str = "2027-02-01",
    tax_rate_bps: int = 0,
) -> Row:
    """HTL-01 invoice for ``quantity`` pieces, issued (due +30 days)."""
    seed_contract_stock(db)
    run_delivery(db, "D-1", "2027-01-11", (("deliver", quantity),), delivered={"SHT-Q": quantity})
    generate_invoice(db, ACTOR, code, "HTL-01", "2027-01-01", "2027-01-31", tax_rate_bps)
    return issue_invoice(db, ACTOR, code, issued_on)


def manual_invoice(
    db: Database,
    code: str,
    amount_cents: int,
    issued_on: str = "2027-02-01",
    tax_rate_bps: int = 0,
) -> Row:
    """An issued invoice with one manual line of an exact amount.

    Assumes HTL-01 already exists (see ``issued_invoice``); used when
    a test needs a second invoice of a precise total.
    """
    generate_invoice(db, ACTOR, code, "HTL-01", "2027-02-01", "2027-02-28", tax_rate_bps)
    add_invoice_line(db, ACTOR, code, "Service charge", 1, amount_cents, tax_rate_bps=tax_rate_bps)
    return issue_invoice(db, ACTOR, code, issued_on)


def overdue_invoice(db: Database, code: str = "INV-1", as_of: str = "2027-03-10") -> Row:
    """The standard invoice, issued 2027-02-01 and marked overdue.

    Due 2027-03-03, so ``as_of`` 2027-03-10 is 7 days overdue.
    """
    issued_invoice(db, code)
    mark_overdue(db, ACTOR, as_of)
    from linenloop.billing import get_invoice

    return get_invoice(db, code)


def bank_account(
    db: Database,
    code: str = "OPS",
    opening_cents: int = 100000,
    currency_code: str = "USD",
    overdraft_cents: int = 0,
    minimum_cents: int = 0,
) -> Row:
    return treasury.add_bank_account(
        db,
        ACTOR,
        code,
        f"{code} account",
        "Example Bank",
        "1234",
        "checking",
        currency_code,
        opening_cents,
        overdraft_cents,
        minimum_cents,
        "2027-01-01",
    )


def currency_with_rate(
    db: Database,
    code: str = "EUR",
    exponent: int = 2,
    rate: str = "0.92",
    effective_on: str = "2027-01-01",
) -> Row:
    currencies.add_currency(db, ACTOR, code, f"{code} currency", exponent)
    return currencies.add_fx_rate(db, ACTOR, code, effective_on, rate, "treasury desk")


def gateway(db: Database, code: str = "GW-1", fee_bps: int = 290, tolerance: int = 0) -> Row:
    return gateways.add_gateway(db, ACTOR, code, "Example gateway", fee_bps, tolerance)


def card_payment(
    db: Database,
    code: str = "PAY-1",
    amount_cents: int = 1850,
    reference: str = "gw-ref-1",
    paid_on: str = "2027-02-10",
) -> Row:
    """A card payment settling INV-1 in full (assumes it exists)."""
    return receivables.record_customer_payment(
        db, ACTOR, code, "HTL-01", amount_cents, "card", paid_on, reference
    )
