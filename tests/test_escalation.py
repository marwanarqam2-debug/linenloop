"""Index escalation with cap/floor and renewal approval."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_contract, make_customer, make_item
from linenloop import contracts, escalation, renewals
from linenloop.db import Database
from linenloop.errors import ConflictError


@pytest.fixture()
def clause(db: Database) -> None:
    make_customer(db)
    make_item(db)
    make_contract(db, minimum_charge_cents=10000, ends_on="2027-12-31")
    contracts.set_contract_line(db, ACTOR, "C-1", "SHT-Q", 100, rental_cents=200)
    escalation.add_index(db, ACTOR, "CPI", "Consumer prices", publisher="Stats office")
    escalation.record_index_value(db, ACTOR, "CPI", "2027-01", 100000)
    escalation.record_index_value(db, ACTOR, "CPI", "2028-01", 108000)
    escalation.set_escalation_clause(db, ACTOR, "C-1", "CPI", "2027-01", cap_bps=500)


def test_escalation_applies_cap_once(db: Database, clause: None) -> None:
    event = escalation.apply_escalation(db, ACTOR, "C-1", "2028-01")
    assert event["index_change_bps"] == 800
    assert event["applied_bps"] == 500
    assert event["minimum_charge_cents"] == 10500
    lines = contracts.list_contract_lines(db, "C-1")
    assert lines[0]["rental_override_cents"] == 210
    with pytest.raises(ConflictError, match="already applied"):
        escalation.apply_escalation(db, ACTOR, "C-1", "2028-01")
    assert escalation.escalation_history(db, "C-1")[0]["applied_bps"] == 500
    with pytest.raises(ConflictError, match="not revised"):
        escalation.record_index_value(db, ACTOR, "CPI", "2028-01", 109000)


def test_renewal_creates_successor(db: Database, clause: None) -> None:
    proposed = renewals.propose_renewal(
        db, ACTOR, "REN-1", "C-1", "C-2", price_change_bps=300, term_months=12
    )
    assert proposed["proposed_starts_on"] == "2028-01-01"
    decided = renewals.decide_renewal(db, "pat", "REN-1", "approved", new_contract_code="C-2")
    assert decided["successor_code"] == "C-2"
    successor = contracts.get_contract(db, "C-2")
    assert successor["minimum_charge_cents"] == 10300
    assert contracts.list_contract_lines(db, "C-2")[0]["par_level"] == 100
    assert renewals.list_renewals(db, status="approved")
    assert renewals.expiring_contracts(db, within_days=3650)
