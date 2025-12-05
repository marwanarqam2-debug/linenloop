"""Depots, shift patterns, uniform programmes and issues."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from depot_seed import SECOND, depot_world, issued_uniform
from linenloop import depot_issues, depot_sites, depot_uniforms
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_depot_shifts_and_sets_needed(db: Database) -> None:
    depot_world(db)
    depot = depot_sites.get_depot(db, "DPT-1")
    assert depot["status"] == "active"
    assert depot["shift_headcount"] == 65
    assert depot["sets_needed"] == 195
    night = depot_sites.get_shift(db, "SH-NIGHT")
    assert night["shift_minutes"] == 480  # 22:00..06:00 crosses midnight
    assert depot_sites.shift_minutes("05:30", "13:45") == 495


def test_shift_pattern_rules(db: Database) -> None:
    depot_world(db)
    with pytest.raises(ConflictError, match="already runs live"):
        depot_sites.add_shift(
            db,
            ACTOR,
            "SH-EARLY-2",
            "DPT-1",
            "Early again",
            "early",
            "06:00",
            "14:00",
            "mon,tue,wed,thu,fri",
            10,
        )
    with pytest.raises(ValidationError, match="no length"):
        depot_sites.add_shift(
            db,
            ACTOR,
            "SH-ZERO",
            "DPT-1",
            "Zero",
            "late",
            "14:00",
            "14:00",
            "sat",
            10,
        )
    with pytest.raises(ValidationError, match="pattern ceiling"):
        depot_sites.shift_minutes("00:00", "17:00")
    with pytest.raises(ValidationError, match="headcount"):
        depot_sites.add_shift(
            db,
            ACTOR,
            "SH-EMPTY",
            "DPT-1",
            "Empty",
            "weekend",
            "08:00",
            "16:00",
            "sat,sun",
            0,
        )
    with pytest.raises(ValidationError, match="whole number"):
        depot_sites.add_shift(
            db,
            ACTOR,
            "SH-BOOL",
            "DPT-1",
            "Bool",
            "weekend",
            "08:00",
            "16:00",
            "sat",
            True,  # type: ignore[arg-type]
        )


def test_depot_close_blocked_by_live_records(db: Database) -> None:
    depot_world(db)
    with pytest.raises(ConflictError, match="still has"):
        depot_sites.set_depot_status(db, ACTOR, "DPT-1", "closed")
    depot_sites.add_depot(db, ACTOR, "DPT-9", "Spare yard", "cross_dock")
    closed = depot_sites.set_depot_status(db, ACTOR, "DPT-9", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(StateError, match="cannot move"):
        depot_sites.set_depot_status(db, ACTOR, "DPT-9", "active")


def test_uniform_programme_economics_derive_from_lines(db: Database) -> None:
    depot_world(db)
    programme = depot_uniforms.get_programme(db, "UNI-DRV")
    assert programme["garments_per_set"] == 4
    assert programme["weekly_set_charge_cents"] == 600
    assert programme["replacement_set_cents"] == 13_000
    assert len(programme["lines"]) == 3
    with pytest.raises(StateError, match="draft programme"):
        depot_uniforms.add_line(db, ACTOR, "UNI-DRV", "CAP", "Cap", 1, 50, 1000)


def test_uniform_activation_needs_lines(db: Database) -> None:
    depot_world(db)
    depot_uniforms.add_programme(
        db, ACTOR, "UNI-WH", "DPT-1", "warehouse", "Warehouse uniform", 3, 7
    )
    with pytest.raises(StateError, match="no garment lines"):
        depot_uniforms.set_programme_status(db, ACTOR, "UNI-WH", "active")


def test_issue_return_loss_and_second_person_waiver(db: Database) -> None:
    depot_world(db)
    issued_uniform(db)
    issue = depot_issues.get_issue(db, "ISS-1")
    assert issue["charge_cents"] == 1800
    part = depot_issues.record_return(db, ACTOR, "ISS-1", 2, 0, "2027-06-01")
    assert part["status"] == "part_returned"
    done = depot_issues.record_return(db, ACTOR, "ISS-1", 0, 1, "2027-06-20")
    assert done["status"] == "returned"
    assert done["loss_charge_cents"] == 13_000
    assert done["net_loss_cents"] == 13_000
    with pytest.raises(ConflictError, match="second person"):
        depot_issues.close_issue(db, ACTOR, "ISS-1", "2027-06-21", waive_cents=5000)
    closed = depot_issues.close_issue(db, SECOND, "ISS-1", "2027-06-21", waive_cents=5000)
    assert closed["status"] == "closed"
    assert closed["net_loss_cents"] == 8000


def test_issue_guards(db: Database) -> None:
    depot_world(db)
    issued_uniform(db)
    with pytest.raises(ConflictError, match="already holds live"):
        depot_issues.add_issue(
            db,
            ACTOR,
            "ISS-2",
            "UNI-DRV",
            "DRV-01",
            "Dana Driver",
            "L",
            1,
            "2027-02-01",
            "2027-08-01",
        )
    with pytest.raises(ValidationError, match="entitlement"):
        depot_issues.add_issue(
            db,
            ACTOR,
            "ISS-3",
            "UNI-DRV",
            "DRV-02",
            "Dev Driver",
            "M",
            4,
            "2027-02-01",
            "2027-08-01",
        )
    with pytest.raises(ValidationError, match="more than"):
        depot_issues.record_return(db, ACTOR, "ISS-1", 3, 1, "2027-06-01")
    with pytest.raises(StateError, match="every set accounted"):
        depot_issues.close_issue(db, SECOND, "ISS-1", "2027-06-01")
    with pytest.raises(ValidationError, match="due back before"):
        depot_issues.add_issue(
            db,
            ACTOR,
            "ISS-4",
            "UNI-DRV",
            "DRV-03",
            "Di Driver",
            "S",
            1,
            "2027-02-01",
            "2027-01-01",
        )


def test_retire_blocked_by_open_issue(db: Database) -> None:
    depot_world(db)
    issued_uniform(db)
    with pytest.raises(ConflictError, match="open issue"):
        depot_uniforms.set_programme_status(db, ACTOR, "UNI-DRV", "retired")
    depot_issues.record_return(db, ACTOR, "ISS-1", 3, 0, "2027-06-01")
    retired = depot_uniforms.set_programme_status(db, ACTOR, "UNI-DRV", "retired")
    assert retired["status"] == "retired"
