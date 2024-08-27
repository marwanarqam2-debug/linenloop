"""Franchise CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import pytest

from conftest import Cli


def seed_agreement(cli: Cli, index: int = 1) -> None:
    cli.ok(
        "franchise",
        "franchisee-add",
        "--code",
        f"FR-{index}",
        "--name",
        "Riverside",
        "--legal-name",
        "Riverside Ltd",
        "--entity-kind",
        "company",
    )
    cli.ok("franchise", "franchisee-status", f"FR-{index}", "--status", "active")
    cli.ok(
        "franchise",
        "agreement-add",
        "--code",
        f"AGR-{index}",
        "--franchisee",
        f"FR-{index}",
        "--starts-on",
        "2027-01-01",
        "--ends-on",
        "2029-12-31",
        "--royalty-bps",
        "600",
        "--marketing-bps",
        "200",
        "--minimum-royalty",
        "500.00",
        "--revenue-base",
        "net_of_tax_refunds",
        "--initial-fee",
        "1000.00",
        "--renewal-term-months",
        "36",
        "--notice-days",
        "90",
        "--cure-days",
        "30",
        "--transfer-fee-bps",
        "200",
    )
    cli.ok("franchise", "agreement-activate", f"AGR-{index}", "--signed-on", "2026-12-15")


def seed_statement(cli: Cli, index: int = 1, gross: str = "10000.00") -> None:
    cli.ok(
        "franchise",
        "statement-add",
        "--code",
        f"ST-{index}",
        "--agreement",
        f"AGR-{index}",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-01-31",
        "--gross",
        gross,
        "--tax",
        "800.00",
        "--refunds",
        "200.00",
        "--discounts",
        "100.00",
        "--source-ref",
        f"POS-{index}",
    )
    cli.ok(
        "franchise",
        "statement-issue",
        f"ST-{index}",
        "--issued-on",
        "2027-02-05",
        "--due-on",
        "2027-02-20",
    )


def test_agreement_grant_and_conflict_exit_codes(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed_agreement(cli)
    cli.ok("territory", "add", "--code", "TER-1", "--name", "North")
    cli.ok("plant", "add", "--code", "PL-1", "--name", "Riverside plant")
    cli.ok(
        "franchise",
        "grant-add",
        "--code",
        "GR-1",
        "--agreement",
        "AGR-1",
        "--territory",
        "TER-1",
        "--exclusivity",
        "exclusive",
        "--starts-on",
        "2027-01-01",
        "--ends-on",
        "2029-12-31",
    )
    cli.ok(
        "franchise",
        "plant-assign",
        "--code",
        "AS-1",
        "--agreement",
        "AGR-1",
        "--plant",
        "PL-1",
        "--starts-on",
        "2027-01-01",
        "--ends-on",
        "2029-12-31",
    )
    seed_agreement(cli, 2)
    capsys.readouterr()
    # A conflicting grant is a negative answer to the dry run: exit 1.
    assert (
        cli(
            "franchise",
            "grant-conflict-check",
            "--territory",
            "TER-1",
            "--agreement",
            "AGR-2",
            "--exclusivity",
            "shared",
            "--starts-on",
            "2027-01-01",
            "--ends-on",
            "2029-12-31",
        )
        == 1
    )
    assert "GR-1" in capsys.readouterr().out
    # Actually granting it is a conflict: exit 2.
    assert (
        cli(
            "franchise",
            "grant-add",
            "--code",
            "GR-2",
            "--agreement",
            "AGR-2",
            "--territory",
            "TER-1",
            "--exclusivity",
            "shared",
            "--starts-on",
            "2027-01-01",
            "--ends-on",
            "2029-12-31",
        )
        == 2
    )
    # Fractional cents are unusable input.
    assert (
        cli(
            "franchise",
            "statement-add",
            "--code",
            "ST-X",
            "--agreement",
            "AGR-1",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-01-31",
            "--gross",
            "100.005",
            "--tax",
            "0.00",
            "--refunds",
            "0.00",
            "--discounts",
            "0.00",
            "--source-ref",
            "POS",
        )
        == 2
    )
    # Mutations without an actor are refused.
    assert (
        cli(
            "franchise",
            "franchisee-add",
            "--code",
            "FR-9",
            "--name",
            "x",
            "--legal-name",
            "y",
            "--entity-kind",
            "company",
            actor=None,
        )
        == 2
    )


def test_statement_payment_arrears_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_agreement(cli)
    seed_statement(cli)
    capsys.readouterr()
    assert cli("franchise", "statement-show", "ST-1") == 0
    out = capsys.readouterr().out
    assert "total_due_cents=720.00" in out
    assert cli("franchise", "arrears", "--as-of", "2027-02-20") == 0
    assert cli("franchise", "arrears", "--as-of", "2027-03-01") == 1
    assert cli("franchise", "marketing-balance", "--as-of", "2027-02-28") == 0
    assert "balance_cents=180.00" in capsys.readouterr().out
    cli.ok(
        "franchise",
        "payment-add",
        "--code",
        "PAY-1",
        "--target-kind",
        "statement",
        "--target",
        "ST-1",
        "--amount",
        "720.00",
        "--paid-on",
        "2027-03-01",
        "--method",
        "bank_transfer",
        "--reference",
        "REF-1",
    )
    assert cli("franchise", "arrears", "--as-of", "2027-03-02") == 0
    assert cli("franchise", "network-summary", "--as-of", "2027-03-02") == 0


def test_pool_benchmark_audit_opening_leaves(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    for index, gross in ((1, "10000.00"), (2, "8000.00"), (3, "6000.00"), (4, "4000.00")):
        seed_agreement(cli, index)
        seed_statement(cli, index, gross)
    cli.ok(
        "franchise",
        "pool-add",
        "--code",
        "POOL-1",
        "--name",
        "Insurance",
        "--kind",
        "insurance",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-01-31",
        "--total",
        "2370.00",
        "--allocation-key",
        "revenue_base",
    )
    cli.ok("franchise", "pool-allocate", "POOL-1", "--participants", "AGR-1,AGR-2,AGR-3,AGR-4")
    capsys.readouterr()
    assert cli("franchise", "pool-show", "POOL-1") == 0
    assert "allocated_cents=2370.00" in capsys.readouterr().out
    assert (
        cli(
            "franchise",
            "benchmark-network",
            "--metric",
            "revenue_base",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-01-31",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "participants=4" in out and "AGR-1" not in out  # anonymised
    assert (
        cli(
            "franchise",
            "benchmark-for",
            "--agreement",
            "AGR-1",
            "--metric",
            "revenue_base",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-01-31",
        )
        == 0
    )
    assert "rank=1" in capsys.readouterr().out
    # Audit + overdue finding is a negative answer.
    cli.ok(
        "franchise",
        "audit-add",
        "--code",
        "AUD-1",
        "--agreement",
        "AGR-1",
        "--kind",
        "compliance",
        "--scheduled-on",
        "2027-03-01",
        "--auditor",
        "insp",
    )
    cli.ok(
        "franchise",
        "audit-status",
        "AUD-1",
        "--status",
        "completed",
        "--on",
        "2027-03-05",
        "--score-bps",
        "7500",
        "--outcome",
        "conditional",
    )
    cli.ok(
        "franchise",
        "finding-add",
        "--code",
        "F-1",
        "--audit",
        "AUD-1",
        "--severity",
        "critical",
        "--description",
        "no hot water",
        "--raised-on",
        "2027-03-05",
        "--cure-days",
        "14",
    )
    assert cli("franchise", "findings-overdue", "--as-of", "2027-03-25") == 1
    assert cli("franchise", "finding-waive", "F-1", "--reason", "skip") == 2
    cli.ok(
        "franchise", "finding-cure", "F-1", "--cured-on", "2027-03-26", "--evidence-ref", "PHOTO-1"
    )
    assert cli("franchise", "findings-overdue", "--as-of", "2027-03-27") == 0
    # Opening checklist: overdue items are a negative answer.
    cli.ok(
        "franchise",
        "opening-add",
        "--code",
        "OP-1",
        "--franchisee",
        "FR-1",
        "--site-name",
        "Riverside",
        "--target-open-on",
        "2027-06-01",
        "--agreement",
        "AGR-1",
    )
    assert cli("franchise", "opening-checklist", "OP-1", "--as-of", "2027-03-10") == 1
    assert cli("franchise", "opening-checklist", "OP-1", "--as-of", "2027-02-01") == 0
