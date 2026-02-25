"""Factory operations: issues, paint validation, ESD, repairs."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from factory_seed import SECOND, factory_world
from linenloop import (
    factory_esd,
    factory_garments,
    factory_issues,
    factory_paint,
    factory_repairs,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_issue_return_and_wash_life(db: Database) -> None:
    factory_world(db)
    issue = factory_issues.add_issue(db, ACTOR, "ISS-1", "W-1", "G-P1", "2027-03-01", "2027-03-08")
    assert issue["status"] == "issued"
    assert factory_garments.get_garment(db, "G-P1")["status"] == "issued"
    returned = factory_issues.return_issue(db, ACTOR, "ISS-1", "2027-03-07")
    assert returned["garment_status"] == "in_laundry"
    garment = factory_garments.garment_detail(db, "G-P1")
    assert garment["wash_count"] == 1
    assert garment["washes_left"] == 49
    factory_garments.set_garment_status(db, ACTOR, "G-P1", "in_stock")
    with pytest.raises(StateError, match="not open"):
        factory_issues.return_issue(db, ACTOR, "ISS-1", "2027-03-08")


def test_issue_cross_checks(db: Database) -> None:
    factory_world(db)
    # Wrong size: W-1 wears M, G-P2 is L.
    with pytest.raises(ValidationError, match="wears M"):
        factory_issues.add_issue(db, ACTOR, "ISS-X", "W-1", "G-P2", "2027-03-01", "2027-03-08")
    # Wrong role: a fitter does not wear paint-shop coveralls.
    with pytest.raises(ValidationError, match="dresses role painter"):
        factory_issues.add_issue(db, ACTOR, "ISS-Y", "W-4", "G-P1", "2027-03-01", "2027-03-08")
    # Sets limit: PR-PAINT allows two sets; the third is refused.
    factory_garments.add_garment(db, ACTOR, "G-P3", "PR-PAINT", "M", contamination_class="class_1")
    factory_garments.add_garment(db, ACTOR, "G-P4", "PR-PAINT", "M", contamination_class="class_1")
    factory_issues.add_issue(db, ACTOR, "ISS-1", "W-1", "G-P1", "2027-03-01", "2027-03-08")
    factory_issues.add_issue(db, ACTOR, "ISS-2", "W-1", "G-P3", "2027-03-01", "2027-03-08")
    with pytest.raises(ConflictError, match="allows 2 set"):
        factory_issues.add_issue(db, ACTOR, "ISS-3", "W-1", "G-P4", "2027-03-01", "2027-03-08")


def test_damaged_return_lost_and_overdue(db: Database) -> None:
    factory_world(db)
    factory_issues.add_issue(db, ACTOR, "ISS-1", "W-4", "G-A1", "2027-03-01", "2027-03-08")
    returned = factory_issues.return_issue(db, ACTOR, "ISS-1", "2027-03-05", condition_in="damaged")
    assert returned["garment_status"] == "repair"
    factory_issues.add_issue(db, ACTOR, "ISS-2", "W-5", "G-A2", "2027-03-01", "2027-03-08")
    overdue = factory_issues.overdue_issues(db, "2027-03-11", "PL-1")
    assert [(row["code"], row["days_overdue"]) for row in overdue] == [("ISS-2", 3)]
    lost = factory_issues.lose_issue(db, ACTOR, "ISS-2", "2027-03-11")
    assert lost["charge_cents"] == 9000
    assert factory_garments.get_garment(db, "G-A2")["status"] == "lost"
    assert factory_issues.overdue_issues(db, "2027-03-11") == []


def test_wash_life_retires_garment(db: Database) -> None:
    factory_world(db)
    factory_garments.add_garment(
        db, ACTOR, "G-OLD", "PR-ASSY", "M", max_washes=1, replacement_cents=100
    )
    factory_issues.add_issue(db, ACTOR, "ISS-1", "W-4", "G-OLD", "2027-03-01", "2027-03-08")
    returned = factory_issues.return_issue(db, ACTOR, "ISS-1", "2027-03-03")
    assert returned["garment_status"] == "retired"


def test_paint_batch_verdict_and_validation(db: Database) -> None:
    factory_world(db)
    batch = factory_paint.add_paint_batch(
        db, ACTOR, "PB-1", "PL-1", "LN-PAINT", 40, [40, 60, 100], "2027-03-02"
    )
    assert batch["verdict"] == "pass"  # worst reading at the class_1 ceiling
    assert batch["particle_limit"] == 100
    assert batch["max_particles"] == 100
    assert batch["mean_particles"] == 67  # 200 / 3, rounded once
    assert batch["readings"] == [40, 60, 100]
    with pytest.raises(ConflictError, match="second person"):
        factory_paint.validate_paint_batch(db, ACTOR, "PB-1", "2027-03-03")
    validated = factory_paint.validate_paint_batch(db, SECOND, "PB-1", "2027-03-03")
    assert validated["status"] == "validated"
    failed = factory_paint.add_paint_batch(
        db, ACTOR, "PB-2", "PL-1", "LN-PAINT", 40, [10, 101], "2027-03-04"
    )
    assert failed["verdict"] == "fail"  # one reading over the ceiling fails all
    rejected = factory_paint.validate_paint_batch(db, SECOND, "PB-2", "2027-03-05")
    assert rejected["status"] == "rejected"
    rate = factory_paint.paint_pass_rate(db, "PL-1", "2027-03-01", "2027-03-31")
    assert rate["batches"] == 2
    assert rate["pass_bps"] == 5000
    with pytest.raises(ValidationError, match="not paint"):
        factory_paint.add_paint_batch(db, ACTOR, "PB-3", "PL-1", "LN-ASSY", 10, [1], "2027-03-06")


def test_esd_test_quarantine_and_due(db: Database) -> None:
    factory_world(db)
    due = factory_esd.esd_due(db, "2027-03-01")
    assert [(row["garment_code"], row["overdue"]) for row in due] == [("G-E1", True)]
    passed = factory_esd.add_esd_test(db, ACTOR, "ESD-1", "G-E1", "2027-03-02", 5000000)
    assert passed["verdict"] == "pass"
    assert passed["next_due_on"] == "2027-05-31"  # 90-day programme interval
    assert factory_esd.esd_due(db, "2027-03-03") == []
    failed = factory_esd.add_esd_test(db, ACTOR, "ESD-2", "G-E1", "2027-04-01", 99999)
    assert failed["verdict"] == "fail"  # below the 100000-ohm floor
    assert failed["garment_status"] == "quarantined"
    restored = factory_esd.add_esd_test(db, ACTOR, "ESD-3", "G-E1", "2027-04-02", 100000)
    assert restored["verdict"] == "pass"  # the floor itself is dissipative
    assert restored["garment_status"] == "in_stock"
    with pytest.raises(ValidationError, match="not ESD-rated"):
        factory_esd.add_esd_test(db, ACTOR, "ESD-4", "G-A1", "2027-04-02", 100000)
    with pytest.raises(ValidationError, match="integer ohms"):
        factory_esd.add_esd_test(db, ACTOR, "ESD-5", "G-E1", "2027-04-02", True)  # type: ignore[arg-type]


def test_repair_threshold_boundary(db: Database) -> None:
    factory_world(db)
    # Replacement 9000, threshold 6000 bps: repair at or under 5400.
    repair = factory_repairs.add_repair(db, ACTOR, "REP-1", "G-A1", "tear", "2027-03-05", 5400)
    assert repair["decision"] == "repair"
    assert factory_garments.get_garment(db, "G-A1")["status"] == "repair"
    with pytest.raises(ConflictError, match="second person"):
        factory_repairs.approve_repair(db, ACTOR, "REP-1", "2027-03-06")
    factory_repairs.approve_repair(db, SECOND, "REP-1", "2027-03-06")
    done = factory_repairs.complete_repair(db, ACTOR, "REP-1", "2027-03-09")
    assert done["garment_status"] == "in_laundry"
    replace = factory_repairs.add_repair(db, ACTOR, "REP-2", "G-A2", "seam", "2027-03-05", 5401)
    assert replace["decision"] == "replace"
    factory_repairs.approve_repair(db, SECOND, "REP-2", "2027-03-06")
    done = factory_repairs.complete_repair(db, ACTOR, "REP-2", "2027-03-09")
    assert done["garment_status"] == "retired"
