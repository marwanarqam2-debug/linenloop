"""Shared seeding for the ESG tests, in one place.

Everything seeds through the real domain paths -- plant, item,
customers, contracts, a finished wash batch with recorded metering,
emission factors, scope mappings and completed deliveries -- so the
figures are the ones production code produces:

* batch B-1: 40 pieces at 1 kg = 40 kg load, finished 2027-01-15,
  metering gas 10 units, energy 20 kWh, water 400 litres;
* factors gas 2000 g/unit, energy 400 g/unit, water 1 g/unit, so
  scope 1 = 20,000 g, scope 2 = 8,000 g, scope 3 = 400 g and the
  January total is exactly 28,400 g = 28,400,000 milli-grams;
* deliveries in January: 30 pieces to HTL-01, 10 to HTL-02, so
  delivered-weight allocation splits 75/25 exactly.
"""

from __future__ import annotations

from conftest import make_contract, make_customer, make_item, make_plant
from linenloop import esg_definitions, esg_reports, esg_scopes, inventory, laundry, telemetry
from linenloop.db import Database, Row
from linenloop.deliveries import (
    add_delivery_line,
    complete_delivery,
    dispatch_delivery,
    pick_delivery,
    plan_delivery,
)
from linenloop.sustainability import set_emission_factor

ACTOR = "sam"
REVIEWER = "rue"
PERIOD = ("2027-01-01", "2027-01-31")
TOTAL_GRAMS_MILLI = 28_400_000


def plant_and_item(db: Database) -> None:
    make_plant(db)
    make_item(db, weight_grams=1000)
    inventory.receive_stock(db, ACTOR, "SHT-Q", 500, plant_code="NORTH")


def washed_batch(
    db: Database,
    code: str = "B-1",
    finished_on: str = "2027-01-15",
    pieces: int = 40,
    gas_milli: int = 10_000,
    energy_milli: int = 20_000,
    water_milli: int = 400_000,
) -> None:
    """One finished batch with metering, backdated to ``finished_on``.

    The laundry domain stamps ``finished_at`` with the wall clock and
    offers no backdating, so the seed moves it with a raw update --
    the state (a batch finished in a past reporting period) is one
    the domain cannot produce on demand in a test.
    """
    inventory.move_stock(db, ACTOR, "SHT-Q", "plant", "wash", pieces, plant_code="NORTH")
    laundry.create_batch(db, ACTOR, code, "standard", 100000, plant_code="NORTH")
    laundry.add_batch_line(db, ACTOR, code, "SHT-Q", pieces)
    for _ in range(4):
        laundry.advance_batch(db, ACTOR, code)
    with db.write():
        db.execute(
            "UPDATE wash_batches SET finished_at = ? WHERE code = ?",
            (f"{finished_on}T12:00:00+00:00", code),
        )
    for kind, quantity in (
        ("gas", gas_milli),
        ("energy", energy_milli),
        ("water", water_milli),
    ):
        if quantity:
            telemetry.record_batch_metering(db, ACTOR, code, kind, quantity, finished_on)


def utility_rates(db: Database) -> None:
    for kind in ("gas", "energy", "water", "steam", "chemical"):
        telemetry.set_utility_rate(db, ACTOR, kind, 1000, "2026-01-01")


def factors(db: Database, water: bool = True) -> None:
    set_emission_factor(db, ACTOR, "gas", 2000, "2027-01-01", "operator gas factor 2027")
    set_emission_factor(db, ACTOR, "energy", 400, "2027-01-01", "operator grid factor 2027")
    if water:
        set_emission_factor(db, ACTOR, "water", 1, "2027-01-01", "operator water factor 2027")


def mappings(db: Database, water: bool = True) -> None:
    esg_scopes.add_scope_mapping(
        db, ACTOR, "gas", 1, "stationary_combustion", "2027-01-01", "boiler gas burned on site"
    )
    esg_scopes.add_scope_mapping(
        db, ACTOR, "energy", 2, "purchased_electricity", "2027-01-01", "grid electricity"
    )
    if water:
        esg_scopes.add_scope_mapping(
            db, ACTOR, "water", 3, "purchased_goods", "2027-01-01", "purchased water supply"
        )


def january_plant(db: Database, water_factor: bool = True, water_mapping: bool = True) -> None:
    """Plant, batch, rates, factors and mappings for January 2027."""
    plant_and_item(db)
    utility_rates(db)
    washed_batch(db)
    factors(db, water=water_factor)
    mappings(db, water=water_mapping)


def definition(
    db: Database, code: str = "ESG-2027", scopes: str = "1,2,3", plant: str = "NORTH"
) -> Row:
    return esg_definitions.add_definition(
        db,
        ACTOR,
        code,
        "Annual ESG report",
        "GHG Protocol",
        "operational_control",
        plant,
        scopes,
        "Metered batch quantities x operator factors in force on finish date",
    )


def january_report(db: Database, code: str = "RPT-2027-01") -> Row:
    definition(db)
    return esg_reports.generate_report(db, ACTOR, code, "ESG-2027", *PERIOD)


def customers_with_deliveries(db: Database) -> None:
    """HTL-01 delivered 30 pieces, HTL-02 delivered 10, in January."""
    for customer, contract, delivery, quantity in (
        ("HTL-01", "C-1", "D-1", 30),
        ("HTL-02", "C-2", "D-2", 10),
    ):
        make_customer(db, code=customer, name=f"{customer} Hotel")
        make_contract(db, code=contract, customer_code=customer)
        plan_delivery(db, ACTOR, delivery, contract, "2027-01-20")
        add_delivery_line(db, ACTOR, delivery, "SHT-Q", "deliver", quantity)
        pick_delivery(db, ACTOR, delivery)
        dispatch_delivery(db, ACTOR, delivery)
        complete_delivery(db, ACTOR, delivery, delivered={"SHT-Q": quantity})


def finalised_january_report(db: Database) -> Row:
    """January report taken through pack, checklist and finalisation."""
    from linenloop import esg_disclosure, esg_evidence, esg_reports

    report = january_report(db)
    esg_evidence.create_pack(db, ACTOR, "PACK-2027-01", "RPT-2027-01")
    esg_evidence.seal_pack(db, ACTOR, "PACK-2027-01", "2027-02-12")
    esg_disclosure.add_disclosure_item(
        db, ACTOR, "DISC-305-1", "ESG-2027", "GRI 305-1", "Direct (scope 1) GHG emissions"
    )
    esg_disclosure.assess_disclosure(
        db, ACTOR, "RPT-2027-01", "DISC-305-1", "complete", "Scope 1 line", "2027-02-13"
    )
    esg_disclosure.signoff_disclosure(db, REVIEWER, "RPT-2027-01", "DISC-305-1", "2027-02-14")
    assert report["status"] == "draft"
    return esg_reports.finalise_report(db, ACTOR, "RPT-2027-01", "2027-02-15")
