"""Circular health checks, export spec and audit trail."""

from __future__ import annotations

from circular_seed import circular_world
from conftest import table_names
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_circular import circular_checks

CIRCULAR_TABLES = {
    "circular_partners",
    "circular_lots",
    "circular_partner_fibres",
    "circular_lot_fibres",
    "circular_sorting_runs",
    "circular_sorting_outcomes",
    "circular_shipments",
    "circular_custody",
    "circular_output_batches",
    "circular_epr_obligations",
    "circular_epr_placements",
    "circular_claims",
}


def _by_name(db: Database) -> dict[str, dict[str, object]]:
    return {str(check["name"]): check for check in circular_checks(db, table_names(db))}


def test_health_clean_world_has_no_failures(db: Database) -> None:
    circular_world(db)
    checks = _by_name(db)
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["circular_lot_composition"]["status"] == "ok"
    assert checks["circular_claim_ceiling"]["status"] == "ok"
    assert checks["circular_epr_fee"]["status"] == "ok"


def test_health_catches_corrupt_rows(db: Database) -> None:
    # Raw writes the domain refuses, to prove the doctor notices.
    circular_world(db)
    db.execute("UPDATE circular_lot_fibres SET share_bps = 6001 WHERE fibre_kind = 'cotton'")
    db.execute(
        "UPDATE circular_sorting_outcomes SET grams = grams + 1 WHERE outcome_kind = 'recycle'"
    )
    checks = _by_name(db)
    assert checks["circular_lot_composition"]["status"] == "fail"
    assert checks["circular_sorting_reconciliation"]["status"] == "fail"

    db.execute("UPDATE circular_shipments SET received_grams = grams + 1 WHERE code = 'SHP-REC'")
    db.execute("UPDATE circular_custody SET to_party = 'NOWHERE' WHERE seq = 1")
    checks = _by_name(db)
    assert checks["circular_shipment_receipt"]["status"] == "fail"
    assert checks["circular_custody_chain"]["status"] == "fail"

    db.execute("UPDATE circular_claims SET claimed_grams = 400001 WHERE code = 'CLM-1'")
    db.execute(
        "UPDATE circular_epr_obligations SET fee_cents = fee_cents + 1 WHERE code = 'EPR-GB-1'"
    )
    checks = _by_name(db)
    assert checks["circular_claim_ceiling"]["status"] == "fail"
    assert checks["circular_epr_fee"]["status"] == "fail"


def test_export_spec_covers_tables(db: Database) -> None:
    assert EXPORT_VERSION == 72
    assert set(TABLES) >= CIRCULAR_TABLES
    for table in CIRCULAR_TABLES:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table


def test_mutations_are_audited(db: Database) -> None:
    circular_world(db)
    actions = {
        str(row["action"])
        for row in db.query("SELECT action FROM audit_log WHERE entity LIKE 'circular%'")
    }
    assert "circular_partner.create" in actions
    assert "circular_lot.seal" in actions
    assert "circular_sorting_run.complete" in actions
    assert "circular_shipment.receive" in actions
    assert "circular_output_batch.verified" in actions
    assert "circular_claim.publish" in actions
    assert "circular_epr_obligation.settle" in actions
    actors = {
        str(row["actor"])
        for row in db.query(
            "SELECT actor FROM audit_log WHERE action = 'circular_epr_obligation.settle'"
        )
    }
    assert actors == {"jo"}
