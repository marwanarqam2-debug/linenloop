"""Demand response settlement and abatement curves, exact money."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_plant
from linenloop import abatement as ab
from linenloop import demand_response as dr
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, ValidationError
from linenloop.telemetry import add_meter, record_reading


def test_settlement_over_delivery_capped() -> None:
    result = dr.settlement(50000, 120, 300000, 180000, 50000, 80000)
    assert result["committed_milli_kwh"] == 100000
    assert result["curtailed_milli_kwh"] == 120000
    assert result["paid_milli_kwh"] == 100000  # incentive caps at commitment
    assert result["performance_bps"] == 12000
    assert result["incentive_cents"] == 5000 and result["net_cents"] == 5000


def test_settlement_shortfall_penalty() -> None:
    result = dr.settlement(50000, 120, 300000, 290000, 50000, 80000)
    assert result["curtailed_milli_kwh"] == 10000
    assert result["shortfall_milli_kwh"] == 90000
    assert result["performance_bps"] == 1000
    assert result["incentive_cents"] == 500 and result["penalty_cents"] == 7200
    assert result["net_cents"] == -6700  # payable, not floored at zero


def test_settlement_no_curtailment() -> None:
    result = dr.settlement(50000, 60, 100000, 150000, 50000, 80000)
    assert result["curtailed_milli_kwh"] == 0 and result["performance_bps"] == 0
    assert result["net_cents"] == -4000


@pytest.mark.parametrize(
    "args",
    [(0, 60, 0, 0, 1, 1), (1000, 0, 0, 0, 1, 1), (1000, 60, -1, 0, 1, 1), (1000, 60, 0, 0, -1, 1)],
)
def test_settlement_rejects(args: tuple[int, ...]) -> None:
    with pytest.raises(ValidationError):
        dr.settlement(*args)  # type: ignore[arg-type]


def make_event(db: Database, code: str = "DR-1", **kwargs: object) -> None:
    dr.create_event(
        db, ACTOR, code, "2027-01-04T17:00", "2027-01-04T19:00", 50000, 50000, 80000, **kwargs
    )  # type: ignore[arg-type]


def activate(db: Database, code: str = "DR-1") -> None:
    dr.set_event_status(db, ACTOR, code, "notified")
    dr.set_event_status(db, ACTOR, code, "active")


def test_event_lifecycle_and_settle(db: Database) -> None:
    make_plant(db)
    make_event(db, plant_code="NORTH")
    with pytest.raises(ConflictError, match="not active"):
        dr.settle_event(db, ACTOR, "DR-1", 300000, 180000)
    activate(db)
    settled = dr.settle_event(db, ACTOR, "DR-1", 300000, 180000)
    assert settled["status"] == "settled" and settled["net_cents"] == 5000
    assert settled["performance_bps"] == 12000 and settled["settled_at"]
    with pytest.raises(ConflictError):
        dr.settle_event(db, ACTOR, "DR-1", 300000, 180000)
    assert [e["code"] for e in dr.list_events(db, status="settled")] == ["DR-1"]


def test_event_cancel_and_bad_window(db: Database) -> None:
    make_event(db)
    assert dr.set_event_status(db, ACTOR, "DR-1", "cancelled")["status"] == "cancelled"
    with pytest.raises(ValidationError):
        dr.create_event(
            db, ACTOR, "DR-2", "2027-01-04T19:00", "2027-01-04T17:00", 50000, 50000, 80000
        )


def seed_meter_history(db: Database) -> None:
    make_plant(db)
    add_meter(db, ACTOR, "E-1", "energy", plant_code="NORTH")
    # Same 17:00-19:00 window on three prior days: 200, 220, 240 kWh,
    # then the event day itself at 180 kWh actual.
    readings = [
        ("2027-01-01T17:00", 0),
        ("2027-01-01T19:00", 200000),
        ("2027-01-02T17:00", 200000),
        ("2027-01-02T19:00", 420000),
        ("2027-01-03T17:00", 420000),
        ("2027-01-03T19:00", 660000),
        ("2027-01-04T17:00", 660000),
        ("2027-01-04T19:00", 840000),
    ]
    for at, cumulative in readings:
        record_reading(db, ACTOR, "E-1", at, cumulative)


def test_baseline_from_meter(db: Database) -> None:
    seed_meter_history(db)
    result = dr.baseline_from_meter(
        db, "E-1", "2027-01-04T17:00", "2027-01-04T19:00", prior_days=3, minimum_days=3
    )
    assert result["daily_milli_kwh"] == [240000, 220000, 200000]
    assert result["baseline_milli_kwh"] == 220000 and result["days_used"] == 3
    with pytest.raises(NotFoundError):
        dr.baseline_from_meter(
            db, "E-1", "2027-01-04T17:00", "2027-01-04T19:00", prior_days=7, minimum_days=7
        )


def test_settle_from_meter(db: Database) -> None:
    seed_meter_history(db)
    make_event(db, meter_code="E-1")
    activate(db)
    settled = dr.settle_event(db, ACTOR, "DR-1", baseline_days=3)
    # Baseline 220 kWh, actual 180, curtailed 40 of 100 committed.
    assert settled["baseline_milli_kwh"] == 220000
    assert settled["actual_milli_kwh"] == 180000
    assert settled["performance_bps"] == 4000
    assert settled["incentive_cents"] == 2000 and settled["penalty_cents"] == 4800
    assert settled["net_cents"] == -2800


def test_settle_without_meter_or_numbers(db: Database) -> None:
    make_event(db)
    activate(db)
    with pytest.raises(ValidationError, match="attach a meter"):
        dr.settle_event(db, ACTOR, "DR-1")


def test_event_report(db: Database) -> None:
    make_event(db)
    activate(db)
    dr.settle_event(db, ACTOR, "DR-1", 300000, 180000)
    make_event(db, "DR-2")
    activate(db, "DR-2")
    dr.settle_event(db, ACTOR, "DR-2", 300000, 290000)
    report = dr.event_report(db, "2027-01-01", "2027-01-31")
    assert report["settled_events"] == 2
    assert report["bands"] == {"full": 1, "partial": 0, "failed": 1}
    assert report["net_cents"] == 5000 - 6700
    assert report["curtailed_milli_kwh"] == 130000


def test_capital_recovery_exact() -> None:
    assert ab.capital_recovery_cents(1000000, 10, 0) == 100000
    assert ab.capital_recovery_cents(1000000, 10, 800) == 149029
    assert ab.capital_recovery_cents(0, 10, 800) == 0
    with pytest.raises(ValidationError):
        ab.capital_recovery_cents(1000, 0, 800)


def test_cents_per_tonne_signed() -> None:
    assert ab.cents_per_tonne(-375485, 20000) == -18774
    assert ab.cents_per_tonne(243659, 50000) == 4873
    with pytest.raises(ValidationError):
        ab.cents_per_tonne(100, 0)


def seed_measures(db: Database) -> None:
    ab.add_measure(
        db,
        ACTOR,
        "M1",
        "Heat recovery",
        "heat_recovery",
        500000,
        10,
        20000,
        energy_saved_milli_kwh_per_year=30000000,
    )
    ab.add_measure(
        db, ACTOR, "M2", "Insulation", "insulation", 2000000, 15, 50000, annual_opex_cents=10000
    )
    ab.add_measure(db, ACTOR, "M3", "Lighting", "lighting", 100000, 5, 5000, annual_opex_cents=5000)


def test_curve_ranking_and_marginal(db: Database) -> None:
    seed_measures(db)
    curve = ab.run_curve(db, ACTOR, "AC-1", 800, 15000, 60000)
    assert [(line["measure_code"], line["cents_per_tonne"]) for line in curve["lines"]] == [
        ("M1", -18774),
        ("M2", 4873),
        ("M3", 6009),
    ]
    assert [line["cumulative_kg"] for line in curve["lines"]] == [20000, 70000, 75000]
    assert curve["total_abatement_kg"] == 75000 and curve["negative_cost_kg"] == 20000
    assert curve["selected_kg"] == 70000 and curve["selected_capex_cents"] == 2500000
    assert curve["marginal_cents_per_tonne"] == 4873 and curve["target_reached"] == 1
    assert [line["selected"] for line in curve["lines"]] == [1, 1, 0]


def test_curve_target_missed_and_no_target(db: Database) -> None:
    seed_measures(db)
    missed = ab.run_curve(db, ACTOR, "AC-1", 800, 15000, 999999)
    assert missed["target_reached"] == 0 and missed["selected_kg"] == 75000
    plain = ab.run_curve(db, ACTOR, "AC-2", 800, 15000)
    assert plain["selected_kg"] == 0 and plain["marginal_cents_per_tonne"] is None
    assert len(ab.list_curve_runs(db)) == 2


def test_curve_excludes_rejected(db: Database) -> None:
    seed_measures(db)
    ab.set_measure_status(db, ACTOR, "M3", "rejected")
    curve = ab.run_curve(db, ACTOR, "AC-1", 800, 15000)
    assert curve["measures_n"] == 2 and curve["total_abatement_kg"] == 70000
    with pytest.raises(ConflictError, match="no abatement measures"):
        ab.run_curve(db, ACTOR, "AC-2", 800, 15000, include_statuses=("implemented",))


def test_measure_lifecycle_and_validation(db: Database) -> None:
    seed_measures(db)
    ab.set_measure_status(db, ACTOR, "M1", "approved")
    assert ab.set_measure_status(db, ACTOR, "M1", "implemented")["status"] == "implemented"
    assert [m["code"] for m in ab.list_measures(db, status="proposed")] == ["M2", "M3"]
    with pytest.raises(ValidationError):
        ab.add_measure(db, ACTOR, "M9", "Bad", "magic", 100, 5, 100)
    with pytest.raises(ValidationError):
        ab.add_measure(db, ACTOR, "M9", "Bad", "other", 100, 5, 0)
    with pytest.raises(ValidationError):
        ab.run_curve(db, ACTOR, "AC-9", 800, 15000, target_kg=0)


def test_build_curve_pure_ordering() -> None:
    rows = [
        {
            "code": "B",
            "id": 2,
            "capex_cents": 0,
            "lifetime_years": 10,
            "annual_opex_cents": 10000,
            "energy_saved_milli_kwh_per_year": 0,
            "abatement_kg_per_year": 10000,
        },
        {
            "code": "A",
            "id": 1,
            "capex_cents": 0,
            "lifetime_years": 10,
            "annual_opex_cents": 5000,
            "energy_saved_milli_kwh_per_year": 0,
            "abatement_kg_per_year": 10000,
        },
    ]
    curve = ab.build_curve(rows, 0, 15000, 15000)
    assert [line["measure_code"] for line in curve["lines"]] == ["A", "B"]
    assert curve["marginal_cents_per_tonne"] == 1000


def test_overlap_and_committed_capacity(db: Database) -> None:
    make_plant(db)
    make_event(db, plant_code="NORTH")
    overlaps = dr.overlapping_events(db, "NORTH", "2027-01-04T18:00", "2027-01-04T20:00")
    assert [event["code"] for event in overlaps] == ["DR-1"]
    assert dr.overlapping_events(db, "NORTH", "2027-01-04T19:00", "2027-01-04T21:00") == []
    capacity = dr.committed_capacity(db, "NORTH")
    assert capacity["total_committed_milli_kw"] == 50000
    assert dr.capped_baseline(300000, 250000) == 250000
    assert dr.capped_baseline(200000, 250000) == 200000


def test_budget_portfolio_beats_greedy(db: Database) -> None:
    seed_measures(db)
    portfolio = ab.budget_portfolio(ab.list_measures(db), 600000, 800, 15000)
    assert portfolio["measure_codes"] == ["M1", "M3"]
    assert portfolio["abatement_kg"] == 25000 and portfolio["capex_cents"] == 600000
    empty = ab.budget_portfolio(ab.list_measures(db), 0, 800, 15000)
    assert empty["abatement_kg"] == 0 and empty["measure_codes"] == []


def test_measures_below_price_and_categories(db: Database) -> None:
    seed_measures(db)
    below = ab.measures_below_price(ab.list_measures(db), 5000, 800, 15000)
    assert below["measure_codes"] == ["M1", "M2"] and below["abatement_kg"] == 70000
    categories = ab.category_summary(db)
    assert sum(int(row["abatement_kg"]) for row in categories) == 75000


def test_adjusted_baseline_capped() -> None:
    assert dr.adjusted_baseline(220000, 100000) == 264000  # +20% cap
    assert dr.adjusted_baseline(220000, -100000) == 176000
    assert dr.adjusted_baseline(220000, 10000) == 230000


def test_interaction_adjusted() -> None:
    rows = [
        {"code": "A", "category": "insulation", "abatement_kg_per_year": 10000},
        {"code": "B", "category": "insulation", "abatement_kg_per_year": 10000},
        {"code": "C", "category": "motor", "abatement_kg_per_year": 10000},
    ]
    adjusted = ab.interaction_adjusted(rows, 2500)
    assert [(row["code"], row["abatement_kg_per_year"]) for row in adjusted] == [
        ("A", 10000),
        ("B", 7500),
        ("C", 10000),
    ]
