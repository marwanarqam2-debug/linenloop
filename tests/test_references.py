"""Reference consent, fatigue guard and site visits."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_customer
from linenloop import reference_visits, references
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


@pytest.fixture()
def reference(db: Database) -> None:
    make_customer(db)
    references.add_reference(
        db,
        ACTOR,
        "REF-1",
        "HTL-01",
        "granted",
        "2027-01-05",
        consent_expires_on="2027-12-31",
        max_visits_per_quarter=2,
        cooldown_days=30,
        contact_name="Jo",
    )


def host_visit(db: Database, code: str, scheduled: str, score: int = 5) -> None:
    reference_visits.request_visit(
        db, ACTOR, code, "REF-1", requested_on=scheduled, prospect_name="Prospect Hotels"
    )
    reference_visits.schedule_visit(db, ACTOR, code, scheduled)
    reference_visits.complete_visit(
        db, ACTOR, code, feedback_score=score, feedback="Spotless", outcome="won", on=scheduled
    )


def test_reference_add_and_consent_dates(db: Database) -> None:
    make_customer(db)
    with pytest.raises(StateError, match="needs the date"):
        references.add_reference(db, ACTOR, "REF-1", "HTL-01", "granted")
    with pytest.raises(ValidationError, match="expiry"):
        references.add_reference(
            db, ACTOR, "REF-1", "HTL-01", "granted", "2027-02-01", consent_expires_on="2027-01-01"
        )
    row = references.add_reference(db, ACTOR, "REF-1", "HTL-01")
    assert row["consent_status"] == "pending"
    assert row["usage"]["visits_completed"] == 0
    with pytest.raises(ConflictError, match="already has a reference"):
        references.add_reference(db, ACTOR, "REF-2", "HTL-01")
    with pytest.raises(ConflictError, match="already exists"):
        references.add_reference(db, ACTOR, "REF-1", "HTL-01")


def test_consent_transitions(db: Database, reference: None) -> None:
    with pytest.raises(StateError, match="cannot move"):
        references.set_consent(db, ACTOR, "REF-1", "pending")
    row = references.set_consent(db, ACTOR, "REF-1", "withdrawn")
    assert row["consent_status"] == "withdrawn"
    check = references.eligibility(db, "REF-1", "2027-02-01")
    assert check["eligible"] is False
    assert any("not granted" in reason for reason in check["reasons"])
    references.set_consent(db, ACTOR, "REF-1", "pending")
    row = references.set_consent(db, ACTOR, "REF-1", "granted", "2027-02-02")
    assert row["consent_on"] == "2027-02-02"
    assert references.eligibility(db, "REF-1", "2027-02-03")["eligible"] is True
    assert references.list_references(db, consent_status="granted")[0]["code"] == "REF-1"


def test_consent_expiry_blocks_eligibility(db: Database, reference: None) -> None:
    check = references.eligibility(db, "REF-1", "2028-01-15")
    assert check["eligible"] is False
    assert any("expired" in reason for reason in check["reasons"])
    with pytest.raises(StateError, match="cannot host"):
        reference_visits.request_visit(
            db, ACTOR, "V-1", "REF-1", requested_on="2028-01-15", prospect_name="Late Hotels"
        )


def test_visit_lifecycle_and_feedback(db: Database, reference: None) -> None:
    visit = reference_visits.request_visit(
        db,
        ACTOR,
        "V-1",
        "REF-1",
        requested_on="2027-01-10",
        prospect_name="Prospect Hotels",
        visitors=3,
    )
    assert visit["status"] == "requested"
    with pytest.raises(ValidationError, match="before the requested"):
        reference_visits.schedule_visit(db, ACTOR, "V-1", "2027-01-09")
    reference_visits.schedule_visit(db, ACTOR, "V-1", "2027-01-20")
    with pytest.raises(ValidationError, match="feedback score"):
        reference_visits.complete_visit(db, ACTOR, "V-1", feedback_score=9)
    done = reference_visits.complete_visit(
        db, ACTOR, "V-1", feedback_score=5, feedback="Spotless", outcome="won", on="2027-01-20"
    )
    assert done["status"] == "completed"
    assert done["outcome"] == "won"
    with pytest.raises(StateError, match="cannot move"):
        reference_visits.set_visit_status(db, ACTOR, "V-1", "cancelled")
    summary = reference_visits.feedback_summary(db, "REF-1")
    assert summary[0]["completed_visits"] == 1
    assert summary[0]["average_feedback"] == 5.0
    assert summary[0]["won"] == 1
    usage = references.usage_counts(db, "REF-1", "2027-01-25")
    assert usage["visits_this_quarter"] == 1
    assert usage["last_visit_on"] == "2027-01-20"


def test_visit_prospect_guards(db: Database, reference: None) -> None:
    with pytest.raises(ConflictError, match="its own prospect"):
        reference_visits.request_visit(
            db, ACTOR, "V-1", "REF-1", requested_on="2027-01-10", prospect_customer_code="HTL-01"
        )
    with pytest.raises(StateError, match="prospect"):
        reference_visits.request_visit(db, ACTOR, "V-1", "REF-1", requested_on="2027-01-10")
    make_customer(db, "SPA-01", "Spa", kind="spa")
    visit = reference_visits.request_visit(
        db, ACTOR, "V-1", "REF-1", requested_on="2027-01-10", prospect_customer_code="SPA-01"
    )
    assert visit["prospect_customer_code"] == "SPA-01"
    reference_visits.set_visit_status(db, ACTOR, "V-1", "declined")
    assert reference_visits.list_visits(db, status="declined")[0]["code"] == "V-1"


def test_cooldown_guard(db: Database, reference: None) -> None:
    host_visit(db, "V-1", "2027-01-20")
    check = references.eligibility(db, "REF-1", "2027-02-01")
    assert check["eligible"] is False
    assert any("cooldown" in reason for reason in check["reasons"])
    assert references.eligibility(db, "REF-1", "2027-02-19")["eligible"] is True


def test_quarter_cap_fatigue(db: Database, reference: None) -> None:
    references.set_reference_status(db, ACTOR, "REF-1", "paused")
    assert references.eligibility(db, "REF-1", "2027-01-15")["eligible"] is False
    references.set_reference_status(db, ACTOR, "REF-1", "active")
    # Cap is 2 per quarter; cooldown 30 days, so space visits out.
    host_visit(db, "V-1", "2027-01-12")
    host_visit(db, "V-2", "2027-02-15")
    check = references.eligibility(db, "REF-1", "2027-03-20")
    assert check["eligible"] is False
    assert any("fatigue cap" in reason for reason in check["reasons"])
    # Next quarter the cap resets (cooldown from 2027-02-15 has passed).
    assert references.eligibility(db, "REF-1", "2027-04-01")["eligible"] is True
    report = references.fatigue_report(db, "2027-03-20")
    assert report[0]["reference_code"] == "REF-1"
    assert report[0]["visits_this_quarter"] == 2


def test_consent_withdrawn_between_request_and_schedule(db: Database, reference: None) -> None:
    reference_visits.request_visit(
        db, ACTOR, "V-1", "REF-1", requested_on="2027-01-10", prospect_name="Prospect Hotels"
    )
    references.set_consent(db, ACTOR, "REF-1", "withdrawn")
    with pytest.raises(StateError, match="cannot host"):
        reference_visits.schedule_visit(db, ACTOR, "V-1", "2027-01-20")
    report = references.fatigue_report(db, "2027-01-15")
    assert any("not granted" in flag for flag in report[0]["flags"])


def test_fatigue_report_consent_expiring(db: Database, reference: None) -> None:
    report = references.fatigue_report(db, "2027-12-01", within_days=60)
    assert any("consent expires" in flag for flag in report[0]["flags"])
    assert references.fatigue_report(db, "2027-06-01", within_days=30) == []
