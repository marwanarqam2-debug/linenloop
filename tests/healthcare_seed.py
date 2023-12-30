"""Shared healthcare seeding, defined once for every healthcare test.

Seeds through domain creators only: a hospital with a site, thermal
items, active ward protocols, an active pack type, sterile packs via
a real sterilisation cycle, procedures, deliveries and wash batches
driven through their own state machines.
"""

from __future__ import annotations

from conftest import ACTOR, make_customer, make_item
from linenloop import pack_types, sterile_packs, sterilisation, ward_protocols
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.db import Database, Row
from linenloop.deliveries import (
    add_delivery_line,
    complete_delivery,
    dispatch_delivery,
    pick_delivery,
    plan_delivery,
)
from linenloop.inventory import move_stock, receive_stock
from linenloop.laundry import add_batch_line, advance_batch, create_batch, fail_batch
from linenloop.sites import add_site
from linenloop.theatre_procedures import (
    create_procedure,
    set_procedure_pack_line,
    set_procedure_status,
)

HOSPITAL = "HOSP-1"
SITE = "main"


def make_hospital(db: Database, code: str = HOSPITAL, site: str = SITE) -> None:
    make_customer(db, code=code, name="General Hospital", kind="hospital")
    add_site(db, ACTOR, code, site, "Main site")


def make_items(db: Database) -> None:
    make_item(
        db,
        code="GOWN-1",
        name="Theatre gown",
        category="gown",
        rental_cents=300,
        replacement_cents=5000,
        weight_grams=400,
        wash_program="thermal_disinfect",
    )
    make_item(
        db,
        code="SHT-H",
        name="Hospital sheet",
        rental_cents=185,
        replacement_cents=2400,
        weight_grams=650,
        wash_program="thermal_disinfect",
    )
    make_item(
        db,
        code="TWL-1",
        name="Ward towel",
        category="towel",
        rental_cents=90,
        replacement_cents=900,
        weight_grams=200,
        wash_program="standard",
    )


def seed_hospital(db: Database) -> None:
    make_hospital(db)
    make_items(db)


def make_protocol(
    db: Database,
    code: str = "PROTO-ICU",
    ward_type: str = "intensive_care",
    enhanced: bool = False,
    activate: bool = True,
    customer: str = HOSPITAL,
    site: str | None = SITE,
    program: str = "thermal_disinfect",
    audit_interval_days: int = 30,
    effective_from: str = "2027-01-01",
) -> Row:
    protocol = ward_protocols.create_protocol(
        db,
        ACTOR,
        code,
        customer,
        ward_type,
        f"{ward_type} protocol",
        program,
        24,
        12,
        24,
        effective_from,
        site_code=site,
        barrier_required=enhanced,
        sterile_required=True,
        enhanced=enhanced,
        surcharge_cents_per_kg=50 if enhanced else 0,
        audit_interval_days=audit_interval_days,
    )
    ward_protocols.set_protocol_requirement(db, ACTOR, code, "GOWN-1", 20, 10, sterile_item=True)
    ward_protocols.set_protocol_requirement(db, ACTOR, code, "SHT-H", 40, 20)
    if activate:
        protocol = ward_protocols.set_protocol_status(db, ACTOR, code, "active")
    return protocol


def make_pack_type(
    db: Database,
    code: str = "PACK-GOWN",
    price_cents: int = 2500,
    shelf_life_days: int = 90,
    method: str = "steam",
    activate: bool = True,
) -> Row:
    pack_types.create_pack_type(db, ACTOR, code, "Gown pack", method, shelf_life_days, price_cents)
    pack_types.set_pack_type_line(db, ACTOR, code, "GOWN-1", 2)
    pack_types.set_pack_type_line(db, ACTOR, code, "SHT-H", 1)
    if activate:
        return pack_types.set_pack_type_status(db, ACTOR, code, "active")
    return pack_types.get_pack_type(db, code)


def make_sterile_packs(
    db: Database,
    codes: list[str],
    pack_type: str = "PACK-GOWN",
    cycle: str = "CYC-1",
    finished_at: str = "2027-01-02T09:00",
    cost_cents: int = 1000,
) -> list[Row]:
    for code in codes:
        sterile_packs.assemble_pack(db, ACTOR, code, pack_type, "2027-01-01")
    sterilisation.create_cycle(
        db,
        ACTOR,
        cycle,
        "steam",
        "STER-1",
        "2027-01-02T08:00",
        codes,
        capacity_packs=50,
    )
    sterilisation.complete_cycle(
        db,
        ACTOR,
        cycle,
        finished_at,
        1340,
        300,
        30,
        "pass",
        cost_cents=cost_cents,
    )
    return [sterile_packs.get_pack(db, code) for code in codes]


def make_procedure(
    db: Database,
    code: str = "PROC-ORTHO",
    lines: tuple[tuple[str, int, bool], ...] = (("PACK-GOWN", 2, True),),
    duration: int = 90,
    turnover: int = 30,
) -> Row:
    create_procedure(db, ACTOR, code, "Orthopaedic case", "orthopaedic", duration, turnover)
    for pack_type, quantity, mandatory in lines:
        set_procedure_pack_line(db, ACTOR, code, pack_type, quantity, mandatory=mandatory)
    return set_procedure_status(db, ACTOR, code, "active")


def make_contract(db: Database, code: str = "C-HOSP") -> Row:
    add_contract(db, ACTOR, code, HOSPITAL, "2027-01-01", site_code=SITE)
    set_contract_line(db, ACTOR, code, "GOWN-1", 50)
    set_contract_line(db, ACTOR, code, "SHT-H", 100)
    set_contract_line(db, ACTOR, code, "TWL-1", 50)
    return set_contract_status(db, ACTOR, code, "active")


def make_delivery(
    db: Database,
    code: str = "D-HOSP-1",
    deliver: dict[str, int] | None = None,
    collect: dict[str, int] | None = None,
    damaged: dict[str, int] | None = None,
    on: str = "2027-02-01",
) -> Row:
    """A delivered delivery with exact actuals, stock seeded to match."""
    deliver = deliver if deliver is not None else {"GOWN-1": 12, "SHT-H": 25}
    collect = collect or {}
    for item, quantity in deliver.items():
        receive_stock(db, ACTOR, item, quantity)
    for item, quantity in collect.items():
        receive_stock(db, ACTOR, item, quantity)
        move_stock(db, ACTOR, item, "plant", "customer", quantity, customer_code=HOSPITAL)
    plan_delivery(db, ACTOR, code, "C-HOSP", on, allow_off_day=True)
    for item, quantity in deliver.items():
        add_delivery_line(db, ACTOR, code, item, "deliver", quantity)
    for item, quantity in collect.items():
        add_delivery_line(db, ACTOR, code, item, "collect", quantity)
    pick_delivery(db, ACTOR, code)
    dispatch_delivery(db, ACTOR, code)
    return complete_delivery(
        db,
        ACTOR,
        code,
        delivered=deliver,
        collected=collect,
        damaged=damaged or {},
    )


def make_wash_batch(
    db: Database,
    code: str = "WB-1",
    program: str = "thermal_disinfect",
    item: str = "GOWN-1",
    quantity: int = 10,
    fail: bool = False,
) -> Row:
    """A finished (or failed) wash batch with stock through the wash pool."""
    receive_stock(db, ACTOR, item, quantity)
    move_stock(db, ACTOR, item, "plant", "customer", quantity, customer_code=HOSPITAL)
    move_stock(db, ACTOR, item, "customer", "wash", quantity, customer_code=HOSPITAL)
    create_batch(db, ACTOR, code, program, capacity_grams=100000)
    add_batch_line(db, ACTOR, code, item, quantity)
    if fail:
        return fail_batch(db, ACTOR, code, reason="failed inspection")
    batch = advance_batch(db, ACTOR, code)
    for _ in range(3):
        batch = advance_batch(db, ACTOR, code)
    return batch
