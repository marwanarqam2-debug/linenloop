"""Doctor checks for food & beverage, plus export-spec coverage."""

from __future__ import annotations

from conftest import ACTOR, table_names
from foodbev_seed import make_group, make_programme, make_second_programme, seed_restaurant
from linenloop import export_spec_foodbev, fb_billing, fb_service
from linenloop.db import Database
from linenloop.health_foodbev import foodbev_checks

EXPECTED_TABLES = {
    "restaurant_groups",
    "restaurant_group_sites",
    "fb_programmes",
    "fb_programme_lines",
    "fb_service_days",
    "chef_assignments",
    "chef_exchanges",
    "hygiene_audits",
    "hygiene_audit_items",
    "hygiene_actions",
    "soil_assessments",
    "fb_loss_events",
    "fb_menu_seasons",
    "fb_menu_season_lines",
    "fb_billing_runs",
    "fb_billing_lines",
}


def _by_name(db: Database) -> dict[str, dict[str, object]]:
    return {str(c["name"]): c for c in foodbev_checks(db, table_names(db))}


def test_export_spec_covers_every_table(db: Database) -> None:
    assert set(export_spec_foodbev.TABLES) == EXPECTED_TABLES
    # Every exported column exists in the migrated schema.
    for table, columns in export_spec_foodbev.TABLES.items():
        actual = {str(r["name"]) for r in db.query(f"PRAGMA table_info({table})")}
        assert set(columns) == actual, table


def test_checks_pass_on_clean_data(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_second_programme(db)
    make_group(db)
    fb_billing.create_billing_run(db, ACTOR, "BILL-1", "GRP-1", "2027-01-04", "2027-01-10", 500)
    checks = _by_name(db)
    assert len(checks) == 18
    assert all(c["status"] == "ok" for c in checks.values()), checks


def test_open_service_day_warns(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    fb_service.record_service_day(db, ACTOR, "SD-1", "PROG-1", "2027-01-04", 100, 200)
    checks = _by_name(db)
    assert checks["fb_service_days_open"]["status"] == "warn"
    fb_service.close_service_day(db, ACTOR, "SD-1", 200, 0, 0)
    assert _by_name(db)["fb_service_days_open"]["status"] == "ok"


def test_corrupt_rows_fail(db: Database) -> None:
    """Raw inserts create states the domain refuses; doctor must fail."""
    seed_restaurant(db)
    make_programme(db)
    make_second_programme(db)
    make_group(db)
    run = fb_billing.create_billing_run(
        db, ACTOR, "BILL-1", "GRP-1", "2027-01-04", "2027-01-10", 500
    )
    # Break reconciliation behind the domain's back.
    with db.write():
        db.execute(
            "UPDATE fb_billing_lines SET total_cents = total_cents + 1 WHERE run_id = ?",
            (run["id"],),
        )
        db.execute("UPDATE restaurant_group_sites SET share_bps = 9000 WHERE share_bps = 6000")
    checks = _by_name(db)
    assert checks["fb_billing_reconciliation"]["status"] == "fail"
    assert checks["fb_billing_line_arithmetic"]["status"] == "fail"
    assert checks["fb_group_shares_over"]["status"] == "fail"
