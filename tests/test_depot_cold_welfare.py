"""Cold-chain programmes, rotations, inspections, towel services."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from depot_seed import SECOND, depot_world, inspected_cold
from linenloop import depot_cold_ops, depot_coldchain, depot_welfare
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_cold_ensemble_clo_and_headroom(db: Database) -> None:
    depot_world(db)
    programme = depot_coldchain.get_programme(db, "COLD-1")
    assert programme["total_clo_milli"] == 2600  # gloves counted once, not per pair
    assert programme["clo_headroom_milli"] == 400
    assert programme["inspection_due_on"] == ""


def test_cold_zone_terms_refused(db: Database) -> None:
    depot_world(db)
    with pytest.raises(ValidationError, match="not a frozen store"):
        depot_coldchain.add_programme(
            db,
            ACTOR,
            "COLD-WARM",
            "DPT-1",
            "Warm freezer",
            "frozen",
            -200,
            -100,
            2200,
            60,
            20,
            90,
        )
    with pytest.raises(ValidationError, match="under-rates"):
        depot_coldchain.add_programme(
            db,
            ACTOR,
            "COLD-THIN",
            "DPT-1",
            "Thin ensemble",
            "deep_frozen",
            -350,
            -280,
            2000,
            45,
            20,
            90,
        )
    with pytest.raises(ValidationError, match="empty or reversed"):
        depot_coldchain.add_programme(
            db,
            ACTOR,
            "COLD-REV",
            "DPT-1",
            "Reversed",
            "chilled",
            50,
            20,
            1000,
            120,
            15,
            90,
        )
    with pytest.raises(ValidationError, match="deci-degrees"):
        depot_coldchain.add_programme(
            db,
            ACTOR,
            "COLD-FLOAT",
            "DPT-1",
            "Float temp",
            "chilled",
            0,
            50.0,
            1000,
            120,
            15,
            90,  # type: ignore[arg-type]
        )


def test_cold_activation_needs_required_clo(db: Database) -> None:
    depot_world(db)
    depot_coldchain.add_programme(
        db,
        ACTOR,
        "COLD-2",
        "DPT-1",
        "Chill room",
        "chilled",
        0,
        50,
        1000,
        120,
        15,
        90,
    )
    depot_coldchain.add_garment(db, ACTOR, "COLD-2", "JACKET", "Chill jacket", 600)
    with pytest.raises(StateError, match="add insulation"):
        depot_coldchain.set_programme_status(db, ACTOR, "COLD-2", "active")
    depot_coldchain.add_garment(db, ACTOR, "COLD-2", "TROUSER", "Chill trouser", 500)
    active = depot_coldchain.set_programme_status(db, ACTOR, "COLD-2", "active")
    assert active["total_clo_milli"] == 1100


def test_rotation_compliant_and_breach(db: Database) -> None:
    depot_world(db)
    ok = depot_cold_ops.record_rotation(
        db, ACTOR, "ROT-1", "COLD-1", "WH-01", "2027-01-05", 4, 230, rest_minutes=65
    )
    assert ok["allowed_exposure_minutes"] == 240
    assert ok["required_rest_minutes"] == 60
    assert ok["result"] == "compliant"
    breach = depot_cold_ops.record_rotation(
        db, ACTOR, "ROT-2", "COLD-1", "WH-02", "2027-01-05", 4, 265, rest_minutes=40
    )
    assert breach["result"] == "breach"
    assert breach["excess_minutes"] == 25
    assert breach["rest_shortfall_minutes"] == 20
    with pytest.raises(ConflictError, match="already has a rotation"):
        depot_cold_ops.record_rotation(
            db, ACTOR, "ROT-3", "COLD-1", "WH-01", "2027-01-05", 2, 100, rest_minutes=20
        )
    breaches = depot_cold_ops.list_rotations(db, result="breach")
    assert [row["code"] for row in breaches] == ["ROT-2"]


def test_inspection_pass_fail_and_second_person(db: Database) -> None:
    depot_world(db)
    with pytest.raises(ConflictError, match="second person"):
        depot_cold_ops.record_inspection(db, ACTOR, "INSP-X", "COLD-1", "2027-01-10", 40, 1)
    inspected_cold(db)
    programme = depot_coldchain.get_programme(db, "COLD-1")
    assert programme["latest_inspection_result"] == "pass"
    assert programme["inspection_due_on"] == "2027-04-10"
    failed = depot_cold_ops.record_inspection(db, SECOND, "INSP-2", "COLD-1", "2027-04-08", 40, 4)
    assert failed["fail_bps"] == 1000
    assert failed["result"] == "fail"
    with pytest.raises(ValidationError, match="cannot exceed the sample"):
        depot_cold_ops.record_inspection(db, SECOND, "INSP-3", "COLD-1", "2027-04-09", 10, 11)


def test_welfare_service_needs_facilities(db: Database) -> None:
    depot_world(db)
    from linenloop import depot_sites

    depot_sites.add_depot(db, ACTOR, "DPT-7", "Bare yard", "road_freight")
    depot_sites.set_depot_status(db, ACTOR, "DPT-7", "active")
    with pytest.raises(ValidationError, match="no showers"):
        depot_welfare.add_service(
            db, ACTOR, "WEL-7", "DPT-7", "shower_towel", "Shower towels", 100, 60, 2
        )
    with pytest.raises(ValidationError, match="shelf can never be full"):
        depot_welfare.add_service(
            db, ACTOR, "WEL-8", "DPT-1", "locker_towel", "Locker towels", 100, 120, 2
        )


def test_towel_count_ok_shortage_and_replenish(db: Database) -> None:
    depot_world(db)
    ok = depot_welfare.record_count(db, ACTOR, "CNT-1", "WEL-1", "2027-01-06", 200, 60, 40)
    assert ok["result"] == "ok"
    assert ok["missing_count"] == 0
    assert ok["replenish_count"] == 0
    short = depot_welfare.record_count(db, ACTOR, "CNT-2", "WEL-1", "2027-01-13", 150, 70, 60)
    assert short["accounted_count"] == 280
    assert short["missing_count"] == 20
    assert short["missing_charge_cents"] == 16_000
    assert short["replenish_count"] == 30
    assert short["result"] == "shortage"
    service = depot_welfare.get_service(db, "WEL-1")
    assert service["latest_missing_count"] == 20
    with pytest.raises(ValidationError, match="recount"):
        depot_welfare.record_count(db, ACTOR, "CNT-3", "WEL-1", "2027-01-20", 250, 60, 40)
