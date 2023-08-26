"""Anomaly detectors on series with known ground truth."""

from __future__ import annotations

import json

import pytest

from conftest import ACTOR, make_customer, make_plant
from linenloop.analytics_series import Point, extract_series, parse_points
from linenloop.anomalies import (
    anomaly_flags,
    detect,
    get_anomaly_run,
    list_anomaly_runs,
    scan_extracted,
    scan_supplied,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError
from linenloop.telemetry import add_meter, record_reading


def _points(values: list[float]) -> list[Point]:
    return [Point(f"d{i}", value) for i, value in enumerate(values)]


def test_parse_points() -> None:
    assert parse_points("jan=10, feb=12") == [Point("jan", 10.0), Point("feb", 12.0)]
    assert parse_points("10,12") == [Point("0", 10.0), Point("1", 12.0)]
    with pytest.raises(ValidationError, match="not a number"):
        parse_points("jan=soon")
    with pytest.raises(ValidationError, match="unique"):
        parse_points("jan=1,jan=2")
    with pytest.raises(ValidationError, match="no points"):
        parse_points("")


def test_mad_flags_planted_outlier_only() -> None:
    values = [10, 11, 9, 10, 12, 10, 11, 9, 10, 95]
    result = detect(_points(values), "mad")
    assert [flag["point_label"] for flag in result["flags"]] == ["d9"]
    assert result["flags"][0]["direction"] == "high"
    assert "modified z-score" in result["flags"][0]["reason"]
    low = detect(_points([50, 51, 49, 50, 52, 50, 51, 2]), "mad")
    assert low["flags"][0]["direction"] == "low"


def test_mad_zero_flags_deviations_with_reason() -> None:
    result = detect(_points([7, 7, 7, 7, 7, 7, 20]), "mad")
    assert [flag["value"] for flag in result["flags"]] == [20.0]
    assert "MAD is zero" in result["flags"][0]["reason"]


def test_iqr_flags_beyond_fences() -> None:
    result = detect(_points([10, 11, 12, 13, 14, 15, 16, 100]), "iqr")
    assert [flag["value"] for flag in result["flags"]] == [100.0]
    assert "upper fence" in result["flags"][0]["reason"]
    assert result["summary"]["detectors"]["iqr"]["upper_fence"] == pytest.approx(20.5)


def test_ewma_flags_sustained_shift_not_single_blip() -> None:
    stable = [100, 102, 98, 101, 99, 100, 102, 98, 101, 99]
    shifted = [*stable, 130, 132, 128, 131, 129, 130]
    result = detect(_points(shifted), "ewma")
    flagged = {flag["point_index"] for flag in result["flags"]}
    assert flagged  # the shift is caught
    assert min(flagged) >= len(stable)  # nothing in the stable stretch
    with pytest.raises(ValidationError, match="constant"):
        detect(_points([5, 5, 5, 5, 5, 5]), "ewma")


def test_all_merges_methods_per_point() -> None:
    result = detect(_points([10, 11, 9, 10, 12, 10, 11, 9, 10, 95]), "all")
    assert result["flagged_n"] == 1
    flag = result["flags"][0]
    assert set(flag["methods"]) >= {"mad", "iqr"}
    with pytest.raises(ValidationError, match="at least 5"):
        detect(_points([1, 2, 3]), "all")
    with pytest.raises(ValidationError):
        detect(_points([1, 2, 3, 4, 5]), "zscore")


def test_scan_persists_run_and_flags(db: Database) -> None:
    result = scan_supplied(db, ACTOR, "AN-1", "a=10,b=11,c=9,d=10,e=12,f=10,g=90", "mad")
    assert result["flagged_n"] == 1
    assert get_anomaly_run(db, "AN-1")["points_n"] == 7
    flags = anomaly_flags(db, "AN-1")
    assert flags[0]["point_label"] == "g"
    assert [row["code"] for row in list_anomaly_runs(db)] == ["AN-1"]
    with pytest.raises(ConflictError):
        scan_supplied(db, ACTOR, "AN-1", "a=1,b=2,c=3,d=4,e=5", "mad")
    # Unpersisted scan leaves no run behind.
    scan_supplied(db, ACTOR, None, "a=1,b=2,c=3,d=4,e=5", "mad")
    assert len(list_anomaly_runs(db)) == 1


def test_extracted_invoice_series_zero_fills(db: Database) -> None:
    make_customer(db)
    # Raw insert: historical issued dates are not domain-creatable.
    with db.write():
        for code, day, total in (("I-1", "2027-03-01", 10000), ("I-2", "2027-03-03", 30000)):
            db.execute(
                "INSERT INTO invoices (code, customer_id, period_start, period_end,"
                " status, total_cents, issued_on, created_at)"
                " VALUES (?, 1, ?, ?, 'issued', ?, ?, ?)",
                (code, day, day, total, day, day),
            )
    points = extract_series(db, "invoices", "revenue_cents", "2027-03-01", "2027-03-04")
    assert [(p.label, p.value) for p in points] == [
        ("2027-03-01", 10000.0),
        ("2027-03-02", 0.0),
        ("2027-03-03", 30000.0),
        ("2027-03-04", 0.0),
    ]
    with pytest.raises(ValidationError, match="metric"):
        extract_series(db, "invoices", "pieces", "2027-03-01", "2027-03-04")


def test_extracted_meter_and_kpi_series(db: Database) -> None:
    make_plant(db)
    add_meter(db, ACTOR, "ELEC-1", "energy", plant_code="NORTH")
    for day, cumulative in (
        ("2027-03-01", 100000),
        ("2027-03-02", 110000),
        ("2027-03-03", 121000),
        ("2027-03-04", 200000),
        ("2027-03-05", 210000),
        ("2027-03-06", 221000),
        ("2027-03-07", 231000),
        ("2027-03-08", 242000),
    ):
        record_reading(db, ACTOR, "ELEC-1", f"{day}T06:00", cumulative)
    points = extract_series(
        db, "meter", "consumption", "2027-03-01", "2027-03-08", meter_code="ELEC-1"
    )
    assert [p.value for p in points] == [
        10000.0,
        11000.0,
        79000.0,
        10000.0,
        11000.0,
        10000.0,
        11000.0,
    ]
    result = scan_extracted(
        db,
        ACTOR,
        None,
        "meter",
        "consumption",
        "2027-03-01",
        "2027-03-08",
        meter_code="ELEC-1",
        method="mad",
    )
    assert [flag["value"] for flag in result["flags"]] == [79000.0]

    with db.write():
        for code, start, completed in (
            ("K-1", "2027-01-01", 40),
            ("K-2", "2027-02-01", 42),
            ("K-3", "2027-03-01", 41),
        ):
            db.execute(
                "INSERT INTO kpi_snapshots (code, period_start, period_end, metrics,"
                " actor, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    code,
                    start,
                    start,
                    json.dumps({"operational": {"deliveries_completed": completed}}),
                    ACTOR,
                    start,
                ),
            )
    kpi = extract_series(db, "kpi", "operational.deliveries_completed", "2027-01-01", "2027-03-31")
    assert [p.value for p in kpi] == [40.0, 42.0, 41.0]
    with pytest.raises(ValidationError, match="no metric"):
        extract_series(db, "kpi", "operational.nope", "2027-01-01", "2027-03-31")


def test_extracted_delivery_and_payment_series(db: Database) -> None:
    make_customer(db)
    with db.write():
        db.execute(
            "INSERT INTO contracts (code, customer_id, starts_on, status, created_at)"
            " VALUES ('K-1', 1, '2027-03-01', 'active', '2027-03-01')"
        )
        for index, day in enumerate(("2027-03-01", "2027-03-01", "2027-03-03")):
            db.execute(
                "INSERT INTO deliveries (code, contract_id, scheduled_on, status,"
                " created_at) VALUES (?, 1, ?, 'delivered', ?)",
                (f"D-{index}", day, day),
            )
        db.execute(
            "INSERT INTO invoices (code, customer_id, period_start, period_end, status,"
            " total_cents, issued_on, created_at) VALUES ('I-9', 1, '2027-03-01',"
            " '2027-03-01', 'paid', 5000, '2027-03-01', '2027-03-01')"
        )
        db.execute(
            "INSERT INTO payments (invoice_id, amount_cents, method, paid_on, created_at)"
            " VALUES (1, 5000, 'card', '2027-03-02', '2027-03-02')"
        )
    deliveries = extract_series(db, "deliveries", "count", "2027-03-01", "2027-03-03")
    assert [p.value for p in deliveries] == [2.0, 0.0, 1.0]
    payments = extract_series(db, "payments", "collected_cents", "2027-03-01", "2027-03-03")
    assert [p.value for p in payments] == [0.0, 5000.0, 0.0]
