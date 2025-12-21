"""Exact money reconciliation: no cent or basis point is invented.

These tests recompute the identities from raw table sums rather
than trusting the domain's returned rows, across odd-cent inputs
chosen so naive per-line rounding would drift.
"""

from __future__ import annotations

import pytest

from civic_seed import SECOND, active_calloff, civic_world, disclosure_pack
from conftest import ACTOR
from linenloop import (
    civic_budgets,
    civic_calloffs,
    civic_credits,
    civic_disclosure,
    civic_housing,
    civic_overview,
    civic_voids,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError


def _sum(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["total"]) if row and row["total"] is not None else 0


def test_budget_allocation_sums_exactly(db: Database) -> None:
    civic_world(db)
    report = civic_budgets.budget_report(db, "BY-2027")
    # Budget 10000001 at 6000/2500/1500 bps: exact shares are
    # 6000000.6 / 2500000.25 / 1500000.15, so the leftover cent
    # goes to laundry, the largest remainder.
    allocated = {row["category"]: row["allocated_cents"] for row in report["allocations"]}
    assert allocated == {"laundry": 6_000_001, "packs": 2_500_000, "voids": 1_500_000}
    assert sum(allocated.values()) == 10_000_001
    assert report["allocated_cents"] == 10_000_001
    assert report["unallocated_cents"] == 0
    shares = {row["category"]: row["share_bps"] for row in report["allocations"]}
    assert sum(shares.values()) == 10000
    raw = _sum(
        db,
        "SELECT COALESCE(SUM(allocated_cents), 0) AS total"
        " FROM civic_budget_allocations WHERE budget_year_id = ?",
        (report["id"],),
    )
    assert raw == 10_000_001


def test_allocation_shares_must_sum_to_10000(db: Database) -> None:
    civic_world(db)
    with pytest.raises(ValidationError, match="shares sum to 9000 bps, not 10000"):
        civic_budgets.allocate_budget(db, ACTOR, "BY-2027", "laundry=6000,packs=3000")


def test_spend_caps_and_forecast(db: Database) -> None:
    civic_world(db)
    civic_budgets.add_spend_entry(
        db,
        ACTOR,
        "SP-1",
        "BY-2027",
        "laundry",
        "commitment",
        1_200_001,
        "2027-04-01",
        "CO-1",
        framework_code="FW-1",
    )
    civic_budgets.add_spend_entry(
        db,
        ACTOR,
        "SP-2",
        "BY-2027",
        "laundry",
        "actual",
        200_001,
        "2027-05-01",
        "INV-1",
        framework_code="FW-1",
    )
    report = civic_budgets.add_spend_entry(
        db,
        ACTOR,
        "SP-3",
        "BY-2027",
        "laundry",
        "credit",
        1,
        "2027-05-02",
        "CN-1",
    )
    assert report["committed_cents"] == 1_200_001
    assert report["spent_cents"] == 200_000
    # Outstanding commitments are spoken for: forecast is committed.
    assert report["forecast_cents"] == 1_200_001
    assert report["remaining_cents"] == 10_000_001 - 1_200_001
    laundry = next(row for row in report["allocations"] if row["category"] == "laundry")
    assert laundry["spent_cents"] == 200_000
    assert laundry["remaining_cents"] == 6_000_001 - 200_000
    with pytest.raises(ConflictError, match="past the 10000001 cent budget"):
        civic_budgets.add_spend_entry(
            db,
            ACTOR,
            "SP-4",
            "BY-2027",
            "packs",
            "commitment",
            9_000_000,
            "2027-06-01",
            "CO-9",
        )
    with pytest.raises(ConflictError, match="exceeds the 200000 cents spent"):
        civic_budgets.add_spend_entry(
            db,
            ACTOR,
            "SP-5",
            "BY-2027",
            "laundry",
            "credit",
            200_001,
            "2027-06-01",
            "CN-2",
        )
    with pytest.raises(ValidationError, match="has no allocation"):
        civic_budgets.add_spend_entry(
            db,
            ACTOR,
            "SP-6",
            "BY-2027",
            "catering",
            "actual",
            100,
            "2027-06-01",
            "INV-9",
        )
    with pytest.raises(ValidationError, match="outside budget year BY-2027"):
        civic_budgets.add_spend_entry(
            db,
            ACTOR,
            "SP-7",
            "BY-2027",
            "laundry",
            "actual",
            100,
            "2028-04-01",
            "INV-10",
        )


def test_budget_overlap_refused(db: Database) -> None:
    civic_world(db)
    with pytest.raises(ConflictError, match="already has budget year BY-2027"):
        civic_budgets.add_budget_year(
            db,
            ACTOR,
            "BY-X",
            "CNCL-01",
            "overlap",
            "2027-10-01",
            "2028-09-30",
            1_000_000,
        )


def test_programme_charged_reconciles_to_records(db: Database) -> None:
    civic_world(db)
    civic_voids.add_void(db, ACTOR, "VOID-1", "HP-1", "PROP-1", "2027-04-03")
    civic_voids.move_void(db, ACTOR, "VOID-1", "start", "2027-04-05")
    civic_voids.move_void(db, ACTOR, "VOID-1", "ready", "2027-04-13")
    civic_voids.issue_pack(db, ACTOR, "PACK-1", "HP-1", "PROP-2", "TEN-1", "2027-04-10", 24)
    civic_voids.move_pack(db, ACTOR, "PACK-1", "return", "2027-10-10", refund_bps=3333)
    programme = civic_housing.get_programme(db, "HP-1")
    # Refund 3333 bps of 12500 = 4166.25 -> 4166; net pack 8334.
    assert programme["packs"][0]["refund_cents"] == 4166
    assert programme["charged_cents"] == 45_000 + 8334
    raw = _sum(
        db,
        "SELECT COALESCE(SUM(charge_cents), 0) AS total FROM civic_voids"
        " WHERE programme_id = ? AND status IN ('ready', 'relet')",
        (programme["id"],),
    ) + _sum(
        db,
        "SELECT COALESCE(SUM(charge_cents - refund_cents), 0) AS total"
        " FROM civic_tenancy_packs WHERE programme_id = ?",
        (programme["id"],),
    )
    assert programme["charged_cents"] == raw


def test_calloff_lines_and_framework_committed_raw(db: Database) -> None:
    civic_world(db)
    active_calloff(db)
    civic_calloffs.move_calloff(
        db, ACTOR, "CO-1", "deliver", amount_cents=1_200_001, on="2027-12-01"
    )
    calloff = civic_calloffs.get_calloff(db, "CO-1")
    raw_lines = _sum(
        db,
        "SELECT COALESCE(SUM(line_cents), 0) AS total FROM civic_calloff_lines"
        " WHERE calloff_id = ?",
        (calloff["id"],),
    )
    assert raw_lines == calloff["value_cents"] == calloff["delivered_cents"]


def test_kpi_credit_odd_charge_rounds_once(db: Database) -> None:
    civic_world(db)
    period = civic_credits.record_period(
        db,
        ACTOR,
        "KP-ODD",
        "KPI-OT",
        "2027-04-01",
        "2027-04-30",
        970,
        1000,
        1_200_001,
        "2027-05-05",
    )
    # 125 bps of 1200001 = 15000.0125 -> 15000, rounded once.
    assert period["credit_bps"] == 125
    assert period["credit_cents"] == 15_000


def test_overview_ready_rules(db: Database) -> None:
    civic_world(db)
    active_calloff(db)
    disclosure_pack(db)  # due 2027-04-30, still in review
    overview = civic_overview.civic_overview(db, "2027-04-15")
    assert overview["active_frameworks"] == 1
    assert overview["framework_committed_cents"] == 1_200_001
    assert overview["open_disclosures"] == 1
    assert overview["overdue_disclosures"] == 0
    assert overview["ready"] is True
    # Past the due date the same pack makes the digest not ready.
    overview = civic_overview.civic_overview(db, "2027-05-01")
    assert overview["overdue_disclosures"] == 1
    assert overview["ready"] is False
    civic_disclosure.move_disclosure(db, SECOND, "FOI-1", "released", on="2027-05-02")
    assert civic_overview.civic_overview(db, "2027-05-03")["ready"] is True
