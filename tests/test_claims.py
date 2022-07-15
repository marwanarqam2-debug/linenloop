"""Claim lifecycle, settlement guard and recovery rate."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_customer
from linenloop import claims
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


@pytest.fixture()
def opened(db: Database) -> None:
    make_customer(db)
    claims.open_claim(
        db,
        ACTOR,
        "CLM-1",
        "HTL-01",
        "loss",
        120000,
        "2027-02-01",
        description="400 sheets missing after stocktake",
        excess_cents=10000,
    )


def test_claim_lifecycle_and_settlement(db: Database, opened: None) -> None:
    claim = claims.get_claim(db, "CLM-1")
    assert claim["net_recoverable_cents"] == 110000
    with pytest.raises(StateError, match="dedicated command"):
        claims.set_claim_status(db, ACTOR, "CLM-1", "settled")
    claims.submit_claim(db, ACTOR, "CLM-1", "Acme Insurance", "AC-991")
    claims.set_claim_status(db, ACTOR, "CLM-1", "assessing")
    with pytest.raises(ConflictError, match="exceeds"):
        claims.settle_claim(db, ACTOR, "CLM-1", 120001, "2027-03-01")
    settled = claims.settle_claim(db, ACTOR, "CLM-1", 100000, "2027-03-15")
    assert settled["shortfall_cents"] == 20000
    rate = claims.recovery_rate(db, "2027-03-01", "2027-03-31")
    assert rate["recovery_percent"] == pytest.approx(83.33, abs=0.01)
    ageing = claims.claim_ageing(db, "2027-04-01")
    assert ageing[0]["status"] == "settled"
    assert claims.list_claims(db, status="settled", customer_code="HTL-01")


def test_claim_guards(db: Database, opened: None) -> None:
    with pytest.raises(ConflictError, match="excess cannot exceed"):
        claims.open_claim(db, ACTOR, "CLM-2", "HTL-01", "loss", 100, "2027-02-01", excess_cents=200)
    with pytest.raises(ConflictError, match="no such incident"):
        claims.open_claim(
            db, ACTOR, "CLM-2", "HTL-01", "loss", 100, "2027-02-01", incident_code="INC-X"
        )
    claims.set_claim_status(db, ACTOR, "CLM-1", "withdrawn")
    assert claims.get_claim(db, "CLM-1")["closed_on"] is not None
