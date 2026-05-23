"""Stay doctor checks, export spec, occupancy and overview reporting."""

from __future__ import annotations

from conftest import ACTOR, table_names
from linenloop import stay_changeovers, stay_claims, stay_overview
from linenloop.db import Database
from linenloop.export_spec import TABLES
from linenloop.export_spec_stay import TABLES as STAY_TABLES
from linenloop.health_stay import stay_checks
from stay_seed import SECOND, stay_world

STAY_TABLE_NAMES = {
    "stay_properties",
    "stay_units",
    "stay_packs",
    "stay_pack_lines",
    "stay_seasons",
    "stay_bookings",
    "stay_changeovers",
    "stay_term_contracts",
    "stay_damage_claims",
    "stay_charge_runs",
    "stay_charge_lines",
    "stay_peak_plans",
}


def _by_name(db: Database) -> dict[str, dict[str, object]]:
    return {str(check["name"]): check for check in stay_checks(db, table_names(db))}


def test_healthy_world_passes_stay_checks(db: Database) -> None:
    stay_world(db)
    checks = _by_name(db)
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["stay_booking_overlap"]["status"] == "ok"
    assert checks["stay_charge_run_reconcile"]["status"] == "ok"
    # No tables, no checks: the guard keeps old databases readable.
    assert stay_checks(db, set()) == []


def test_doctor_catches_corrupted_rows(db: Database) -> None:
    """Raw corruption the domain refuses to write, named with the reason."""
    stay_world(db)
    db.execute("UPDATE stay_units SET sleeps = 3 WHERE code = 'ENS-1'")
    db.execute("UPDATE stay_bookings SET party_size = 9 WHERE code = 'BK-1'")
    db.execute("UPDATE stay_packs SET approved_by = created_by WHERE code = 'PACK-1'")
    db.execute("UPDATE stay_term_contracts SET weeks = 13 WHERE code = 'TERM-1'")
    checks = _by_name(db)
    assert checks["stay_unit_terms"]["status"] == "fail"
    assert checks["stay_booking_terms"]["status"] == "fail"
    assert checks["stay_pack_terms"]["status"] == "fail"
    assert checks["stay_term_terms"]["status"] == "fail"


def test_doctor_warns_on_operator_states(db: Database) -> None:
    stay_world(db)
    stay_claims.add_claim(db, ACTOR, "CLM-1", "APT-1A", "Towel missing", 900, booking_code="BK-1")
    checks = _by_name(db)
    assert checks["stay_claims_reported"]["status"] == "warn"
    assert checks["stay_packs_draft"]["status"] == "ok"
    stay_claims.move_claim(db, SECOND, "CLM-1", "waived", on="2027-07-06")
    assert _by_name(db)["stay_claims_reported"]["status"] == "ok"


def test_export_spec_covers_every_stay_table(db: Database) -> None:
    stay_world(db)
    assert set(STAY_TABLES) == STAY_TABLE_NAMES
    for table, columns in STAY_TABLES.items():
        assert TABLES[table] == columns
        actual = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(columns) == actual, table


def test_occupancy_report_exact_nights_and_money(db: Database) -> None:
    stay_world(db)
    stay_changeovers.complete_changeover(db, ACTOR, "CO-1", 2, "2027-07-05")
    report = stay_overview.occupancy_report(db, "APT-1", "2027-07-01", "2027-07-31")
    assert report["days"] == 31
    assert report["available_unit_nights"] == 62
    assert report["booked_unit_nights"] == 4
    assert report["guest_nights"] == 12
    assert report["occupancy_bps"] == 645
    assert report["arrivals"] == 1
    assert report["departures"] == 1
    assert report["changeovers_completed"] == 1
    assert report["changeover_charge_cents"] == 3600
    # A period clipping the booking counts only the overlap.
    clipped = stay_overview.occupancy_report(db, "APT-1", "2027-07-03", "2027-07-04")
    assert clipped["booked_unit_nights"] == 2
    assert clipped["guest_nights"] == 6
    hall = stay_overview.occupancy_report(db, "HALL-1", "2027-09-01", "2027-09-30")
    assert hall["resident_nights"] == 25
    assert hall["booked_unit_nights"] == 0


def test_overview_digest_and_readiness(db: Database) -> None:
    stay_world(db)
    digest = stay_overview.stay_overview(db, "2027-07-05")
    assert digest["active_properties"] == 3
    assert digest["active_units"] == 6
    # BK-2 is in the lodge; BK-1 departs today, so its unit is free.
    assert digest["occupied_tonight"] == 1
    assert digest["departures_today"] == 1
    assert digest["changeovers_due_today"] == 1
    assert digest["changeovers_overdue"] == 0
    assert digest["active_terms"] == 1
    assert digest["ready"] is True
    late = stay_overview.stay_overview(db, "2027-07-06")
    assert late["changeovers_overdue"] == 1
    assert late["ready"] is False
    stay_changeovers.complete_changeover(db, ACTOR, "CO-1", 2, "2027-07-06")
    stay_claims.add_claim(db, ACTOR, "CLM-1", "APT-1A", "Towel missing", 900, booking_code="BK-1")
    waiting = stay_overview.stay_overview(db, "2027-07-06")
    assert waiting["reported_claims"] == 1
    assert waiting["ready"] is False
