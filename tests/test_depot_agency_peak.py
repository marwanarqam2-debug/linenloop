"""Agency kits and charges, peak demand, charge apportionment."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from depot_seed import SECOND, agency_out, depot_world, peak_plan
from linenloop import depot_agency, depot_demand, depot_sites
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_kit_economics_derive_from_lines(db: Database) -> None:
    depot_world(db)
    kit = depot_agency.get_kit(db, "KIT-1")
    assert kit["garments_per_kit"] == 4
    assert kit["kit_charge_cents"] == 1600
    assert kit["replacement_total_cents"] == 14_500
    assert kit["kits_available"] == 30


def test_agency_return_full_refund_identity(db: Database) -> None:
    depot_world(db)
    agency_out(db)
    returned = depot_agency.return_kit(db, ACTOR, "AGI-1", 4, "2027-12-24")
    assert returned["missing_garments"] == 0
    assert returned["deposit_applied_cents"] == 1600
    assert returned["refund_cents"] == 3400
    assert returned["balance_cents"] == 0
    with pytest.raises(ConflictError, match="second person"):
        depot_agency.close_issue(db, ACTOR, "AGI-1", "2027-12-27")
    closed = depot_agency.close_issue(db, SECOND, "AGI-1", "2027-12-27")
    assert closed["status"] == "closed"


def test_agency_missing_garments_balance_and_waiver(db: Database) -> None:
    depot_world(db)
    agency_out(db)
    # 1 of 4 garments missing: a quarter of 14500 is 3625; charge
    # 1600 + 3625 = 5225 owing against a 5000 deposit leaves 225.
    returned = depot_agency.return_kit(db, ACTOR, "AGI-1", 3, "2027-12-24")
    assert returned["missing_charge_cents"] == 3625
    assert returned["deposit_applied_cents"] == 5000
    assert returned["refund_cents"] == 0
    assert returned["balance_cents"] == 225
    with pytest.raises(ConflictError, match="still owes"):
        depot_agency.close_issue(db, SECOND, "AGI-1", "2027-12-27")
    closed = depot_agency.close_issue(db, SECOND, "AGI-1", "2027-12-27", waive_cents=225)
    assert closed["net_balance_cents"] == 0


def test_agency_stock_and_live_issue_guards(db: Database) -> None:
    depot_world(db)
    depot_agency.add_kit(
        db,
        ACTOR,
        "KIT-SMALL",
        "DPT-1",
        "AGC-02",
        "driver",
        "Driver kit",
        stock_count=1,
        deposit_cents=1000,
    )
    depot_agency.add_kit_line(db, ACTOR, "KIT-SMALL", "POLO", "Polo", 1, 300, 2000)
    depot_agency.set_kit_status(db, ACTOR, "KIT-SMALL", "active")
    depot_agency.issue_kit(
        db,
        ACTOR,
        "AGI-S1",
        "KIT-SMALL",
        "AGW-09",
        "Sam Agency",
        "2027-11-01",
        "2027-11-30",
    )
    with pytest.raises(ConflictError, match="none is on the shelf"):
        depot_agency.issue_kit(
            db,
            ACTOR,
            "AGI-S2",
            "KIT-SMALL",
            "AGW-10",
            "Sue Agency",
            "2027-11-01",
            "2027-11-30",
        )
    agency_out(db)
    with pytest.raises(ConflictError, match="already holds live"):
        depot_agency.issue_kit(
            db,
            ACTOR,
            "AGI-2",
            "KIT-1",
            "AGW-01",
            "Alex Agency",
            "2027-11-02",
            "2027-12-24",
        )
    with pytest.raises(ValidationError, match="exceeds the 4"):
        depot_agency.return_kit(db, ACTOR, "AGI-1", 5, "2027-12-24")


def test_peak_plan_totals_confirm_and_check(db: Database) -> None:
    depot_world(db)
    peak_plan(db)
    plan = depot_demand.get_plan(db, "PEAK-1")
    assert plan["uplift_bps"] == 8000
    assert plan["worker_weeks"] == 83
    assert plan["peak_workers"] == 35
    assert plan["total_sets"] == 249
    assert plan["total_charge_cents"] == 132_800
    check = depot_demand.peak_check(db, "PEAK-1")
    assert check["shortfall_kits"] == 5
    assert check["ready"] is False
    with pytest.raises(ConflictError, match="second person"):
        depot_demand.confirm_plan(db, ACTOR, "PEAK-1", "2027-10-15")
    confirmed = depot_demand.confirm_plan(db, SECOND, "PEAK-1", "2027-10-15")
    assert confirmed["status"] == "confirmed"
    with pytest.raises(StateError, match="draft plan"):
        depot_demand.add_plan_line(db, ACTOR, "PEAK-1", "2027-11-22", 10)


def test_peak_plan_guards(db: Database) -> None:
    depot_world(db)
    with pytest.raises(ValidationError, match="trough"):
        depot_demand.add_plan(
            db,
            ACTOR,
            "PEAK-X",
            "DPT-1",
            "KIT-1",
            "Backwards",
            "2027-11-01",
            "2027-12-31",
            90,
            50,
        )
    depot_agency.add_kit(
        db,
        ACTOR,
        "KIT-2",
        "DPT-2",
        "AGC-01",
        "warehouse",
        "South kit",
        stock_count=10,
        deposit_cents=1000,
    )
    depot_agency.add_kit_line(db, ACTOR, "KIT-2", "POLO", "Polo", 1, 300, 2000)
    depot_agency.set_kit_status(db, ACTOR, "KIT-2", "active")
    with pytest.raises(ValidationError, match="own depot"):
        depot_demand.add_plan(
            db,
            ACTOR,
            "PEAK-Y",
            "DPT-1",
            "KIT-2",
            "Wrong depot",
            "2027-11-01",
            "2027-12-31",
            50,
            90,
        )
    peak_plan(db)
    with pytest.raises(ValidationError, match="peak headcount"):
        depot_demand.add_plan_line(db, ACTOR, "PEAK-1", "2027-11-22", 95)
    with pytest.raises(ValidationError, match="outside plan"):
        depot_demand.add_plan_line(db, ACTOR, "PEAK-1", "2028-01-05", 10)


def test_charge_run_apportions_exactly(db: Database) -> None:
    depot_world(db)
    depot_sites.add_depot(db, ACTOR, "DPT-3", "East cross-dock", "cross_dock")
    depot_demand.add_charge_run(
        db, ACTOR, "CHG-1", "November depot laundry", "2027-11-01", "2027-11-30", 100
    )
    for depot in ("DPT-1", "DPT-2", "DPT-3"):
        depot_demand.add_charge_line(db, ACTOR, "CHG-1", depot, 1)
    with pytest.raises(ConflictError, match="second person"):
        depot_demand.finalise_charge_run(db, ACTOR, "CHG-1", "2027-12-05")
    run = depot_demand.finalise_charge_run(db, SECOND, "CHG-1", "2027-12-05")
    amounts = {line["depot_code"]: line["amount_cents"] for line in run["lines"]}
    shares = {line["depot_code"]: line["share_bps"] for line in run["lines"]}
    # Largest remainder, ties by depot code: 100 over three equals.
    assert amounts == {"DPT-1": 34, "DPT-2": 33, "DPT-3": 33}
    assert shares == {"DPT-1": 3334, "DPT-2": 3333, "DPT-3": 3333}
    assert sum(amounts.values()) == 100
    assert sum(shares.values()) == 10_000
    with pytest.raises(StateError, match="draft run"):
        depot_demand.add_charge_line(db, ACTOR, "CHG-1", "DPT-1", 5)


def test_charge_run_weighted_split(db: Database) -> None:
    depot_world(db)
    depot_demand.add_charge_run(
        db, ACTOR, "CHG-2", "Peak worker-weeks", "2027-11-01", "2027-11-30", 100_001
    )
    depot_demand.add_charge_line(db, ACTOR, "CHG-2", "DPT-1", 83)
    depot_demand.add_charge_line(db, ACTOR, "CHG-2", "DPT-2", 17)
    run = depot_demand.finalise_charge_run(db, SECOND, "CHG-2", "2027-12-05")
    amounts = {line["depot_code"]: line["amount_cents"] for line in run["lines"]}
    assert amounts == {"DPT-1": 83_001, "DPT-2": 17_000}
