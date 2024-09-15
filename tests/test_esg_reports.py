"""Definitions, scope categorisation, inventory, reports, restatements."""

from __future__ import annotations

import pytest

from esg_seed import ACTOR, PERIOD, TOTAL_GRAMS_MILLI, definition, january_plant, january_report
from linenloop import esg_definitions, esg_inventory, esg_reports, esg_scopes
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.esg_common import compound_rate_bps, format_grams_milli, parse_scopes, path_value


def test_definition_requires_explicit_boundary_and_scopes(db: Database) -> None:
    january_plant(db)
    row = definition(db)
    assert row["plant_code"] == "NORTH" and row["scopes"] == [1, 2, 3]
    assert row["boundary_approach"] == "operational_control"
    with pytest.raises(ValidationError, match="scopes"):
        definition(db, code="ESG-X", scopes="")
    with pytest.raises(ValidationError, match="boundary"):
        esg_definitions.add_definition(db, ACTOR, "ESG-Y", "n", "f", "vibes", "ALL", "1", "m")
    with pytest.raises(NotFoundError):
        definition(db, code="ESG-Z", plant="SOUTH")
    all_plants = definition(db, code="ESG-ALL", plant="ALL")
    assert all_plants["plant_code"] == "ALL" and all_plants["plant_id"] is None
    esg_definitions.retire_definition(db, ACTOR, "ESG-ALL")
    with pytest.raises(StateError, match="already retired"):
        esg_definitions.retire_definition(db, ACTOR, "ESG-ALL")
    with pytest.raises(StateError, match="retired"):
        esg_reports.generate_report(db, ACTOR, "R-ALL", "ESG-ALL", *PERIOD)


def test_scope_mapping_validation_and_effective_dating(db: Database) -> None:
    january_plant(db)
    with pytest.raises(ConflictError, match="already applies"):
        esg_scopes.add_scope_mapping(db, ACTOR, "gas", 1, "process", "2027-01-01", "again")
    with pytest.raises(ValidationError, match="scope 1 category"):
        esg_scopes.add_scope_mapping(
            db, ACTOR, "steam", 1, "purchased_steam", "2027-01-01", "wrong scope"
        )
    with pytest.raises(ValidationError, match="scope must be"):
        esg_scopes.add_scope_mapping(db, ACTOR, "steam", 4, "process", "2027-01-01", "x")
    # Recategorising is a new effective-dated mapping, not an edit.
    esg_scopes.add_scope_mapping(
        db, ACTOR, "water", 3, "waste_generated", "2027-06-01", "effluent reclassified"
    )
    mappings = esg_scopes.list_scope_mappings(db, "water")
    assert [m["category"] for m in mappings] == ["purchased_goods", "waste_generated"]


def test_inventory_exact_totals_and_provenance(db: Database) -> None:
    january_plant(db)
    inventory = esg_inventory.preview_inventory(db, *PERIOD, "NORTH", "1,2,3")
    assert inventory["scope1_grams_milli"] == 20_000_000
    assert inventory["scope2_grams_milli"] == 8_000_000
    assert inventory["scope3_grams_milli"] == 400_000
    assert inventory["total_grams_milli"] == TOTAL_GRAMS_MILLI
    assert inventory["load_grams"] == 40_000 and inventory["batches"] == 1
    assert inventory["intensity_grams_milli_per_kg"] == 710_000
    assert inventory["complete"] is True and inventory["unfactored_kinds"] == []
    gas = next(line for line in inventory["lines"] if line["utility_kind"] == "gas")
    assert gas["factor_grams_per_unit"] == 2000
    assert gas["factor_source"] == "operator gas factor 2027"
    assert gas["factor_effective_from"] == "2027-01-01"
    # Excluding scope 3 moves its grams beside the total, not into it.
    scoped = esg_inventory.preview_inventory(db, *PERIOD, "NORTH", "1,2")
    assert scoped["total_grams_milli"] == 28_000_000
    assert scoped["excluded_grams_milli"] == 400_000


def test_unfactored_and_uncategorised_are_named_not_zeroed(db: Database) -> None:
    january_plant(db, water_factor=False, water_mapping=False)
    inventory = esg_inventory.preview_inventory(db, *PERIOD, "NORTH", "1,2,3")
    assert inventory["unfactored_kinds"] == ["water"]
    assert inventory["unfactored_quantity_milli"] == {"water": 400_000}
    assert inventory["complete"] is False
    report = january_report(db)
    assert report["unfactored"] == ["water"] and report["complete"] is False
    assert report["total_grams_milli"] == 28_000_000
    categorisation = esg_scopes.categorisation_report(db, *PERIOD, "NORTH")
    water = next(k for k in categorisation["kinds"] if k["utility_kind"] == "water")
    assert water["unfactored"] is True and water["uncategorised"] is True
    assert water["mapping_on_period_end"] is None
    assert categorisation["complete"] is False


def test_report_generation_lines_and_duplicate_period(db: Database) -> None:
    january_plant(db)
    report = january_report(db)
    assert report["status"] == "draft" and report["version"] == 1
    assert report["total_grams_milli"] == TOTAL_GRAMS_MILLI
    lines = esg_reports.report_lines(db, "RPT-2027-01")
    assert sum(int(line["grams_milli"]) for line in lines if line["included"]) == TOTAL_GRAMS_MILLI
    assert {line["scope"] for line in lines} == {1, 2, 3}
    with pytest.raises(ConflictError, match="restate it instead"):
        esg_reports.generate_report(db, ACTOR, "RPT-2", "ESG-2027", *PERIOD)
    with pytest.raises(NotFoundError):
        esg_reports.get_report(db, "NOPE")


def test_restatement_versions_and_compare(db: Database) -> None:
    january_plant(db, water_factor=False)
    first = january_report(db)
    assert first["total_grams_milli"] == 28_000_000
    from linenloop.sustainability import set_emission_factor

    set_emission_factor(db, ACTOR, "water", 1, "2027-01-01", "operator water factor 2027")
    second = esg_reports.restate_report(
        db, ACTOR, "RPT-2027-01", "RPT-2027-01-V2", "water factor supplied late"
    )
    assert second["version"] == 2 and second["status"] == "draft"
    assert second["supersedes_code"] == "RPT-2027-01"
    assert second["total_grams_milli"] == TOTAL_GRAMS_MILLI
    assert esg_reports.get_report(db, "RPT-2027-01")["status"] == "superseded"
    comparison = esg_reports.compare_reports(db, "RPT-2027-01", "RPT-2027-01-V2")
    assert comparison["deltas"]["total_grams_milli"] == 400_000
    assert comparison["deltas"]["scope3_grams_milli"] == 400_000
    assert comparison["from_unfactored_kinds"] == ["water"]
    with pytest.raises(StateError, match="not the latest version"):
        esg_reports.restate_report(db, ACTOR, "RPT-2027-01", "RPT-V3", "again")
    with pytest.raises(ValidationError, match="restatement reason"):
        esg_reports.restate_report(db, ACTOR, "RPT-2027-01-V2", "RPT-V3", "  ")


def test_exact_arithmetic_helpers() -> None:
    assert parse_scopes("3,1") == (1, 3)
    with pytest.raises(ValidationError):
        parse_scopes("1,1")
    assert format_grams_milli(28_400_000) == "28400"
    assert format_grams_milli(1_500) == "1.5"
    assert format_grams_milli(-250) == "-0.25"
    # Linear path: halfway between 1000 and 500 over 10 years.
    assert path_value(1000, 500, 2027, 2037, 2032, "linear") == 750
    assert path_value(1000, 500, 2027, 2037, 2020, "linear") == 1000
    # Compound: smallest bps rate halving in 10 years is 670 bps
    # (0.933^10 <= 0.5 < 0.9331^10 in exact fractions).
    assert compound_rate_bps(1000, 500, 10) == 670
    assert compound_rate_bps(1000, 1000, 10) == 0


def test_overview_and_monthly_trend(db: Database) -> None:
    from esg_seed import washed_batch
    from linenloop import esg_overview

    january_plant(db)
    january_report(db)
    washed_batch(
        db,
        code="B-2",
        finished_on="2027-02-15",
        pieces=20,
        gas_milli=5_000,
        energy_milli=10_000,
        water_milli=200_000,
    )
    overview = esg_overview.overview(db, "2027-01-01", "2027-02-28", "NORTH", "1,2,3")
    assert overview["total_grams_milli"] == TOTAL_GRAMS_MILLI + 14_200_000
    assert overview["scope_shares_bps"]["scope1"] == 7042
    assert overview["reports_by_status"] == {"draft": 1}
    assert overview["complete"] is True
    trend = esg_overview.monthly_trend(db, "2027-01-01", "2027-02-28", "NORTH", "1,2,3")
    assert [m["month"] for m in trend["months"]] == ["2027-01", "2027-02"]
    assert trend["months"][0]["total_grams_milli"] == TOTAL_GRAMS_MILLI
    assert trend["months"][1]["total_grams_milli"] == 14_200_000
    assert trend["total_grams_milli"] == overview["total_grams_milli"]


def test_quality_coverage_and_breakdowns(db: Database) -> None:
    from esg_seed import washed_batch
    from linenloop import esg_quality

    january_plant(db)
    coverage = esg_quality.metering_coverage(db, *PERIOD, "NORTH")
    assert coverage["batches"] == 1 and coverage["metered_batches"] == 1
    assert coverage["coverage_bps"] == 10000 and coverage["complete"] is True
    factors = esg_quality.factor_coverage(db, "2027-01-31")
    assert factors["kinds_without_factor"] == ["chemical", "steam"]
    assert factors["kinds_without_mapping"] == ["chemical", "steam"]
    gas = next(k for k in factors["kinds"] if k["utility_kind"] == "gas")
    assert gas["factor_age_days"] == 30 and gas["scope"] == 1
    assert factors["complete"] is False
    breakdown = esg_quality.plant_breakdown(db, *PERIOD, "1,2,3")
    assert breakdown["reconciled"] is True
    assert breakdown["plants"][0]["plant_code"] == "NORTH"
    assert breakdown["plants"][0]["total_grams_milli"] == TOTAL_GRAMS_MILLI
    categories = esg_quality.category_breakdown(db, *PERIOD, "NORTH", "1,2,3")
    by_category = {c["category"]: c for c in categories["categories"]}
    assert by_category["stationary_combustion"]["grams_milli"] == 20_000_000
    assert by_category["stationary_combustion"]["share_of_total_bps"] == 7042
    assert by_category["purchased_electricity"]["scope"] == 2
    # A second, unmetered batch breaks coverage and is named.
    washed_batch(
        db,
        code="B-2",
        finished_on="2027-01-20",
        pieces=10,
        gas_milli=0,
        energy_milli=0,
        water_milli=0,
    )
    coverage = esg_quality.metering_coverage(db, *PERIOD, "NORTH")
    assert coverage["unmetered_batches"] == ["B-2"]
    assert coverage["coverage_bps"] == 5000 and coverage["complete"] is False
    summary = esg_quality.quality_summary(db, *PERIOD, "NORTH")
    assert summary["complete"] is False


def test_version_history_chain(db: Database) -> None:
    january_plant(db)
    january_report(db)
    esg_reports.restate_report(db, ACTOR, "RPT-2027-01", "RPT-V2", "correction")
    esg_reports.restate_report(db, ACTOR, "RPT-V2", "RPT-V3", "second correction")
    history = esg_reports.version_history(db, "RPT-V2")
    assert [(row["code"], row["version"], row["status"]) for row in history] == [
        ("RPT-2027-01", 1, "superseded"),
        ("RPT-V2", 2, "superseded"),
        ("RPT-V3", 3, "draft"),
    ]
    definition(db, code="ESG-OTHER")
    esg_reports.generate_report(db, ACTOR, "RPT-OTHER", "ESG-OTHER", *PERIOD)
    with pytest.raises(ConflictError, match="only versions"):
        esg_reports.compare_reports(db, "RPT-V3", "RPT-OTHER")


def test_definition_scopes_exclude_and_name(db: Database) -> None:
    january_plant(db)
    definition(db, code="ESG-S12", scopes="1,2")
    report = esg_reports.generate_report(db, ACTOR, "RPT-S12", "ESG-S12", *PERIOD)
    assert report["total_grams_milli"] == 28_000_000
    assert report["excluded_grams_milli"] == 400_000
    assert report["scope3_grams_milli"] == 400_000
    lines = esg_reports.report_lines(db, "RPT-S12")
    scope3 = [line for line in lines if line["scope"] == 3]
    assert scope3 and scope3[0]["included"] == 0


def test_stale_factors_and_definition_summary(db: Database) -> None:
    from linenloop import esg_quality

    january_plant(db)
    january_report(db)
    stale = esg_quality.stale_factors(db, "2027-03-01", 30)
    assert {k["utility_kind"] for k in stale["stale_kinds"]} == {"gas", "energy", "water"}
    assert stale["kinds_without_factor"] == ["chemical", "steam"]
    assert stale["complete"] is False
    fresh = esg_quality.stale_factors(db, "2027-01-20", 30)
    assert fresh["stale_kinds"] == []
    summary = esg_definitions.definition_summary(db, "ESG-2027")
    assert summary["reports_by_status"] == {"draft": 1}
    assert summary["plant_code"] == "NORTH"
    assert summary["open_findings"] == 0
    assert summary["active_disclosure_items"] == 0


def test_target_milestones(db: Database) -> None:
    from linenloop import esg_overview, esg_targets

    esg_targets.add_target(
        db,
        ACTOR,
        "SBT-1",
        "Halve",
        "1,2",
        2027,
        1_000_000_000,
        "assured",
        2037,
        5000,
        "linear",
        "ALL",
    )
    esg_targets.record_progress(db, ACTOR, "SBT-1", 2028, 940_000_000, "metered", "ALL")
    milestones = esg_overview.target_milestones(db)
    assert len(milestones) == 1
    milestone = milestones[0]
    assert milestone["milestone_year"] == 2032
    assert milestone["milestone_grams_milli"] == 750_000_000
    assert milestone["latest_year"] == 2028
    assert milestone["latest_on_track"] is True
