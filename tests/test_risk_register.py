"""Risk register: scoring, controls, reviews, appetite, status rules."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_plant
from linenloop import risk_controls as rc
from linenloop import risk_register as rr
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.staff import add_staff


def seed(db: Database) -> None:
    make_plant(db)
    add_staff(db, ACTOR, "OWN-1", "Olga Owner", "supervisor", plant_code="NORTH")


def add(db: Database, code: str = "R-1", **kw: object) -> dict[str, object]:
    args: dict[str, object] = {
        "title": "Boiler failure stops wash hall",
        "category": "operational",
        "inherent_likelihood": 4,
        "inherent_impact": 5,
        "residual_likelihood": 2,
        "residual_impact": 5,
        "identified_on": "2027-01-05",
        "review_due_on": "2027-04-05",
    }
    args.update(kw)
    return rr.add_risk(db, ACTOR, code, **args)  # type: ignore[arg-type]


def test_add_risk_scores_and_bands(db: Database) -> None:
    seed(db)
    risk = add(db, owner_code="OWN-1", plant_code="NORTH")
    assert risk["inherent_score"] == 20
    assert risk["residual_score"] == 10
    assert risk["inherent_band"] == "extreme"
    assert risk["residual_band"] == "medium"
    assert risk["owner_code"] == "OWN-1"
    assert risk["plant_code"] == "NORTH"
    assert risk["status"] == "open"
    assert risk["active_controls"] == 0


def test_residual_above_inherent_refused(db: Database) -> None:
    with pytest.raises(ConflictError, match="residual score 20 exceeds inherent score 10"):
        add(db, inherent_likelihood=2, residual_likelihood=4)


def test_score_out_of_range_refused(db: Database) -> None:
    with pytest.raises(ValidationError, match="likelihood must be at most 5"):
        add(db, inherent_likelihood=6)
    with pytest.raises(ValidationError, match="impact must be at least 1"):
        add(db, residual_impact=0)


def test_duplicate_code_and_bad_category(db: Database) -> None:
    add(db)
    with pytest.raises(ConflictError, match="risk code already exists: R-1"):
        add(db)
    with pytest.raises(ValidationError, match="category must be one of"):
        add(db, "R-2", category="cosmic")


def test_review_due_before_identified_refused(db: Database) -> None:
    with pytest.raises(ConflictError, match="review due date cannot precede"):
        add(db, review_due_on="2027-01-01")


def test_unknown_owner_and_incident(db: Database) -> None:
    with pytest.raises(NotFoundError, match="no such staff member: NOPE"):
        add(db, owner_code="NOPE")
    with pytest.raises(ConflictError, match="no such incident: INC-9"):
        add(db, incident_code="INC-9")


def test_list_risks_ordered_by_residual(db: Database) -> None:
    add(db, "R-LOW", residual_likelihood=1, residual_impact=2)
    add(db, "R-HIGH")
    add(db, "R-MID", category="safety", residual_likelihood=3, residual_impact=3)
    rows = rr.list_risks(db)
    assert [row["code"] for row in rows] == ["R-HIGH", "R-MID", "R-LOW"]
    assert [row["code"] for row in rr.list_risks(db, category="safety")] == ["R-MID"]
    assert rr.list_risks(db, status="closed") == []


def test_rescore_and_closed_final(db: Database) -> None:
    add(db)
    risk = rr.rescore_risk(db, ACTOR, "R-1", 3, 4, 1, 4)
    assert (risk["inherent_score"], risk["residual_score"]) == (12, 4)
    rr.set_risk_status(db, ACTOR, "R-1", "closed", on="2027-02-01")
    with pytest.raises(StateError, match="closed; its scores are final"):
        rr.rescore_risk(db, ACTOR, "R-1", 3, 4, 1, 4)


def test_appetite_blocks_close_but_not_accept(db: Database) -> None:
    add(db)  # residual 10
    rr.set_appetite(db, ACTOR, "operational", 9)
    assert rr.appetite_for(db, "operational") == 9
    assert rr.appetite_for(db, "safety") is None
    with pytest.raises(ConflictError, match="breaches the operational appetite of 9"):
        rr.set_risk_status(db, ACTOR, "R-1", "closed")
    accepted = rr.set_risk_status(db, ACTOR, "R-1", "accepted")
    assert accepted["status"] == "accepted"
    rr.set_appetite(db, ACTOR, "operational", 12)
    closed = rr.set_risk_status(db, ACTOR, "R-1", "closed", on="2027-03-01")
    assert closed["closed_on"] == "2027-03-01"
    assert rr.list_appetite(db)[0]["max_residual_score"] == 12


def test_appetite_range_validated(db: Database) -> None:
    with pytest.raises(ValidationError, match="maximum residual score must be at most 25"):
        rr.set_appetite(db, ACTOR, "safety", 26)


def test_illegal_status_move(db: Database) -> None:
    add(db)
    rr.set_risk_status(db, ACTOR, "R-1", "monitoring")
    with pytest.raises(StateError, match="already monitoring"):
        rr.set_risk_status(db, ACTOR, "R-1", "monitoring")


def test_controls_lifecycle_and_testing(db: Database) -> None:
    seed(db)
    add(db)
    control = rc.add_control(
        db,
        ACTOR,
        "CTL-1",
        "R-1",
        "preventive",
        "Boiler serviced quarterly",
        owner_code="OWN-1",
        effectiveness=4,
        test_due_on="2027-02-01",
    )
    assert control["status"] == "planned"
    assert control["risk_code"] == "R-1"
    tested = rc.test_control(db, ACTOR, "CTL-1", "pass", "2027-01-20", "2027-04-20")
    assert tested["status"] == "active"
    assert tested["last_test_result"] == "pass"
    assert tested["test_due_on"] == "2027-04-20"
    assert rr.get_risk(db, "R-1")["active_controls"] == 1
    failed = rc.test_control(db, ACTOR, "CTL-1", "fail", "2027-04-21")
    assert failed["last_test_result"] == "fail"
    rc.retire_control(db, ACTOR, "CTL-1")
    with pytest.raises(StateError, match="retired; it cannot be tested"):
        rc.test_control(db, ACTOR, "CTL-1", "pass", "2027-05-01")
    assert [c["code"] for c in rc.list_controls(db, risk_code="R-1")] == ["CTL-1"]


def test_control_on_closed_risk_refused(db: Database) -> None:
    add(db)
    rr.set_risk_status(db, ACTOR, "R-1", "closed")
    with pytest.raises(StateError, match="closed; controls cannot be added"):
        rc.add_control(db, ACTOR, "CTL-1", "R-1", "detective", "Alarm")


def test_review_snapshots_scores_and_moves_due_date(db: Database) -> None:
    add(db)
    review = rc.review_risk(
        db, ACTOR, "REV-1", "R-1", "2027-04-01", "improved", "2027-07-01", "Servicing done"
    )
    assert (review["inherent_score"], review["residual_score"]) == (20, 10)
    risk = rr.get_risk(db, "R-1")
    assert risk["last_reviewed_on"] == "2027-04-01"
    assert risk["review_due_on"] == "2027-07-01"
    assert [r["code"] for r in rc.list_reviews(db, "R-1")] == ["REV-1"]
    with pytest.raises(ConflictError, match="next review date must be after"):
        rc.review_risk(db, ACTOR, "REV-2", "R-1", "2027-07-01", "unchanged", "2027-07-01")


def test_actor_required_and_audit_written(db: Database) -> None:
    with pytest.raises(ValidationError, match="actor is required"):
        rr.add_risk(db, "", "R-1", "T", "safety", 1, 1, 1, 1, "2027-01-01", "2027-02-01")
    add(db)
    rows = db.query("SELECT action FROM audit_log WHERE entity = 'risk'")
    assert [row["action"] for row in rows] == ["risk.add"]
