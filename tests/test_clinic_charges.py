"""Charge runs: exact cents, apportionment, second-person money."""

from __future__ import annotations

import pytest

from clinic_seed import SECOND, THIRD, ambulance_world, dental_world
from conftest import ACTOR
from linenloop import clinic_charges, clinic_exchanges
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_dental_charge_run_exact_cents(db: Database) -> None:
    dental_world(db)
    run = clinic_charges.run_charges(
        db,
        ACTOR,
        "CHG-1",
        "DENT-1",
        "2027-02-01",
        "2027-02-28",
        surcharge_bps=1000,
        tax_bps=2000,
    )
    # 60 pieces x 85 + 2 fees x 500 + 2 flagged x 300 = 6700 base;
    # 10% surcharge 670; 20% tax on 7370 = 1474; total 8844.
    assert run["base_cents"] == 6700
    assert run["surcharge_cents"] == 670 and run["tax_cents"] == 1474
    assert run["total_cents"] == 8844
    assert run["exchange_count"] == 2 and run["piece_qty"] == 60 and run["flagged_qty"] == 2
    (line,) = run["lines"]
    assert line["programme_code"] == "PROG-CHAIR" and line["total_cents"] == 8844
    assert line["minimum_applied"] == 0
    # Claimed exchanges cannot be billed again in a later run.
    with pytest.raises(ConflictError, match="already covers"):
        clinic_charges.run_charges(db, ACTOR, "CHG-2", "DENT-1", "2027-02-15", "2027-03-15")


def test_surcharge_apportions_by_largest_remainder(db: Database) -> None:
    ambulance_world(db)
    run = clinic_charges.run_charges(
        db, ACTOR, "CHG-A", "AMB-1", "2027-02-01", "2027-02-28", surcharge_bps=333
    )
    # Bases 1000 (vehicle) and 2800 (blanket); 333 bps of 3800 is
    # 127, split 33/94 so the lines sum to the cent.
    assert run["base_cents"] == 3800 and run["surcharge_cents"] == 127
    assert run["total_cents"] == 3927
    lines = {line["programme_code"]: line for line in run["lines"]}
    assert lines["PROG-VEH"]["surcharge_cents"] == 33
    assert lines["PROG-BLANK"]["surcharge_cents"] == 94
    assert sum(line["total_cents"] for line in run["lines"]) == run["total_cents"]


def test_approve_and_settle_are_second_person(db: Database) -> None:
    dental_world(db)
    clinic_charges.run_charges(db, ACTOR, "CHG-1", "DENT-1", "2027-02-01", "2027-02-28")
    with pytest.raises(ConflictError, match="second person"):
        clinic_charges.approve_charge(db, ACTOR, "CHG-1", "2027-03-01")
    with pytest.raises(ConflictError, match="before its period ends"):
        clinic_charges.approve_charge(db, SECOND, "CHG-1", "2027-02-15")
    approved = clinic_charges.approve_charge(db, SECOND, "CHG-1", "2027-03-01")
    assert approved["status"] == "approved" and approved["approved_by"] == SECOND
    with pytest.raises(ConflictError, match="second person"):
        clinic_charges.settle_charge(db, SECOND, "CHG-1", "2027-03-05", "PAY-1")
    settled = clinic_charges.settle_charge(db, THIRD, "CHG-1", "2027-03-05", "PAY-1")
    assert settled["status"] == "settled" and settled["settlement_ref"] == "PAY-1"
    with pytest.raises(StateError, match="cannot move"):
        clinic_charges.void_charge(db, THIRD, "CHG-1", "too late")


def test_void_releases_exchanges_for_rerun(db: Database) -> None:
    dental_world(db)
    clinic_charges.run_charges(db, ACTOR, "CHG-1", "DENT-1", "2027-02-01", "2027-02-28")
    voided = clinic_charges.void_charge(db, ACTOR, "CHG-1", "wrong period")
    assert voided["status"] == "void"
    rerun = clinic_charges.run_charges(db, ACTOR, "CHG-2", "DENT-1", "2027-02-01", "2027-02-28")
    assert rerun["base_cents"] == 6700 and rerun["exchange_count"] == 2


def test_minimum_applies_and_unreconciled_never_bills(db: Database) -> None:
    dental_world(db)
    # A small uniforms exchange: 2 pieces x 120 = 240, no minimum on
    # that programme; the chair programme minimum is 1000.
    clinic_exchanges.record_exchange(
        db,
        ACTOR,
        "EX-U1",
        "PROG-UNI",
        "CHAIR-1",
        "delivery",
        "2027-03-02T08:00",
        "uniform_set=2:0:0",
    )
    with pytest.raises(ConflictError, match="no reconciled unclaimed"):
        clinic_charges.run_charges(db, ACTOR, "CHG-M", "DENT-1", "2027-03-01", "2027-03-31")
    clinic_exchanges.reconcile_exchange(db, SECOND, "EX-U1", "2027-03-03")
    run = clinic_charges.run_charges(db, ACTOR, "CHG-M", "DENT-1", "2027-03-01", "2027-03-31")
    assert run["base_cents"] == 240 and run["total_cents"] == 240
    # Chair minimum: one tiny reconciled chair exchange in April.
    clinic_exchanges.record_exchange(
        db,
        ACTOR,
        "EX-9",
        "PROG-CHAIR",
        "CHAIR-1",
        "exchange",
        "2027-04-02T08:00",
        "towel=1:1:0",
    )
    clinic_exchanges.reconcile_exchange(db, ACTOR, "EX-9", "2027-04-02")
    april = clinic_charges.run_charges(db, ACTOR, "CHG-APR", "DENT-1", "2027-04-01", "2027-04-30")
    # Computed 85 + 500 fee = 585, floored at the 1000 minimum.
    assert april["base_cents"] == 1000
    assert april["lines"][0]["minimum_applied"] == 1


def test_charge_list_and_bad_period(db: Database) -> None:
    dental_world(db)
    clinic_charges.run_charges(db, ACTOR, "CHG-1", "DENT-1", "2027-02-01", "2027-02-28")
    rows = clinic_charges.list_charge_runs(db, site_code="DENT-1", status="draft")
    assert [row["code"] for row in rows] == ["CHG-1"]
    with pytest.raises(ValidationError, match="period end"):
        clinic_charges.run_charges(db, ACTOR, "CHG-X", "DENT-1", "2027-03-31", "2027-03-01")
