"""Campus kits: teams, fixtures and fitting sessions."""

from __future__ import annotations

import pytest

from campus_seed import SECOND, estate, fitting, returned_fixture, team
from conftest import ACTOR
from linenloop import campus_fittings, campus_fixtures, campus_teams
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_team_stock_and_detail(db: Database) -> None:
    estate(db)
    team(db)
    detail = campus_teams.team_detail(db, "TEAM-RUG")
    assert detail["kit_sets"] == 30
    assert detail["kits_available"] == 30
    assert detail["short_of_squad"] is False
    restocked = campus_teams.restock_team(db, ACTOR, "TEAM-RUG", 5, "Season order")
    assert restocked["kit_sets"] == 35
    with pytest.raises(ValidationError):
        campus_teams.restock_team(db, ACTOR, "TEAM-RUG", 0, "Nothing")


def test_fixture_issue_against_available_stock(db: Database) -> None:
    estate(db)
    team(db)
    campus_fixtures.add_fixture(db, ACTOR, "FIX-1", "TEAM-RUG", "OPP-A", "2027-10-02", 22)
    campus_fixtures.add_fixture(db, ACTOR, "FIX-2", "TEAM-RUG", "OPP-B", "2027-10-03", 22)
    issued = campus_fixtures.issue_fixture(db, ACTOR, "FIX-1", "2027-10-01")
    assert issued["kits_issued"] == 22
    assert campus_teams.get_team(db, "TEAM-RUG")["kits_available"] == 8
    # The second fixture cannot promise shirts already out.
    with pytest.raises(ConflictError):
        campus_fixtures.issue_fixture(db, ACTOR, "FIX-2", "2027-10-02")
    # Issuing after match day is refused outright.
    campus_fixtures.cancel_fixture(db, ACTOR, "FIX-2")
    campus_fixtures.add_fixture(db, ACTOR, "FIX-3", "TEAM-RUG", "OPP-C", "2027-10-09", 5)
    with pytest.raises(ValidationError):
        campus_fixtures.issue_fixture(db, ACTOR, "FIX-3", "2027-10-10")


def test_fixture_return_accounting_and_charge(db: Database) -> None:
    estate(db)
    team(db)
    campus_fixtures.add_fixture(db, ACTOR, "FIX-1", "TEAM-RUG", "OPP-A", "2027-10-02", 22)
    campus_fixtures.issue_fixture(db, ACTOR, "FIX-1", "2027-10-01")
    # 20 + 1 + 0 does not account for 22 issued sets.
    with pytest.raises(ValidationError):
        campus_fixtures.return_fixture(db, ACTOR, "FIX-1", 20, 1, 0, "2027-10-03")
    returned = campus_fixtures.return_fixture(db, ACTOR, "FIX-1", 20, 1, 1, "2027-10-03")
    assert returned["charge_cents"] == 6750  # 4500 lost + 2250 damage
    assert returned["charge_status"] == "unpaid"
    # Lost and damaged sets left stock.
    assert campus_teams.get_team(db, "TEAM-RUG")["kit_sets"] == 28
    with pytest.raises(StateError):
        campus_fixtures.return_fixture(db, ACTOR, "FIX-1", 22, 0, 0, "2027-10-04")


def test_fixture_charge_settlement_and_waiver(db: Database) -> None:
    estate(db)
    team(db)
    returned_fixture(db)
    # The person who recorded the return cannot waive its charge.
    with pytest.raises(ConflictError):
        campus_fixtures.settle_fixture(db, ACTOR, "FIX-1", "waived", "2027-10-05")
    waived = campus_fixtures.settle_fixture(db, SECOND, "FIX-1", "waived", "2027-10-05")
    assert waived["charge_status"] == "waived"
    assert waived["settled_by"] == SECOND
    with pytest.raises(StateError):
        campus_fixtures.settle_fixture(db, ACTOR, "FIX-1", "paid", "2027-10-06")


def test_clean_return_raises_no_charge(db: Database) -> None:
    estate(db)
    team(db)
    campus_fixtures.add_fixture(db, ACTOR, "FIX-1", "TEAM-RUG", "OPP-A", "2027-10-02", 22)
    campus_fixtures.issue_fixture(db, ACTOR, "FIX-1", "2027-10-02")
    returned = campus_fixtures.return_fixture(db, ACTOR, "FIX-1", 22, 0, 0, "2027-10-02")
    assert returned["charge_cents"] == 0
    assert returned["charge_status"] == "none"
    assert campus_teams.get_team(db, "TEAM-RUG")["kit_sets"] == 30


def test_team_retirement_waits_for_kit(db: Database) -> None:
    estate(db)
    team(db)
    campus_fixtures.add_fixture(db, ACTOR, "FIX-1", "TEAM-RUG", "OPP-A", "2027-10-02", 22)
    campus_fixtures.issue_fixture(db, ACTOR, "FIX-1", "2027-10-01")
    with pytest.raises(ConflictError):
        campus_teams.set_team_status(db, ACTOR, "TEAM-RUG", "retired")
    campus_fixtures.return_fixture(db, ACTOR, "FIX-1", 22, 0, 0, "2027-10-03")
    retired = campus_teams.set_team_status(db, ACTOR, "TEAM-RUG", "retired")
    assert retired["status"] == "retired"
    with pytest.raises(StateError):
        campus_fixtures.add_fixture(db, ACTOR, "FIX-2", "TEAM-RUG", "OPP-B", "2027-10-09", 5)


def test_fitting_booking_capacity(db: Database) -> None:
    estate(db)
    campus_fittings.add_fitting(db, ACTOR, "FIT-1", "UNI-1", "INTAKE-2027", "2027-09-14", 60)
    booked = campus_fittings.book_fitting(db, ACTOR, "FIT-1", 45, "2027-09-01")
    assert booked["seats_left"] == 15
    # A group that does not fit is refused whole, never part-booked.
    with pytest.raises(ConflictError):
        campus_fittings.book_fitting(db, ACTOR, "FIT-1", 16, "2027-09-02")
    assert campus_fittings.get_fitting(db, "FIT-1")["booked"] == 45
    with pytest.raises(ValidationError):
        campus_fittings.book_fitting(db, ACTOR, "FIT-1", 1, "2027-09-15")


def test_fitting_completion_attendance(db: Database) -> None:
    estate(db)
    fitting(db)
    done = campus_fittings.get_fitting(db, "FIT-1")
    assert done["status"] == "completed"
    assert done["attendance_bps"] == 8889  # 40 of 45, rounded half-up
    with pytest.raises(StateError):
        campus_fittings.book_fitting(db, ACTOR, "FIT-1", 1, "2027-09-14")
    campus_fittings.add_fitting(db, ACTOR, "FIT-2", "UNI-1", "INTAKE-2027", "2027-09-15", 60)
    campus_fittings.book_fitting(db, ACTOR, "FIT-2", 10, "2027-09-01")
    # Attendance beyond bookings and unstated attendance both refuse.
    with pytest.raises(ValidationError):
        campus_fittings.move_fitting(db, ACTOR, "FIT-2", "completed", on="2027-09-15", attended=11)
    with pytest.raises(ValidationError):
        campus_fittings.move_fitting(db, ACTOR, "FIT-2", "completed", on="2027-09-15")
    cancelled = campus_fittings.move_fitting(db, ACTOR, "FIT-2", "cancelled")
    assert cancelled["booked"] == 10  # turned-away demand stays recorded
