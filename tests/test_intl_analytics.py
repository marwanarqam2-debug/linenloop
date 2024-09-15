"""International analytics: exact aggregates over the seeded figures."""

from __future__ import annotations

import sys

import pytest

from conftest import make_plant
from intl_seed import (
    ACTOR,
    DECLARED_CENTS,
    DUTY_CENTS,
    REVIEWER,
    declared_transfer,
    filed_declaration,
    full_seed,
    received_transfer,
    registry,
    tariffs,
)
from linenloop import intl_analytics, intl_declarations, intl_tariffs, intl_transfer_flow
from linenloop.db import Database

PERIOD = ("2027-02-01", "2027-02-28")


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_lane_summary_effective_rate(db: Database) -> None:
    full_seed(db)
    received_transfer(db)
    lanes = intl_analytics.lane_summary(db, *PERIOD)
    assert len(lanes) == 1
    lane = lanes[0]
    assert lane["origin_country_code"] == "UK"
    assert lane["dest_country_code"] == "EG"
    assert lane["transfers"] == 1
    assert lane["pieces"] == 140
    assert lane["declared_cents"] == DECLARED_CENTS
    assert lane["duty_cents"] == DUTY_CENTS
    assert lane["weight_grams"] == 120000
    assert lane["landed_cents"] == DECLARED_CENTS + DUTY_CENTS
    # 19000 / 141000 in bps, rounded half away from zero: 1347.5 -> 1348.
    assert lane["effective_duty_bps"] == 1348
    assert intl_analytics.lane_summary(db, "2027-03-01", "2027-03-31") == []


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_duty_by_commodity(db: Database) -> None:
    full_seed(db)
    received_transfer(db)
    rows = intl_analytics.duty_by_commodity(db, *PERIOD)
    by_code = {row["commodity_code"]: row for row in rows}
    sheet = by_code["6302.21"]
    assert sheet["quantity"] == 100
    assert sheet["duty_cents"] == 18000
    # 18000 / 125000 = 1440 bps exactly.
    assert sheet["effective_duty_bps"] == 1440
    towel = by_code["6302.60"]
    assert towel["duty_cents"] == 1000
    # 1000 / 16000 = 625 bps exactly (the minimum, not the 500 rate).
    assert towel["effective_duty_bps"] == 625
    assert sum(int(row["duty_cents"]) for row in rows) == DUTY_CENTS


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_declaration_turnaround(db: Database) -> None:
    registry(db)
    tariffs(db)
    declared_transfer(db)
    filed_declaration(db)
    pending = intl_analytics.declaration_turnaround(db)
    assert pending["decided"] == 0
    assert pending["pending"] == 1
    assert pending["slowest"] is None
    intl_declarations.decide_declaration(db, REVIEWER, "DEC-1", "accepted", "2027-02-01")
    result = intl_analytics.declaration_turnaround(db)
    assert result["decided"] == 1
    assert result["pending"] == 0
    # Filed 2027-01-29, decided 2027-02-01: three days.
    assert result["total_days"] == 3
    assert result["average_days_milli"] == 3000
    slowest = result["slowest"]
    assert isinstance(slowest, dict)
    assert slowest["code"] == "DEC-1"
    assert slowest["days"] == 3


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_customs_aging(db: Database) -> None:
    registry(db)
    tariffs(db)
    declared_transfer(db)
    filed_declaration(db)
    intl_declarations.decide_declaration(db, REVIEWER, "DEC-1", "accepted", "2027-01-30")
    intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "in_transit", "2027-02-01")
    aging = intl_analytics.customs_aging(db, "2027-02-15")
    assert aging["open_transfers"] == 1
    assert aging["held"] == 0
    assert aging["overdue"] == 1
    transfers = aging["transfers"]
    assert isinstance(transfers, list)
    assert transfers[0]["days_since_ship"] == 14
    assert transfers[0]["days_overdue"] == 5  # expected 2027-02-10
    intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "customs_hold", "2027-02-15")
    held = intl_analytics.customs_aging(db, "2027-02-15")
    assert held["held"] == 1


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_language_coverage_matrix(db: Database) -> None:
    full_seed(db)
    coverage = intl_analytics.language_coverage(db)
    assert coverage["pairs"] == 2
    assert coverage["complete_pairs"] == 1
    assert coverage["coverage_bps"] == 5000
    matrix = coverage["matrix"]
    assert isinstance(matrix, list)
    by_language = {entry["language_code"]: entry for entry in matrix}
    assert by_language["fr"]["completeness_bps"] == 10000
    assert by_language["ar"]["complete"] is False


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_plant_coverage_names_uncovered(db: Database) -> None:
    registry(db)
    coverage = intl_analytics.plant_coverage(db, "2027-02-01")
    assert coverage["complete"] is True
    assert coverage["uncovered_plants"] == []
    make_plant(db, code="ORPHAN", name="Unassigned plant")
    coverage = intl_analytics.plant_coverage(db, "2027-02-01")
    assert coverage["complete"] is False
    assert coverage["uncovered_plants"] == ["ORPHAN"]
    # Before the assignments begin, every plant is uncovered.
    early = intl_analytics.plant_coverage(db, "2026-12-01")
    assert early["uncovered_plants"] == ["DELTA", "NORTH", "ORPHAN"]


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_weekly_window_minutes_normal_and_dst(db: Database) -> None:
    full_seed(db)
    # Mon 2027-01-04 .. Sun 2027-01-10: five 180-minute windows.
    week = intl_analytics.weekly_window_minutes(db, "NORTH", "2027-01-04")
    assert week["total_minutes"] == 900
    days = week["days"]
    assert isinstance(days, list)
    assert [day["minutes"] for day in days] == [180, 180, 180, 180, 180, 0, 0]
    # DELTA windows run Sun-Thu 07:00-10:00 Cairo: five windows in
    # the same week, still 180 minutes each in UTC.
    delta = intl_analytics.weekly_window_minutes(db, "DELTA", "2027-01-04")
    assert delta["total_minutes"] == 900


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_tariff_timeline(db: Database) -> None:
    registry(db)
    intl_tariffs.add_commodity(db, ACTOR, "6302.21", "Bed linen", "piece")
    intl_tariffs.add_tariff(
        db,
        ACTOR,
        "T-2027",
        "UK",
        "EG",
        "6302.21",
        1200,
        30,
        500,
        "2027-01-01",
        "2027-12-31",
        "2027 table",
    )
    intl_tariffs.add_tariff(
        db,
        ACTOR,
        "T-2028",
        "UK",
        "EG",
        "6302.21",
        1000,
        25,
        500,
        "2028-01-01",
        "",
        "2028 table",
    )
    timeline = intl_analytics.tariff_timeline(db, "UK", "EG", "6302.21")
    assert [(row["code"], row["rate_bps"]) for row in timeline] == [
        ("T-2027", 1200),
        ("T-2028", 1000),
    ]
    assert intl_analytics.tariff_timeline(db, "EG", "UK", "6302.21") == []


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_plants_in_country_and_region_summary(db: Database) -> None:
    registry(db)
    plants = intl_analytics.plants_in_country(db, "UK", "2027-02-01")
    assert [(p["plant_code"], p["role"], p["timezone"]) for p in plants] == [
        ("NORTH", "primary", "Europe/London")
    ]
    assert intl_analytics.plants_in_country(db, "UK", "2026-12-01") == []
    summary = intl_analytics.region_summary(db, "EMEA")
    assert summary["countries"] == ["EG", "UK"]
    assert summary["active_assignments"] == 2


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_weekly_minutes_across_dst_week(db: Database) -> None:
    full_seed(db)
    # Week of Mon 2027-03-22: London springs forward Sun 2027-03-28,
    # but WIN-NORTH runs Mon-Fri, so the week still totals 900
    # minutes; the UTC start shifts an hour from Monday 29th.
    week = intl_analytics.weekly_window_minutes(db, "NORTH", "2027-03-22")
    assert week["total_minutes"] == 900
    from linenloop import intl_schedule

    friday = intl_schedule.convert_window(db, "WIN-NORTH", "2027-03-26")
    monday = intl_schedule.convert_window(db, "WIN-NORTH", "2027-03-29")
    assert friday["utc_start"] == "2027-03-26T06:00:00Z"
    assert monday["utc_start"] == "2027-03-29T05:00:00Z"
    assert friday["duration_minutes"] == monday["duration_minutes"] == 180
