"""Shared seeding for the workwear tests, through domain creators only.

One industrial customer with one site, two production wearers, one
uniform item, one inspector, and builders for the PPE / spec /
locker / cost-model fixtures each test file needs. Defined once so
a signature change touches this file, not every test module.
"""

from __future__ import annotations

from conftest import ACTOR, make_customer, make_item
from linenloop import locker_banks, personalisation_specs, ppe_assets, ppe_categories
from linenloop.db import Database, Row
from linenloop.sites import add_site
from linenloop.staff import add_staff
from linenloop.uniforms import add_wearer, set_fitting

CUSTOMER = "IND-01"
SITE = "plant-a"

MODEL_PARAMS: dict[str, object] = {
    "wearers": 50,
    "sets_per_wearer": 5,
    "washes_per_week_milli": 2000,
    "horizon_weeks": 52,
    "garment_purchase_cents": 6000,
    "garment_life_washes": 100,
    "home_water_cents": 10,
    "home_energy_cents": 20,
    "home_detergent_cents": 5,
    "home_machine_cents": 15,
    "home_labour_minutes": 12,
    "home_labour_rate_cents": 1200,
    "home_admin_cents_per_week": 100,
    "rental_cents_per_set_week": 300,
    "delivery_cents_per_week": 20000,
    "replacement_cents": 6000,
    "loss_bps_per_year": 500,
}


def seed_workwear(db: Database) -> None:
    """Customer, site, two wearers with fittings, item, inspector."""
    make_customer(db, code=CUSTOMER, name="Forge Works", kind="other")
    add_site(db, ACTOR, CUSTOMER, SITE, "Plant A")
    make_item(
        db,
        code="JKT-01",
        name="Work jacket",
        rental_cents=300,
        replacement_cents=6000,
        category="uniform",
    )
    add_wearer(db, ACTOR, "W-1", CUSTOMER, "Ada", site_code=SITE, department="production")
    add_wearer(db, ACTOR, "W-2", CUSTOMER, "Ben", site_code=SITE, department="production")
    set_fitting(db, ACTOR, "W-1", "JKT-01", "L", sets_issued=5, measured_on="2027-01-05")
    add_staff(db, ACTOR, "INS-1", "Ivy", "inspector")


def make_category(
    db: Database,
    code: str = "RESP",
    *,
    interval: int = 90,
    service_days: int | None = 1095,
    fit_test: bool = True,
) -> Row:
    return ppe_categories.add_category(
        db,
        ACTOR,
        code,
        "Respirator" if code == "RESP" else code.title(),
        "respiratory" if code == "RESP" else "body",
        interval,
        standard_ref="EN-140",
        max_service_days=service_days,
        requires_fit_test=fit_test,
    )


def make_requirement(
    db: Database, code: str = "REQ-RESP", category: str = "RESP", quantity: int = 1
) -> Row:
    return ppe_categories.add_requirement(
        db, ACTOR, code, CUSTOMER, category, quantity, "2027-01-01", site_code=SITE
    )


def make_asset(
    db: Database,
    code: str = "RESP-001",
    category: str = "RESP",
    manufactured_on: str = "2027-01-01",
    **kwargs: object,
) -> Row:
    return ppe_assets.add_asset(
        db,
        ACTOR,
        code,
        category,
        manufactured_on,
        **kwargs,  # type: ignore[arg-type]
    )


def make_spec(db: Database, code: str = "LOGO-1", *, approve: bool = True) -> Row:
    spec = personalisation_specs.add_spec(
        db,
        ACTOR,
        code,
        CUSTOMER,
        "Chest logo",
        "embroidery",
        "left_chest",
        80,
        40,
        "NAVY,WHITE",
        20,
        2500,
        450,
    )
    if approve:
        spec = personalisation_specs.set_spec_status(db, "pat", code, "active")
    return spec


def make_banks(db: Database) -> None:
    """One clean bank (4 lockers) and one soiled bank (4 lockers)."""
    locker_banks.add_bank(db, ACTOR, "BANK-C", CUSTOMER, SITE, "Clean bank")
    locker_banks.generate_lockers(db, ACTOR, "BANK-C", "CLN", 1, 4, "clean", 10)
    locker_banks.add_bank(db, ACTOR, "BANK-S", CUSTOMER, SITE, "Soiled bank")
    locker_banks.generate_lockers(db, ACTOR, "BANK-S", "SOL", 1, 4, "soiled", 10)
