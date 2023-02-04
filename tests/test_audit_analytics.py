"""Audit analytics: activity, volume, dormancy, unusual findings."""

from __future__ import annotations

import pytest

from linenloop import audit_analytics as ax
from linenloop.db import Database
from linenloop.errors import ValidationError


def _entry(db: Database, actor: str, action: str, entity: str, at: str, entity_id: int = 1) -> None:
    # Raw inserts: audit timestamps are written by utc_now() in the
    # domain, so controlled history can only be seeded directly.
    db.execute(
        "INSERT INTO audit_log (actor, action, entity, entity_id, detail, created_at)"
        " VALUES (?, ?, ?, ?, '{}', ?)",
        (actor, action, entity, entity_id, at),
    )


@pytest.fixture()
def seeded(db: Database) -> Database:
    _entry(db, "sam", "customer.create", "customer", "2027-01-01T09:00:00")
    _entry(db, "sam", "customer.update", "customer", "2027-01-01T10:00:00")
    _entry(db, "pat", "invoice.issue", "invoice", "2027-01-02T09:30:00", entity_id=7)
    _entry(db, "sam", "invoice.issue", "invoice", "2027-01-03T09:00:00", entity_id=7)
    return db


def test_activity_groupings(seeded: Database) -> None:
    by_actor = ax.activity(seeded, "2027-01-01", "2027-01-31", "actor")
    assert [(row["key"], row["actions"]) for row in by_actor] == [("sam", 3), ("pat", 1)]
    assert by_actor[0]["entities"] == 2
    by_action = ax.activity(seeded, "2027-01-01", "2027-01-31", "action")
    assert {row["key"]: row["actions"] for row in by_action} == {
        "customer.create": 1,
        "customer.update": 1,
        "invoice.issue": 2,
    }
    by_entity = ax.activity(seeded, "2027-01-01", "2027-01-31", "entity")
    assert [(row["key"], row["actions"], row["actors"]) for row in by_entity] == [
        ("customer", 2, 1),
        ("invoice", 2, 2),
    ]
    with pytest.raises(ValidationError, match="group by"):
        ax.activity(seeded, "2027-01-01", "2027-01-31", "actor; DROP TABLE audit_log")
    with pytest.raises(ValidationError, match="period end"):
        ax.activity(seeded, "2027-02-01", "2027-01-01")


def test_volume_zero_filled(seeded: Database) -> None:
    daily = ax.volume(seeded, "2027-01-01", "2027-01-05")
    assert [(row["bucket"], row["actions"]) for row in daily] == [
        ("2027-01-01", 2),
        ("2027-01-02", 1),
        ("2027-01-03", 1),
        ("2027-01-04", 0),
        ("2027-01-05", 0),
    ]
    hourly = ax.volume(seeded, "2027-01-01", "2027-01-01", "hourly")
    assert len(hourly) == 24
    assert hourly[9] == {"bucket": "2027-01-01T09:00", "actions": 1, "actors": 1}
    assert hourly[0]["actions"] == 0
    with pytest.raises(ValidationError, match="at most 31 days"):
        ax.volume(seeded, "2027-01-01", "2027-03-01", "hourly")


def test_top_actors_and_dormancy(seeded: Database) -> None:
    top = ax.top_actors(seeded, "2027-01-01", "2027-01-31", limit=1)
    assert len(top) == 1
    assert top[0]["actor"] == "sam"
    assert top[0]["actions"] == 3
    assert top[0]["distinct_actions"] == 3
    actors = ax.actors(seeded, as_of="2027-06-01", dormant_days=90)
    by_name = {row["actor"]: row for row in actors}
    assert by_name["sam"]["first_at"] == "2027-01-01T09:00:00"
    assert by_name["sam"]["last_at"] == "2027-01-03T09:00:00"
    assert by_name["sam"]["days_since_last"] == 149
    assert by_name["sam"]["dormant"] is True
    assert by_name["pat"]["dormant"] is True
    fresh = ax.actors(seeded, as_of="2027-01-10", dormant_days=90)
    assert all(row["dormant"] is False for row in fresh)


def test_entity_timeline(seeded: Database) -> None:
    timeline = ax.entity_timeline(seeded, "invoice", 7)
    assert [(row["actor"], row["action"]) for row in timeline] == [
        ("pat", "invoice.issue"),
        ("sam", "invoice.issue"),
    ]
    assert timeline[0]["detail"] == {}
    assert ax.entity_timeline(seeded, "invoice", 999) == []
    assert len(ax.entity_timeline(seeded, "customer")) == 2


def test_unusual_off_hours_and_bursts(db: Database) -> None:
    _entry(db, "night-owl", "stock.move", "item", "2027-01-05T23:15:00")
    _entry(db, "night-owl", "stock.move", "item", "2027-01-06T03:00:00")
    _entry(db, "sam", "stock.move", "item", "2027-01-05T10:00:00")
    # 25 actions inside ten minutes by one actor: one burst, not 25.
    for minute in range(10):
        for _ in range(2):
            _entry(db, "burst", "scan.import", "scan", f"2027-01-07T10:{minute:02d}:00")
    for second in range(5):
        _entry(db, "burst", "scan.import", "scan", f"2027-01-07T10:09:1{second}")
    result = ax.unusual(db, "2027-01-01", "2027-01-31", burst_threshold=20)
    assert result["off_hours"] == [
        {
            "actor": "night-owl",
            "actions": 2,
            "first_at": "2027-01-05T23:15:00",
            "last_at": "2027-01-06T03:00:00",
        }
    ]
    assert result["bursts"] == [
        {
            "actor": "burst",
            "window_start": "2027-01-07T10:00:00",
            "window_minutes": 10,
            "actions": 25,
        }
    ]
    assert result["findings"] == len(result["off_hours"]) + len(result["bursts"]) + len(
        result["volume_outliers"]
    )


def test_unusual_volume_outlier_against_own_baseline(db: Database) -> None:
    # Sam: 2 actions a day for 19 days, then 40 on day 20. Spread
    # across hours so it is a volume outlier, not also a burst.
    for day in range(1, 20):
        _entry(db, "sam", "delivery.complete", "delivery", f"2027-01-{day:02d}T09:00:00")
        _entry(db, "sam", "delivery.complete", "delivery", f"2027-01-{day:02d}T10:00:00")
    for index in range(40):
        _entry(
            db,
            "sam",
            "delivery.complete",
            "delivery",
            f"2027-01-20T{8 + index // 4:02d}:{(index % 4) * 15:02d}:00",
        )
    # Pat is uniformly busy: high volume, no outlier day.
    for day in range(1, 21):
        for hour in (9, 10, 11, 12):
            _entry(db, "pat", "wash.advance", "wash_batch", f"2027-01-{day:02d}T{hour:02d}:00:00")
    result = ax.unusual(db, "2027-01-01", "2027-01-20", burst_threshold=100)
    outliers = result["volume_outliers"]
    assert len(outliers) == 1
    assert outliers[0]["actor"] == "sam"
    assert outliers[0]["day"] == "2027-01-20"
    assert outliers[0]["actions"] == 40
    # Mean (19*2 + 40)/20 = 3.9 a day; z is far beyond 3 sigma.
    assert outliers[0]["baseline_mean_milli"] == 3900
    assert outliers[0]["z_milli"] >= 3000
    assert result["bursts"] == []
    assert result["off_hours"] == []
