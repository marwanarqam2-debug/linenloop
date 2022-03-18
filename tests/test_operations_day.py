"""One full operations day through the real CLI, end to end.

Sites, contacts, rate cards, routes, charges and invoicing are tested
unit by unit elsewhere; this test proves they compose: the price on the
invoice comes from the rate card, the loss charge from the collection
shortfall, and the route load from the same delivery lines.
"""

from __future__ import annotations

import json

import pytest

from conftest import Cli


def test_full_operations_day(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    def ok(*argv: str) -> None:
        assert cli(*argv) == 0, argv

    ok("init")
    ok(
        "customer",
        "add",
        "--code",
        "HTL-01",
        "--name",
        "Harbour Hotel",
        "--kind",
        "hotel",
        "--credit-limit",
        "10000.00",
    )
    ok(
        "site",
        "add",
        "--customer",
        "HTL-01",
        "--code",
        "north",
        "--name",
        "North Wing",
        "--window-start",
        "06:00",
        "--window-end",
        "09:00",
        "--latitude",
        "51.51",
        "--longitude",
        "-0.12",
    )
    ok(
        "contact",
        "add",
        "--customer",
        "HTL-01",
        "--name",
        "Jo",
        "--role",
        "operations",
        "--email",
        "jo@example.com",
        "--site",
        "north",
        "--primary",
    )
    ok(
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
        "650",
    )
    ok(
        "contract",
        "add",
        "--code",
        "C-1",
        "--customer",
        "HTL-01",
        "--starts",
        "2027-01-01",
        "--site",
        "north",
    )
    ok("contract", "line", "C-1", "--item", "SHT-Q", "--par", "120")
    ok("contract", "activate", "C-1")

    # Negotiated tier: 1.50/piece at 100+ instead of the 1.85 catalogue.
    ok("rate-card", "create", "--code", "RC-2027", "--name", "2027 rates")
    ok("rate-card", "line", "RC-2027", "--item", "SHT-Q", "--min-quantity", "1", "--rental", "1.70")
    ok(
        "rate-card",
        "line",
        "RC-2027",
        "--item",
        "SHT-Q",
        "--min-quantity",
        "100",
        "--rental",
        "1.50",
    )
    ok("rate-card", "activate", "RC-2027")
    ok("rate-card", "assign", "RC-2027", "--contract", "C-1", "--effective-from", "2027-01-01")

    ok("stock", "receive", "--item", "SHT-Q", "--quantity", "300")
    ok(
        "stock",
        "move",
        "--item",
        "SHT-Q",
        "--from",
        "plant",
        "--to",
        "customer",
        "--quantity",
        "120",
        "--customer",
        "HTL-01",
    )

    ok(
        "vehicle",
        "add",
        "--code",
        "VAN-1",
        "--name",
        "Sprinter",
        "--capacity-grams",
        "800000",
        "--capacity-pieces",
        "2000",
    )
    ok("delivery", "plan", "--code", "D-1", "--contract", "C-1", "--on", "2027-02-01")
    ok("delivery", "line", "D-1", "--item", "SHT-Q", "--kind", "deliver", "--quantity", "120")
    ok("delivery", "line", "D-1", "--item", "SHT-Q", "--kind", "collect", "--quantity", "120")
    ok(
        "route",
        "create",
        "--code",
        "R-1",
        "--name",
        "Monday north",
        "--on",
        "2027-02-01",
        "--vehicle",
        "VAN-1",
        "--driver",
        "Jo",
        "--depot-latitude",
        "51.50",
        "--depot-longitude",
        "-0.14",
    )
    ok("route", "add-stop", "R-1", "--delivery", "D-1")
    ok("route", "load", "R-1")
    ok("delivery", "pick", "D-1")
    ok("route", "dispatch", "R-1")
    ok("delivery", "dispatch", "D-1")
    # 120 clean in, 112 soiled back, 3 of them damaged: 8 lost.
    ok(
        "delivery",
        "complete",
        "D-1",
        "--delivered",
        "SHT-Q=120",
        "--collected",
        "SHT-Q=112",
        "--damaged",
        "SHT-Q=3",
    )
    ok("route", "complete-stop", "R-1", "--delivery", "D-1")
    ok("route", "complete", "R-1")

    capsys.readouterr()
    ok("charge", "generate", "--delivery", "D-1", "--tolerance", "2", "--damage-unit", "6.00")
    generated = capsys.readouterr().out
    assert "D-1-SHT-Q-LOSS" in generated
    assert "D-1-SHT-Q-DAMAGE" in generated

    ok(
        "invoice",
        "generate",
        "--code",
        "INV-1",
        "--customer",
        "HTL-01",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
    )
    capsys.readouterr()
    assert cli("--json", "invoice", "show", "INV-1") == 0
    invoice = json.loads(capsys.readouterr().out)
    # Rental 120 x 150 (tier) + loss 6 x 2400 (8 short, tolerance 2)
    # + damage 3 x 600 = 18000 + 14400 + 1800.
    assert invoice["total_cents"] == 34200
    ok("invoice", "issue", "INV-1", "--on", "2027-03-01")
    ok(
        "invoice",
        "pay",
        "INV-1",
        "--amount",
        "342.00",
        "--method",
        "bank_transfer",
        "--on",
        "2027-03-05",
    )
    capsys.readouterr()
    assert cli("--json", "customer", "position", "HTL-01") == 0
    position = json.loads(capsys.readouterr().out)
    assert position["outstanding_cents"] == 0
    ok("doctor")
    ok("health")
