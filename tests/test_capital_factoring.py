"""Factoring, facilities, covenants and waivers behaviour."""

from __future__ import annotations

import pytest

from capital_seed import SECOND, breached_test, capital_world, funded_batch
from conftest import ACTOR
from linenloop import (
    capital_covenants,
    capital_facilities,
    capital_factoring,
    capital_settlement,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_batch_terms_and_double_sale_refused(db: Database) -> None:
    capital_world(db)
    with pytest.raises(ValidationError):
        capital_factoring.add_batch(db, ACTOR, "FB-X", "Factor", "recourse", 9500, fee_bps=600)
    with pytest.raises(ValidationError):
        capital_factoring.add_batch(db, ACTOR, "FB-X", "Factor", "sometimes", 8000)
    funded_batch(db)
    capital_factoring.add_batch(db, ACTOR, "FB-2", "Factor", "recourse", 8000)
    with pytest.raises(ConflictError):
        capital_factoring.add_line(db, ACTOR, "FB-2", "INV-A", "HTL-01", 50_000, "2027-04-01")
    with pytest.raises(StateError):
        capital_factoring.add_line(db, ACTOR, "FB-1", "INV-Z", "HTL-01", 50_000, "2027-04-01")
    with pytest.raises(StateError):
        capital_factoring.fund_batch(db, ACTOR, "FB-2", "2027-03-01")


def test_collections_capped_and_settlement_second_person(db: Database) -> None:
    capital_world(db)
    funded_batch(db)
    with pytest.raises(ValidationError):
        capital_factoring.record_collection(db, ACTOR, "FB-1", "INV-A", 100_002, "2027-03-15")
    capital_factoring.record_collection(db, ACTOR, "FB-1", "INV-A", 100_001, "2027-03-15")
    capital_factoring.record_collection(db, ACTOR, "FB-1", "INV-B", 200_002, "2027-03-15")
    batch = capital_factoring.record_collection(db, ACTOR, "FB-1", "INV-C", 100_000, "2027-03-15")
    assert batch["collected_cents"] == 400_003
    # The funder cannot settle their own batch.
    with pytest.raises(ConflictError):
        capital_settlement.settle_batch(db, ACTOR, "FB-1", "2027-04-02")
    settled = capital_settlement.settle_batch(db, SECOND, "FB-1", "2027-04-02")
    assert settled["status"] == "settled"
    assert settled["shortfall_cents"] == 200_003
    assert settled["release_cents"] == 0
    # collected 400003 = advance 480005 + fee 9000 - repayment 89002
    assert settled["repayment_cents"] == 89_002
    assert settled["factor_loss_cents"] == 0
    with pytest.raises(StateError):
        capital_settlement.settle_batch(db, SECOND, "FB-1", "2027-04-03")


def test_non_recourse_factor_absorbs_shortfall(db: Database) -> None:
    capital_world(db)
    capital_factoring.add_batch(db, ACTOR, "FB-NR", "Factor", "non_recourse", 8500, fee_bps=200)
    capital_factoring.add_line(db, ACTOR, "FB-NR", "INV-N", "HTL-01", 100_000, "2027-04-01")
    capital_factoring.fund_batch(db, ACTOR, "FB-NR", "2027-03-01")
    capital_factoring.record_collection(db, ACTOR, "FB-NR", "INV-N", 50_000, "2027-03-20")
    settled = capital_settlement.settle_batch(db, SECOND, "FB-NR", "2027-04-02")
    assert settled["repayment_cents"] == 0
    assert settled["release_cents"] == 0
    assert settled["factor_loss_cents"] == 37_000


def test_full_collection_releases_reserve_less_fee(db: Database) -> None:
    capital_world(db)
    capital_factoring.add_batch(db, ACTOR, "FB-F", "Factor", "recourse", 8000, fee_bps=100)
    capital_factoring.add_line(db, ACTOR, "FB-F", "INV-F", "HTL-01", 100_000, "2027-04-01")
    capital_factoring.fund_batch(db, ACTOR, "FB-F", "2027-03-01")
    capital_factoring.record_collection(db, ACTOR, "FB-F", "INV-F", 100_000, "2027-03-20")
    settled = capital_settlement.settle_batch(db, SECOND, "FB-F", "2027-04-02")
    assert settled["release_cents"] == 19_000
    report = capital_settlement.factoring_report(db, "2027-03-01", "2027-04-30")
    assert report["gross_cents"] == 100_000
    assert report["collection_bps"] == 10_000
    assert report["release_cents"] == 19_000


def test_facility_moves_and_limits(db: Database) -> None:
    capital_world(db)
    facility = capital_facilities.get_facility(db, "FAC-1")
    assert facility["drawn_cents"] == 7_000_000
    assert facility["utilisation_bps"] == 3500
    assert facility["headroom_cents"] == 13_000_000
    with pytest.raises(ValidationError):
        capital_facilities.move_facility(db, ACTOR, "FAC-1", "draw", 13_000_001, on="2027-02-01")
    with pytest.raises(ValidationError):
        capital_facilities.move_facility(db, ACTOR, "FAC-1", "repay", 7_000_001, on="2027-02-01")
    with pytest.raises(StateError):
        capital_facilities.move_facility(db, ACTOR, "FAC-1", "cancel", on="2027-02-01")
    capital_facilities.move_facility(db, ACTOR, "FAC-1", "repay", 7_000_000, on="2027-02-01")
    cancelled = capital_facilities.move_facility(db, ACTOR, "FAC-1", "cancel", on="2027-02-02")
    assert cancelled["status"] == "cancelled"
    with pytest.raises(StateError):
        capital_facilities.add_covenant(db, ACTOR, "COV-X", "FAC-1", "X", "leverage", "max", 30_000)


def test_covenant_tests_pass_fail_headroom(db: Database) -> None:
    capital_world(db)
    breached_test(db)
    passing = capital_covenants.get_test(db, "TST-1")
    assert passing["ratio_bps"] == 35_000
    assert passing["headroom_bps"] == 0
    assert passing["result"] == "pass"
    breached = capital_covenants.get_test(db, "TST-2")
    assert breached["ratio_bps"] == 38_000
    assert breached["headroom_bps"] == -3_000
    assert breached["result"] == "fail"
    cover = capital_covenants.record_test(
        db, ACTOR, "TST-IC", "COV-IC", "2027-03-31", 2_000_000, 500_000, "2027-04-10"
    )
    assert cover["ratio_bps"] == 40_000
    assert cover["headroom_bps"] == 10_000
    assert cover["result"] == "pass"
    with pytest.raises(ConflictError):
        capital_covenants.record_test(
            db, ACTOR, "TST-3", "COV-LEV", "2027-03-31", 1, 1, "2027-04-11"
        )
    with pytest.raises(ValidationError):
        capital_covenants.record_test(
            db, ACTOR, "TST-4", "COV-LEV", "2027-09-30", 1, 0, "2027-10-10"
        )
    covenants = {row["code"]: row for row in capital_facilities.list_covenants(db)}
    assert covenants["COV-LEV"]["latest_result"] == "fail"
    assert covenants["COV-LEV"]["latest_headroom_bps"] == -3_000


def test_waiver_second_person_and_state(db: Database) -> None:
    capital_world(db)
    breached_test(db)
    with pytest.raises(StateError):
        capital_covenants.request_waiver(
            db, ACTOR, "WAV-X", "TST-1", "not a breach", "2027-04-15", "2027-09-30"
        )
    capital_covenants.request_waiver(
        db, ACTOR, "WAV-1", "TST-2", "seasonal leverage", "2027-07-15", "2027-12-31"
    )
    with pytest.raises(ConflictError):
        capital_covenants.request_waiver(
            db, ACTOR, "WAV-2", "TST-2", "again", "2027-07-16", "2027-12-31"
        )
    with pytest.raises(ConflictError):
        capital_covenants.decide_waiver(db, ACTOR, "WAV-1", "approved", "2027-07-20")
    waiver = capital_covenants.decide_waiver(db, SECOND, "WAV-1", "approved", "2027-07-20")
    assert waiver["status"] == "approved"
    test = capital_covenants.get_test(db, "TST-2")
    assert test["result"] == "fail"  # the breach happened
    assert test["status"] == "waived"
