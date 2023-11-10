"""Wash programmes and compatibility: rules, severities, batches."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_item
from linenloop import textile_compatibility as compat
from linenloop import textile_programmes as prog
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from textile_seed import (
    seed_batch,
    seed_cloth,
    seed_hot_programme,
    seed_item,
    seed_programme,
    seed_spec,
)


def test_add_programme_shape(db: Database) -> None:
    row = seed_programme(db)
    assert row["status"] == "active"
    assert row["chemicals"] == {"detergent": 8, "alkali": 10, "peroxide_bleach": 5}
    assert row["temp_c"] == 55
    assert row["ph_tenths"] == 100


@pytest.mark.parametrize(
    "kwargs",
    [
        {"wash_program": "boil"},
        {"temp_c": 10},
        {"temp_c": 99},
        {"ph_tenths": 30},
        {"duration_minutes": 0},
        {"mechanical_action": "violent"},
        {"chemicals": "acid=5"},
        {"name": "  "},
    ],
)
def test_add_programme_validation(db: Database, kwargs: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        seed_programme(db, **kwargs)


def test_programme_duplicate_retire_and_list(db: Database) -> None:
    seed_programme(db)
    seed_hot_programme(db)
    with pytest.raises(ConflictError, match="already exists"):
        seed_programme(db)
    assert prog.retire_programme(db, ACTOR, "PROG-HOT")["status"] == "retired"
    with pytest.raises(StateError, match="already retired"):
        prog.retire_programme(db, ACTOR, "PROG-HOT")
    assert [r["code"] for r in prog.list_programmes(db, status="active")] == ["PROG-STD"]
    assert [r["code"] for r in prog.list_programmes(db, wash_program="whites_hot")] == ["PROG-HOT"]
    with pytest.raises(NotFoundError):
        prog.get_programme(db, "NOPE")


def test_preview_pass(db: Database) -> None:
    seed_cloth(db)
    seed_programme(db)
    result = compat.preview_compatibility(db, "SPEC-1", "PROG-STD")
    assert result["verdict"] == "pass"
    assert result["worst_severity"] == "none"
    assert result["violations"] == []


def test_preview_hot_programme_violations(db: Database) -> None:
    seed_cloth(db)
    seed_hot_programme(db)
    result = compat.preview_compatibility(db, "SPEC-1", "PROG-HOT")
    assert result["verdict"] == "fail"
    assert result["worst_severity"] == "critical"
    by_rule = {v["rule"]: v for v in result["violations"]}
    assert set(by_rule) == {
        "temperature",
        "ph_high",
        "chlorine",
        "alkali_dose",
        "mechanical_action",
    }
    assert by_rule["temperature"]["severity"] == "critical"  # 15C over
    assert by_rule["temperature"]["observed_value"] == 75.0
    assert by_rule["temperature"]["limit_value"] == 60.0
    assert by_rule["ph_high"]["severity"] == "major"  # 1.5 pH over
    assert by_rule["ph_high"]["observed_value"] == 12.5
    assert by_rule["chlorine"]["severity"] == "critical"
    assert by_rule["alkali_dose"]["severity"] == "major"  # 10 ml/kg over
    assert by_rule["mechanical_action"]["severity"] == "major"


@pytest.mark.parametrize(
    "temp_c,severity,verdict",
    [
        (60, None, "pass"),
        (63, "minor", "warn"),
        (68, "major", "fail"),
        (75, "critical", "fail"),
    ],
)
def test_temperature_severity_bands(
    db: Database, temp_c: int, severity: str | None, verdict: str
) -> None:
    seed_cloth(db)
    seed_programme(db, temp_c=temp_c, chemicals="detergent=8")
    result = compat.preview_compatibility(db, "SPEC-1", "PROG-STD")
    assert result["verdict"] == verdict
    if severity is None:
        assert result["violations"] == []
    else:
        assert [(v["rule"], v["severity"]) for v in result["violations"]] == [
            ("temperature", severity)
        ]


def test_ph_low_and_duration_and_peroxide_rules(db: Database) -> None:
    seed_cloth(db, peroxide_allowed=False, max_duration_minutes=40)
    seed_programme(
        db, ph_tenths=45, duration_minutes=70, chemicals="peroxide_bleach=5,sour_neutraliser=3"
    )
    result = compat.preview_compatibility(db, "SPEC-1", "PROG-STD")
    by_rule = {v["rule"]: v["severity"] for v in result["violations"]}
    # pH 4.5 is 1.5 below the 6.0 floor (major); 30 min over (major).
    assert by_rule == {"ph_low": "major", "peroxide": "major", "duration": "major"}
    assert result["verdict"] == "fail"


def test_chlorine_allowed_spec_passes(db: Database) -> None:
    seed_cloth(
        db,
        chlorine_allowed=True,
        max_temp_c=80,
        ph_max_tenths=130,
        max_alkali_ml_per_kg=40,
        mechanical_limit="vigorous",
    )
    seed_hot_programme(db)
    assert compat.preview_compatibility(db, "SPEC-1", "PROG-HOT")["verdict"] == "pass"


def test_check_persists_violations(db: Database) -> None:
    seed_cloth(db)
    seed_hot_programme(db)
    row = compat.check_compatibility(db, ACTOR, "CHK-1", "SPEC-1", "PROG-HOT", on="2027-01-10")
    assert row["verdict"] == "fail"
    assert row["violation_count"] == 5
    assert row["worst_severity"] == "critical"
    assert row["checked_on"] == "2027-01-10"
    assert row["spec_code"] == "SPEC-1"
    assert row["programme_code"] == "PROG-HOT"
    # Worst first: the two criticals lead.
    assert [v["severity"] for v in row["violations"][:2]] == ["critical", "critical"]
    assert compat.get_check(db, "CHK-1")["violation_count"] == 5
    assert [r["code"] for r in compat.list_checks(db, verdict="fail")] == ["CHK-1"]
    assert compat.list_checks(db, verdict="pass") == []


def test_check_refuses_draft_spec_and_retired_programme(db: Database) -> None:
    seed_item(db)
    seed_spec(db, approve=False)
    seed_programme(db)
    with pytest.raises(StateError, match="checks need an approved spec"):
        compat.check_compatibility(db, ACTOR, "CHK-1", "SPEC-1", "PROG-STD")
    prog.retire_programme(db, ACTOR, "PROG-STD")
    from linenloop import textile_specs as specs

    specs.approve_spec(db, ACTOR, "SPEC-1", on="2027-01-02")
    with pytest.raises(StateError, match="retired"):
        compat.check_compatibility(db, ACTOR, "CHK-1", "SPEC-1", "PROG-STD")


def test_compatibility_matrix(db: Database) -> None:
    seed_cloth(db)
    make_item(db, code="TWL-B", name="Bath towel", category="towel")
    seed_spec(
        db,
        code="SPEC-T",
        item="TWL-B",
        weave="terry",
        gsm=500,
        max_temp_c=80,
        ph_max_tenths=130,
        chlorine_allowed=True,
        max_alkali_ml_per_kg=40,
        mechanical_limit="vigorous",
    )
    seed_programme(db)
    seed_hot_programme(db)
    matrix = {
        (r["spec_code"], r["programme_code"]): r["verdict"] for r in compat.compatibility_matrix(db)
    }
    assert matrix == {
        ("SPEC-1", "PROG-STD"): "pass",
        ("SPEC-1", "PROG-HOT"): "fail",
        ("SPEC-T", "PROG-STD"): "pass",
        ("SPEC-T", "PROG-HOT"): "pass",
    }


def test_batch_compatibility_pass_and_missing_spec(db: Database) -> None:
    seed_cloth(db)
    seed_programme(db)
    seed_batch(db)
    rows = compat.batch_compatibility(db, "B-1", "2027-02-01")
    assert len(rows) == 1
    assert rows[0]["item_code"] == "SHT-Q"
    assert rows[0]["quantity"] == 10
    assert rows[0]["verdict"] == "pass"
    # A second item in the batch has no spec: washing uncharacterised cloth.
    make_item(db, code="NAP-W", name="Napkin", category="napkin", weight_grams=50)
    from linenloop.laundry import add_batch_line

    add_batch_line(db, ACTOR, "B-1", "NAP-W", 20)
    rows = compat.batch_compatibility(db, "B-1", "2027-02-01")
    by_item = {r["item_code"]: r for r in rows}
    assert by_item["NAP-W"]["verdict"] == "fail"
    assert by_item["NAP-W"]["spec_code"] is None
    assert by_item["NAP-W"]["violations"][0]["rule"] == "missing_spec"
    assert by_item["SHT-Q"]["verdict"] == "pass"


def test_batch_compatibility_no_programme(db: Database) -> None:
    seed_cloth(db)
    seed_batch(db)
    with pytest.raises(StateError, match="no active textile programme"):
        compat.batch_compatibility(db, "B-1", "2027-02-01")


def test_batch_compatibility_failing_recipe(db: Database) -> None:
    seed_cloth(db)
    seed_programme(db, temp_c=80, chemicals="chlorine_bleach=10")
    seed_batch(db)
    rows = compat.batch_compatibility(db, "B-1", "2027-02-01")
    assert rows[0]["verdict"] == "fail"
    assert rows[0]["worst_severity"] == "critical"
    assert {v["rule"] for v in rows[0]["violations"]} == {"temperature", "chlorine"}
