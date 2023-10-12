"""Energy CLI end to end, plus migration/export/health shape."""

from __future__ import annotations

from conftest import Cli
from linenloop.db import Database
from linenloop.export_spec_energy import TABLES as ENERGY_TABLES
from linenloop.health_energy import energy_health_checks
from linenloop.migrations_energy import ENERGY_MIGRATIONS


def test_migration_and_export_spec_shape(db: Database) -> None:
    assert [version for version, _ in ENERGY_MIGRATIONS] == [36]
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert set(ENERGY_TABLES) <= tables
    for table, columns in ENERGY_TABLES.items():
        actual = tuple(str(row["name"]) for row in db.query(f"PRAGMA table_info({table})"))
        assert actual == columns, table
    checks = energy_health_checks(db, tables)
    assert len(checks) == 12
    assert all(check["status"] == "ok" for check in checks)


def test_health_dirty_rows(db: Database) -> None:
    # Raw inserts: states the domain refuses to create, planted to
    # prove each doctor check can actually fire.
    db.execute(
        "INSERT INTO energy_tariffs (code, kind, effective_from, status, actor,"
        " created_at) VALUES ('BAD', 'energy', '2027-01-01', 'active', 'sam', 'now')"
    )
    tariff_id = db.query_one("SELECT id FROM energy_tariffs WHERE code = 'BAD'")["id"]
    for name, start, end in (("a", 0, 720), ("b", 360, 1440)):
        db.execute(
            "INSERT INTO tariff_bands (tariff_id, name, weekday_mask, start_minute,"
            " end_minute, millicents_per_kwh) VALUES (?, ?, 127, ?, ?, 1000)",
            (tariff_id, name, start, end),
        )
    db.execute(
        "INSERT INTO shift_plans (code, tariff_id, planned_for, slot_minutes, jobs_n,"
        " baseline_cost_cents, optimised_cost_cents, savings_cents,"
        " baseline_peak_milli_kw, optimised_peak_milli_kw, method, actor, created_at)"
        " VALUES ('SP-BAD', ?, '2027-01-04', 15, 1, 100, 150, -50, 1, 1, 'exact',"
        " 'sam', 'now')",
        (tariff_id,),
    )
    db.execute(
        "INSERT INTO dr_events (code, window_start, window_end, committed_milli_kw,"
        " incentive_millicents_per_kwh, penalty_millicents_per_kwh, status, actor,"
        " created_at) VALUES ('DR-BAD', '2020-01-01T17:00', '2020-01-01T19:00', 1000,"
        " 1000, 1000, 'scheduled', 'sam', 'now')"
    )
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = {check["name"]: check["status"] for check in energy_health_checks(db, tables)}
    assert checks["tariff_bands_overlap"] == "fail"
    assert checks["shift_plans_worse_than_baseline"] == "fail"
    assert checks["dr_events_overdue_unsettled"] == "warn"
    assert checks["tariffs_active_without_bands"] == "ok"  # it has bands, just overlapping


def seed_tariff_cli(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.ok(
        "energy",
        "tariff-add",
        "--code",
        "TOU",
        "--plant",
        "NORTH",
        "--demand-millicents",
        "1200000",
        "--standing-cents",
        "250",
    )
    cli.ok(
        "energy",
        "tariff-band",
        "TOU",
        "--name",
        "night",
        "--start",
        "00:00",
        "--end",
        "06:00",
        "--millicents",
        "8000",
    )
    cli.ok(
        "energy",
        "tariff-band",
        "TOU",
        "--name",
        "day",
        "--start",
        "06:00",
        "--end",
        "22:00",
        "--millicents",
        "20000",
    )
    cli.ok(
        "energy",
        "tariff-band",
        "TOU",
        "--name",
        "late",
        "--start",
        "22:00",
        "--end",
        "24:00",
        "--millicents",
        "8000",
    )


def test_tariff_cli_flow(cli: Cli) -> None:
    seed_tariff_cli(cli)
    assert cli("energy", "tariff-coverage", "TOU") == 0
    cli.ok("energy", "tariff-activate", "TOU")
    cli.ok("energy", "tariff-list")
    cli.ok("energy", "tariff-show", "TOU")
    cli.ok("energy", "tariff-bands", "TOU")
    assert cli("energy", "tariff-show", "NOPE") == 2
    assert (
        cli(
            "energy",
            "tariff-band",
            "TOU",
            "--name",
            "clash",
            "--start",
            "05:00",
            "--end",
            "07:00",
            "--millicents",
            "1",
        )
        == 2
    )


def test_coverage_gap_exit_one(cli: Cli) -> None:
    cli.ok("energy", "tariff-add", "--code", "PART")
    cli.ok(
        "energy",
        "tariff-band",
        "PART",
        "--name",
        "day",
        "--start",
        "06:00",
        "--end",
        "22:00",
        "--millicents",
        "20000",
    )
    assert cli("energy", "tariff-coverage", "PART") == 1
    assert cli("energy", "tariff-activate", "PART") == 2


def test_compare_and_shift_cli(cli: Cli) -> None:
    seed_tariff_cli(cli)
    cli.ok("meter", "add", "--code", "E-1", "--kind", "energy", "--plant", "NORTH")
    for at, cumulative in (
        ("2027-01-04T00:00", "0"),
        ("2027-01-04T06:00", "60000"),
        ("2027-01-05T00:00", "200000"),
    ):
        cli.ok("meter", "reading", "E-1", "--at", at, "--cumulative-milli", cumulative)
    cli.ok("energy", "tariff-add", "--code", "FLAT", "--standing-cents", "100")
    cli.ok(
        "energy",
        "tariff-band",
        "FLAT",
        "--name",
        "all",
        "--start",
        "00:00",
        "--end",
        "24:00",
        "--millicents",
        "15000",
    )
    cli.ok(
        "energy",
        "tariff-compare",
        "--code",
        "CMP-1",
        "--meter",
        "E-1",
        "--tariff-a",
        "FLAT",
        "--tariff-b",
        "TOU",
        "--start",
        "2027-01-04T00:00",
        "--end",
        "2027-01-05T00:00",
    )
    cli.ok("energy", "compare-show", "CMP-1")
    cli.ok("energy", "compare-list")
    cli.ok(
        "energy",
        "shift-plan",
        "--code",
        "SP-1",
        "--tariff",
        "TOU",
        "--planned-for",
        "2027-01-04",
        "--jobs",
        "W1=00:00,12:00,60,100000,08:00;W2=00:00,12:00,60,100000,09:00",
    )
    cli.ok("energy", "shift-show", "SP-1")
    cli.ok("energy", "shift-list")
    assert (
        cli(
            "energy",
            "shift-plan",
            "--code",
            "SP-2",
            "--tariff",
            "TOU",
            "--planned-for",
            "2027-01-04",
            "--jobs",
            "garbage",
        )
        == 2
    )


def test_heat_cli(cli: Cli) -> None:
    cli.ok(
        "energy",
        "heat-add",
        "--code",
        "HX-1",
        "--name",
        "Plate",
        "--effectiveness-bps",
        "7000",
        "--capex-cents",
        "1200000",
        "--annual-opex-cents",
        "20000",
    )
    cli.ok(
        "energy",
        "heat-assess",
        "--code",
        "HR-1",
        "--exchanger",
        "HX-1",
        "--hot-litres",
        "10000",
        "--cold-litres",
        "8000",
        "--hot-deci",
        "600",
        "--cold-deci",
        "150",
    )
    cli.ok("energy", "heat-show", "HX-1")
    cli.ok("energy", "heat-run-show", "HR-1")
    cli.ok("energy", "heat-list")
    cli.ok("energy", "heat-runs")
    cli.ok("energy", "heat-approve", "HX-1")
    cli.ok("energy", "heat-install", "HX-1")
    # A money-losing assessment is a negative answer, exit 1.
    cli.ok(
        "energy",
        "heat-add",
        "--code",
        "HX-9",
        "--name",
        "Gold",
        "--capex-cents",
        "999999999",
        "--annual-opex-cents",
        "9999999",
    )
    assert (
        cli(
            "energy",
            "heat-assess",
            "--code",
            "HR-9",
            "--exchanger",
            "HX-9",
            "--hot-litres",
            "1000",
            "--cold-litres",
            "1000",
            "--hot-deci",
            "400",
            "--cold-deci",
            "200",
        )
        == 1
    )


def test_water_cli(cli: Cli) -> None:
    cli.ok(
        "energy",
        "tank-add",
        "--code",
        "TK-1",
        "--name",
        "Rinse reclaim",
        "--capacity-litres",
        "5000",
        "--reclaim-bps",
        "8000",
        "--max-conc",
        "200000",
        "--removal-bps",
        "5000",
    )
    cli.ok(
        "energy",
        "water-simulate",
        "--code",
        "WR-1",
        "--tank",
        "TK-1",
        "--days",
        "5",
        "--rinse-litres",
        "4000",
        "--demand-litres",
        "3000",
        "--inflow-conc",
        "100000",
    )
    cli.ok("energy", "tank-show", "TK-1")
    cli.ok("energy", "water-show", "WR-1")
    cli.ok("energy", "tank-list")
    cli.ok("energy", "water-list")
    cli.ok("energy", "tank-approve", "TK-1")
    # Dirty loop blowdowns: negative answer.
    cli.ok(
        "energy",
        "tank-add",
        "--code",
        "TK-2",
        "--name",
        "Dirty",
        "--capacity-litres",
        "100000",
        "--reclaim-bps",
        "10000",
        "--max-conc",
        "50000",
    )
    assert (
        cli(
            "energy",
            "water-simulate",
            "--code",
            "WR-2",
            "--tank",
            "TK-2",
            "--days",
            "3",
            "--rinse-litres",
            "1000",
            "--demand-litres",
            "500",
            "--inflow-conc",
            "100000",
        )
        == 1
    )


def test_dr_cli(cli: Cli) -> None:
    cli.ok(
        "energy",
        "dr-create",
        "--code",
        "DR-1",
        "--window-start",
        "2027-01-04T17:00",
        "--window-end",
        "2027-01-04T19:00",
        "--committed-milli-kw",
        "50000",
        "--incentive-millicents",
        "50000",
        "--penalty-millicents",
        "80000",
    )
    cli.ok("energy", "dr-notify", "DR-1")
    cli.ok("energy", "dr-activate", "DR-1")
    cli.ok(
        "energy",
        "dr-settle",
        "DR-1",
        "--baseline-milli-kwh",
        "300000",
        "--actual-milli-kwh",
        "180000",
    )
    cli.ok("energy", "dr-show", "DR-1")
    cli.ok("energy", "dr-list")
    cli.ok("energy", "dr-report", "--period-start", "2027-01-01", "--period-end", "2027-01-31")
    # Shortfall settlement exits 1.
    cli.ok(
        "energy",
        "dr-create",
        "--code",
        "DR-2",
        "--window-start",
        "2027-01-05T17:00",
        "--window-end",
        "2027-01-05T19:00",
        "--committed-milli-kw",
        "50000",
        "--incentive-millicents",
        "50000",
        "--penalty-millicents",
        "80000",
    )
    cli.ok("energy", "dr-notify", "DR-2")
    cli.ok("energy", "dr-activate", "DR-2")
    assert (
        cli(
            "energy",
            "dr-settle",
            "DR-2",
            "--baseline-milli-kwh",
            "300000",
            "--actual-milli-kwh",
            "290000",
        )
        == 1
    )
    assert cli("energy", "dr-settle", "DR-2") == 2  # already settled


def test_abatement_cli(cli: Cli) -> None:
    cli.ok(
        "energy",
        "measure-add",
        "--code",
        "M1",
        "--name",
        "Heat recovery",
        "--category",
        "heat_recovery",
        "--capex-cents",
        "500000",
        "--lifetime-years",
        "10",
        "--abatement-kg",
        "20000",
        "--energy-saved-milli-kwh",
        "30000000",
    )
    cli.ok(
        "energy",
        "measure-add",
        "--code",
        "M2",
        "--name",
        "Insulation",
        "--category",
        "insulation",
        "--capex-cents",
        "2000000",
        "--lifetime-years",
        "15",
        "--abatement-kg",
        "50000",
        "--annual-opex-cents",
        "10000",
    )
    cli.ok("energy", "curve", "--code", "AC-1", "--target-kg", "60000")
    cli.ok("energy", "curve-show", "AC-1")
    cli.ok("energy", "curve-list")
    cli.ok("energy", "measure-show", "M1")
    cli.ok("energy", "measure-list")
    cli.ok("energy", "measure-approve", "M1")
    assert cli("energy", "curve", "--code", "AC-2", "--target-kg", "999999") == 1
    assert (
        cli(
            "energy",
            "measure-add",
            "--code",
            "M9",
            "--name",
            "Bad",
            "--category",
            "magic",
            "--capex-cents",
            "1",
            "--lifetime-years",
            "1",
            "--abatement-kg",
            "1",
        )
        == 2
    )


def test_summary_cli(cli: Cli) -> None:
    seed_tariff_cli(cli)
    cli.ok("energy", "tariff-activate", "TOU")
    cli.ok("energy", "summary")
    cli.ok("energy", "savings", "--period-start", "2020-01-01", "--period-end", "2030-01-01")
    assert cli("energy", "summary", actor=None) == 0  # reads need no actor
    assert cli("energy", "tariff-add", "--code", "X-1", actor=None) == 2


def test_energy_group_verbs() -> None:
    from linenloop.cli import build_parser

    parser = build_parser()
    groups = {action.dest: action for action in parser._actions}
    subparsers = groups["group"].choices["energy"]._subparsers._group_actions[0]
    verbs = set(subparsers.choices)
    expected = {
        "tariff-add",
        "tariff-band",
        "tariff-bands",
        "tariff-coverage",
        "tariff-compare",
        "tariff-bill",
        "tariff-clone",
        "cheapest-window",
        "compare-show",
        "compare-list",
        "tariff-activate",
        "tariff-retire",
        "tariff-list",
        "tariff-show",
        "shift-plan",
        "shift-show",
        "shift-list",
        "heat-add",
        "heat-assess",
        "heat-show",
        "heat-run-show",
        "heat-approve",
        "heat-install",
        "heat-retire",
        "heat-list",
        "heat-runs",
        "tank-add",
        "tank-show",
        "tank-approve",
        "tank-install",
        "tank-retire",
        "tank-list",
        "water-simulate",
        "water-show",
        "water-list",
        "dr-create",
        "dr-show",
        "dr-notify",
        "dr-activate",
        "dr-cancel",
        "dr-settle",
        "dr-list",
        "dr-report",
        "dr-capacity",
        "measure-add",
        "measure-show",
        "measure-approve",
        "measure-implement",
        "measure-reject",
        "measure-list",
        "measure-categories",
        "curve",
        "curve-show",
        "curve-list",
        "profile",
        "forecast",
        "plant-report",
        "audit",
        "batch-costs",
        "scenario",
        "summary",
        "savings",
    }
    assert verbs == expected
