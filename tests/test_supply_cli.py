"""Supply-chain CLI group: leaves and exit-1 negatives."""

from __future__ import annotations

from conftest import Cli


def _seed_cli(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.ok("plant", "add", "--code", "SOUTH", "--name", "South plant")
    cli.add_customer()
    cli.add_item()
    cli.ok("supplier", "add", "--code", "CHEMCO", "--name", "Chem Co")
    cli.add_vehicle()
    for code, kind in (("DOCK-IN", "inbound"), ("DOCK-OUT", "outbound")):
        cli.ok(
            "supply-chain",
            "door-add",
            "--code",
            code,
            "--plant",
            "NORTH",
            "--name",
            code,
            "--kind",
            kind,
            "--open-time",
            "06:00",
            "--close-time",
            "18:00",
            "--max-pallets",
            "20",
            "--max-weight-grams",
            "20000000",
            "--detention",
            "12.50",
        )
    cli.ok(
        "supply-chain",
        "window-add",
        "--code",
        "WIN-1",
        "--supplier",
        "CHEMCO",
        "--plant",
        "NORTH",
        "--weekdays",
        "mon,tue,wed,thu,fri",
        "--starts-on",
        "2027-01-01",
        "--ends-on",
        "2027-12-31",
        "--window-start",
        "06:00",
        "--window-end",
        "12:00",
        "--slot-minutes",
        "60",
        "--max-pallets",
        "30",
    )


def test_dock_cli(cli: Cli) -> None:
    _seed_cli(cli)
    cli.ok("supply-chain", "door-list", "--plant", "NORTH")
    cli.ok("supply-chain", "door-show", "DOCK-IN")
    cli.ok("supply-chain", "window-list")
    cli.ok("supply-chain", "window-show", "WIN-1")
    book = [
        "supply-chain",
        "appointment-book",
        "--door",
        "DOCK-IN",
        "--direction",
        "inbound",
        "--source-kind",
        "supplier_delivery",
        "--start",
        "2027-02-01T07:00",
        "--end",
        "2027-02-01T08:00",
        "--pallets",
        "5",
        "--pieces",
        "100",
        "--weight-grams",
        "65000",
        "--supplier",
        "CHEMCO",
    ]
    cli.ok(*book, "--code", "APT-1")
    cli.ok(*book, "--code", "APT-2")
    # Competing requests: dock-report is a negative answer.
    assert cli("supply-chain", "dock-report", "--plant", "NORTH", "--date", "2027-02-01") == 1
    cli.ok("supply-chain", "appointment-advance", "APT-1", "confirm", "--at", "2027-01-31T09:00")
    assert (
        cli("supply-chain", "appointment-advance", "APT-2", "confirm", "--at", "2027-01-31T10:00")
        == 2
    )
    cli.ok(
        "supply-chain",
        "appointment-reschedule",
        "APT-2",
        "--start",
        "2027-02-01T08:00",
        "--end",
        "2027-02-01T09:00",
    )
    assert cli("supply-chain", "dock-report", "--plant", "NORTH", "--date", "2027-02-01") == 0
    cli.ok("supply-chain", "appointment-list", "--date", "2027-02-01")
    cli.ok("supply-chain", "appointment-show", "APT-1")
    cli.ok("supply-chain", "appointment-advance", "APT-1", "check_in", "--at", "2027-02-01T07:05")
    cli.ok("supply-chain", "appointment-advance", "APT-1", "start", "--at", "2027-02-01T07:10")
    cli.ok("supply-chain", "appointment-advance", "APT-1", "complete", "--at", "2027-02-01T08:10")
    # Fractional cents in a money argument are refused.
    assert (
        cli(
            "supply-chain",
            "door-add",
            "--code",
            "DOCK-X",
            "--plant",
            "NORTH",
            "--name",
            "X",
            "--kind",
            "inbound",
            "--open-time",
            "06:00",
            "--close-time",
            "18:00",
            "--max-pallets",
            "5",
            "--max-weight-grams",
            "1000",
            "--detention",
            "1.005",
        )
        == 2
    )
    assert cli("supply-chain", "door-show", "NOPE") == 2


def test_crossdock_cli(cli: Cli) -> None:
    _seed_cli(cli)
    cli.ok(
        "supply-chain",
        "lane-add",
        "--code",
        "LANE-1",
        "--plant",
        "NORTH",
        "--name",
        "Lane 1",
        "--inbound-door",
        "DOCK-IN",
        "--outbound-door",
        "DOCK-OUT",
        "--max-pallets",
        "10",
        "--target-dwell-minutes",
        "120",
    )
    cli.ok("supply-chain", "lane-list")
    cli.ok(
        "supply-chain",
        "shipment-create",
        "--code",
        "XD-1",
        "--lane",
        "LANE-1",
        "--source-kind",
        "supplier",
        "--destination-kind",
        "customer",
        "--expected-at",
        "2027-02-01T07:30",
        "--pallets",
        "4",
        "--weight-grams",
        "65000",
        "--supplier",
        "CHEMCO",
        "--destination-customer",
        "HTL-01",
    )
    cli.ok("supply-chain", "shipment-line", "XD-1", "--item", "SHT-Q", "--quantity", "100")
    cli.ok("supply-chain", "shipment-advance", "XD-1", "receive", "--at", "2027-02-01T07:40")
    # Open past the 120-minute target at 10:00: negative answer.
    assert cli("supply-chain", "crossdock-dwell", "--as-of", "2027-02-01T10:00") == 1
    cli.ok(
        "supply-chain",
        "shipment-sort",
        "XD-1",
        "--item",
        "SHT-Q",
        "--bin",
        "BIN-A",
        "--quantity",
        "95",
        "--damaged",
        "5",
        "--at",
        "2027-02-01T08:10",
    )
    cli.ok("supply-chain", "shipment-advance", "XD-1", "stage", "--at", "2027-02-01T08:20")
    cli.ok(
        "supply-chain",
        "shipment-load",
        "XD-1",
        "--item",
        "SHT-Q",
        "--quantity",
        "95",
        "--at",
        "2027-02-01T08:30",
    )
    cli.ok("supply-chain", "shipment-advance", "XD-1", "depart", "--at", "2027-02-01T08:40")
    assert cli("supply-chain", "crossdock-dwell", "--as-of", "2027-02-01T10:00") == 0
    cli.ok("supply-chain", "shipment-list", "--lane", "LANE-1")
    cli.ok("supply-chain", "shipment-show", "XD-1")
    cli.ok("supply-chain", "lane-status", "LANE-1", "paused")


def test_returns_cli(cli: Cli) -> None:
    _seed_cli(cli)
    cli.ok(
        "supply-chain",
        "centre-add",
        "--code",
        "CTR-1",
        "--plant",
        "NORTH",
        "--name",
        "Returns",
        "--daily-capacity-pieces",
        "1000",
        "--wash-rate",
        "0.35",
        "--repair-rate",
        "1.80",
        "--downgrade-rate",
        "0.20",
        "--disposal-rate",
        "0.90",
    )
    cli.ok("supply-chain", "centre-list")
    cli.ok("supply-chain", "centre-show", "CTR-1")
    cli.ok(
        "supply-chain",
        "intake-open",
        "--code",
        "RET-1",
        "--centre",
        "CTR-1",
        "--source-kind",
        "customer_return",
        "--received-at",
        "2027-02-01T09:00",
        "--declared-pieces",
        "100",
        "--customer",
        "HTL-01",
    )
    cli.ok("supply-chain", "intake-line", "RET-1", "--item", "SHT-Q", "--quantity", "100")
    cli.ok(
        "supply-chain",
        "intake-count",
        "RET-1",
        "--counted-pieces",
        "100",
        "--at",
        "2027-02-01T10:00",
    )
    # Grading without a disposal reason fails.
    assert (
        cli(
            "supply-chain",
            "intake-grade",
            "RET-1",
            "--item",
            "SHT-Q",
            "--grade-a",
            "70",
            "--grade-b",
            "20",
            "--grade-c",
            "6",
            "--grade-d",
            "4",
            "--at",
            "2027-02-01T11:00",
        )
        == 2
    )
    cli.ok(
        "supply-chain",
        "intake-grade",
        "RET-1",
        "--item",
        "SHT-Q",
        "--grade-a",
        "70",
        "--grade-b",
        "20",
        "--grade-c",
        "6",
        "--grade-d",
        "4",
        "--at",
        "2027-02-01T11:00",
        "--reason",
        "torn",
    )
    cli.ok(
        "supply-chain", "intake-route", "RET-1", "--stock-from", "none", "--at", "2027-02-01T12:00"
    )
    for grade in "abcd":
        cli.ok(
            "supply-chain",
            "disposition-complete",
            f"RET-1-SHT-Q-{grade}",
            "--destination-ref",
            "REF-1",
            "--at",
            "2027-02-01T13:00",
        )
    cli.ok("supply-chain", "intake-advance", "RET-1", "close", "--at", "2027-02-01T14:00")
    cli.ok("supply-chain", "intake-list")
    cli.ok("supply-chain", "intake-show", "RET-1")
    assert (
        cli(
            "supply-chain",
            "returns-report",
            "--period-start",
            "2027-02-01",
            "--period-end",
            "2027-02-28",
            "--as-of",
            "2027-02-10T09:00",
            "--max-age-days",
            "7",
        )
        == 0
    )
    cli.ok("supply-chain", "centre-status", "CTR-1", "paused")


def test_trolley_cli(cli: Cli) -> None:
    _seed_cli(cli)
    cli.ok(
        "supply-chain",
        "trolley-add",
        "--code",
        "TRL-1",
        "--kind",
        "cage",
        "--home-plant",
        "NORTH",
        "--name",
        "Cage 1",
        "--capacity-pieces",
        "200",
        "--capacity-grams",
        "300000",
        "--purchase-cost",
        "450.00",
        "--acquired-on",
        "2026-01-15",
        "--useful-life-months",
        "60",
        "--service-interval-days",
        "90",
    )
    cli.ok("supply-chain", "trolley-list")
    cli.ok("supply-chain", "trolley-show", "TRL-1")
    cli.ok(
        "supply-chain",
        "trolley-move",
        "TRL-1",
        "--to-kind",
        "customer",
        "--at",
        "2027-02-01T08:00",
        "--load-pieces",
        "100",
        "--load-grams",
        "65000",
        "--customer",
        "HTL-01",
    )
    cli.ok("supply-chain", "trolley-history", "TRL-1")
    assert (
        cli("supply-chain", "trolley-overdue", "--as-of", "2027-02-20T08:00", "--days", "14") == 1
    )
    assert (
        cli("supply-chain", "trolley-overdue", "--as-of", "2027-02-10T08:00", "--days", "14") == 0
    )
    cli.ok("supply-chain", "trolley-census", "--as-of", "2027-02-15")
    cli.ok(
        "supply-chain",
        "trolley-move",
        "TRL-1",
        "--to-kind",
        "plant",
        "--at",
        "2027-02-21T08:00",
        "--load-pieces",
        "0",
        "--load-grams",
        "0",
        "--plant",
        "NORTH",
    )
    cli.ok(
        "supply-chain",
        "maintenance-schedule",
        "--code",
        "MNT-1",
        "--trolley",
        "TRL-1",
        "--kind",
        "service",
        "--scheduled-on",
        "2027-02-22",
    )
    cli.ok("supply-chain", "maintenance-list", "--trolley", "TRL-1")
    cli.ok("supply-chain", "maintenance-advance", "MNT-1", "start", "--on", "2027-02-22")
    cli.ok(
        "supply-chain",
        "maintenance-advance",
        "MNT-1",
        "complete",
        "--on",
        "2027-02-23",
        "--cost",
        "75.00",
        "--condition-after",
        "good",
    )
    cli.ok(
        "supply-chain",
        "trolley-advance",
        "TRL-1",
        "retire",
        "--at",
        "2027-03-01T09:00",
        "--reason",
        "frame cracked",
    )
    assert cli("supply-chain", "trolley-show", "NOPE") == 2
