"""Sourcing CLI groups end to end: purchplan, rebate, consignment, vmi, spares."""

from __future__ import annotations

from datetime import date

from conftest import Cli

TODAY = date.today().isoformat()


def add_consumable(cli: Cli, code: str, name: str, category: str, unit: str) -> None:
    cli.ok(
        "consumable",
        "add",
        "--code",
        code,
        "--name",
        name,
        "--category",
        category,
        "--unit",
        unit,
    )


def add_product(
    cli: Cli, sku: str, name: str, price: str, consumable: str, pack: str | None = None
) -> None:
    args = [
        "supplier",
        "product-add",
        "--supplier",
        "CHEMCO",
        "--sku",
        sku,
        "--name",
        name,
        "--price",
        price,
        "--consumable",
        consumable,
    ]
    if pack:
        args += ["--pack-quantity", pack]
    cli.ok(*args)


def receive(cli: Cli, code: str, quantity: str, cost: str | None = None) -> None:
    args = ["consumable", "receive", code, "--quantity", quantity, "--plant", "NORTH"]
    if cost:
        args += ["--cost", cost]
    cli.ok(*args)


def seed_store(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    add_consumable(cli, "DET-ALK", "Alkali", "chemical", "ml")
    add_consumable(cli, "SEAL-01", "Seal", "spare_part", "piece")
    cli.ok(
        "supplier",
        "add",
        "--code",
        "CHEMCO",
        "--name",
        "Chem Co",
        "--lead-time",
        "4",
        "--payment-terms",
        "30",
    )
    add_product(cli, "ALK-500", "Alkali 500ml", "4.00", "DET-ALK", pack="500")
    add_product(cli, "SEAL-01-P", "Seal", "2.50", "SEAL-01")
    receive(cli, "DET-ALK", "1500", cost="12.00")
    cli.ok("consumable", "issue", "DET-ALK", "--quantity", "1000", "--plant", "NORTH")


def generate_plan(cli: Cli, horizon: str | None = None) -> int:
    args = [
        "purchplan",
        "generate",
        "--code",
        "PLAN-1",
        "--as-of",
        TODAY,
        "--plant",
        "NORTH",
        "--window-days",
        "10",
    ]
    if horizon:
        args += ["--horizon-days", horizon]
    return cli(*args)


def test_purchplan_group(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed_store(cli)
    assert generate_plan(cli, horizon="6") == 0
    assert "PLAN-1" in capsys.readouterr().out
    cli.ok("purchplan", "lines", "PLAN-1")
    assert "DET-ALK" in capsys.readouterr().out
    cli.ok("purchplan", "show", "PLAN-1")
    cli.ok("purchplan", "list")
    # The planner cannot approve; a second actor can.
    assert cli("purchplan", "approve", "PLAN-1") == 2
    cli.ok("purchplan", "approve", "PLAN-1", actor="pat")
    # Order-by date is already past: the negative answer.
    assert cli("purchplan", "overdue", "--as-of", TODAY) == 1
    cli.ok(
        "purchplan",
        "convert",
        "PLAN-1",
        "--order-prefix",
        "PO-PLAN",
        "--ordered-on",
        TODAY,
    )
    cli.ok("purchase-order", "show", "PO-PLAN-1")
    assert cli("purchplan", "show", "PLAN-X") == 2


def test_purchplan_empty_plan_exit_1(cli: Cli) -> None:
    seed_store(cli)
    receive(cli, "DET-ALK", "100000")
    assert generate_plan(cli) == 1
    cli.ok("purchplan", "cancel", "PLAN-1", "--reason", "covered")


def rebate_period(cli: Cli, leaf: str) -> int:
    return cli(
        "rebate",
        leaf,
        "SC-1",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-03-31",
    )


def test_rebate_group(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed_store(cli)
    cli.ok(
        "rebate",
        "add-contract",
        "--code",
        "SC-1",
        "--supplier",
        "CHEMCO",
        "--title",
        "2027 rebate",
        "--starts",
        "2027-01-01",
        "--ends",
        "2027-12-31",
    )
    cli.ok("rebate", "add-tier", "SC-1", "--threshold-cents", "10000", "--rate-bps", "200")
    cli.ok("rebate", "tiers", "SC-1")
    cli.ok("rebate", "activate", "SC-1")
    cli.ok("rebate", "contracts")
    cli.ok("rebate", "show", "SC-1")
    # No matched invoices yet: accruing nothing is exit 1.
    assert rebate_period(cli, "accrue") == 1
    assert rebate_period(cli, "spend") == 0
    cli.ok("rebate", "accruals", "SC-1")
    cli.ok("rebate", "summary")
    assert cli("rebate", "expiring", "--as-of", "2027-12-15") == 1
    assert "SC-1" in capsys.readouterr().out
    cli.ok("rebate", "terminate", "SC-1")


def test_consignment_group(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed_store(cli)
    cli.ok(
        "consignment",
        "add",
        "--code",
        "CON-1",
        "--supplier",
        "CHEMCO",
        "--consumable",
        "SEAL-01",
        "--unit-price-millicents",
        "250000",
        "--starts",
        "2027-01-01",
        "--plant",
        "NORTH",
        "--sku",
        "SEAL-01-P",
        "--max-quantity",
        "100",
    )
    cli.ok("consignment", "activate", "CON-1")
    cli.ok("consignment", "receive", "CON-1", "--quantity", "40", "--on", "2027-01-05")
    cli.ok(
        "consignment",
        "consume",
        "CON-1",
        "--quantity",
        "6",
        "--payable-code",
        "CPAY-1",
        "--on",
        "2027-01-10",
    )
    for leaf in ("show", "list", "movements"):
        cli.ok("consignment", leaf, *(("CON-1",) if leaf != "list" else ()))
    cli.ok("consignment", "payables", "--status", "open")
    assert cli("consignment", "overdue", "--as-of", "2027-03-01") == 1
    # Counted 33 against held 34: variance is exit 1, billed as shrinkage.
    assert (
        cli(
            "consignment",
            "reconcile",
            "CON-1",
            "--counted",
            "33",
            "--on",
            "2027-01-31",
            "--bill-shrinkage",
            "--payable-code",
            "CPAY-S",
        )
        == 1
    )
    cli.ok("consignment", "position")
    assert "CHEMCO" in capsys.readouterr().out
    cli.ok(
        "consignment",
        "settle",
        "CPAY-1",
        "--on",
        "2027-02-01",
        "--settlement-ref",
        "PAY-1",
    )
    cli.ok("consignment", "return", "CON-1", "--quantity", "33", "--on", "2027-02-02")
    # CPAY-S is still open, so closing is refused with exit 2.
    assert cli("consignment", "close", "CON-1") == 2


def test_vmi_group(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed_store(cli)
    add_consumable(cli, "PKG-BAG", "Bags", "packaging", "piece")
    add_product(cli, "BAG-10", "Bag pack", "3.00", "PKG-BAG", pack="10")
    receive(cli, "PKG-BAG", "5")
    cli.ok(
        "vmi",
        "add",
        "--code",
        "VMI-1",
        "--supplier",
        "CHEMCO",
        "--consumable",
        "PKG-BAG",
        "--sku",
        "BAG-10",
        "--min-quantity",
        "20",
        "--max-quantity",
        "100",
        "--starts",
        "2027-01-01",
        "--plant",
        "NORTH",
    )
    cli.ok("vmi", "activate", "VMI-1")
    cli.ok("vmi", "show", "VMI-1")
    cli.ok("vmi", "list")
    assert cli("vmi", "compliance") == 1  # below min
    # Proposals arising is the negative/actionable answer.
    assert cli("vmi", "generate", "--code-prefix", "PROP", "--as-of", "2027-01-10") == 1
    cli.ok("vmi", "proposals", "--status", "proposed")
    assert "PROP-1" in capsys.readouterr().out
    cli.ok("vmi", "accept", "PROP-1", actor="pat")
    cli.ok("vmi", "convert", "PROP-1", "--order-code", "PO-VMI")
    cli.ok("purchase-order", "show", "PO-VMI")


def spares_window(cli: Cli, leaf: str) -> int:
    return cli(
        "spares",
        leaf,
        "--consumable",
        "SEAL-01",
        "--as-of",
        TODAY,
        "--window-days",
        "10",
    )


def test_spares_group(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed_store(cli)
    assert cli("spares", "unprofiled") == 1
    receive(cli, "SEAL-01", "50")
    cli.ok("consumable", "issue", "SEAL-01", "--quantity", "20", "--plant", "NORTH")
    cli.ok(
        "spares",
        "profile",
        "--consumable",
        "SEAL-01",
        "--criticality",
        "V",
        "--lead-time-days",
        "9",
        "--unit-cost-cents",
        "1000",
        "--stockout-cost-cents",
        "5000",
        "--service-level",
        "95",
        "--review-days",
        "30",
    )
    cli.ok("spares", "show", "--consumable", "SEAL-01")
    cli.ok("spares", "list")
    cli.ok("spares", "matrix", "--as-of", TODAY)
    assert "AV" in capsys.readouterr().out
    # On hand 30 below recommended min 48: exit 1.
    assert spares_window(cli, "recommend") == 1
    assert cli("spares", "optimise", "--as-of", TODAY, "--window-days", "10") == 1
    assert spares_window(cli, "apply") == 0
    cli.ok("spares", "suggest-cost", "--consumable", "SEAL-01")
    cli.ok("spares", "unprofiled")
