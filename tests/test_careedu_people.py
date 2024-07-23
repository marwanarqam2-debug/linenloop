"""Institutions, houses, people, bags, garments, collections."""

from __future__ import annotations

import pytest

from careedu_seed import (
    ACTOR,
    bag_and_garment,
    care_home,
    ready_collection,
    resident,
    segregation_rules,
)
from linenloop import (
    careedu_collections,
    careedu_garments,
    careedu_institutions,
    careedu_people,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError


def test_institution_requires_explicit_safeguarding_and_retention(db: Database) -> None:
    care_home(db)
    row = careedu_institutions.get_institution(db, "CARE-1")
    assert row["customer_code"] == "CUST-CARE"
    assert row["safeguarding_required"] == 1
    assert row["retention_days"] == 90
    with pytest.raises(ValidationError) as exc:
        careedu_institutions.add_institution(
            db, ACTOR, "CARE-2", "CUST-CARE", "care_home", "X", 2, 90
        )
    assert exc.value.code == "validation"
    with pytest.raises(NotFoundError) as exc:
        careedu_institutions.add_institution(db, ACTOR, "CARE-2", "NOPE", "care_home", "X", 1, 90)
    assert exc.value.code == "not_found"


def test_house_capacity_is_enforced(db: Database) -> None:
    care_home(db)
    careedu_institutions.add_house(db, ACTOR, "WARD-A", "CARE-1", "ward", "Ward A", 1)
    resident(db, house="WARD-A")
    with pytest.raises(ConflictError, match="at capacity"):
        resident(db, code="RES-2", house="WARD-A")
    house = careedu_institutions.get_house(db, "WARD-A")
    assert house["occupants"] == 1
    assert house["free_places"] == 0


def test_billing_mode_and_split_must_agree(db: Database) -> None:
    care_home(db)
    with pytest.raises(ConflictError):
        resident(db, billing_mode="institution", split_bps=4000)
    with pytest.raises(ConflictError):
        resident(db, billing_mode="split", split_bps=10000)
    with pytest.raises(ValidationError):
        resident(db, split_bps=True)  # type: ignore[arg-type]
    person = resident(db)
    assert person["split_bps"] == 4000
    assert person["institution_code"] == "CARE-1"


def test_garment_label_is_unique_and_owned(db: Database) -> None:
    care_home(db)
    resident(db)
    resident(db, code="RES-2")
    bag_and_garment(db)
    with pytest.raises(ConflictError, match="label"):
        careedu_garments.add_garment(db, ACTOR, "GAR-2", "RES-2", "", "", "daywear", "LBL-1", 100)
    with pytest.raises(ConflictError, match="does not belong"):
        careedu_garments.add_garment(
            db, ACTOR, "GAR-3", "RES-2", "BAG-1", "", "daywear", "LBL-3", 100
        )
    garment = careedu_garments.get_garment(db, "GAR-1")
    assert garment["replacement_cents"] == 2500
    assert garment["status"] == "registered"


def test_segregation_rule_uniqueness_and_infectious_double_bag(db: Database) -> None:
    care_home(db)
    segregation_rules(db)
    with pytest.raises(ConflictError, match="already has"):
        careedu_institutions.add_segregation_rule(
            db, ACTOR, "R2", "CARE-1", "standard", "standard", 1000, 0
        )
    care_home_code = "CARE-1"
    rules = careedu_institutions.list_segregation_rules(db, care_home_code)
    assert [r["segregation"] for r in rules] == ["delicate", "infectious", "standard"]


def test_collection_checks_rule_bag_weight_and_dates(db: Database) -> None:
    care_home(db)
    segregation_rules(db)
    resident(db)
    bag_and_garment(db)
    # Infectious without double-bagging refuses.
    with pytest.raises(ConflictError, match="double-bagged"):
        careedu_collections.add_collection(
            db,
            ACTOR,
            "COL-X",
            "CARE-1",
            "RES-1",
            "",
            "infectious",
            2,
            1000,
            0,
            "2027-01-05",
            "2027-01-10",
        )
    # Over the bag capacity refuses.
    with pytest.raises(ConflictError, match="capacity"):
        careedu_collections.add_collection(
            db,
            ACTOR,
            "COL-X",
            "CARE-1",
            "RES-1",
            "BAG-1",
            "standard",
            2,
            9000,
            0,
            "2027-01-05",
            "2027-01-10",
        )
    # Bag stream must match the collection stream.
    with pytest.raises(ConflictError, match="standard bag"):
        careedu_collections.add_collection(
            db,
            ACTOR,
            "COL-X",
            "CARE-1",
            "RES-1",
            "BAG-1",
            "delicate",
            2,
            1000,
            0,
            "2027-01-05",
            "2027-01-10",
        )
    # Due before collected refuses.
    with pytest.raises(ConflictError, match="due date"):
        careedu_collections.add_collection(
            db,
            ACTOR,
            "COL-X",
            "CARE-1",
            "RES-1",
            "BAG-1",
            "standard",
            2,
            1000,
            0,
            "2027-01-10",
            "2027-01-05",
        )
    row = ready_collection(db)
    assert row["pieces_outstanding"] == 4
    assert row["status"] == "ready"


def test_collection_items_count_and_garment_state(db: Database) -> None:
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
        2,
        3000,
        0,
        "2027-01-05",
        "2027-01-10",
    )
    careedu_collections.add_collection_item(db, ACTOR, "COL-1", "GAR-1", "daywear", 1, "standard")
    assert careedu_garments.get_garment(db, "GAR-1")["status"] == "in_laundry"
    # An infectious line cannot travel in a standard collection.
    with pytest.raises(ConflictError, match="cannot travel"):
        careedu_collections.add_collection_item(db, ACTOR, "COL-1", "", "daywear", 1, "infectious")
    # Lines may not exceed the stated piece count.
    with pytest.raises(ConflictError, match="stated"):
        careedu_collections.add_collection_item(db, ACTOR, "COL-1", "", "towel", 2, "standard")
    items = careedu_collections.list_collection_items(db, "COL-1")
    assert len(items) == 1
    assert items[0]["quantity"] == 1


def test_person_leaving_blocked_by_open_collection(db: Database) -> None:
    care_home(db)
    segregation_rules(db)
    resident(db)
    bag_and_garment(db)
    ready_collection(db)
    with pytest.raises(ConflictError, match="open collection"):
        careedu_people.set_person_status(db, ACTOR, "RES-1", "left", "2027-02-01")
    with pytest.raises(StateError) as exc:
        careedu_people.set_person_status(db, ACTOR, "RES-1", "active", "2027-02-01")
    assert exc.value.code == "state"


def test_overdue_collections_exact_days(db: Database) -> None:
    care_home(db)
    segregation_rules(db)
    resident(db)
    bag_and_garment(db)
    ready_collection(db)
    rows = careedu_collections.overdue_collections(db, "2027-01-13")
    assert len(rows) == 1
    assert rows[0]["days_overdue"] == 3
    assert rows[0]["pieces_outstanding"] == 4
    assert careedu_collections.overdue_collections(db, "2027-01-10") == []


def test_institution_close_blocked(db: Database) -> None:
    care_home(db)
    resident(db)
    with pytest.raises(ConflictError, match="active people"):
        careedu_institutions.set_institution_status(db, ACTOR, "CARE-1", "closed")


def test_garment_state_machine(db: Database) -> None:
    care_home(db)
    resident(db)
    bag_and_garment(db)
    with pytest.raises(StateError):
        careedu_garments.set_garment_status(db, ACTOR, "GAR-1", "returned")
    careedu_garments.set_garment_status(db, ACTOR, "GAR-1", "lost")
    found = careedu_garments.set_garment_status(db, ACTOR, "GAR-1", "registered")
    assert found["status"] == "registered"
