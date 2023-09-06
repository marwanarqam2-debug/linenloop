"""Cohort matrices against a hand-built customer history."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_customer
from linenloop.cohorts import (
    cohort_curve,
    cohort_matrix,
    compute_cohorts,
    period_index,
    period_label,
    retention_below,
    run_cohort,
)
from linenloop.contracts import add_contract
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, ValidationError


def _invoice(db: Database, code: str, customer: str, issued_on: str, total: int) -> None:
    # Raw insert: generate_invoice derives lines from deliveries and
    # stamps issued_on at issue time, so historical issued dates with
    # controlled totals are state the domain will not create.
    customer_id = db.query_one("SELECT id FROM customers WHERE code = ?", (customer,))
    assert customer_id is not None
    with db.write():
        db.execute(
            "INSERT INTO invoices (code, customer_id, period_start, period_end, status,"
            " total_cents, issued_on, created_at) VALUES (?, ?, ?, ?, 'issued', ?, ?, ?)",
            (code, customer_id["id"], issued_on, issued_on, total, issued_on, issued_on),
        )


def _seed(db: Database) -> None:
    """Jan cohort of 3 (one churns after Jan), Feb cohort of 2."""
    for code, starts in (
        ("A-1", "2027-01-05"),
        ("A-2", "2027-01-20"),
        ("A-3", "2027-01-25"),
        ("B-1", "2027-02-03"),
        ("B-2", "2027-02-14"),
    ):
        make_customer(db, code=code, name=code)
        add_contract(db, ACTOR, f"C-{code}", code, starts)
    _invoice(db, "I-A1-JAN", "A-1", "2027-01-31", 10000)
    _invoice(db, "I-A2-JAN", "A-2", "2027-01-31", 20000)
    _invoice(db, "I-A3-JAN", "A-3", "2027-01-31", 30000)
    _invoice(db, "I-A1-FEB", "A-1", "2027-02-28", 11000)
    _invoice(db, "I-A2-FEB", "A-2", "2027-02-28", 21000)
    _invoice(db, "I-A1-MAR", "A-1", "2027-03-31", 12000)
    _invoice(db, "I-B1-FEB", "B-1", "2027-02-28", 5000)
    _invoice(db, "I-B2-FEB", "B-2", "2027-02-28", 7000)
    _invoice(db, "I-B1-MAR", "B-1", "2027-03-31", 6000)
    _invoice(db, "I-B2-MAR", "B-2", "2027-03-31", 8000)


def test_period_arithmetic() -> None:
    from datetime import date

    assert period_label(period_index(date(2027, 1, 15), "month"), "month") == "2027-01"
    assert period_label(period_index(date(2027, 5, 15), "quarter"), "quarter") == "2027-Q2"
    assert (
        period_index(date(2027, 4, 1), "quarter") - period_index(date(2027, 1, 1), "quarter") == 1
    )
    with pytest.raises(ValidationError):
        period_index(date(2027, 1, 1), "week")


def test_monthly_matrix_known_values(db: Database) -> None:
    _seed(db)
    result = compute_cohorts(db, "month", "first_contract", "2027-03-31")
    assert result["summary"] == {"cohorts": 2, "customers": 5, "periods_observed": 3}
    jan, feb = result["cohorts"]
    assert jan["cohort_period"] == "2027-01"
    assert [cell["retention_percent"] for cell in jan["cells"]] == [100.0, 66.67, 33.33]
    assert [cell["revenue_cents"] for cell in jan["cells"]] == [60000, 32000, 12000]
    assert jan["cells"][0]["revenue_per_customer_cents"] == 20000
    assert jan["cells"][2]["revenue_per_active_cents"] == 12000
    assert [cell["retention_percent"] for cell in feb["cells"]] == [100.0, 100.0]
    # Weighted curve: age 1 has (2+2)/(3+2) active.
    curve = result["retention_curve"]
    assert [row["retention_percent"] for row in curve] == [100.0, 80.0, 33.33]


def test_quarterly_and_first_invoice_basis(db: Database) -> None:
    _seed(db)
    result = compute_cohorts(db, "quarter", "first_invoice", "2027-06-30")
    assert len(result["cohorts"]) == 1
    assert result["cohorts"][0]["cohort_period"] == "2027-Q1"
    assert result["cohorts"][0]["customers"] == 5
    assert result["cohorts"][0]["cells"][0]["retention_percent"] == 100.0
    assert result["cohorts"][0]["cells"][1]["retention_percent"] == 0.0


def test_max_age_and_future_cohorts(db: Database) -> None:
    _seed(db)
    result = compute_cohorts(db, "month", "first_contract", "2027-01-31", max_age=0)
    assert len(result["cohorts"]) == 1  # February cohort has not started
    assert len(result["cohorts"][0]["cells"]) == 1


def test_run_persists_matrix_curve_and_floor(db: Database) -> None:
    _seed(db)
    run = run_cohort(db, ACTOR, "COH-1", "month", "first_contract", "2027-03-31")
    assert run["summary"]["customers"] == 5
    matrix = cohort_matrix(db, "COH-1")
    assert [row["cohort_period"] for row in matrix["cohorts"]] == ["2027-01", "2027-02"]
    curve = cohort_curve(db, "COH-1", "2027-01")
    assert [row["retention_percent"] for row in curve] == [100.0, 66.67, 33.33]
    below = retention_below(db, "COH-1", 50.0)
    assert [row["cohort_period"] for row in below] == ["2027-01"]
    assert retention_below(db, "COH-1", 30.0) == []
    with pytest.raises(ConflictError):
        run_cohort(db, ACTOR, "COH-1")
    with pytest.raises(NotFoundError):
        cohort_curve(db, "COH-1", "2026-12")


def test_empty_database_fails_loudly(db: Database) -> None:
    with pytest.raises(ValidationError, match="no customers"):
        compute_cohorts(db, "month", "first_contract", "2027-03-31")
    with pytest.raises(ValidationError):
        compute_cohorts(db, "month", "first_contract", "2027-03-31", max_age=-1)
