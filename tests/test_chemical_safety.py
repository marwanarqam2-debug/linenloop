"""Segregation matrix, storage audit, bund sizing, scorecards."""

from __future__ import annotations

import pytest

from conftest import ACTOR, Cli, make_plant, received_chemco_order
from linenloop import chemical_safety, consumables, supplier_scorecard
from linenloop.db import Database
from linenloop.errors import ConflictError


def test_segregation_matrix() -> None:
    assert not chemical_safety.segregation_verdict("acid", "chlorine").compatible
    assert "gas" in chemical_safety.segregation_verdict("chlorine", "acid").reason
    assert chemical_safety.segregation_verdict("alkali", "alkali").compatible
    assert chemical_safety.segregation_verdict("general", "enzyme").compatible


def test_bund_requirement_takes_larger_basis() -> None:
    single = chemical_safety.bund_requirement([25000])
    assert single["required_bund_ml"] == 27500
    many = chemical_safety.bund_requirement([1000] * 20)
    assert many["required_bund_ml"] == 5000
    assert many["basis"] == "25% of total"
    with pytest.raises(ConflictError, match="at least one container"):
        chemical_safety.bund_requirement([])


@pytest.fixture()
def stored(db: Database) -> None:
    make_plant(db)
    consumables.add_consumable(
        db, ACTOR, "ACID-1", "Sour", "chemical", storage_location="STORE-A", hazard_class="acid"
    )
    consumables.add_consumable(
        db,
        ACTOR,
        "CHL-1",
        "Chlorine bleach",
        "chemical",
        storage_location="STORE-A",
        hazard_class="chlorine",
    )
    consumables.add_consumable(
        db, ACTOR, "ALK-1", "Alkali", "chemical", storage_location="STORE-B", hazard_class="alkali"
    )
    consumables.receive_consumable(
        db, ACTOR, "ACID-1", 40000, total_cost_cents=900, plant_code="NORTH"
    )


def test_storage_audit_and_bund_check(db: Database, stored: None) -> None:
    findings = chemical_safety.storage_audit(db)
    assert len(findings) == 1
    assert findings[0]["severity"] == "critical"
    checks = chemical_safety.location_bund_check(db, {"STORE-A": 15000})
    store_a = [row for row in checks if row["storage_location"] == "STORE-A"]
    assert any(row["verdict"] == "adequate" for row in store_a)
    summary = {row["hazard_class"]: row for row in chemical_safety.hazard_summary(db)}
    assert summary["acid"]["on_hand"] == 40000


def test_supplier_scorecard(db: Database) -> None:
    received_chemco_order(db)
    cards = supplier_scorecard.scorecard(db, "2027-01-01", "2027-01-31")
    chemco = cards[0]
    assert chemco["supplier_code"] == "CHEMCO"
    assert chemco["rejection_percent"] == 25.0
    assert chemco["components"]["quality"] == 0.0
    assert chemco["band"] in ("watch", "review", "approved")


def test_safety_cli(cli: Cli) -> None:
    cli.ok("purchasing-report", "storage-audit")
    cli.ok("purchasing-report", "hazard-summary")
    cli.ok(
        "purchasing-report",
        "scorecard",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-01-31",
    )
