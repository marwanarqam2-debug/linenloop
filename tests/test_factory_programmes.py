"""Factory structure: plants, programmes, workers, garments, lockers."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from factory_seed import factory_world
from linenloop import (
    factory_garments,
    factory_people,
    factory_plants,
    factory_programmes,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_world_shape_and_programme_items(db: Database) -> None:
    factory_world(db)
    detail = factory_programmes.programme_detail(db, "PR-PAINT")
    assert detail["paint_class"] == "class_1"
    assert detail["weekly_rate_cents"] == 4200
    # (600 + 100) cents of items x 5 changes a week.
    assert detail["items_weekly_cents"] == 3500
    assert [item["item_kind"] for item in detail["items"]] == ["cap", "coverall"]
    esd = factory_programmes.get_programme(db, "PR-ESD")
    assert esd["esd_min_ohms"] == 100000
    assert esd["esd_max_ohms"] == 100000000
    assert len(factory_people.list_workers(db, plant_code="PL-1")) == 6
    locker = factory_people.get_locker(db, "LK-1")
    assert locker["status"] == "assigned"
    assert locker["worker_code"] == "W-1"


def test_line_and_shift_rules(db: Database) -> None:
    factory_world(db)
    with pytest.raises(ValidationError, match="zone class"):
        factory_plants.add_line(db, ACTOR, "LN-X", "PL-1", "Booth", "paint")
    with pytest.raises(ValidationError, match="only a paint line"):
        factory_plants.add_line(db, ACTOR, "LN-Y", "PL-1", "Trim", "assembly", zone_class="class_2")
    with pytest.raises(ValidationError, match="same minute"):
        factory_plants.add_shift(db, ACTOR, "SH-X", "PL-1", "Odd", "06:00", "06:00")
    night = factory_plants.get_shift(db, "SH-N")
    assert (night["starts_at"], night["ends_at"]) == ("22:00", "06:00")


def test_programme_regime_rules(db: Database) -> None:
    factory_world(db)
    with pytest.raises(ValidationError, match="both paint-shop and ESD"):
        factory_programmes.add_programme(
            db,
            ACTOR,
            "PR-BAD",
            "PL-1",
            "Bad",
            "painter",
            "coverall",
            paint_class="class_2",
            requires_esd=True,
            esd_min_ohms=1,
            esd_max_ohms=2,
            esd_interval_days=30,
        )
    with pytest.raises(ValidationError, match="must exceed"):
        factory_programmes.add_programme(
            db,
            ACTOR,
            "PR-BAD2",
            "PL-1",
            "Bad",
            "tech",
            "smock",
            requires_esd=True,
            esd_min_ohms=1000,
            esd_max_ohms=1000,
            esd_interval_days=30,
        )
    with pytest.raises(ValidationError, match="need an ESD programme"):
        factory_programmes.add_programme(
            db, ACTOR, "PR-BAD3", "PL-1", "Bad", "tech", "smock", esd_min_ohms=5
        )
    # A second programme for the painter role cannot also activate.
    factory_programmes.add_programme(
        db,
        ACTOR,
        "PR-PAINT2",
        "PL-1",
        "Paint v2",
        "painter",
        "coverall",
        paint_class="class_1",
    )
    with pytest.raises(ConflictError, match="already has active programme PR-PAINT"):
        factory_programmes.set_programme_status(db, ACTOR, "PR-PAINT2", "active")


def test_worker_enrolment_rules(db: Database) -> None:
    factory_world(db)
    with pytest.raises(ValidationError, match="no active workwear programme"):
        factory_people.add_worker(db, ACTOR, "W-9", "PL-1", "welder", "M")
    factory_plants.add_plant(db, ACTOR, "PL-2", "Component plant", "component")
    factory_plants.add_line(db, ACTOR, "LN-C1", "PL-2", "Machining", "machining")
    with pytest.raises(ValidationError, match="different plant"):
        factory_people.add_worker(db, ACTOR, "W-10", "PL-1", "fitter", "M", line_code="LN-C1")
    with pytest.raises(ConflictError, match="already holds locker LK-1"):
        factory_people.add_locker(db, ACTOR, "LK-2", "PL-1", "paint")
        factory_people.locker_changeover(db, ACTOR, "LK-2", "W-1", "assign", "2027-03-02")


def test_garment_must_match_programme(db: Database) -> None:
    factory_world(db)
    with pytest.raises(ValidationError, match="contamination class class_1"):
        factory_garments.add_garment(db, ACTOR, "G-X1", "PR-PAINT", "M")
    with pytest.raises(ValidationError, match="requires ESD-rated"):
        factory_garments.add_garment(db, ACTOR, "G-X2", "PR-ESD", "M")
    with pytest.raises(ValidationError, match="forbids ESD-rated"):
        factory_garments.add_garment(db, ACTOR, "G-X3", "PR-ASSY", "M", esd_rated=True)
    with pytest.raises(ValidationError, match="dresses workers in coverall"):
        factory_garments.add_garment(
            db,
            ACTOR,
            "G-X4",
            "PR-PAINT",
            "M",
            garment_kind="smock",
            contamination_class="class_1",
        )


def test_locker_changeover_history(db: Database) -> None:
    factory_world(db)
    result = factory_people.locker_changeover(db, ACTOR, "LK-1", "W-1", "swap", "2027-03-08", 2)
    assert [row["kind"] for row in result["changeovers"]] == ["assign", "swap"]
    with pytest.raises(StateError, match="not assigned to worker W-2"):
        factory_people.locker_changeover(db, ACTOR, "LK-1", "W-2", "swap", "2027-03-09", 1)
    released = factory_people.locker_changeover(db, ACTOR, "LK-1", "W-1", "release", "2027-03-15")
    assert released["status"] == "available"
    assert released["worker_code"] is None
