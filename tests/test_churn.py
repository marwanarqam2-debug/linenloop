"""Churn rules, assessments, watchlist and movement."""

from __future__ import annotations

import pytest

from conftest import (
    ACTOR,
    make_contract,
    make_customer,
    make_item,
    run_delivery,
    seed_contract_stock,
)
from linenloop import (
    cases,
    churn,
    churn_reports,
    contacts,
    health_history,
    onboarding,
    onboarding_plans,
)
from linenloop.contracts import set_contract_status
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError


def rules_of(result: dict[str, object]) -> set[str]:
    return {str(factor["rule"]) for factor in result["factors"]}  # type: ignore[union-attr]


def test_rule_catalogue_is_published() -> None:
    catalogue = churn.rule_catalogue()
    assert len(catalogue) == 19
    assert all(int(rule["points"]) > 0 for rule in catalogue)
    assert len({rule["rule"] for rule in catalogue}) == 19


def test_healthy_customer_scores_low(db: Database) -> None:
    seed_contract_stock(db, stock=600, on_site=100)
    contacts.add_contact(db, ACTOR, "HTL-01", "Jo", "operations", "jo@example.com", primary=True)
    run_delivery(db, code="D-1", on="2027-02-19", lines=(("deliver", 100),))
    result = churn.assess_live(db, "HTL-01", "2027-03-01")
    assert result["points"] == 0
    assert result["band"] == "low"
    assert result["factors"] == []


def test_no_contract_and_no_contact(db: Database) -> None:
    make_customer(db)
    result = churn.assess_live(db, "HTL-01", "2027-03-01")
    assert rules_of(result) == {"no_active_contract", "no_primary_contact"}
    assert result["points"] == 26
    assert result["band"] == "medium"


def test_contract_ending_without_renewal(db: Database) -> None:
    make_customer(db)
    make_item(db)
    make_contract(db, ends_on="2027-03-20")
    from linenloop.inventory import move_stock, receive_stock

    receive_stock(db, ACTOR, "SHT-Q", 200)
    move_stock(db, ACTOR, "SHT-Q", "plant", "customer", 100, customer_code="HTL-01")
    contacts.add_contact(db, ACTOR, "HTL-01", "Jo", "operations", "jo@example.com", primary=True)
    run_delivery(db, code="D-1", on="2027-02-19", lines=(("deliver", 10),))
    result = churn.assess_live(db, "HTL-01", "2027-03-01")
    assert "contract_ending_30" in rules_of(result)
    factor = next(f for f in result["factors"] if f["rule"] == "contract_ending_30")  # type: ignore[union-attr]
    assert factor["evidence"]["days_left"] == 19
    # A proposed renewal clears the factor.
    from linenloop import renewals

    renewals.propose_renewal(db, ACTOR, "RN-1", "C-1", "C-2")
    result = churn.assess_live(db, "HTL-01", "2027-03-01")
    assert "contract_ending_30" not in rules_of(result)
    assert "contract_ending_90" not in rules_of(result)


def test_cases_health_and_suspension_stack(db: Database) -> None:
    seed_contract_stock(db, stock=600, on_site=100)
    run_delivery(db, code="D-1", on="2027-02-19", lines=(("deliver", 100),))
    cases.open_case(
        db,
        ACTOR,
        "CASE-1",
        "HTL-01",
        "hygiene",
        "Contamination",
        severity="critical",
        opened_at="2027-02-21T09:00",
    )
    for seq in (2, 3):
        cases.open_case(
            db,
            ACTOR,
            f"CASE-{seq}",
            "HTL-01",
            "quality",
            "Stains",
            severity="major",
            opened_at="2027-02-22T09:00",
        )
    health_history.snapshot_health(db, ACTOR, "HS-1", "HTL-01", "2027-02-01", "2027-02-28")
    result = churn.assess_live(db, "HTL-01", "2027-03-01")
    assert {"open_critical_case", "open_major_cases", "no_primary_contact"} <= rules_of(result)
    assert result["points"] >= 15 + 8 + 6
    from linenloop.customers import set_customer_status

    set_customer_status(db, ACTOR, "HTL-01", "suspended")
    result = churn.assess_live(db, "HTL-01", "2027-03-01")
    assert "customer_suspended" in rules_of(result)


def test_overdue_invoice_and_late_payment(db: Database) -> None:
    seed_contract_stock(db, stock=600, on_site=100)
    run_delivery(db, code="D-1", on="2027-01-11", lines=(("deliver", 100),))
    from linenloop.billing import generate_invoice
    from linenloop.invoice_lifecycle import issue_invoice, mark_overdue

    generate_invoice(db, ACTOR, "INV-1", "HTL-01", "2027-01-01", "2027-01-31")
    issue_invoice(db, ACTOR, "INV-1", "2027-02-01")
    mark_overdue(db, ACTOR, "2027-03-15")
    result = churn.assess_live(db, "HTL-01", "2027-03-01")
    assert "overdue_invoices" in rules_of(result)
    factor = next(f for f in result["factors"] if f["rule"] == "overdue_invoices")  # type: ignore[union-attr]
    assert factor["evidence"]["invoices"] == 1
    assert factor["evidence"]["cents"] > 0


def test_onboarding_gate_overdue_factor(db: Database) -> None:
    make_customer(db)
    onboarding.add_template(db, ACTOR, "STD", "Standard")
    onboarding.add_template_task(db, ACTOR, "STD", 10, "Survey", "operations", -7, gate=True)
    onboarding_plans.instantiate_plan(db, ACTOR, "OB-1", "HTL-01", "2027-02-01")
    result = churn.assess_live(db, "HTL-01", "2027-02-15")
    assert "onboarding_gate_overdue" in rules_of(result)


def test_delivery_silence_and_usage_decline(db: Database) -> None:
    seed_contract_stock(db, stock=2000, on_site=100)
    for index, day in enumerate(
        ("2026-11-02", "2026-11-09", "2026-11-16", "2026-11-23", "2026-11-30")
    ):
        run_delivery(db, code=f"D-{index}", on=day, lines=(("deliver", 10),))
    result = churn.assess_live(db, "HTL-01", "2027-03-01")
    assert "delivery_silence" in rules_of(result)
    assert "usage_decline" in rules_of(result)


def test_assessment_storage_watchlist_movement(db: Database) -> None:
    make_customer(db)
    first = churn.assess_churn(db, ACTOR, "CH-1", "HTL-01", "2027-02-01")
    assert first["points"] == 26
    assert {f["rule"] for f in first["factors"]} == {"no_active_contract", "no_primary_contact"}
    with pytest.raises(ConflictError, match="already exists"):
        churn.assess_churn(db, ACTOR, "CH-1", "HTL-01", "2027-02-02")
    make_item(db)
    make_contract(db)
    contacts.add_contact(db, ACTOR, "HTL-01", "Jo", "operations", "jo@example.com", primary=True)
    second = churn.assess_churn(db, ACTOR, "CH-2", "HTL-01", "2027-03-01")
    assert second["points"] < first["points"]
    movement = churn_reports.risk_movement(db, "HTL-01")
    assert len(movement) == 1
    assert movement[0]["delta"] == second["points"] - first["points"]
    assert "no_active_contract" in movement[0]["cleared_factors"]
    assert churn_reports.watchlist(db, "medium") == [] or second["points"] >= 20
    assert churn.list_assessments(db, customer_code="HTL-01")[0]["code"] == "CH-2"
    with pytest.raises(ValidationError, match="minimum band"):
        churn_reports.watchlist(db, "severe")


def test_watchlist_orders_worst_first(db: Database) -> None:
    make_customer(db)
    make_customer(db, "SPA-01", "Spa", kind="spa")
    churn.assess_churn(db, ACTOR, "CH-1", "HTL-01", "2027-02-01")
    churn.assess_churn(db, ACTOR, "CH-2", "SPA-01", "2027-02-01")
    rows = churn_reports.watchlist(db, "low")
    assert {row["customer_code"] for row in rows} == {"HTL-01", "SPA-01"}
    assert rows[0]["points"] >= rows[1]["points"]
    assert rows[0]["top_factor"] == "no_active_contract"
    assert churn_reports.watchlist(db, "critical") == []


def test_paused_contract_is_not_active(db: Database) -> None:
    seed_contract_stock(db, stock=600, on_site=100)
    set_contract_status(db, ACTOR, "C-1", "paused")
    result = churn.assess_live(db, "HTL-01", "2027-03-01")
    assert "no_active_contract" in rules_of(result)
