"""CLI surface for tenders/commercial depth, plus health and export."""

from __future__ import annotations

import json
from typing import Any

import pytest

from conftest import ACTOR, Cli
from linenloop.db import Database
from linenloop.export_spec_tenders import TABLES
from linenloop.health_tenders import tenders_health_checks


def run_cli(
    cli: Cli, capsys: pytest.CaptureFixture[str], *argv: str, actor: str | None = ACTOR
) -> tuple[int, Any]:
    """Run the real CLI with --json; return (exit status, parsed payload)."""
    status = cli("--json", *argv, actor=actor)
    captured = capsys.readouterr()
    text = captured.out if status == 0 or captured.out.strip() else captured.err
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    return status, json.loads(text[min(starts) :]) if starts else None


def _seed_tender(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    status, payload = run_cli(
        cli,
        capsys,
        "tender",
        "add",
        "--code",
        "T-1",
        "--title",
        "Hotel group",
        "--deadline",
        "2027-03-01",
        "--prospect",
        "Grand",
        "--annual-value",
        "120000.00",
        "--pieces",
        "60000",
    )
    assert status == 0 and payload["estimated_annual_value_cents"] == 12000000


def test_tender_cli_flow_and_negative_exits(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    _seed_tender(cli, capsys)
    status, payload = run_cli(cli, capsys, "tender", "assessment", "T-1")
    assert status == 1 and payload["recommendation"] == "undecided"
    for criterion, weight, score in (
        ("strategic_fit", "4000", "80"),
        ("margin_potential", "3000", "70"),
        ("capacity", "3000", "60"),
    ):
        status, _ = run_cli(
            cli,
            capsys,
            "tender",
            "score",
            "T-1",
            "--criterion",
            criterion,
            "--weight-bps",
            weight,
            "--score",
            score,
        )
        assert status == 0
    status, payload = run_cli(cli, capsys, "tender", "assessment", "T-1")
    assert status == 0 and payload["bid_score_bps"] == 7100
    status, payload = run_cli(cli, capsys, "tender", "decide", "T-1", "--decision", "bid")
    assert status == 0 and payload["status"] == "preparing"
    status, payload = run_cli(cli, capsys, "tender", "checklist", "T-1")
    assert status == 0 and payload["ready_to_submit"] is True  # no documents required yet
    status, payload = run_cli(cli, capsys, "tender", "pipeline", "--as-of", "2027-03-02")
    assert status == 1 and payload[0]["overdue_deadline"] is True


def test_tender_cli_buildup_exact(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    _seed_tender(cli, capsys)
    run_cli(
        cli,
        capsys,
        "tender",
        "buildup-add",
        "--code",
        "B-1",
        "--tender",
        "T-1",
        "--contingency-bps",
        "500",
        "--target-margin-bps",
        "2000",
        "--discount-bps",
        "1000",
    )
    for driver, quantity, unit in (
        ("labour", "1000", "50.00"),
        ("chemicals", "2000", "3.00"),
        ("transport", "500", "20.00"),
    ):
        status, _ = run_cli(
            cli,
            capsys,
            "tender",
            "buildup-line",
            "B-1",
            "--driver",
            driver,
            "--quantity",
            quantity,
            "--unit-cost",
            unit,
        )
        assert status == 0
    status, payload = run_cli(cli, capsys, "tender", "buildup-summary", "B-1")
    assert status == 0
    assert payload["annual_price_cents"] == 7796250 and payload["margin_bps"] == 1111
    status, payload = run_cli(
        cli, capsys, "tender", "buildup-sensitivity", "B-1", "--discounts", "none=0,half=500"
    )
    assert [row["margin_bps"] for row in payload] == [2000, 1578]


def test_margin_cli_exception_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    run_cli(
        cli,
        capsys,
        "margin",
        "band-add",
        "--code",
        "LOW",
        "--name",
        "Thin",
        "--min-margin-bps",
        "-10000",
        "--max-margin-bps",
        "1499",
        "--approver-role",
        "director",
        "--requires-second",
    )
    run_cli(
        cli,
        capsys,
        "margin",
        "authority-set",
        "--role",
        "rep",
        "--max-discount-bps",
        "500",
        "--min-margin-bps",
        "1500",
    )
    status, payload = run_cli(
        cli, capsys, "margin", "evaluate", "--revenue", "20000.00", "--cost", "19000.00"
    )
    assert status == 1 and payload["exception_required"] is True
    assert payload["margin_bps"] == 500
    status, payload = run_cli(
        cli,
        capsys,
        "margin",
        "quote-request",
        "--code",
        "Q-1",
        "--subject-kind",
        "tender",
        "--subject",
        "T-1",
        "--revenue",
        "20000.00",
        "--cost",
        "19000.00",
    )
    assert status == 1 and payload["status"] == "pending"
    status, payload = run_cli(cli, capsys, "margin", "queue")
    assert status == 1 and payload[0]["code"] == "Q-1"
    status, payload = run_cli(
        cli, capsys, "margin", "quote-approve", "Q-1", "--role", "director", actor="pat"
    )
    assert status == 0 and payload["status"] == "awaiting_second"
    status, payload = run_cli(
        cli, capsys, "margin", "quote-approve", "Q-1", "--role", "finance", actor="jo"
    )
    assert status == 0 and payload["status"] == "approved"


def test_abc_cli_reconcile_exits(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.add_customer()
    run_cli(
        cli,
        capsys,
        "abc",
        "pool-add",
        "--code",
        "WASH",
        "--name",
        "Wash overhead",
        "--driver",
        "wash_cycles",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
        "--total",
        "3000.01",
    )
    status, payload = run_cli(cli, capsys, "abc", "reconcile", "WASH")
    assert status == 1 and payload["difference_cents"] == 300001
    run_cli(
        cli,
        capsys,
        "abc",
        "driver-set",
        "WASH",
        "--subject-kind",
        "customer",
        "--subject",
        "HTL-01",
        "--quantity",
        "3",
    )
    status, payload = run_cli(cli, capsys, "abc", "allocate", "WASH")
    assert status == 0 and payload["difference_cents"] == 0
    status, payload = run_cli(
        cli,
        capsys,
        "abc",
        "reconciliation",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
    )
    assert status == 0 and payload["all_reconciled"] is True


def test_variation_cli_due_exit(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.add_customer()
    cli.add_item()
    cli.add_contract()
    run_cli(cli, capsys, "contract", "line", "C-1", "--item", "SHT-Q", "--par", "100")
    status, payload = run_cli(
        cli,
        capsys,
        "variation",
        "add",
        "--code",
        "V-1",
        "--contract",
        "C-1",
        "--title",
        "More par",
        "--effective-from",
        "2027-04-01",
        "--monthly-delta",
        "190.00",
    )
    assert status == 0 and payload["monthly_delta_cents"] == 19000
    run_cli(
        cli,
        capsys,
        "variation",
        "line",
        "V-1",
        "--item",
        "SHT-Q",
        "--new-par",
        "120",
        "--new-rental",
        "1.70",
    )
    status, payload = run_cli(cli, capsys, "variation", "preview", "V-1")
    assert payload["par_delta"] == 20 and payload["cycle_value_delta_cents"] == 1900
    run_cli(cli, capsys, "variation", "submit", "V-1")
    run_cli(cli, capsys, "variation", "approve", "V-1", actor="pat")
    status, payload = run_cli(cli, capsys, "variation", "due", "--as-of", "2027-04-01")
    assert status == 1 and payload[0]["code"] == "V-1"
    status, payload = run_cli(
        cli, capsys, "variation", "apply", "V-1", "--as-of", "2027-04-01", actor="pat"
    )
    assert status == 0 and payload["status"] == "applied"


def test_cli_errors_exit_two_with_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    status, payload = run_cli(cli, capsys, "tender", "show", "NOPE-1")
    assert status == 2 and payload["error"] == "not_found"
    status, payload = run_cli(
        cli,
        capsys,
        "tender",
        "add",
        "--code",
        "T-1",
        "--title",
        "X",
        "--deadline",
        "2027-03-01",
        "--prospect",
        "Grand",
        actor=None,
    )
    assert status == 2 and payload["error"] == "validation"
    status, payload = run_cli(
        cli, capsys, "margin", "evaluate", "--revenue", "0.00", "--cost", "1.00"
    )
    assert status == 2 and payload["error"] == "validation"


def test_health_clean_then_dirty(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = tenders_health_checks(db, tables)
    assert checks and all(check["status"] == "ok" for check in checks)
    # Dirty state the domain refuses to create, seeded raw on purpose:
    # an allocated pool that does not reconcile and a self-approved quote.
    db.execute(
        "INSERT INTO abc_cost_pools (code, name, driver_kind, period_start,"
        " period_end, total_cents, status, created_at) VALUES"
        " ('BAD', 'Bad', 'manual', '2027-02-01', '2027-02-28', 1000,"
        " 'allocated', '2027-02-01')"
    )
    db.execute(
        "INSERT INTO quote_approvals (code, subject_kind, subject_code,"
        " revenue_cents, cost_cents, margin_bps, exception_required, status,"
        " requested_by, first_approver, created_at) VALUES"
        " ('Q-BAD', 'tender', 'T-1', 1000, 900, 1000, 1, 'approved',"
        " 'sam', 'sam', '2027-02-01')"
    )
    checks = {check["name"]: check for check in tenders_health_checks(db, tables)}
    assert checks["abc_pools_unreconciled"]["status"] == "fail"
    assert checks["quotes_exception_single_approval"]["status"] == "fail"
    assert checks["quotes_self_approved"]["status"] == "fail"
    assert checks["tenders_closed_without_outcome"]["status"] == "ok"


def test_export_tables_exact(db: Database) -> None:
    assert set(TABLES) == {
        "tender_opportunities",
        "tender_scores",
        "tender_documents",
        "tender_competitors",
        "tender_competitor_intel",
        "tender_outcomes",
        "tender_price_buildups",
        "tender_cost_lines",
        "margin_bands",
        "discount_authorities",
        "quote_approvals",
        "contract_variations",
        "contract_variation_lines",
        "price_experiments",
        "price_experiment_observations",
        "abc_cost_pools",
        "abc_driver_quantities",
        "abc_allocations",
    }
    for table, columns in TABLES.items():
        actual = tuple(str(row["name"]) for row in db.query(f"PRAGMA table_info({table})"))
        assert columns == actual, table


def test_price_experiment_cli_guardrails_and_results(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.add_customer()
    cli.add_item()
    for code, rental in (("CTRL", "2.00"), ("TREAT", "1.90"), ("CHEAP", "1.10")):
        run_cli(cli, capsys, "rate-card", "create", "--code", code, "--name", code)
        run_cli(
            cli,
            capsys,
            "rate-card",
            "line",
            code,
            "--item",
            "SHT-Q",
            "--min-quantity",
            "1",
            "--rental",
            rental,
        )
        run_cli(cli, capsys, "rate-card", "activate", code)
    status, payload = run_cli(
        cli,
        capsys,
        "price-experiment",
        "guardrails",
        "--control-card",
        "CTRL",
        "--treatment-card",
        "CHEAP",
        "--unit-cost",
        "1.00",
    )
    assert status == 1 and payload["passes"] is False
    status, payload = run_cli(
        cli,
        capsys,
        "price-experiment",
        "add",
        "--code",
        "PX1",
        "--control-card",
        "CTRL",
        "--treatment-card",
        "TREAT",
        "--unit-cost",
        "1.00",
        "--min-observations",
        "2",
    )
    assert status == 0 and payload["experiment_code"] == "PX-PX1"
    status, payload = run_cli(cli, capsys, "price-experiment", "results", "PX1")
    assert status == 1 and payload["verdict"] == "insufficient_data"
    run_cli(cli, capsys, "price-experiment", "start", "PX1")
    cli.add_contract()
    run_cli(cli, capsys, "contract", "line", "C-1", "--item", "SHT-Q", "--par", "100")
    run_cli(cli, capsys, "contract", "activate", "C-1")
    status, payload = run_cli(cli, capsys, "price-experiment", "assign", "PX1", "--contract", "C-1")
    assert status == 0 and payload["variant"] in ("control", "treatment")
    status, payload = run_cli(
        cli,
        capsys,
        "price-experiment",
        "observe",
        "PX1",
        "--contract",
        "C-1",
        "--revenue",
        "100.00",
        "--cost",
        "90.00",
        "--pieces",
        "50",
    )
    assert status == 1 and payload["breach"] is True and payload["auto_stopped"] is True


def test_tender_outcome_cli_and_win_loss(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    _seed_tender(cli, capsys)
    for criterion, weight in (
        ("strategic_fit", "4000"),
        ("margin_potential", "3000"),
        ("capacity", "3000"),
    ):
        run_cli(
            cli,
            capsys,
            "tender",
            "score",
            "T-1",
            "--criterion",
            criterion,
            "--weight-bps",
            weight,
            "--score",
            "80",
        )
    run_cli(cli, capsys, "tender", "decide", "T-1", "--decision", "bid")
    run_cli(cli, capsys, "tender", "status", "T-1", "--status", "submitted", "--on", "2027-02-21")
    run_cli(cli, capsys, "tender", "competitor-add", "--code", "RIVAL", "--name", "Rival")
    status, payload = run_cli(
        cli,
        capsys,
        "tender",
        "intel",
        "T-1",
        "--competitor",
        "RIVAL",
        "--price",
        "81000.00",
        "--confidence-bps",
        "9000",
        "--on",
        "2027-02-22",
    )
    assert status == 0 and payload["estimated_price_cents"] == 8100000
    status, payload = run_cli(cli, capsys, "tender", "position", "T-1", "--our-price", "90000.00")
    assert payload[0]["gap_cents"] == 900000
    status, payload = run_cli(
        cli,
        capsys,
        "tender",
        "outcome",
        "T-1",
        "--outcome",
        "lost",
        "--our-price",
        "90000.00",
        "--winning-price",
        "81000.00",
        "--winner",
        "RIVAL",
        "--reasons",
        "price",
        "--on",
        "2027-03-12",
    )
    assert status == 0 and payload["outcome"] == "lost"
    status, payload = run_cli(
        cli,
        capsys,
        "tender",
        "win-loss",
        "--period-start",
        "2027-03-01",
        "--period-end",
        "2027-03-31",
    )
    assert status == 0 and payload["win_rate_bps"] == 0 and payload["lost"] == 1


def test_new_leaves_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    _seed_tender(cli, capsys)
    status, payload = run_cli(cli, capsys, "tender", "doc-standard", "T-1", "--due", "2027-02-15")
    assert status == 0 and len(payload) == 6
    status, payload = run_cli(
        cli, capsys, "tender", "expiring", "--within-days", "14", "--as-of", "2027-02-20"
    )
    assert status == 1 and payload[0]["code"] == "T-1"
    status, payload = run_cli(cli, capsys, "margin", "band-gaps")
    assert status == 1 and payload == [{"gap_from_bps": -10000, "gap_to_bps": 10000}]
    status, payload = run_cli(cli, capsys, "margin", "stale", "--older-than-days", "14")
    assert status == 0 and payload == []
    cli.add_customer()
    run_cli(
        cli,
        capsys,
        "abc",
        "pool-add",
        "--code",
        "P1",
        "--name",
        "Pool one",
        "--driver",
        "manual",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
        "--total",
        "90.00",
    )
    run_cli(
        cli,
        capsys,
        "abc",
        "driver-set",
        "P1",
        "--subject-kind",
        "customer",
        "--subject",
        "HTL-01",
        "--quantity",
        "2",
    )
    run_cli(
        cli,
        capsys,
        "abc",
        "pool-add",
        "--code",
        "P2",
        "--name",
        "Pool two",
        "--driver",
        "manual",
        "--period-start",
        "2027-03-01",
        "--period-end",
        "2027-03-31",
        "--total",
        "99.00",
    )
    status, payload = run_cli(cli, capsys, "abc", "drivers-copy", "P2", "--from-pool", "P1")
    assert status == 0 and payload["subjects_copied"] == 1
    status, payload = run_cli(
        cli, capsys, "abc", "summary", "--period-start", "2027-02-01", "--period-end", "2027-02-28"
    )
    assert status == 0 and payload["total_pool_cents"] == 9000
    status, payload = run_cli(cli, capsys, "variation", "summary")
    assert status == 0 and payload["open_monthly_delta_cents"] == 0
