"""Planning reports: deposit exposure, towel forecast, window collisions."""

from __future__ import annotations

import pytest

from conftest import Cli
from events_seed import (
    ACTOR,
    DEPOSIT_REQUIRED_CENTS,
    collected_booking,
    confirmed_booking,
    seeded,
    towel_profile,
)
from linenloop import events_planning, events_windows
from linenloop.db import Database
from linenloop.errors import LinenloopError


def test_deposit_exposure_ages_and_flags_overdue(db: Database) -> None:
    collected_booking(db)
    exposure = events_planning.deposit_exposure(db, "2027-07-21")
    assert exposure["bookings_holding"] == 1
    assert exposure["total_held_cents"] == DEPOSIT_REQUIRED_CENTS
    assert exposure["held_by_status_cents"] == {"collected": DEPOSIT_REQUIRED_CENTS}
    assert exposure["has_overdue"] is True
    assert exposure["overdue_held_cents"] == DEPOSIT_REQUIRED_CENTS
    entry = exposure["bookings"][0]  # type: ignore[index]
    assert entry["booking_code"] == "EV-1"
    assert entry["first_hold_on"] == "2027-07-01"
    assert entry["age_days"] == 20


def test_deposit_exposure_live_booking_not_overdue(db: Database) -> None:
    confirmed_booking(db)
    exposure = events_planning.deposit_exposure(db, "2027-07-05")
    assert exposure["has_overdue"] is False
    assert exposure["overdue"] == []
    assert exposure["total_held_cents"] == DEPOSIT_REQUIRED_CENTS
    with pytest.raises(LinenloopError) as exc:
        events_planning.deposit_exposure(db, "21/07/2027")
    assert exc.value.code == "validation"


def test_deposit_exposure_empty(db: Database) -> None:
    seeded(db)
    exposure = events_planning.deposit_exposure(db, "2027-07-21")
    assert exposure["bookings_holding"] == 0
    assert exposure["total_held_cents"] == 0
    assert exposure["has_overdue"] is False


def test_towel_forecast_peak_profile(db: Database) -> None:
    seeded(db)
    towel_profile(db)
    # 2027-07-12 Monday (peak) through 2027-07-18 Sunday; peak days
    # mon and sat, so 12th and 17th plan at peak depth 2126, the
    # rest at 1416; par 1000 fails every day.
    forecast = events_planning.towel_forecast(db, "GYM-TOWELS", "2027-07-12", 7)
    assert forecast["days"] == 7
    assert forecast["peak_required_depth"] == 2126
    assert forecast["peak_on_date"] == "2027-07-12"
    assert forecast["shortfall_days"] == 7
    assert forecast["first_shortfall_on"] == "2027-07-12"
    assert forecast["has_shortfall"] is True
    horizon = forecast["horizon"]
    assert [entry["is_peak_day"] for entry in horizon] == [  # type: ignore[union-attr]
        True,
        False,
        False,
        False,
        False,
        True,
        False,
    ]
    assert horizon[1]["required_depth"] == 1416  # type: ignore[index]


def test_towel_forecast_validation(db: Database) -> None:
    seeded(db)
    towel_profile(db)
    with pytest.raises(LinenloopError) as exc:
        events_planning.towel_forecast(db, "GYM-TOWELS", "2027-07-12", 0)
    assert exc.value.code == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_planning.towel_forecast(db, "GYM-TOWELS", "2027-07-12", 93)
    assert exc.value.code == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_planning.towel_forecast(db, "NOPE", "2027-07-12", 7)
    assert exc.value.code == "not_found"


def test_window_conflicts_clean_venue(db: Database) -> None:
    confirmed_booking(db)
    events_windows.plan_window(
        db, ACTOR, "W1", "EV-1", "delivery", "2027-07-10T08:00", "2027-07-10T10:00"
    )
    report = events_planning.window_conflicts(db, "FEST", "2027-07-10T00:00", "2027-07-11T00:00")
    assert report["promised_windows"] == 1
    assert report["loading_bays"] == 2
    assert report["bay_collisions"] == []
    assert report["windows_during_events"] == []
    assert report["has_conflicts"] is False


def test_window_conflicts_detect_drift(db: Database) -> None:
    confirmed_booking(db)
    events_windows.plan_window(
        db, ACTOR, "W1", "EV-1", "delivery", "2027-07-10T08:00", "2027-07-10T10:00"
    )
    events_windows.plan_window(
        db, ACTOR, "W2", "EV-1", "delivery", "2027-07-10T08:30", "2027-07-10T10:30"
    )
    # Raw write: planning refuses a third overlapping window at a
    # two-bay venue, so this state is drift the report must name.
    with db.write():
        db.execute(
            "INSERT INTO events_windows (code, booking_id, kind, window_start,"
            " window_end, status, created_by, created_at)"
            " SELECT 'W3', booking_id, 'delivery', '2027-07-10T09:00',"
            " '2027-07-10T11:00', 'planned', 'drift', '2027-07-01'"
            " FROM events_windows WHERE code = 'W1'"
        )
    report = events_planning.window_conflicts(db, "FEST", "2027-07-10T00:00", "2027-07-11T00:00")
    assert report["has_conflicts"] is True
    collisions = report["bay_collisions"]
    assert len(collisions) == 1  # type: ignore[arg-type]
    assert collisions[0]["promised"] == 3  # type: ignore[index]
    assert collisions[0]["windows"] == ["W1", "W2", "W3"]  # type: ignore[index]


def test_planning_cli_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    db = Database(cli.path)
    db.migrate()
    collected_booking(db)
    towel_profile(db)
    db.close()
    capsys.readouterr()
    assert cli("events", "deposit-exposure", "--as-of", "2027-07-21") == 1
    assert "overdue_held_cents=495.00" in capsys.readouterr().out
    assert (
        cli(
            "events",
            "towel-forecast",
            "GYM-TOWELS",
            "--from",
            "2027-07-12",
            "--days",
            "7",
        )
        == 1
    )
    assert "peak_required_depth=2126" in capsys.readouterr().out
    assert (
        cli(
            "events",
            "window-conflicts",
            "--venue",
            "FEST",
            "--period-start",
            "2027-07-10T00:00",
            "--period-end",
            "2027-07-12T00:00",
        )
        == 0
    )
    capsys.readouterr()
