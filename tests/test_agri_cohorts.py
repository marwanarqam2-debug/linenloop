"""Holdings, sites, cohorts and garment issues: allowance and losses."""

from __future__ import annotations

import pytest

from agri_seed import SECOND, agri_world, settled_issue
from conftest import ACTOR
from linenloop import agri_cohorts, agri_holdings, agri_issues
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_holding_site_capacity_and_close_guards(db: Database) -> None:
    agri_world(db)
    with pytest.raises(ValidationError, match="worker capacity"):
        agri_cohorts.add_cohort(
            db,
            ACTOR,
            "COH-BIG",
            "SITE-PACK",
            "Too big",
            "2028",
            "2028-06-01",
            "2028-09-30",
            121,
        )
    with pytest.raises(StateError, match="active site"):
        agri_holdings.set_holding_status(db, ACTOR, "HLD-1", "closed")
    with pytest.raises(StateError, match="open cohort"):
        agri_holdings.set_site_status(db, ACTOR, "SITE-PACK", "closed")
    assert agri_holdings.list_sites(db, holding_code="HLD-1")[0]["holding_code"] == "HLD-1"


def test_cohort_overlap_refused(db: Database) -> None:
    agri_world(db)
    with pytest.raises(ConflictError, match="already has cohort"):
        agri_cohorts.add_cohort(
            db,
            ACTOR,
            "COH-2",
            "SITE-PACK",
            "Second crew",
            "2027-harvest",
            "2027-07-01",
            "2027-08-31",
            10,
        )


def test_issue_allowance_and_season_bounds(db: Database) -> None:
    agri_world(db)
    # 60 workers x 3 sets = 180 overalls, no more.
    agri_issues.add_issue(db, ACTOR, "ISS-1", "COH-HARVEST", "overalls", 180, 2500, "2027-06-01")
    with pytest.raises(ConflictError, match="allowance 180"):
        agri_issues.add_issue(db, ACTOR, "ISS-2", "COH-HARVEST", "overalls", 1, 2500, "2027-06-02")
    # A different garment kind has its own allowance.
    agri_issues.add_issue(db, ACTOR, "ISS-3", "COH-HARVEST", "hi_vis", 60, 900, "2027-06-01")
    with pytest.raises(ValidationError, match="outside cohort"):
        agri_issues.add_issue(db, ACTOR, "ISS-4", "COH-HARVEST", "gloves", 10, 300, "2027-12-01")


def test_return_lost_charge_exact_and_second_person_close(db: Database) -> None:
    agri_world(db)
    settled_issue(db)
    issue = agri_issues.get_issue(db, "ISS-1")
    assert issue["status"] == "returned"
    assert issue["total_cents"] == 180 * 2500
    # 10 lost x 2500 x 80% = 20000 exactly.
    assert issue["lost_charge_cents"] == 20_000
    with pytest.raises(ConflictError, match="second person"):
        agri_issues.close_issue(db, ACTOR, "ISS-1", "2027-09-29")
    closed = agri_issues.close_issue(db, SECOND, "ISS-1", "2027-09-29")
    assert closed["status"] == "closed"
    assert closed["closed_by"] == SECOND


def test_partial_returns_cannot_exceed_issue(db: Database) -> None:
    agri_world(db)
    agri_issues.add_issue(db, ACTOR, "ISS-1", "COH-HARVEST", "boots", 60, 4000, "2027-06-01")
    part = agri_issues.record_return(db, ACTOR, "ISS-1", 40, 5, "2027-07-01")
    assert part["status"] == "part_returned"
    with pytest.raises(ValidationError, match="exceeds"):
        agri_issues.record_return(db, ACTOR, "ISS-1", 16, 0, "2027-07-02")
    with pytest.raises(StateError, match="outstanding"):
        agri_issues.close_issue(db, SECOND, "ISS-1", "2027-07-03")
    with pytest.raises(StateError, match="not closed"):
        agri_cohorts.set_cohort_status(db, ACTOR, "COH-HARVEST", "completed")
