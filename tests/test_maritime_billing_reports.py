"""Billing splits per voyage/flight/train and period reports."""

from __future__ import annotations

import pytest

from linenloop import maritime_billing, maritime_capacity, maritime_reports
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError
from maritime_seed import ACTOR, seed_all_closed, seed_closed_flight

PERIOD = ("2027-06-01", "2027-06-30")


def test_billing_run_exact_splits(db: Database) -> None:
    seed_all_closed(db)
    run = maritime_billing.run_billing(db, ACTOR, "BILL-1", *PERIOD, "operator=70,port=30")
    # Voyage 5900x185=1091500, flight 74000, train 80400.
    assert run["total_cents"] == 1091500 + 74000 + 80400
    assert run["allocated_cents"] == run["total_cents"]
    assert run["services_count"] == 3
    assert run["line_count"] == 6
    assert run["reconciled"] is True
    assert run["negative"] is False
    assert run["by_kind_cents"] == {
        "voyage": 1091500,
        "flight": 74000,
        "train": 80400,
    }
    assert run["by_payer_cents"] == {"operator": 872130, "port": 373770}
    lines = {
        (line["service_kind"], line["service_code"], line["payer"]): line for line in run["lines"]
    }
    voyage_operator = lines[("voyage", "VOY-1", "operator")]
    assert voyage_operator["amount_cents"] == 764050
    assert voyage_operator["share_bps"] == 7000
    assert lines[("voyage", "VOY-1", "port")]["amount_cents"] == 327450
    assert lines[("flight", "FL-1", "operator")]["amount_cents"] == 51800
    assert lines[("train", "CALEDONIAN", "port")]["amount_cents"] == 24120
    reconciliation = maritime_billing.reconcile_billing(db, "BILL-1")
    assert reconciliation["reconciled"] is True
    assert reconciliation["services_match"] is True


def test_billing_largest_remainder_odd_cents(db: Database) -> None:
    seed_closed_flight(db)
    run = maritime_billing.run_billing(db, ACTOR, "BILL-1", *PERIOD, "a=1,b=1,c=1")
    amounts = [line["amount_cents"] for line in run["lines"]]
    # 74000 / 3 by largest remainder, earliest payers first.
    assert sorted(amounts, reverse=True) == [24667, 24667, 24666]
    assert sum(amounts) == 74000
    shares = sorted((line["share_bps"] for line in run["lines"]), reverse=True)
    assert shares == [3334, 3333, 3333]
    assert sum(shares) == 10000


def test_billing_overlap_and_empty_period(db: Database) -> None:
    seed_all_closed(db)
    maritime_billing.run_billing(db, ACTOR, "BILL-1", *PERIOD, "operator=1")
    with pytest.raises(ConflictError, match="already covers"):
        maritime_billing.run_billing(db, ACTOR, "BILL-2", "2027-06-15", "2027-07-15", "operator=1")
    with pytest.raises(ConflictError, match="no closed"):
        maritime_billing.run_billing(db, ACTOR, "BILL-3", "2027-08-01", "2027-08-31", "operator=1")
    with pytest.raises(ValidationError, match="needs --period-start"):
        maritime_billing.run_billing(db, ACTOR, "BILL-4")
    with pytest.raises(ValidationError, match="names payer operator twice"):
        maritime_billing.run_billing(
            db, ACTOR, "BILL-5", "2027-09-01", "2027-09-30", "operator=1,operator=2"
        )


def test_billing_finalise(db: Database) -> None:
    seed_all_closed(db)
    maritime_billing.run_billing(db, ACTOR, "BILL-1", *PERIOD, "operator=70,port=30")
    with pytest.raises(ValidationError, match="precedes period end"):
        maritime_billing.run_billing(db, ACTOR, "BILL-1", finalise_on="2027-06-15")
    finalised = maritime_billing.run_billing(db, ACTOR, "BILL-1", finalise_on="2027-07-01")
    assert finalised["status"] == "finalised"
    assert finalised["finalised_by"] == ACTOR
    assert finalised["finalised_on"] == "2027-07-01"
    listed = maritime_billing.list_billing(db, status="finalised")
    assert isinstance(listed, list)
    assert [row["code"] for row in listed] == ["BILL-1"]


def test_overview_report(db: Database) -> None:
    seed_all_closed(db)
    maritime_billing.run_billing(db, ACTOR, "BILL-1", *PERIOD, "operator=1")
    maritime_billing.run_billing(db, ACTOR, "BILL-1", finalise_on="2027-07-01")
    result = maritime_capacity.report(db, "overview", *PERIOD)
    assert result["kind"] == "overview"
    assert result["port_calls"] == 1
    assert result["turnarounds"]["completed"] == 1
    assert result["turnarounds"]["required_pieces"] == 5900
    assert result["flights"]["loss_count"] == 20
    assert result["depot_cycles"]["lost_sets"] == 2
    assert result["charge_cents_by_kind"] == {
        "voyage": 1091500,
        "flight": 74000,
        "train": 80400,
    }
    assert result["total_charge_cents"] == 1245900
    assert result["finalised_billing_cents"] == 1245900
    # Losses in the period make the overview the negative answer.
    assert result["negative"] is True


def test_shortfalls_report(db: Database) -> None:
    seed_all_closed(db)
    result = maritime_reports.shortfalls(db, *PERIOD)
    rows = {(row["service_kind"], row["code"]): row for row in result["shortfalls"]}
    assert set(rows) == {("flight", "FL-1"), ("train", "CY-1")}
    assert rows[("flight", "FL-1")]["shortfall_count"] == 20
    assert rows[("train", "CY-1")]["shortfall_count"] == 2
    assert result["total_shortfall"] == 22
    assert result["negative"] is True
    empty = maritime_reports.shortfalls(db, "2027-08-01", "2027-08-31")
    assert empty["shortfall_count"] == 0
    assert empty["negative"] is False


def test_capacity_report(db: Database) -> None:
    seed_all_closed(db)
    result = maritime_capacity.capacity(db, "2027-06-01", "2027-06-01")
    assert result["days"] == 1
    places = {place["place_code"]: place for place in result["places"]}
    assert places["SOU"]["capacity_count"] == 48000
    assert places["SOU"]["committed_count"] == 5900
    assert places["SOU"]["headroom_count"] == 42100
    assert places["SOU"]["utilisation_bps"] == 1229
    assert places["SOU"]["over_capacity"] is False
    assert places["LHR-S"]["committed_count"] == 0
    assert result["negative"] is False
    with pytest.raises(ValidationError, match="report kind"):
        maritime_capacity.report(db, "weather", *PERIOD)


def test_losses_report(db: Database) -> None:
    seed_all_closed(db)
    result = maritime_capacity.losses(db, *PERIOD)
    operators = {(row["service_kind"], row["operator"]): row for row in result["operators"]}
    flight = operators[("flight", "BA")]
    assert flight["issued_count"] == 200
    assert flight["loss_count"] == 20
    assert flight["loss_rate_bps"] == 1000
    train = operators[("train", "Caledonian Sleeper")]
    assert train["issued_count"] == 152
    assert train["loss_count"] == 2
    assert train["loss_rate_bps"] == 132
    assert result["total_loss"] == 22
    assert result["negative"] is True
