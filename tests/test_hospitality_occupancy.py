"""Occupancy forecasts, actuals, variance and demand derivation."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from hospitality_seed import seed_forecast, seed_hotel
from linenloop import (
    occupancy,
    occupancy_actuals,
    occupancy_demand,
    occupancy_lifecycle,
    occupancy_variance,
    room_par,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.inventory import receive_stock


def test_forecast_lifecycle_and_lines(db: Database) -> None:
    seed_hotel(db)
    seed_forecast(db, publish=False)
    forecast = occupancy.get_forecast(db, "FC-1")
    assert forecast["status"] == "draft"
    assert forecast["customer_code"] == "HTL-01"
    assert forecast["site_code"] == "north"
    assert forecast["plant_code"] == "NORTH"
    assert len(forecast["lines"]) == 6
    published = occupancy_lifecycle.publish_forecast(db, ACTOR, "FC-1")
    assert published["status"] == "published"
    assert published["published_by"] == ACTOR
    with pytest.raises(StateError) as exc:
        occupancy.set_forecast_line(
            db, ACTOR, "FC-1", "RT-STD", "2027-03-01", 81, 20, 10, 121, 5000
        )
    assert exc.value.code == "state"
    with pytest.raises(StateError):
        occupancy_lifecycle.publish_forecast(db, ACTOR, "FC-1")
    assert [row["code"] for row in occupancy.list_forecasts(db, status="published")] == ["FC-1"]
    assert occupancy.list_forecasts(db, status="draft") == []


def test_forecast_validation_negatives(db: Database) -> None:
    seed_hotel(db)
    with pytest.raises(ValidationError) as exc:
        occupancy.create_forecast(
            db,
            ACTOR,
            "FC-X",
            "HTL-01",
            "north",
            "NORTH",
            "Bad",
            "2027-03-03",
            "2027-03-01",
            "manual",
            5000,
        )
    assert exc.value.code == "validation"
    with pytest.raises(ValidationError):
        occupancy.create_forecast(
            db,
            ACTOR,
            "FC-X",
            "HTL-01",
            "north",
            "NORTH",
            "Bad",
            "2027-03-01",
            "2027-03-03",
            "guesswork",
            5000,
        )
    with pytest.raises(ValidationError):
        occupancy.create_forecast(
            db,
            ACTOR,
            "FC-X",
            "HTL-01",
            "north",
            "NORTH",
            "Bad",
            "2027-03-01",
            "2027-03-03",
            "manual",
            10001,
        )
    with pytest.raises(NotFoundError) as exc:
        occupancy.create_forecast(
            db,
            ACTOR,
            "FC-X",
            "HTL-01",
            "south",
            "NORTH",
            "Bad",
            "2027-03-01",
            "2027-03-03",
            "manual",
            5000,
        )
    assert exc.value.code == "not_found"
    seed_forecast(db, publish=False)
    with pytest.raises(ConflictError) as exc:
        occupancy.create_forecast(
            db,
            ACTOR,
            "FC-1",
            "HTL-01",
            "north",
            "NORTH",
            "Again",
            "2027-03-01",
            "2027-03-03",
            "manual",
            5000,
        )
    assert exc.value.code == "conflict"
    # More occupied rooms than exist, guests with no rooms, a date
    # outside the period, and a fractional changeover all refuse.
    for args in (
        ("RT-STD", "2027-03-01", 101, 20, 10, 120, 5000),
        ("RT-STD", "2027-03-01", 0, 0, 0, 5, 5000),
        ("RT-STD", "2027-03-04", 80, 20, 10, 120, 5000),
        ("RT-STD", "2027-03-01", 80, 20, 10, 120, 10001),
    ):
        with pytest.raises(ValidationError):
            occupancy.set_forecast_line(db, ACTOR, "FC-1", *args)
    with pytest.raises(ValidationError):
        occupancy.set_forecast_line(
            db,
            ACTOR,
            "FC-1",
            "RT-STD",
            "2027-03-01",
            80,
            20,
            10,
            120,
            50.5,  # type: ignore[arg-type]
        )


def test_publish_overlap_and_revision(db: Database) -> None:
    seed_hotel(db)
    seed_forecast(db)
    seed_forecast(db, code="FC-2", publish=False)
    with pytest.raises(ConflictError) as exc:
        occupancy_lifecycle.publish_forecast(db, ACTOR, "FC-2")
    assert "overlaps published FC-1" in exc.value.message
    revised = occupancy_lifecycle.revise_forecast(db, ACTOR, "FC-1", "FC-1R")
    assert revised["status"] == "draft"
    assert revised["supersedes_code"] == "FC-1"
    assert len(revised["lines"]) == 6
    occupancy.set_forecast_line(db, ACTOR, "FC-1R", "RT-STD", "2027-03-01", 85, 25, 10, 125, 5000)
    occupancy_lifecycle.publish_forecast(db, ACTOR, "FC-1R")
    assert occupancy.get_forecast(db, "FC-1")["status"] == "superseded"
    assert occupancy.get_forecast(db, "FC-1R")["status"] == "published"
    with pytest.raises(StateError):
        occupancy_lifecycle.revise_forecast(db, ACTOR, "FC-1", "FC-1X")
    occupancy_lifecycle.cancel_forecast(db, ACTOR, "FC-2")
    assert occupancy.get_forecast(db, "FC-2")["status"] == "cancelled"
    with pytest.raises(StateError):
        occupancy_lifecycle.cancel_forecast(db, ACTOR, "FC-1R")


def test_publish_empty_forecast_refused(db: Database) -> None:
    seed_hotel(db)
    occupancy.create_forecast(
        db,
        ACTOR,
        "FC-E",
        "HTL-01",
        "north",
        "NORTH",
        "Empty",
        "2027-03-01",
        "2027-03-01",
        "manual",
        5000,
    )
    with pytest.raises(StateError) as exc:
        occupancy_lifecycle.publish_forecast(db, ACTOR, "FC-E")
    assert "no lines" in exc.value.message


def test_demand_derivation_exact(db: Database) -> None:
    seed_hotel(db)
    seed_forecast(db)
    run = occupancy_demand.derive_demand(db, ACTOR, "DEM-1", "FC-1")
    # Day 1: STD 80 rooms x 2 pieces x 50% = 80 sheets + 80 towels;
    # suite 10 x 3 x 50% = 15 sheets, 10 x 4 x 50% = 20 towels.
    day1 = [line for line in run["lines"] if line["stay_date"] == "2027-03-01"]
    assert [(line["item_code"], line["pieces"]) for line in day1] == [("SHT-Q", 95), ("TWL-B", 100)]
    assert run["room_nights"] == 250
    assert run["stay_dates"] == 3
    # Sheets 95+105+65=265, towels 100+110+70=280.
    assert run["total_pieces"] == 545
    assert run["total_weight_grams"] == 265 * 650 + 280 * 300
    assert run["total_value_cents"] == 265 * 185 + 280 * 90
    assert occupancy_demand.pieces_for(81, 2000, 5000) == 81
    assert occupancy_demand.pieces_for(1, 1, 1) == 1
    assert occupancy_demand.pieces_for(0, 2000, 5000) == 0
    with pytest.raises(ConflictError):
        occupancy_demand.derive_demand(db, ACTOR, "DEM-1", "FC-1")


def test_demand_needs_published_and_modelled_rooms(db: Database) -> None:
    seed_hotel(db)
    seed_forecast(db, publish=False)
    with pytest.raises(StateError):
        occupancy_demand.derive_demand(db, ACTOR, "DEM-1", "FC-1")
    room_par.add_room_type(db, ACTOR, "RT-ANNEX", "HTL-01", "Annex", 10, site_code="north")
    occupancy.create_forecast(
        db,
        ACTOR,
        "FC-A",
        "HTL-01",
        "north",
        "NORTH",
        "Annex",
        "2027-05-01",
        "2027-05-01",
        "manual",
        5000,
    )
    occupancy.set_forecast_line(db, ACTOR, "FC-A", "RT-ANNEX", "2027-05-01", 5, 5, 0, 8, 10000)
    occupancy_lifecycle.publish_forecast(db, ACTOR, "FC-A")
    with pytest.raises(StateError) as exc:
        occupancy_demand.derive_demand(db, ACTOR, "DEM-A", "FC-A")
    assert "no item lines" in exc.value.message


def test_demand_shortages_peak_night(db: Database) -> None:
    seed_hotel(db)
    seed_forecast(db)
    occupancy_demand.derive_demand(db, ACTOR, "DEM-1", "FC-1")
    result = occupancy_demand.demand_shortages(db, "DEM-1")
    assert result["shortage_items"] == ["SHT-Q", "TWL-B"]
    by_item = {row["item_code"]: row for row in result["items"]}
    assert by_item["SHT-Q"]["peak_pieces"] == 105
    assert by_item["TWL-B"]["peak_pieces"] == 110
    receive_stock(db, ACTOR, "SHT-Q", 105, plant_code="NORTH")
    receive_stock(db, ACTOR, "TWL-B", 60, plant_code="NORTH")
    result = occupancy_demand.demand_shortages(db, "DEM-1")
    assert result["shortage_items"] == ["TWL-B"]
    by_item = {row["item_code"]: row for row in result["items"]}
    assert by_item["SHT-Q"]["shortage_pieces"] == 0
    assert by_item["TWL-B"]["shortage_pieces"] == 50


def test_actuals_record_correct_and_conflict(db: Database) -> None:
    seed_hotel(db)
    actual = occupancy_actuals.record_actual(
        db, ACTOR, "HTL-01", "north", "RT-STD", "2027-03-01", 78, 18, 12, 115, "night_audit"
    )
    assert actual["occupied_rooms"] == 78
    assert actual["corrections"] == []
    with pytest.raises(ConflictError):
        occupancy_actuals.record_actual(
            db, ACTOR, "HTL-01", "north", "RT-STD", "2027-03-01", 79, 18, 12, 116, "manual"
        )
    corrected = occupancy_actuals.correct_actual(
        db, ACTOR, "RT-STD", "2027-03-01", 80, 118, "late check-ins found"
    )
    assert corrected["occupied_rooms"] == 80
    assert len(corrected["corrections"]) == 1
    assert corrected["corrections"][0]["old_occupied_rooms"] == 78
    with pytest.raises(ValidationError):
        occupancy_actuals.correct_actual(db, ACTOR, "RT-STD", "2027-03-01", 80, 118, "no change")
    with pytest.raises(ValidationError):
        occupancy_actuals.record_actual(
            db, ACTOR, "HTL-01", "north", "RT-STD", "2027-03-02", 101, 0, 0, 120, "manual"
        )
    rows = occupancy_actuals.list_actuals(
        db, customer_code="HTL-01", period_start="2027-03-01", period_end="2027-03-31"
    )
    assert len(rows) == 1
    with pytest.raises(ValidationError):
        occupancy_actuals.list_actuals(db, period_start="2027-03-01")


def test_variance_and_accuracy_exact(db: Database) -> None:
    seed_hotel(db)
    seed_forecast(db)
    occupancy_actuals.record_actual(
        db, ACTOR, "HTL-01", "north", "RT-STD", "2027-03-01", 80, 20, 10, 120, "pms_import"
    )
    occupancy_actuals.record_actual(
        db, ACTOR, "HTL-01", "north", "RT-SUITE", "2027-03-01", 8, 2, 1, 14, "pms_import"
    )
    variance = occupancy_variance.forecast_variance(db, "FC-1")
    assert variance["room_nights"] == 6
    assert variance["scored_room_nights"] == 2
    assert variance["missing_actuals"] == 4
    assert variance["bias_rooms"] == 2
    suite = next(
        row
        for row in variance["rows"]
        if row["room_type_code"] == "RT-SUITE" and not row["missing_actual"]
    )
    assert suite["error_rooms"] == 2
    assert suite["error_bps"] == 2500
    # Suite pieces: forecast 15+20=35 at 10 rooms, actual 12+16=28 at 8.
    assert suite["forecast_pieces"] == 35
    assert suite["actual_pieces"] == 28
    assert suite["pieces_variance"] == 7
    accuracy = occupancy_variance.forecast_accuracy(
        db, "HTL-01", "north", "2027-03-01", "2027-03-03"
    )
    assert accuracy["claims"] == 6
    assert accuracy["scored"] == 2
    assert accuracy["missing_actuals"] == 4
    assert accuracy["bias_rooms"] == 2
    assert accuracy["mae_milli_rooms"] == 1000
    assert accuracy["mape_bps"] == 1250
    assert accuracy["within_5pct"] == 1


def test_variance_zero_actual_and_draft_refusal(db: Database) -> None:
    seed_hotel(db)
    occupancy.create_forecast(
        db,
        ACTOR,
        "FC-Z",
        "HTL-01",
        "north",
        "NORTH",
        "Quiet",
        "2027-06-01",
        "2027-06-01",
        "manual",
        5000,
    )
    occupancy.set_forecast_line(db, ACTOR, "FC-Z", "RT-STD", "2027-06-01", 5, 5, 0, 8, 10000)
    with pytest.raises(ValidationError):
        occupancy_variance.forecast_variance(db, "FC-Z")
    occupancy_lifecycle.publish_forecast(db, ACTOR, "FC-Z")
    occupancy_actuals.record_actual(
        db, ACTOR, "HTL-01", "north", "RT-STD", "2027-06-01", 0, 0, 0, 0, "manual"
    )
    variance = occupancy_variance.forecast_variance(db, "FC-Z")
    assert variance["rows"][0]["error_bps"] is None
    accuracy = occupancy_variance.forecast_accuracy(
        db, "HTL-01", "north", "2027-06-01", "2027-06-01"
    )
    assert accuracy["zero_actual_nights"] == 1
    assert accuracy["mape_bps"] is None
    assert accuracy["mae_milli_rooms"] == 5000


def test_audit_trail_for_forecast(db: Database) -> None:
    seed_hotel(db)
    seed_forecast(db)
    rows = db.query("SELECT action FROM audit_log WHERE entity = 'occupancy_forecast' ORDER BY id")
    actions = [row["action"] for row in rows]
    assert actions[0] == "occupancy_forecast.create"
    assert actions.count("occupancy_forecast.line") == 6
    assert actions[-1] == "occupancy_forecast.status"
