"""Wear model, programme economics, care labels and report extensions."""

from __future__ import annotations

import pytest

from conftest import ACTOR, Cli, make_item
from linenloop import textile_compatibility as compat
from linenloop import textile_design as design
from linenloop import textile_design_reports as design_reports
from linenloop import textile_economics as econ
from linenloop import textile_lab as lab
from linenloop import textile_programmes as prog
from linenloop import textile_reports as reports
from linenloop import textile_spec_reports as spec_reports
from linenloop import textile_specs as specs
from linenloop import textile_wear as wear
from linenloop.db import Database
from linenloop.errors import ValidationError
from textile_seed import (
    seed_cloth,
    seed_defects,
    seed_hot_programme,
    seed_inspection,
    seed_programme,
    seed_spec,
)


def test_wear_points_standard_and_hot(db: Database) -> None:
    standard = seed_programme(db)
    result = wear.wear_points(standard, standard["chemicals"])
    assert result["points"] == 595
    assert result["wear_index"] == 5.95
    assert result["band"] == "standard"
    assert result["parts"] == {
        "temperature": 150,
        "ph": 150,
        "mechanical": 100,
        "chlorine": 0,
        "peroxide": 100,
        "alkali": 50,
        "duration": 45,
    }
    hot = seed_hot_programme(db)
    result = wear.wear_points(hot, hot["chemicals"])
    assert result["points"] == 1225
    assert result["band"] == "harsh"


def test_projected_life() -> None:
    assert wear.projected_life_washes(100, 600) == 100
    assert wear.projected_life_washes(100, 1225) == 49
    assert wear.projected_life_washes(100, 300) == 200  # capped at twice rated
    assert wear.projected_life_washes(100, 100000) == 1
    with pytest.raises(ValidationError):
        wear.projected_life_washes(0, 600)


def test_wash_cost(db: Database) -> None:
    standard = seed_programme(db)
    cost = wear.wash_cost_cents(standard, standard["chemicals"], 650)
    assert cost["kwh"] == 0.3023
    assert cost["energy_cents"] == 7.56
    assert cost["chemical_cents"] == 4.49
    assert cost["water_cents"] == 2.6
    assert cost["total_cents"] == 14.64


def test_programme_economics_and_compare(db: Database) -> None:
    seed_cloth(db)
    seed_programme(db)
    seed_hot_programme(db)
    row = wear.programme_economics(db, "SPEC-1", "PROG-STD")
    assert row["verdict"] == "pass"
    assert row["projected_life_washes"] == 101
    assert row["wash_cost_cents"] == 14.64
    assert row["replacement_per_wash_cents"] == 23.76
    assert row["total_per_wash_cents"] == 38.4
    assert row["annual_cost_cents"] == 1997
    compared = wear.compare_programmes(db, "SPEC-1")
    assert [r["programme_code"] for r in compared] == ["PROG-STD", "PROG-HOT"]
    assert compared[1]["verdict"] == "fail"
    assert compared[1]["projected_life_washes"] == 49


def test_care_label(db: Database) -> None:
    seed_cloth(db)
    label = wear.care_label(db, "SPEC-1")
    assert label["wash_temp_c"] == 60
    assert label["bleach"] == "oxygen bleach only"
    assert label["tumble"] == "tumble dry medium"
    assert label["iron_temp_c"] == 200
    assert label["label_text"] == (
        "wash at 60C; oxygen bleach only; tumble dry medium; iron at 200C"
    )
    make_item(db, code="UNI-W", name="Wool uniform", category="uniform")
    seed_spec(
        db,
        code="SPEC-W",
        item="UNI-W",
        blend="wool=80,polyester=20",
        weave="twill",
        gsm=220,
        max_temp_c=35,
        peroxide_allowed=False,
        mechanical_limit="gentle",
    )
    label = wear.care_label(db, "SPEC-W")
    assert label["wash_temp_c"] == 30
    assert label["bleach"] == "do not bleach"
    assert label["iron_temp_c"] == 110
    assert "dry clean" in label["label_text"]


def test_blend_profile_on_spec(db: Database) -> None:
    row = seed_cloth(db)
    assert row["synthetic_bps"] == 4000
    assert row["natural_bps"] == 6000
    assert row["regenerated_bps"] == 0


def test_clone_spec(db: Database) -> None:
    seed_cloth(db)
    clone = specs.clone_spec(db, ACTOR, "SPEC-2", "SPEC-1", "2027-06-01", gsm=155)
    assert clone["version"] == 2
    assert clone["status"] == "draft"
    assert clone["gsm"] == 155
    assert clone["blend"] == {"cotton": 6000, "polyester": 4000}
    assert clone["finishes"] == ["sanforised", "softener"]
    assert clone["max_temp_c"] == 60
    with pytest.raises(ValidationError, match="unknown spec override"):
        specs.clone_spec(db, ACTOR, "SPEC-3", "SPEC-1", "2027-07-01", colour="blue")


def test_spec_timeline(db: Database) -> None:
    seed_cloth(db)
    seed_spec(db, code="SPEC-2", approve=False, effective_from="2027-06-01")
    specs.approve_spec(db, ACTOR, "SPEC-2", on="2027-05-20")
    timeline = spec_reports.spec_timeline(db, "SHT-Q", "2027-06-30")
    assert timeline["versions"] == 2
    assert timeline["covered_days"] == 181
    assert timeline["gaps"] == []
    assert timeline["current_code"] == "SPEC-2"


def test_rank_programmes(db: Database) -> None:
    seed_cloth(db)
    seed_programme(db)
    seed_hot_programme(db)
    seed_programme(db, code="PROG-WARM", name="Warm", temp_c=63, chemicals="detergent=8")
    ranked = compat.rank_programmes(db, "SPEC-1")
    assert [r["programme_code"] for r in ranked] == ["PROG-STD", "PROG-WARM", "PROG-HOT"]
    assert ranked[1]["verdict"] == "warn"
    assert ranked[1]["severity_score"] == 1
    assert ranked[2]["severity_score"] == 9 + 3 + 9 + 3 + 3


def test_lab_alerts_and_retest_due(db: Database) -> None:
    seed_cloth(db)
    lab.record_lab_test(
        db,
        ACTOR,
        "LAB-1",
        "SPEC-1",
        "shrinkage",
        "2027-01-01",
        shrinkage_warp_bps=200,
        shrinkage_weft_bps=100,
    )
    lab.record_lab_test(
        db,
        ACTOR,
        "LAB-2",
        "SPEC-1",
        "shrinkage",
        "2027-01-31",
        shrinkage_warp_bps=260,
        shrinkage_weft_bps=100,
    )
    lab.record_lab_test(db, ACTOR, "LAB-3", "SPEC-1", "tensile", "2027-02-01", tensile_newtons=100)
    alerts = {(a["test_kind"], a["reason"]) for a in lab.lab_alerts(db)}
    assert alerts == {("shrinkage", "worsening_trend"), ("tensile", "latest_fail")}
    due = lab.retest_due(db, "2027-06-01", within_days=90)
    by_kind = {r["test_kind"]: r for r in due}
    assert by_kind["colourfastness"]["state"] == "never"
    assert by_kind["gsm"]["state"] == "never"
    assert by_kind["shrinkage"]["state"] == "stale"
    assert by_kind["shrinkage"]["age_days"] == 121
    assert "tensile" in by_kind


def test_sensitivity_and_summary(db: Database) -> None:
    rows = econ.sensitivity(600, 2400, 60, 100)
    assert [r["discount_bps"] for r in rows] == [0, 400, 800, 1600]
    assert rows[0]["npv_replace_cents"] == 960
    assert rows[2]["npv_replace_cents"] == 1043
    assert all(r["recommendation"] == "repair" for r in rows)
    seed_cloth(db)
    econ.assess_repair(
        db, ACTOR, "ASM-1", item_code="SHT-Q", repair_cost_cents=600, age_washes=60, on="2027-03-01"
    )
    econ.assess_repair(
        db,
        ACTOR,
        "ASM-2",
        item_code="SHT-Q",
        repair_cost_cents=2000,
        age_washes=95,
        on="2027-03-01",
    )
    summary = econ.assessment_summary(db)
    assert summary["total"] == 2
    assert summary["by_recommendation"]["repair"]["count"] == 1
    assert summary["repair_saving_cents"] == 443


def test_pipeline_top_failures_review_risks(db: Database) -> None:
    seed_cloth(db)
    seed_defects(db)
    seed_inspection(db, defects={"TEAR-EDGE": 6, "SEAM-OPEN": 2, "STAIN-GREY": 4})
    seed_hot_programme(db)
    make_item(db, code="TWL-B", name="Towel", category="towel")
    design.add_proposal(db, ACTOR, "PROP-1", "SHT-Q", "Reinforce hems", "tear", 400, 150)
    pipeline = design_reports.proposal_pipeline(db, "2027-03-01")
    assert pipeline[0]["status"] == "proposed"
    assert pipeline[0]["count"] == 1
    assert pipeline[0]["codes"] == ["PROP-1"]
    top = design_reports.top_failure_by_item(db)
    assert top[0]["item_code"] == "SHT-Q"
    assert top[0]["failure_mode"] == "tear"
    assert top[0]["share_bps"] == 5000
    review = reports.monthly_review(db, "2027-02-01", "2027-02-28")
    assert review["failure_modes"][0]["failure_mode"] == "tear"
    assert review["specs_approved"] == 0
    risks = reports.risk_register(db, "2027-03-01")
    kinds = {(r["kind"], r["subject"]) for r in risks}
    assert ("uncovered_item", "TWL-B") in kinds
    assert ("programme_pairing", "SPEC-1 x PROG-HOT") in kinds
    assert risks[0]["severity"] == "critical"


def test_cli_wear_and_reports(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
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
        "detergent=8,alkali=10,peroxide_bleach=5",
    )
    capsys.readouterr()
    assert cli("textile", "wear", "--spec", "SPEC-1", "--programme", "PROG-STD") == 0
    assert "projected_life_washes=101" in capsys.readouterr().out
    assert cli("textile", "care-label", "--spec", "SPEC-1") == 0
    assert "wash at 60C" in capsys.readouterr().out
    assert cli("textile", "risk-register", "--as-of", "2027-03-01") == 0
    assert cli("textile", "retest-due", "--as-of", "2027-03-01") == 1
    capsys.readouterr()
    assert (
        cli(
            "textile",
            "spec-clone",
            "--code",
            "SPEC-2",
            "--source",
            "SPEC-1",
            "--effective-from",
            "2027-06-01",
            "--gsm",
            "155",
        )
        == 0
    )
    assert "gsm=155" in capsys.readouterr().out


def test_gsm_band_and_ph_label() -> None:
    from linenloop import textile_common as tc

    assert [tc.gsm_band(g) for g in (100, 140, 250, 500)] == [
        "light",
        "medium",
        "heavy",
        "extra_heavy",
    ]
    assert [tc.ph_label(p) for p in (45, 60, 70, 100, 125)] == [
        "strongly_acidic",
        "mildly_acidic",
        "neutral",
        "mildly_alkaline",
        "strongly_alkaline",
    ]


def test_items_by_fibre_and_blend_exposure(db: Database) -> None:
    seed_cloth(db)
    from linenloop.inventory import receive_stock

    receive_stock(db, ACTOR, "SHT-Q", 100)
    rows = spec_reports.items_by_fibre(db, "cotton", 5000)
    assert rows[0]["spec_code"] == "SPEC-1"
    assert rows[0]["percent_bps"] == 6000
    assert spec_reports.items_by_fibre(db, "wool") == []
    exposure = spec_reports.blend_exposure(db, "2027-02-01")
    assert exposure[0] == {"fibre": "cotton", "stock_pieces": 100, "exposure_bps": 6000}
    assert exposure[1]["exposure_bps"] == 4000


def test_chemical_summary_usage_and_dosing(db: Database) -> None:
    seed_cloth(db)
    seed_programme(db)
    seed_hot_programme(db)
    summary = prog.chemical_summary(db)
    assert summary[0]["programme_code"] == "PROG-HOT"
    assert summary[0]["total_dose_ml_per_kg"] == 48
    assert summary[0]["bleach"] == "chlorine"
    assert summary[1]["bleach"] == "peroxide"
    from textile_seed import seed_batch

    seed_batch(db)
    usage = prog.programme_usage(db)
    assert usage[0]["wash_program"] == "standard"
    assert usage[0]["batches"] == 1
    assert usage[0]["described_programmes"] == 1
    from linenloop.consumables import add_consumable
    from linenloop.dosing import set_dosing_rule

    add_consumable(db, ACTOR, "ALK-1", "Alkali", "chemical", unit="ml")
    set_dosing_rule(db, ACTOR, "standard", "ALK-1", 10)
    comparison = prog.dosing_comparison(db, "PROG-STD")
    assert comparison[0]["chemical_kind"] == "alkali"
    assert comparison[0]["programme_dose_ml_per_kg"] == 10
    assert comparison[0]["agrees"] is True


def test_headroom_distribution_and_lab_failures(db: Database) -> None:
    seed_cloth(db)
    for code, newtons in (("LAB-1", 100), ("LAB-2", 205), ("LAB-3", 240), ("LAB-4", 400)):
        lab.record_lab_test(
            db, ACTOR, code, "SPEC-1", "tensile", "2027-02-01", tensile_newtons=newtons
        )
    dist = lab.headroom_distribution(db, "tensile")
    assert dist == {
        "test_kind": "tensile",
        "tests": 4,
        "failed": 1,
        "tight": 1,
        "comfortable": 1,
        "wide": 1,
    }
    failures = lab.lab_failures_by_spec(db, "2027-02-01", "2027-02-28")
    assert failures[0]["failures"] == 1
    assert failures[0]["worst_headroom"] == -100
    assert lab.lab_failures_by_spec(db, "2027-03-01", "2027-03-31") == []


def test_replacement_wave_and_repair_history(db: Database) -> None:
    seed_cloth(db)
    from linenloop.pieces import register_piece
    from textile_seed import seed_repair

    for serial, washes in ((1, 10), (2, 60), (3, 80), (4, 110)):
        register_piece(db, ACTOR, f"SHT-00000{serial}", "SHT-Q", wash_count=washes)
    wave = econ.replacement_wave(db, "SHT-Q", "2027-03-01")
    assert [(r["bucket"], r["pieces"]) for r in wave] == [
        ("0-49%", 1),
        ("50-74%", 1),
        ("75-99%", 1),
        ("100%+", 1),
    ]
    assert wave[3]["liability_cents"] == 2400
    seed_repair(db)
    history = econ.repair_history_by_month(db, "SHT-Q")
    assert len(history) == 1
    assert history[0]["repaired"] == 8
    assert history[0]["condemned"] == 2
    assert history[0]["parts_cents"] == 1600


def test_proposal_impact_and_evidence_summary(db: Database) -> None:
    seed_cloth(db)
    seed_defects(db)
    seed_inspection(db, defects={"TEAR-EDGE": 6})
    design.add_proposal(db, ACTOR, "PROP-1", "SHT-Q", "Reinforce hems", "tear", 400, 150)
    design.add_evidence(db, ACTOR, "PROP-1", "inspection", "INSP-1", quantity=6)
    impact = design_reports.proposal_impact(db, "PROP-1", 20000)
    assert impact["baseline_defects_per_year"] == 800.0
    assert impact["target_defects_per_year"] == 300.0
    assert impact["avoided_at_target_per_year"] == 500.0
    assert impact["avoided_measured_per_year"] is None
    summary = design_reports.evidence_summary(db)
    assert summary[0]["records"] == 1
    assert summary[0]["quantity"] == 6


def test_temperature_sweep_and_heat_risk(db: Database) -> None:
    seed_cloth(db)
    seed_programme(db)
    sweep = wear.temperature_sweep(db, "SPEC-1", "PROG-STD")
    by_temp = {r["temp_c"]: r for r in sweep}
    assert by_temp[30]["within_spec"] is True
    assert by_temp[70]["within_spec"] is False
    assert by_temp[30]["projected_life_washes"] > by_temp[90]["projected_life_washes"]
    assert wear.fibre_heat_risk(db, "SPEC-1")["risk"] == "low"
    make_item(db, code="UNI-W", name="Wool uniform", category="uniform")
    seed_spec(
        db,
        code="SPEC-W",
        item="UNI-W",
        blend="wool=80,polyester=20",
        weave="twill",
        gsm=220,
        max_temp_c=35,
    )
    risk = wear.fibre_heat_risk(db, "SPEC-W")
    assert risk["heat_sensitive_bps"] == 8000
    assert risk["risk"] == "high"


def test_contract_exposure(db: Database) -> None:
    from conftest import make_contract, make_customer

    seed_cloth(db)
    make_customer(db)
    make_contract(db)  # active C-1 on covered SHT-Q
    assert reports.contract_exposure(db, "2027-02-01") == []
    make_item(db, code="TWL-B", name="Towel", category="towel")
    from linenloop.contracts import set_contract_line

    set_contract_line(db, ACTOR, "C-1", "TWL-B", 50)
    exposure = reports.contract_exposure(db, "2027-02-01")
    assert exposure[0]["contract_code"] == "C-1"
    assert exposure[0]["customer_code"] == "HTL-01"
    assert exposure[0]["item_code"] == "TWL-B"
    assert exposure[0]["par_level"] == 50


def test_cli_report_leaves(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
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
    capsys.readouterr()
    leaves = [
        ("spec-list",),
        ("spec-history", "--item", "SHT-Q"),
        ("spec-coverage", "--as-of", "2027-02-01"),
        ("spec-timeline", "--item", "SHT-Q", "--as-of", "2027-02-01"),
        ("items-by-fibre", "--fibre", "cotton"),
        ("blend-exposure", "--as-of", "2027-02-01"),
        ("programme-list",),
        ("programme-rank", "--spec", "SPEC-1"),
        ("chemical-summary",),
        ("programme-usage",),
        ("matrix",),
        ("check-list",),
        ("lab-list",),
        ("lab-summary",),
        ("assessment-list",),
        ("assessment-summary",),
        ("fleet-economics", "--item", "SHT-Q", "--as-of", "2027-02-01"),
        ("replacement-wave", "--item", "SHT-Q", "--as-of", "2027-02-01"),
        ("repair-history", "--item", "SHT-Q"),
        ("failures",),
        ("field-signals", "--item", "SHT-Q"),
        ("proposal-list",),
        ("pipeline",),
        ("top-failures",),
        ("evidence-summary",),
        ("design-outcomes",),
        ("review", "--period-start", "2027-02-01", "--period-end", "2027-02-28"),
        ("compare-programmes", "--spec", "SPEC-1"),
        ("temperature-sweep", "--spec", "SPEC-1", "--programme", "PROG-STD"),
        ("item-card", "--item", "SHT-Q", "--as-of", "2027-02-01"),
        (
            "sensitivity",
            "--repair-cost",
            "6.00",
            "--replacement",
            "24.00",
            "--age-washes",
            "60",
            "--expected-life",
            "100",
        ),
        ("headroom", "--kind", "tensile"),
    ]
    for leaf in leaves:
        assert cli("textile", *leaf) == 0, leaf
        capsys.readouterr()
    # Negative-answer leaves on an empty-but-covered record.
    assert cli("textile", "lab-alerts") == 0
    assert cli("textile", "contract-exposure", "--as-of", "2027-02-01") == 0
    assert (
        cli("textile", "lab-failures", "--period-start", "2027-02-01", "--period-end", "2027-02-28")
        == 0
    )
    assert cli("textile", "stale-specs", "--as-of", "2027-02-01") == 0
    capsys.readouterr()
