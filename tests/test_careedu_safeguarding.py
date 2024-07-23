"""Collectors, two-person handovers, access log, lost property."""

from __future__ import annotations

import pytest

from careedu_seed import (
    ACTOR,
    bag_and_garment,
    care_home,
    collector,
    ready_collection,
    resident,
    segregation_rules,
)
from linenloop import (
    careedu_access,
    careedu_collections,
    careedu_garments,
    careedu_lost,
    careedu_safeguarding,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def _setup(db: Database) -> None:
    care_home(db)
    segregation_rules(db)
    resident(db)
    bag_and_garment(db)
    ready_collection(db)
    collector(db)


def test_handover_partial_then_final_returns_garments(db: Database) -> None:
    _setup(db)
    handover = careedu_safeguarding.add_handover(
        db, ACTOR, "HO-1", "COL-1", "COLR-1", "STAFF-2", 3, "2027-01-09"
    )
    assert handover["pieces_returned"] == 3
    collection = careedu_collections.get_collection(db, "COL-1")
    assert collection["status"] == "ready"
    assert collection["pieces_outstanding"] == 1
    careedu_safeguarding.add_handover(
        db, ACTOR, "HO-2", "COL-1", "COLR-1", "STAFF-2", 1, "2027-01-09"
    )
    collection = careedu_collections.get_collection(db, "COL-1")
    assert collection["status"] == "returned"
    assert collection["pieces_outstanding"] == 0
    assert collection["returned_on"] == "2027-01-09"


def test_handover_requires_witness_and_second_person(db: Database) -> None:
    _setup(db)
    with pytest.raises(ConflictError, match="witness"):
        careedu_safeguarding.add_handover(db, ACTOR, "HO-1", "COL-1", "COLR-1", "", 4, "2027-01-09")
    with pytest.raises(ConflictError, match="second person"):
        careedu_safeguarding.add_handover(
            db, ACTOR, "HO-1", "COL-1", "COLR-1", ACTOR, 4, "2027-01-09"
        )
    with pytest.raises(ConflictError, match="second person"):
        careedu_safeguarding.add_handover(
            db, ACTOR, "HO-1", "COL-1", "COLR-1", "FAM-9", 4, "2027-01-09"
        )


def test_handover_collector_window_scope_and_revocation(db: Database) -> None:
    _setup(db)
    resident(db, code="RES-2")
    careedu_safeguarding.add_collector(
        db,
        ACTOR,
        "COLR-2",
        "CARE-1",
        "RES-2",
        "FAM-2",
        "family",
        "2027-01-01",
        "2027-12-31",
    )
    with pytest.raises(ConflictError, match="different person"):
        careedu_safeguarding.add_handover(
            db, ACTOR, "HO-1", "COL-1", "COLR-2", "STAFF-2", 4, "2027-01-09"
        )
    with pytest.raises(ConflictError, match="not authorised on"):
        careedu_safeguarding.add_handover(
            db, ACTOR, "HO-1", "COL-1", "COLR-1", "STAFF-2", 4, "2028-01-09"
        )
    careedu_safeguarding.revoke_collector(db, ACTOR, "COLR-1", "2027-01-08", "family request")
    with pytest.raises(ConflictError, match="revoked"):
        careedu_safeguarding.add_handover(
            db, ACTOR, "HO-1", "COL-1", "COLR-1", "STAFF-2", 4, "2027-01-09"
        )


def test_handover_pieces_and_state(db: Database) -> None:
    _setup(db)
    with pytest.raises(ConflictError, match="outstanding"):
        careedu_safeguarding.add_handover(
            db, ACTOR, "HO-1", "COL-1", "COLR-1", "STAFF-2", 5, "2027-01-09"
        )
    careedu_safeguarding.add_handover(
        db, ACTOR, "HO-1", "COL-1", "COLR-1", "STAFF-2", 4, "2027-01-09"
    )
    with pytest.raises(StateError) as exc:
        careedu_safeguarding.add_handover(
            db, ACTOR, "HO-2", "COL-1", "COLR-1", "STAFF-2", 1, "2027-01-09"
        )
    assert exc.value.code == "state"


def test_access_log_records_handover_and_views(db: Database) -> None:
    _setup(db)
    careedu_access.record_access(
        db, ACTOR, "CARE-1", "RES-1", "view", "family enquiry", "2027-01-09"
    )
    careedu_safeguarding.add_handover(
        db, ACTOR, "HO-1", "COL-1", "COLR-1", "STAFF-2", 4, "2027-01-09"
    )
    rows = careedu_access.list_access_log(db, "CARE-1", "RES-1")
    assert [r["action"] for r in rows] == ["view", "handover"]
    assert all(r["actor"] == ACTOR for r in rows)
    audit = db.query("SELECT action FROM audit_log WHERE action LIKE 'careedu%' ORDER BY id")
    assert any(r["action"] == "careedu_handover.add" for r in audit)


def test_lost_property_retention_claim_and_disposal(db: Database) -> None:
    _setup(db)
    lost = careedu_lost.add_lost_property(
        db, ACTOR, "LOST-1", "CARE-1", "RES-1", "daywear", "blue cardigan", "2027-01-05"
    )
    # 90 stated retention days from 2027-01-05.
    assert lost["retention_until"] == "2027-04-05"
    with pytest.raises(ConflictError, match="retained until"):
        careedu_lost.dispose_lost_property(db, ACTOR, "LOST-1", "donated", "STAFF-2", "2027-04-04")
    claimed = careedu_lost.claim_lost_property(db, ACTOR, "LOST-1", "COLR-1", "2027-02-01")
    assert claimed["status"] == "claimed"
    assert claimed["collector_code"] == "COLR-1"
    with pytest.raises(StateError):
        careedu_lost.dispose_lost_property(db, ACTOR, "LOST-1", "donated", "STAFF-2", "2027-05-01")


def test_lost_disposal_witness_and_retention_due(db: Database) -> None:
    _setup(db)
    careedu_lost.add_lost_property(
        db, ACTOR, "LOST-1", "CARE-1", "", "towel", "unlabelled towel", "2027-01-05"
    )
    assert careedu_lost.retention_due(db, "2027-04-04") == []
    due = careedu_lost.retention_due(db, "2027-04-10")
    assert len(due) == 1
    assert due[0]["days_past_retention"] == 5
    with pytest.raises(ConflictError, match="witness"):
        careedu_lost.dispose_lost_property(db, ACTOR, "LOST-1", "donated", "", "2027-04-10")
    disposed = careedu_lost.dispose_lost_property(
        db, ACTOR, "LOST-1", "donated", "STAFF-2", "2027-04-10"
    )
    assert disposed["status"] == "donated"
    assert disposed["disposal_method"] == "donated"


def test_garment_returned_through_handover(db: Database) -> None:
    care_home(db)
    segregation_rules(db)
    resident(db)
    bag_and_garment(db)
    careedu_collections.add_collection(
        db,
        ACTOR,
        "COL-1",
        "CARE-1",
        "RES-1",
        "BAG-1",
        "standard",
        1,
        1000,
        0,
        "2027-01-05",
        "2027-01-10",
    )
    careedu_collections.add_collection_item(db, ACTOR, "COL-1", "GAR-1", "daywear", 1, "standard")
    careedu_collections.set_collection_status(db, ACTOR, "COL-1", "in_process", "2027-01-06")
    careedu_collections.set_collection_status(db, ACTOR, "COL-1", "ready", "2027-01-08")
    collector(db)
    careedu_safeguarding.add_handover(
        db, ACTOR, "HO-1", "COL-1", "COLR-1", "STAFF-2", 1, "2027-01-09"
    )
    assert careedu_garments.get_garment(db, "GAR-1")["status"] == "returned"
