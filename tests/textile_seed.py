"""Seeding helpers shared by the textile test modules.

One canonical cloth (SHT-Q, 60/40 cotton-polyester percale, approved
SPEC-1 from 2027-01-01) and two programmes -- a gentle standard wash
the spec passes and a hot alkaline one it refuses -- so each test
states only what it varies.
"""

from __future__ import annotations

from typing import Any

from conftest import ACTOR, make_item
from linenloop import textile_programmes as prog
from linenloop import textile_specs as specs
from linenloop.db import Database, Row
from linenloop.defects import add_defect_code
from linenloop.inspections import open_inspection, record_defects
from linenloop.inventory import move_stock, receive_stock
from linenloop.laundry import add_batch_line, create_batch
from linenloop.repair_execution import record_repair_work, start_repair
from linenloop.repairs import (
    add_repair_line,
    create_repair_order,
    inspect_repair_line,
)

SPEC_DEFAULTS: dict[str, Any] = {
    "blend": "cotton=60,polyester=40",
    "weave": "percale",
    "gsm": 140,
    "effective_from": "2027-01-01",
    "thread_count": 200,
    "finishes": "sanforised,softener",
}


def seed_item(db: Database, code: str = "SHT-Q", **kwargs: Any) -> Row:
    kwargs.setdefault("weight_grams", 650)
    return make_item(db, code=code, **kwargs)


def seed_spec(
    db: Database, code: str = "SPEC-1", item: str = "SHT-Q", approve: bool = True, **kwargs: Any
) -> Row:
    values = {**SPEC_DEFAULTS, **kwargs}
    row = specs.add_spec(db, ACTOR, code, item, **values)
    if approve:
        row = specs.approve_spec(db, "pat", code, on="2027-01-02")
    return row


def seed_cloth(db: Database, **spec_kwargs: Any) -> Row:
    seed_item(db)
    return seed_spec(db, **spec_kwargs)


def seed_programme(db: Database, code: str = "PROG-STD", **kwargs: Any) -> Row:
    values: dict[str, Any] = {
        "name": "Standard wash",
        "wash_program": "standard",
        "temp_c": 55,
        "ph_tenths": 100,
        "duration_minutes": 45,
        "mechanical_action": "normal",
        "chemicals": "detergent=8,alkali=10,peroxide_bleach=5",
    }
    values.update(kwargs)
    return prog.add_programme(db, ACTOR, code, **values)


def seed_hot_programme(db: Database, code: str = "PROG-HOT") -> Row:
    return seed_programme(
        db,
        code,
        name="Whites hot",
        wash_program="whites_hot",
        temp_c=75,
        ph_tenths=125,
        duration_minutes=50,
        mechanical_action="vigorous",
        chemicals="alkali=30,chlorine_bleach=10,detergent=8",
    )


def seed_batch(
    db: Database,
    code: str = "B-1",
    item: str = "SHT-Q",
    program: str = "standard",
    quantity: int = 10,
) -> Row:
    create_batch(db, ACTOR, code, program, capacity_grams=100000)
    return add_batch_line(db, ACTOR, code, item, quantity)


def seed_defects(db: Database) -> None:
    add_defect_code(db, ACTOR, "TEAR-EDGE", "Edge tear", "tear", "major")
    add_defect_code(db, ACTOR, "SEAM-OPEN", "Open seam", "seam", "critical")
    add_defect_code(db, ACTOR, "STAIN-GREY", "Grey stain", "stain", "minor")


def seed_inspection(
    db: Database,
    code: str = "INSP-1",
    on: str = "2027-02-01",
    defects: dict[str, int] | None = None,
    item: str = "SHT-Q",
    lot_size: int = 1000,
) -> Row:
    row = open_inspection(db, ACTOR, code, lot_size, item_code=item, inspected_on=on)
    if defects:
        record_defects(db, ACTOR, code, defects)
    return row


def seed_repair(
    db: Database,
    code: str = "RO-1",
    item: str = "SHT-Q",
    quantity: int = 10,
    repairable: int = 8,
    condemned: int = 2,
    labour_minutes: int = 240,
    parts_cents: int = 1600,
    rate_cents: int = 3000,
) -> Row:
    """A repair order in progress: stock reserved, sorted, bench work done.

    Defaults: 8 repaired pieces costing 240 min at 3000c/h (12000c)
    plus 1600c parts = 13600c, i.e. 1700c per repaired piece.
    """
    receive_stock(db, ACTOR, item, quantity)
    move_stock(db, ACTOR, item, "plant", "repair", quantity)
    create_repair_order(db, ACTOR, code, labour_rate_cents_per_hour=rate_cents)
    add_repair_line(db, ACTOR, code, item, quantity)
    inspect_repair_line(db, ACTOR, code, item, repairable=repairable, condemned=condemned)
    start_repair(db, ACTOR, code)
    return record_repair_work(
        db,
        ACTOR,
        code,
        item,
        labour_minutes=labour_minutes,
        parts_cents=parts_cents,
        repaired=repairable,
    )
