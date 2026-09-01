"""Attire fittings, alterations, reports and the overview."""

from __future__ import annotations

import pytest

from attire_seed import attire_world, fitting_world, settled_world
from conftest import ACTOR
from linenloop import (
    attire_alterations,
    attire_fittings,
    attire_overview,
    attire_reports,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def test_wearer_profile_and_fitting_refresh(db: Database) -> None:
    fitting_world(db)
    wearer = attire_fittings.wearer_detail(db, "W-1")
    assert wearer["profile_complete"] is True
    assert wearer["waist_cm"] == 84  # refreshed at the fitting
    assert wearer["shoe_size_x10"] == 435
    assert wearer["chest_cm"] == 100  # untouched measures keep theirs
    assert wearer["fittings"][0]["status"] == "completed"
    assert wearer["alterations"][0]["status"] == "ready"


def test_fitter_slot_and_wearer_day_conflicts(db: Database) -> None:
    fitting_world(db)
    attire_fittings.add_wearer(db, ACTOR, "W-2", "Second Wearer")
    attire_fittings.add_fitting(
        db, ACTOR, "FIT-2", "W-2", "FITTER-1", "workwear", "2027-02-02", "morning"
    )
    attire_fittings.add_wearer(db, ACTOR, "W-3", "Third Wearer")
    with pytest.raises(ConflictError, match="already has fitting FIT-2"):
        attire_fittings.add_fitting(
            db,
            ACTOR,
            "FIT-3",
            "W-3",
            "FITTER-1",
            "workwear",
            "2027-02-02",
            "morning",
        )
    with pytest.raises(ConflictError, match="wearer W-2 already has fitting"):
        attire_fittings.add_fitting(
            db,
            ACTOR,
            "FIT-4",
            "W-2",
            "FITTER-2",
            "formal",
            "2027-02-02",
            "evening",
        )
    day = attire_fittings.fitter_day(db, "FITTER-1", "2027-02-02")
    assert day["capacity"] == 4
    assert day["booked"] == 1
    assert day["free_slots"] == ["midday", "afternoon", "evening"]


def test_fitting_completion_guards(db: Database) -> None:
    attire_world(db)
    attire_fittings.add_wearer(db, ACTOR, "W-9", "Ninth Wearer")
    attire_fittings.add_fitting(
        db, ACTOR, "FIT-9", "W-9", "FITTER-1", "costume", "2027-10-20", "evening"
    )
    with pytest.raises(StateError, match="before its appointment"):
        attire_fittings.move_fitting(
            db, ACTOR, "FIT-9", "completed", on="2027-10-19", outcome="early"
        )
    done = attire_fittings.move_fitting(
        db, ACTOR, "FIT-9", "completed", on="2027-10-20", outcome="pirate fits"
    )
    assert done["status"] == "completed"
    with pytest.raises(StateError, match="cannot move"):
        attire_fittings.move_fitting(db, ACTOR, "FIT-9", "cancelled")


def test_alteration_lifecycle_and_overdue(db: Database) -> None:
    fitting_world(db)
    collected = attire_alterations.move_alteration(db, ACTOR, "ALT-1", "collected", on="2027-02-05")
    assert collected["status"] == "collected"
    attire_alterations.add_alteration(
        db,
        ACTOR,
        "ALT-2",
        "W-1",
        "taper",
        2_400,
        "TAILOR-1",
        "2027-02-03",
        "2027-02-06",
    )
    overdue = attire_alterations.overdue_alterations(db, "2027-02-09")
    assert [row["code"] for row in overdue] == ["ALT-2"]
    assert overdue[0]["days_overdue"] == 3
    with pytest.raises(StateError, match="cannot move"):
        attire_alterations.move_alteration(db, ACTOR, "ALT-2", "collected", on="2027-02-09")


def test_utilisation_and_revenue_reports(db: Database) -> None:
    settled_world(db)
    rows = attire_reports.utilisation_report(db, "2027-05-01", "2027-05-31", "category")
    dress = next(row for row in rows if row["group"] == "dress")
    assert dress["garments"] == 1
    assert dress["hires"] == 1
    assert dress["hire_days"] == 3
    assert dress["revenue_cents"] == 22_000
    assert dress["charges_cents"] == 10_000
    assert dress["period_days"] == 31
    assert dress["utilisation_bps"] == 968  # 3 of 31 days, exact bps
    revenue = attire_reports.revenue_report(db, "2027-05-01", "2027-05-31")
    assert revenue["hires"] == 1
    assert revenue["gross_cents"] == 30_000
    assert revenue["discount_cents"] == 3_000
    assert revenue["credits_used_cents"] == 5_000
    assert revenue["revenue_cents"] == 22_000
    assert revenue["late_fee_cents"] == 8_000
    assert revenue["deposits_outstanding_cents"] == 0
    assert revenue["member_credits_outstanding_cents"] == 2_500


def test_garment_utilisation_clips_to_period(db: Database) -> None:
    settled_world(db)
    rows = attire_reports.utilisation_report(db, "2027-05-11", "2027-05-20", "garment")
    dress = next(row for row in rows if row["group"] == "DRESS-1")
    assert dress["hire_days"] == 2  # 05-11 and 05-12 inside the period
    assert dress["utilisation_bps"] == 2000


def test_overview_ready_and_blockers(db: Database) -> None:
    settled_world(db)
    overview = attire_overview.attire_overview(db, "2027-05-15")
    assert overview["ready"] is True
    assert overview["garments_cleaning"] == 1
    assert overview["cleaning_queue"] == 1
    assert overview["cleaning_overdue"] == 0
    assert overview["deposits_outstanding_cents"] == 0
    # Two days later the cleaning is overdue and readiness flips.
    later = attire_overview.attire_overview(db, "2027-05-17")
    assert later["cleaning_overdue"] == 1
    assert later["ready"] is False


def test_late_report_accrues_fee(db: Database) -> None:
    from attire_seed import dispatched_booking

    dispatched_booking(db)
    rows = attire_reports.late_report(db, "2027-05-15")
    assert len(rows) == 1
    assert rows[0]["code"] == "BK-1"
    assert rows[0]["late_days"] == 3
    assert rows[0]["accrued_late_fee_cents"] == 12_000
    overview = attire_overview.attire_overview(db, "2027-05-15")
    assert overview["late_returns"] == 1
    assert overview["ready"] is False
