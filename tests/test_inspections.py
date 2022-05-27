"""Inspections: plan decision, critical override, disposition moves."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_item, make_plant
from linenloop import defects, inspections, inventory
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


@pytest.fixture()
def seeded(db: Database) -> None:
    make_plant(db)
    make_item(db)
    inventory.receive_stock(db, ACTOR, "SHT-Q", 500, plant_code="NORTH")
    defects.add_defect_code(db, ACTOR, "STN-01", "Stain", "stain")
    defects.add_defect_code(db, ACTOR, "FOD-01", "Foreign object", "foreign_object", "critical")


def test_accepted_lot_releases_without_stock_move(db: Database, seeded: None) -> None:
    opened = inspections.open_inspection(
        db, ACTOR, "QC-1", 500, plant_code="NORTH", item_code="SHT-Q", inspector="ivy"
    )
    assert opened["sample_size"] == 80
    inspections.record_defects(db, ACTOR, "QC-1", {"STN-01": 1})
    closed = inspections.close_inspection(db, ACTOR, "QC-1")
    assert closed["decision"] == "accept"
    assert closed["disposition"] == "release"
    assert inventory.pool_balance(db, "SHT-Q", "plant", plant_code="NORTH") == 500


def test_rejected_lot_rewash_moves_whole_lot(db: Database, seeded: None) -> None:
    inspections.open_inspection(db, ACTOR, "QC-1", 500, plant_code="NORTH", item_code="SHT-Q")
    inspections.record_defects(db, ACTOR, "QC-1", {"STN-01": 40})
    with pytest.raises(ConflictError, match="cannot be released"):
        inspections.close_inspection(db, ACTOR, "QC-1", "release")
    closed = inspections.close_inspection(db, ACTOR, "QC-1", "rewash")
    assert closed["decision"] == "reject"
    assert inventory.pool_balance(db, "SHT-Q", "plant", plant_code="NORTH") == 0
    assert inventory.pool_balance(db, "SHT-Q", "wash", plant_code="NORTH") == 500


def test_critical_defect_rejects_clean_sample(db: Database, seeded: None) -> None:
    inspections.open_inspection(db, ACTOR, "QC-1", 500, plant_code="NORTH", item_code="SHT-Q")
    inspections.record_defects(db, ACTOR, "QC-1", {"FOD-01": 1})
    closed = inspections.close_inspection(db, ACTOR, "QC-1")
    assert closed["decision"] == "reject"
    assert closed["disposition"] == "quarantine"
    assert closed["critical_defects"] == 1


def test_defects_cannot_exceed_sample(db: Database, seeded: None) -> None:
    inspections.open_inspection(db, ACTOR, "QC-1", 100)
    with pytest.raises(ConflictError, match="more than the sample"):
        inspections.record_defects(db, ACTOR, "QC-1", {"STN-01": 33})
    # The failed recording rolled back entirely.
    assert inspections.get_inspection(db, "QC-1")["defects_found"] == 0
    inspections.cancel_inspection(db, ACTOR, "QC-1")
    with pytest.raises(StateError, match="cancelled"):
        inspections.record_defects(db, ACTOR, "QC-1", {"STN-01": 1})
    assert [i["code"] for i in inspections.list_inspections(db, status="cancelled")] == ["QC-1"]
