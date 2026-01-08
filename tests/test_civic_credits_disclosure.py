"""Service credits and disclosure packs: proportional, second-person."""

from __future__ import annotations

import pytest

from civic_seed import SECOND, breached_period, civic_world, disclosure_pack
from conftest import ACTOR
from linenloop import civic_credits, civic_disclosure
from linenloop.civic_credits import credit_share_bps
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_credit_share_scale() -> None:
    # Target 9800, floor 9000, maximum 1000 bps of period charge.
    assert credit_share_bps(9900, 9800, 9000, 1000) == 0
    assert credit_share_bps(9800, 9800, 9000, 1000) == 0
    assert credit_share_bps(9000, 9800, 9000, 1000) == 1000
    assert credit_share_bps(8500, 9800, 9000, 1000) == 1000
    # Halfway down the span earns half the maximum.
    assert credit_share_bps(9400, 9800, 9000, 1000) == 500
    # 100 bps short of target across an 800 bps span: 125 bps.
    assert credit_share_bps(9700, 9800, 9000, 1000) == 125


def test_breached_period_credit_exact(db: Database) -> None:
    civic_world(db)
    breached_period(db)
    period = civic_credits.get_period(db, "KP-2027-04")
    assert period["measured_bps"] == 9700
    assert period["shortfall_bps"] == 100
    assert period["credit_bps"] == 125
    assert period["credit_cents"] == 10_000  # 125 bps of 800000
    assert period["breached"] is True
    with pytest.raises(ConflictError, match="second person"):
        civic_credits.decide_credit(db, ACTOR, "KP-2027-04", "credited", "2027-05-10")
    period = civic_credits.decide_credit(db, SECOND, "KP-2027-04", "credited", "2027-05-10")
    assert period["status"] == "credited"
    assert period["decided_by"] == SECOND


def test_passing_period_earns_no_credit(db: Database) -> None:
    civic_world(db)
    period = civic_credits.record_period(
        db,
        ACTOR,
        "KP-OK",
        "KPI-OT",
        "2027-04-01",
        "2027-04-30",
        995,
        1000,
        800_000,
        "2027-05-05",
    )
    assert period["measured_bps"] == 9950
    assert period["credit_bps"] == 0
    assert period["credit_cents"] == 0
    assert period["breached"] is False
    with pytest.raises(ConflictError, match="earned no credit"):
        civic_credits.decide_credit(db, SECOND, "KP-OK", "waived", "2027-05-10")


def test_waived_credit_stays_on_record(db: Database) -> None:
    civic_world(db)
    breached_period(db)
    period = civic_credits.decide_credit(db, SECOND, "KP-2027-04", "waived", "2027-05-10")
    assert period["status"] == "waived"
    assert period["credit_cents"] == 10_000  # the breach still happened
    assert period["breached"] is True


def test_period_guards(db: Database) -> None:
    civic_world(db)
    breached_period(db)
    with pytest.raises(ConflictError, match="already has period KP-2027-04"):
        breached_period(db, "KP-DUP")
    with pytest.raises(ValidationError, match="exceeds denominator"):
        civic_credits.record_period(
            db,
            ACTOR,
            "KP-X",
            "KPI-OT",
            "2027-05-01",
            "2027-05-31",
            1001,
            1000,
            800_000,
            "2027-06-05",
        )
    with pytest.raises(ValidationError, match="floor bps 9800 must sit below target"):
        civic_credits.add_kpi(
            db,
            ACTOR,
            "KPI-X",
            "FW-1",
            "Bad floor",
            "quality",
            9800,
            500,
            floor_bps=9800,
        )


def test_disclosure_page_totals(db: Database) -> None:
    civic_world(db)
    disclosure_pack(db)
    pack = civic_disclosure.get_disclosure(db, "FOI-1")
    assert pack["total_pages"] == 60
    assert pack["released_pages"] == 40
    assert pack["redacted_pages"] == 10
    assert pack["withheld_pages"] == 10
    assert pack["release_bps"] == 6667
    assert pack["item_count"] == 3
    assert pack["status"] == "review"


def test_disclosure_exemption_rules(db: Database) -> None:
    civic_world(db)
    civic_disclosure.add_disclosure(
        db,
        ACTOR,
        "FOI-X",
        "CNCL-01",
        "REQ-9",
        "Spend",
        "2027-04-02",
        "2027-04-30",
    )
    with pytest.raises(ValidationError, match="without an exemption"):
        civic_disclosure.add_disclosure_item(db, ACTOR, "FOI-X", "DOC-A", "Prices", "withhold", 5)
    with pytest.raises(ValidationError, match="carries an exemption"):
        civic_disclosure.add_disclosure_item(
            db,
            ACTOR,
            "FOI-X",
            "DOC-B",
            "Agreement",
            "release",
            5,
            exemption="commercial",
        )


def test_disclosure_release_second_person(db: Database) -> None:
    civic_world(db)
    disclosure_pack(db)
    with pytest.raises(ConflictError, match="second person"):
        civic_disclosure.move_disclosure(db, ACTOR, "FOI-1", "released", on="2027-04-25")
    pack = civic_disclosure.move_disclosure(db, SECOND, "FOI-1", "released", on="2027-04-25")
    assert pack["status"] == "released"
    assert pack["decided_by"] == SECOND
    with pytest.raises(StateError, match="its pack is frozen"):
        civic_disclosure.add_disclosure_item(
            db, ACTOR, "FOI-1", "DOC-4", "Late paper", "release", 1
        )


def test_disclosure_refusal_needs_ground(db: Database) -> None:
    civic_world(db)
    civic_disclosure.add_disclosure(
        db,
        ACTOR,
        "FOI-R",
        "CNCL-01",
        "REQ-2",
        "Bid prices",
        "2027-04-02",
        "2027-04-30",
    )
    civic_disclosure.add_disclosure_item(
        db,
        ACTOR,
        "FOI-R",
        "DOC-P",
        "Pricing",
        "withhold",
        8,
        exemption="commercial_confidentiality",
    )
    with pytest.raises(ValidationError, match="refusal ground must not be blank"):
        civic_disclosure.move_disclosure(db, SECOND, "FOI-R", "refused", on="2027-04-20")
    pack = civic_disclosure.move_disclosure(
        db,
        SECOND,
        "FOI-R",
        "refused",
        on="2027-04-20",
        ground="commercial confidentiality",
    )
    assert pack["status"] == "refused"
    assert pack["refusal_ground"] == "commercial confidentiality"
    assert pack["released_pages"] == 0
