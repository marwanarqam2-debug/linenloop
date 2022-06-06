"""Incidents: investigation gate, root cause, rates, safety board."""

from __future__ import annotations

import pytest

from conftest import ACTOR, Cli, make_plant
from linenloop import incidents, staff
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


@pytest.fixture()
def seeded(db: Database) -> None:
    make_plant(db)
    staff.add_staff(db, ACTOR, "WSH-1", "Wren", "washer_operator", plant_code="NORTH")


def test_report_investigate_close_flow(db: Database, seeded: None) -> None:
    reported = incidents.report_incident(
        db,
        ACTOR,
        "INC-1",
        "near_miss",
        "major",
        "2027-01-05T07:30",
        "Forklift crossed the walkway",
        plant_code="NORTH",
        staff_code="WSH-1",
        location="Loading bay",
    )
    assert reported["status"] == "reported"
    with pytest.raises(StateError, match="cannot move"):
        incidents.close_incident(db, ACTOR, "INC-1")
    incidents.investigate_incident(db, "pat", "INC-1", "Walkway markings faded")
    with pytest.raises(ConflictError, match="root cause"):
        incidents.close_incident(db, ACTOR, "INC-1")
    incidents.investigate_incident(
        db, "pat", "INC-1", "Repainted plan agreed", root_cause="No repaint schedule"
    )
    closed = incidents.close_incident(db, ACTOR, "INC-1")
    assert closed["status"] == "closed"
    assert closed["closed_at"]
    with pytest.raises(StateError, match="final"):
        incidents.investigate_incident(db, ACTOR, "INC-1", "More")


def test_incident_rates_and_days_since(db: Database, seeded: None) -> None:
    incidents.report_incident(
        db, ACTOR, "INC-1", "injury", "minor", "2027-01-05T07:30", "Cut finger", plant_code="NORTH"
    )
    incidents.report_incident(
        db,
        ACTOR,
        "INC-2",
        "near_miss",
        "major",
        "2027-01-20T07:30",
        "Slip, no fall",
        plant_code="NORTH",
    )
    rates = incidents.incident_rates(db, "2027-01-01", "2027-01-31")
    assert {(r["kind"], r["incidents"]) for r in rates} == {("injury", 1), ("near_miss", 1)}
    board = incidents.days_since_last_incident(db, "2027-02-04", "NORTH")
    # Near misses do not reset the board; the injury was 30 days ago.
    assert board["days_since"] == 30
    assert incidents.days_since_last_incident(db, "2026-01-01")["days_since"] is None
    assert [i["code"] for i in incidents.list_incidents(db, severity="major")] == ["INC-2"]


def test_incident_and_action_cli(cli: Cli) -> None:
    cli.ok(
        "incident",
        "report",
        "--code",
        "INC-1",
        "--kind",
        "near_miss",
        "--severity",
        "major",
        "--occurred",
        "2027-01-05T07:30",
        "--description",
        "Forklift in walkway",
    )
    cli.ok(
        "incident",
        "investigate",
        "INC-1",
        "--investigation",
        "Markings faded",
        "--root-cause",
        "No repaint schedule",
    )
    cli.ok(
        "action",
        "add",
        "--code",
        "CA-1",
        "--incident",
        "INC-1",
        "--description",
        "Repaint",
        "--due",
        "2027-01-20",
    )
    assert cli("action", "overdue", "--as-of", "2027-02-01") == 1
    cli.ok("action", "complete", "CA-1", "--evidence", "Photos")
    assert cli("action", "verify", "CA-1") == 2  # same actor completed it
    cli.ok("action", "verify", "CA-1", actor="pat")
    cli.ok("incident", "close", "INC-1")
    cli.ok("incident", "rates", "--period-start", "2027-01-01", "--period-end", "2027-01-31")
    cli.ok("action", "ageing", "--as-of", "2027-02-01")
