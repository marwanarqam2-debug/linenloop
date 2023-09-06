"""CLI groups for round Z, including every exit-1 negative."""

from __future__ import annotations

import pytest

from conftest import Cli
from linenloop.db import Database
from linenloop.export_spec_analytics import TABLES as ANALYTICS_TABLES
from linenloop.health_analytics import analytics_health_checks
from linenloop.migrations_analytics import ANALYTICS_MIGRATIONS


def test_migration_and_export_spec_shape(db: Database) -> None:
    assert [version for version, _ in ANALYTICS_MIGRATIONS] == [34]
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert set(ANALYTICS_TABLES) <= tables
    for table, columns in ANALYTICS_TABLES.items():
        actual = tuple(str(row["name"]) for row in db.query(f"PRAGMA table_info({table})"))
        assert actual == columns, table
    checks = analytics_health_checks(db, tables)
    assert checks
    assert all(check["status"] == "ok" for check in checks)


def test_cohort_cli(cli: Cli) -> None:
    cli.add_customer()
    cli.add_contract()
    cli.ok("cohort", "run", "--code", "COH-1", "--as-of", "2027-03-31")
    cli.ok("cohort", "list")
    cli.ok("cohort", "show", "COH-1")
    cli.ok("cohort", "matrix", "COH-1")
    cli.ok("cohort", "curve", "COH-1", "--cohort", "2027-01")
    # No invoices: latest retention 0% is below the 50% floor.
    assert cli("cohort", "retention", "COH-1") == 1
    assert cli("cohort", "retention", "COH-1", "--floor-percent", "0") == 0
    assert cli("cohort", "show", "NOPE") == 2


def test_anomaly_cli_exit_codes(cli: Cli) -> None:
    points = "a=10,b=11,c=9,d=10,e=12,f=10,g=11,h=90"
    assert cli("anomaly", "scan", "--points", points, "--method", "mad") == 1
    assert cli("anomaly", "scan", "--points", "a=10,b=11,c=9,d=10,e=12", "--method", "mad") == 0
    cli.ok(
        "anomaly",
        "scan",
        "--code",
        "AN-1",
        "--points",
        "a=10,b=11,c=9,d=10,e=12",
        "--method",
        "mad",
    )
    cli.ok("anomaly", "list")
    cli.ok("anomaly", "show", "AN-1")
    assert cli("anomaly", "flags", "AN-1") == 0
    assert cli("anomaly", "scan") == 2
    assert cli("anomaly", "scan", "--source", "invoices") == 2


def test_elasticity_cli_exit_codes(cli: Cli) -> None:
    points = "80:27951,90:23447,100:20000,110:17336,125:14311,140:12157"
    assert cli("elasticity", "estimate", "--points", points) == 0
    noisy = "80:1000,90:1300,100:900,110:1250,125:950,140:1200"
    assert cli("elasticity", "estimate", "--points", noisy) == 1
    cli.ok("elasticity", "estimate", "--code", "EL-1", "--points", points)
    cli.ok("elasticity", "list")
    cli.ok("elasticity", "show", "EL-1")
    cli.ok("elasticity", "scenarios", "EL-1", "--prices", "90,100,120")
    assert cli("elasticity", "estimate") == 2
    assert cli("elasticity", "estimate", "--points", "100:5,100:6,100:7") == 2


def test_experiment_cli_flow(cli: Cli) -> None:
    cli.ok(
        "experiment",
        "plan",
        "--metric-kind",
        "proportion",
        "--mde",
        "0.02",
        "--baseline-rate",
        "0.10",
    )
    cli.ok(
        "experiment",
        "create",
        "--code",
        "EXP-1",
        "--name",
        "Faster",
        "--metric-kind",
        "continuous",
        "--primary-metric",
        "minutes",
    )
    cli.ok("experiment", "list")
    cli.ok("experiment", "show", "EXP-1")
    cli.ok("experiment", "start", "EXP-1")
    subjects = ",".join(f"SUBJ-{i:03d}" for i in range(20))
    cli.ok("experiment", "assign", "EXP-1", "--subjects", subjects)
    cli.ok("experiment", "assignments", "EXP-1")
    # Identical values in both arms cannot be significant.
    for index in range(20):
        cli.ok(
            "experiment",
            "observe",
            "EXP-1",
            "--subject",
            f"SUBJ-{index:03d}",
            "--value",
            "10" if index % 2 else "12",
        )
    cli.ok("experiment", "summary", "EXP-1")
    assert cli("experiment", "analyse", "EXP-1") == 1
    cli.ok("experiment", "stop", "EXP-1")
    cli.ok("experiment", "decide", "EXP-1", "--decision", "reject", "--note", "no effect")


def test_predict_cli_dataset_and_thin_train(cli: Cli) -> None:
    cli.add_customer()
    cli.add_contract()
    cli.ok("predict", "dataset", "--as-of", "2027-06-01")
    # One labelled customer is not a training set: exit 2, loudly.
    assert cli("predict", "train", "--code", "CHURN-1", "--as-of", "2027-06-01") == 2
    cli.ok("predict", "list")
    assert cli("predict", "show", "NOPE") == 2


@pytest.mark.parametrize(
    "argv",
    [
        ("cohort", "run", "--code", "X", "--granularity", "week"),
        ("anomaly", "scan", "--points", "a=1,b=2", "--method", "mad"),
        ("elasticity", "estimate", "--points", "100:5,120:4"),
        ("experiment", "plan", "--metric-kind", "proportion", "--mde", "0.02"),
    ],
)
def test_bad_input_exits_two(cli: Cli, argv: tuple[str, ...]) -> None:
    assert cli(*argv) == 2
