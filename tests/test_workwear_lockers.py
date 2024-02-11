"""Locker banks, assignments, collection rounds and occupancy."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import locker_assignments, locker_banks, locker_reports, locker_rounds
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.sites import add_site
from linenloop.uniforms import add_wearer
from workwear_seed import CUSTOMER, SITE, make_banks, seed_workwear


def test_generate_lockers(db: Database) -> None:
    seed_workwear(db)
    make_banks(db)
    lockers = locker_banks.list_lockers(db, bank_code="BANK-C")
    assert [row["code"] for row in lockers] == ["CLN-01", "CLN-02", "CLN-03", "CLN-04"]
    assert all(row["compartment_kind"] == "clean" for row in lockers)
    with pytest.raises(ConflictError):  # whole run rolls back on clash
        locker_banks.generate_lockers(db, ACTOR, "BANK-C", "CLN", 3, 4, "clean", 10)
    assert len(locker_banks.list_lockers(db, bank_code="BANK-C")) == 4
    with pytest.raises(ValidationError):
        locker_banks.generate_lockers(db, ACTOR, "BANK-C", "CLN", 10, 0, "clean", 10)


def test_bank_status_guards(db: Database) -> None:
    seed_workwear(db)
    make_banks(db)
    locker_assignments.assign_locker(db, ACTOR, "ASG-1", "CLN-01", "W-1", "2027-01-10")
    with pytest.raises(ConflictError):
        locker_banks.set_bank_status(db, ACTOR, "BANK-C", "retired")
    locker_banks.set_bank_status(db, ACTOR, "BANK-S", "maintenance")
    with pytest.raises(StateError):  # maintenance bank takes no assignments
        locker_assignments.assign_locker(db, ACTOR, "ASG-2", "SOL-01", "W-1", "2027-01-10")
    locker_banks.set_bank_status(db, ACTOR, "BANK-S", "active")
    locker_assignments.assign_locker(db, ACTOR, "ASG-2", "SOL-01", "W-1", "2027-01-10")


def test_assign_and_release(db: Database) -> None:
    seed_workwear(db)
    make_banks(db)
    assignment = locker_assignments.assign_locker(
        db, ACTOR, "ASG-1", "CLN-01", "W-1", "2027-01-10", key_ref="KEY-7"
    )
    assert assignment["status"] == "active"
    assert locker_banks.get_locker(db, "CLN-01")["status"] == "assigned"
    assert locker_banks.get_locker(db, "CLN-01")["wearer_code"] == "W-1"
    with pytest.raises(StateError):  # already assigned
        locker_assignments.assign_locker(db, ACTOR, "ASG-2", "CLN-01", "W-2", "2027-01-10")
    with pytest.raises(ConflictError):  # second clean locker for same wearer/site
        locker_assignments.assign_locker(db, ACTOR, "ASG-3", "CLN-02", "W-1", "2027-01-10")
    locker_assignments.assign_locker(db, ACTOR, "ASG-4", "SOL-01", "W-1", "2027-01-10")
    mine = locker_assignments.wearer_lockers(db, "W-1")
    assert [row["locker_code"] for row in mine] == ["CLN-01", "SOL-01"]
    released = locker_assignments.release_locker(db, ACTOR, "ASG-1", "2027-02-01")
    assert released["status"] == "released"
    assert locker_banks.get_locker(db, "CLN-01")["status"] == "available"
    with pytest.raises(StateError):
        locker_assignments.release_locker(db, ACTOR, "ASG-1", "2027-02-02")


def test_assign_site_mismatch(db: Database) -> None:
    seed_workwear(db)
    make_banks(db)
    add_site(db, ACTOR, CUSTOMER, "plant-b", "Plant B")
    add_wearer(db, ACTOR, "W-3", CUSTOMER, "Cid", site_code="plant-b")
    add_wearer(db, ACTOR, "W-4", CUSTOMER, "Dee")
    with pytest.raises(StateError):
        locker_assignments.assign_locker(db, ACTOR, "ASG-1", "CLN-01", "W-3", "2027-01-10")
    with pytest.raises(StateError):
        locker_assignments.assign_locker(db, ACTOR, "ASG-2", "CLN-01", "W-4", "2027-01-10")


def test_unassigned_wearers(db: Database) -> None:
    seed_workwear(db)
    make_banks(db)
    locker_assignments.assign_locker(db, ACTOR, "ASG-1", "CLN-01", "W-1", "2027-01-10")
    rows = locker_assignments.unassigned_wearers(db, CUSTOMER, SITE, "clean")
    assert [row["wearer_code"] for row in rows] == ["W-2"]
    rows = locker_assignments.unassigned_wearers(db, CUSTOMER, SITE, "soiled")
    assert [row["wearer_code"] for row in rows] == ["W-1", "W-2"]


def test_locker_status_machine(db: Database) -> None:
    seed_workwear(db)
    make_banks(db)
    locker_banks.set_locker_status(db, ACTOR, "CLN-01", "out_of_service")
    with pytest.raises(StateError):
        locker_assignments.assign_locker(db, ACTOR, "ASG-1", "CLN-01", "W-1", "2027-01-10")
    locker_banks.set_locker_status(db, ACTOR, "CLN-01", "available")
    locker_assignments.assign_locker(db, ACTOR, "ASG-1", "CLN-01", "W-1", "2027-01-10")
    with pytest.raises(StateError):  # assigned locker cannot move directly
        locker_banks.set_locker_status(db, ACTOR, "CLN-01", "out_of_service")


def _round(db: Database) -> None:
    make_banks(db)
    locker_assignments.assign_locker(db, ACTOR, "ASG-1", "CLN-01", "W-1", "2027-01-10")
    locker_assignments.assign_locker(db, ACTOR, "ASG-2", "SOL-01", "W-1", "2027-01-10")
    locker_rounds.create_round(
        db, ACTOR, "RND-1", CUSTOMER, SITE, "2027-01-13", collector_code="INS-1"
    )


def test_round_lifecycle_and_variance(db: Database) -> None:
    seed_workwear(db)
    _round(db)
    locker_rounds.add_round_line(db, ACTOR, "RND-1", "SOL-01", "collect_soiled", 5)
    locker_rounds.add_round_line(db, ACTOR, "RND-1", "CLN-01", "deliver_clean", 5)
    round_row = locker_rounds.get_round(db, "RND-1")
    assert round_row["planned_pieces"] == 10
    assert round_row["completion_bps"] == 0
    with pytest.raises(StateError):  # pending lines block completion
        locker_rounds.set_round_status(db, ACTOR, "RND-1", "completed", completed_on="2027-01-13")
    locker_rounds.complete_round_line(
        db, ACTOR, "RND-1", "SOL-01", "collect_soiled", actual_pieces=4
    )
    round_row = locker_rounds.get_round(db, "RND-1")
    assert round_row["status"] == "in_progress"
    soiled = next(line for line in round_row["lines"] if line["kind"] == "collect_soiled")
    assert soiled["variance"] == -1
    locker_rounds.complete_round_line(
        db, ACTOR, "RND-1", "CLN-01", "deliver_clean", actual_pieces=5
    )
    done = locker_rounds.set_round_status(
        db, ACTOR, "RND-1", "completed", completed_on="2027-01-13"
    )
    assert done["status"] == "completed"
    assert done["actual_pieces"] == 9
    assert done["completion_bps"] == 10000
    variance = locker_reports.round_variance(db, CUSTOMER, "2027-01-01", "2027-01-31")
    assert variance == [
        {
            "kind": "collect_soiled",
            "lines": 1,
            "skipped": 0,
            "planned_pieces": 5,
            "actual_pieces": 4,
            "variance": -1,
        },
        {
            "kind": "deliver_clean",
            "lines": 1,
            "skipped": 0,
            "planned_pieces": 5,
            "actual_pieces": 5,
            "variance": 0,
        },
    ]


def test_round_line_kind_compartment_match(db: Database) -> None:
    seed_workwear(db)
    _round(db)
    with pytest.raises(StateError):  # soiled collection from clean locker
        locker_rounds.add_round_line(db, ACTOR, "RND-1", "CLN-01", "collect_soiled", 5)
    with pytest.raises(StateError):  # clean delivery to soiled locker
        locker_rounds.add_round_line(db, ACTOR, "RND-1", "SOL-01", "deliver_clean", 5)
    with pytest.raises(ValidationError):  # inspect plans zero
        locker_rounds.add_round_line(db, ACTOR, "RND-1", "CLN-01", "inspect", 3)
    with pytest.raises(ValidationError):  # collect plans at least one
        locker_rounds.add_round_line(db, ACTOR, "RND-1", "SOL-01", "collect_soiled", 0)
    with pytest.raises(StateError):  # over capacity delivery (capacity 10)
        locker_rounds.add_round_line(db, ACTOR, "RND-1", "CLN-01", "deliver_clean", 11)
    locker_rounds.add_round_line(db, ACTOR, "RND-1", "CLN-01", "inspect", 0)
    with pytest.raises(ConflictError):
        locker_rounds.add_round_line(db, ACTOR, "RND-1", "CLN-01", "inspect", 0)


def test_round_line_skip_and_actuals(db: Database) -> None:
    seed_workwear(db)
    _round(db)
    locker_rounds.add_round_line(db, ACTOR, "RND-1", "SOL-01", "collect_soiled", 5)
    with pytest.raises(ValidationError):  # done needs actuals
        locker_rounds.complete_round_line(db, ACTOR, "RND-1", "SOL-01", "collect_soiled")
    with pytest.raises(ValidationError):  # skipped has no actuals
        locker_rounds.complete_round_line(
            db,
            ACTOR,
            "RND-1",
            "SOL-01",
            "collect_soiled",
            actual_pieces=0,
            skipped_reason="locker jammed",
        )
    round_row = locker_rounds.complete_round_line(
        db, ACTOR, "RND-1", "SOL-01", "collect_soiled", skipped_reason="locker jammed"
    )
    assert round_row["lines"][0]["status"] == "skipped"
    with pytest.raises(StateError):  # already settled
        locker_rounds.complete_round_line(
            db, ACTOR, "RND-1", "SOL-01", "collect_soiled", actual_pieces=5
        )
    done = locker_rounds.set_round_status(
        db, ACTOR, "RND-1", "completed", completed_on="2027-01-13"
    )
    assert done["completion_bps"] == 0


def test_round_cancel_and_empty(db: Database) -> None:
    seed_workwear(db)
    make_banks(db)
    locker_rounds.create_round(db, ACTOR, "RND-1", CUSTOMER, SITE, "2027-01-13")
    locker_rounds.set_round_status(db, ACTOR, "RND-1", "in_progress")
    with pytest.raises(StateError):  # empty round cannot complete
        locker_rounds.set_round_status(db, ACTOR, "RND-1", "completed", completed_on="2027-01-13")
    with pytest.raises(ValidationError):  # cancel needs reason
        locker_rounds.set_round_status(db, ACTOR, "RND-1", "cancelled")
    cancelled = locker_rounds.set_round_status(
        db, ACTOR, "RND-1", "cancelled", reason="site closed"
    )
    assert cancelled["status"] == "cancelled"


def test_release_blocked_by_pending_round(db: Database) -> None:
    seed_workwear(db)
    _round(db)
    locker_rounds.add_round_line(db, ACTOR, "RND-1", "SOL-01", "collect_soiled", 5)
    with pytest.raises(ConflictError):
        locker_assignments.release_locker(db, ACTOR, "ASG-2", "2027-01-12")
    locker_rounds.complete_round_line(
        db, ACTOR, "RND-1", "SOL-01", "collect_soiled", actual_pieces=5
    )
    locker_assignments.release_locker(db, ACTOR, "ASG-2", "2027-01-14")


def test_occupancy_reports(db: Database) -> None:
    seed_workwear(db)
    make_banks(db)
    locker_assignments.assign_locker(db, ACTOR, "ASG-1", "CLN-01", "W-1", "2027-01-10")
    locker_assignments.assign_locker(db, ACTOR, "ASG-2", "CLN-02", "W-2", "2027-01-10")
    locker_banks.set_locker_status(db, ACTOR, "CLN-03", "out_of_service")
    bank = locker_reports.bank_occupancy(db, "BANK-C")
    assert bank["lockers"] == 4
    assert bank["assigned"] == 2
    assert bank["available"] == 1
    assert bank["out_of_service"] == 1
    # 2 of 3 usable = 6666 bps floored, broken locker excluded.
    assert bank["occupancy_bps"] == 6666
    assert bank["by_kind"][0]["compartment_kind"] == "clean"
    site = locker_reports.site_occupancy(db, CUSTOMER, SITE)
    assert site["lockers"] == 8
    assert site["assigned"] == 2
    assert site["occupancy_bps"] == 2857  # 2 of 7 usable
    assert len(site["banks"]) == 2
