"""Design feedback loop, reports, health, export and the CLI group."""

from __future__ import annotations

import json

import pytest

from conftest import ACTOR, Cli, make_item
from linenloop import textile_design as design
from linenloop import textile_lab as lab
from linenloop import textile_reports as reports
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health import health_report
from linenloop.portability import export_snapshot, import_snapshot
from textile_seed import (
    seed_batch,
    seed_cloth,
    seed_defects,
    seed_hot_programme,
    seed_inspection,
    seed_programme,
    seed_repair,
)


def seed_field(db: Database) -> int:
    """Inspections with tear/seam/stain defects; returns sampled pieces."""
    seed_cloth(db)
    seed_defects(db)
    row = seed_inspection(db, defects={"TEAR-EDGE": 6, "SEAM-OPEN": 2, "STAIN-GREY": 4})
    return int(row["sample_size"])


def test_failure_modes_pareto(db: Database) -> None:
    sampled = seed_field(db)
    rows = design.failure_modes(db, "SHT-Q")
    assert [r["failure_mode"] for r in rows] == ["tear", "seam", "stain"]
    tear, seam, stain = rows
    assert tear["quantity"] == 6
    assert tear["weighted_score"] == 12  # major x6
    assert seam["weighted_score"] == 6  # critical x2
    assert tear["share_bps"] == 5000
    assert seam["share_bps"] == 1667
    assert seam["cumulative_bps"] == 6667
    assert stain["cumulative_bps"] == 10000
    assert tear["sampled"] == sampled
    assert tear["rate_bps"] == (6 * 10000 + sampled // 2) // sampled


def test_failure_modes_period_filter(db: Database) -> None:
    seed_field(db)
    assert design.failure_modes(db, "SHT-Q", "2027-03-01", "2027-03-31") == []
    assert len(design.failure_modes(db, "SHT-Q", "2027-02-01", "2027-02-28")) == 3
    with pytest.raises(ValidationError, match="must not be before"):
        design.failure_modes(db, "SHT-Q", "2027-03-01", "2027-02-01")


def test_field_signals(db: Database) -> None:
    seed_field(db)
    seed_repair(db)
    lab.record_lab_test(db, ACTOR, "LAB-1", "SPEC-1", "tensile", "2027-02-05", tensile_newtons=100)
    signals = design.field_signals(db, "SHT-Q")
    assert signals["repaired"] == 8
    assert signals["condemned_bps"] == 2000
    assert signals["lab_tests"] == 1
    assert signals["lab_failure_bps"] == 10000
    assert signals["top_failure_modes"][0]["failure_mode"] == "tear"


def add_proposal(db: Database, code: str = "PROP-1", **kwargs: object) -> dict[str, object]:
    values: dict[str, object] = {
        "title": "Reinforce sheet hems",
        "failure_mode": "tear",
        "baseline_rate_bps": 400,
        "target_rate_bps": 150,
    }
    values.update(kwargs)
    return design.add_proposal(db, ACTOR, code, "SHT-Q", **values)  # type: ignore[arg-type]


def test_proposal_lifecycle_and_measurement(db: Database) -> None:
    seed_cloth(db)
    row = add_proposal(db, spec_code="SPEC-1", owner="sam")
    assert row["status"] == "proposed"
    assert row["target_met"] is False
    assert row["improvement_bps"] is None
    with pytest.raises(StateError, match="cannot move"):
        design.set_proposal_status(db, ACTOR, "PROP-1", "implemented")
    design.set_proposal_status(db, ACTOR, "PROP-1", "under_review")
    design.set_proposal_status(db, ACTOR, "PROP-1", "approved")
    done = design.set_proposal_status(db, ACTOR, "PROP-1", "implemented", on="2027-04-01")
    assert done["implemented_on"] == "2027-04-01"
    measured = design.set_proposal_status(
        db, ACTOR, "PROP-1", "measured", on="2027-07-01", measured_rate_bps=120
    )
    assert measured["outcome"] == "improved"
    assert measured["target_met"] is True
    assert measured["improvement_bps"] == 7000  # 400 -> 120 is 70% better
    with pytest.raises(StateError, match="cannot move"):
        design.set_proposal_status(db, ACTOR, "PROP-1", "withdrawn")


@pytest.mark.parametrize("measured,outcome", [(400, "no_change"), (520, "worse")])
def test_proposal_outcomes(db: Database, measured: int, outcome: str) -> None:
    seed_cloth(db)
    add_proposal(db)
    for status in ("under_review", "approved", "implemented"):
        design.set_proposal_status(db, ACTOR, "PROP-1", status, on="2027-04-01")
    row = design.set_proposal_status(
        db, ACTOR, "PROP-1", "measured", on="2027-07-01", measured_rate_bps=measured
    )
    assert row["outcome"] == outcome
    assert row["target_met"] is False


def test_proposal_measured_from_field(db: Database) -> None:
    sampled = seed_field(db)
    add_proposal(db, baseline_rate_bps=900, target_rate_bps=100)
    for status in ("under_review", "approved"):
        design.set_proposal_status(db, ACTOR, "PROP-1", status)
    design.set_proposal_status(db, ACTOR, "PROP-1", "implemented", on="2027-02-01")
    row = design.set_proposal_status(db, ACTOR, "PROP-1", "measured", on="2027-02-28")
    expected = (6 * 10000 + sampled // 2) // sampled  # 6 tears in the sample
    assert row["measured_rate_bps"] == expected


def test_proposal_validation(db: Database) -> None:
    seed_cloth(db)
    with pytest.raises(ValidationError, match="below the baseline"):
        add_proposal(db, target_rate_bps=400)
    with pytest.raises(ValidationError, match="failure mode must be one of"):
        add_proposal(db, failure_mode="explosion")
    make_item(db, code="TWL-B", name="Towel", category="towel")
    from textile_seed import seed_spec

    seed_spec(db, code="SPEC-T", item="TWL-B", weave="terry", gsm=500)
    with pytest.raises(ConflictError, match="not a spec for item"):
        add_proposal(db, spec_code="SPEC-T")
    add_proposal(db)
    with pytest.raises(ValidationError, match="only belongs to the measured step"):
        design.set_proposal_status(db, ACTOR, "PROP-1", "under_review", measured_rate_bps=10)


def test_proposal_evidence(db: Database) -> None:
    seed_field(db)
    seed_batch(db)
    lab.record_lab_test(
        db, ACTOR, "LAB-1", "SPEC-1", "tensile", "2027-02-05", tensile_newtons=100, batch_code="B-1"
    )
    add_proposal(db)
    row = design.add_evidence(
        db, ACTOR, "PROP-1", "inspection", "INSP-1", quantity=6, observed_on="2027-02-01"
    )
    row = design.add_evidence(db, ACTOR, "PROP-1", "lab_test", "LAB-1", observed_on="2027-02-05")
    assert [(e["source_kind"], e["source_code"]) for e in row["evidence"]] == [
        ("inspection", "INSP-1"),
        ("lab_test", "LAB-1"),
    ]
    with pytest.raises(ConflictError, match="already evidence"):
        design.add_evidence(db, ACTOR, "PROP-1", "inspection", "INSP-1")
    with pytest.raises(ValidationError, match="source kind must be one of"):
        design.add_evidence(db, ACTOR, "PROP-1", "rumour", "INSP-1")


def test_digest_and_card_and_risks(db: Database) -> None:
    seed_field(db)
    make_item(db, code="TWL-B", name="Towel", category="towel")
    seed_programme(db)
    seed_hot_programme(db)
    lab.record_lab_test(db, ACTOR, "LAB-1", "SPEC-1", "tensile", "2027-02-05", tensile_newtons=300)
    add_proposal(db)
    digest = reports.textile_digest(db, "2027-03-01")
    assert digest["active_items"] == 2
    assert digest["covered_items"] == 1
    assert digest["coverage_bps"] == 5000
    assert digest["approved_specs"] == 1
    assert digest["active_programmes"] == 2
    assert digest["lab_pass_rate_bps"] == 10000
    assert digest["proposals_by_status"] == {"proposed": 1}
    assert digest["top_failure_modes"][0]["failure_mode"] == "tear"
    risks = reports.programme_risks(db)
    assert [(r["spec_code"], r["programme_code"]) for r in risks] == [("SPEC-1", "PROG-HOT")]
    card = reports.item_textile_card(db, "SHT-Q", "2027-03-01")
    assert card["spec"]["code"] == "SPEC-1"
    assert card["fleet"]["pieces"] == 0
    assert [p["code"] for p in card["open_proposals"]] == ["PROP-1"]
    gaps = reports.coverage_gaps(db, "2027-03-01")
    assert [g["item_code"] for g in gaps] == ["TWL-B"]
    assert gaps[0]["stock_pieces"] == 0


def test_stale_specs_and_design_outcomes(db: Database) -> None:
    seed_cloth(db)
    assert reports.stale_specs(db, "2027-06-01", 365) == []
    stale = reports.stale_specs(db, "2028-02-01", 365)
    assert stale[0]["spec_code"] == "SPEC-1"
    assert stale[0]["age_days"] == 396
    add_proposal(db)
    for status in ("under_review", "approved", "implemented"):
        design.set_proposal_status(db, ACTOR, "PROP-1", status, on="2027-04-01")
    design.set_proposal_status(
        db, ACTOR, "PROP-1", "measured", on="2027-07-01", measured_rate_bps=120
    )
    outcomes = reports.design_outcomes(db)
    assert outcomes[0]["improvement_bps"] == 7000
    assert outcomes[0]["target_met"] is True


def textile_checks(db: Database) -> dict[str, str]:
    return {
        c["name"]: c["status"]
        for c in health_report(db)["checks"]
        if c["name"].startswith("textile")
    }


def test_health_clean(db: Database) -> None:
    seed_field(db)
    seed_programme(db)
    checks = textile_checks(db)
    assert len(checks) == 18
    assert set(checks.values()) == {"ok"}


def test_health_dirty(db: Database) -> None:
    seed_cloth(db)
    # States the domain refuses: blend no longer sums, a second approved
    # spec, and a check whose count disagrees with its violation rows.
    seed_programme(db)
    with db.write():  # raw states the domain refuses to create
        db.execute("UPDATE textile_spec_fibres SET percent_bps = 5000 WHERE fibre = 'cotton'")
        db.execute("UPDATE textile_specs SET approved_by = '' WHERE code = 'SPEC-1'")
        db.execute(
            "INSERT INTO textile_compatibility_checks (code, spec_id, programme_id,"
            " verdict, violation_count, worst_severity, checked_on, actor, created_at)"
            " SELECT 'CHK-BAD', s.id, p.id, 'pass', 3, 'none', '2027-02-01', 'sam', 'x'"
            " FROM textile_specs s, textile_programmes p"
        )
    checks = textile_checks(db)
    assert checks["textile_blends_sum_to_whole"] == "fail"
    assert checks["textile_specs_approved_without_approver"] == "fail"
    assert checks["textile_checks_violation_count"] == "fail"
    assert checks["textile_checks_verdict_coherence"] == "fail"


def test_export_spec_matches_schema_and_round_trips(db: Database) -> None:
    seed_field(db)
    seed_programme(db)
    lab.record_lab_test(db, ACTOR, "LAB-1", "SPEC-1", "tensile", "2027-02-05", tensile_newtons=300)
    add_proposal(db)
    assert EXPORT_VERSION == 61
    for table, columns in TABLES.items():
        if not table.startswith("textile"):
            continue
        actual = tuple(r["name"] for r in db.query(f"PRAGMA table_info({table})"))
        assert columns == actual, table
    snapshot = export_snapshot(db)
    assert snapshot["version"] == 61
    assert snapshot["textile_specs"][0]["code"] == "SPEC-1"
    fresh = Database(":memory:")
    fresh.migrate()
    import_snapshot(fresh, ACTOR, snapshot)
    row = fresh.query_one("SELECT code, weave FROM textile_specs")
    assert row == {"code": "SPEC-1", "weave": "percale"}
    assert fresh.query_one("SELECT COUNT(*) AS n FROM textile_spec_fibres")["n"] == 2
    fresh.close()


# --- CLI -------------------------------------------------------------------


def cli_cloth(cli: Cli) -> None:
    cli.add_item()
    cli.ok(
        "textile",
        "spec-add",
        "--code",
        "SPEC-1",
        "--item",
        "SHT-Q",
        "--blend",
        "cotton=60,polyester=40",
        "--weave",
        "percale",
        "--gsm",
        "140",
        "--effective-from",
        "2027-01-01",
        "--finishes",
        "sanforised,softener",
    )
    cli.ok("textile", "spec-approve", "SPEC-1", "--on", "2027-01-02")
    cli.ok(
        "textile",
        "programme-add",
        "--code",
        "PROG-STD",
        "--name",
        "Standard",
        "--wash-program",
        "standard",
        "--temp-c",
        "55",
        "--ph-tenths",
        "100",
        "--chemicals",
        "detergent=8,alkali=10",
    )
    cli.ok(
        "textile",
        "programme-add",
        "--code",
        "PROG-HOT",
        "--name",
        "Hot",
        "--wash-program",
        "whites_hot",
        "--temp-c",
        "75",
        "--ph-tenths",
        "125",
        "--mechanical-action",
        "vigorous",
        "--chemicals",
        "chlorine_bleach=10,alkali=30",
    )


def test_cli_spec_and_check_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli_cloth(cli)
    assert cli("textile", "spec-current", "--item", "SHT-Q", "--as-of", "2027-02-01") == 0
    assert "code=SPEC-1" in capsys.readouterr().out
    assert (
        cli(
            "textile",
            "check",
            "--code",
            "CHK-1",
            "--spec",
            "SPEC-1",
            "--programme",
            "PROG-STD",
            "--on",
            "2027-02-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "textile",
            "check",
            "--code",
            "CHK-2",
            "--spec",
            "SPEC-1",
            "--programme",
            "PROG-HOT",
            "--on",
            "2027-02-01",
        )
        == 1
    )
    assert "verdict=fail" in capsys.readouterr().out
    assert cli("textile", "programme-risks") == 1
    capsys.readouterr()
    assert cli("textile", "coverage-gaps", "--as-of", "2027-02-01") == 0
    assert cli("textile", "spec-show", "NOPE") == 2
    assert (
        cli(
            "textile",
            "spec-add",
            "--code",
            "SPEC-2",
            "--item",
            "SHT-Q",
            "--blend",
            "cotton=10",
            "--weave",
            "plain",
            "--gsm",
            "100",
            "--effective-from",
            "2027-01-01",
        )
        == 2
    )


def test_cli_lab_assess_proposal_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli_cloth(cli)
    assert (
        cli(
            "textile",
            "lab-add",
            "--code",
            "LAB-1",
            "--spec",
            "SPEC-1",
            "--kind",
            "shrinkage",
            "--tested-on",
            "2027-02-01",
            "--warp-bps",
            "250",
            "--weft-bps",
            "100",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "textile",
            "lab-add",
            "--code",
            "LAB-2",
            "--spec",
            "SPEC-1",
            "--kind",
            "shrinkage",
            "--tested-on",
            "2027-02-02",
            "--warp-bps",
            "450",
            "--weft-bps",
            "100",
        )
        == 1
    )
    assert "verdict=fail" in capsys.readouterr().out
    assert (
        cli(
            "textile",
            "assess",
            "--code",
            "ASM-1",
            "--item",
            "SHT-Q",
            "--repair-cost",
            "6.00",
            "--age-washes",
            "60",
            "--on",
            "2027-03-01",
        )
        == 0
    )
    assert "recommendation=repair" in capsys.readouterr().out
    assert (
        cli(
            "textile",
            "assess",
            "--code",
            "ASM-2",
            "--item",
            "SHT-Q",
            "--repair-cost",
            "20.00",
            "--age-washes",
            "95",
            "--on",
            "2027-03-01",
        )
        == 1
    )
    capsys.readouterr()
    cli.ok(
        "textile",
        "proposal-add",
        "--code",
        "PROP-1",
        "--item",
        "SHT-Q",
        "--title",
        "Reinforce hems",
        "--failure-mode",
        "tear",
        "--baseline-bps",
        "400",
        "--target-bps",
        "150",
    )
    for verb in ("proposal-review", "proposal-approve", "proposal-implement"):
        cli.ok("textile", verb, "PROP-1", "--on", "2027-04-01")
    cli.ok("textile", "proposal-measure", "PROP-1", "--on", "2027-07-01", "--measured-bps", "120")
    assert cli("textile", "proposal-show", "PROP-1") == 0
    out = capsys.readouterr().out
    assert "outcome=improved" in out
    assert cli("textile", "digest", "--as-of", "2027-07-02") == 0
    assert "coverage_bps=10000" in capsys.readouterr().out


def test_cli_json_output(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli_cloth(cli)
    capsys.readouterr()
    assert cli("--json", "textile", "spec-show", "SPEC-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["blend"] == {"cotton": 6000, "polyester": 4000}
    assert payload["status"] == "approved"
    assert (
        cli(
            "--json",
            "textile",
            "break-even",
            "--replacement",
            "24.00",
            "--age-washes",
            "60",
            "--expected-life",
            "100",
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["break_even_cents"] == 1043
