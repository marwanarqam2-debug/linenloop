"""Uniform programmes, issue/return grading and decontamination."""

from __future__ import annotations

import pytest

from defence_seed import ACTOR, REVIEWER, army, contaminated_issue, fire
from linenloop import (
    defence_contracts,
    defence_decon,
    defence_issues,
    defence_programmes,
)
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError


def test_programme_totals_and_issue_snapshot(db: Database) -> None:
    fire(db)
    programme = defence_programmes.get_programme(db, "FIRE-UNI")
    assert programme["pieces_per_set"] == 2
    assert programme["total_sets"] == 80
    assert programme["total_pieces"] == 160
    issue = defence_issues.add_issue(db, ACTOR, "ISS-1", "FIRE-UNI", "FF-17", "2027-04-01", sets=2)
    assert issue["pieces"] == 4
    assert issue["value_cents"] == 2 * (120 + 100)
    assert issue["due_on"] == "2027-04-04"
    assert issue["status"] == "issued"


def test_wearer_allowance_counts_sets_still_out(db: Database) -> None:
    fire(db)
    defence_issues.add_issue(db, ACTOR, "ISS-1", "FIRE-UNI", "FF-17", "2027-04-01", sets=2)
    with pytest.raises(StateError, match="already holds 2"):
        defence_issues.add_issue(db, ACTOR, "ISS-2", "FIRE-UNI", "FF-17", "2027-04-02")
    # Another wearer is unaffected; returning frees the allowance.
    defence_issues.add_issue(db, ACTOR, "ISS-3", "FIRE-UNI", "FF-18", "2027-04-02")
    defence_issues.return_issue(
        db,
        ACTOR,
        "ISS-1",
        "2027-04-03",
        {"TUNIC": (2, 0, 0, 0), "TROUSER": (2, 0, 0, 0)},
    )
    again = defence_issues.add_issue(db, ACTOR, "ISS-4", "FIRE-UNI", "FF-17", "2027-04-05")
    assert again["status"] == "issued"


def test_programme_rejects_military_unit_and_wrong_contract(db: Database) -> None:
    army(db)
    with pytest.raises(StateError, match="laundry contract"):
        defence_programmes.add_programme(db, ACTOR, "P-1", "LAUN-1", "Nope", 10)
    defence_contracts.add_contract(db, ACTOR, "UNI-9", "BN-1", "uniform", "2027-01-01")
    with pytest.raises(StateError, match="uniform programmes serve"):
        defence_programmes.add_programme(db, ACTOR, "P-2", "UNI-9", "Nope", 10)


def test_return_grading_charges_damage_and_loss(db: Database) -> None:
    fire(db)
    defence_issues.add_issue(db, ACTOR, "ISS-1", "FIRE-UNI", "FF-17", "2027-04-01")
    issue = defence_issues.return_issue(
        db,
        ACTOR,
        "ISS-1",
        "2027-04-03",
        {"TUNIC": (0, 0, 1, 0), "TROUSER": (0, 0, 0, 1)},
    )
    # Damaged tunic: 20% of 4,000c = 800c; lost trouser: 3,000c.
    assert issue["charges_cents"] == 3800
    assert issue["status"] == "returned"
    assert issue["returned_on"] == "2027-04-03"
    with pytest.raises(StateError, match="nothing outstanding"):
        defence_issues.return_issue(db, ACTOR, "ISS-1", "2027-04-04", {"TUNIC": (1, 0, 0, 0)})


def test_all_lost_issue_closes_as_lost(db: Database) -> None:
    fire(db)
    defence_issues.add_issue(db, ACTOR, "ISS-1", "FIRE-UNI", "FF-17", "2027-04-01")
    issue = defence_issues.return_issue(
        db,
        ACTOR,
        "ISS-1",
        "2027-04-03",
        {"TUNIC": (0, 0, 0, 1), "TROUSER": (0, 0, 0, 1)},
    )
    assert issue["status"] == "lost"
    assert issue["charges_cents"] == 7000


def test_contaminated_return_and_decon_lifecycle(db: Database) -> None:
    contaminated_issue(db)
    issue = defence_issues.get_issue(db, "ISS-1")
    assert issue["status"] == "returned"
    assert issue["contaminated_pieces"] == 1
    assert issue["charges_cents"] == 0
    batch = defence_decon.add_decon_batch(
        db,
        ACTOR,
        "DECON-1",
        "ISS-1",
        "smoke",
        "enhanced",
        1,
        cost_cents_per_piece=900,
    )
    assert batch["status"] == "queued"
    defence_decon.set_decon_status(db, ACTOR, "DECON-1", "in_process")
    with pytest.raises(StateError, match="another operator"):
        defence_decon.complete_decon_batch(db, ACTOR, "DECON-1", "2027-04-05", 1)
    done = defence_decon.complete_decon_batch(db, REVIEWER, "DECON-1", "2027-04-05", 1)
    assert done["status"] == "cleared"
    assert done["total_cost_cents"] == 900
    assert done["unaccounted_pieces"] == 0


def test_decon_protocol_floor_and_piece_bounds(db: Database) -> None:
    contaminated_issue(db)
    with pytest.raises(StateError, match="requires the enhanced protocol"):
        defence_decon.add_decon_batch(db, ACTOR, "DECON-1", "ISS-1", "smoke", "standard", 1)
    with pytest.raises(StateError, match="not yet batched"):
        defence_decon.add_decon_batch(db, ACTOR, "DECON-1", "ISS-1", "smoke", "specialist", 2)
    defence_decon.add_decon_batch(db, ACTOR, "DECON-1", "ISS-1", "smoke", "enhanced", 1)
    with pytest.raises(StateError, match="not yet batched"):
        defence_decon.add_decon_batch(db, ACTOR, "DECON-2", "ISS-1", "smoke", "enhanced", 1)
    # Cancelling frees the piece for a fresh batch.
    defence_decon.set_decon_status(db, ACTOR, "DECON-1", "cancelled")
    again = defence_decon.add_decon_batch(db, ACTOR, "DECON-2", "ISS-1", "smoke", "enhanced", 1)
    assert again["status"] == "queued"


def test_decon_split_must_account_exactly(db: Database) -> None:
    fire(db)
    defence_issues.add_issue(db, ACTOR, "ISS-1", "FIRE-UNI", "FF-17", "2027-04-01", sets=2)
    defence_issues.return_issue(
        db,
        ACTOR,
        "ISS-1",
        "2027-04-03",
        {"TUNIC": (0, 2, 0, 0), "TROUSER": (0, 2, 0, 0)},
    )
    defence_decon.add_decon_batch(
        db,
        ACTOR,
        "DECON-1",
        "ISS-1",
        "chemical",
        "specialist",
        4,
        cost_cents_per_piece=500,
    )
    with pytest.raises(ValidationError, match="account for all 4"):
        defence_decon.complete_decon_batch(
            db, REVIEWER, "DECON-1", "2027-04-06", 3, failed=0, disposed=0
        )
    done = defence_decon.complete_decon_batch(
        db, REVIEWER, "DECON-1", "2027-04-06", 3, failed=1, disposed=0
    )
    # One failed piece makes the batch failed; cost covers all four.
    assert done["status"] == "failed"
    assert done["total_cost_cents"] == 2000


def test_overdue_issues_report(db: Database) -> None:
    fire(db)
    defence_issues.add_issue(db, ACTOR, "ISS-1", "FIRE-UNI", "FF-17", "2027-04-01")
    defence_issues.add_issue(db, ACTOR, "ISS-2", "FIRE-UNI", "FF-18", "2027-04-10")
    report = defence_issues.overdue_issues(db, "2027-04-08")
    assert report["has_overdue"] is True
    assert report["overdue_issues"] == 1
    assert report["outstanding_pieces"] == 2
    assert report["issues"][0]["days_overdue"] == 4  # type: ignore[index]
    assert defence_issues.overdue_issues(db, "2027-04-04")["has_overdue"] is False


def test_statement_minimum_bites_on_small_activity(db: Database) -> None:
    contaminated_issue(db)
    defence_decon.add_decon_batch(
        db,
        ACTOR,
        "DECON-1",
        "ISS-1",
        "smoke",
        "enhanced",
        1,
        cost_cents_per_piece=900,
    )
    defence_decon.complete_decon_batch(db, REVIEWER, "DECON-1", "2027-04-05", 1)
    statement = defence_contracts.contract_statement(db, "UNI-1", "2027-04-01", "2027-04-30")
    assert statement["decon_cents"] == 900
    assert statement["subtotal_cents"] == 900
    assert statement["minimum_shortfall_cents"] == 4100
    assert statement["total_cents"] == 5000
