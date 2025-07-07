"""Smart-plant predictive maintenance models, assessments, work orders."""

from __future__ import annotations

import pytest

from linenloop import (
    smartplant_ingest,
    smartplant_maintenance,
    smartplant_predict,
    smartplant_workorders,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError
from smartplant_seed import ACTOR, seeded, sensors


def _trend_model(db: Database) -> None:
    smartplant_maintenance.add_model(
        db,
        ACTOR,
        "VIB-TREND",
        "D-1",
        "Bearing wear trend",
        "trend",
        sensor_code="VIB-1",
        threshold_milli=8_000,
        window_samples=5,
        warn_remaining_hours=168,
        estimated_cost_cents=45_000,
    )


def _run_hours_model(db: Database) -> None:
    smartplant_maintenance.add_model(
        db,
        ACTOR,
        "DRY-SVC",
        "D-1",
        "Dryer service interval",
        "run_hours",
        sensor_code="RUN-1",
        rated_life_hours=5_000,
        service_interval_hours=500,
        warn_remaining_hours=100,
        last_service_value_milli=600_000,
        estimated_cost_cents=30_000,
    )


def test_trend_model_exact_projection(db: Database) -> None:
    seeded(db)
    _trend_model(db)
    result = smartplant_predict.remaining_life(db, "VIB-TREND")
    assert result["current_value_milli"] == 6_000 and result["sample_count"] == 5
    assert result["slope_milli_per_day"] == 500
    assert result["remaining_hours"] == 96
    assert result["predicted_crossing_at"] == "2027-03-09T00:00:00"
    assert result["risk_band"] == "due" and result["needs_attention"] is True


def test_trend_moving_away_and_already_breached(db: Database) -> None:
    sensors(db)
    for day, value in enumerate((6_000, 5_500, 5_000), start=1):
        smartplant_ingest.add_reading(db, ACTOR, "VIB-1", f"2027-03-0{day}T00:00:00", value)
    smartplant_maintenance.add_model(
        db,
        ACTOR,
        "VIB-T",
        "D-1",
        "trend",
        "trend",
        sensor_code="VIB-1",
        threshold_milli=8_000,
        window_samples=3,
        warn_remaining_hours=168,
    )
    result = smartplant_predict.remaining_life(db, "VIB-T")
    assert result["slope_milli_per_day"] == -500 and result["risk_band"] == "ok"
    assert result["remaining_hours"] is None
    smartplant_ingest.add_reading(db, ACTOR, "VIB-1", "2027-03-04T00:00:00", 8_500)
    result = smartplant_predict.remaining_life(db, "VIB-T")
    assert result["risk_band"] == "overdue" and result["remaining_hours"] == 0
    assert result["predicted_crossing_at"] == "2027-03-04T00:00:00"


def test_threshold_model_bands(db: Database) -> None:
    seeded(db)
    smartplant_maintenance.add_model(
        db,
        ACTOR,
        "TEMP-LIM",
        "W-1",
        "Bath limit",
        "threshold",
        sensor_code="TEMP-1",
        threshold_milli=90_000,
    )
    # Latest 66000, span 90000: distance 24000 is outside the watch tenth.
    assert smartplant_predict.remaining_life(db, "TEMP-LIM")["risk_band"] == "ok"
    smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-01T04:00:00", 85_000)
    assert smartplant_predict.remaining_life(db, "TEMP-LIM")["risk_band"] == "watch"
    smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-01T05:00:00", 91_000)
    assert smartplant_predict.remaining_life(db, "TEMP-LIM")["risk_band"] == "due"
    smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-01T06:00:00", 105_000)
    assert smartplant_predict.remaining_life(db, "TEMP-LIM")["risk_band"] == "overdue"


def test_run_hours_model_exact_remaining(db: Database) -> None:
    seeded(db)
    _run_hours_model(db)
    result = smartplant_predict.remaining_life(db, "DRY-SVC")
    assert result["current_value_milli"] == 1_010_000
    assert result["remaining_milli_hours"] == 90_000
    assert result["remaining_hours"] == 90 and result["risk_band"] == "due"
    assert result["life_remaining_hours"] == 3_990
    # Past the interval the estimate goes negative, exactly.
    smartplant_ingest.add_reading(db, ACTOR, "RUN-1", "2027-03-03T00:00:00", 1_125_500)
    result = smartplant_predict.remaining_life(db, "DRY-SVC")
    assert result["remaining_milli_hours"] == -25_500
    assert result["remaining_hours"] == -26 and result["risk_band"] == "overdue"


def test_model_definition_boundaries(db: Database) -> None:
    seeded(db)
    with pytest.raises(ValidationError, match="needs a sensor"):
        smartplant_maintenance.add_model(db, ACTOR, "M1", "D-1", "x", "trend")
    with pytest.raises(ValidationError, match="window of at least 3"):
        smartplant_maintenance.add_model(
            db,
            ACTOR,
            "M1",
            "D-1",
            "x",
            "trend",
            sensor_code="VIB-1",
            threshold_milli=8_000,
            window_samples=2,
            warn_remaining_hours=10,
        )
    with pytest.raises(ValidationError, match="run_hours sensor"):
        smartplant_maintenance.add_model(
            db,
            ACTOR,
            "M1",
            "D-1",
            "x",
            "run_hours",
            sensor_code="VIB-1",
            service_interval_hours=500,
        )
    with pytest.raises(ValidationError, match="watches machine"):
        smartplant_maintenance.add_model(
            db, ACTOR, "M1", "W-1", "x", "threshold", sensor_code="VIB-1", threshold_milli=8_000
        )
    with pytest.raises(ValidationError, match="outside plausible range"):
        smartplant_maintenance.add_model(
            db, ACTOR, "M1", "D-1", "x", "threshold", sensor_code="VIB-1", threshold_milli=25_000
        )
    # No readings: assessment refuses rather than guessing.
    smartplant_maintenance.add_model(
        db, ACTOR, "M2", "W-1", "x", "threshold", sensor_code="TEMP-1", threshold_milli=90_000
    )
    db.execute(
        "DELETE FROM smartplant_readings WHERE sensor_id ="
        " (SELECT id FROM smartplant_sensors WHERE code = 'TEMP-1')"
    )
    with pytest.raises(ValidationError, match="no good readings"):
        smartplant_predict.remaining_life(db, "M2")


def test_assessment_freezes_evaluation(db: Database) -> None:
    seeded(db)
    _trend_model(db)
    row = smartplant_predict.assess_model(db, ACTOR, "ASM-1", "VIB-TREND", "2027-03-05T12:00:00")
    assert row["risk_band"] == "due" and row["remaining_hours"] == 96
    assert row["slope_milli_per_day"] == 500 and row["sample_count"] == 5
    assert row["predicted_crossing_at"] == "2027-03-09T00:00:00"
    assert row["needs_attention"] is True and row["machine_code"] == "D-1"
    assert len(smartplant_predict.list_assessments(db, "VIB-TREND")) == 1


def test_work_order_generation_gates_and_priority(db: Database) -> None:
    seeded(db)
    _trend_model(db)
    _run_hours_model(db)
    order = smartplant_workorders.generate_work_order(db, ACTOR, "WO-1", "VIB-TREND", "2027-03-08")
    assert order["priority"] == "high" and order["status"] == "open"
    assert order["estimated_cost_cents"] == 45_000
    assert order["machine_code"] == "D-1" and order["generated_from"] == "model"
    assert order["risk_band"] == "due" and order["remaining_hours"] == 96
    with pytest.raises(ConflictError, match="already has open work order WO-1"):
        smartplant_workorders.generate_work_order(db, ACTOR, "WO-2", "VIB-TREND", "2027-03-08")
    # An ok model warrants no work order.
    smartplant_maintenance.add_model(
        db,
        ACTOR,
        "TEMP-LIM",
        "W-1",
        "Bath limit",
        "threshold",
        sensor_code="TEMP-1",
        threshold_milli=90_000,
    )
    with pytest.raises(ValidationError, match="evaluates ok"):
        smartplant_workorders.generate_work_order(db, ACTOR, "WO-3", "TEMP-LIM", "2027-03-08")


def test_work_order_completion_resets_service_clock(db: Database) -> None:
    seeded(db)
    _run_hours_model(db)
    smartplant_workorders.generate_work_order(db, ACTOR, "WO-1", "DRY-SVC", "2027-03-06")
    started = smartplant_workorders.set_work_order_status(db, ACTOR, "WO-1", "in_progress")
    assert started["status"] == "in_progress"
    with pytest.raises(ValidationError, match="needs its completion date"):
        smartplant_workorders.set_work_order_status(db, ACTOR, "WO-1", "completed")
    done = smartplant_workorders.set_work_order_status(
        db,
        ACTOR,
        "WO-1",
        "completed",
        on_date="2027-03-06",
        actual_cost_cents=28_500,
        note="belt and bearings",
    )
    assert done["actual_cost_cents"] == 28_500 and done["completed_by"] == ACTOR
    model = smartplant_maintenance.get_model(db, "DRY-SVC")
    assert model["last_service_value_milli"] == 1_010_000
    result = smartplant_predict.remaining_life(db, "DRY-SVC")
    assert result["remaining_hours"] == 500 and result["risk_band"] == "ok"
    orders = smartplant_workorders.list_work_orders(db, status="completed")
    assert [row["code"] for row in orders] == ["WO-1"]
