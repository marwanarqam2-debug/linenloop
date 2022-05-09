from __future__ import annotations

from pathlib import Path

from conftest import Cli


def seed(cli: Cli) -> None:
    cli.ok("init")
    cli.add_customer()
    cli.add_item()


def test_csv_cli_round_trip(cli: Cli, tmp_path: Path) -> None:
    seed(cli)
    target = tmp_path / "customers.csv"
    cli.ok("csv", "export", "customers", str(target))
    assert "HTL-01" in target.read_text(encoding="utf-8")
    assert cli("csv", "import", "customers", str(target), "--dry-run") == 1
    fresh = tmp_path / "new.csv"
    fresh.write_text("code,name,kind\nSPA-01,City Spa,spa\n", encoding="utf-8")
    cli.ok("csv", "import", "customers", str(fresh))
    cli.ok("customer", "show", "SPA-01")


def test_edi_and_billing_cli(cli: Cli, tmp_path: Path) -> None:
    seed(cli)
    cli.ok("contract", "add", "--code", "C-1", "--customer", "HTL-01", "--starts", "2027-01-01")
    cli.ok("contract", "line", "C-1", "--item", "SHT-Q", "--par", "100")
    cli.ok("contract", "activate", "C-1")
    cli.ok("stock", "receive", "--item", "SHT-Q", "--quantity", "200")
    cli.ok("delivery", "plan", "--code", "D-1", "--contract", "C-1", "--on", "2027-01-11")
    cli.ok("delivery", "line", "D-1", "--item", "SHT-Q", "--kind", "deliver", "--quantity", "10")
    cli.ok("delivery", "pick", "D-1")
    cli.ok("delivery", "dispatch", "D-1")
    cli.ok("delivery", "complete", "D-1", "--delivered", "SHT-Q=10")
    target = tmp_path / "batch.llx"
    cli.ok(
        "edi",
        "export",
        str(target),
        "--sender",
        "LINENLOOP",
        "--receiver",
        "HTL-01",
        "--on",
        "2027-02-01",
        "--control",
        "1",
        "--deliveries",
        "D-1",
    )
    cli.ok("edi", "parse", str(target))
    cli.ok(
        "invoice-run",
        "create",
        "--code",
        "RUN-1",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-01-31",
    )
    cli.ok("invoice-run", "generate", "RUN-1")
    assert cli("invoice-run", "approve", "RUN-1") != 0
    cli.ok("invoice-run", "approve", "RUN-1", actor="pat")
    cli.ok("invoice-run", "issue", "RUN-1", "--on", "2027-02-01", actor="pat")
    cli.ok(
        "credit-note",
        "issue",
        "--code",
        "CN-1",
        "--invoice",
        "RUN-1-HTL-01",
        "--amount",
        "8.50",
        "--reason",
        "short delivery",
    )
    cli.ok(
        "payment",
        "record",
        "--code",
        "PAY-1",
        "--customer",
        "HTL-01",
        "--amount",
        "20.00",
        "--method",
        "bank_transfer",
        "--on",
        "2027-02-10",
    )
    cli.ok("payment", "show", "PAY-1")
    cli.ok("dunning", "ageing", "--as-of", "2027-02-15")
