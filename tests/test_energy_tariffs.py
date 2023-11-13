"""Tariffs: bands, coverage, billing splits, historical comparison."""

from __future__ import annotations

from datetime import datetime

import pytest

from conftest import ACTOR, make_plant
from linenloop import arithmetic, tariff_billing, tariffs
from linenloop import energy_common as ec
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, ValidationError
from linenloop.telemetry import add_meter, record_reading


def make_tou(db: Database, code: str = "TOU", **kwargs: object) -> None:
    tariffs.create_tariff(db, ACTOR, code, **kwargs)  # type: ignore[arg-type]
    tariffs.add_band(db, ACTOR, code, "night", "daily", "00:00", "06:00", 8000)
    tariffs.add_band(db, ACTOR, code, "day", "daily", "06:00", "22:00", 20000)
    tariffs.add_band(db, ACTOR, code, "late", "daily", "22:00", "24:00", 8000)


def test_common_arithmetic_exact() -> None:
    assert arithmetic.round_div(5, 2) == 3 and arithmetic.round_div(-5, 2) == -3
    assert arithmetic.round_div(3, 2) == 2 and arithmetic.ceil_div(7, 2) == 4
    assert ec.bps_of(10001, 3333) == 3333
    assert ec.energy_cost_cents(1500, 10000) == 15
    assert ec.energy_cost_cents(-1500, 10000) == -15
    assert ec.power_energy_milli_kwh(50000, 120) == 100000
    assert ec.largest_remainder(10, [1, 1, 1]) == [4, 3, 3]
    assert sum(ec.largest_remainder(99991, [3, 5, 7, 11])) == 99991
    with pytest.raises(ValidationError):
        arithmetic.round_div(1, 0)


def test_clock_and_masks() -> None:
    assert ec.minute_of_day("24:00") == 1440 and ec.clock(1440) == "24:00"
    assert ec.clock(375) == "06:15" and ec.minute_of_day("06:15") == 375
    assert ec.weekday_mask("weekdays") == 0b0011111
    assert ec.weekday_mask("weekend") == 0b1100000
    assert ec.mask_names(ec.weekday_mask("mon,fri")) == "mon,fri"
    with pytest.raises(ValidationError):
        ec.minute_of_day("25:00")


def test_create_and_get_tariff(db: Database) -> None:
    make_plant(db)
    row = tariffs.create_tariff(
        db,
        ACTOR,
        "T-1",
        plant_code="NORTH",
        supplier="GridCo",
        demand_millicents_per_kw=1200000,
        standing_cents_per_day=250,
    )
    assert row["status"] == "draft" and row["plant_code"] == "NORTH"
    assert tariffs.get_tariff(db, "T-1")["supplier"] == "GridCo"
    assert [t["code"] for t in tariffs.list_tariffs(db)] == ["T-1"]
    assert tariffs.list_tariffs(db, status="active") == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"kind": "steam"},
        {"demand_millicents_per_kw": -1},
        {"standing_cents_per_day": -5},
        {"effective_from": "2027-02-01", "effective_to": "2027-01-01"},
        {"effective_from": "not-a-date"},
    ],
)
def test_create_tariff_rejects_bad_input(db: Database, kwargs: dict[str, object]) -> None:
    with pytest.raises(ValidationError) as caught:
        tariffs.create_tariff(db, ACTOR, "T-1", **kwargs)  # type: ignore[arg-type]
    assert caught.value.code == "validation" and caught.value.exit_status == 2


def test_duplicate_and_missing_tariff(db: Database) -> None:
    tariffs.create_tariff(db, ACTOR, "T-1")
    with pytest.raises(ConflictError) as caught:
        tariffs.create_tariff(db, ACTOR, "T-1")
    assert caught.value.code == "conflict"
    with pytest.raises(NotFoundError) as missing:
        tariffs.get_tariff(db, "NOPE")
    assert missing.value.code == "not_found"


def test_band_overlap_and_window_rules(db: Database) -> None:
    tariffs.create_tariff(db, ACTOR, "T-1")
    tariffs.add_band(db, ACTOR, "T-1", "night", "daily", "00:00", "06:00", 8000)
    with pytest.raises(ConflictError):
        tariffs.add_band(db, ACTOR, "T-1", "early", "mon", "05:00", "07:00", 9000)
    # Same hours on disjoint weekdays are fine.
    tariffs.add_band(db, ACTOR, "T-1", "wknd", "sat,sun", "06:00", "24:00", 9000)
    with pytest.raises(ConflictError):
        tariffs.add_band(db, ACTOR, "T-1", "night", "daily", "07:00", "08:00", 9000)
    with pytest.raises(ValidationError):
        tariffs.add_band(db, ACTOR, "T-1", "wrap", "daily", "22:00", "06:00", 9000)
    with pytest.raises(ValidationError):
        tariffs.add_band(db, ACTOR, "T-1", "neg", "daily", "07:00", "08:00", -1)


def test_coverage_gaps_exact(db: Database) -> None:
    tariffs.create_tariff(db, ACTOR, "T-1")
    tariffs.add_band(db, ACTOR, "T-1", "day", "weekdays", "06:00", "22:00", 20000)
    coverage = tariffs.tariff_coverage(db, "T-1")
    assert not coverage["complete"]
    # Weekdays miss 8h each (5x480), weekend days miss all 1440 each.
    assert coverage["gap_minutes"] == 5 * 480 + 2 * 1440
    monday = [g for g in coverage["gaps"] if g["weekday"] == "mon"]
    assert monday == [
        {"weekday": "mon", "start": "00:00", "end": "06:00", "minutes": 360},
        {"weekday": "mon", "start": "22:00", "end": "24:00", "minutes": 120},
    ]


def test_activation_requires_full_coverage(db: Database) -> None:
    tariffs.create_tariff(db, ACTOR, "T-1")
    tariffs.add_band(db, ACTOR, "T-1", "day", "daily", "06:00", "22:00", 20000)
    with pytest.raises(ConflictError, match="unpriced"):
        tariffs.set_tariff_status(db, ACTOR, "T-1", "active")
    make_tou(db, "T-2")
    assert tariffs.set_tariff_status(db, ACTOR, "T-2", "active")["status"] == "active"
    assert tariffs.set_tariff_status(db, ACTOR, "T-2", "retired")["status"] == "retired"
    with pytest.raises(ConflictError):
        tariffs.add_band(db, ACTOR, "T-2", "extra", "daily", "00:00", "01:00", 1)


def test_status_transition_errors(db: Database) -> None:
    make_tou(db)
    with pytest.raises(Exception) as caught:
        tariffs.set_tariff_status(db, ACTOR, "TOU", "draft")
    assert getattr(caught.value, "code", "") in ("state", "validation")
    tariffs.set_tariff_status(db, ACTOR, "TOU", "retired")
    with pytest.raises(Exception) as caught:
        tariffs.set_tariff_status(db, ACTOR, "TOU", "active")
    assert getattr(caught.value, "code", "") == "state"


def bill(db: Database, intervals: list[tuple[datetime, int, int]], days: int = 1) -> dict:
    tariff = tariffs.get_tariff(db, "TOU")
    return tariff_billing.bill_intervals(
        tariff, tariffs.tariff_bands(db, int(tariff["id"])), intervals, days
    )


def test_bill_splits_at_band_boundary(db: Database) -> None:
    make_tou(db, standing_cents_per_day=100)
    # 05:00-07:00, 120 kWh: half night (8c), half day (20c).
    result = bill(db, [(datetime(2027, 1, 4, 5), 120, 120000)])
    bands = {line["band"]: line for line in result["bands"]}
    assert bands["night"]["milli_kwh"] == 60000 and bands["night"]["cost_cents"] == 480
    assert bands["day"]["milli_kwh"] == 60000 and bands["day"]["cost_cents"] == 1200
    assert result["energy_cents"] == 1680 and result["standing_cents"] == 100
    assert result["total_cents"] == 1780 and result["peak_milli_kw"] == 60000


def test_bill_demand_charge_on_peak(db: Database) -> None:
    make_tou(db, demand_millicents_per_kw=1200000)
    result = bill(db, [(datetime(2027, 1, 4, 8), 60, 100000), (datetime(2027, 1, 4, 9), 60, 50000)])
    assert result["peak_milli_kw"] == 100000
    assert result["demand_cents"] == 120000  # 100 kW at 1200 cents/kW
    assert result["energy_cents"] == 3000


def test_bill_conserves_milli_kwh_on_odd_split(db: Database) -> None:
    make_tou(db)
    result = bill(db, [(datetime(2027, 1, 4, 5, 59), 3, 1000)])
    assert sum(line["milli_kwh"] for line in result["bands"]) == 1000
    assert result["consumption_milli_kwh"] == 1000


def test_bill_unpriced_minute_refuses(db: Database) -> None:
    tariffs.create_tariff(db, ACTOR, "PART")
    tariffs.add_band(db, ACTOR, "PART", "day", "daily", "06:00", "22:00", 20000)
    tariff = tariffs.get_tariff(db, "PART")
    with pytest.raises(ConflictError, match="no tariff band"):
        tariff_billing.bill_intervals(
            tariff,
            tariffs.tariff_bands(db, int(tariff["id"])),
            [(datetime(2027, 1, 4, 3), 60, 1000)],
            1,
        )


def test_bill_retired_refuses(db: Database) -> None:
    make_tou(db)
    tariffs.set_tariff_status(db, ACTOR, "TOU", "retired")
    with pytest.raises(ConflictError, match="retired"):
        bill(db, [(datetime(2027, 1, 4, 8), 60, 1000)])


def seed_meter(db: Database) -> None:
    make_plant(db)
    add_meter(db, ACTOR, "E-1", "energy", plant_code="NORTH")
    for at, cumulative in [
        ("2027-01-04T00:00", 0),
        ("2027-01-04T06:00", 60000),
        ("2027-01-04T12:00", 160000),
        ("2027-01-05T00:00", 200000),
    ]:
        record_reading(db, ACTOR, "E-1", at, cumulative)


def test_meter_intervals_from_readings(db: Database) -> None:
    seed_meter(db)
    intervals = tariff_billing.meter_intervals(db, "E-1", "2027-01-04T00:00", "2027-01-05T00:00")
    assert [(m, milli) for _, m, milli in intervals] == [(360, 60000), (360, 100000), (720, 40000)]


def test_meter_intervals_need_bracketing(db: Database) -> None:
    seed_meter(db)
    with pytest.raises(NotFoundError):
        tariff_billing.meter_intervals(db, "E-1", "2026-01-01T00:00", "2026-01-02T00:00")
    with pytest.raises(ValidationError):
        tariff_billing.meter_intervals(db, "E-1", "2027-01-05T00:00", "2027-01-04T00:00")


def test_compare_tariffs_exact(db: Database) -> None:
    seed_meter(db)
    tariffs.create_tariff(db, ACTOR, "FLAT", standing_cents_per_day=100)
    tariffs.add_band(db, ACTOR, "FLAT", "all", "daily", "00:00", "24:00", 15000)
    make_tou(db, "TOU", standing_cents_per_day=100)
    # TOU day band runs to 22:00, late 22-24 at night price: recompute:
    # intervals 00-06 60kWh night, 06-12 100kWh day, 12-24 40kWh split
    # 10/12 day + 2/12 late by minutes.
    result = tariff_billing.compare_tariffs(
        db, ACTOR, "CMP-1", "E-1", "FLAT", "TOU", "2027-01-04T00:00", "2027-01-05T00:00"
    )
    assert result["consumption_milli_kwh"] == 200000
    assert result["peak_milli_kw"] == 16667
    assert result["cost_a_cents"] == 3200  # 200kWh*15c + 2 days standing
    day_milli = 100000 + 33333
    late_milli = 6667
    expected_b = (60000 * 8000 + day_milli * 20000 + late_milli * 8000) // 1_000_000
    # per-band rounding: night 480, day round(133333*20000/1e6)=2667, late 53
    assert result["cost_b_cents"] == 480 + 2667 + 53 + 200
    assert expected_b == 3199  # unrounded sum, for the record
    assert result["cheaper_code"] == "FLAT"
    assert result["savings_cents"] == result["cost_b_cents"] - 3200
    assert tariff_billing.get_comparison(db, "CMP-1")["meter_code"] == "E-1"
    assert len(tariff_billing.list_comparisons(db)) == 1


def test_compare_kind_mismatch(db: Database) -> None:
    seed_meter(db)
    tariffs.create_tariff(db, ACTOR, "GAS-T", kind="gas")
    tariffs.add_band(db, ACTOR, "GAS-T", "all", "daily", "00:00", "24:00", 5000)
    make_tou(db)
    with pytest.raises(ConflictError, match="gas"):
        tariff_billing.compare_tariffs(
            db, ACTOR, "CMP-1", "E-1", "GAS-T", "TOU", "2027-01-04T00:00", "2027-01-05T00:00"
        )


def test_minute_prices(db: Database) -> None:
    make_tou(db)
    tariff = tariffs.get_tariff(db, "TOU")
    prices = tariffs.minute_prices(tariffs.tariff_bands(db, int(tariff["id"])), 0)
    assert len(prices) == 1440 and prices[0] == 8000 and prices[600] == 20000
    assert prices[1439] == 8000


def test_cheapest_window(db: Database) -> None:
    make_tou(db)
    window = tariff_billing.cheapest_window(db, "TOU", 0, 120, 100000)
    assert window["start"] == "00:00" and window["end"] == "02:00"
    assert window["cost_cents"] == 1600 and window["energy_milli_kwh"] == 200000
    assert window["average_millicents_per_kwh"] == 8000
    with pytest.raises(ValidationError):
        tariff_billing.cheapest_window(db, "TOU", 7, 120, 100000)


def test_bill_with_ratchet(db: Database) -> None:
    make_tou(db, demand_millicents_per_kw=1200000, standing_cents_per_day=250)
    tariff = tariffs.get_tariff(db, "TOU")
    bands = tariffs.tariff_bands(db, int(tariff["id"]))
    bill = tariff_billing.bill_with_ratchet(
        tariff,
        bands,
        [(datetime(2027, 1, 4, 8), 60, 50000)],
        30,
        prior_peak_milli_kw=100000,
        ratchet_bps=8000,
    )
    assert bill["peak_milli_kw"] == 50000 and bill["ratchet_floor_milli_kw"] == 80000
    assert bill["billed_peak_milli_kw"] == 80000 and bill["demand_cents"] == 96000
    assert bill["total_cents"] == 104500


def test_bill_meter_and_clone_and_tariff_on(db: Database) -> None:
    seed_meter(db)
    make_tou(db, demand_millicents_per_kw=1200000, standing_cents_per_day=250)
    bill = tariff_billing.bill_meter(db, "E-1", "TOU", "2027-01-04T00:00", "2027-01-05T00:00")
    assert bill["consumption_milli_kwh"] == 200000 and bill["intervals"] == 3
    clone = tariffs.clone_tariff(db, ACTOR, "TOU", "TOU-2")
    assert clone["status"] == "draft"
    assert len(tariffs.tariff_bands(db, int(clone["id"]))) == 3
    assert tariffs.tariff_coverage(db, "TOU-2")["complete"]
    tariffs.set_tariff_status(db, ACTOR, "TOU", "active")
    assert tariffs.tariff_on(db, "energy", "2027-06-01", "NORTH")["code"] == "TOU"
    with pytest.raises(NotFoundError):
        tariffs.tariff_on(db, "gas", "2027-06-01")


def test_escalated_bill_and_average_price(db: Database) -> None:
    make_tou(db, demand_millicents_per_kw=1200000, standing_cents_per_day=250)
    tariff = tariffs.get_tariff(db, "TOU")
    bands = tariffs.tariff_bands(db, int(tariff["id"]))
    intervals = [(datetime(2027, 1, 4, 8), 60, 100000)]
    escalated = tariff_billing.escalated_bill(tariff, bands, intervals, 1, 1000)
    assert escalated["energy_cents"] == 2200 and escalated["demand_cents"] == 132000
    assert escalated["total_cents"] == 134475
    base = tariff_billing.bill_intervals(tariff, bands, intervals, 1)
    assert tariff_billing.average_price_millicents(base) == 1222500
    with pytest.raises(ValidationError):
        tariff_billing.average_price_millicents({"consumption_milli_kwh": 0, "total_cents": 0})
