"""CLI group workforce, migration/export/health shape, exit codes."""

from __future__ import annotations

import pytest

from conftest import Cli
from linenloop.db import Database
from linenloop.export_spec_workforce import TABLES as WORKFORCE_TABLES
from linenloop.health_workforce import workforce_health_checks
from linenloop.migrations_workforce import WORKFORCE_MIGRATIONS
from workforce_seed import make_plant, make_staff, roster_shift

PERIOD = ("--period-start", "2027-03-01", "--period-end", "2027-03-31")


def test_migration_and_export_spec_shape(db: Database) -> None:
    # Draft numbers: schema v37 (scratch renumbers), export v34 tables.
    assert [version for version, _ in WORKFORCE_MIGRATIONS] in ([37], [35])
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert set(WORKFORCE_TABLES) <= tables
    for table, columns in WORKFORCE_TABLES.items():
        actual = tuple(str(row["name"]) for row in db.query(f"PRAGMA table_info({table})"))
        assert actual == columns, table
    checks = workforce_health_checks(db, tables)
    assert len(checks) == 14
    assert all(check["status"] == "ok" for check in checks)


def test_health_dirty_rows_fail(db: Database) -> None:
    make_plant(db)
    make_staff(db, "WSH-1")
    # Raw inserts: states the domain refuses to create, to prove the
    # doctor catches them (corruption, hand-edited imports).
    db.execute(
        "INSERT INTO workforce_skills (id, code, name, created_at)"
        " VALUES (1, 'WASH', 'Wash', '2027-01-01')"
    )
    db.execute(
        "INSERT INTO staff_skills (staff_id, skill_id, level, assessed_on, created_at)"
        " SELECT id, 1, 9, '2027-01-04', '2027-01-04' FROM staff"
    )
    db.execute(
        "INSERT INTO payroll_runs (code, period_start, period_end, status,"
        " gross_cents, actor, created_at)"
        " VALUES ('PAY-BAD', '2027-03-01', '2027-03-07', 'exported', 100,"
        " 'sam', '2027-03-08')"
    )
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = {check["name"]: check["status"] for check in workforce_health_checks(db, tables)}
    assert checks["staff_skills_level_range"] == "fail"
    assert checks["payroll_runs_export_hash"] == "fail"
    assert checks["payroll_runs_totals"] == "fail"
    assert checks["absence_cases_shape"] == "ok"


def _seed_cli(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.add_staff(
        "WSH-1",
        "Wren",
        "washer_operator",
        "--plant",
        "NORTH",
        "--hourly-rate",
        "20.00",
        "--started",
        "2020-01-01",
    )
    cli.add_staff(
        "WSH-2",
        "Wyn",
        "washer_operator",
        "--plant",
        "NORTH",
        "--hourly-rate",
        "12.00",
        "--started",
        "2022-01-01",
    )


def test_skills_cli_flow_and_exit_codes(cli: Cli) -> None:
    _seed_cli(cli)
    cli.ok("workforce", "skill-add", "--code", "WASH", "--name", "Washing", "--category", "machine")
    cli.ok("workforce", "skills")
    cli.ok("workforce", "skill-show", "WASH")
    cli.ok(
        "workforce",
        "assess",
        "--staff",
        "WSH-1",
        "--skill",
        "WASH",
        "--level",
        "4",
        "--on",
        "2027-01-04",
        "--expires",
        "2027-03-20",
    )
    cli.ok("workforce", "assessments", "--staff", "WSH-1")
    cli.ok(
        "workforce",
        "requirement-add",
        "--code",
        "REQ-1",
        "--skill",
        "WASH",
        "--role",
        "washer_operator",
        "--min-level",
        "3",
        "--min-holders",
        "2",
        "--effective-from",
        "2027-01-01",
        "--plant",
        "NORTH",
    )
    cli.ok("workforce", "requirements")
    cli.ok("workforce", "requirement-show", "REQ-1")
    # One holder of two required: gaps are a negative answer.
    assert cli("workforce", "gaps", "--as-of", "2027-03-01") == 1
    assert cli("workforce", "person-gaps", "--as-of", "2027-03-01") == 1
    cli.ok("workforce", "matrix", "--staff", "WSH-1", "--as-of", "2027-03-01")
    assert cli("workforce", "expiring-skills", "--as-of", "2027-03-01") == 1
    assert cli("workforce", "expiring-skills", "--as-of", "2027-01-01", "--within-days", "7") == 0
    cli.ok("workforce", "matrix-summary", "--as-of", "2027-03-01")
    assert cli("workforce", "readiness", "--as-of", "2027-03-01") == 1
    assert cli("workforce", "skill-show", "NOPE") == 2
    cli.ok("workforce", "requirement-retire", "REQ-1")
    cli.ok("workforce", "skill-retire", "WASH")
    assert cli("workforce", "gaps", "--as-of", "2027-03-01") == 0


def test_bidding_cli_flow(cli: Cli) -> None:
    _seed_cli(cli)
    cli.ok(
        "workforce",
        "shift-post",
        "--code",
        "OPEN-1",
        "--role",
        "washer_operator",
        "--starts",
        "2027-03-08T06:00",
        "--ends",
        "2027-03-08T14:00",
        "--plant",
        "NORTH",
    )
    cli.ok("workforce", "shifts", "--status", "open")
    cli.ok("workforce", "shift-show", "OPEN-1")
    cli.ok("workforce", "bid", "--shift", "OPEN-1", "--staff", "WSH-1")
    cli.ok("workforce", "bid", "--shift", "OPEN-1", "--staff", "WSH-2", "--preference", "2")
    cli.ok("workforce", "bids", "--shift", "OPEN-1")
    cli.ok("workforce", "award-preview", "OPEN-1")
    cli.ok("workforce", "award", "OPEN-1")
    cli.ok("workforce", "awards")
    cli.ok("workforce", "bidding-summary")
    cli.ok("workforce", "fairness", *PERIOD)
    cli.ok("workforce", "fairness-summary", *PERIOD)
    # A second shift nobody bids for closes unfilled: exit 1.
    cli.ok(
        "workforce",
        "shift-post",
        "--code",
        "OPEN-2",
        "--role",
        "washer_operator",
        "--starts",
        "2027-03-09T06:00",
        "--ends",
        "2027-03-09T14:00",
        "--plant",
        "NORTH",
    )
    assert cli("workforce", "award", "OPEN-2") == 1
    cli.ok(
        "workforce",
        "shift-post",
        "--code",
        "OPEN-3",
        "--role",
        "washer_operator",
        "--starts",
        "2027-03-10T06:00",
        "--ends",
        "2027-03-10T14:00",
        "--plant",
        "NORTH",
    )
    cli.ok("workforce", "bid", "--shift", "OPEN-3", "--staff", "WSH-1")
    cli.ok("workforce", "bid-withdraw", "--shift", "OPEN-3", "--staff", "WSH-1")
    cli.ok("workforce", "shift-cancel", "OPEN-3")


def test_overtime_cli_flow(cli: Cli) -> None:
    _seed_cli(cli)
    cli.ok(
        "workforce",
        "plan-create",
        "--code",
        "OT-1",
        "--role",
        "washer_operator",
        "--period-start",
        "2027-03-01",
        "--period-end",
        "2027-03-07",
        "--demand-minutes",
        "3000",
        "--plant",
        "NORTH",
    )
    cli.ok("workforce", "plans")
    cli.ok("workforce", "plan-show", "OT-1")
    cli.ok("workforce", "plan-gap", "OT-1")
    cli.ok("workforce", "plan-optimise", "OT-1")
    cli.ok("workforce", "plan-allocations", "OT-1")
    cli.ok("workforce", "plan-summary", "OT-1")
    cli.ok("workforce", "plan-approve", "OT-1")
    cli.ok("workforce", "overtime-overview", *PERIOD)
    # Unfillable demand is a partial answer.
    cli.ok(
        "workforce",
        "plan-create",
        "--code",
        "OT-2",
        "--role",
        "washer_operator",
        "--period-start",
        "2027-03-01",
        "--period-end",
        "2027-03-07",
        "--demand-minutes",
        "99999",
        "--plant",
        "NORTH",
    )
    assert cli("workforce", "plan-optimise", "OT-2") == 1
    cli.ok("workforce", "plan-reopen", "OT-2")
    cli.ok("workforce", "plan-cancel", "OT-2")


def test_payroll_cli_flow(cli: Cli) -> None:
    _seed_cli(cli)
    cli.ok(
        "roster",
        "assign",
        "--code",
        "R-1",
        "--staff",
        "WSH-1",
        "--role",
        "washer_operator",
        "--starts",
        "2027-03-01T06:00",
        "--ends",
        "2027-03-01T14:00",
        "--plant",
        "NORTH",
    )
    cli.ok("roster", "confirm", "R-1")
    week = ("--period-start", "2027-03-01", "--period-end", "2027-03-07")
    cli.ok("workforce", "payroll-preview", *week)
    cli.ok(
        "workforce",
        "payroll-prepare",
        "--code",
        "PAY-1",
        *week,
        "--night-allowance",
        "5.00",
        "--weekend-allowance",
        "10.00",
    )
    cli.ok("workforce", "payroll-runs")
    cli.ok("workforce", "payroll-show", "PAY-1")
    cli.ok("workforce", "payroll-lines", "PAY-1")
    assert cli("workforce", "payroll-export", "PAY-1") == 2  # not finalised
    cli.ok("workforce", "payroll-finalise", "PAY-1")
    cli.ok("workforce", "payroll-export", "PAY-1")
    cli.ok("workforce", "payroll-export", "PAY-1", "--format", "text")
    cli.ok("workforce", "payroll-verify", "PAY-1")
    cli.ok("workforce", "payroll-summary", *PERIOD)
    assert cli("workforce", "payroll-cancel", "PAY-1") == 2  # exported is final


def test_absence_cli_flow(cli: Cli) -> None:
    _seed_cli(cli)
    for index, day in enumerate(("01", "08", "15", "22", "29")):
        cli.ok(
            "workforce",
            "absence-report",
            "--code",
            f"ABS-{index}",
            "--staff",
            "WSH-1",
            "--kind",
            "sick",
            "--starts",
            f"2027-03-{day}",
            "--ends",
            f"2027-03-{day}",
        )
    cli.ok("workforce", "absences", "--staff", "WSH-1")
    cli.ok("workforce", "absence-show", "ABS-0")
    cli.ok("workforce", "absence-cover", "ABS-0", "--staff", "WSH-2")
    cli.ok("workforce", "absence-close", "ABS-0")
    cli.ok("workforce", "absence-uncovered", "ABS-1")
    cli.ok("workforce", "absence-cancel", "ABS-2")
    # Five spells in March, one cancelled: 4 spells x 4 days = 64.
    cli.ok("workforce", "bradford", *PERIOD)
    assert cli("workforce", "bradford", *PERIOD, "--min-factor", "100") == 0
    cli.ok("workforce", "patterns", *PERIOD)
    cli.ok("workforce", "absence-costs", *PERIOD)
    cli.ok("workforce", "cover-success", *PERIOD)
    cli.ok("workforce", "absence-overview", *PERIOD)
    assert cli("workforce", "dashboard", "--as-of", "2027-03-31", *PERIOD) in (0, 1)


@pytest.mark.parametrize(
    "argv",
    [
        ("workforce", "skill-add", "--code", "X", "--name", "X", "--category", "alchemy"),
        (
            "workforce",
            "assess",
            "--staff",
            "NOPE",
            "--skill",
            "WASH",
            "--level",
            "3",
            "--on",
            "2027-01-04",
        ),
        (
            "workforce",
            "shift-post",
            "--code",
            "O",
            "--role",
            "wizard",
            "--starts",
            "2027-03-08T06:00",
            "--ends",
            "2027-03-08T14:00",
        ),
        (
            "workforce",
            "plan-create",
            "--code",
            "OT",
            "--role",
            "washer_operator",
            "--period-start",
            "2027-03-07",
            "--period-end",
            "2027-03-01",
            "--demand-minutes",
            "60",
        ),
        (
            "workforce",
            "payroll-prepare",
            "--code",
            "PAY",
            "--period-start",
            "2027-03-01",
            "--period-end",
            "2027-03-07",
            "--night-allowance",
            "1.005",
        ),
        (
            "workforce",
            "absence-report",
            "--code",
            "A",
            "--staff",
            "NOPE",
            "--kind",
            "sick",
            "--starts",
            "2027-03-01",
            "--ends",
            "2027-03-01",
        ),
    ],
)
def test_bad_input_exits_two(cli: Cli, argv: tuple[str, ...]) -> None:
    _seed_cli(cli)
    assert cli(*argv) == 2


def test_dashboard_counts(db: Database) -> None:
    from linenloop.workforce_reports import workforce_dashboard

    make_plant(db)
    make_staff(db, "WSH-1")
    roster_shift(db, "R-1", "WSH-1", "2027-03-01T06:00", "2027-03-01T14:00")
    dashboard = workforce_dashboard(db, "2027-03-31", "2027-03-01", "2027-03-31")
    assert dashboard["active_staff"] == 1 and dashboard["warnings"] == 0
    assert dashboard["skill_gaps"] == 0 and dashboard["absence_cases"] == 0
