"""Hygiene programmes and audits: zone minimums, threshold verdicts."""

from __future__ import annotations

import pytest

from agri_seed import SECOND, agri_world, failed_audit
from conftest import ACTOR
from linenloop import agri_audits, agri_hygiene
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError


def test_zone_minimum_change_frequency_enforced(db: Database) -> None:
    agri_world(db)
    with pytest.raises(ValidationError, match="at least 3"):
        agri_hygiene.add_programme(
            db,
            ACTOR,
            "PRG-ALG",
            "SITE-FOOD",
            "Allergen line",
            "allergen",
            "aprons",
            10,
            2,
            350,
            "2027-01-01",
            "2027-12-31",
        )
    programme = agri_hygiene.add_programme(
        db,
        ACTOR,
        "PRG-ALG",
        "SITE-FOOD",
        "Allergen line",
        "allergen",
        "aprons",
        10,
        3,
        350,
        "2027-01-01",
        "2027-12-31",
    )
    assert programme["status"] == "draft"


def test_demand_check_pieces_cost_and_compliance(db: Database) -> None:
    agri_world(db)
    check = agri_hygiene.demand_check(db, "PRG-HC", "2027-03-01", days=6)
    # 40 wearers x 2 changes = 80/day, 480/week at 6 operating days.
    assert check["daily_pieces"] == 80
    assert check["weekly_pieces"] == 480
    assert check["pieces"] == 480
    assert check["cost_cents"] == 480 * 350
    assert check["compliant"] is True
    outside = agri_hygiene.demand_check(db, "PRG-HC", "2028-03-01")
    assert outside["compliant"] is False


def test_audit_pass_and_fail_verdicts(db: Database) -> None:
    agri_world(db)
    passed = agri_audits.record_audit(db, ACTOR, "AUD-P", "PRG-HC", "2027-02-01", 20, 19)
    assert passed["score_bps"] == 9500
    assert passed["result"] == "pass"
    assert passed["status"] == "recorded"
    assert passed["threshold_bps"] == 9000
    failed_audit(db)
    failed = agri_audits.get_audit(db, "AUD-1")
    assert failed["score_bps"] == 8500
    assert failed["result"] == "fail"
    assert failed["status"] == "corrective"
    assert failed["corrective_due_on"] == "2027-03-15"


def test_failed_audit_needs_due_date_and_second_person_close(db: Database) -> None:
    agri_world(db)
    with pytest.raises(ValidationError, match="corrective due date"):
        agri_audits.record_audit(db, ACTOR, "AUD-1", "PRG-HC", "2027-03-01", 20, 10)
    failed_audit(db)
    with pytest.raises(ConflictError, match="second person"):
        agri_audits.close_audit(db, ACTOR, "AUD-1", "2027-03-10", note="retained staff")
    with pytest.raises(ValidationError, match="needs a note"):
        agri_audits.close_audit(db, SECOND, "AUD-1", "2027-03-10")
    closed = agri_audits.close_audit(
        db, SECOND, "AUD-1", "2027-03-10", note="extra change station fitted"
    )
    assert closed["status"] == "closed"
    assert closed["closed_by"] == SECOND


def test_audit_bounds_and_same_day_refused(db: Database) -> None:
    agri_world(db)
    with pytest.raises(ValidationError, match="exceeds checks total"):
        agri_audits.record_audit(db, ACTOR, "AUD-1", "PRG-HC", "2027-03-01", 20, 21)
    agri_audits.record_audit(db, ACTOR, "AUD-1", "PRG-HC", "2027-03-01", 20, 20)
    with pytest.raises(ConflictError, match="already has audit"):
        agri_audits.record_audit(db, ACTOR, "AUD-2", "PRG-HC", "2027-03-01", 20, 20)
