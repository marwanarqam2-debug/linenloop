"""Tender price build-ups and margin guardrails, exact cents and bps."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import margin_guardrails as guard
from linenloop import margin_quotes as quotes
from linenloop import tender_pricing, tenders
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.tenders_common import allocate_exact, bps_of, margin_bps, price_for_margin


@pytest.mark.parametrize(
    "amount,bps,expected",
    [
        (6600000, 500, 330000),
        (8662500, 1000, 866250),
        (101, 5000, 51),
        (-101, 5000, -51),
        (1000000, 0, 0),
    ],
)
def test_bps_of_half_up(amount: int, bps: int, expected: int) -> None:
    assert bps_of(amount, bps) == expected


@pytest.mark.parametrize(
    "revenue,cost,expected",
    [
        (1000000, 800000, 2000),
        (7796250, 6930000, 1111),
        (100, 101, -100),
    ],
)
def test_margin_bps_floors(revenue: int, cost: int, expected: int) -> None:
    assert margin_bps(revenue, cost) == expected


def test_price_for_margin_rounds_up() -> None:
    assert price_for_margin(6930000, 2000) == 8662500
    assert price_for_margin(101, 3333) == 152  # 151.49.. would miss the margin
    assert margin_bps(152, 101) >= 3333 > margin_bps(151, 101)
    with pytest.raises(ValidationError):
        price_for_margin(100, 10000)


@pytest.mark.parametrize(
    "total,quantities,expected",
    [
        (10001, [("A", 1), ("B", 1), ("C", 1)], {"A": 3334, "B": 3334, "C": 3333}),
        (100, [("A", 1), ("B", 2), ("C", 3)], {"A": 17, "B": 33, "C": 50}),
        (-10001, [("A", 1), ("B", 1), ("C", 1)], {"A": -3334, "B": -3334, "C": -3333}),
        (0, [("A", 5)], {"A": 0}),
        (
            999983,
            [("A", 7), ("B", 11), ("C", 13), ("D", 17)],
            {"A": 145831, "B": 229163, "C": 270829, "D": 354160},
        ),
    ],
)
def test_allocate_exact_reconciles(
    total: int, quantities: list[tuple[str, int]], expected: dict[str, int]
) -> None:
    result = allocate_exact(total, quantities)
    assert result == expected
    assert sum(result.values()) == total


def test_allocate_exact_refuses_degenerate() -> None:
    with pytest.raises(ValidationError, match="sum to zero"):
        allocate_exact(100, [("A", 0)])
    with pytest.raises(ValidationError, match="distinct"):
        allocate_exact(100, [("A", 1), ("A", 2)])


def _buildup(db: Database) -> None:
    tenders.add_tender(
        db,
        ACTOR,
        "T-1",
        "Hotel group",
        "2027-03-01",
        prospect_name="Grand",
        estimated_pieces=60000,
        term_months=36,
    )
    tender_pricing.create_buildup(
        db, ACTOR, "B-1", "T-1", contingency_bps=500, target_margin_bps=2000, discount_bps=1000
    )
    tender_pricing.add_cost_line(db, ACTOR, "B-1", "labour", 1000, 5000)
    tender_pricing.add_cost_line(db, ACTOR, "B-1", "chemicals", 2000, 300)
    tender_pricing.add_cost_line(db, ACTOR, "B-1", "transport", 500, 2000)


def test_buildup_arithmetic_exact(db: Database) -> None:
    _buildup(db)
    buildup = tender_pricing.get_buildup(db, "B-1")
    assert buildup["annual_cost_cents"] == 6600000
    assert buildup["contingency_cents"] == 330000
    assert buildup["price_before_discount_cents"] == 8662500
    assert buildup["discount_cents"] == 866250
    assert buildup["annual_price_cents"] == 7796250
    assert buildup["margin_bps"] == 1111
    summary = tender_pricing.buildup_summary(db, "B-1")
    assert summary["total_cost_cents"] == 6930000
    assert summary["term_value_cents"] == 23388750
    assert summary["price_per_piece_cents"] == 129.94
    assert summary["discount_erodes_margin_bps"] == 889
    shares = {row["driver"]: row["share_bps"] for row in summary["driver_shares"]}
    assert shares == {"chemicals": 909, "labour": 7575, "transport": 1515}


def test_buildup_sensitivity_and_terms(db: Database) -> None:
    _buildup(db)
    rows = tender_pricing.price_sensitivity(db, "B-1", [0, 500, 1000])
    assert [(r["annual_price_cents"], r["margin_bps"]) for r in rows] == [
        (8662500, 2000),
        (8229375, 1578),
        (7796250, 1111),
    ]
    updated = tender_pricing.set_buildup_terms(db, ACTOR, "B-1", discount_bps=0)
    assert updated["annual_price_cents"] == 8662500 and updated["margin_bps"] == 2000
    with pytest.raises(StateError, match="no build-up terms"):
        tender_pricing.set_buildup_terms(db, ACTOR, "B-1")


def test_buildup_finalise_supersedes_and_freezes(db: Database) -> None:
    _buildup(db)
    tender_pricing.finalise_buildup(db, ACTOR, "B-1")
    with pytest.raises(StateError, match="only drafts change"):
        tender_pricing.add_cost_line(db, ACTOR, "B-1", "energy", 10, 100)
    tender_pricing.create_buildup(db, ACTOR, "B-2", "T-1")
    with pytest.raises(StateError, match="no cost lines"):
        tender_pricing.finalise_buildup(db, ACTOR, "B-2")
    tender_pricing.add_cost_line(db, ACTOR, "B-2", "labour", 10, 5000)
    tender_pricing.finalise_buildup(db, ACTOR, "B-2")
    assert tender_pricing.get_buildup(db, "B-1")["status"] == "superseded"
    assert tender_pricing.get_buildup(db, "B-2")["status"] == "final"
    finals = tender_pricing.list_buildups(db, tender_code="T-1", status="final")
    assert [row["code"] for row in finals] == ["B-2"]


def _guardrails(db: Database) -> None:
    guard.add_margin_band(db, ACTOR, "LOW", "Thin", -10000, 1499, "director", requires_second=True)
    guard.add_margin_band(
        db, ACTOR, "MID", "Standard", 1500, 2499, "manager", max_discount_bps=1000
    )
    guard.add_margin_band(db, ACTOR, "HIGH", "Healthy", 2500, 10000, "rep", max_discount_bps=500)
    guard.set_discount_authority(
        db, ACTOR, "rep", 500, max_value_cents=1000000, min_margin_bps=1500
    )
    guard.set_discount_authority(db, ACTOR, "manager", 1000, min_margin_bps=1000)


def test_margin_bands_cannot_overlap(db: Database) -> None:
    _guardrails(db)
    with pytest.raises(ConflictError, match="overlaps active band MID"):
        guard.add_margin_band(db, ACTOR, "X", "Overlap", 2000, 3000, "manager")
    guard.retire_margin_band(db, ACTOR, "MID")
    band = guard.add_margin_band(db, ACTOR, "MID2", "Replacement", 1500, 2499, "manager")
    assert band["status"] == "active"


@pytest.mark.parametrize(
    "revenue,cost,discount,role,band,exception",
    [
        (1000000, 800000, 300, "rep", "MID", False),  # margin 2000, within authority
        (1000000, 800000, 800, "rep", "MID", True),  # discount beyond rep authority
        (2000000, 1900000, 0, "rep", "LOW", True),  # margin 500: second + floor
        (1000000, 700000, 400, "rep", "HIGH", False),  # margin 3000
        (1000000, 700000, 600, "manager", "HIGH", True),  # band discount cap 500
        (2000000, 1600000, 300, "rep", "MID", True),  # value beyond rep limit
    ],
)
def test_evaluate_quote(
    db: Database, revenue: int, cost: int, discount: int, role: str, band: str, exception: bool
) -> None:
    _guardrails(db)
    verdict = quotes.evaluate_quote(db, revenue, cost, discount, role)
    assert verdict["band_code"] == band
    assert verdict["exception_required"] is exception
    assert verdict["approvals_needed"] == (2 if exception else 1)


def test_standard_quote_one_second_person(db: Database) -> None:
    _guardrails(db)
    quote = quotes.request_quote_approval(
        db, "sam", "Q-1", "tender", "T-1", 1000000, 800000, discount_bps=300, requester_role="rep"
    )
    assert quote["status"] == "pending" and quote["exception_required"] == 0
    assert quote["band_code"] == "MID" and quote["required_role"] == "manager"
    with pytest.raises(ConflictError, match="second person"):
        quotes.approve_quote(db, "sam", "Q-1", "manager")
    with pytest.raises(StateError, match="needs a manager approver"):
        quotes.approve_quote(db, "pat", "Q-1", "rep")
    approved = quotes.approve_quote(db, "pat", "Q-1", "manager")
    assert approved["status"] == "approved" and approved["first_approver"] == "pat"


def test_exception_quote_needs_two_distinct_approvers(db: Database) -> None:
    _guardrails(db)
    quote = quotes.request_quote_approval(
        db, "sam", "Q-2", "tender", "T-1", 2000000, 1900000, requester_role="rep"
    )
    assert quote["exception_required"] == 1 and quote["required_role"] == "director"
    assert "second approver" in quote["exception_reason"]
    first = quotes.approve_quote(db, "pat", "Q-2", "director")
    assert first["status"] == "awaiting_second"
    with pytest.raises(ConflictError, match="second person"):
        quotes.approve_quote(db, "pat", "Q-2", "finance")
    with pytest.raises(ConflictError, match="second person"):
        quotes.approve_quote(db, "sam", "Q-2", "finance")
    approved = quotes.approve_quote(db, "jo", "Q-2", "finance")
    assert approved["status"] == "approved"
    assert approved["first_approver"] == "pat" and approved["second_approver"] == "jo"
    assert quotes.approval_queue(db) == []


def test_quote_rejection_and_summary(db: Database) -> None:
    _guardrails(db)
    quotes.request_quote_approval(db, "sam", "Q-1", "contract", "C-1", 1000000, 800000)
    rejected = quotes.reject_quote(db, "pat", "Q-1", note="margin too thin for risk")
    assert rejected["status"] == "rejected"
    with pytest.raises(StateError, match="cannot be approved"):
        quotes.approve_quote(db, "jo", "Q-1", "manager")
    summary = quotes.guardrail_summary(db)
    assert summary["active_bands"] == 3 and summary["quotes_by_status"] == {"rejected": 1}
    assert len(summary["authorities"]) == 2


def test_unbanded_margin_is_exception_requiring_finance(db: Database) -> None:
    verdict = quotes.evaluate_quote(db, 1000000, 800000, 0, "rep")
    assert verdict["band_code"] is None and verdict["required_role"] == "finance"
    assert verdict["exception_required"] is True
    assert any("no active band" in reason for reason in verdict["exception_reasons"])
    assert any("no discount authority" in reason for reason in verdict["exception_reasons"])


def test_buildup_line_replace_and_remove(db: Database) -> None:
    _buildup(db)
    tender_pricing.add_cost_line(db, ACTOR, "B-1", "labour", 1000, 6000)
    assert tender_pricing.get_buildup(db, "B-1")["annual_cost_cents"] == 7600000
    tender_pricing.remove_cost_line(db, ACTOR, "B-1", "transport")
    assert tender_pricing.get_buildup(db, "B-1")["annual_cost_cents"] == 6600000
    with pytest.raises(Exception, match="has no transport line"):
        tender_pricing.remove_cost_line(db, ACTOR, "B-1", "transport")


def test_band_coverage_gaps(db: Database) -> None:
    assert quotes.band_coverage_gaps(db) == [{"gap_from_bps": -10000, "gap_to_bps": 10000}]
    _guardrails(db)
    assert quotes.band_coverage_gaps(db) == []
    guard.retire_margin_band(db, ACTOR, "MID")
    assert quotes.band_coverage_gaps(db) == [{"gap_from_bps": 1500, "gap_to_bps": 2499}]


def test_compare_buildups_and_stale_quotes(db: Database) -> None:
    _buildup(db)
    tender_pricing.create_buildup(
        db, ACTOR, "B-9", "T-1", contingency_bps=500, target_margin_bps=2000, discount_bps=0
    )
    tender_pricing.add_cost_line(db, ACTOR, "B-9", "labour", 1000, 5500)
    comparison = tender_pricing.compare_buildups(db, "B-1", "B-9")
    assert comparison["annual_cost_delta_cents"] == 5500000 - 6600000
    deltas = {row["driver"]: row["delta_cents"] for row in comparison["driver_deltas"]}
    assert deltas == {"chemicals": -600000, "labour": 500000, "transport": -1000000}
    _guardrails(db)
    quotes.request_quote_approval(db, "sam", "Q-OLD", "tender", "T-1", 1000000, 800000)
    assert quotes.stale_quotes(db, older_than_days=0) == []  # created today
    assert [row["code"] for row in quotes.stale_quotes(db, older_than_days=-0)] == []
