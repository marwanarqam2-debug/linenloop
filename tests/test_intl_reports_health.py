"""Compliance reports, overview reconciliation, health, export, audit."""

from __future__ import annotations

import sys

import pytest

from intl_seed import (
    ACTOR,
    DECLARED_CENTS,
    DUTY_CENTS,
    REVIEWER,
    declared_transfer,
    draft_transfer,
    full_seed,
    received_transfer,
    registry,
    tariffs,
)
from linenloop import export_spec_intl, health_intl, intl_reports, intl_transfer_flow
from linenloop.db import Database
from linenloop.health import health_report
from linenloop.migrations_intl import INTL_MIGRATIONS

PERIOD = ("2027-02-01", "2027-02-28")


def checks_by_name(db: Database) -> dict[str, dict]:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    return {check["name"]: check for check in health_intl.intl_checks(db, tables)}


def test_migration_is_one_step_v53() -> None:
    assert [version for version, _script in INTL_MIGRATIONS] == [53]
    assert INTL_MIGRATIONS[0][1].count("CREATE TABLE") == 18


def test_export_spec_covers_every_new_table(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    for table, columns in export_spec_intl.TABLES.items():
        assert table in tables
        actual = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(columns) == actual, table
    assert len(export_spec_intl.TABLES) == 18


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_overview_reconciles_and_names_gaps(db: Database) -> None:
    full_seed(db)
    received_transfer(db)
    draft_transfer(db, "TR-2")
    intl_transfer_flow.advance_transfer(
        db, ACTOR, "TR-2", "cancelled", "2027-01-20", note="withdrawn"
    )
    overview = intl_reports.overview(db, *PERIOD, "ALL")
    assert overview["transfers"] == 1
    assert overview["declared_cents"] == DECLARED_CENTS
    assert overview["duty_cents"] == DUTY_CENTS
    assert overview["held"] == 0
    assert overview["missing_declarations"] == 0
    assert overview["cancelled_transfers_excluded"] == 1
    assert overview["draft_transfers_excluded"] == 0
    # Arabic pack incomplete: the overview is not complete.
    assert overview["incomplete_languages"] == 1
    assert overview["complete"] is False
    gaps = overview["language_gaps"]
    assert isinstance(gaps, list)
    assert gaps[0]["language_code"] == "ar"
    assert gaps[0]["missing_keys"] == ["total"]
    by_country = overview["by_country"]
    assert isinstance(by_country, list)
    assert [(line["country_code"], line["duty_cents"]) for line in by_country] == [
        ("EG", DUTY_CENTS)
    ]


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_overview_missing_declaration_and_country_scope(db: Database) -> None:
    registry(db)
    tariffs(db)
    declared_transfer(db)
    overview = intl_reports.overview(db, *PERIOD, "EG")
    assert overview["missing_declarations"] == 1
    assert overview["complete"] is False
    # Scoped to UK as destination, the EG-bound transfer is absent.
    scoped = intl_reports.overview(db, *PERIOD, "UK")
    assert scoped["transfers"] == 0
    assert scoped["declared_cents"] == 0
    # Outside the ship period nothing counts.
    march = intl_reports.overview(db, "2027-03-01", "2027-03-31", "ALL")
    assert march["transfers"] == 0


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_report_snapshot_reconciles_and_finalises(db: Database) -> None:
    full_seed(db)
    received_transfer(db)
    report = intl_reports.generate_report(db, ACTOR, "RPT-2027-02", *PERIOD, "ALL")
    assert report["status"] == "draft"
    assert report["country_code"] == "ALL"
    assert report["transfers"] == 1
    assert report["declared_cents"] == DECLARED_CENTS
    assert report["duty_cents"] == DUTY_CENTS
    assert report["incomplete_languages"] == 1
    assert report["reconciled"] is True
    assert report["complete"] is False  # Arabic gap is on the report
    lines = report["lines"]
    assert [(line["country_code"], line["transfers"]) for line in lines] == [("EG", 1)]
    # Generator cannot finalise their own report.
    with pytest.raises(Exception, match="different actor"):
        intl_reports.finalise_report(db, ACTOR, "RPT-2027-02", "2027-03-05")
    finalised = intl_reports.finalise_report(db, REVIEWER, "RPT-2027-02", "2027-03-05")
    assert finalised["status"] == "finalised"
    assert finalised["finalised_by"] == REVIEWER


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_health_passes_on_clean_seed(db: Database) -> None:
    full_seed(db)
    received_transfer(db)
    intl_reports.generate_report(db, ACTOR, "RPT-2027-02", *PERIOD, "ALL")
    checks = checks_by_name(db)
    assert len(checks) == 14
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["intl_transfer_totals"]["status"] == "ok"
    assert checks["intl_line_duty_arithmetic"]["status"] == "ok"
    assert checks["intl_report_reconciliation"]["status"] == "ok"
    # Draft report and draft Arabic translation are warnings.
    assert checks["intl_reports_draft"]["status"] == "warn"
    assert checks["intl_translations_unapproved"]["status"] == "warn"
    report = health_report(db)
    names = {check["name"] for check in report["checks"]}
    assert "intl_line_duty_arithmetic" in names


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_health_fails_on_corruption(db: Database) -> None:
    full_seed(db)
    received_transfer(db)
    # Raw writes: the domain refuses these states; the checks are
    # the backstop that names them.
    with db.write():
        db.execute("UPDATE intl_transfers SET duty_cents = 1 WHERE code = 'TR-1'")
    checks = checks_by_name(db)
    assert checks["intl_transfer_totals"]["status"] == "fail"
    assert checks["intl_declaration_matches_transfer"]["status"] == "fail"
    with db.write():
        db.execute(
            "UPDATE intl_transfer_lines SET duty_cents = duty_cents + 1"
            " WHERE commodity_id = (SELECT id FROM intl_commodity_codes"
            " WHERE code = '6302.21')"
        )
    checks = checks_by_name(db)
    assert checks["intl_line_duty_arithmetic"]["status"] == "fail"


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_health_warns_on_held_and_missing(db: Database) -> None:
    registry(db)
    tariffs(db)
    declared_transfer(db)
    checks = checks_by_name(db)
    assert checks["intl_missing_declarations"]["status"] == "warn"
    assert checks["intl_transfers_held"]["status"] == "ok"


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_mutations_are_audited_with_actor(db: Database) -> None:
    full_seed(db)
    received_transfer(db)
    rows = db.query("SELECT actor, action FROM audit_log WHERE action LIKE 'intl%' ORDER BY id")
    actions = [(row["actor"], row["action"]) for row in rows]
    for expected in (
        (ACTOR, "intl_region.create"),
        (ACTOR, "intl_country.create"),
        (ACTOR, "intl_assignment.create"),
        (ACTOR, "intl_tariff.create"),
        (ACTOR, "intl_transfer.create"),
        (ACTOR, "intl_transfer.status"),
        (ACTOR, "intl_declaration.create"),
        (REVIEWER, "intl_declaration.status"),
        (ACTOR, "intl_window.create"),
    ):
        assert expected in actions
    with pytest.raises(Exception, match="actor is required"):
        intl_reports.generate_report(db, "", "RPT-X", *PERIOD, "ALL")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_report_country_scope(db: Database) -> None:
    full_seed(db)
    received_transfer(db)
    report = intl_reports.generate_report(db, ACTOR, "RPT-EG", *PERIOD, "EG")
    assert report["country_code"] == "EG"
    assert report["transfers"] == 1
    assert report["reconciled"] is True
    empty = intl_reports.generate_report(db, ACTOR, "RPT-UK", *PERIOD, "UK")
    assert empty["transfers"] == 0
    assert empty["lines"] == []
    assert empty["reconciled"] is True
    listed = intl_reports.list_reports(db, status="draft")
    assert [r["code"] for r in listed] == ["RPT-EG", "RPT-UK"]


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_snapshot_round_trip_preserves_intl(db: Database) -> None:
    from linenloop.portability import export_snapshot, import_snapshot

    full_seed(db)
    received_transfer(db)
    intl_reports.generate_report(db, ACTOR, "RPT-2027-02", *PERIOD, "ALL")
    snapshot = export_snapshot(db)
    assert snapshot["version"] == 73
    other = Database(":memory:")
    other.migrate()
    import_snapshot(other, ACTOR, snapshot)
    transfer = other.query_one(
        "SELECT status, declared_cents, duty_cents FROM intl_transfers WHERE code = 'TR-1'"
    )
    assert transfer is not None
    assert transfer["status"] == "received"
    assert transfer["declared_cents"] == DECLARED_CENTS
    assert transfer["duty_cents"] == DUTY_CENTS
    checks = checks_by_name(other)
    assert [n for n, c in checks.items() if c["status"] == "fail"] == []
    other.close()


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_health_fails_on_overlap_corruption(db: Database) -> None:
    full_seed(db)
    # Raw insert: the domain refuses overlapping assignments and
    # tariffs; health must name them if something bypassed it.
    with db.write():
        db.execute(
            "INSERT INTO intl_plant_assignments (code, plant_id, country_id,"
            " role, timezone, effective_from, effective_to, status,"
            " created_by, created_at) SELECT 'ASG-BAD', plant_id, country_id,"
            " role, timezone, '2027-06-01', '', 'active', 'x', created_at"
            " FROM intl_plant_assignments WHERE code = 'ASG-NORTH'"
        )
        db.execute(
            "INSERT INTO intl_tariff_rates (code, origin_country_id,"
            " dest_country_id, commodity_id, rate_bps,"
            " specific_cents_per_unit, minimum_duty_cents, effective_from,"
            " effective_to, status, source, created_by, created_at)"
            " SELECT 'T-BAD', origin_country_id, dest_country_id, commodity_id,"
            " 1, 0, 0, '2027-06-01', '', 'active', 'x', 'x', created_at"
            " FROM intl_tariff_rates WHERE code = 'T-UK-EG-SHEET'"
        )
    checks = checks_by_name(db)
    assert checks["intl_assignment_overlaps"]["status"] == "fail"
    assert checks["intl_tariff_overlaps"]["status"] == "fail"


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_finalise_twice_refused(db: Database) -> None:
    full_seed(db)
    received_transfer(db)
    intl_reports.generate_report(db, ACTOR, "RPT-1", *PERIOD, "ALL")
    intl_reports.finalise_report(db, REVIEWER, "RPT-1", "2027-03-05")
    with pytest.raises(Exception, match="already finalised"):
        intl_reports.finalise_report(db, REVIEWER, "RPT-1", "2027-03-06")
