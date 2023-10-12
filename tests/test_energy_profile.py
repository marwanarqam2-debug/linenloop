"""Load profiles, forecast replay, reports and summary aggregates."""

from __future__ import annotations

from datetime import datetime

import pytest

from conftest import ACTOR, Cli, make_plant
from linenloop import demand_response as dr
from linenloop import energy_reports, load_profile
from linenloop import heat_recovery as hr
from linenloop.db import Database
from linenloop.errors import NotFoundError, ValidationError
from linenloop.telemetry import add_meter, record_reading


def seed_meter(db: Database) -> None:
    make_plant(db)
    add_meter(db, ACTOR, "E-1", "energy", plant_code="NORTH")
    readings = [
        ("2027-01-04T00:00", 0),
        ("2027-01-04T06:00", 60000),
        ("2027-01-04T12:00", 180000),
        ("2027-01-05T00:00", 240000),
        ("2027-01-11T00:00", 240000),
        ("2027-01-11T06:00", 300000),
        ("2027-01-11T12:00", 420000),
        ("2027-01-12T00:00", 480000),
    ]
    for at, cumulative in readings:
        record_reading(db, ACTOR, "E-1", at, cumulative)


def test_hourly_buckets_split_and_conserve() -> None:
    intervals = [(datetime(2027, 1, 4, 5, 30), 90, 90000)]
    buckets = load_profile.hourly_buckets(intervals)
    assert buckets == {(0, 5): 30000, (0, 6): 60000}
    assert sum(buckets.values()) == 90000


def test_profile_report_exact(db: Database) -> None:
    seed_meter(db)
    report = load_profile.profile_report(db, "E-1", "2027-01-04T00:00", "2027-01-12T00:00")
    assert report["consumption_milli_kwh"] == 480000
    assert report["peak_milli_kw"] == 20000 and report["average_milli_kw"] == 2500
    assert report["load_factor_bps"] == 1250
    assert report["night_share_bps"] == 2916
    assert report["peak_bucket"] == {"weekday": "mon", "hour": 6, "milli_kwh": 40000}
    assert sum(row["milli_kwh"] for row in report["by_hour"]) == 480000


def test_forecast_replays_shape(db: Database) -> None:
    seed_meter(db)
    forecast = load_profile.forecast_week(
        db, "E-1", "2027-01-04T00:00", "2027-01-12T00:00", weeks=2
    )
    assert forecast["weekly_milli_kwh"] == 480000
    assert forecast["forecast_milli_kwh"] == 960000
    assert forecast["basis"] == "historical shape replay"
    with pytest.raises(NotFoundError):
        load_profile.profile_report(db, "E-1", "2026-01-01T00:00", "2026-01-02T00:00")


def test_energy_summary_and_savings(db: Database) -> None:
    summary = energy_reports.energy_summary(db)
    assert summary["tariffs_active"] == 0 and summary["shift_savings_cents"] == 0
    assert summary["abatement_kg_per_year"] == 0
    savings = energy_reports.savings_report(db, "2027-01-01", "2027-12-31")
    assert savings["shift_savings_cents"] == 0
    assert savings["freshwater_saved_litres"] == 0


def test_plant_energy_report(db: Database) -> None:
    make_plant(db)
    hr.add_exchanger(db, ACTOR, "HX-1", "Plate", plant_code="NORTH")
    report = energy_reports.plant_energy_report(db, "NORTH")
    assert report["heat_exchangers"] == 1 and report["tariffs"] == 0
    assert report["dr_net_cents"] == 0
    with pytest.raises(NotFoundError):
        energy_reports.plant_energy_report(db, "NOPE")


def test_rank_exchangers_and_plant_performance(db: Database) -> None:
    make_plant(db)
    hr.add_exchanger(
        db,
        ACTOR,
        "HX-1",
        "Plate",
        effectiveness_bps=7000,
        capex_cents=1200000,
        annual_opex_cents=20000,
        plant_code="NORTH",
    )
    hr.add_exchanger(db, ACTOR, "HX-2", "Unassessed", plant_code="NORTH")
    hr.assess_recovery(db, ACTOR, "HR-1", "HX-1", 10000, 8000, 600, 150)
    ranked = hr.rank_exchangers(db)
    assert ranked[0]["code"] == "HX-1" and ranked[0]["best_payback_months"] == 24
    assert ranked[1]["code"] == "HX-2" and ranked[1]["runs"] == 0
    dr.create_event(
        db,
        ACTOR,
        "DR-1",
        "2027-01-04T17:00",
        "2027-01-04T19:00",
        50000,
        50000,
        80000,
        plant_code="NORTH",
    )
    dr.set_event_status(db, ACTOR, "DR-1", "notified")
    dr.set_event_status(db, ACTOR, "DR-1", "active")
    dr.settle_event(db, ACTOR, "DR-1", 300000, 180000)
    performance = dr.plant_performance(db)
    assert performance == [
        {
            "plant_code": "NORTH",
            "settled_events": 1,
            "curtailed_milli_kwh": 120000,
            "net_cents": 5000,
            "average_performance_bps": 12000,
        }
    ]


def test_profile_cli(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.ok("meter", "add", "--code", "E-1", "--kind", "energy", "--plant", "NORTH")
    for at, cumulative in (
        ("2027-01-04T00:00", "0"),
        ("2027-01-04T06:00", "60000"),
        ("2027-01-05T00:00", "200000"),
    ):
        cli.ok("meter", "reading", "E-1", "--at", at, "--cumulative-milli", cumulative)
    cli.ok(
        "energy",
        "profile",
        "--meter",
        "E-1",
        "--start",
        "2027-01-04T00:00",
        "--end",
        "2027-01-05T00:00",
    )
    cli.ok(
        "energy",
        "forecast",
        "--meter",
        "E-1",
        "--start",
        "2027-01-04T00:00",
        "--end",
        "2027-01-05T00:00",
        "--weeks",
        "4",
    )
    cli.ok("energy", "plant-report", "--plant", "NORTH")
    cli.ok("energy", "dr-capacity")
    cli.ok("energy", "measure-categories")
    assert (
        cli(
            "energy",
            "profile",
            "--meter",
            "NOPE",
            "--start",
            "2027-01-04T00:00",
            "--end",
            "2027-01-05T00:00",
        )
        == 2
    )


def test_top_hours_and_coincident_share(db: Database) -> None:
    seed_meter(db)
    report = load_profile.profile_report(db, "E-1", "2027-01-04T00:00", "2027-01-12T00:00")
    top = load_profile.top_hours(report, 1)
    assert top[0]["hour"] == 6 and top[0]["milli_kwh"] == 40000
    assert load_profile.coincident_share_bps(report, 0, 6) == 833
    assert load_profile.coincident_share_bps(report, 2, 6) == 0


def test_audit_clean_then_findings(db: Database) -> None:
    from linenloop import energy_audit, tariffs

    assert energy_audit.audit(db)["clean"]
    tariffs.create_tariff(db, ACTOR, "PART")
    tariffs.add_band(db, ACTOR, "PART", "day", "daily", "06:00", "22:00", 20000)
    result = energy_audit.audit(db)
    assert not result["clean"] and result["counts"]["warn"] == 1
    assert result["findings"][0]["area"] == "tariff"
    assert result["findings"][0]["value"] == 7 * 480


def test_batch_energy_costs_empty(db: Database) -> None:
    from linenloop import energy_audit

    assert energy_audit.batch_energy_costs(db, "2027-01-01", "2027-01-31") == []


def test_audit_cli(cli: Cli) -> None:
    cli.ok("energy", "audit")
    cli.ok("energy", "tariff-add", "--code", "PART")
    cli.ok(
        "energy",
        "tariff-band",
        "PART",
        "--name",
        "day",
        "--start",
        "06:00",
        "--end",
        "22:00",
        "--millicents",
        "20000",
    )
    assert cli("energy", "audit") == 1
    cli.ok("energy", "batch-costs", "--period-start", "2027-01-01", "--period-end", "2027-01-31")


def test_scenario_rollup(db: Database) -> None:
    from linenloop import energy_scenarios, load_shifting, tariffs, water_reuse

    tariffs.create_tariff(db, ACTOR, "TOU", demand_millicents_per_kw=1200000)
    for name, start, end, price in (
        ("night", "00:00", "06:00", 8000),
        ("day", "06:00", "22:00", 20000),
        ("late", "22:00", "24:00", 8000),
    ):
        tariffs.add_band(db, ACTOR, "TOU", name, "daily", start, end, price)
    load_shifting.plan_shift(
        db,
        ACTOR,
        "SP-1",
        "TOU",
        "2027-01-04",
        "W1=00:00,12:00,60,100000,08:00;W2=00:00,12:00,60,100000,09:00",
    )
    water_reuse.add_tank(db, ACTOR, "TK-1", "Tank", 5000, 8000, 200000, treatment_removal_bps=5000)
    water_reuse.run_reuse_simulation(db, ACTOR, "WR-1", "TK-1", 5, 4000, 3000, 100000)
    result = energy_scenarios.scenario(db, shift_plan_codes="SP-1", water_run_codes="WR-1")
    # Shift: 2400/day x 300 = 720,000. Water: 15,000L/5d -> 900,000L/yr
    # at 3 millicents/L = 2,700 cents.
    assert result["by_area_cents"] == {"load_shift": 720000, "water_reuse": 2700}
    assert result["total_annual_cents"] == 722700
    compared = energy_scenarios.compare_scenarios(db, result, result)
    assert compared["difference_cents"] == 0
    with pytest.raises(ValidationError):
        energy_scenarios.scenario(db)


def test_scenario_cli(cli: Cli) -> None:
    assert cli("energy", "scenario") == 2  # no runs named
