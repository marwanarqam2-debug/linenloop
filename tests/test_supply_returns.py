"""Returns centre: capacity, counting variance, grading, routing."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import inventory, returns_centres, returns_grading, returns_intakes, returns_reports
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError
from supply_seed import seed_centre, seed_counted_intake, seed_intake

GRADES = {"a": 70, "b": 20, "c": 6, "d": 4}


def test_centre_lifecycle(db: Database) -> None:
    seed_centre(db)
    centre = returns_centres.get_centre(db, "CTR-1")
    assert centre["wash_cents_per_piece"] == 35
    assert centre["plant_code"] == "NORTH"
    seed_intake(db)
    with pytest.raises(ConflictError, match="open intake"):
        returns_centres.set_centre_status(db, ACTOR, "CTR-1", "closed")
    returns_reports.advance_intake(
        db, ACTOR, "RET-1", "cancel", "2027-02-01T11:00", reason="sent in error"
    )
    assert returns_centres.set_centre_status(db, ACTOR, "CTR-1", "paused")["status"] == ("paused")
    with pytest.raises(StateError, match="is paused"):
        seed_intake(db, "RET-2")
    returns_centres.set_centre_status(db, ACTOR, "CTR-1", "active")
    assert returns_centres.set_centre_status(db, ACTOR, "CTR-1", "closed")["status"] == ("closed")


def test_intake_capacity_and_sources(db: Database) -> None:
    seed_centre(db, daily_capacity_pieces=150)
    seed_intake(db, pieces=100)
    with pytest.raises(ConflictError, match="grades 150 pieces a day; 100 are declared"):
        seed_intake(db, "RET-2", pieces=60)
    seed_intake(db, "RET-2", pieces=50)
    with pytest.raises(ConflictError, match="needs a supplier"):
        returns_intakes.open_intake(
            db,
            ACTOR,
            "RET-3",
            "CTR-1",
            "supplier_reject",
            "2027-02-02T09:00",
            10,
        )
    with pytest.raises(ConflictError, match="carries no customer"):
        returns_intakes.open_intake(
            db,
            ACTOR,
            "RET-3",
            "CTR-1",
            "plant_reject",
            "2027-02-02T09:00",
            10,
            customer_code="HTL-01",
        )
    row = returns_intakes.open_intake(
        db,
        ACTOR,
        "RET-3",
        "CTR-1",
        "supplier_reject",
        "2027-02-02T09:00",
        10,
        supplier_code="CHEMCO",
    )
    assert row["supplier_code"] == "CHEMCO"
    assert row["variance_pieces"] is None


def test_counting_variance_reconciles_before_grading(db: Database) -> None:
    seed_centre(db)
    seed_intake(db, pieces=100)
    row = returns_intakes.count_intake(db, ACTOR, "RET-1", 97, "2027-02-01T10:00")
    assert row["variance_pieces"] == -3
    assert row["line_pieces"] == 100
    # Lines (100) disagree with the count (97): grading is refused.
    with pytest.raises(ConflictError, match="lines total 100 pieces but 97 were counted"):
        returns_grading.grade_line(
            db, ACTOR, "RET-1", "SHT-Q", GRADES, "2027-02-01T11:00", reason="torn"
        )
    with pytest.raises(StateError, match="counting needs received"):
        returns_intakes.count_intake(db, ACTOR, "RET-1", 100, "2027-02-01T10:30")


def test_grading_rules(db: Database) -> None:
    seed_centre(db)
    seed_counted_intake(db)
    with pytest.raises(ConflictError, match="exactly a, b, c and d"):
        returns_grading.grade_line(db, ACTOR, "RET-1", "SHT-Q", {"a": 100}, "2027-02-01T11:00")
    with pytest.raises(ConflictError, match="grades sum to 99"):
        returns_grading.grade_line(
            db,
            ACTOR,
            "RET-1",
            "SHT-Q",
            {"a": 70, "b": 20, "c": 6, "d": 3},
            "2027-02-01T11:00",
            reason="torn",
        )
    with pytest.raises(ConflictError, match="needs a reason"):
        returns_grading.grade_line(db, ACTOR, "RET-1", "SHT-Q", GRADES, "2027-02-01T11:00")
    with pytest.raises(ConflictError, match="contaminated pieces grade d"):
        returns_grading.grade_line(
            db,
            ACTOR,
            "RET-1",
            "SHT-Q",
            {"a": 100, "b": 0, "c": 0, "d": 0},
            "2027-02-01T11:00",
            contaminated=True,
        )
    row = returns_grading.grade_line(
        db, ACTOR, "RET-1", "SHT-Q", GRADES, "2027-02-01T11:00", reason="torn"
    )
    assert row["status"] == "graded"
    with pytest.raises(StateError, match="grading needs a counted intake"):
        returns_grading.grade_line(
            db, ACTOR, "RET-1", "SHT-Q", GRADES, "2027-02-01T12:00", reason="torn"
        )


def _graded(db: Database, contaminated: bool = False) -> None:
    seed_counted_intake(db)
    returns_grading.grade_line(
        db,
        ACTOR,
        "RET-1",
        "SHT-Q",
        GRADES,
        "2027-02-01T11:00",
        reason="torn",
        contaminated=contaminated,
    )


def test_routing_prices_and_stock_moves(db: Database) -> None:
    seed_centre(db)
    # 100 sheets sit at the customer; routing moves them by grade.
    inventory.receive_stock(db, ACTOR, "SHT-Q", 100)
    inventory.move_stock(db, ACTOR, "SHT-Q", "plant", "customer", 100, customer_code="HTL-01")
    _graded(db)
    dispositions = returns_grading.route_dispositions(
        db, ACTOR, "RET-1", "customer", "2027-02-01T12:00"
    )
    by_grade = {row["grade"]: row for row in dispositions}
    assert by_grade["a"]["disposition"] == "wash"
    assert by_grade["a"]["handling_cents"] == 70 * 35
    assert by_grade["b"]["handling_cents"] == 20 * 180
    assert by_grade["c"]["handling_cents"] == 6 * 20
    assert by_grade["d"]["handling_cents"] == 4 * 90
    assert by_grade["a"]["code"] == "RET-1-SHT-Q-a"
    assert inventory.pool_balance(db, "SHT-Q", "customer", customer_code="HTL-01") == 0
    assert inventory.pool_balance(db, "SHT-Q", "wash", plant_code="NORTH") == 70
    assert inventory.pool_balance(db, "SHT-Q", "repair", plant_code="NORTH") == 20
    assert inventory.pool_balance(db, "SHT-Q", "plant", plant_code="NORTH") == 6
    assert inventory.pool_balance(db, "SHT-Q", "retired", plant_code="NORTH") == 4
    assert returns_intakes.get_intake(db, "RET-1")["status"] == "dispositioned"
    with pytest.raises(StateError, match="routing needs graded"):
        returns_grading.route_dispositions(db, ACTOR, "RET-1", "none", "2027-02-01T13:00")


def test_routing_stock_guards(db: Database) -> None:
    seed_centre(db)
    _graded(db)
    # No stock at the customer: the whole route refuses, nothing moves.
    with pytest.raises(ConflictError, match="insufficient SHT-Q stock in customer"):
        returns_grading.route_dispositions(db, ACTOR, "RET-1", "customer", "2027-02-01T12:00")
    assert returns_intakes.get_intake(db, "RET-1")["status"] == "graded"
    assert returns_grading.list_dispositions(db, "RET-1") == []
    # Explicit none: pieces were never in stock.
    dispositions = returns_grading.route_dispositions(
        db, ACTOR, "RET-1", "none", "2027-02-01T12:00"
    )
    assert len(dispositions) == 4
    assert all(row["stock_from"] == "none" for row in dispositions)


def test_disposition_completion_and_close(db: Database) -> None:
    seed_centre(db)
    _graded(db, contaminated=True)
    returns_grading.route_dispositions(db, ACTOR, "RET-1", "none", "2027-02-01T12:00")
    # Contaminated disposal completes before wash pieces travel.
    with pytest.raises(ConflictError, match="contaminated disposal"):
        returns_grading.complete_disposition(db, ACTOR, "RET-1-SHT-Q-a", "WB-1", "2027-02-01T13:00")
    row = returns_grading.complete_disposition(
        db, ACTOR, "RET-1-SHT-Q-d", "CERT-9", "2027-02-01T13:00"
    )
    assert row["status"] == "completed"
    assert row["destination_ref"] == "CERT-9"
    with pytest.raises(ConflictError, match="incomplete disposition"):
        returns_reports.advance_intake(db, ACTOR, "RET-1", "close", "2027-02-01T14:00")
    for grade in "abc":
        returns_grading.complete_disposition(
            db, ACTOR, f"RET-1-SHT-Q-{grade}", "REF-1", "2027-02-01T14:00"
        )
    row = returns_reports.advance_intake(db, ACTOR, "RET-1", "close", "2027-02-01T15:00")
    assert row["status"] == "closed"
    assert row["closed_at"] == "2027-02-01T15:00:00"


def test_yield_report_and_backlog(db: Database) -> None:
    seed_centre(db)
    _graded(db)
    returns_grading.route_dispositions(db, ACTOR, "RET-1", "none", "2027-02-01T12:00")
    seed_intake(db, "RET-OLD", pieces=10)
    report = returns_reports.yield_report(db, "2027-02-01", "2027-02-28", "2027-02-10T09:00", 7)
    assert report["pieces_graded"] == 100
    grades = {row["grade"]: row for row in report["grades"]}
    assert grades["a"]["pieces"] == 70
    assert grades["a"]["share_bps"] == 7000
    # Replacement 2400c: A 90% -> 70*2160, B 60% -> 20*1440, C 25% -> 6*600.
    assert grades["a"]["recovery_cents"] == 151200
    assert grades["b"]["recovery_cents"] == 28800
    assert grades["c"]["recovery_cents"] == 3600
    assert grades["d"]["recovery_cents"] == 0
    assert report["recovery_cents"] == 183600
    assert report["handling_cents"] == 70 * 35 + 20 * 180 + 6 * 20 + 4 * 90
    assert report["net_cents"] == 183600 - report["handling_cents"]
    # Both intakes are open and 9 days old at as_of; max age is 7.
    assert {row["code"] for row in report["backlog"]} == {"RET-1", "RET-OLD"}
    assert all(row["age_days"] == 9 for row in report["backlog"])
    report = returns_reports.yield_report(db, "2027-02-01", "2027-02-28", "2027-02-05T09:00", 7)
    assert report["backlog"] == []
