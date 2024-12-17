"""Edge cases: rounding, started hours, exact boundaries, segregation."""

from __future__ import annotations

import pytest

from events_seed import (
    ACTOR,
    CHARGES_CENTS,
    REVIEWER,
    collected_booking,
    confirmed_booking,
    delivered_booking,
    draft_booking,
    seeded,
    towel_profile,
)
from linenloop import (
    events_bookings,
    events_counts,
    events_deposits,
    events_packages,
    events_reports,
    events_settlement,
    events_towels,
    events_venues,
    events_windows,
)
from linenloop.db import Database
from linenloop.errors import LinenloopError
from linenloop.items import add_item, retire_item


def code_of(exc: pytest.ExceptionInfo[LinenloopError]) -> str:
    return exc.value.code


def test_attendance_exactly_at_capacity(db: Database) -> None:
    seeded(db)
    booking = events_bookings.add_booking(
        db,
        ACTOR,
        "EV-CAP",
        "FEST",
        "FEST-01",
        "FEST-PACK",
        "Full site",
        "2027-07-10T12:00",
        "2027-07-10T23:00",
        5000,
    )
    assert booking["expected_attendance"] == 5000
    # 5000 attendees: towels 2000, sheets 500, napkins 5000.
    assert booking["rental_total_cents"] == 2000 * 60 + 500 * 150 + 5000 * 25


def test_deposit_buffer_ceils_odd_cents(db: Database) -> None:
    seeded(db)
    events_packages.add_package(
        db, ACTOR, "ODD", "odd", "gym", min_attendance=1, deposit_buffer_bps=333
    )
    events_packages.add_package_line(db, ACTOR, "ODD", "TOWEL-E", 1, 10, 101)
    quote = events_packages.quote_package(db, "ODD", 100)
    # One towel: deposit lines 101c, buffer 3.33% -> ceil(104.3633)=105.
    assert quote["deposit_lines_cents"] == 101
    assert quote["deposit_required_cents"] == 105


def test_grading_rounds_half_away_once_per_line(db: Database) -> None:
    seeded(db)
    add_item(db, ACTOR, "ODD-E", "Odd item", "other", 10, 333)
    events_packages.add_package(db, ACTOR, "ODD-P", "odd", "festival_site")
    events_packages.add_package_line(db, ACTOR, "ODD-P", "ODD-E", 100, 10, 10)
    events_bookings.add_booking(
        db,
        ACTOR,
        "EV-ODD",
        "FEST",
        "FEST-01",
        "ODD-P",
        "odd",
        "2027-07-10T12:00",
        "2027-07-10T23:00",
        100,
    )
    events_deposits.hold_deposit(db, ACTOR, "EV-ODD", 1000, "2027-07-01", "H1")
    events_bookings.set_booking_status(db, ACTOR, "EV-ODD", "confirmed")
    events_windows.plan_window(
        db, ACTOR, "W-D", "EV-ODD", "delivery", "2027-07-10T08:00", "2027-07-10T10:00"
    )
    events_windows.set_window_status(db, ACTOR, "W-D", "completed", actual_at="2027-07-10T09:00")
    events_counts.record_count(
        db, ACTOR, "C-D", "EV-ODD", "delivery", "2027-07-10T09:30", {"ODD-E": (100, 0, 0)}
    )
    events_bookings.set_booking_status(db, ACTOR, "EV-ODD", "delivered")
    events_bookings.set_booking_status(db, ACTOR, "EV-ODD", "in_progress", on="2027-07-10T12:00")
    # 1 minor (333/4=83.25 -> 83), 1 major (999/4=249.75 -> 250).
    events_counts.record_count(
        db,
        ACTOR,
        "C-C",
        "EV-ODD",
        "collection",
        "2027-07-11T09:00",
        {"ODD-E": (100, 1, 1)},
    )
    booking = events_bookings.get_booking(db, "EV-ODD")
    assert booking["damage_charges_cents"] == 333
    assert booking["loss_charges_cents"] == 0


def test_late_fee_per_started_hour(db: Database) -> None:
    confirmed_booking(db)
    events_windows.plan_window(
        db, ACTOR, "W1", "EV-1", "delivery", "2027-07-10T08:00", "2027-07-10T10:00"
    )
    window = events_windows.set_window_status(
        db, ACTOR, "W1", "completed", actual_at="2027-07-10T11:01"
    )
    assert window["late_minutes"] == 61
    assert window["late_fee_cents"] == 5000  # two started hours at 2500c
    assert events_bookings.get_booking(db, "EV-1")["late_fees_cents"] == 5000


def test_partial_forfeit_then_release_sequence(db: Database) -> None:
    collected_booking(db)
    events_deposits.forfeit_deposit(
        db, ACTOR, "EV-1", 10_000, "2027-07-12", "F1", "part of graded harm"
    )
    # Remaining charges 7150 still pin that much of the held 39500.
    with pytest.raises(LinenloopError) as exc:
        events_deposits.release_deposit(db, ACTOR, "EV-1", 32_351, "2027-07-12", "R1")
    assert code_of(exc) == "validation"
    statement = events_deposits.release_deposit(db, ACTOR, "EV-1", 32_350, "2027-07-12", "R1")
    assert statement["ledger_held_cents"] == 7_150
    statement = events_deposits.forfeit_deposit(
        db, ACTOR, "EV-1", 7_150, "2027-07-12", "F2", "rest of graded harm"
    )
    assert statement["ledger_held_cents"] == 0
    assert statement["forfeits_cents"] == CHARGES_CENTS
    assert statement["reconciled"] is True


def test_hold_over_draft_then_confirm_blocked(db: Database) -> None:
    draft_booking(db)
    # Drafts do not block holds; confirmation then refuses.
    events_venues.add_venue_hold(
        db,
        ACTOR,
        "HOLD-1",
        "FEST",
        "exclusive_use",
        "2027-07-10T00:00",
        "2027-07-11T00:00",
        "sponsor day",
    )
    events_deposits.hold_deposit(db, ACTOR, "EV-1", 49_500, "2027-07-01", "H1")
    conflicts = events_bookings.schedule_conflicts(db, "EV-1")
    assert conflicts["has_conflicts"] is True
    assert [row["code"] for row in conflicts["overlapping_holds"]] == ["HOLD-1"]  # type: ignore[union-attr]
    with pytest.raises(LinenloopError) as exc:
        events_bookings.set_booking_status(db, ACTOR, "EV-1", "confirmed")
    assert code_of(exc) == "conflict"
    calendar = events_venues.venue_calendar(db, "FEST", "2027-07-01T00:00", "2027-08-01T00:00")
    # The draft is shown but does not collide until confirmed.
    assert calendar["has_conflicts"] is False
    assert len(calendar["bookings"]) == 1  # type: ignore[arg-type]


def test_venue_close_blocked_by_live_booking(db: Database) -> None:
    confirmed_booking(db)
    with pytest.raises(LinenloopError) as exc:
        events_venues.set_venue_status(db, ACTOR, "FEST", "closed")
    assert code_of(exc) == "state"
    assert "live booking" in str(exc.value)


def test_retired_item_cannot_join_package(db: Database) -> None:
    seeded(db)
    retire_item(db, ACTOR, "NAPKIN-E")
    events_packages.add_package(db, ACTOR, "P-NEW", "new", "gym")
    with pytest.raises(LinenloopError) as exc:
        events_packages.add_package_line(db, ACTOR, "P-NEW", "NAPKIN-E", 10, 10, 10)
    assert code_of(exc) == "state"


def test_package_and_window_listing(db: Database) -> None:
    confirmed_booking(db)
    packages = events_packages.list_packages(db)
    assert [(row["code"], row["line_count"]) for row in packages] == [("FEST-PACK", 3)]
    assert events_packages.list_packages(db, status="retired") == []
    events_windows.plan_window(
        db, ACTOR, "W1", "EV-1", "delivery", "2027-07-10T08:00", "2027-07-10T10:00"
    )
    windows = events_windows.list_windows(db, booking_code="EV-1")
    assert [row["code"] for row in windows] == ["W1"]
    assert events_windows.list_windows(db, status="completed") == []
    with pytest.raises(LinenloopError) as exc:
        events_windows.list_windows(db, status="exploded")
    assert code_of(exc) == "validation"


def test_towel_profile_retire_and_zero_visit_snapshot(db: Database) -> None:
    seeded(db)
    towel_profile(db)
    snapshot = events_towels.record_membership_snapshot(
        db, ACTOR, "GYM-TOWELS", "2027-07-11", members=1000, visits=0, towels_used=0
    )
    assert snapshot["actual_towels_per_visit_milli"] == 0
    retired = events_towels.retire_towel_profile(db, ACTOR, "GYM-TOWELS")
    assert retired["status"] == "retired"
    with pytest.raises(LinenloopError) as exc:
        events_towels.record_membership_snapshot(
            db, ACTOR, "GYM-TOWELS", "2027-07-12", 1000, 10, 10
        )
    assert code_of(exc) == "state"
    profiles = events_towels.list_towel_profiles(db, venue_code="GYM1")
    assert [row["code"] for row in profiles] == ["GYM-TOWELS"]


def test_overview_empty_period(db: Database) -> None:
    seeded(db)
    overview = events_reports.events_overview(db, "2028-01-01T00:00", "2028-02-01T00:00")
    assert overview["bookings_by_status"] == {}
    assert overview["rental_total_cents"] == 0
    assert overview["loss_rate_bps"] == 0
    assert overview["has_issues"] is False
    with pytest.raises(LinenloopError) as exc:
        events_reports.events_overview(db, "2028-02-01T00:00", "2028-01-01T00:00")
    assert code_of(exc) == "validation"


def test_utilisation_with_live_booking(db: Database) -> None:
    confirmed_booking(db)  # 12:00-23:00 = 660 minutes of 2027-07-10
    utilisation = events_reports.venue_utilisation(
        db, "FEST", "2027-07-10T00:00", "2027-07-11T00:00"
    )
    assert utilisation["live_bookings"] == 1
    assert utilisation["booked_minutes"] == 660
    assert utilisation["period_minutes"] == 1440
    assert utilisation["utilisation_bps"] == 4583


def test_settlement_after_partial_movements(db: Database) -> None:
    collected_booking(db)
    events_deposits.forfeit_deposit(
        db, ACTOR, "EV-1", CHARGES_CENTS, "2027-07-12", "F1", "graded harm"
    )
    events_deposits.release_deposit(db, ACTOR, "EV-1", 32_350, "2027-07-12", "R1")
    settlement = events_settlement.generate_settlement(db, ACTOR, "SET-1", "EV-1", "2027-07-12")
    assert settlement["deposit_held_cents"] == 0
    assert settlement["balance_due_cents"] == 16_000
    final = events_settlement.finalise_settlement(db, REVIEWER, "SET-1", "2027-07-13")
    assert final["status"] == "finalised"
    # A settled booking takes no new windows or holds.
    with pytest.raises(LinenloopError) as exc:
        events_windows.plan_window(
            db,
            ACTOR,
            "W-LATE",
            "EV-1",
            "collection",
            "2027-07-12T08:00",
            "2027-07-12T10:00",
        )
    assert code_of(exc) == "state"
    with pytest.raises(LinenloopError) as exc:
        events_deposits.hold_deposit(db, ACTOR, "EV-1", 100, "2027-07-13", "H9")
    assert code_of(exc) == "state"


def test_in_progress_needs_event_started(db: Database) -> None:
    confirmed_booking(db)
    events_windows.plan_window(
        db, ACTOR, "W1", "EV-1", "delivery", "2027-07-10T08:00", "2027-07-10T10:00"
    )
    events_windows.set_window_status(db, ACTOR, "W1", "completed", actual_at="2027-07-10T09:00")
    events_bookings.set_booking_status(db, ACTOR, "EV-1", "delivered")
    with pytest.raises(LinenloopError) as exc:
        events_bookings.set_booking_status(db, ACTOR, "EV-1", "in_progress")
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_bookings.set_booking_status(db, ACTOR, "EV-1", "in_progress", on="2027-07-10T11:00")
    assert code_of(exc) == "state"
    booking = events_bookings.set_booking_status(
        db, ACTOR, "EV-1", "in_progress", on="2027-07-10T12:00"
    )
    assert booking["status"] == "in_progress"


def test_delivered_without_count_uses_planned_for_loss(db: Database) -> None:
    delivered_booking(db)
    count = events_counts.get_count(db, "CNT-D1")
    assert count["phase"] == "delivery"
    assert len(count["lines"]) == 3
    variance = events_counts.count_variance(db, "EV-1")
    assert variance["collection_counted"] is False
    assert variance["has_harm"] is False


def test_overview_aggregates_multiple_bookings(db: Database) -> None:
    collected_booking(db)
    # A second, clean booking the following weekend at half scale:
    # 100 attendees is the package minimum: towels 40, sheets 10,
    # napkins 100; rental 40*60+10*150+100*25 = 6400.
    events_bookings.add_booking(
        db,
        ACTOR,
        "EV-2",
        "FEST",
        "FEST-01",
        "FEST-PACK",
        "Second weekend",
        "2027-07-17T12:00",
        "2027-07-17T23:00",
        100,
    )
    overview = events_reports.events_overview(db, "2027-07-01T00:00", "2027-08-01T00:00")
    assert overview["bookings_by_status"] == {"collected": 1, "draft": 1}
    assert overview["rental_total_cents"] == 16_000 + 6_400
    assert overview["expected_attendance"] == 350
    assert overview["pieces_planned"] == 375 + 150
    venues = {row["venue_code"]: row for row in overview["venues"]}  # type: ignore[union-attr]
    assert venues["FEST"]["bookings"] == 2
    assert venues["FEST"]["rental_cents"] == 22_400
    assert venues["GYM1"]["bookings"] == 0


def test_spa_towel_depth_and_snapshot(db: Database) -> None:
    seeded(db)
    events_venues.add_venue(db, ACTOR, "SPA1", "Hill Spa", "spa", 300)
    profile = events_towels.add_towel_profile(
        db,
        ACTOR,
        "SPA-TOWELS",
        "SPA1",
        "TOWEL-E",
        members=200,
        visits_per_member_week_milli=1000,
        towels_per_visit_milli=2000,
        peak_bps=20000,
        peak_days="sat,sun",
        turnaround_days=2,
        par_stock=500,
    )
    assert profile["venue_kind"] == "spa"
    # Sunday peak: daily ceil(200*1000*2000/7e6)=58, peak 116,
    # required 232, inside par.
    depth = events_towels.towel_depth(db, "SPA-TOWELS", "2027-07-11")
    assert depth["is_peak_day"] is True
    assert depth["required_depth"] == 232
    assert depth["has_shortfall"] is False
    # Monday ordinary: required 116.
    depth = events_towels.towel_depth(db, "SPA-TOWELS", "2027-07-12")
    assert depth["required_depth"] == 116


def test_count_spec_unknown_item_refused(db: Database) -> None:
    delivered_booking(db)
    with pytest.raises(LinenloopError) as exc:
        events_counts.record_count(
            db,
            ACTOR,
            "C-X",
            "EV-1",
            "collection",
            "2027-07-11T09:00",
            {
                "TOWEL-E": (92, 4, 2),
                "SHEET-E": (24, 1, 0),
                "NAPKIN-E": (230, 10, 0),
                "GHOST-E": (1, 0, 0),
            },
        )
    assert code_of(exc) == "validation"
    assert "unknown" in str(exc.value)


def test_window_inside_other_live_event_refused(db: Database) -> None:
    confirmed_booking(db)  # EV-1 live 12:00-23:00 at FEST
    events_bookings.add_booking(
        db,
        ACTOR,
        "EV-2",
        "FEST",
        "FEST-01",
        "FEST-PACK",
        "Next day",
        "2027-07-11T12:00",
        "2027-07-11T23:00",
        250,
    )
    # EV-2 delivery window inside EV-1's live event: refused even
    # though it ends before EV-2 starts and bays are free.
    with pytest.raises(LinenloopError) as exc:
        events_windows.plan_window(
            db,
            ACTOR,
            "W-X",
            "EV-2",
            "delivery",
            "2027-07-10T18:00",
            "2027-07-10T20:00",
        )
    assert code_of(exc) == "conflict"
    assert "inside live event EV-1" in str(exc.value)


def test_harm_by_item_report(db: Database) -> None:
    collected_booking(db)
    report = events_reports.harm_by_item(db, "2027-07-01T00:00", "2027-08-01T00:00")
    assert report["has_harm"] is True
    # Damage 3250 + loss 11400; late fees are not item harm.
    assert report["total_charges_cents"] == 14_650
    items = {item["item_code"]: item for item in report["items"]}  # type: ignore[union-attr]
    assert items["TOWEL-E"]["charges_cents"] == 8_400
    assert items["TOWEL-E"]["lost"] == 8
    assert items["TOWEL-E"]["loss_rate_bps"] == 800
    assert items["NAPKIN-E"]["damaged_minor"] == 10
    # Ordered by charges descending: towel, napkin, sheet.
    assert [item["item_code"] for item in report["items"]] == [  # type: ignore[union-attr]
        "TOWEL-E",
        "NAPKIN-E",
        "SHEET-E",
    ]
    empty = events_reports.harm_by_item(db, "2028-01-01T00:00", "2028-02-01T00:00")
    assert empty["items"] == []
    assert empty["has_harm"] is False


def test_deposit_statement_movements_in_order(db: Database) -> None:
    collected_booking(db)
    events_deposits.forfeit_deposit(
        db, ACTOR, "EV-1", CHARGES_CENTS, "2027-07-12", "F1", "graded harm"
    )
    events_deposits.release_deposit(db, ACTOR, "EV-1", 32_350, "2027-07-12", "R1")
    statement = events_deposits.deposit_statement(db, "EV-1")
    movements = statement["movements"]
    assert [m["kind"] for m in movements] == ["hold", "forfeit", "release"]  # type: ignore[union-attr]
    assert [m["amount_cents"] for m in movements] == [49_500, 17_150, 32_350]  # type: ignore[union-attr]
    assert [m["reference"] for m in movements] == ["HOLD-1", "F1", "R1"]  # type: ignore[union-attr]
    assert statement["holds_cents"] == statement["releases_cents"] + statement["forfeits_cents"]  # type: ignore[operator]
    assert statement["ledger_held_cents"] == 0
    assert statement["reconciled"] is True


def test_booking_list_filters(db: Database) -> None:
    collected_booking(db)
    assert [r["code"] for r in events_bookings.list_bookings(db, status="collected")] == ["EV-1"]
    assert events_bookings.list_bookings(db, venue_code="GYM1") == []
    with pytest.raises(LinenloopError) as exc:
        events_bookings.list_bookings(db, venue_code="NOPE")
    assert code_of(exc) == "not_found"
    with pytest.raises(LinenloopError) as exc:
        events_bookings.list_bookings(db, status="exploded")
    assert code_of(exc) == "validation"
