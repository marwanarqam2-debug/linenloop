"""Sustainability CLI groups end to end."""

from __future__ import annotations

from conftest import Cli


def test_sustainability_cli(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    cli.add_customer()
    cli.ok(
        "item",
        "add",
        "--code",
        "SHT-Q",
        "--name",
        "Queen sheet",
        "--category",
        "sheet",
        "--rental",
        "1.85",
        "--replacement",
        "24.00",
        "--weight-grams",
        "500",
    )
    cli.ok(
        "sustain",
        "factor-set",
        "--kind",
        "energy",
        "--grams",
        "400",
        "--effective-from",
        "2026-01-01",
        "--source",
        "operator factor",
    )
    cli.ok("sustain", "factors")
    assert "energy" in capsys.readouterr().out
    cli.ok("sustain", "intensity", "--period-start", "2027-01-01", "--period-end", "2027-01-31")
    cli.ok(
        "sustain",
        "target-set",
        "--code",
        "T-1",
        "--metric",
        "water_per_kg",
        "--target-milli",
        "9000",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-01-31",
    )
    cli.ok("sustain", "targets")
    cli.ok("stock", "receive", "--item", "SHT-Q", "--quantity", "20")
    cli.ok(
        "stock", "move", "--item", "SHT-Q", "--from", "plant", "--to", "retired", "--quantity", "5"
    )
    cli.ok(
        "textile",
        "dispose",
        "--code",
        "DISP-1",
        "--item",
        "SHT-Q",
        "--quantity",
        "5",
        "--route",
        "recycle",
        "--disposed-on",
        "2027-02-01",
    )
    cli.ok("textile", "list", "--route", "recycle")
    cli.ok("textile", "summary", "--period-start", "2027-02-01", "--period-end", "2027-02-28")
    assert cli("textile", "mass-balance", "--item", "SHT-Q") == 0
    cli.ok("wearer", "add", "--code", "W-1", "--customer", "HTL-01", "--name", "Ana")
    cli.ok("wearer", "fitting", "W-1", "--item", "SHT-Q", "--size", "M", "--sets", "3")
    cli.ok(
        "wearer",
        "exchange",
        "--code",
        "EX-1",
        "--wearer",
        "W-1",
        "--item",
        "SHT-Q",
        "--to-size",
        "L",
        "--exchanged-on",
        "2027-02-01",
    )
    cli.ok("wearer", "show", "W-1")
    cli.ok("wearer", "size-demand", "--customer", "HTL-01")
    cli.ok(
        "room",
        "add",
        "--code",
        "RT-1",
        "--customer",
        "HTL-01",
        "--name",
        "Standard",
        "--rooms",
        "50",
        "--occupancy-bps",
        "8000",
    )
    cli.ok("room", "line", "RT-1", "--item", "SHT-Q", "--pieces-per-room-milli", "2000")
    assert cli("room", "par-model", "--customer", "HTL-01") == 1  # under par
    cli.ok("room", "scenario", "--customer", "HTL-01", "--occupancy-bps", "5000")
    cli.ok("room", "list", "--customer", "HTL-01")
