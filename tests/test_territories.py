"""Territories: exclusive site assignment, coverage and balance."""

from __future__ import annotations

import pytest

from linenloop import territories
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.deliveries import add_delivery_line, plan_delivery
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.items import add_item
from linenloop.plants import add_plant
from linenloop.sites import add_site

ACTOR = "sam"


@pytest.fixture()
def seeded(db: Database) -> None:
    add_plant(db, ACTOR, "NORTH", "North plant", latitude=51.5, longitude=-0.12)
    add_customer(db, ACTOR, "HTL-01", "Harbour Hotel", "hotel")
    add_customer(db, ACTOR, "HTL-02", "Airport Hotel", "hotel")
    add_site(db, ACTOR, "HTL-01", "north", "North Wing", latitude=51.51, longitude=-0.12)
    add_site(db, ACTOR, "HTL-01", "south", "South Wing", latitude=51.49, longitude=-0.12)
    add_site(db, ACTOR, "HTL-02", "main", "Main", latitude=51.6, longitude=-0.12)
    add_item(db, ACTOR, "SHT-Q", "Queen sheet", "sheet", 185, 2400, weight_grams=650)


def make_delivery(db: Database, code: str, customer: str, site: str, on: str) -> None:
    contract = f"C-{code}"
    add_contract(db, ACTOR, contract, customer, "2027-01-01", site_code=site, plant_code="NORTH")
    set_contract_line(db, ACTOR, contract, "SHT-Q", 100)
    set_contract_status(db, ACTOR, contract, "active")
    plan_delivery(db, ACTOR, code, contract, on)
    add_delivery_line(db, ACTOR, code, "SHT-Q", "deliver", 10)


def test_territory_crud_and_status(db: Database, seeded: None) -> None:
    row = territories.add_territory(db, ACTOR, "T-NORTH", "North round", "NORTH")
    assert row["plant_code"] == "NORTH"
    assert row["status"] == "active"
    assert row["sites"] == 0
    with pytest.raises(ConflictError):
        territories.add_territory(db, ACTOR, "T-NORTH", "Again")
    with pytest.raises(NotFoundError):
        territories.get_territory(db, "T-NOPE")
    territories.add_territory(db, ACTOR, "T-SOUTH", "South round")
    assert [t["code"] for t in territories.list_territories(db)] == ["T-NORTH", "T-SOUTH"]
    assert [t["code"] for t in territories.list_territories(db, plant_code="NORTH")] == ["T-NORTH"]
    paused = territories.set_territory_status(db, ACTOR, "T-SOUTH", "paused")
    assert paused["status"] == "paused"
    assert [t["code"] for t in territories.list_territories(db, status="paused")] == ["T-SOUTH"]
    with pytest.raises(StateError):
        territories.set_territory_status(db, ACTOR, "T-SOUTH", "paused")


def test_site_assignment_is_exclusive(db: Database, seeded: None) -> None:
    territories.add_territory(db, ACTOR, "T-1", "One", "NORTH")
    territories.add_territory(db, ACTOR, "T-2", "Two", "NORTH")
    assigned = territories.assign_site(db, ACTOR, "T-1", "HTL-01", "north")
    assert assigned["territory_code"] == "T-1"
    assert assigned["customer_code"] == "HTL-01"
    assert assigned["site_code"] == "north"
    with pytest.raises(ConflictError):
        territories.assign_site(db, ACTOR, "T-2", "HTL-01", "north")
    assert territories.site_territory(db, "HTL-01", "north")["territory_code"] == "T-1"  # type: ignore[index]
    assert territories.site_territory(db, "HTL-01", "south") is None
    assert [s["site_code"] for s in territories.list_territory_sites(db, "T-1")] == ["north"]
    with pytest.raises(NotFoundError):
        territories.unassign_site(db, ACTOR, "T-2", "HTL-01", "north")
    removed = territories.unassign_site(db, ACTOR, "T-1", "HTL-01", "north")
    assert removed == {
        "territory_code": "T-1",
        "customer_code": "HTL-01",
        "site_code": "north",
        "assigned": False,
    }
    # After unassigning, the move to another territory is clean.
    territories.assign_site(db, ACTOR, "T-2", "HTL-01", "north")
    assert territories.get_territory(db, "T-2")["sites"] == 1


def test_paused_territory_takes_no_sites_and_retire_needs_empty(db: Database, seeded: None) -> None:
    territories.add_territory(db, ACTOR, "T-1", "One")
    territories.assign_site(db, ACTOR, "T-1", "HTL-01", "north")
    with pytest.raises(ConflictError):
        territories.set_territory_status(db, ACTOR, "T-1", "retired")
    territories.set_territory_status(db, ACTOR, "T-1", "paused")
    with pytest.raises(StateError):
        territories.assign_site(db, ACTOR, "T-1", "HTL-01", "south")
    territories.unassign_site(db, ACTOR, "T-1", "HTL-01", "north")
    assert territories.set_territory_status(db, ACTOR, "T-1", "retired")["status"] == "retired"


def test_coverage_report_counts_recent_deliveries(db: Database, seeded: None) -> None:
    territories.add_territory(db, ACTOR, "T-1", "One", "NORTH")
    territories.add_territory(db, ACTOR, "T-2", "Two", "NORTH")
    territories.assign_site(db, ACTOR, "T-1", "HTL-01", "north")
    territories.assign_site(db, ACTOR, "T-1", "HTL-01", "south")
    territories.assign_site(db, ACTOR, "T-2", "HTL-02", "main")
    # 2027-02-01 and 2027-02-03 are delivery days (Mon/Wed); the
    # January delivery falls outside the 28 days ending 2027-02-28.
    make_delivery(db, "D-1", "HTL-01", "north", "2027-02-01")
    make_delivery(db, "D-2", "HTL-01", "south", "2027-02-03")
    make_delivery(db, "D-3", "HTL-02", "main", "2027-01-04")
    report = territories.coverage_report(db, "2027-02-28")
    assert report["window_start"] == "2027-02-01"
    assert report["window_end"] == "2027-02-28"
    assert report["window_days"] == 28
    rows = {row["territory_code"]: row for row in report["territories"]}
    assert rows["T-1"]["sites"] == 2
    assert rows["T-1"]["customers"] == 1
    assert rows["T-1"]["deliveries"] == 2
    assert rows["T-1"]["planned_pieces"] == 20
    assert rows["T-2"]["sites"] == 1
    assert rows["T-2"]["deliveries"] == 0
    assert report["unassigned_site_count"] == 0
    assert report["unassigned_sites"] == []


def test_unassigned_sites_are_named(db: Database, seeded: None) -> None:
    territories.add_territory(db, ACTOR, "T-1", "One")
    territories.assign_site(db, ACTOR, "T-1", "HTL-01", "north")
    rows = territories.unassigned_sites(db)
    assert [(r["customer_code"], r["site_code"]) for r in rows] == [
        ("HTL-01", "south"),
        ("HTL-02", "main"),
    ]
    report = territories.coverage_report(db, "2027-02-28")
    assert report["unassigned_site_count"] == 2


def test_workload_balance_imbalance_bps(db: Database, seeded: None) -> None:
    territories.add_territory(db, ACTOR, "T-1", "One")
    territories.add_territory(db, ACTOR, "T-2", "Two")
    territories.assign_site(db, ACTOR, "T-1", "HTL-01", "north")
    territories.assign_site(db, ACTOR, "T-2", "HTL-02", "main")
    for index, day in enumerate(["2027-02-01", "2027-02-03", "2027-02-05"], start=1):
        make_delivery(db, f"D-{index}", "HTL-01", "north", day)
    make_delivery(db, "D-4", "HTL-02", "main", "2027-02-01")
    balance = territories.workload_balance(db, "2027-02-28")
    assert balance["total_deliveries"] == 4
    assert balance["mean_deliveries_milli"] == 2000
    # Spread 3-1=2 against a mean of 2 is 10000 bps.
    assert balance["imbalance_bps"] == 10000
    rows = {row["territory_code"]: row for row in balance["territories"]}
    assert rows["T-1"]["share_bps"] == 7500
    assert rows["T-1"]["deviation_bps"] == 5000
    assert rows["T-2"]["share_bps"] == 2500
    assert rows["T-2"]["deviation_bps"] == -5000
    assert balance["unassigned_site_count"] == 1


def test_workload_balance_with_no_deliveries(db: Database, seeded: None) -> None:
    territories.add_territory(db, ACTOR, "T-1", "One")
    balance = territories.workload_balance(db, "2027-02-28")
    assert balance["total_deliveries"] == 0
    assert balance["imbalance_bps"] == 0
    assert balance["territories"][0]["share_bps"] == 0
