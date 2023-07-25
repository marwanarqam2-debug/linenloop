"""Production CLI groups end to end, including exit-1 negatives."""

from __future__ import annotations

from conftest import Cli
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_production import production_health_checks
from linenloop.migrations_production import PRODUCTION_MIGRATIONS


def seed_tunnel_cli(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.ok(
        "machine",
        "add",
        "--code",
        "TW-1",
        "--plant",
        "NORTH",
        "--name",
        "Tunnel 1",
        "--kind",
        "tunnel",
        "--capacity-grams",
        "60000",
        "--programs",
        "standard,whites_hot",
    )
    cli.ok(
        "tunnel",
        "add",
        "--code",
        "TUN-1",
        "--machine",
        "TW-1",
        "--name",
        "Tunnel",
        "--transfer-seconds",
        "120",
    )
    compartments = [
        ("1", "Load", "load", "60"),
        ("2", "Prewash", "prewash", "90"),
        ("3", "Main", "mainwash", "120"),
        ("4", "Rinse", "rinse", "90"),
        ("5", "Extract", "extract", "100"),
    ]
    for position, name, kind, dwell in compartments:
        cli.ok(
            "tunnel",
            "compartment-add",
            "TUN-1",
            "--position",
            position,
            "--name",
            name,
            "--kind",
            kind,
            "--min-dwell-seconds",
            dwell,
            "--capacity-grams",
            "55000",
        )


def test_tunnel_group(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed_tunnel_cli(cli)
    cli.ok("tunnel", "list", "--plant", "NORTH")
    assert "TUN-1" in capsys.readouterr().out
    cli.ok("tunnel", "show", "TUN-1")
    cli.ok("tunnel", "compartments", "TUN-1")
    cli.ok("tunnel", "capacity", "TUN-1", "--batch-grams", "50000")
    assert "throughput_grams_per_hour=1500000" in capsys.readouterr().out
    # Over-capacity load is a negative answer, not an error.
    assert cli("tunnel", "capacity", "TUN-1", "--batch-grams", "90000") == 1
    cli.ok("tunnel", "progression", "TUN-1", "--batches", "3")
    cli.ok("tunnel", "occupancy", "TUN-1", "--ticks", "6")
    cli.ok("tunnel", "what-if", "TUN-1", "--transfers", "90,120", "--loads", "40000,50000")
    assert cli("tunnel", "what-if", "TUN-1", "--transfers", "60", "--loads", "90000") == 1
    cli.ok(
        "tunnel",
        "required-transfer",
        "TUN-1",
        "--target-grams-per-hour",
        "1500000",
        "--batch-grams",
        "50000",
    )
    assert (
        cli(
            "tunnel",
            "required-transfer",
            "TUN-1",
            "--target-grams-per-hour",
            "9000000",
            "--batch-grams",
            "50000",
        )
        == 1
    )
    cli.ok(
        "tunnel",
        "run-create",
        "--code",
        "RUN-1",
        "--tunnel",
        "TUN-1",
        "--batch-grams",
        "50000",
        "--batches",
        "2",
    )
    cli.ok("tunnel", "run-advance", "RUN-1", "--steps", "7", "--at", "2027-01-04T06:00")
    cli.ok("tunnel", "run-show", "RUN-1")
    assert "status=done" in capsys.readouterr().out
    cli.ok("tunnel", "runs", "--tunnel", "TUN-1")
    assert cli("tunnel", "capacity", "NOPE") == 2


def test_sequence_group(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.ok(
        "sequence",
        "rule-set",
        "--from-program",
        "standard",
        "--to-program",
        "whites_hot",
        "--from-soil",
        "light",
        "--to-soil",
        "heavy",
        "--setup-minutes",
        "5",
        "--plant",
        "NORTH",
    )
    cli.ok("sequence", "rules", "--plant", "NORTH")
    cli.ok("sequence", "matrix", "--plant", "NORTH", "--from-program", "standard")
    jobs = (
        "B1:whites_hot:infectious:60,B2:standard:light:45,"
        "B3:standard:light:45,B4:whites_hot:heavy:60"
    )
    cli.ok("sequence", "plan", "--code", "SEQ-1", "--jobs", jobs, "--plant", "NORTH")
    out = capsys.readouterr().out
    assert "saving_minutes=" in out
    cli.ok("sequence", "show", "SEQ-1")
    cli.ok("sequence", "lines", "SEQ-1")
    cli.ok("sequence", "compare", "SEQ-1")
    cli.ok("sequence", "list", "--plant", "NORTH")
    cli.ok("sequence", "apply", "SEQ-1")
    # A job that cannot make its due offset exits 1.
    late = "B1:standard:light:90:30,B2:standard:light:45"
    assert cli("sequence", "plan", "--code", "SEQ-2", "--jobs", late) == 1
    assert cli("sequence", "compare", "SEQ-2") == 1
    cli.ok("sequence", "cancel", "SEQ-2")
    assert cli("sequence", "plan", "--code", "SEQ-3", "--jobs", "nonsense") == 2


def test_timestudy_group(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.ok(
        "timestudy",
        "operation-add",
        "--code",
        "FOLD",
        "--name",
        "Fold sheets",
        "--plant",
        "NORTH",
    )
    cli.ok("timestudy", "operations")
    cli.ok("timestudy", "operation-show", "FOLD")
    cli.ok(
        "timestudy",
        "study-create",
        "--code",
        "TS-1",
        "--operation",
        "FOLD",
        "--studied-on",
        "2027-01-04",
        "--allowance-bps",
        "2500",
    )
    cli.ok("timestudy", "observe-many", "TS-1", "--seconds", "12,12.6,11.4,12.3,11.7,12")
    cli.ok("timestudy", "observe", "TS-1", "--seconds", "60")
    # The 60s reading is screened as an outlier: negative answer.
    assert cli("timestudy", "analyse", "TS-1") == 1
    cli.ok("timestudy", "finalise", "TS-1")
    cli.ok("timestudy", "show", "TS-1")
    cli.ok("timestudy", "list", "--operation", "FOLD")
    cli.ok("timestudy", "history", "FOLD")
    assert "new_milli_minutes=250" in capsys.readouterr().out
    cli.ok(
        "timestudy",
        "efficiency",
        "FOLD",
        "--units",
        "480",
        "--actual-minutes",
        "120",
        "--hourly-rate-cents",
        "1800",
    )
    assert (
        cli(
            "timestudy",
            "efficiency",
            "FOLD",
            "--units",
            "240",
            "--actual-minutes",
            "120",
        )
        == 1
    )
    cli.ok("timestudy", "operation-retire", "FOLD")


def test_linebalance_group(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.ok(
        "linebalance",
        "study-create",
        "--code",
        "LB-1",
        "--name",
        "Finishing",
        "--available-minutes",
        "450",
        "--demand-units",
        "300",
        "--plant",
        "NORTH",
    )
    tasks = [
        ("A", "Shake", "400", None),
        ("B", "Feed", "600", "A"),
        ("C", "Iron", "800", "B"),
        ("D", "Fold", "500", "C"),
        ("E", "Pack", "300", "D"),
        ("F", "Inspect", "200", "E"),
    ]
    for code, name, milli, predecessors in tasks:
        argv = [
            "linebalance",
            "task-add",
            "LB-1",
            "--task",
            code,
            "--name",
            name,
            "--milli-minutes",
            milli,
        ]
        if predecessors:
            argv += ["--predecessors", predecessors]
        cli.ok(*argv)
    cli.ok("linebalance", "tasks", "LB-1")
    cli.ok("linebalance", "balance", "LB-1")
    assert "stations_used=3" in capsys.readouterr().out
    assert cli("linebalance", "balance", "LB-1", "--min-efficiency-bps", "9000") == 1
    cli.ok("linebalance", "assignments", "LB-1")
    cli.ok("linebalance", "show", "LB-1")
    cli.ok("linebalance", "list")
    cli.ok("linebalance", "what-if", "LB-1", "--demands", "300,450")
    assert cli("linebalance", "what-if", "LB-1", "--demands", "900") == 1
    cli.ok("linebalance", "finalise", "LB-1")


def test_oee_group(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.ok(
        "machine",
        "add",
        "--code",
        "W-1",
        "--plant",
        "NORTH",
        "--name",
        "Washer 1",
        "--kind",
        "washer",
        "--capacity-grams",
        "120000",
        "--programs",
        "standard",
    )
    cli.ok("oee", "seed-categories")
    cli.ok("oee", "categories")
    cli.ok("oee", "tree")
    cli.ok(
        "oee",
        "category-add",
        "--code",
        "steam_loss",
        "--name",
        "Steam supply",
        "--kind",
        "availability",
        "--parent",
        "availability_loss",
    )
    cli.ok(
        "oee",
        "event-record",
        "--code",
        "E1",
        "--machine",
        "W-1",
        "--category",
        "changeover",
        "--started-at",
        "2027-01-04T06:00",
        "--ended-at",
        "2027-01-04T06:30",
    )
    cli.ok(
        "oee",
        "event-record",
        "--code",
        "E2",
        "--machine",
        "W-1",
        "--category",
        "breakdown_mechanical",
        "--started-at",
        "2027-01-04T08:00",
    )
    assert cli("oee", "events", "--open") == 1
    cli.ok("oee", "event-close", "E2", "--ended-at", "2027-01-04T08:45")
    cli.ok("oee", "events", "--machine", "W-1")
    cli.ok(
        "oee",
        "run-create",
        "--code",
        "OEE-1",
        "--machine",
        "W-1",
        "--period-start",
        "2027-01-04T06:00",
        "--period-end",
        "2027-01-04T14:00",
        "--ideal-cycle-milli-minutes",
        "500",
        "--total-pieces",
        "700",
        "--good-pieces",
        "665",
        "--rewash-pieces",
        "28",
        "--reject-pieces",
        "7",
    )
    # 73.89% is below the 85% world-class target: exit 1.
    assert cli("oee", "compute", "OEE-1") == 1
    assert "oee_bps=7389" in capsys.readouterr().out
    cli.ok("oee", "compute", "OEE-1", "--target-bps", "7000")
    assert cli("oee", "finalise", "OEE-1") == 1
    cli.ok("oee", "show", "OEE-1")
    cli.ok("oee", "list", "--machine", "W-1")
    assert (
        cli(
            "oee",
            "report",
            "--period-start",
            "2027-01-04",
            "--period-end",
            "2027-01-04",
            "--plant",
            "NORTH",
        )
        == 1
    )
    cli.ok("oee", "pareto", "--period-start", "2027-01-04", "--period-end", "2027-01-04")
    assert (
        cli(
            "oee",
            "pareto",
            "--period-start",
            "2027-01-04",
            "--period-end",
            "2027-01-04",
            "--max-top-share-bps",
            "1000",
        )
        == 1
    )
    cli.ok("oee", "loss-tree", "--period-start", "2027-01-04", "--period-end", "2027-01-04")


def test_migration_and_export_spec_shape(db: Database) -> None:
    assert PRODUCTION_MIGRATIONS[0][0] == 31
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    production_tables = {
        "tunnel_washers",
        "tunnel_compartments",
        "tunnel_runs",
        "tunnel_run_batches",
        "changeover_rules",
        "sequence_plans",
        "sequence_plan_lines",
        "labour_operations",
        "time_studies",
        "time_study_observations",
        "labour_standard_history",
        "line_balance_studies",
        "line_tasks",
        "line_assignments",
        "oee_loss_categories",
        "oee_events",
        "oee_runs",
    }
    assert production_tables <= tables
    assert production_tables <= set(TABLES)
    assert EXPORT_VERSION >= 28
    for table in production_tables:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table


def test_production_health_checks_clean_and_dirty(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = production_health_checks(db, tables)
    assert checks
    assert all(check["status"] == "ok" for check in checks)
    assert production_health_checks(db, set()) == []
