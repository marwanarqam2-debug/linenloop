"""Royalty arithmetic, marketing fund, payments and arrears: exact cents."""

from __future__ import annotations

import pytest

from franchise_seed import ACTOR, agreement, franchisee, statement
from linenloop import franchise_fund as fund
from linenloop import franchise_payments as payments
from linenloop import franchise_royalties as royalties
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_statement_exact_arithmetic(db: Database) -> None:
    franchisee(db)
    agreement(db)
    row = statement(db, issue=False)
    # gross 1,000,000 - tax 80,000 - refunds 20,000 = base 900,000
    # (discounts stay in under net_of_tax_refunds).
    assert row["base_cents"] == 900000
    assert row["computed_royalty_cents"] == 54000  # 6% of base
    assert row["minimum_prorated_cents"] == 50000  # full month covered
    assert row["royalty_due_cents"] == 54000
    assert row["marketing_due_cents"] == 18000  # 2% of base
    assert row["total_due_cents"] == 72000
    assert row["minimum_applied"] is False
    assert row["outstanding_cents"] == 72000


@pytest.mark.parametrize(
    ("base_kind", "expected_base"),
    [
        ("gross", 1000000),
        ("net_of_tax", 920000),
        ("net_of_tax_refunds", 900000),
        ("net_of_all", 890000),
    ],
)
def test_revenue_base_definitions(db: Database, base_kind: str, expected_base: int) -> None:
    franchisee(db)
    agreement(db, revenue_base=base_kind)
    row = statement(db, issue=False)
    assert row["base_cents"] == expected_base
    assert row["revenue_base"] == base_kind


def test_minimum_applies_and_prorates_mid_month(db: Database) -> None:
    franchisee(db)
    # Term starts 16 Jan: 16 of 31 days covered in January.
    agreement(db, starts_on="2027-01-16")
    row = royalties.add_statement(
        db, ACTOR, "ST-1", "AGR-1", "2027-01-01", "2027-01-31", 100000, 0, 0, 0, "POS-1"
    )
    assert row["covered_days"] == 16 and row["days_in_month"] == 31
    assert row["computed_royalty_cents"] == 6000
    assert row["minimum_prorated_cents"] == 25806  # round(50000*16/31)
    assert row["royalty_due_cents"] == 25806
    assert row["minimum_applied"] is True
    assert row["marketing_due_cents"] == 2000
    assert row["total_due_cents"] == 27806


def test_rounding_half_away_from_zero_once(db: Database) -> None:
    franchisee(db)
    agreement(db, royalty_bps=625, marketing_bps=0, minimum_royalty_cents=0, revenue_base="gross")
    row = royalties.add_statement(
        db, ACTOR, "ST-1", "AGR-1", "2027-01-01", "2027-01-31", 1000, 0, 0, 0, "POS-1"
    )
    assert row["computed_royalty_cents"] == 63  # 62.5 rounds up, once


def test_statement_guards(db: Database) -> None:
    franchisee(db)
    agreement(db)
    with pytest.raises(ValidationError, match="whole calendar month"):
        royalties.add_statement(
            db, ACTOR, "ST-X", "AGR-1", "2027-01-15", "2027-02-14", 1000, 0, 0, 0, "POS"
        )
    with pytest.raises(ValidationError, match="exceed gross"):
        royalties.add_statement(
            db, ACTOR, "ST-X", "AGR-1", "2027-01-01", "2027-01-31", 1000, 600, 300, 200, "POS"
        )
    with pytest.raises(ValidationError, match="integer cents"):
        royalties.add_statement(
            db, ACTOR, "ST-X", "AGR-1", "2027-01-01", "2027-01-31", 1000.5, 0, 0, 0, "POS"
        )  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="outside the agreement term"):
        royalties.add_statement(
            db, ACTOR, "ST-X", "AGR-1", "2026-12-01", "2026-12-31", 1000, 0, 0, 0, "POS"
        )
    statement(db, issue=False)
    with pytest.raises(ConflictError, match="already has statement"):
        statement(db, "ST-OTHER", issue=False)
    with pytest.raises(ValidationError, match="precedes the period end"):
        royalties.issue_statement(db, ACTOR, "ST-2027-01", "2027-01-20", "2027-02-20")
    royalties.issue_statement(db, ACTOR, "ST-2027-01", "2027-02-05", "2027-02-20")
    with pytest.raises(StateError, match="only drafts issue"):
        royalties.issue_statement(db, ACTOR, "ST-2027-01", "2027-02-06", "2027-02-20")


def test_marketing_fund_lifecycle_and_void_reversal(db: Database) -> None:
    franchisee(db)
    agreement(db)
    statement(db)  # marketing due 18,000 posted on issue
    report = fund.marketing_fund_report(db, "2027-02-28")
    assert report["contributions_cents"] == 18000
    assert report["balance_cents"] == 18000
    assert report["expected_contributions_cents"] == 18000
    with pytest.raises(ConflictError, match="overdraw"):
        fund.spend_marketing_fund(db, ACTOR, "MF-1", 18001, "2027-02-10", "ads")
    fund.spend_marketing_fund(db, ACTOR, "MF-1", 10000, "2027-02-10", "ads")
    assert fund.fund_balance_cents(db) == 8000
    # The contribution is partly spent: voiding would overdraw the fund.
    with pytest.raises(ConflictError, match="spent this contribution"):
        royalties.void_statement(db, ACTOR, "ST-2027-01", "2027-02-15", "restate")
    fund.adjust_marketing_fund(db, ACTOR, "MF-2", 10000, "2027-02-12", "franchisor top-up")
    row = royalties.void_statement(db, ACTOR, "ST-2027-01", "2027-02-15", "restate")
    assert row["status"] == "void"
    report = fund.marketing_fund_report(db, "2027-02-28")
    assert report["balance_cents"] == 0  # 18000 -10000 +10000 -18000
    assert report["expected_contributions_cents"] == 0
    # A voided month can be restated.
    statement(db, "ST-2027-01B", issue=False)


def test_payments_partial_overpay_and_settlement(db: Database) -> None:
    franchisee(db)
    agreement(db)
    statement(db)  # total due 72,000, issued 2027-02-05
    with pytest.raises(ValidationError, match="precedes issue"):
        payments.record_payment(
            db,
            ACTOR,
            "PAY-0",
            "statement",
            "ST-2027-01",
            1000,
            "2027-02-01",
            "bank_transfer",
            "REF-0",
        )
    with pytest.raises(ConflictError, match="exceeds outstanding 72000"):
        payments.record_payment(
            db,
            ACTOR,
            "PAY-0",
            "statement",
            "ST-2027-01",
            72001,
            "2027-02-10",
            "bank_transfer",
            "REF-0",
        )
    payments.record_payment(
        db, ACTOR, "PAY-1", "statement", "ST-2027-01", 20000, "2027-02-10", "bank_transfer", "REF-1"
    )
    row = royalties.get_statement(db, "ST-2027-01")
    assert row["status"] == "issued" and row["outstanding_cents"] == 52000
    payments.record_payment(
        db, ACTOR, "PAY-2", "statement", "ST-2027-01", 52000, "2027-02-18", "bank_transfer", "REF-2"
    )
    row = royalties.get_statement(db, "ST-2027-01")
    assert row["status"] == "paid" and row["outstanding_cents"] == 0
    with pytest.raises(StateError, match="only issued statements"):
        payments.record_payment(
            db, ACTOR, "PAY-3", "statement", "ST-2027-01", 1, "2027-02-19", "cash", "REF-3"
        )
    with pytest.raises(ConflictError, match="has payments"):
        royalties.void_statement(db, ACTOR, "ST-2027-01", "2027-02-19", "x")
    listed = payments.list_payments(db, "statement", "ST-2027-01")
    assert [p["code"] for p in listed] == ["PAY-1", "PAY-2"]


def test_arrears_derived_from_due_dates(db: Database) -> None:
    franchisee(db)
    agreement(db)
    statement(db)  # due 2027-02-20
    assert payments.arrears(db, "2027-02-20")["arrears_count"] == 0
    result = payments.arrears(db, "2027-03-01")
    assert result["arrears_count"] == 1
    assert result["arrears_cents"] == 72000
    rows = result["statements"]
    assert isinstance(rows, list) and rows[0]["days_overdue"] == 9
    payments.record_payment(
        db, ACTOR, "PAY-1", "statement", "ST-2027-01", 72000, "2027-03-01", "bank_transfer", "REF-1"
    )
    assert payments.arrears(db, "2027-03-02")["arrears_count"] == 0
