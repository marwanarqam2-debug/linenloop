"""Persisted scenarios/runs, planning reports, health and export spec."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.export_spec_simulation import TABLES
from linenloop.health_simulation import simulation_checks
from linenloop.items import add_item
from linenloop.machines import add_machine
from linenloop.migrations_simulation import SIMULATION_MIGRATIONS
from linenloop.planning_reports import (
    bottleneck_ranking,
    capacity_headroom,
    planning_overview,
    scenario_comparison,
    utilisation_trend,
    whatif_summary,
)
from linenloop.plants import add_plant
from linenloop.sim_scenarios import (
    allowed_params,
    clone_scenario,
    compare_runs,
    create_scenario,
    get_run,
    get_scenario,
    list_runs,
    list_scenarios,
    run_scenario,
    set_scenario_status,
    validate_params,
)


def _seed(db: Database) -> None:
    add_plant(db, ACTOR, "NORTH", "North plant", daily_capacity_grams=2000000)
    add_machine(
        db, ACTOR, "W-1", "NORTH", "Washer 1", "washer", 120000, programs="standard,whites_hot"
    )
    add_machine(db, ACTOR, "W-2", "NORTH", "Washer 2", "washer", 120000)
    add_customer(db, ACTOR, "HTL-01", "Harbour Hotel", "hotel")
    add_item(db, ACTOR, "SHT-Q", "Queen sheet", "sheet", 200, 2400, weight_grams=500)
    add_contract(
        db,
        ACTOR,
        "C-1",
        "HTL-01",
        "2027-01-01",
        delivery_weekdays="mon,wed,fri",
        plant_code="NORTH",
    )
    set_contract_line(db, ACTOR, "C-1", "SHT-Q", 100)
    set_contract_status(db, ACTOR, "C-1", "active")


def test_validate_params_defaults_unknown_and_types() -> None:
    cleaned = validate_params("plant", {"days": 3})
    assert cleaned["days"] == 3
    assert cleaned["program"] == "standard"
    assert cleaned["load_grams"] == 50000
    assert "days" in allowed_params("plant")
    with pytest.raises(ValidationError):
        validate_params("plant", {"load_gram": 50000})  # typo refused
    with pytest.raises(ValidationError):
        validate_params("plant", {"days": True})
    with pytest.raises(ValidationError):
        validate_params("plant", {"days": "3"})
    with pytest.raises(ValidationError):
        validate_params("plant", {"days": 0})
    with pytest.raises(ValidationError):
        validate_params("plant", {"program": "bogus"})
    with pytest.raises(ValidationError):
        validate_params("profitability", {})
    with pytest.raises(ValidationError):
        validate_params("bogus", {})


def test_create_list_show_and_duplicate_refusal(db: Database) -> None:
    _seed(db)
    scenario = create_scenario(
        db,
        ACTOR,
        "SC-1",
        "Base plant",
        "plant",
        {"days": 5, "jobs_per_day": 10},
        seed=7,
        plant_code="NORTH",
    )
    assert scenario["kind"] == "plant"
    assert scenario["plant_code"] == "NORTH"
    assert scenario["seed"] == 7
    assert scenario["status"] == "active"
    assert scenario["params"]["days"] == 5
    assert scenario["params"]["load_grams"] == 50000
    assert get_scenario(db, "SC-1")["name"] == "Base plant"
    assert [row["code"] for row in list_scenarios(db, kind="plant")] == ["SC-1"]
    assert list_scenarios(db, kind="capacity") == []
    with pytest.raises(ConflictError):
        create_scenario(db, ACTOR, "SC-1", "Again", "plant", {}, plant_code="NORTH")
    with pytest.raises(ValidationError):
        create_scenario(db, ACTOR, "SC-2", "No plant", "plant", {})
    with pytest.raises(NotFoundError):
        get_scenario(db, "NOPE")


def test_run_each_kind_and_compare(db: Database) -> None:
    _seed(db)
    create_scenario(
        db,
        ACTOR,
        "SC-PLANT",
        "Plant",
        "plant",
        {"days": 5, "jobs_per_day": 10, "load_grams": 60000},
        seed=3,
        plant_code="NORTH",
    )
    run = run_scenario(db, ACTOR, "SC-PLANT", "RUN-1")
    assert run["status"] == "done"
    assert run["scenario_code"] == "SC-PLANT"
    assert run["seed"] == 3
    assert run["summary"]["jobs_offered"] == 50
    assert run["summary"]["jobs_completed"] == 50
    assert run["finished_at"] >= run["started_at"]

    create_scenario(
        db,
        ACTOR,
        "SC-CAP",
        "Capacity",
        "capacity",
        {
            "demand_grams_per_day": 3000000,
            "machine_monthly_cost_cents": 130000,
            "outsource_cents_per_kg": 10,
        },
        plant_code="NORTH",
    )
    cap_run = run_scenario(db, ACTOR, "SC-CAP", "RUN-2")
    assert cap_run["status"] == "done"
    assert cap_run["summary"]["fleet_machines"] == 2

    create_scenario(
        db,
        ACTOR,
        "SC-PROF",
        "Profit",
        "profitability",
        {"contract_code": "C-1", "wash_cents_per_kg": 100},
    )
    prof_run = run_scenario(db, ACTOR, "SC-PROF", "RUN-3")
    assert prof_run["status"] == "done"
    assert prof_run["summary"]["contract_code"] == "C-1"
    assert prof_run["summary"]["total_revenue_cents"] == 130000 * 12

    create_scenario(
        db, ACTOR, "SC-MC", "Loss", "montecarlo", {"pieces": 500, "trials": 500}, seed=5
    )
    mc_run = run_scenario(db, ACTOR, "SC-MC", "RUN-4")
    assert mc_run["status"] == "done"
    assert mc_run["summary"]["kind"] == "loss"
    # Same seed replays the same summary.
    mc_replay = run_scenario(db, ACTOR, "SC-MC", "RUN-5")
    assert mc_replay["summary"]["mean_milli"] == mc_run["summary"]["mean_milli"]
    mc_other_seed = run_scenario(db, ACTOR, "SC-MC", "RUN-6", seed=6)
    assert mc_other_seed["seed"] == 6
    assert mc_other_seed["summary"]["mean_milli"] != mc_run["summary"]["mean_milli"]

    comparison = compare_runs(db, "RUN-4", "RUN-5")
    assert comparison["scenario_a"] == "SC-MC"
    mean_row = next(row for row in comparison["metrics"] if row["metric"] == "mean_milli")
    assert mean_row["delta"] == 0
    assert mean_row["delta_bps"] == 0

    assert [row["code"] for row in list_runs(db, scenario_code="SC-MC")] == [
        "RUN-4",
        "RUN-5",
        "RUN-6",
    ]
    assert get_run(db, "RUN-1")["scenario_kind"] == "plant"


def test_clone_with_overrides_and_unknown_refused(db: Database) -> None:
    _seed(db)
    create_scenario(
        db,
        ACTOR,
        "SC-1",
        "Base",
        "plant",
        {"days": 5, "jobs_per_day": 10},
        seed=3,
        plant_code="NORTH",
    )
    clone = clone_scenario(db, ACTOR, "SC-1", "SC-2", {"jobs_per_day": 30})
    assert clone["params"]["days"] == 5
    assert clone["params"]["jobs_per_day"] == 30
    assert clone["seed"] == 3
    assert clone["plant_code"] == "NORTH"
    with pytest.raises(ValidationError):
        clone_scenario(db, ACTOR, "SC-1", "SC-3", {"bogus": 1})


def test_archived_scenario_cannot_run(db: Database) -> None:
    _seed(db)
    create_scenario(db, ACTOR, "SC-1", "Base", "montecarlo", {"trials": 10})
    set_scenario_status(db, ACTOR, "SC-1", "archived")
    with pytest.raises(StateError):
        run_scenario(db, ACTOR, "SC-1", "RUN-1")
    with pytest.raises(StateError):
        set_scenario_status(db, ACTOR, "SC-1", "archived")
    set_scenario_status(db, ACTOR, "SC-1", "active")
    assert run_scenario(db, ACTOR, "SC-1", "RUN-1")["status"] == "done"


def test_failed_run_is_recorded_not_rolled_back(db: Database) -> None:
    _seed(db)
    create_scenario(
        db, ACTOR, "SC-BAD", "Missing contract", "profitability", {"contract_code": "C-404"}
    )
    run = run_scenario(db, ACTOR, "SC-BAD", "RUN-BAD")
    assert run["status"] == "failed"
    assert "C-404" in run["summary"]["error"]
    assert [row["code"] for row in list_runs(db, status="failed")] == ["RUN-BAD"]


def test_planning_reports_over_runs_and_actuals(db: Database) -> None:
    _seed(db)
    create_scenario(
        db,
        ACTOR,
        "SC-PLANT",
        "Plant",
        "plant",
        {"days": 5, "jobs_per_day": 40, "load_grams": 60000},
        seed=3,
        plant_code="NORTH",
    )
    run_scenario(db, ACTOR, "SC-PLANT", "RUN-1")
    ranking = bottleneck_ranking(db)
    assert ranking
    assert ranking[0]["runs"] == 1
    assert ranking[0]["bottleneck_runs"] == 1
    assert ranking[0]["mean_utilisation_bps"] > 0

    comparison = scenario_comparison(db)
    assert comparison[0]["scenario_code"] == "SC-PLANT"
    assert comparison[0]["latest_run"] == "RUN-1"
    assert "throughput_milli_kg_per_day" in comparison[0]["headline"]

    headroom = capacity_headroom(db, "2027-01-01", "2027-01-31")
    north = next(row for row in headroom if row["plant_code"] == "NORTH")
    assert north["days"] == 31
    assert north["daily_capacity_grams"] == 2000000
    assert north["delivered_grams"] == 0
    assert north["utilisation_bps"] == 0
    assert north["headroom_status"] == "ok"
    assert north["active_machines"] == 2

    assert utilisation_trend(db, "2027-01-01", "2027-01-31") == []
    summary = whatif_summary(db, "NORTH", 3000000)
    assert summary["plant_code"] == "NORTH"
    assert summary["fleet_machines"] == 2
    overview = planning_overview(db, "2027-01-01", "2027-01-31")
    assert overview["plants_over_capacity"] == []
    assert overview["bottlenecks"]
    assert overview["scenarios"]


def test_health_checks_and_export_spec(db: Database) -> None:
    _seed(db)
    create_scenario(db, ACTOR, "SC-1", "Base", "montecarlo", {"trials": 10})
    run_scenario(db, ACTOR, "SC-1", "RUN-1")
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = simulation_checks(db, tables)
    assert checks
    assert all(check["status"] == "ok" for check in checks)
    assert simulation_checks(db, set()) == []

    assert set(TABLES) == {"sim_scenarios", "sim_runs"}
    for table, columns in TABLES.items():
        actual = tuple(str(row["name"]) for row in db.query(f"PRAGMA table_info({table})"))
        assert actual == columns
    # One migration, written as v25 for this round (see NOTES.md on
    # renumbering if integration order differs).
    assert len(SIMULATION_MIGRATIONS) == 1
    assert "CREATE TABLE sim_scenarios" in SIMULATION_MIGRATIONS[0][1]
    assert "CREATE TABLE sim_runs" in SIMULATION_MIGRATIONS[0][1]
