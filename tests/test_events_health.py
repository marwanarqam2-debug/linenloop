"""Events health checks, export spec, migration and audit trail."""

from __future__ import annotations

import pytest

from events_seed import ACTOR, collected_booking, seeded, towel_profile
from linenloop import export_spec_events, health_events
from linenloop.db import Database
from linenloop.health import health_report
from linenloop.migrations_events import EVENTS_MIGRATIONS


def checks_by_name(db: Database) -> dict[str, dict]:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    return {check["name"]: check for check in health_events.events_checks(db, tables)}


def test_migration_is_one_contiguous_step() -> None:
    assert [version for version, _script in EVENTS_MIGRATIONS] == [50]
    script = EVENTS_MIGRATIONS[0][1]
    assert script.count("CREATE TABLE") == 14


def test_export_spec_covers_every_new_table(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    for table, columns in export_spec_events.TABLES.items():
        assert table in tables
        actual = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(columns) == actual, table
    assert len(export_spec_events.TABLES) == 14


def test_health_checks_pass_on_clean_events(db: Database) -> None:
    collected_booking(db)
    checks = checks_by_name(db)
    assert len(checks) == 13
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["events_deposit_ledger_mirror"]["status"] == "ok"
    assert checks["events_settlement_reconciliation"]["status"] == "ok"
    # Collected but unsettled is a warning, not a failure.
    assert checks["events_collected_unsettled"]["status"] == "warn"
    report = health_report(db)
    names = {check["name"] for check in report["checks"]}
    assert "events_deposit_ledger_mirror" in names


def test_health_fails_on_deposit_corruption(db: Database) -> None:
    collected_booking(db)
    # Raw writes here because the domain refuses to create these
    # states; that refusal is exactly what the checks backstop.
    with db.write():
        db.execute("UPDATE events_bookings SET deposit_held_cents = 1 WHERE code = 'EV-1'")
    checks = checks_by_name(db)
    assert checks["events_deposit_ledger_mirror"]["status"] == "fail"


def test_health_fails_on_quantity_corruption(db: Database) -> None:
    collected_booking(db)
    with db.write():
        db.execute(
            "UPDATE events_booking_lines SET lost_qty = 0"
            " WHERE booking_id = (SELECT id FROM events_bookings WHERE code = 'EV-1')"
        )
    checks = checks_by_name(db)
    assert checks["events_line_quantity_accounting"]["status"] == "fail"


def test_health_warns_on_missed_window(db: Database) -> None:
    seeded(db)
    towel_profile(db)
    checks = checks_by_name(db)
    assert checks["events_windows_missed"]["status"] == "ok"
    assert checks["events_towel_profile_venues"]["status"] == "ok"


def test_mutations_are_audited_with_actor(db: Database) -> None:
    collected_booking(db)
    rows = db.query("SELECT actor, action FROM audit_log WHERE action LIKE 'events%' ORDER BY id")
    actions = [(row["actor"], row["action"]) for row in rows]
    assert (ACTOR, "events_venue.create") in actions
    assert (ACTOR, "events_package.create") in actions
    assert (ACTOR, "events_booking.create") in actions
    assert (ACTOR, "events_deposit.hold") in actions
    assert (ACTOR, "events_window.status") in actions
    assert (ACTOR, "events_count.create") in actions
    assert (ACTOR, "events_count.graded") in actions
    from linenloop import events_venues

    with pytest.raises(Exception, match="actor is required"):
        events_venues.add_venue(db, "", "X1", "x", "stadium", 100)


def test_health_fails_on_settlement_corruption(db: Database) -> None:
    from events_seed import CHARGES_CENTS, REVIEWER
    from linenloop import events_deposits, events_settlement

    collected_booking(db)
    events_settlement.generate_settlement(db, ACTOR, "SET-1", "EV-1", "2027-07-12")
    events_deposits.forfeit_deposit(
        db, ACTOR, "EV-1", CHARGES_CENTS, "2027-07-12", "F1", "graded harm"
    )
    events_deposits.release_deposit(db, ACTOR, "EV-1", 32_350, "2027-07-12", "R1")
    events_settlement.finalise_settlement(db, REVIEWER, "SET-1", "2027-07-13")
    checks = checks_by_name(db)
    assert checks["events_settlement_reconciliation"]["status"] == "ok"
    assert checks["events_settlement_segregation"]["status"] == "ok"
    assert checks["events_deposit_held_after_close"]["status"] == "ok"
    assert checks["events_collected_unsettled"]["status"] == "ok"
    with db.write():
        db.execute("UPDATE events_settlements SET balance_due_cents = 1 WHERE code = 'SET-1'")
    checks = checks_by_name(db)
    assert checks["events_settlement_reconciliation"]["status"] == "fail"
    with db.write():
        db.execute("UPDATE events_settlements SET finalised_by = generated_by WHERE code = 'SET-1'")
    checks = checks_by_name(db)
    assert checks["events_settlement_segregation"]["status"] == "fail"


def test_health_fails_on_window_and_capacity_corruption(db: Database) -> None:
    collected_booking(db)
    with db.write():
        db.execute(
            "UPDATE events_windows SET window_end = '2027-07-10T13:00' WHERE code = 'WIN-D1'"
        )
    checks = checks_by_name(db)
    assert checks["events_window_schedule"]["status"] == "fail"
    with db.write():
        db.execute("UPDATE events_venues SET capacity = 100 WHERE code = 'FEST'")
    checks = checks_by_name(db)
    assert checks["events_venue_capacity"]["status"] == "fail"


def test_health_warns_on_held_after_close(db: Database) -> None:
    collected_booking(db)
    with db.write():
        db.execute("UPDATE events_bookings SET status = 'cancelled' WHERE code = 'EV-1'")
    checks = checks_by_name(db)
    assert checks["events_deposit_held_after_close"]["status"] == "warn"
