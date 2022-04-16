"""Demand service: history, forecast runs, par advice, generation."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from conftest import ACTOR, make_contract, make_customer, make_item
from linenloop.db import Database
from linenloop.deliveries import list_deliveries, list_delivery_lines
from linenloop.demand import (
    create_forecast_run,
    delivery_history,
    forecast_backtest,
    generate_recurring,
    get_forecast_run,
    list_forecast_lines,
    list_forecast_runs,
    par_advice,
    plan_recurring,
)
from linenloop.errors import ValidationError
from linenloop.inventory import move_stock, receive_stock


def _deliver_on(db: Database, code: str, day: date, quantity: int) -> None:
    """Seed one delivered delivery through the domain, on a contract day."""
    from linenloop.deliveries import (
        add_delivery_line,
        complete_delivery,
        dispatch_delivery,
        pick_delivery,
        plan_delivery,
    )

    plan_delivery(db, ACTOR, code, "C-1", day.isoformat(), allow_off_day=True)
    add_delivery_line(db, ACTOR, code, "SHT-Q", "deliver", quantity)
    pick_delivery(db, ACTOR, code)
    dispatch_delivery(db, ACTOR, code)
    complete_delivery(db, ACTOR, code)


@pytest.fixture()
def history_db(db: Database) -> Database:
    make_customer(db)
    make_item(db, weight_grams=500)
    make_contract(db, delivery_weekdays="mon,tue,wed,thu,fri,sat,sun")
    receive_stock(db, ACTOR, "SHT-Q", 20000)
    start = date(2027, 1, 4)  # Monday
    for offset in range(56):
        day = start + timedelta(days=offset)
        quantity = 160 if day.weekday() >= 5 else 100
        _deliver_on(db, f"H-{offset:02d}", day, quantity)
    return db


def test_history_zero_fills_and_forecast_run_persists(history_db: Database) -> None:
    db = history_db
    history = delivery_history(db, "C-1", "SHT-Q")
    assert len(history) == 56
    assert history[0].quantity == 100
    assert history[5].quantity == 160  # Saturday
    run = create_forecast_run(db, ACTOR, "FC-1", "C-1", "SHT-Q", horizon_days=14)
    assert run["observations"] == 56
    assert run["total_expected"] > 1400
    lines = list_forecast_lines(db, "FC-1")
    assert len(lines) == 14
    saturday = next(line for line in lines if date.fromisoformat(line["day"]).weekday() == 5)
    monday = next(line for line in lines if date.fromisoformat(line["day"]).weekday() == 0)
    assert saturday["expected"] > monday["expected"] * 1.3
    assert [r["code"] for r in list_forecast_runs(db, "C-1")] == ["FC-1"]
    assert get_forecast_run(db, "FC-1")["item_code"] == "SHT-Q"


def test_par_advice_and_backtest(history_db: Database) -> None:
    db = history_db
    advice = par_advice(db, "C-1", lead_days=3, service_level_percent=95)
    assert len(advice) == 1
    entry = advice[0]
    assert entry["current_par"] == 100
    assert entry["recommended_par"] > 300  # three days of demand, not one
    assert entry["change"] == entry["recommended_par"] - 100
    score = forecast_backtest(db, "C-1", "SHT-Q", horizon_days=7)
    assert score["points"] == 7
    assert score["mean_absolute_error"] < 30


def test_no_history_is_loud(db: Database) -> None:
    make_customer(db)
    make_item(db)
    make_contract(db)
    with pytest.raises(ValidationError, match="no delivered history"):
        delivery_history(db, "C-1", "SHT-Q")
    advice = par_advice(db, "C-1")
    assert advice[0]["recommended_par"] is None
    assert "no delivered history" in advice[0]["error"]


def test_recurring_generation_creates_and_skips(db: Database) -> None:
    make_customer(db)
    make_item(db)
    make_contract(db, delivery_weekdays="mon,thu")
    receive_stock(db, ACTOR, "SHT-Q", 500)
    move_stock(db, ACTOR, "SHT-Q", "plant", "customer", 70, customer_code="HTL-01")
    preview = plan_recurring(db, "2027-02-01", "2027-02-14", "C-1")
    assert len(preview.deliveries) == 4
    assert list_deliveries(db) == []  # preview wrote nothing
    result = generate_recurring(db, ACTOR, "2027-02-01", "2027-02-14", "C-1")
    assert result["created"] == [
        "C-1-20270201",
        "C-1-20270204",
        "C-1-20270208",
        "C-1-20270211",
    ]
    lines = list_delivery_lines(db, "C-1-20270201")
    by_kind = {(line["item_code"], line["kind"]): line["quantity_planned"] for line in lines}
    assert by_kind[("SHT-Q", "deliver")] == 30  # top 70 up to par 100
    assert by_kind[("SHT-Q", "collect")] == 70
    # Regenerating the same window creates nothing and names the conflicts.
    again = generate_recurring(db, ACTOR, "2027-02-01", "2027-02-14", "C-1")
    assert again["created"] == []
    assert len(again["skipped"]) == 4
    assert {skip["reason"] for skip in again["skipped"]} == {"delivery already exists that day"}
