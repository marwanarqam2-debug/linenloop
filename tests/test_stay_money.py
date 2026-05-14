"""Stay claims, charge runs and peak plans: exact money, second persons."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import stay_changeovers, stay_charges, stay_claims, stay_peak
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.stay_common import apportion_cents, peak_charge_cents
from stay_seed import SECOND, THIRD, stay_world


def test_apportionment_largest_remainder_exact() -> None:
    assert apportion_cents(1001, [4, 2]) == [667, 334]
    assert apportion_cents(100, [1, 1, 1]) == [34, 33, 33]
    assert apportion_cents(0, [3, 1]) == [0, 0]
    assert sum(apportion_cents(99991, [6, 4, 2, 1])) == 99991
    with pytest.raises(ValidationError, match="weights"):
        apportion_cents(100, [1, 0])
    with pytest.raises(ValidationError, match="negative"):
        apportion_cents(-1, [1])
    assert peak_charge_cents(3600, 2500) == 4500
    assert peak_charge_cents(1001, 3333) == 1335


def test_claim_lifecycle_second_persons(db: Database) -> None:
    stay_world(db)
    claim = stay_claims.add_claim(
        db,
        ACTOR,
        "CLM-1",
        "APT-1A",
        "Two bath towels missing",
        900,
        quantity=2,
        booking_code="BK-1",
        item_code="TWL-B",
    )
    assert claim["total_cents"] == 1800
    assert claim["status"] == "reported"
    with pytest.raises(ConflictError, match="second person"):
        stay_claims.move_claim(db, ACTOR, "CLM-1", "approved", on="2027-07-06")
    approved = stay_claims.move_claim(db, SECOND, "CLM-1", "approved", on="2027-07-06")
    assert approved["decided_by"] == SECOND
    with pytest.raises(ConflictError, match="second person"):
        stay_claims.move_claim(db, SECOND, "CLM-1", "settled", on="2027-07-07")
    with pytest.raises(ValidationError, match="before it was approved"):
        stay_claims.move_claim(db, THIRD, "CLM-1", "settled", on="2027-07-05")
    settled = stay_claims.move_claim(db, THIRD, "CLM-1", "settled", on="2027-07-07")
    assert settled["settled_by"] == THIRD
    with pytest.raises(StateError, match="cannot move"):
        stay_claims.move_claim(db, SECOND, "CLM-1", "waived", on="2027-07-08")


def test_claim_needs_exactly_one_occupancy(db: Database) -> None:
    stay_world(db)
    with pytest.raises(ValidationError, match="exactly one"):
        stay_claims.add_claim(db, ACTOR, "CLM-X", "APT-1A", "Sheet", 2400)
    with pytest.raises(ValidationError, match="exactly one"):
        stay_claims.add_claim(
            db,
            ACTOR,
            "CLM-X",
            "APT-1A",
            "Sheet",
            2400,
            booking_code="BK-1",
            term_contract_code="TERM-1",
        )
    with pytest.raises(ValidationError, match="not APT-1B"):
        stay_claims.add_claim(db, ACTOR, "CLM-X", "APT-1B", "Sheet", 2400, booking_code="BK-1")
    term_claim = stay_claims.add_claim(
        db,
        ACTOR,
        "CLM-T",
        "ENS-1",
        "Duvet cover stained",
        1500,
        term_contract_code="TERM-1",
    )
    assert term_claim["term_contract_code"] == "TERM-1"
    waived = stay_claims.move_claim(db, SECOND, "CLM-T", "waived", on="2027-10-01")
    assert waived["status"] == "waived"
    listed = stay_claims.list_claims(db, status="waived")
    assert [row["code"] for row in listed] == ["CLM-T"]


def _july_money(db: Database) -> None:
    """Completed turnover plus an approved claim inside July."""
    stay_changeovers.complete_changeover(db, ACTOR, "CO-1", 2, "2027-07-05")
    stay_claims.add_claim(
        db,
        ACTOR,
        "CLM-1",
        "APT-1A",
        "Two bath towels missing",
        900,
        quantity=2,
        booking_code="BK-1",
        item_code="TWL-B",
    )
    stay_claims.move_claim(db, SECOND, "CLM-1", "approved", on="2027-07-06")


def test_charge_run_gathers_period_exactly(db: Database) -> None:
    stay_world(db)
    _july_money(db)
    run = stay_charges.build_charge_run(
        db,
        ACTOR,
        "RUN-1",
        "APT-1",
        "2027-07-01",
        "2027-07-31",
        shared_pool_cents=1001,
    )
    assert run["total_cents"] == 3600 + 1800 + 1001
    assert run["line_count"] == 4
    assert run["subtotals_cents"] == {
        "changeover": 3600,
        "damage_claim": 1800,
        "term_contract": 0,
        "shared_pool": 1001,
    }
    shared = {
        line["unit_code"]: line["amount_cents"]
        for line in run["lines"]
        if line["source_kind"] == "shared_pool"
    }
    assert shared == {"APT-1A": 667, "APT-1B": 334}
    assert sum(line["amount_cents"] for line in run["lines"]) == run["total_cents"]


def test_charge_run_overlap_and_empty_refused(db: Database) -> None:
    stay_world(db)
    _july_money(db)
    stay_charges.build_charge_run(db, ACTOR, "RUN-1", "APT-1", "2027-07-01", "2027-07-31")
    with pytest.raises(StateError, match="RUN-1"):
        stay_charges.build_charge_run(db, ACTOR, "RUN-2", "APT-1", "2027-07-15", "2027-08-15")
    with pytest.raises(StateError, match="nothing to charge"):
        stay_charges.build_charge_run(db, ACTOR, "RUN-3", "APT-1", "2027-09-01", "2027-09-30")
    # Voiding the draft frees the period for a rebuild.
    stay_charges.move_charge_run(db, ACTOR, "RUN-1", "void", reason="wrong period split")
    rebuilt = stay_charges.build_charge_run(db, ACTOR, "RUN-2", "APT-1", "2027-07-01", "2027-07-31")
    assert rebuilt["total_cents"] == 5400
    listed = stay_charges.list_charge_runs(db, property_code="APT-1", status="draft")
    assert [row["code"] for row in listed] == ["RUN-2"]


def test_charge_run_posting_and_void_second_person(db: Database) -> None:
    stay_world(db)
    _july_money(db)
    stay_charges.build_charge_run(db, ACTOR, "RUN-1", "APT-1", "2027-07-01", "2027-07-31")
    with pytest.raises(ConflictError, match="second person"):
        stay_charges.move_charge_run(db, ACTOR, "RUN-1", "posted", on="2027-08-01")
    with pytest.raises(ValidationError, match="period end"):
        stay_charges.move_charge_run(db, SECOND, "RUN-1", "posted", on="2027-07-15")
    posted = stay_charges.move_charge_run(db, SECOND, "RUN-1", "posted", on="2027-08-01")
    assert posted["posted_by"] == SECOND
    with pytest.raises(ValidationError, match="--reason"):
        stay_charges.move_charge_run(db, THIRD, "RUN-1", "void")
    with pytest.raises(ConflictError, match="second person"):
        stay_charges.move_charge_run(db, SECOND, "RUN-1", "void", reason="duplicate")
    voided = stay_charges.move_charge_run(db, THIRD, "RUN-1", "void", reason="billed twice")
    assert voided["void_reason"] == "billed twice"


def test_term_charge_prorated_by_overlap_days(db: Database) -> None:
    stay_world(db)
    run = stay_charges.build_charge_run(db, ACTOR, "RUN-T", "HALL-1", "2027-09-01", "2027-09-30")
    # 25 overlapping days at 1200 cents a week: 1200 * 25 / 7.
    assert run["total_cents"] == 4286
    assert run["subtotals_cents"]["term_contract"] == 4286
    full = stay_charges.build_charge_run(db, ACTOR, "RUN-T2", "HALL-1", "2027-10-01", "2027-10-28")
    assert full["total_cents"] == 4800


def test_peak_plan_exact_sets_and_approval(db: Database) -> None:
    stay_world(db)
    plan = stay_peak.add_peak_plan(
        db,
        ACTOR,
        "PEAK-1",
        "PARK-1",
        "August bank holiday",
        "2027-08-27",
        "2027-08-30",
        10000,
        sets_per_unit=2,
        extra_sets_bps=2500,
    )
    assert plan["active_units"] == 2
    assert plan["expected_occupied_units"] == 2
    assert plan["base_sets"] == 4
    assert plan["required_sets"] == 5
    assert plan["buffer_sets"] == 1
    with pytest.raises(ConflictError, match="second person"):
        stay_peak.set_peak_status(db, ACTOR, "PEAK-1", "approved", on="2027-08-01")
    approved = stay_peak.set_peak_status(db, SECOND, "PEAK-1", "approved", on="2027-08-01")
    assert approved["approved_by"] == SECOND
    stay_peak.add_peak_plan(
        db, ACTOR, "PEAK-2", "PARK-1", "Overlap", "2027-08-29", "2027-09-02", 5000
    )
    with pytest.raises(ConflictError, match="PEAK-1"):
        stay_peak.set_peak_status(db, SECOND, "PEAK-2", "approved", on="2027-08-02")
    active = stay_peak.set_peak_status(db, ACTOR, "PEAK-1", "active")
    assert active["status"] == "active"
    half = stay_peak.add_peak_plan(
        db,
        ACTOR,
        "PEAK-3",
        "APT-1",
        "Half house",
        "2027-08-01",
        "2027-08-07",
        5000,
        sets_per_unit=2,
    )
    assert half["expected_occupied_units"] == 1
    assert half["required_sets"] == 2
    listed = stay_peak.list_peak_plans(db, property_code="PARK-1", status="active")
    assert [row["code"] for row in listed] == ["PEAK-1"]
