"""Lab gates/trends and repair-versus-replace economics."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import textile_economics as econ
from linenloop import textile_lab as lab
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.pieces import register_piece
from textile_seed import seed_batch, seed_cloth, seed_item, seed_repair, seed_spec


def test_shrinkage_gate_pass_and_fail(db: Database) -> None:
    seed_cloth(db)  # tolerance 300 bps
    ok = lab.record_lab_test(
        db,
        ACTOR,
        "LAB-1",
        "SPEC-1",
        "shrinkage",
        "2027-02-01",
        shrinkage_warp_bps=250,
        shrinkage_weft_bps=-100,
    )
    assert ok["verdict"] == "pass"
    assert ok["headroom"] == 50
    bad = lab.record_lab_test(
        db,
        ACTOR,
        "LAB-2",
        "SPEC-1",
        "shrinkage",
        "2027-02-02",
        shrinkage_warp_bps=100,
        shrinkage_weft_bps=420,
    )
    assert bad["verdict"] == "fail"
    assert bad["headroom"] == -120
    edge = lab.record_lab_test(
        db,
        ACTOR,
        "LAB-3",
        "SPEC-1",
        "shrinkage",
        "2027-02-03",
        shrinkage_warp_bps=300,
        shrinkage_weft_bps=0,
    )
    assert edge["verdict"] == "pass"
    assert edge["headroom"] == 0


@pytest.mark.parametrize(
    "kind,values,verdict,headroom",
    [
        ("colourfastness", {"colourfastness_tenths": 45}, "pass", 5),
        ("colourfastness", {"colourfastness_tenths": 35}, "fail", -5),
        ("tensile", {"tensile_newtons": 260}, "pass", 60),
        ("tensile", {"tensile_newtons": 150}, "fail", -50),
        ("gsm", {"measured_gsm": 147}, "pass", 0),  # exactly +5% of 140
        ("gsm", {"measured_gsm": 154}, "fail", -500),  # +10% of 140
    ],
)
def test_lab_gates(
    db: Database, kind: str, values: dict[str, int], verdict: str, headroom: int
) -> None:
    seed_cloth(db)
    row = lab.record_lab_test(db, ACTOR, "LAB-1", "SPEC-1", kind, "2027-02-01", **values)
    assert row["verdict"] == verdict
    assert row["headroom"] == headroom
    assert row["item_code"] == "SHT-Q"


@pytest.mark.parametrize(
    "kind,values",
    [
        ("shrinkage", {"shrinkage_warp_bps": 100}),
        ("colourfastness", {}),
        ("tensile", {}),
        ("gsm", {}),
        ("colourfastness", {"colourfastness_tenths": 55}),
        ("shrinkage", {"shrinkage_warp_bps": 3000, "shrinkage_weft_bps": 0}),
        ("ph", {"tensile_newtons": 200}),
    ],
)
def test_lab_test_validation(db: Database, kind: str, values: dict[str, int]) -> None:
    seed_cloth(db)
    with pytest.raises(ValidationError):
        lab.record_lab_test(db, ACTOR, "LAB-1", "SPEC-1", kind, "2027-02-01", **values)


def test_lab_test_draft_spec_refused(db: Database) -> None:
    seed_item(db)
    seed_spec(db, approve=False)
    with pytest.raises(StateError, match="lab gates need approval"):
        lab.record_lab_test(
            db, ACTOR, "LAB-1", "SPEC-1", "tensile", "2027-02-01", tensile_newtons=300
        )


def test_lab_test_batch_pinning(db: Database) -> None:
    seed_cloth(db)
    seed_batch(db)
    row = lab.record_lab_test(
        db, ACTOR, "LAB-1", "SPEC-1", "tensile", "2027-02-01", tensile_newtons=300, batch_code="B-1"
    )
    assert row["batch_code"] == "B-1"
    from conftest import make_item

    make_item(db, code="TWL-B", name="Towel", category="towel")
    seed_spec(db, code="SPEC-T", item="TWL-B", weave="terry", gsm=500)
    with pytest.raises(ConflictError, match="not in batch"):
        lab.record_lab_test(
            db,
            ACTOR,
            "LAB-2",
            "SPEC-T",
            "tensile",
            "2027-02-01",
            tensile_newtons=300,
            batch_code="B-1",
        )


def test_batch_gate(db: Database) -> None:
    seed_cloth(db)
    seed_batch(db)
    gate = lab.batch_gate(db, "B-1")
    assert gate["verdict"] == "warn"
    assert gate["tests"] == 0
    lab.record_lab_test(
        db, ACTOR, "LAB-1", "SPEC-1", "tensile", "2027-02-01", tensile_newtons=300, batch_code="B-1"
    )
    assert lab.batch_gate(db, "B-1")["verdict"] == "pass"
    lab.record_lab_test(
        db,
        ACTOR,
        "LAB-2",
        "SPEC-1",
        "colourfastness",
        "2027-02-01",
        colourfastness_tenths=30,
        batch_code="B-1",
    )
    gate = lab.batch_gate(db, "B-1")
    assert gate["verdict"] == "fail"
    assert gate["tests"] == 2
    assert gate["failed"] == 1


def test_lab_trend_worsening(db: Database) -> None:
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
    trend = lab.lab_trend(db, "SPEC-1", "shrinkage")
    assert trend["tests"] == 2
    assert trend["passed"] == 2
    assert trend["pass_rate_bps"] == 10000
    assert trend["mean_metric"] == 230.0
    assert trend["slope_per_30d"] == 60.0
    assert trend["direction"] == "worsening"
    assert trend["projected_metric_90d"] == 440.0
    assert trend["latest_headroom"] == 40


def test_lab_trend_improving_and_empty(db: Database) -> None:
    seed_cloth(db)
    with pytest.raises(StateError, match="no tensile lab tests"):
        lab.lab_trend(db, "SPEC-1", "tensile")
    lab.record_lab_test(
        db, ACTOR, "LAB-1", "SPEC-1", "colourfastness", "2027-01-01", colourfastness_tenths=40
    )
    lab.record_lab_test(
        db, ACTOR, "LAB-2", "SPEC-1", "colourfastness", "2027-03-02", colourfastness_tenths=46
    )
    trend = lab.lab_trend(db, "SPEC-1", "colourfastness")
    assert trend["slope_per_30d"] == 3.0
    assert trend["direction"] == "improving"


def test_lab_summary_and_list(db: Database) -> None:
    seed_cloth(db)
    lab.record_lab_test(db, ACTOR, "LAB-1", "SPEC-1", "tensile", "2027-02-01", tensile_newtons=300)
    lab.record_lab_test(db, ACTOR, "LAB-2", "SPEC-1", "tensile", "2027-02-02", tensile_newtons=100)
    lab.record_lab_test(db, ACTOR, "LAB-3", "SPEC-1", "gsm", "2027-02-03", measured_gsm=140)
    summary = {(r["spec_code"], r["test_kind"]): r for r in lab.lab_summary(db)}
    assert summary[("SPEC-1", "tensile")]["pass_rate_bps"] == 5000
    assert summary[("SPEC-1", "tensile")]["worst_headroom"] == -100
    assert summary[("SPEC-1", "gsm")]["pass_rate_bps"] == 10000
    assert [r["code"] for r in lab.list_lab_tests(db, verdict="fail")] == ["LAB-2"]
    assert len(lab.list_lab_tests(db, spec_code="SPEC-1")) == 3


# --- economics -------------------------------------------------------------


def test_assess_values_repair_marginal_replace() -> None:
    # Replacement 2400c, life 100, age 60: 40 washes left, residual
    # 1440c discounted ~0.77y at 8% -> replace NPV 1043c.
    repair = econ.assess_values(600, 2400, 60, 100)
    assert repair["remaining_washes"] == 40
    assert repair["npv_replace_cents"] == 1043
    assert repair["saving_cents"] == 443
    assert repair["recommendation"] == "repair"
    assert repair["repair_per_wash_cents"] == 15
    assert repair["replacement_per_wash_cents"] == 24
    assert repair["life_used_bps"] == 6000
    assert econ.assess_values(1000, 2400, 60, 100)["recommendation"] == "marginal"
    assert econ.assess_values(1200, 2400, 60, 100)["recommendation"] == "replace"


def test_assess_values_edges() -> None:
    worn_out = econ.assess_values(100, 2400, 130, 100)
    assert worn_out["remaining_washes"] == 0
    assert worn_out["recommendation"] == "replace"
    assert worn_out["repair_per_wash_cents"] is None
    assert worn_out["life_used_bps"] == 10000
    assert econ.assess_values(2400, 2400, 10, 100)["recommendation"] == "replace"
    new_piece = econ.assess_values(300, 2400, 0, 100)
    assert new_piece["remaining_washes"] == 100
    assert new_piece["recommendation"] == "repair"
    with pytest.raises(ValidationError):
        econ.assess_values(-1, 2400, 10, 100)
    with pytest.raises(ValidationError):
        econ.assess_values(100, 0, 10, 100)


def test_break_even() -> None:
    result = econ.break_even_repair_cents(2400, 60, 100)
    assert result == {
        "break_even_cents": 1043,
        "remaining_washes": 40,
        "replacement_per_wash_cents": 24,
    }
    # No discounting: replace NPV is replacement minus straight residual.
    assert econ.break_even_repair_cents(2400, 60, 100, discount_bps=0)["break_even_cents"] == 960


def test_assess_repair_records_and_derives_life(db: Database) -> None:
    seed_cloth(db)  # spec expected life 100, replacement 2400c
    row = econ.assess_repair(
        db, ACTOR, "ASM-1", item_code="SHT-Q", repair_cost_cents=600, age_washes=60, on="2027-03-01"
    )
    assert row["expected_life_washes"] == 100
    assert row["replacement_cents"] == 2400
    assert row["recommendation"] == "repair"
    assert row["saving_cents"] == 443
    assert econ.get_assessment(db, "ASM-1")["repair_per_wash_cents"] == 15
    assert [r["code"] for r in econ.list_assessments(db, recommendation="repair")] == ["ASM-1"]
    with pytest.raises(ConflictError, match="already exists"):
        econ.assess_repair(db, ACTOR, "ASM-1", item_code="SHT-Q", repair_cost_cents=1, age_washes=1)


def test_assess_from_piece_tag(db: Database) -> None:
    seed_cloth(db)
    register_piece(db, ACTOR, "SHT-000001", "SHT-Q", wash_count=95)
    row = econ.assess_repair(
        db, ACTOR, "ASM-1", piece_tag="SHT-000001", repair_cost_cents=600, on="2027-03-01"
    )
    assert row["item_code"] == "SHT-Q"
    assert row["age_washes"] == 95
    assert row["remaining_washes"] == 5
    assert row["piece_tag"] == "SHT-000001"
    assert row["recommendation"] == "replace"
    with pytest.raises(NotFoundError, match="no such piece"):
        econ.assess_repair(db, ACTOR, "ASM-2", piece_tag="NOPE", repair_cost_cents=1)


def test_assess_from_repair_order(db: Database) -> None:
    seed_cloth(db)
    seed_repair(db)  # unit repair cost 1700c
    row = econ.assess_repair(
        db,
        ACTOR,
        "ASM-1",
        item_code="SHT-Q",
        age_washes=20,
        repair_order_code="RO-1",
        on="2027-03-01",
    )
    assert row["repair_cost_cents"] == 1700
    assert row["repair_order_code"] == "RO-1"
    assert row["remaining_washes"] == 80


def test_assess_missing_inputs(db: Database) -> None:
    seed_item(db)  # no spec, no life rule
    with pytest.raises(ValidationError, match="no expected life"):
        econ.assess_repair(
            db,
            ACTOR,
            "ASM-1",
            item_code="SHT-Q",
            repair_cost_cents=100,
            age_washes=10,
            on="2027-03-01",
        )
    with pytest.raises(ValidationError, match="needs an item or a piece"):
        econ.assess_repair(db, ACTOR, "ASM-1", repair_cost_cents=100, age_washes=10)
    with pytest.raises(ValidationError, match="needs a repair cost"):
        econ.assess_repair(
            db, ACTOR, "ASM-1", item_code="SHT-Q", age_washes=10, expected_life_washes=100
        )
    with pytest.raises(ValidationError, match="needs an age"):
        econ.assess_repair(
            db, ACTOR, "ASM-1", item_code="SHT-Q", repair_cost_cents=100, expected_life_washes=100
        )


def test_assess_life_from_piece_rule(db: Database) -> None:
    seed_item(db)
    from linenloop.piece_life import set_life_rule

    set_life_rule(db, ACTOR, "SHT-Q", max_washes=80)
    row = econ.assess_repair(
        db, ACTOR, "ASM-1", item_code="SHT-Q", repair_cost_cents=100, age_washes=10, on="2027-03-01"
    )
    assert row["expected_life_washes"] == 80
    assert row["remaining_washes"] == 70


def test_fleet_economics(db: Database) -> None:
    seed_cloth(db)
    for serial, washes in ((1, 40), (2, 100), (3, 120)):
        register_piece(db, ACTOR, f"SHT-00000{serial}", "SHT-Q", wash_count=washes)
    seed_repair(db)  # 8 repaired, 2 condemned, 1600c parts, 240 minutes
    fleet = econ.fleet_economics(db, "SHT-Q", "2027-03-01")
    assert fleet["expected_life_washes"] == 100
    assert fleet["pieces"] == 3
    assert fleet["avg_washes"] == 86.7
    assert fleet["max_washes"] == 120
    assert fleet["beyond_life"] == 2
    assert fleet["replacement_liability_cents"] == 4800
    assert fleet["repaired"] == 8
    assert fleet["condemned"] == 2
    assert fleet["condemned_bps"] == 2000
    assert fleet["parts_cents"] == 1600
    assert fleet["labour_minutes"] == 240
