"""Corporate claims lifecycle and analytics (not customer loss claims)."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import insurance_analytics as analytics
from linenloop import insurance_claims as claims
from linenloop import insurance_policies as pol
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError
from test_insurance_policies import add as add_policy


def seed(db: Database) -> None:
    add_policy(db)
    pol.set_policy_status(db, ACTOR, "POL-PROP", "active")


def open_claim(db: Database, code: str = "CC-1", **kw: object) -> dict[str, object]:
    args: dict[str, object] = {
        "policy_code": "POL-PROP",
        "kind": "property_damage",
        "claimed_cents": 40_000_00,
        "occurred_on": "2027-03-10",
    }
    args.update(kw)
    return claims.open_corp_claim(db, ACTOR, code, **args)  # type: ignore[arg-type]


def test_open_claim_applies_policy_excess(db: Database) -> None:
    seed(db)
    claim = open_claim(db)
    assert claim["status"] == "opened"
    assert claim["excess_applied_cents"] == 1_000_00
    assert claim["incurred_cents"] == 0
    assert claim["outstanding_cents"] == 40_000_00
    small = open_claim(db, "CC-2", claimed_cents=500_00)
    assert small["excess_applied_cents"] == 500_00  # capped at the claim


def test_claim_outside_term_or_over_cover_refused(db: Database) -> None:
    seed(db)
    with pytest.raises(ConflictError, match="outside policy POL-PROP term"):
        open_claim(db, occurred_on="2028-01-05")
    with pytest.raises(ConflictError, match="exceeds the policy cover limit"):
        open_claim(db, claimed_cents=600_000_00)


def test_claim_on_draft_policy_refused(db: Database) -> None:
    add_policy(db)
    with pytest.raises(StateError, match="claims cannot be opened"):
        open_claim(db)


def test_claim_lifecycle(db: Database) -> None:
    seed(db)
    open_claim(db)
    with pytest.raises(ConflictError, match="reported before the loss"):
        claims.notify_corp_claim(db, ACTOR, "CC-1", "2027-03-01", "REF-1")
    notified = claims.notify_corp_claim(db, ACTOR, "CC-1", "2027-03-15", "REF-1")
    assert notified["insurer_reference"] == "REF-1"
    reserved = claims.set_reserve(db, ACTOR, "CC-1", 35_000_00)
    assert reserved["status"] == "assessing"
    assert reserved["incurred_cents"] == 35_000_00
    paid = claims.record_payment(db, ACTOR, "CC-1", 10_000_00, recovered_cents=2_000_00)
    assert paid["incurred_cents"] == 43_000_00
    settled = claims.settle_corp_claim(
        db, ACTOR, "CC-1", 38_000_00, "2027-06-01", recovered_cents=2_000_00
    )
    assert settled["status"] == "settled"
    assert settled["reserve_cents"] == 0
    assert settled["incurred_cents"] == 36_000_00
    assert settled["closed_on"] == "2027-06-01"


def test_payment_guards(db: Database) -> None:
    seed(db)
    open_claim(db)
    claims.notify_corp_claim(db, ACTOR, "CC-1", "2027-03-15", "REF-1")
    with pytest.raises(ConflictError, match="cannot exceed the amount claimed"):
        claims.record_payment(db, ACTOR, "CC-1", 41_000_00)
    with pytest.raises(ConflictError, match="recoveries cannot exceed"):
        claims.record_payment(db, ACTOR, "CC-1", 1_000_00, recovered_cents=2_000_00)
    with pytest.raises(ConflictError, match="paid plus reserve would exceed"):
        claims.set_reserve(db, ACTOR, "CC-1", 600_000_00)


def test_reject_and_withdraw_clear_reserve(db: Database) -> None:
    seed(db)
    open_claim(db)
    claims.notify_corp_claim(db, ACTOR, "CC-1", "2027-03-15", "REF-1")
    claims.set_reserve(db, ACTOR, "CC-1", 5_000_00)
    rejected = claims.close_corp_claim(db, ACTOR, "CC-1", "rejected", "2027-04-01")
    assert rejected["reserve_cents"] == 0
    open_claim(db, "CC-2")
    withdrawn = claims.close_corp_claim(db, ACTOR, "CC-2", "withdrawn", "2027-04-02")
    assert withdrawn["status"] == "withdrawn"
    with pytest.raises(StateError, match="dedicated command"):
        claims.close_corp_claim(db, ACTOR, "CC-2", "settled", "2027-04-03")


def settled_claim(db: Database, code: str, kind: str, occurred: str, paid: int) -> None:
    open_claim(db, code, kind=kind, claimed_cents=paid, occurred_on=occurred)
    claims.notify_corp_claim(db, ACTOR, code, occurred, f"REF-{code}")
    claims.settle_corp_claim(db, ACTOR, code, paid, occurred)


def test_loss_ratio_full_year(db: Database) -> None:
    seed(db)  # premium 12,000.00 for calendar 2027
    settled_claim(db, "CC-1", "property_damage", "2027-03-10", 6_000_00)
    result = analytics.loss_ratio(db, "2027-01-01", "2027-12-31")
    assert result["earned_premium_cents"] == 12_000_00
    assert result["incurred_cents"] == 6_000_00
    assert result["loss_ratio_percent"] == 50.0
    assert result["claims"] == 1


def test_loss_ratio_prorates_premium(db: Database) -> None:
    seed(db)
    settled_claim(db, "CC-1", "property_damage", "2027-02-10", 1_000_00)
    # January only: 31 of 365 term days of the 12,000.00 premium.
    result = analytics.loss_ratio(db, "2027-01-01", "2027-01-31")
    assert result["earned_premium_cents"] == round(12_000_00 * 31 / 365)
    assert result["claims"] == 0  # loss occurred in February
    assert result["loss_ratio_percent"] == 0.0


def test_frequency_severity_by_kind_and_policy(db: Database) -> None:
    seed(db)
    settled_claim(db, "CC-1", "property_damage", "2027-03-10", 6_000_00)
    settled_claim(db, "CC-2", "property_damage", "2027-05-10", 2_000_00)
    settled_claim(db, "CC-3", "fleet", "2027-05-20", 9_000_00)
    rows = analytics.frequency_severity(db, "2027-01-01", "2027-12-31", by="kind")
    assert [(r["grp"], r["claims"], r["incurred_cents"]) for r in rows] == [
        ("fleet", 1, 9_000_00),
        ("property_damage", 2, 8_000_00),
    ]
    prop = rows[1]
    assert prop["average_severity_cents"] == 4_000_00
    assert prop["largest_cents"] == 6_000_00
    assert prop["share_percent"] == 66.67
    by_policy = analytics.frequency_severity(db, "2027-01-01", "2027-12-31", by="policy")
    assert by_policy[0]["grp"] == "POL-PROP"
    assert by_policy[0]["claims"] == 3


def test_claim_ageing_and_exposure(db: Database) -> None:
    seed(db)
    open_claim(db, "CC-OLD", occurred_on="2027-01-05")
    open_claim(db, "CC-NEW", occurred_on="2027-03-25")
    claims.notify_corp_claim(db, ACTOR, "CC-NEW", "2027-03-26", "REF-9")
    claims.set_reserve(db, ACTOR, "CC-NEW", 7_000_00)
    rows = {row["bucket"]: row for row in analytics.claim_ageing(db, "2027-04-01")}
    assert rows["over_90_days"]["claims"] == 0
    assert rows["31_90_days"]["claims"] == 1
    assert rows["1_7_days"]["claims"] == 1
    assert rows["1_7_days"]["reserve_cents"] == 7_000_00
    exposure = analytics.open_claim_exposure(db)
    assert exposure["open_claims"] == 2
    assert exposure["reserve_cents"] == 7_000_00
    assert exposure["claimed_cents"] == 80_000_00
