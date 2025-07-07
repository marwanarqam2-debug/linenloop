"""Smart-plant rollups, series statistics and alert evaluation."""

from __future__ import annotations

import pytest

from linenloop import smartplant_alerts, smartplant_ingest, smartplant_rollups
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from smartplant_seed import ACTOR, REVIEWER, seeded, sensors


def test_hour_and_day_rollups_exact(db: Database) -> None:
    seeded(db)
    result = smartplant_rollups.build_rollups(
        db, ACTOR, "TEMP-1", "day", "2027-03-01T00:00:00", "2027-03-02T00:00:00"
    )
    assert result["buckets_built"] == 1 and result["samples"] == 4
    buckets = smartplant_rollups.list_rollups(db, "TEMP-1", "day")
    assert len(buckets) == 1
    bucket = buckets[0]
    assert bucket["bucket_start"] == "2027-03-01T00:00:00"
    assert bucket["sample_count"] == 4 and bucket["sum_milli"] == 252_000
    assert bucket["min_milli"] == 60_000 and bucket["max_milli"] == 66_000
    assert bucket["mean_milli"] == 63_000 and bucket["suspect_count"] == 0
    hourly = smartplant_rollups.build_rollups(
        db, ACTOR, "TEMP-1", "hour", "2027-03-01T00:00:00", "2027-03-01T04:00:00"
    )
    assert hourly["buckets_built"] == 4
    means = [row["mean_milli"] for row in smartplant_rollups.list_rollups(db, "TEMP-1", "hour")]
    assert means == [60_000, 62_000, 64_000, 66_000]
    # Rebuilding is idempotent, and late data lands in its bucket.
    smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-01T00:30:00", 63_000)
    rebuilt = smartplant_rollups.build_rollups(
        db, ACTOR, "TEMP-1", "hour", "2027-03-01T00:00:00", "2027-03-01T04:00:00"
    )
    assert rebuilt["buckets_built"] == 4 and rebuilt["samples"] == 5
    first = smartplant_rollups.list_rollups(db, "TEMP-1", "hour")[0]
    assert first["sample_count"] == 2 and first["sum_milli"] == 123_000
    assert first["mean_milli"] == 61_500


def test_rollup_mean_rounding_and_suspect_exclusion(db: Database) -> None:
    sensors(db)
    for minute, value, quality in (
        (0, 60_000, "good"),
        (20, 60_001, "good"),
        (40, 99_000, "suspect"),
    ):
        smartplant_ingest.add_reading(
            db, ACTOR, "TEMP-1", f"2027-03-01T00:{minute:02d}:00", value, quality=quality
        )
    result = smartplant_rollups.build_rollups(
        db, ACTOR, "TEMP-1", "hour", "2027-03-01T00:00:00", "2027-03-01T01:00:00"
    )
    assert result["samples"] == 2 and result["suspect_samples"] == 1
    bucket = smartplant_rollups.list_rollups(db, "TEMP-1")[0]
    # Mean of 60000 and 60001 is 60000.5 -> 60001, half away from zero, once.
    assert bucket["mean_milli"] == 60_001 and bucket["max_milli"] == 60_001
    assert bucket["suspect_count"] == 1
    with pytest.raises(ValidationError, match="bucket kind"):
        smartplant_rollups.build_rollups(
            db, ACTOR, "TEMP-1", "week", "2027-03-01T00:00:00", "2027-03-02T00:00:00"
        )
    with pytest.raises(ValidationError, match="must be after"):
        smartplant_rollups.build_rollups(
            db, ACTOR, "TEMP-1", "day", "2027-03-02T00:00:00", "2027-03-01T00:00:00"
        )


def test_series_stats_exact_figures(db: Database) -> None:
    seeded(db)
    stats = smartplant_rollups.series_stats(
        db, "TEMP-1", "2027-03-01T00:00:00", "2027-03-01T04:00:00"
    )
    assert stats["sample_count"] == 4 and stats["sum_milli"] == 252_000
    assert stats["mean_milli"] == 63_000 and stats["median_milli"] == 63_000
    assert stats["min_milli"] == 60_000 and stats["max_milli"] == 66_000
    assert stats["p95_milli"] == 66_000
    # Population variance is exactly 5,000,000 milli^2; floor sqrt is 2236.
    assert stats["stddev_milli"] == 2_236
    assert stats["first_milli"] == 60_000 and stats["last_milli"] == 66_000
    assert stats["delta_milli"] == 6_000
    assert stats["expected_samples"] == 4 and stats["completeness_bps"] == 10_000
    assert stats["gap_count"] == 0 and stats["has_gaps"] is False


def test_series_stats_gaps_and_empty_window(db: Database) -> None:
    sensors(db)
    smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-01T00:00:00", 60_000)
    smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-01T03:00:00", 63_000)
    stats = smartplant_rollups.series_stats(
        db, "TEMP-1", "2027-03-01T00:00:00", "2027-03-01T04:00:00"
    )
    assert stats["gap_count"] == 1 and stats["missed_samples"] == 2
    assert stats["has_gaps"] is True
    gaps = stats["gaps"]
    assert isinstance(gaps, list)
    assert gaps[0] == {
        "after": "2027-03-01T00:00:00",
        "before": "2027-03-01T03:00:00",
        "gap_seconds": 10_800,
        "missed_samples": 2,
    }
    assert stats["completeness_bps"] == 5_000
    empty = smartplant_rollups.series_stats(
        db, "TEMP-1", "2027-04-01T00:00:00", "2027-04-01T04:00:00"
    )
    assert empty["sample_count"] == 0 and empty["mean_milli"] == 0
    assert empty["expected_samples"] == 4 and empty["completeness_bps"] == 0


def _hot_series(db: Database) -> None:
    sensors(db)
    values = (80_000, 92_000, 94_000, 85_000, 93_000, 95_000, 96_000)
    for hour, value in enumerate(values):
        smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", f"2027-03-01T0{hour}:00:00", value)


def test_alert_sustain_and_idempotent_evaluation(db: Database) -> None:
    _hot_series(db)
    smartplant_alerts.add_rule(
        db,
        ACTOR,
        "TEMP-HI",
        "TEMP-1",
        "bath too hot",
        "above",
        90_000,
        sustain_samples=2,
        severity="critical",
    )
    result = smartplant_alerts.evaluate_alerts(db, ACTOR)
    assert result["rules_evaluated"] == 1 and result["created_count"] == 2
    assert result["has_new_alerts"] is True
    alerts = smartplant_alerts.list_alerts(db, status="open")
    # Runs breach at hours 1-2 (trigger hour 2) and 4-6 (trigger hour 5).
    assert [(row["triggered_at"], row["value_milli"]) for row in alerts] == [
        ("2027-03-01T02:00:00", 94_000),
        ("2027-03-01T05:00:00", 95_000),
    ]
    assert all(row["severity"] == "critical" for row in alerts)
    again = smartplant_alerts.evaluate_alerts(db, ACTOR)
    assert again["created_count"] == 0 and again["has_new_alerts"] is False


def test_alert_gap_breaks_sustain_and_below_comparator(db: Database) -> None:
    sensors(db)
    # Two breaches 5 hours apart with an hourly interval: not sustained.
    smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-01T00:00:00", 95_000)
    smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-01T05:00:00", 96_000)
    smartplant_alerts.add_rule(
        db, ACTOR, "TEMP-HI", "TEMP-1", "hot", "above", 90_000, sustain_samples=2
    )
    assert smartplant_alerts.evaluate_alerts(db, ACTOR)["created_count"] == 0
    # A below rule on the same sensor fires on the cold reading.
    smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-01T06:00:00", 10_000)
    smartplant_alerts.add_rule(db, ACTOR, "TEMP-LO", "TEMP-1", "bath cold", "below", 20_000)
    result = smartplant_alerts.evaluate_alerts(db, ACTOR, sensor_code="TEMP-1")
    assert result["created_count"] == 1
    created = result["created"]
    assert isinstance(created, list) and created[0]["rule_code"] == "TEMP-LO"


def test_alert_rule_boundaries_and_lifecycle(db: Database) -> None:
    _hot_series(db)
    with pytest.raises(ValidationError, match="could never fire"):
        smartplant_alerts.add_rule(db, ACTOR, "TEMP-X", "TEMP-1", "x", "above", 130_000)
    smartplant_alerts.add_rule(
        db, ACTOR, "TEMP-HI", "TEMP-1", "hot", "above", 90_000, sustain_samples=3
    )
    smartplant_alerts.evaluate_alerts(db, ACTOR)
    alert = smartplant_alerts.list_alerts(db)[0]
    assert alert["triggered_at"] == "2027-03-01T06:00:00"
    acked = smartplant_alerts.set_alert_status(
        db, REVIEWER, alert["code"], "acknowledged", at="2027-03-01T07:00:00", note="looking"
    )
    assert acked["acknowledged_by"] == REVIEWER and acked["note"] == "looking"
    with pytest.raises(StateError, match="already acknowledged"):
        smartplant_alerts.set_alert_status(db, REVIEWER, alert["code"], "acknowledged")
    resolved = smartplant_alerts.set_alert_status(
        db, ACTOR, alert["code"], "resolved", at="2027-03-01T09:00:00"
    )
    assert resolved["resolved_by"] == ACTOR
    assert resolved["resolved_at"] == "2027-03-01T09:00:00"
    with pytest.raises(StateError, match="cannot move"):
        smartplant_alerts.set_alert_status(db, ACTOR, alert["code"], "open")
    # Disabled rules do not evaluate.
    smartplant_alerts.set_rule_status(db, ACTOR, "TEMP-HI", "disabled")
    assert smartplant_alerts.evaluate_alerts(db, ACTOR)["rules_evaluated"] == 0
