"""Shared seeding for the defence and emergency-services tests.

Everything seeds through the real domain paths, so figures are the
ones production code produces:

* kit FIELD-KIT at 100 personnel with 10% spares: 220 blankets and
  110 sheets, 330 pieces, wash value 24,200c, replacement 462,000c;
* deployment DEP-1 returned two days late grading blanket
  200 good/10 damaged/10 lost and sheet 105/5/0 at 25% damage:
  damage 5,250c, loss 15,000c, late 2,420c (5% of wash per day),
  charges 22,670c;
* fire issue ISS-1: one contaminated tunic, decon cost 900c, and a
  5,000c contract minimum that bills 5,000c on 900c of activity;
* stockpile REG-1 holding 100 blankets against two 100-piece relief
  demands at priorities 5 and 1: the exact split is 83/17.
"""

from __future__ import annotations

from linenloop import (
    defence_contracts,
    defence_deployments,
    defence_issues,
    defence_kits,
    defence_programmes,
    defence_relief,
    defence_stockpiles,
    defence_units,
)
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.items import add_item

ACTOR = "sam"
REVIEWER = "rue"
KIT_PIECES = 330
KIT_WASH_CENTS = 24_200
KIT_REPLACEMENT_CENTS = 462_000
DEPLOYMENT_CHARGES_CENTS = 22_670


def catalogue(db: Database) -> None:
    add_customer(db, ACTOR, "MOD-01", "Ministry Estates", "other")
    add_customer(db, ACTOR, "FIRE-01", "County Fire Service", "other")
    add_item(db, ACTOR, "BLANKET", "Field blanket", "blanket", 80, 1500)
    add_item(db, ACTOR, "SHEET-D", "Cot sheet", "sheet", 60, 1200)
    add_item(db, ACTOR, "TUNIC", "Fire tunic", "uniform", 120, 4000)
    add_item(db, ACTOR, "TROUSER", "Fire trouser", "uniform", 100, 3000)


def army(db: Database) -> None:
    """Battalion, active laundry contract, priced kit lines."""
    catalogue(db)
    defence_units.add_unit(
        db,
        ACTOR,
        "BN-1",
        "MOD-01",
        "1st Battalion",
        "army",
        personnel=120,
        location="North Barracks",
    )
    defence_contracts.add_contract(
        db,
        ACTOR,
        "LAUN-1",
        "BN-1",
        "laundry",
        "2027-01-01",
        ends_on="2027-12-31",
        turnaround_hours=72,
        urgency_bps=500,
        min_charge_cents=10_000,
    )
    defence_contracts.add_contract_line(db, ACTOR, "LAUN-1", "BLANKET", 80, 1500, par_pieces=300)
    defence_contracts.add_contract_line(db, ACTOR, "LAUN-1", "SHEET-D", 60, 1200, par_pieces=150)
    defence_contracts.set_contract_status(db, ACTOR, "LAUN-1", "active")
    defence_kits.add_kit(db, ACTOR, "FIELD-KIT", "LAUN-1", "Field kit", spare_bps=1000)
    defence_kits.add_kit_line(db, ACTOR, "FIELD-KIT", "BLANKET", 2)
    defence_kits.add_kit_line(db, ACTOR, "FIELD-KIT", "SHEET-D", 1)


def planned_deployment(db: Database, code: str = "DEP-1") -> None:
    army(db)
    defence_deployments.add_deployment(
        db,
        ACTOR,
        code,
        "FIELD-KIT",
        100,
        "2027-03-01",
        "2027-03-20",
        damage_bps=2500,
    )


def issued_deployment(db: Database, code: str = "DEP-1") -> None:
    planned_deployment(db, code)
    defence_deployments.issue_deployment(
        db, ACTOR, code, "2027-03-01", {"BLANKET": 220, "SHEET-D": 110}
    )


def closed_deployment(db: Database, code: str = "DEP-1") -> None:
    issued_deployment(db, code)
    defence_deployments.set_deployment_status(db, ACTOR, code, "deployed")
    defence_deployments.return_deployment(
        db,
        ACTOR,
        code,
        "2027-03-22",
        {"BLANKET": (200, 10, 10), "SHEET-D": (105, 5, 0)},
    )
    defence_deployments.set_deployment_status(db, ACTOR, code, "closed", on="2027-03-22")


def fire(db: Database) -> None:
    """Fire station, uniform contract and programme with set lines."""
    catalogue(db)
    defence_units.add_unit(
        db,
        ACTOR,
        "FS-1",
        "FIRE-01",
        "Northgate Fire Station",
        "fire",
        personnel=40,
        location="Northgate",
    )
    defence_contracts.add_contract(
        db,
        ACTOR,
        "UNI-1",
        "FS-1",
        "uniform",
        "2027-01-01",
        turnaround_hours=72,
        min_charge_cents=5000,
    )
    defence_contracts.add_contract_line(db, ACTOR, "UNI-1", "TUNIC", 120, 4000)
    defence_contracts.add_contract_line(db, ACTOR, "UNI-1", "TROUSER", 100, 3000)
    defence_contracts.set_contract_status(db, ACTOR, "UNI-1", "active")
    defence_programmes.add_programme(
        db,
        ACTOR,
        "FIRE-UNI",
        "UNI-1",
        "Firefighter uniform",
        40,
        sets_per_wearer=2,
        turnaround_days=3,
        decon_protocol="enhanced",
        damage_bps=2000,
    )
    defence_programmes.add_programme_line(db, ACTOR, "FIRE-UNI", "TUNIC", 1)
    defence_programmes.add_programme_line(db, ACTOR, "FIRE-UNI", "TROUSER", 1)


def contaminated_issue(db: Database, code: str = "ISS-1") -> None:
    fire(db)
    defence_issues.add_issue(db, ACTOR, code, "FIRE-UNI", "FF-17", "2027-04-01")
    defence_issues.return_issue(
        db,
        ACTOR,
        code,
        "2027-04-03",
        {"TUNIC": (0, 1, 0, 0), "TROUSER": (1, 0, 0, 0)},
    )


def relief(db: Database) -> None:
    """Stockpile with 100 blankets; two competing 100-piece demands."""
    catalogue(db)
    defence_stockpiles.add_stockpile(
        db,
        ACTOR,
        "REG-1",
        "Regional relief store",
        "regional",
        "Depot 4",
        capacity_pieces=1000,
    )
    defence_stockpiles.set_stockpile_line(db, ACTOR, "REG-1", "BLANKET", 200, unit_cost_cents=1400)
    defence_stockpiles.record_movement(
        db,
        ACTOR,
        "REG-1",
        "BLANKET",
        "receipt",
        100,
        "2027-05-01",
        reference="GRN-1",
    )
    defence_relief.add_relief_op(
        db,
        ACTOR,
        "FLOOD-1",
        "River flood",
        "flood",
        "Lowtown",
        "2027-05-02",
        beneficiaries=2000,
        priority=5,
    )
    defence_relief.add_relief_demand(db, ACTOR, "FLOOD-1", "BLANKET", 100)
    defence_relief.set_relief_status(db, ACTOR, "FLOOD-1", "mobilising")
    defence_relief.add_relief_op(
        db,
        ACTOR,
        "STORM-1",
        "Coastal storm",
        "storm",
        "Portside",
        "2027-05-02",
        beneficiaries=500,
        priority=1,
    )
    defence_relief.add_relief_demand(db, ACTOR, "STORM-1", "BLANKET", 100)
    defence_relief.set_relief_status(db, ACTOR, "STORM-1", "mobilising")
    defence_relief.set_relief_status(db, ACTOR, "STORM-1", "active")
