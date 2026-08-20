"""Campus money: credit ledger, lost property, charge runs, reports."""

from __future__ import annotations

import pytest

from campus_seed import (
    SECOND,
    campus_world,
    charge_run,
    credit_account,
    estate,
    lost_item,
    settled_world,
)
from conftest import ACTOR
from linenloop import (
    campus_charges,
    campus_credits,
    campus_lost,
    campus_overview,
    campus_peak,
    campus_reports,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_credit_ledger_exact_balances(db: Database) -> None:
    estate(db)
    credit_account(db)
    detail = campus_credits.account_detail(db, "ACC-1")
    assert detail["balance_cents"] == 3750
    assert [entry["balance_after_cents"] for entry in detail["entries"]] == [5000, 3750]
    assert detail["totals_cents"] == {
        "topup": 5000,
        "spend": 1250,
        "refund": 0,
        "waiver": 0,
    }
    refunded = campus_credits.refund(db, ACTOR, "ACC-1", 250, "2027-09-21", reference="WASH-1")
    assert refunded["balance_cents"] == 4000


def test_credit_never_negative_and_one_account(db: Database) -> None:
    estate(db)
    credit_account(db)
    with pytest.raises(ConflictError):
        campus_credits.spend(db, ACTOR, "ACC-1", 3751, "2027-09-21")
    assert campus_credits.get_account(db, "ACC-1")["balance_cents"] == 3750
    with pytest.raises(ConflictError):
        campus_credits.open_account(db, ACTOR, "ACC-2", "UNI-1", "STU-1", "2027-09-14")
    with pytest.raises(ValidationError):
        campus_credits.top_up(db, ACTOR, "ACC-1", 100, "2027-09-12")


def test_credit_waiver_second_person_and_capped(db: Database) -> None:
    estate(db)
    credit_account(db)  # spent 1250, opened by sam
    with pytest.raises(ConflictError):
        campus_credits.waive(db, ACTOR, "ACC-1", 500, "2027-09-22", "Machine fault")
    with pytest.raises(ConflictError):
        campus_credits.waive(db, SECOND, "ACC-1", 1251, "2027-09-22", "Machine fault")
    waived = campus_credits.waive(db, SECOND, "ACC-1", 1250, "2027-09-22", "Machine fault")
    assert waived["balance_cents"] == 5000
    with pytest.raises(ConflictError):
        campus_credits.waive(db, SECOND, "ACC-1", 1, "2027-09-23", "Again")


def test_credit_freeze_and_close_at_zero(db: Database) -> None:
    estate(db)
    credit_account(db)
    with pytest.raises(ConflictError):
        campus_credits.set_account_status(db, ACTOR, "ACC-1", "closed")
    campus_credits.set_account_status(db, ACTOR, "ACC-1", "frozen")
    with pytest.raises(StateError):
        campus_credits.spend(db, ACTOR, "ACC-1", 100, "2027-09-21")
    campus_credits.set_account_status(db, ACTOR, "ACC-1", "active")
    campus_credits.spend(db, ACTOR, "ACC-1", 3750, "2027-09-21")
    closed = campus_credits.set_account_status(db, ACTOR, "ACC-1", "closed")
    assert closed["balance_cents"] == 0


def test_lost_property_claim_window(db: Database) -> None:
    estate(db)
    lost_item(db)
    item = campus_lost.get_lost(db, "LOST-1")
    assert item["claim_deadline_on"] == "2027-10-15"
    assert item["hall_code"] == "HALL-A"
    claimed = campus_lost.claim_lost(db, ACTOR, "LOST-1", "STU-7", "2027-10-15")
    assert claimed["status"] == "claimed"
    with pytest.raises(StateError):
        campus_lost.dispose_lost(db, SECOND, "LOST-1", "donated", "2027-10-16")


def test_lost_property_late_claim_and_disposal(db: Database) -> None:
    estate(db)
    lost_item(db)
    with pytest.raises(ConflictError):
        campus_lost.claim_lost(db, ACTOR, "LOST-1", "STU-7", "2027-10-16")
    # Disposal on the deadline day itself is too early, and the
    # finder may not dispose of their own logged item.
    with pytest.raises(ConflictError):
        campus_lost.dispose_lost(db, SECOND, "LOST-1", "donated", "2027-10-15")
    with pytest.raises(ConflictError):
        campus_lost.dispose_lost(db, ACTOR, "LOST-1", "donated", "2027-10-16")
    overdue = campus_lost.overdue_lost(db, "2027-10-20")
    assert [(row["code"], row["days_overdue"]) for row in overdue] == [("LOST-1", 5)]
    donated = campus_lost.dispose_lost(db, SECOND, "LOST-1", "donated", "2027-10-16")
    assert donated["status"] == "donated"
    assert campus_lost.overdue_lost(db, "2027-10-20") == []


def test_charge_run_apportionment_reconciles(db: Database) -> None:
    estate(db)
    charge_run(db)
    run = campus_charges.get_charge_run(db, "CHG-1")
    assert run["reconciles"] is True
    assert [
        (line["target_code"], line["weight"], line["amount_cents"]) for line in run["lines"]
    ] == [
        ("HALL-A", 180, 18000),
        ("HALL-B", 50, 5000),
    ]
    # An awkward total splits by largest remainder to the cent.
    odd = campus_charges.add_charge_run(
        db,
        ACTOR,
        "CHG-2",
        "UNI-1",
        "Odd total",
        "hall_occupied",
        "2027-09-20",
        "2027-12-10",
        100001,
    )
    assert [(line["target_code"], line["amount_cents"]) for line in odd["lines"]] == [
        ("HALL-A", 78262),
        ("HALL-B", 21739),
    ]
    assert odd["lines_total_cents"] == 100001


def test_charge_run_bases_and_zero_weights(db: Database) -> None:
    campus_world(db)
    by_capacity = campus_charges.add_charge_run(
        db,
        ACTOR,
        "CHG-CAP",
        "UNI-1",
        "Capacity split",
        "hall_capacity",
        "2027-09-20",
        "2027-12-10",
        30000,
    )
    assert [line["amount_cents"] for line in by_capacity["lines"]] == [20000, 10000]
    by_squad = campus_charges.add_charge_run(
        db,
        ACTOR,
        "CHG-SQD",
        "UNI-1",
        "Kit split",
        "team_squad",
        "2027-09-20",
        "2027-12-10",
        2200,
    )
    assert [(line["target_code"], line["amount_cents"]) for line in by_squad["lines"]] == [
        ("TEAM-RUG", 2200)
    ]
    # An institution with no halls cannot take a hall-basis run.
    with pytest.raises(ConflictError):
        campus_charges.add_charge_run(
            db,
            ACTOR,
            "CHG-X",
            "SCH-1",
            "Nowhere",
            "hall_occupied",
            "2027-09-20",
            "2027-12-10",
            100,
        )


def test_charge_run_approval_and_posting(db: Database) -> None:
    estate(db)
    charge_run(db)
    with pytest.raises(StateError):
        campus_charges.post_charge_run(db, ACTOR, "CHG-1", "2027-12-11")
    with pytest.raises(ConflictError):
        campus_charges.approve_charge_run(db, ACTOR, "CHG-1", "2027-12-11")
    approved = campus_charges.approve_charge_run(db, SECOND, "CHG-1", "2027-12-11")
    assert approved["approved_by"] == SECOND
    with pytest.raises(ValidationError):
        campus_charges.post_charge_run(db, ACTOR, "CHG-1", "2027-12-10")
    posted = campus_charges.post_charge_run(db, ACTOR, "CHG-1", "2027-12-12")
    assert posted["status"] == "posted"
    with pytest.raises(StateError):
        campus_charges.cancel_charge_run(db, ACTOR, "CHG-1")


def test_reports_exact(db: Database) -> None:
    campus_world(db)
    occupancy = campus_reports.occupancy_report(db, "UNI-1")
    assert [(row["hall_code"], row["occupancy_bps"], row["par_sets"]) for row in occupancy] == [
        ("HALL-A", 9000, 198),
        ("HALL-B", 5000, 60),
    ]
    kits = campus_reports.kit_report(db, "UNI-1")
    assert kits[0]["kits_issued"] == 22
    assert kits[0]["loss_bps"] == 909  # 2 of 22 not returned whole
    assert kits[0]["unpaid_charge_cents"] == 6750
    credits = campus_reports.credit_report(db, "UNI-1")
    assert credits[0]["liability_cents"] == 3750
    assert credits[0]["reconciles"] is True
    fittings = campus_reports.fitting_report(db, "UNI-1")
    assert fittings[0]["cohort"] == "INTAKE-2027"
    assert fittings[0]["attendance_bps"] == 8889
    charges = campus_reports.charge_report(db, "UNI-1")
    assert charges[0] == {"status": "draft", "runs": 1, "total_cents": 23000}


def test_peak_plan_arrival_week(db: Database) -> None:
    campus_world(db)
    plan = campus_peak.peak_plan(db, "UNI-1", "2027-09-13", "2027-09-19")
    assert plan["wave_count"] == 1
    assert plan["wave_beds"] == 180
    assert plan["peak_daily_load_beds"] == 45
    assert plan["peak_day"] == "2027-09-13"
    assert plan["crew_shortfall_beds"] == 0
    assert plan["fitting_sessions"] == 0  # FIT-1 already completed
    assert plan["beds_by_kind"] == {"arrival": 180, "departure": 0, "midterm": 0}
    assert [row["load_beds"] for row in plan["daily_loads"]] == [45, 45, 45, 45, 0, 0, 0]
    assert plan["crew_utilisation_bps"] == 1500
    assert plan["kit_shortfalls"] == []
    assert plan["ready"] is True
    with pytest.raises(ValidationError):
        campus_peak.peak_plan(db, "UNI-1", "2027-09-01", "2027-12-31")


def test_overview_readiness(db: Database) -> None:
    campus_world(db)
    digest = campus_overview.campus_overview(db, "2027-10-20")
    assert digest["occupied_beds"] == 230
    assert digest["par_sets"] == 258
    assert digest["weekly_washes"] == 410
    assert digest["credit_liability_cents"] == 3750
    assert digest["unpaid_kit_charge_cents"] == 6750
    assert digest["draft_charge_runs"] == 1
    assert digest["overdue_lost_property"] == 1
    assert len(digest["blockers"]) == 3
    assert digest["by_institution"][0]["institution_code"] == "SCH-1"
    uni = digest["by_institution"][1]
    assert uni["occupied_beds"] == 230 and uni["unpaid_kit_charge_cents"] == 6750
    assert digest["ready"] is False


def test_overview_ready_when_settled(db: Database) -> None:
    settled_world(db)
    digest = campus_overview.campus_overview(db, "2027-12-12")
    assert digest["unpaid_kit_charge_cents"] == 0
    assert digest["draft_charge_runs"] == 0
    assert digest["overdue_lost_property"] == 0
    assert digest["ready"] is True
