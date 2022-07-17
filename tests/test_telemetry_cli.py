"""Meter, load-plan and KPI command groups."""

from __future__ import annotations

from conftest import Cli


def test_telemetry_cli(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.ok("meter", "add", "--code", "ELEC-1", "--kind", "energy", "--plant", "NORTH")
    cli.ok("meter", "list")
    cli.ok("meter", "show", "ELEC-1")
    cli.ok(
        "meter",
        "set-rate",
        "--kind",
        "energy",
        "--millicents-per-unit",
        "25000",
        "--effective-from",
        "2026-01-01",
    )
    cli.ok(
        "meter", "reading", "ELEC-1", "--at", "2027-01-01T00:00", "--cumulative-milli", "1000000"
    )
    cli.ok(
        "meter", "reading", "ELEC-1", "--at", "2027-01-01T12:00", "--cumulative-milli", "1045000"
    )
    cli.ok(
        "meter", "consumption", "ELEC-1", "--start", "2027-01-01T00:00", "--end", "2027-01-01T23:59"
    )
    cli.ok("meter", "intensity", "--period-start", "2027-01-01", "--period-end", "2027-01-31")
    cli.ok("load-plan", "queued", "--plant", "NORTH")
    cli.ok("kpi", "dashboard", "--period-start", "2027-01-01", "--period-end", "2027-01-31")
    cli.ok(
        "kpi",
        "snapshot",
        "--code",
        "KPI-1",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-01-31",
    )
    cli.ok("kpi", "list")
    cli.ok("kpi", "show", "KPI-1")
