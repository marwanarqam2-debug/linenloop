"""Currencies, FX rates, invoice preparation amounts, revaluation."""

from __future__ import annotations

from fractions import Fraction

import pytest

from finance2_seed import ACTOR, currency_with_rate, issued_invoice, manual_invoice
from linenloop import currencies, finance2_reports, invoice_fx
from linenloop import finance2_common as fc
from linenloop.billing import get_invoice
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.invoice_lifecycle import record_payment


def test_exact_conversion_and_half_up_rounding() -> None:
    # 1850 USD cents at 0.92 EUR/USD is exactly 1702 minor units.
    assert fc.usd_cents_to_minor(1850, Fraction(92, 100), 2) == 1702
    # Half a minor unit rounds up, never to even, never down.
    assert fc.usd_cents_to_minor(100, Fraction(1505, 1000), 0) == 2
    assert fc.usd_cents_to_minor(50, Fraction(1, 1), 2) == 50
    assert fc.round_half_up(Fraction(5, 2)) == 3
    assert fc.round_half_up(Fraction(-5, 2)) == -3
    assert fc.round_half_up(Fraction(249, 100)) == 2
    # Zero- and three-exponent currencies keep their own unit.
    assert fc.usd_cents_to_minor(1850, Fraction(150), 0) == 2775
    assert fc.usd_cents_to_minor(1850, Fraction(31, 100), 3) == 5735
    assert fc.minor_to_usd_cents(1702, Fraction(92, 100), 2) == 1850
    assert fc.format_minor(5735, 3) == "5.735"
    assert fc.format_minor(2775, 0) == "2775"
    assert fc.format_minor(-1205, 2) == "-12.05"


def test_rate_parsing_refuses_floats_exponents_and_junk() -> None:
    assert fc.parse_rate("0.92") == Fraction(23, 25)
    assert fc.rate_text(Fraction(23, 25)) == "0.92"
    assert fc.rate_text(Fraction(150)) == "150"
    for bad in ("", "0", "-0.92", "9.2e-1", "0.92.1", "1/2", "0.12345678901"):
        with pytest.raises(ValidationError):
            fc.parse_rate(bad)
    with pytest.raises(ValidationError, match="fractional minor"):
        fc.parse_minor("1.234", 2)
    assert fc.parse_minor("1.234", 3) == 1234
    with pytest.raises(ValidationError, match="integer cents"):
        fc.require_cents(True, "amount")  # type: ignore[arg-type]


def test_currency_registration_rules(db: Database) -> None:
    currencies.add_currency(db, ACTOR, "USD", "US dollar", 2)
    with pytest.raises(ValidationError, match="ledger base"):
        currencies.add_currency(db, ACTOR, "USD", "again", 3)
    with pytest.raises(ConflictError, match="already exists"):
        currencies.add_currency(db, ACTOR, "USD", "again", 2)
    with pytest.raises(StateError, match="cannot be retired"):
        currencies.retire_currency(db, ACTOR, "USD")
    with pytest.raises(ValidationError, match="base currency"):
        currencies.add_fx_rate(db, ACTOR, "USD", "2027-01-01", "1", "desk")
    rate = currencies.rate_on(db, "USD", "2027-02-01")
    assert rate["rate"] == "1"


def test_rates_are_effective_dated_and_immutable_per_day(db: Database) -> None:
    currency_with_rate(db, rate="0.92", effective_on="2027-01-01")
    currencies.add_fx_rate(db, ACTOR, "EUR", "2027-02-01", "0.90", "treasury desk")
    assert currencies.rate_on(db, "EUR", "2027-01-15")["rate"] == "0.92"
    assert currencies.rate_on(db, "EUR", "2027-02-01")["rate"] == "0.9"
    assert currencies.rate_on(db, "EUR", "2027-03-01")["effective_on"] == "2027-02-01"
    with pytest.raises(NotFoundError, match="no EUR rate in force"):
        currencies.rate_on(db, "EUR", "2026-12-31")
    with pytest.raises(ConflictError, match="new effective date"):
        currencies.add_fx_rate(db, ACTOR, "EUR", "2027-02-01", "0.91", "correction")
    history = currencies.list_fx_rates(db, "EUR")
    assert [row["rate"] for row in history] == ["0.9", "0.92"]


def test_invoice_preparation_amounts_and_usd_unchanged(db: Database) -> None:
    issued_invoice(db)
    currency_with_rate(db)
    prepared = invoice_fx.assign_invoice_currency(db, ACTOR, "INV-1", "EUR", "2027-02-01")
    assert prepared["foreign_total_minor"] == 1702
    assert prepared["foreign_total_amount"] == "17.02"
    assert prepared["foreign_balance_minor"] == 1702
    assert prepared["rate_text"] == "0.92"
    assert prepared["stale"] is False
    invoice = get_invoice(db, "INV-1")
    assert invoice["total_cents"] == 1850
    assert invoice["balance_cents"] == 1850
    with pytest.raises(ConflictError, match="immutable"):
        invoice_fx.assign_invoice_currency(db, ACTOR, "INV-1", "EUR", "2027-02-02")


def test_preparation_identity_beats_independent_rounding(db: Database) -> None:
    # Subtotal 105, tax 11, total 116 at rate 0.5: independent
    # conversion gives subtotal 53 and tax 6 (sum 59, not 58).
    issued_invoice(db)
    manual_invoice(db, "INV-2", 105, tax_rate_bps=1000)
    invoice = get_invoice(db, "INV-2")
    assert (
        invoice["subtotal_cents"],
        invoice["tax_cents"],
        invoice["total_cents"],
    ) == (
        105,
        11,
        116,
    )
    currency_with_rate(db, rate="0.5")
    prepared = invoice_fx.assign_invoice_currency(db, ACTOR, "INV-2", "EUR", "2027-02-01")
    assert prepared["foreign_total_minor"] == 58
    assert prepared["foreign_tax_minor"] == 6
    assert prepared["foreign_subtotal_minor"] == 52
    assert (
        prepared["foreign_subtotal_minor"] + prepared["foreign_tax_minor"]
        == prepared["foreign_total_minor"]
    )


def test_revaluation_gain_loss_and_staleness(db: Database) -> None:
    issued_invoice(db)
    currency_with_rate(db, rate="0.92", effective_on="2027-01-01")
    invoice_fx.assign_invoice_currency(db, ACTOR, "INV-1", "EUR", "2027-02-01")
    currencies.add_fx_rate(db, ACTOR, "EUR", "2027-03-01", "0.85", "treasury desk")
    report = invoice_fx.revaluation_report(db, "2027-03-15")
    # 1702 minor at 0.85 is 1702/0.85 = 2002.35.. USD cents -> 2002.
    assert report["lines"][0]["revalued_usd_cents"] == 2002
    assert report["lines"][0]["gain_loss_cents"] == 152
    assert report["total_gain_loss_cents"] == 152
    assert report["by_currency"]["EUR"]["invoices"] == 1
    assert report["stale_invoices"] == []
    record_payment(db, ACTOR, "INV-1", 850, "bank_transfer", "2027-03-16")
    assert invoice_fx.get_invoice_fx(db, "INV-1")["stale"] is True
    assert invoice_fx.revaluation_report(db, "2027-03-17")["stale_invoices"] == ["INV-1"]
    # The USD ledger only ever moved by the payment itself.
    assert get_invoice(db, "INV-1")["balance_cents"] == 1000


def test_convert_preview_and_retired_currency(db: Database) -> None:
    currency_with_rate(db, code="JPY", exponent=0, rate="150")
    preview = currencies.convert(db, "JPY", 1850, "2027-02-01")
    assert preview["foreign_minor"] == 2775
    assert preview["foreign_amount"] == "2775"
    assert preview["round_trip_usd_cents"] == 1850
    back = currencies.convert_foreign(db, "JPY", "2775", "2027-02-01")
    assert back["usd_cents"] == 1850
    with pytest.raises(ValidationError, match="fractional minor"):
        currencies.convert_foreign(db, "JPY", "2775.5", "2027-02-01")
    currencies.retire_currency(db, ACTOR, "JPY")
    with pytest.raises(StateError, match="retired"):
        currencies.convert(db, "JPY", 100, "2027-02-01")
    with pytest.raises(StateError, match="retired"):
        currencies.add_fx_rate(db, ACTOR, "JPY", "2027-02-02", "151", "desk")


def test_stale_rate_report(db: Database) -> None:
    currency_with_rate(db, effective_on="2027-01-01")
    currencies.add_currency(db, ACTOR, "GBP", "Pound", 2)
    report = finance2_reports.stale_fx_rates(db, "2027-03-01", 30)
    assert report["stale_currencies"] == ["GBP", "EUR"]
    eur = next(row for row in report["currencies"] if row["currency_code"] == "EUR")
    assert eur["age_days"] == 59
    gbp = next(row for row in report["currencies"] if row["currency_code"] == "GBP")
    assert gbp["rate"] is None
    fresh = finance2_reports.stale_fx_rates(db, "2027-01-15", 30)
    assert fresh["stale_currencies"] == ["GBP"]
