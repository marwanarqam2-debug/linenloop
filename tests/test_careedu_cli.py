"""Care & education CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import pytest

from conftest import Cli

G = "care-education"


def seed_care_home(cli: Cli) -> None:
    cli.ok("customer", "add", "--code", "CUST-CARE", "--name", "Care", "--kind", "care_home")
    cli.ok(
        G,
        "institution-add",
        "--code",
        "CARE-1",
        "--customer",
        "CUST-CARE",
        "--kind",
        "care_home",
        "--name",
        "North Care Home",
        "--safeguarding",
        "1",
        "--retention-days",
        "90",
    )
    cli.ok(
        G,
        "segregation-rule-add",
        "--code",
        "R-STD",
        "--institution",
        "CARE-1",
        "--segregation",
        "standard",
        "--wash-program",
        "standard",
        "--max-load-grams",
        "20000",
        "--double-bag",
        "0",
    )
    cli.ok(
        G,
        "person-add",
        "--code",
        "RES-1",
        "--institution",
        "CARE-1",
        "--kind",
        "resident",
        "--room",
        "R12",
        "--billing-mode",
        "split",
        "--split-bps",
        "4000",
        "--joined-on",
        "2027-01-01",
    )
    cli.ok(
        G,
        "bag-add",
        "--code",
        "BAG-1",
        "--person",
        "RES-1",
        "--kind",
        "personal",
        "--segregation",
        "standard",
        "--capacity-grams",
        "8000",
    )


def test_collection_handover_flow_and_exit_codes(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed_care_home(cli)
    cli.ok(
        G,
        "collection-add",
        "--code",
        "COL-1",
        "--institution",
        "CARE-1",
        "--person",
        "RES-1",
        "--bag",
        "BAG-1",
        "--segregation",
        "standard",
        "--pieces",
        "4",
        "--weight-grams",
        "3000",
        "--double-bagged",
        "0",
        "--collected-on",
        "2027-01-05",
        "--due-on",
        "2027-01-10",
    )
    capsys.readouterr()
    # Overdue list is the negative answer: exit 1.
    assert cli(G, "collection-list", "--overdue-as-of", "2027-01-13") == 1
    assert "COL-1" in capsys.readouterr().out
    assert cli(G, "collection-list", "--overdue-as-of", "2027-01-10") == 0
    cli.ok(G, "collection-status", "COL-1", "--status", "in_process", "--on", "2027-01-06")
    cli.ok(G, "collection-status", "COL-1", "--status", "ready", "--on", "2027-01-08")
    cli.ok(
        G,
        "collector-add",
        "--code",
        "COLR-1",
        "--institution",
        "CARE-1",
        "--person",
        "RES-1",
        "--collector-ref",
        "FAM-9",
        "--relationship",
        "family",
        "--valid-from",
        "2027-01-01",
        "--valid-to",
        "2027-12-31",
    )
    # No witness under safeguarding: unusable, exit 2.
    assert (
        cli(
            G,
            "handover-add",
            "--code",
            "HO-1",
            "--collection",
            "COL-1",
            "--collector",
            "COLR-1",
            "--pieces",
            "4",
            "--on",
            "2027-01-09",
        )
        == 2
    )
    cli.ok(
        G,
        "handover-add",
        "--code",
        "HO-1",
        "--collection",
        "COL-1",
        "--collector",
        "COLR-1",
        "--witness",
        "STAFF-2",
        "--pieces",
        "4",
        "--on",
        "2027-01-09",
    )
    assert cli(G, "collection-show", "COL-1") == 0
    assert "status=returned" in capsys.readouterr().out


def test_charge_split_and_billing_report(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_care_home(cli)
    cli.ok(
        G,
        "charge-add",
        "--code",
        "CHG-1",
        "--person",
        "RES-1",
        "--kind",
        "laundry",
        "--amount",
        "10.01",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-01-31",
    )
    out = capsys.readouterr().out
    assert "person_cents=4.00" in out
    assert "institution_cents=6.01" in out
    # Fractional cents refuse: exit 2.
    assert (
        cli(
            G,
            "charge-add",
            "--code",
            "CHG-2",
            "--person",
            "RES-1",
            "--kind",
            "laundry",
            "--amount",
            "10.005",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-01-31",
        )
        == 2
    )
    assert (
        cli(
            G,
            "billing-split",
            "--institution",
            "CARE-1",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-01-31",
        )
        == 0
    )
    assert "reconciled=True" in capsys.readouterr().out


def test_student_plan_locker_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok("customer", "add", "--code", "CUST-SCH", "--name", "Trust", "--kind", "other")
    cli.ok(
        G,
        "institution-add",
        "--code",
        "SCH-1",
        "--customer",
        "CUST-SCH",
        "--kind",
        "school",
        "--name",
        "North School",
        "--safeguarding",
        "1",
        "--retention-days",
        "60",
    )
    cli.ok(
        G,
        "person-add",
        "--code",
        "STU-1",
        "--institution",
        "SCH-1",
        "--kind",
        "student",
        "--billing-mode",
        "self",
        "--split-bps",
        "10000",
        "--joined-on",
        "2027-01-01",
    )
    cli.ok(
        G,
        "plan-add",
        "--code",
        "PLAN-1",
        "--institution",
        "SCH-1",
        "--name",
        "Weekly",
        "--price",
        "20.00",
        "--credits",
        "10",
        "--period-days",
        "30",
        "--rollover-cap",
        "3",
        "--overage",
        "2.50",
    )
    cli.ok(
        G,
        "subscription-add",
        "--code",
        "SUB-1",
        "--person",
        "STU-1",
        "--plan",
        "PLAN-1",
        "--starts-on",
        "2027-01-01",
        "--ends-on",
        "2027-06-30",
    )
    cli.ok(G, "credit-grant", "SUB-1", "--credits", "10", "--on", "2027-01-01")
    cli.ok(G, "locker-add", "--code", "LOCK-1", "--institution", "SCH-1", "--location", "Lobby")
    cli.ok(
        G,
        "drop-add",
        "--code",
        "DROP-1",
        "--person",
        "STU-1",
        "--locker",
        "LOCK-1",
        "--subscription",
        "SUB-1",
        "--credits",
        "2",
        "--pickup-code",
        "4821",
        "--on",
        "2027-01-12",
    )
    assert cli(G, "credit-balance", "SUB-1") == 0
    assert "credit_balance=8" in capsys.readouterr().out
    cli.ok(G, "drop-status", "DROP-1", "--status", "in_laundry", "--on", "2027-01-13")
    cli.ok(G, "drop-status", "DROP-1", "--status", "ready", "--on", "2027-01-14")
    assert cli(G, "drop-pickup", "DROP-1", "--pickup-code", "0000", "--on", "2027-01-15") == 2
    cli.ok(G, "drop-pickup", "DROP-1", "--pickup-code", "4821", "--on", "2027-01-15")


def test_par_report_shortage_exit_1(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_care_home(cli)
    cli.add_item()
    cli.ok(
        G,
        "term-add",
        "--code",
        "TERM-1",
        "--institution",
        "CARE-1",
        "--kind",
        "term",
        "--name",
        "Spring",
        "--starts-on",
        "2027-01-01",
        "--ends-on",
        "2027-03-31",
        "--demand-bps",
        "10000",
        "--par-bps",
        "10000",
    )
    cli.ok(
        G,
        "par-set",
        "--institution",
        "CARE-1",
        "--item",
        "SHT-Q",
        "--base-par",
        "100",
        "--min-par",
        "20",
    )
    assert (
        cli(
            G,
            "par-report",
            "--institution",
            "CARE-1",
            "--on",
            "2027-02-01",
            "--on-hand",
            "SHT-Q=80",
        )
        == 1
    )
    assert "shortage=20" in capsys.readouterr().out
    assert (
        cli(
            G,
            "par-report",
            "--institution",
            "CARE-1",
            "--on",
            "2027-02-01",
            "--on-hand",
            "SHT-Q=100",
        )
        == 0
    )
    # No actor on a mutation: exit 2.
    assert (
        cli(
            G,
            "institution-add",
            "--code",
            "CARE-2",
            "--customer",
            "CUST-CARE",
            "--kind",
            "care_home",
            "--name",
            "X",
            "--safeguarding",
            "1",
            "--retention-days",
            "90",
            actor=None,
        )
        == 2
    )
