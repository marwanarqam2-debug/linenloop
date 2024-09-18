"""ESG CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli
from esg_seed import customers_with_deliveries, january_plant, january_report
from linenloop.db import Database


def seed(cli: Cli, water_factor: bool = True) -> None:
    db = Database(cli.path)
    db.migrate()
    january_plant(db, water_factor=water_factor)
    january_report(db)
    customers_with_deliveries(db)
    db.close()


def test_report_and_inventory_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert cli("esg", "report-show", "RPT-2027-01") == 0
    assert "total_grams_milli=28400000" in capsys.readouterr().out
    assert (
        cli(
            "esg",
            "inventory-preview",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-01-31",
            "--plant",
            "NORTH",
            "--scopes",
            "1,2,3",
        )
        == 0
    )
    assert (
        cli(
            "esg",
            "scope-categorise",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-01-31",
            "--plant",
            "NORTH",
        )
        == 0
    )
    # Missing report and bad scope set are unusable input, exit 2.
    assert cli("esg", "report-show", "NOPE") == 2
    assert (
        cli(
            "esg",
            "inventory-preview",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-01-31",
            "--plant",
            "NORTH",
            "--scopes",
            "1,4",
        )
        == 2
    )
    # No actor on a mutation is exit 2, never an anonymous write.
    assert (
        cli(
            "esg",
            "definition-add",
            "--code",
            "ESG-2",
            "--name",
            "n",
            "--framework",
            "f",
            "--boundary",
            "operational_control",
            "--plant",
            "ALL",
            "--scopes",
            "1",
            "--methodology",
            "m",
            actor=None,
        )
        == 2
    )


def test_incomplete_report_is_exit_1(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli, water_factor=False)
    capsys.readouterr()
    assert cli("esg", "report-show", "RPT-2027-01") == 1
    out = capsys.readouterr().out
    assert "unfactored_kinds=water" in out
    assert (
        cli(
            "esg",
            "overview",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-01-31",
            "--plant",
            "NORTH",
            "--scopes",
            "1,2,3",
        )
        == 1
    )
    assert cli("esg", "pack-create", "--code", "PACK-1", "--report", "RPT-2027-01") == 1
    assert cli("esg", "pack-completeness", "PACK-1") == 1
    # Sealing over the gap without a waiver is refused, exit 2.
    assert cli("esg", "pack-seal", "PACK-1", "--on", "2027-02-10") == 2
    assert (
        cli(
            "esg",
            "pack-seal",
            "PACK-1",
            "--on",
            "2027-02-10",
            "--waiver",
            "water factor pending",
        )
        == 0
    )
    assert cli("esg", "pack-verify", "PACK-1") == 0


def test_statements_targets_disclosure_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "esg",
            "statement-run",
            "--code",
            "STMT-1",
            "--report",
            "RPT-2027-01",
            "--basis",
            "delivered_weight",
        )
        == 0
    )
    assert cli("esg", "statement-reconcile", "STMT-1") == 0
    assert cli("esg", "statement-show", "STMT-1-HTL-01") == 0
    assert "allocated_grams_milli=21300000" in capsys.readouterr().out
    # A second run on the same report would double-count: exit 2.
    assert (
        cli(
            "esg",
            "statement-run",
            "--code",
            "STMT-2",
            "--report",
            "RPT-2027-01",
            "--basis",
            "collected_weight",
        )
        == 2
    )
    assert (
        cli(
            "esg",
            "target-add",
            "--code",
            "SBT-1",
            "--name",
            "Halve",
            "--scopes",
            "1,2",
            "--base-year",
            "2027",
            "--base-grams-milli",
            "1000000000",
            "--base-source",
            "assured inventory",
            "--target-year",
            "2037",
            "--reduction-bps",
            "5000",
            "--pathway",
            "linear",
            "--plant",
            "ALL",
        )
        == 0
    )
    assert cli("esg", "target-required", "SBT-1") == 0
    assert "compound_rate_bps=670" in capsys.readouterr().out
    assert (
        cli(
            "esg",
            "target-progress-record",
            "SBT-1",
            "--year",
            "2028",
            "--actual-grams-milli",
            "990000000",
            "--source",
            "metered",
            "--plant",
            "ALL",
        )
        == 1  # off the linear path (950,000,000): negative answer
    )
    assert cli("esg", "target-progress", "SBT-1") == 1
    assert (
        cli(
            "esg",
            "disclosure-item-add",
            "--code",
            "DISC-1",
            "--definition",
            "ESG-2027",
            "--framework-ref",
            "GRI 305-1",
            "--requirement",
            "Scope 1 emissions",
        )
        == 0
    )
    assert cli("esg", "disclosure-checklist", "--report", "RPT-2027-01") == 1
    assert (
        cli(
            "esg",
            "disclosure-assess",
            "--report",
            "RPT-2027-01",
            "--item",
            "DISC-1",
            "--status",
            "complete",
            "--evidence-note",
            "In report",
            "--on",
            "2027-02-10",
        )
        == 0
    )
    # Self sign-off refused; a reviewer can sign.
    assert (
        cli(
            "esg",
            "disclosure-signoff",
            "--report",
            "RPT-2027-01",
            "--item",
            "DISC-1",
            "--on",
            "2027-02-11",
        )
        == 2
    )
    assert (
        cli(
            "esg",
            "disclosure-signoff",
            "--report",
            "RPT-2027-01",
            "--item",
            "DISC-1",
            "--on",
            "2027-02-11",
            actor="rue",
        )
        == 0
    )
    assert cli("esg", "disclosure-checklist", "--report", "RPT-2027-01") == 0


def test_findings_overdue_and_json_output(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "esg",
            "finding-add",
            "--code",
            "F-1",
            "--report",
            "RPT-2027-01",
            "--severity",
            "major",
            "--category",
            "evidence",
            "--title",
            "Pack unsigned",
            "--detail",
            "Seal the evidence pack",
            "--raised-on",
            "2027-02-05",
            "--due-on",
            "2027-02-20",
            actor="assurer",
        )
        == 0
    )
    assert cli("esg", "findings-overdue", "--as-of", "2027-03-01") == 1
    assert cli("esg", "findings-overdue", "--as-of", "2027-02-20") == 0
    capsys.readouterr()
    assert cli("--json", "esg", "report-show", "RPT-2027-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["total_grams_milli"] == 28_400_000
    assert payload["unfactored"] == []


def test_definition_scope_and_report_leaves(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert cli("esg", "definition-list") == 0
    assert cli("esg", "definition-show", "ESG-2027") == 0
    assert (
        cli(
            "esg",
            "scope-map-add",
            "--kind",
            "steam",
            "--scope",
            "2",
            "--category",
            "purchased_steam",
            "--effective-from",
            "2027-01-01",
            "--rationale",
            "district steam",
        )
        == 0
    )
    assert cli("esg", "scope-map-list", "--kind", "steam") == 0
    assert "purchased_steam" in capsys.readouterr().out
    assert cli("esg", "report-list", "--definition", "ESG-2027") == 0
    assert cli("esg", "report-lines", "RPT-2027-01") == 0
    assert "operator gas factor 2027" in capsys.readouterr().out
    assert (
        cli(
            "esg",
            "report-restate",
            "RPT-2027-01",
            "--new-code",
            "RPT-V2",
            "--reason",
            "presentation only",
        )
        == 0
    )
    assert cli("esg", "report-compare", "RPT-2027-01", "--other", "RPT-V2") == 0
    assert "total_grams_milli=0" in capsys.readouterr().out
    # Finalising the restated draft without evidence/disclosure: exit 2.
    assert cli("esg", "report-finalise", "RPT-V2", "--on", "2027-02-15") == 2
    assert cli("esg", "definition-retire", "ESG-2027") == 0
    assert (
        cli(
            "esg",
            "report-generate",
            "--code",
            "RPT-3",
            "--definition",
            "ESG-2027",
            "--period-start",
            "2027-02-01",
            "--period-end",
            "2027-02-28",
        )
        == 2
    )


def test_pack_target_finding_disclosure_leaves(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed(cli)
    capsys.readouterr()
    assert cli("esg", "pack-create", "--code", "PACK-1", "--report", "RPT-2027-01") == 0
    assert cli("esg", "pack-list", "--report", "RPT-2027-01") == 0
    assert cli("esg", "pack-show", "PACK-1") == 0
    assert cli("esg", "pack-items", "PACK-1") == 0
    assert "batch_metering" in capsys.readouterr().out
    assert (
        cli(
            "esg",
            "target-add",
            "--code",
            "SBT-1",
            "--name",
            "Halve",
            "--scopes",
            "1,2",
            "--base-year",
            "2027",
            "--base-grams-milli",
            "1000000000",
            "--base-source",
            "assured",
            "--target-year",
            "2037",
            "--reduction-bps",
            "5000",
            "--pathway",
            "compound",
            "--plant",
            "ALL",
        )
        == 0
    )
    assert cli("esg", "target-list") == 0
    assert cli("esg", "target-show", "SBT-1") == 0
    assert cli("esg", "target-path", "SBT-1") == 0
    assert cli("esg", "target-retire", "SBT-1") == 0
    assert (
        cli(
            "esg",
            "finding-add",
            "--code",
            "F-1",
            "--report",
            "RPT-2027-01",
            "--severity",
            "minor",
            "--category",
            "disclosure",
            "--title",
            "Cite factor",
            "--detail",
            "Name the gas factor source",
            "--raised-on",
            "2027-02-05",
            "--due-on",
            "2027-02-20",
            actor="assurer",
        )
        == 0
    )
    assert cli("esg", "finding-list", "--report", "RPT-2027-01") == 0
    assert cli("esg", "finding-show", "F-1") == 0
    assert (
        cli(
            "esg",
            "finding-respond",
            "F-1",
            "--response",
            "Cited",
            "--action-plan",
            "Update methodology note",
            "--due-on",
            "2027-02-18",
        )
        == 0
    )
    assert (
        cli(
            "esg",
            "finding-close",
            "F-1",
            "--outcome",
            "closed",
            "--on",
            "2027-02-19",
            "--note",
            "Accepted",
            actor="rue",
        )
        == 0
    )
    assert (
        cli(
            "esg",
            "disclosure-item-add",
            "--code",
            "DISC-1",
            "--definition",
            "ESG-2027",
            "--framework-ref",
            "GRI 305-1",
            "--requirement",
            "Scope 1",
            "--guidance",
            "Cite factor sources",
        )
        == 0
    )
    assert cli("esg", "disclosure-item-list", "--definition", "ESG-2027") == 0
    assert (
        cli(
            "esg",
            "disclosure-assess",
            "--report",
            "RPT-2027-01",
            "--item",
            "DISC-1",
            "--status",
            "complete",
            "--evidence-note",
            "In report",
            "--on",
            "2027-02-10",
        )
        == 0
    )
    assert (
        cli(
            "esg",
            "disclosure-reject",
            "--report",
            "RPT-2027-01",
            "--item",
            "DISC-1",
            "--reason",
            "Cite the factor",
            actor="rue",
        )
        == 0
    )
    assert cli("esg", "disclosure-item-retire", "DISC-1") == 0
    assert (
        cli(
            "esg",
            "trend",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-01-31",
            "--plant",
            "NORTH",
            "--scopes",
            "1,2,3",
        )
        == 0
    )
    assert (
        cli(
            "esg",
            "statement-run",
            "--code",
            "STMT-1",
            "--report",
            "RPT-2027-01",
            "--basis",
            "delivered_weight",
        )
        == 0
    )
    assert cli("esg", "statement-run-show", "STMT-1") == 0
    assert cli("esg", "statement-list", "--customer", "HTL-02") == 0
    assert "7100000" in capsys.readouterr().out
