"""Attire health checks, export spec and audit trail."""

from __future__ import annotations

from attire_seed import settled_world
from conftest import table_names
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_attire import attire_checks

ATTIRE_TABLES = {
    "attire_garments",
    "attire_ensembles",
    "attire_ensemble_pieces",
    "attire_members",
    "attire_seasons",
    "attire_wearers",
    "attire_bookings",
    "attire_deposit_entries",
    "attire_damage",
    "attire_fittings",
    "attire_alterations",
    "attire_cleaning",
}


def _by_name(db: Database) -> dict[str, dict[str, object]]:
    return {str(check["name"]): check for check in attire_checks(db, table_names(db))}


def test_health_clean_world_has_no_failures(db: Database) -> None:
    settled_world(db)
    checks = _by_name(db)
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["attire_booking_price"]["status"] == "ok"
    assert checks["attire_deposit_ledger"]["status"] == "ok"
    assert checks["attire_member_credits"]["status"] == "ok"


def test_health_catches_corrupt_rows(db: Database) -> None:
    # Raw writes the domain refuses, to prove the doctor notices.
    settled_world(db)
    db.execute("UPDATE attire_members SET credits_balance_cents = 999999 WHERE code = 'MEM-1'")
    db.execute("UPDATE attire_bookings SET net_cents = 1 WHERE code = 'BK-1'")
    checks = _by_name(db)
    assert checks["attire_member_credits"]["status"] == "fail"
    assert checks["attire_booking_price"]["status"] == "fail"

    db.execute("UPDATE attire_deposit_entries SET amount_cents = 1 WHERE kind = 'refunded'")
    db.execute(
        "UPDATE attire_damage SET charge_cents = 40000, approved_by = assessed_by"
        " WHERE code = 'DMG-1'"
    )
    checks = _by_name(db)
    assert checks["attire_deposit_ledger"]["status"] == "fail"
    assert checks["attire_damage_approval"]["status"] == "fail"


def test_export_spec_covers_tables(db: Database) -> None:
    assert EXPORT_VERSION == 71
    assert set(TABLES) >= ATTIRE_TABLES
    for table in ATTIRE_TABLES:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table


def test_mutations_are_audited(db: Database) -> None:
    settled_world(db)
    actions = {
        str(row["action"])
        for row in db.query("SELECT action FROM audit_log WHERE entity LIKE 'attire%'")
    }
    assert "attire_garment.create" in actions
    assert "attire_booking.create" in actions
    assert "attire_deposit.held" in actions
    assert "attire_deposit.applied" in actions
    assert "attire_damage.approve" in actions
    assert "attire_fitting.create" in actions
