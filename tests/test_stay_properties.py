"""Stay properties, units, packs and seasons: shapes and guards."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_customer
from linenloop import stay_packs, stay_properties, stay_seasons
from linenloop.customers import set_customer_status
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from stay_seed import SECOND, seed_catalogue, seed_properties, stay_world


def test_property_detail_counts_units_and_capacity(db: Database) -> None:
    stay_world(db)
    detail = stay_properties.property_detail(db, "APT-1")
    assert detail["customer_code"] == "STAY-CO"
    assert detail["unit_count"] == 2
    assert detail["active_units"] == 2
    assert detail["total_sleeps"] == 6
    assert detail["live_bookings"] == 1
    park = stay_properties.property_detail(db, "PARK-1")
    assert park["open_seasons"] == 1
    assert park["total_sleeps"] == 10
    hall = stay_properties.property_detail(db, "HALL-1")
    assert hall["active_terms"] == 1
    listed = stay_properties.list_properties(db, kind="holiday_park")
    assert [row["code"] for row in listed] == ["PARK-1"]
    units = stay_properties.list_units(db, property_code="HALL-1")
    assert [row["code"] for row in units] == ["ENS-1", "SHR-1"]


def test_property_rejects_bad_terms(db: Database) -> None:
    seed_catalogue(db)
    with pytest.raises(NotFoundError):
        stay_properties.add_property(db, ACTOR, "X-1", "Nowhere", "serviced_apartments", "NOPE")
    with pytest.raises(ValidationError, match="property kind"):
        stay_properties.add_property(db, ACTOR, "X-1", "Nowhere", "hotel", "STAY-CO")
    with pytest.raises(ValidationError, match="check-out"):
        stay_properties.add_property(
            db,
            ACTOR,
            "X-1",
            "Backwards",
            "serviced_apartments",
            "STAY-CO",
            checkin_time="10:00",
            checkout_time="15:00",
        )
    stay_properties.add_property(db, ACTOR, "X-1", "Block", "serviced_apartments", "STAY-CO")
    with pytest.raises(ConflictError, match="already exists"):
        stay_properties.add_property(db, ACTOR, "X-1", "Again", "serviced_apartments", "STAY-CO")
    with pytest.raises(ValidationError, match="actor"):
        stay_properties.add_property(db, " ", "X-2", "No actor", "student_hall", "STAY-CO")


def test_unit_kind_and_capacity_must_fit_property(db: Database) -> None:
    seed_catalogue(db)
    seed_properties(db)
    with pytest.raises(ValidationError, match="holds apartment, studio"):
        stay_properties.add_unit(db, ACTOR, "BAD-1", "APT-1", "Pitch", "pitch", 4)
    with pytest.raises(ValidationError, match="sleeps exactly one"):
        stay_properties.add_unit(db, ACTOR, "BAD-2", "HALL-1", "Ensuite", "ensuite_room", 2)
    with pytest.raises(ValidationError, match="at least two"):
        stay_properties.add_unit(db, ACTOR, "BAD-3", "HALL-1", "Shared", "shared_room", 1)
    with pytest.raises(ValidationError, match="no bedrooms"):
        stay_properties.add_unit(db, ACTOR, "BAD-4", "PARK-1", "Pitch", "pitch", 4, bedrooms=1)
    with pytest.raises(ValidationError, match="at least one bedroom"):
        stay_properties.add_unit(db, ACTOR, "BAD-5", "PARK-1", "Lodge", "lodge", 4)
    with pytest.raises(ValidationError, match="sleeps"):
        stay_properties.add_unit(db, ACTOR, "BAD-6", "APT-1", "Flat", "apartment", 0, bedrooms=1)


def test_retiring_guards_live_work(db: Database) -> None:
    stay_world(db)
    with pytest.raises(StateError, match="live unit"):
        stay_properties.set_property_status(db, ACTOR, "APT-1", "retired")
    with pytest.raises(StateError, match="live booking"):
        stay_properties.set_unit_status(db, ACTOR, "APT-1A", "retired")
    paused = stay_properties.set_property_status(db, ACTOR, "APT-1", "paused")
    assert paused["status"] == "paused"
    with pytest.raises(StateError, match="already paused"):
        stay_properties.set_property_status(db, ACTOR, "APT-1", "paused")
    stay_properties.set_property_status(db, ACTOR, "APT-1", "active")
    unit = stay_properties.set_unit_status(db, ACTOR, "APT-1B", "maintenance")
    assert unit["status"] == "maintenance"
    stay_properties.set_unit_status(db, ACTOR, "APT-1B", "active")


def test_pack_lifecycle_and_exact_totals(db: Database) -> None:
    seed_catalogue(db)
    pack = stay_packs.add_pack(
        db, ACTOR, "PACK-X", "Lodge pack", 2500, unit_kind="lodge", par_sets=3
    )
    assert pack["status"] == "draft"
    with pytest.raises(StateError, match="no lines"):
        stay_packs.set_pack_status(db, SECOND, "PACK-X", "active", on="2027-01-01")
    stay_packs.add_pack_line(db, ACTOR, "PACK-X", "SHT-Q", 3)
    with pytest.raises(ConflictError, match="already carries"):
        stay_packs.add_pack_line(db, ACTOR, "PACK-X", "SHT-Q", 1)
    detail = stay_packs.add_pack_line(db, ACTOR, "PACK-X", "TWL-B", 6)
    assert detail["pieces_per_set"] == 9
    assert detail["replacement_cents_per_set"] == 3 * 2400 + 6 * 900
    assert detail["par_pieces"] == 27
    assert detail["par_charge_cents"] == 7500
    with pytest.raises(ConflictError, match="second person"):
        stay_packs.set_pack_status(db, ACTOR, "PACK-X", "active", on="2027-01-01")
    with pytest.raises(ValidationError, match="--on"):
        stay_packs.set_pack_status(db, SECOND, "PACK-X", "active")
    active = stay_packs.set_pack_status(db, SECOND, "PACK-X", "active", on="2027-01-01")
    assert active["approved_by"] == SECOND
    with pytest.raises(StateError, match="only a draft"):
        stay_packs.add_pack_line(db, ACTOR, "PACK-X", "SHT-Q", 1)
    listed = stay_packs.list_packs(db, status="active", unit_kind="lodge")
    assert [row["code"] for row in listed] == ["PACK-X"]


def test_pack_rejects_bad_money_and_items(db: Database) -> None:
    seed_catalogue(db)
    with pytest.raises(ValidationError, match="integer cents"):
        stay_packs.add_pack(db, ACTOR, "PACK-Y", "Floaty", 12.5)  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="at least 1"):
        stay_packs.add_pack(db, ACTOR, "PACK-Y", "Free", 0)
    stay_packs.add_pack(db, ACTOR, "PACK-Y", "Pack", 1000)
    with pytest.raises(NotFoundError):
        stay_packs.add_pack_line(db, ACTOR, "PACK-Y", "NOPE", 1)
    with pytest.raises(ValidationError, match="quantity per set"):
        stay_packs.add_pack_line(db, ACTOR, "PACK-Y", "SHT-Q", 0)


def test_seasons_never_overlap_and_close_terminally(db: Database) -> None:
    seed_catalogue(db)
    seed_properties(db)
    with pytest.raises(ConflictError, match="SUMMER-27"):
        stay_seasons.add_season(db, ACTOR, "LATE-27", "PARK-1", "Late", "2027-08-15", "2027-09-15")
    autumn = stay_seasons.add_season(
        db,
        ACTOR,
        "AUTUMN-27",
        "PARK-1",
        "Autumn",
        "2027-09-01",
        "2027-10-31",
        peak_bps=1000,
    )
    assert autumn["status"] == "draft"
    stay_seasons.set_season_status(db, ACTOR, "AUTUMN-27", "open")
    closed = stay_seasons.set_season_status(db, ACTOR, "AUTUMN-27", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(StateError, match="cannot move"):
        stay_seasons.set_season_status(db, ACTOR, "AUTUMN-27", "open")
    with pytest.raises(ValidationError, match="closes on"):
        stay_seasons.add_season(
            db, ACTOR, "BAD-27", "PARK-1", "Backwards", "2027-11-10", "2027-11-01"
        )
    with pytest.raises(ValidationError, match="basis points"):
        stay_seasons.add_season(
            db,
            ACTOR,
            "BAD-28",
            "PARK-1",
            "Peak",
            "2027-11-01",
            "2027-11-30",
            peak_bps=10001,
        )
    listed = stay_seasons.list_seasons(db, property_code="PARK-1", status="open")
    assert [row["code"] for row in listed] == ["SUMMER-27"]


def test_customer_must_be_active(db: Database) -> None:
    make_customer(db, code="OLD-CO", name="Old Operator")
    set_customer_status(db, ACTOR, "OLD-CO", "suspended")
    with pytest.raises(StateError, match="only an active customer"):
        stay_properties.add_property(db, ACTOR, "X-9", "Block", "serviced_apartments", "OLD-CO")
