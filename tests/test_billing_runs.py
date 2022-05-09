from __future__ import annotations

import pytest

from conftest import run_delivery, seed_contract_stock
from linenloop import billing_runs as runs
from linenloop.db import Database
from linenloop.errors import StateError


def delivered(db: Database) -> None:
    seed_contract_stock(db)
    run_delivery(db, "D-1", "2027-01-11", (("deliver", 10),), delivered={"SHT-Q": 10})


def test_run_lifecycle_with_segregation(db: Database) -> None:
    delivered(db)
    runs.create_run(db, "sam", "RUN-2027-01", "2027-01-01", "2027-01-31")
    candidates = runs.run_candidates(db, "RUN-2027-01")
    assert candidates[0]["deliveries"] == 1
    result = runs.generate_run(db, "sam", "RUN-2027-01")
    assert result["created"] == ["RUN-2027-01-HTL-01"]
    with pytest.raises(StateError, match="second person"):
        runs.approve_run(db, "sam", "RUN-2027-01")
    approved = runs.approve_run(db, "pat", "RUN-2027-01")
    assert approved["status"] == "approved"
    issued = runs.issue_run(db, "pat", "RUN-2027-01", "2027-02-01")
    assert issued["issued"] == ["RUN-2027-01-HTL-01"]
    invoice = runs.run_invoices(db, "RUN-2027-01")[0]
    assert invoice["status"] == "issued"
    assert invoice["total_cents"] == 1850


def test_run_cancel_voids_drafts(db: Database) -> None:
    delivered(db)
    runs.create_run(db, "sam", "RUN-X", "2027-01-01", "2027-01-31")
    runs.generate_run(db, "sam", "RUN-X")
    cancelled = runs.cancel_run(db, "sam", "RUN-X")
    assert cancelled["status"] == "cancelled"
    assert runs.run_invoices(db, "RUN-X")[0]["status"] == "void"
