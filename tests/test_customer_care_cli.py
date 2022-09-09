"""Customer-facing CLI groups through the real entry point."""

from __future__ import annotations

import pytest

from conftest import Cli


@pytest.fixture()
def seeded(cli: Cli) -> Cli:
    cli.add_customer()
    cli.add_item(weight_grams=650)
    cli.ok(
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
        "--primary",
    )
    cli.ok(
        "contract",
        "add",
        "--code",
        "C-1",
        "--customer",
        "HTL-01",
        "--starts",
        "2027-01-01",
        "--weekdays",
        "mon,wed,fri",
    )
    cli.ok("contract", "line", "C-1", "--item", "SHT-Q", "--par", "100")
    cli.ok("contract", "activate", "C-1")
    cli.ok("stock", "receive", "--item", "SHT-Q", "--quantity", "300")
    cli.ok("delivery", "plan", "--code", "D-1", "--contract", "C-1", "--on", "2027-02-01")
    cli.ok("delivery", "line", "D-1", "--item", "SHT-Q", "--kind", "deliver", "--quantity", "100")
    cli.ok("delivery", "pick", "D-1")
    cli.ok("delivery", "dispatch", "D-1")
    cli.ok("delivery", "complete", "D-1", "--delivered", "SHT-Q=90")
    return cli


def test_notify_cli(seeded: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seeded.ok(
        "notify",
        "template-add",
        "--code",
        "DEL-DONE",
        "--event",
        "delivery_completed",
        "--subject",
        "Delivery {delivery_code}",
        "--body",
        "{delivered_pieces} pieces for {customer_name}",
    )
    seeded.ok(
        "notify",
        "rule-add",
        "--code",
        "R-1",
        "--event",
        "delivery_completed",
        "--template",
        "DEL-DONE",
    )
    seeded.ok("notify", "delivery", "D-1")
    out = capsys.readouterr().out
    assert "recipient=jo@example.com" in out
    seeded.ok("notify", "outbox", "--status", "queued")
    seeded.ok("notify", "summary")
    code = "MSG-000001"
    seeded.ok("notify", "failed", code, "--reason", "smtp timeout")
    seeded.ok("notify", "sent", code)
    assert seeded("notify", "sent", code) == 2


def test_document_and_service_cli(seeded: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seeded.ok(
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
    seeded.ok("invoice", "issue", "INV-1", "--on", "2027-03-01")
    seeded.ok(
        "document",
        "generate",
        "--code",
        "DOC-1",
        "--kind",
        "invoice",
        "--entity",
        "INV-1",
        "--format",
        "html",
    )
    assert "hash_valid=True" in capsys.readouterr().out
    seeded.ok("document", "list", "--customer", "HTL-01")
    seeded.ok("document", "preview", "--kind", "delivery_note", "--entity", "D-1")
    assert "Delivery note D-1" in capsys.readouterr().out
    seeded.ok("service", "add", "--code", "SL-1", "--customer", "HTL-01")
    seeded.ok(
        "service",
        "otif",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
        "--customer",
        "HTL-01",
    )
    assert "otif_bps=0" in capsys.readouterr().out
    seeded.ok(
        "service",
        "assess",
        "--code",
        "SC-1",
        "--service-level",
        "SL-1",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
    )
    seeded.ok("service", "credits")
    assert seeded("service", "approve", "SC-1") == 2  # same actor
    seeded.ok("service", "approve", "SC-1", actor="pat")
    seeded.ok("service", "apply", "SC-1", "--invoice", "INV-1", "--credit-note", "CN-1")


def test_case_cli(seeded: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seeded.ok(
        "case",
        "open",
        "--code",
        "CASE-1",
        "--customer",
        "HTL-01",
        "--kind",
        "shortage",
        "--subject",
        "Ten short",
        "--severity",
        "major",
        "--delivery",
        "D-1",
        "--opened-at",
        "2027-02-01T12:00",
    )
    assert seeded("case", "breaches", "--as-of", "2027-02-03T12:00") == 1
    seeded.ok("case", "respond", "CASE-1", "--note", "Investigating", "--at", "2027-02-01T15:00")
    seeded.ok(
        "case",
        "resolve",
        "CASE-1",
        "--resolution",
        "Credited",
        "--root-cause",
        "Miscount",
        "--at",
        "2027-02-02T12:00",
    )
    seeded.ok("case", "events", "CASE-1")
    assert "event_kind=resolved" in capsys.readouterr().out
    seeded.ok("case", "list", "--customer", "HTL-01")
    seeded.ok("case", "summary", "--period-start", "2027-02-01", "--period-end", "2027-02-28")
