"""Science-based targets: base year, pathway, progress, required rate."""

from __future__ import annotations

import pytest

from esg_seed import ACTOR, january_plant
from linenloop import esg_targets
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError


def _explicit_target(db: Database, pathway: str = "linear") -> None:
    esg_targets.add_target(
        db,
        ACTOR,
        "SBT-2037",
        "Halve scope 1+2 by 2037",
        "1,2",
        2027,
        1_000_000_000,
        "assured 2027 inventory",
        2037,
        5000,
        pathway,
        "ALL",
    )


def test_explicit_base_target_arithmetic(db: Database) -> None:
    _explicit_target(db)
    target = esg_targets.get_target(db, "SBT-2037")
    assert target["base_grams_milli"] == 1_000_000_000
    assert target["target_grams_milli"] == 500_000_000
    assert target["scopes"] == [1, 2]
    path = esg_targets.target_path(db, "SBT-2037")
    by_year = {row["year"]: row["path_grams_milli"] for row in path["years"]}
    assert by_year[2027] == 1_000_000_000
    assert by_year[2032] == 750_000_000
    assert by_year[2037] == 500_000_000
    required = esg_targets.required_reduction(db, "SBT-2037")
    assert required["linear_grams_milli_per_year_rounded"] == 50_000_000
    assert required["compound_rate_bps"] == 670


def test_compound_pathway_values(db: Database) -> None:
    _explicit_target(db, pathway="compound")
    path = esg_targets.target_path(db, "SBT-2037")
    by_year = {row["year"]: row["path_grams_milli"] for row in path["years"]}
    # 670 bps compound: 1e9 x 0.933^5 = 706,981,775, exact
    # fraction rounded once; endpoint clamps to the target figure.
    assert by_year[2032] == 706_981_775
    assert by_year[2037] == 500_000_000


def test_progress_on_and_off_track(db: Database) -> None:
    _explicit_target(db)
    progress = esg_targets.record_progress(
        db, ACTOR, "SBT-2037", 2028, 940_000_000, "metered 2028", "ALL"
    )
    year = progress["years"][0]
    assert year["path_grams_milli"] == 950_000_000
    assert year["variance_grams_milli"] == -10_000_000
    assert year["on_track"] is True
    assert year["reduction_vs_base_bps"] == 600
    assert progress["latest_on_track"] is True
    progress = esg_targets.record_progress(
        db, ACTOR, "SBT-2037", 2029, 960_000_000, "metered 2029", "ALL"
    )
    assert progress["years"][1]["on_track"] is False
    assert progress["latest_on_track"] is False
    assert progress["required_from_latest_bps"] is not None
    with pytest.raises(ConflictError, match="already has progress"):
        esg_targets.record_progress(db, ACTOR, "SBT-2037", 2029, 1, "again", "ALL")
    with pytest.raises(ValidationError, match="outside"):
        esg_targets.record_progress(db, ACTOR, "SBT-2037", 2040, 1, "late", "ALL")


def test_computed_base_year_from_records(db: Database) -> None:
    january_plant(db)
    target = esg_targets.add_target(
        db,
        ACTOR,
        "SBT-COMPUTED",
        "Computed base",
        "1,2,3",
        2027,
        None,
        "computed from recorded January batch; rest of 2027 empty",
        2032,
        2500,
        "linear",
        "NORTH",
    )
    # Only January has batches in 2027: base is the January total.
    assert target["base_grams_milli"] == 28_400_000
    assert target["target_grams_milli"] == 21_300_000


def test_computed_base_refuses_incomplete_inventory(db: Database) -> None:
    january_plant(db, water_factor=False)
    with pytest.raises(ConflictError, match="incomplete"):
        esg_targets.add_target(
            db,
            ACTOR,
            "SBT-X",
            "x",
            "1,2,3",
            2027,
            None,
            "computed",
            2032,
            2500,
            "linear",
            "NORTH",
        )
    with pytest.raises(ConflictError, match="no finished batches"):
        esg_targets.add_target(
            db,
            ACTOR,
            "SBT-Y",
            "y",
            "1,2,3",
            2026,
            None,
            "computed",
            2032,
            2500,
            "linear",
            "NORTH",
        )


def test_target_validation_and_float_refusal(db: Database) -> None:
    with pytest.raises(ValidationError, match="target year"):
        esg_targets.add_target(
            db,
            ACTOR,
            "SBT-Z",
            "z",
            "1",
            2037,
            1000,
            "src",
            2027,
            5000,
            "linear",
            "ALL",
        )
    with pytest.raises(ValidationError, match="integer milli-grams"):
        esg_targets.add_target(
            db,
            ACTOR,
            "SBT-Z",
            "z",
            "1",
            2027,
            1000.5,
            "src",
            2037,
            5000,  # type: ignore[arg-type]
            "linear",
            "ALL",
        )
    with pytest.raises(ValidationError, match="base source"):
        esg_targets.add_target(
            db,
            ACTOR,
            "SBT-Z",
            "z",
            "1",
            2027,
            1000,
            " ",
            2037,
            5000,
            "linear",
            "ALL",
        )
    _explicit_target(db)
    esg_targets.retire_target(db, ACTOR, "SBT-2037")
    assert esg_targets.list_targets(db, status="retired")[0]["code"] == "SBT-2037"


def test_progress_computed_from_records(db: Database) -> None:
    january_plant(db)
    esg_targets.add_target(
        db,
        ACTOR,
        "SBT-C",
        "Computed",
        "1,2,3",
        2027,
        None,
        "computed from records",
        2032,
        2500,
        "linear",
        "NORTH",
    )
    progress = esg_targets.record_progress(
        db, ACTOR, "SBT-C", 2027, None, "computed from records", "NORTH"
    )
    year = progress["years"][0]
    assert year["actual_grams_milli"] == 28_400_000
    assert year["path_grams_milli"] == 28_400_000
    assert year["on_track"] is True
    assert year["reduction_vs_base_bps"] == 0


def test_required_reduction_exact_fraction(db: Database) -> None:
    # Base 100, target 67 over 3 years: linear 11/year exactly,
    # compound smallest bps rate checked against exact fractions.
    esg_targets.add_target(
        db,
        ACTOR,
        "SBT-F",
        "Fraction",
        "1",
        2027,
        100,
        "src",
        2030,
        3300,
        "compound",
        "ALL",
    )
    required = esg_targets.required_reduction(db, "SBT-F")
    assert required["target_grams_milli"] == 67
    assert required["linear_grams_milli_per_year_numerator"] == 11
    assert required["linear_grams_milli_per_year_denominator"] == 1
    from fractions import Fraction

    rate = required["compound_rate_bps"]
    assert Fraction(100) * Fraction(10000 - rate, 10000) ** 3 <= 67
    assert Fraction(100) * Fraction(10000 - rate + 1, 10000) ** 3 > 67


def test_path_values_monotone_and_bounded() -> None:
    from linenloop.esg_common import path_value

    for pathway in ("linear", "compound"):
        values = [
            path_value(1_000_000, 250_000, 2027, 2037, year, pathway) for year in range(2027, 2038)
        ]
        assert values[0] == 1_000_000 and values[-1] == 250_000
        assert all(a >= b for a, b in __import__("itertools").pairwise(values))
        assert all(250_000 <= value <= 1_000_000 for value in values)
