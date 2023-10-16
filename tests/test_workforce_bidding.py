"""Shift bidding: gates, policies, awards writing roster shifts."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import leave, training
from linenloop import shift_awards as awards
from linenloop import shift_bidding as bidding
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.roster import get_shift
from workforce_seed import assess, make_skill, make_staff, roster_shift, seed_plant_staff

START, END = "2027-03-08T06:00", "2027-03-08T14:00"  # Monday, 450 paid minutes


@pytest.fixture()
def seeded(db: Database) -> None:
    seed_plant_staff(db, "WSH-1", "WSH-2", "WSH-3")


def _post(db: Database, code: str = "OPEN-1", **kwargs: object) -> None:
    bidding.post_open_shift(
        db, ACTOR, code, "washer_operator", START, END, plant_code="NORTH", **kwargs
    )  # type: ignore[arg-type]


def test_post_and_list_open_shift(db: Database, seeded: None) -> None:
    _post(db, headcount=2)
    row = bidding.get_open_shift(db, "OPEN-1")
    assert row["paid_minutes"] == 450 and row["pending_bids"] == 0 and row["awards"] == 0
    assert [r["code"] for r in bidding.list_open_shifts(db, status="open")] == ["OPEN-1"]
    with pytest.raises(ConflictError, match="already exists"):
        _post(db)


@pytest.mark.parametrize(
    "kwargs,match",
    [
        ({"headcount": 0}, "headcount"),
        ({"award_policy": "lottery"}, "award policy"),
        ({"bidding_closes_at": "2027-03-08T06:00"}, "close before"),
        ({"min_level": 9}, "minimum level"),
    ],
)
def test_post_validation(db: Database, seeded: None, kwargs: dict, match: str) -> None:
    with pytest.raises(ValidationError, match=match):
        _post(db, **kwargs)


def test_bid_withdraw_rebid(db: Database, seeded: None) -> None:
    _post(db)
    bid = bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1", 2)
    assert bid["status"] == "pending" and bid["preference_rank"] == 2
    with pytest.raises(ConflictError, match="already has a pending bid"):
        bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1")
    assert bidding.withdraw_bid(db, ACTOR, "OPEN-1", "WSH-1")["status"] == "withdrawn"
    revived = bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1", 1)
    assert revived["id"] == bid["id"] and revived["status"] == "pending"
    with pytest.raises(ConflictError, match="no bid"):
        bidding.withdraw_bid(db, ACTOR, "OPEN-1", "WSH-2")


def test_award_fairness_rotates_recent_winners(db: Database, seeded: None) -> None:
    # WSH-1 won a shift last week, so fairness puts WSH-2 first even
    # though WSH-1 bid with the better preference.
    bidding.post_open_shift(
        db,
        ACTOR,
        "OPEN-0",
        "washer_operator",
        "2027-03-01T06:00",
        "2027-03-01T14:00",
        plant_code="NORTH",
    )
    bidding.place_bid(db, ACTOR, "OPEN-0", "WSH-1")
    assert awards.award_open_shift(db, ACTOR, "OPEN-0")["winners"][0]["staff_code"] == "WSH-1"
    _post(db)
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1", 1)
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-2", 3)
    preview = awards.preview_award(db, "OPEN-1")
    assert [(r["staff_code"], r["rank"], r["recent_awards"]) for r in preview] == [
        ("WSH-2", 1, 0),
        ("WSH-1", 2, 1),
    ]
    result = awards.award_open_shift(db, ACTOR, "OPEN-1")
    assert result["status"] == "awarded" and result["unfilled"] == 0
    winner = result["winners"][0]
    assert winner["staff_code"] == "WSH-2"
    # 450 paid minutes at 2000 cents/hour = 15000 cents exactly.
    assert winner["cost_cents"] == 15000
    roster = get_shift(db, "OPEN-1-WSH-2")
    assert roster["staff_code"] == "WSH-2" and roster["paid_minutes"] == 450
    bids = {r["staff_code"]: r["status"] for r in bidding.list_bids(db, shift_code="OPEN-1")}
    assert bids == {"WSH-1": "rejected", "WSH-2": "awarded"}


def test_award_seniority_policy(db: Database) -> None:
    seed_plant_staff(db, "WSH-1")
    make_staff(db, "WSH-OLD", started_on="2010-06-01")
    _post(db, award_policy="seniority")
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1", 1)
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-OLD", 5)
    preview = awards.preview_award(db, "OPEN-1")
    assert preview[0]["staff_code"] == "WSH-OLD"
    assert preview[0]["seniority_days"] > preview[1]["seniority_days"]


def test_award_preference_policy(db: Database, seeded: None) -> None:
    _post(db, award_policy="preference")
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1", 2)
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-2", 1)
    assert awards.preview_award(db, "OPEN-1")[0]["staff_code"] == "WSH-2"


def test_award_headcount_two(db: Database, seeded: None) -> None:
    _post(db, headcount=2)
    for code in ("WSH-1", "WSH-2", "WSH-3"):
        bidding.place_bid(db, ACTOR, "OPEN-1", code)
    result = awards.award_open_shift(db, ACTOR, "OPEN-1")
    assert [w["staff_code"] for w in result["winners"]] == ["WSH-1", "WSH-2"]
    assert result["status"] == "awarded" and len(awards.list_awards(db)) == 2


def test_ineligible_bidder_named_and_skipped(db: Database, seeded: None) -> None:
    # Approved leave on the shift day gates WSH-1 out entirely.
    record = leave.request_leave(db, ACTOR, "WSH-1", "annual", "2027-03-08", "2027-03-08")
    leave.decide_leave(db, ACTOR, int(record["id"]), "approved")
    _post(db)
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1", 1)
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-2", 2)
    preview = awards.preview_award(db, "OPEN-1")
    assert preview[0]["staff_code"] == "WSH-2" and preview[0]["eligible"] == 1
    assert preview[1]["eligible"] == 0 and "approved annual leave" in preview[1]["reason"]
    awards.award_open_shift(db, ACTOR, "OPEN-1")
    bids = {
        r["staff_code"]: (r["status"], r["reason"])
        for r in bidding.list_bids(db, shift_code="OPEN-1")
    }
    assert bids["WSH-1"][0] == "ineligible" and "leave" in bids["WSH-1"][1]


def test_rest_gate_blocks_bidder(db: Database, seeded: None) -> None:
    # A shift ending 2h before the open shift breaches 11h rest.
    roster_shift(
        db,
        "R-1",
        "WSH-1",
        "2027-03-07T20:00",
        "2027-03-08T04:00",
        status="planned",
        break_minutes=30,
    )
    _post(db)
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1")
    preview = awards.preview_award(db, "OPEN-1")
    assert preview[0]["eligible"] == 0 and "rest" in preview[0]["reason"]
    result = awards.award_open_shift(db, ACTOR, "OPEN-1")
    assert result["status"] == "closed" and result["unfilled"] == 1 and result["winners"] == []


def test_training_gate_blocks_bidder(db: Database, seeded: None) -> None:
    training.add_course(db, ACTOR, "SAFE", "Safety", required_roles="washer_operator")
    _post(db)
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1")
    preview = awards.preview_award(db, "OPEN-1")
    assert "missing required training SAFE" in preview[0]["reason"]


def test_skill_gate_and_cross_role(db: Database, seeded: None) -> None:
    make_staff(db, "FIN-1", role="finisher")
    make_skill(db)
    assess(db, "FIN-1", 4)
    assess(db, "WSH-1", 2)
    _post(db, skill_code="WASH", min_level=3)
    bidding.place_bid(db, ACTOR, "OPEN-1", "FIN-1")  # cross-role via skill
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1")  # right role, level too low
    preview = awards.preview_award(db, "OPEN-1")
    assert preview[0]["staff_code"] == "FIN-1" and preview[0]["eligible"] == 1
    assert "level 2 below required 3" in preview[1]["reason"]


def test_role_mismatch_without_skill_gate(db: Database, seeded: None) -> None:
    make_staff(db, "FIN-1", role="finisher")
    _post(db)
    bidding.place_bid(db, ACTOR, "OPEN-1", "FIN-1")
    assert "does not match shift role" in awards.preview_award(db, "OPEN-1")[0]["reason"]


def test_cancel_rejects_pending_bids(db: Database, seeded: None) -> None:
    _post(db)
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1")
    assert bidding.cancel_open_shift(db, ACTOR, "OPEN-1")["status"] == "cancelled"
    assert bidding.list_bids(db, shift_code="OPEN-1")[0]["status"] == "rejected"
    with pytest.raises(StateError, match="bidding is closed"):
        bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-2")
    with pytest.raises(StateError, match="cannot be awarded"):
        awards.award_open_shift(db, ACTOR, "OPEN-1")


def test_bidding_summary(db: Database, seeded: None) -> None:
    _post(db, headcount=2)
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1")
    awards.award_open_shift(db, ACTOR, "OPEN-1")  # one of two filled -> closed
    summary = awards.bidding_summary(db)
    assert summary["closed_unfilled"] == 1 and summary["awards"] == 1
    assert summary["award_cost_cents"] == 15000 and summary["fill_bps"] == 5000


def test_bid_demand_and_role_demand(db: Database, seeded: None) -> None:
    from linenloop.workforce_reports import bid_demand, demand_by_role

    _post(db, headcount=2)
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1")
    demand = bid_demand(db)
    assert demand[0]["pending_bids"] == 1 and demand[0]["eligible_bidders"] == 1
    assert demand[0]["outlook"] == "at_risk"
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-2")
    assert bid_demand(db)[0]["outlook"] == "fillable"
    by_role = demand_by_role(db)
    assert by_role == [
        {
            "role": "washer_operator",
            "shifts": 1,
            "headcount": 2,
            "pending_bids": 2,
            "bids_per_headcount_bps": 10000,
        }
    ]
