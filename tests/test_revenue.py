"""Revenue schedules, recognition entries, deferred reconciliation."""

from __future__ import annotations

from datetime import date

import pytest

from finance2_seed import ACTOR, issued_invoice
from linenloop import finance2_common as fc
from linenloop import finance2_reports, revenue, revenue_recognition
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_cumulative_shares_sum_exactly() -> None:
    assert fc.cumulative_shares(10000, [17, 28, 14]) == [2881, 4746, 2373]
    assert fc.cumulative_shares(10001, [1, 1, 1]) == [3334, 3333, 3334]
    assert fc.cumulative_shares(1, [1, 1, 1]) == [0, 1, 0]
    for total in (0, 1, 99, 100, 12345):
        shares = fc.cumulative_shares(total, [31, 28, 31, 30])
        assert sum(shares) == total
    with pytest.raises(ValidationError, match="positive"):
        fc.cumulative_shares(100, [1, 0])


def test_schedule_periods_by_days_and_months() -> None:
    lines = revenue.schedule_periods(
        date(2027, 1, 15), date(2027, 3, 14), 10000, "straight_line_days"
    )
    assert [(str(s), str(e), d, a) for s, e, d, a in lines] == [
        ("2027-01-15", "2027-01-31", 17, 2881),
        ("2027-02-01", "2027-02-28", 28, 4746),
        ("2027-03-01", "2027-03-14", 14, 2373),
    ]
    monthly = revenue.schedule_periods(
        date(2027, 1, 15), date(2027, 3, 14), 10001, "straight_line_months"
    )
    assert [amount for _s, _e, _d, amount in monthly] == [3334, 3333, 3334]
    leap = revenue.schedule_periods(date(2028, 2, 1), date(2028, 2, 29), 2900, "straight_line_days")
    assert leap[0][2] == 29
    assert leap[0][3] == 2900


def make_schedule(db: Database, code: str = "REV-1", total: int = 10000) -> dict:
    schedule = revenue.create_schedule(
        db,
        ACTOR,
        code,
        "Annual service contract",
        total,
        "2027-01-15",
        "2027-03-14",
        "straight_line_days",
    )
    return revenue.activate_schedule(db, ACTOR, code) if schedule else schedule


def test_recognition_chain_reconciles_to_zero(db: Database) -> None:
    make_schedule(db)
    first = revenue_recognition.recognize_due(db, ACTOR, "REV-1", "2027-02-15")
    assert first["recognized_now_cents"] == 2881
    assert first["deferred_cents"] == 7119
    entry = first["entries_created"][0]
    assert entry["code"] == "REV-1-2027-01"
    assert entry["deferred_before_cents"] == 10000
    assert entry["deferred_after_cents"] == 7119
    # Nothing new is due until February ends; recognising again is
    # an exact no-op, not a duplicate entry.
    noop = revenue_recognition.recognize_due(db, ACTOR, "REV-1", "2027-02-20")
    assert noop["entries_created"] == []
    rest = revenue_recognition.recognize_due(db, ACTOR, "REV-1", "2027-03-14")
    assert rest["recognized_now_cents"] == 7119
    assert rest["status"] == "completed"
    assert rest["deferred_cents"] == 0
    entries = revenue_recognition.list_entries(db, "REV-1")
    assert [e["amount_cents"] for e in entries] == [2881, 4746, 2373]
    assert entries[-1]["deferred_after_cents"] == 0
    report = revenue_recognition.deferred_report(db, "2027-03-31")
    assert report["total_cents"] == 10000
    assert report["recognized_cents"] == 10000
    assert report["deferred_cents"] == 0
    assert report["unreconciled"] == []
    period = revenue_recognition.recognition_in_period(db, "2027-03-01", "2027-03-31")
    assert period["total_cents"] == 7119


def test_reverse_latest_entry_only(db: Database) -> None:
    make_schedule(db)
    revenue_recognition.recognize_due(db, ACTOR, "REV-1", "2027-03-14")
    with pytest.raises(ConflictError, match="reverse in reverse order"):
        revenue_recognition.reverse_entry(db, ACTOR, "REV-1-2027-01", "too early")
    reversed_ = revenue_recognition.reverse_entry(
        db, ACTOR, "REV-1-2027-03", "service not delivered"
    )
    assert reversed_["status"] == "reversed"
    schedule = revenue.get_schedule(db, "REV-1")
    assert schedule["status"] == "active"
    assert schedule["deferred_cents"] == 2373
    # Re-recognising writes a new suffixed entry; history stands.
    again = revenue_recognition.recognize_due(db, ACTOR, "REV-1", "2027-03-20")
    assert again["entries_created"][0]["code"] == "REV-1-2027-03-2"
    assert again["deferred_cents"] == 0
    assert again["status"] == "completed"


def test_schedule_against_invoice_is_capped(db: Database) -> None:
    issued_invoice(db)  # total 1850
    revenue.create_schedule(
        db,
        ACTOR,
        "REV-1",
        "Prepaid rental",
        1500,
        "2027-02-01",
        "2027-04-30",
        "straight_line_months",
        invoice_code="INV-1",
    )
    with pytest.raises(ConflictError, match="over the invoice total"):
        revenue.create_schedule(
            db,
            ACTOR,
            "REV-2",
            "More",
            351,
            "2027-02-01",
            "2027-04-30",
            "straight_line_months",
            invoice_code="INV-1",
        )
    schedule = revenue.get_schedule(db, "REV-1")
    assert schedule["customer_code"] == "HTL-01"
    assert schedule["invoice_code"] == "INV-1"
    assert [line["amount_cents"] for line in schedule["lines"]] == [500, 500, 500]


def test_cancel_rules(db: Database) -> None:
    revenue.create_schedule(
        db,
        ACTOR,
        "REV-1",
        "Draft",
        900,
        "2027-01-01",
        "2027-03-31",
        "straight_line_months",
    )
    with pytest.raises(StateError, match="not active"):
        revenue_recognition.recognize_due(db, ACTOR, "REV-1", "2027-02-01")
    cancelled = revenue.cancel_schedule(db, ACTOR, "REV-1", "contract withdrawn")
    assert cancelled["status"] == "cancelled"
    make_schedule(db, "REV-2")
    revenue_recognition.recognize_due(db, ACTOR, "REV-2", "2027-02-01")
    with pytest.raises(ConflictError, match="reverse those entries"):
        revenue.cancel_schedule(db, ACTOR, "REV-2", "changed mind")


def test_waterfall_names_overdue_pending(db: Database) -> None:
    make_schedule(db)
    waterfall = finance2_reports.revenue_waterfall(db, "2027-02-15", 3)
    assert waterfall["overdue_pending_cents"] == 2881
    assert waterfall["months"][0] == {
        "month": "2027-02",
        "amount_cents": 2881 + 4746,
        "cumulative_cents": 7627,
    }
    assert waterfall["months"][1]["amount_cents"] == 2373
    assert waterfall["total_pending_cents"] == 10000
    assert waterfall["beyond_horizon_cents"] == 0
    short = finance2_reports.revenue_waterfall(db, "2027-01-20", 1)
    assert short["beyond_horizon_cents"] == 4746 + 2373


def test_deferred_report_as_of_excludes_future_entries(db: Database) -> None:
    make_schedule(db)
    revenue_recognition.recognize_due(db, ACTOR, "REV-1", "2027-03-14")
    report = revenue_recognition.deferred_report(db, "2027-02-28")
    # Entries recognised on 2027-03-14 are not recognised as of Feb.
    assert report["recognized_cents"] == 0
    assert report["deferred_cents"] == 10000
    assert revenue.list_schedules(db, status="completed")[0]["code"] == "REV-1"
