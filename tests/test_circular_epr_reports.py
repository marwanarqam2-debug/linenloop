"""Circular EPR fees, diversion/circularity reports, scorecards, overview."""

from __future__ import annotations

import pytest

from circular_seed import (
    EPR_FEE_CENTS,
    SECOND,
    circular_world,
    settled_epr,
    shipped,
    verified_output,
)
from conftest import ACTOR
from linenloop import (
    circular_common,
    circular_epr,
    circular_overview,
    circular_reports,
    circular_scorecards,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_epr_fee_exact_with_eco_discount(db: Database) -> None:
    settled_epr(db)
    detail = circular_epr.obligation_detail(db, "EPR-GB-1")
    assert detail["discount_bps"] == 1000
    assert detail["placed_grams"] == 1_000_000
    assert detail["fee_cents"] == EPR_FEE_CENTS
    assert detail["paid_cents"] == EPR_FEE_CENTS
    assert detail["outstanding_cents"] == 0
    assert detail["status"] == "settled"
    assert len(detail["placements"]) == 2


def test_epr_fee_single_rounding_from_total() -> None:
    # Splitting a placement never changes the fee: 1,500 grams at
    # 85 cents/kg is 127.5 cents, rounded once to 128 either way.
    assert circular_common.fee_cents_for(1500, 85, 0) == 128
    assert circular_common.discount_bps_for(8000) == 2000
    assert circular_common.discount_bps_for(7999) == 1000
    assert circular_common.discount_bps_for(2000) == 500
    assert circular_common.discount_bps_for(1999) == 0


def test_epr_duplicate_duty_and_placement_rules(db: Database) -> None:
    circular_epr.add_obligation(db, ACTOR, "EPR-1", "GB", "towels", "2027-01-01", "2027-03-31", 50)
    with pytest.raises(ConflictError, match="already covers GB towels"):
        circular_epr.add_obligation(
            db, ACTOR, "EPR-2", "GB", "towels", "2027-01-01", "2027-03-31", 50
        )
    with pytest.raises(ValidationError, match="outside obligation period"):
        circular_epr.add_placement(db, ACTOR, "EPR-1", "2027-04-01", 1000, "REF-1")
    circular_epr.add_placement(db, ACTOR, "EPR-1", "2027-02-01", 100_000, "REF-1")
    with pytest.raises(ConflictError, match="already records placement"):
        circular_epr.add_placement(db, ACTOR, "EPR-1", "2027-02-02", 1000, "REF-1")
    detail = circular_epr.obligation_detail(db, "EPR-1")
    assert detail["fee_cents"] == 5000  # 100 kg at 50 cents, no discount


def test_epr_accrue_and_settle_exact_second_person(db: Database) -> None:
    circular_epr.add_obligation(
        db,
        ACTOR,
        "EPR-1",
        "DE",
        "workwear",
        "2027-01-01",
        "2027-03-31",
        120,
        recycled_share_bps=9000,
    )
    with pytest.raises(StateError, match="no placements"):
        circular_epr.accrue_obligation(db, ACTOR, "EPR-1", "2027-04-01")
    circular_epr.add_placement(db, ACTOR, "EPR-1", "2027-02-01", 250_000, "REF-1")
    # 250 kg x 120 cents x 0.8 after the 2000-bps discount.
    assert circular_epr.get_obligation(db, "EPR-1")["fee_cents"] == 24_000
    circular_epr.accrue_obligation(db, ACTOR, "EPR-1", "2027-04-05")
    with pytest.raises(StateError, match="only while open"):
        circular_epr.add_placement(db, ACTOR, "EPR-1", "2027-02-02", 1000, "REF-2")
    with pytest.raises(ConflictError, match="second person"):
        circular_epr.settle_obligation(db, ACTOR, "EPR-1", "2027-04-10", 24_000, "PAY-1")
    with pytest.raises(ValidationError, match="settles exactly"):
        circular_epr.settle_obligation(db, SECOND, "EPR-1", "2027-04-10", 23_999, "PAY-1")
    detail = circular_epr.settle_obligation(db, SECOND, "EPR-1", "2027-04-10", 24_000, "PAY-1")
    assert detail["status"] == "settled"


def test_diversion_report_exact(db: Database) -> None:
    shipped(db)
    report = circular_reports.diversion_report(db, "2027-02-01", "2027-02-28")
    assert report["sorting_runs"] == 1
    assert report["total_grams"] == 1_000_000
    assert report["reuse_grams"] == 200_000
    assert report["recycle_bps"] == 5500
    assert report["landfill_bps"] == 1000
    assert report["diversion_bps"] == 9000
    assert report["below_target"] is False
    strict = circular_reports.diversion_report(db, "2027-02-01", "2027-02-28", target_bps=9500)
    assert strict["below_target"] is True
    empty = circular_reports.diversion_report(db, "2026-01-01", "2026-01-31")
    assert empty["total_grams"] == 0
    assert empty["below_target"] is False


def test_circularity_and_fibre_flow_reports(db: Database) -> None:
    circular_world(db)
    report = circular_reports.circularity_report(db, "2027-01-01", "2027-06-30")
    assert report["placed_grams"] == 1_000_000
    assert report["net_output_grams"] == 400_000
    assert report["yield_bps"] == 8000
    assert report["circularity_bps"] == 4000
    assert report["claimed_grams"] == 300_000
    assert report["claimed_share_bps"] == 7500
    flow = circular_reports.fibre_flow_report(db, "2027-01-01", "2027-06-30")
    assert len(flow) == 1
    assert flow[0]["fibre_kind"] == "cotton"
    assert flow[0]["yield_bps"] == 8000


def test_epr_report_groups_and_overdue(db: Database) -> None:
    settled_epr(db)
    circular_epr.add_obligation(
        db, ACTOR, "EPR-DE-1", "DE", "towels", "2027-01-01", "2027-03-31", 50
    )
    circular_epr.add_placement(db, ACTOR, "EPR-DE-1", "2027-02-01", 100_000, "REF-1")
    report = circular_reports.epr_report(db, "2027-05-01")
    assert report["obligations"] == 2
    assert report["fee_cents"] == EPR_FEE_CENTS + 5000
    assert report["settled_cents"] == EPR_FEE_CENTS
    assert report["outstanding_cents"] == 5000
    assert report["overdue_obligations"] == 1
    assert report["has_overdue"] is True
    gb_only = circular_reports.epr_report(db, "2027-05-01", market_code="GB")
    assert gb_only["obligations"] == 1
    assert gb_only["has_overdue"] is False


def test_partner_scorecard_exact(db: Database) -> None:
    verified_output(db)
    card = circular_scorecards.partner_scorecard(db, "REC-1", "2027-02-01", "2027-03-31")
    assert card["received_shipments"] == 1
    assert card["on_time_bps"] == 10000
    assert card["accuracy_bps"] == 9964  # 548,000 of 550,000 grams
    assert card["yield_bps"] == 8000
    # 0.4*8000 + 0.3*10000 + 0.3*9964 = 3200 + 3000 + 2989.2 -> 9189
    assert card["score_bps"] == 9189
    assert card["grade"] == "A"
    assert card["below_threshold"] is False
    assert card["utilisation_bps"] == 2750
    assert card["transport_cents_per_kg"] == 23  # 12,500 cents / 550 kg, rounded
    table = circular_scorecards.scorecard_table(db, "2027-02-01", "2027-03-31")
    assert table[0]["partner_code"] == "REC-1"
    assert {row["partner_code"] for row in table} == {"REC-1", "REUSE-1", "DOWN-1", "DISP-1"}


def test_overview_ready_and_not_ready(db: Database) -> None:
    circular_world(db)
    overview = circular_overview.circular_overview(db, "2027-04-20")
    assert overview["ready"] is True
    assert overview["active_partners"] == 4
    assert overview["lots_closed"] == 1
    assert overview["diversion_bps"] == 9000
    assert overview["epr_outstanding_cents"] == 0
    assert overview["verified_net_output_grams"] == 400_000
    # An unsettled duty whose period has ended breaks readiness.
    circular_epr.add_obligation(
        db, ACTOR, "EPR-FR-1", "FR", "uniforms", "2027-01-01", "2027-03-31", 50
    )
    overview = circular_overview.circular_overview(db, "2027-04-20")
    assert overview["epr_overdue"] == 1
    assert overview["ready"] is False
