"""Sourcing CLI groups end to end: purchplan, rebate, consignment, vmi, spares."""

from __future__ import annotations

from datetime import date

from conftest import Cli

TODAY = date.today().isoformat()


def seed_store(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.ok(
        "consumable",
        "add",
        "--code",
        "DET-ALK",
        "--name",
        "Alkali",
        "--category",
        "chemical",
        "--unit",
        "ml",
    )
    cli.ok(
        "consumable",
        "add",
        "--code",
        "SEAL-01",
        "--name",
        "Seal",
        "--category",
        "spare_part",
        "--unit",
        "piece",
    )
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
    cli.ok(
        "supplier",
        "product-add",
        "--supplier",
        "CHEMCO",
        "--sku",
        "ALK-500",
        "--name",
        "Alkali 500ml",
        "--price",
        "4.00",
        "--consumable",
        "DET-ALK",
        "--pack-quantity",
        "500",
    )
    cli.ok(
        "supplier",
        "product-add",
        "--supplier",
        "CHEMCO",
        "--sku",
        "SEAL-01-P",
        "--name",
        "Seal",
        "--price",
        "2.50",
        "--consumable",
        "SEAL-01",
    )
    cli.ok(
        "consumable",
        "receive",
        "DET-ALK",
        "--quantity",
        "1500",
        "--cost",
        "12.00",
        "--plant",
        "NORTH",
    )
    cli.ok("consumable", "issue", "DET-ALK", "--quantity", "1000", "--plant", "NORTH")


def test_purchplan_group(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed_store(cli)
    cli.ok(
        "purchplan",
        "generate",
        "--code",
        "PLAN-1",
        "--as-of",
        TODAY,
        "--plant",
        "NORTH",
        "--horizon-days",
        "6",
        "--window-days",
        "10",
    )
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
    cli.ok(
        "consumable",
        "receive",
        "DET-ALK",
        "--quantity",
        "100000",
        "--plant",
        "NORTH",
    )
    assert (
        cli(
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
        )
        == 1
    )
    cli.ok("purchplan", "cancel", "PLAN-1", "--reason", "covered")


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
    assert (
        cli(
            "rebate",
            "accrue",
            "SC-1",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-03-31",
        )
        == 1
    )
    cli.ok(
        "rebate",
        "spend",
        "SC-1",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-03-31",
    )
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
    cli.ok("consignment", "show", "CON-1")
    cli.ok("consignment", "list")
    cli.ok("consignment", "movements", "CON-1")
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
    cli.ok(
        "consumable",
        "add",
        "--code",
        "PKG-BAG",
        "--name",
        "Bags",
        "--category",
        "packaging",
        "--unit",
        "piece",
    )
    cli.ok(
        "supplier",
        "product-add",
        "--supplier",
        "CHEMCO",
        "--sku",
        "BAG-10",
        "--name",
        "Bag pack",
        "--price",
        "3.00",
        "--consumable",
        "PKG-BAG",
        "--pack-quantity",
        "10",
    )
    cli.ok(
        "consumable",
        "receive",
        "PKG-BAG",
        "--quantity",
        "5",
        "--plant",
        "NORTH",
    )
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


def test_spares_group(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed_store(cli)
    assert cli("spares", "unprofiled") == 1
    cli.ok(
        "consumable",
        "receive",
        "SEAL-01",
        "--quantity",
        "50",
        "--plant",
        "NORTH",
    )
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
    assert (
        cli(
            "spares",
            "recommend",
            "--consumable",
            "SEAL-01",
            "--as-of",
            TODAY,
            "--window-days",
            "10",
        )
        == 1
    )
    assert cli("spares", "optimise", "--as-of", TODAY, "--window-days", "10") == 1
    cli.ok(
        "spares",
        "apply",
        "--consumable",
        "SEAL-01",
        "--as-of",
        TODAY,
        "--window-days",
        "10",
    )
    cli.ok("spares", "suggest-cost", "--consumable", "SEAL-01")
    cli.ok("spares", "unprofiled")
