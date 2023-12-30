"""Sterile pack types, packs, sterilisation cycles and expiry."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from healthcare_seed import (
    make_pack_type,
    make_sterile_packs,
    make_wash_batch,
    seed_hospital,
)
from linenloop import pack_maintenance, pack_types, sterile_packs, sterilisation
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_pack_type_lifecycle(db: Database) -> None:
    seed_hospital(db)
    pack_type = make_pack_type(db)
    assert pack_type["status"] == "active"
    assert pack_type["pieces_per_pack"] == 3
    # 2 gowns at 5000c replacement + 1 sheet at 2400c.
    assert pack_type["contents_value_cents"] == 12400
    with pytest.raises(StateError):
        pack_types.set_pack_type_line(db, ACTOR, "PACK-GOWN", "TWL-1", 1)
    with pytest.raises(ValidationError):  # storage window inverted
        pack_types.create_pack_type(
            db,
            ACTOR,
            "PACK-BAD",
            "Bad",
            "steam",
            30,
            100,
            storage_min_c_x10=250,
            storage_max_c_x10=150,
        )
    with pytest.raises(ValidationError):  # float price refused
        pack_types.create_pack_type(
            db,
            ACTOR,
            "PACK-FLOAT",
            "Float",
            "steam",
            30,
            10.5,  # type: ignore[arg-type]
        )
    pack_types.create_pack_type(db, ACTOR, "PACK-EMPTY", "Empty", "steam", 30, 100)
    with pytest.raises(StateError, match="no contents"):
        pack_types.set_pack_type_status(db, ACTOR, "PACK-EMPTY", "active")


def test_sterilisation_pass_expiry_and_cost_split(db: Database) -> None:
    seed_hospital(db)
    make_pack_type(db, shelf_life_days=90)
    packs = make_sterile_packs(db, ["SP-1", "SP-2", "SP-3"], cost_cents=1000)
    for pack in packs:
        assert pack["status"] == "sterile"
        assert pack["sterilised_at"] == "2027-01-02T09:00"
        assert pack["expires_on"] == "2027-04-02"  # 2027-01-02 + 90 days
        assert pack["cycle_count"] == 1
    # 1000c over 3 packs splits exactly: 334 + 333 + 333.
    lines = sterilisation.list_cycle_packs(db, "CYC-1")
    assert [line["allocated_cents"] for line in lines] == [334, 333, 333]
    assert sterilisation.get_cycle(db, "CYC-1")["passed_packs"] == 3
    events = sterile_packs.list_pack_events(db, "SP-1")
    assert [event["event"] for event in events] == [
        "assemble",
        "sterilisation_start",
        "sterilised",
    ]


def test_cycle_validation_negatives(db: Database) -> None:
    seed_hospital(db)
    make_pack_type(db)
    sterile_packs.assemble_pack(db, ACTOR, "SP-1", "PACK-GOWN", "2027-01-01")
    with pytest.raises(ValidationError, match="at least one pack"):
        sterilisation.create_cycle(db, ACTOR, "CYC-X", "steam", "S1", "2027-01-02T08:00", [], 10)
    with pytest.raises(ValidationError, match="must not repeat"):
        sterilisation.create_cycle(
            db, ACTOR, "CYC-X", "steam", "S1", "2027-01-02T08:00", ["SP-1", "SP-1"], 10
        )
    with pytest.raises(ConflictError, match="declares steam"):
        sterilisation.create_cycle(
            db, ACTOR, "CYC-X", "dry_heat", "S1", "2027-01-02T08:00", ["SP-1"], 10
        )
    sterile_packs.assemble_pack(db, ACTOR, "SP-2", "PACK-GOWN", "2027-01-01")
    with pytest.raises(ConflictError, match="holds 1"):
        sterilisation.create_cycle(
            db, ACTOR, "CYC-X", "steam", "S1", "2027-01-02T08:00", ["SP-1", "SP-2"], 1
        )
    sterilisation.create_cycle(db, ACTOR, "CYC-1", "steam", "S1", "2027-01-02T08:00", ["SP-1"], 10)
    with pytest.raises(StateError, match="sterilising"):
        sterilisation.create_cycle(
            db, ACTOR, "CYC-2", "steam", "S1", "2027-01-02T08:30", ["SP-1"], 10
        )
    # A pass below the steam window is refused, not recorded.
    with pytest.raises(ValidationError, match="record a failure"):
        sterilisation.complete_cycle(db, ACTOR, "CYC-1", "2027-01-02T09:00", 1000, 300, 30, "pass")
    with pytest.raises(ValidationError, match="exceeds"):
        sterilisation.complete_cycle(db, ACTOR, "CYC-1", "2027-01-02T08:20", 1340, 300, 30, "pass")
    with pytest.raises(ValidationError, match="failure reason"):
        sterilisation.complete_cycle(db, ACTOR, "CYC-1", "2027-01-02T09:00", 1000, 300, 30, "fail")
    cycle = sterilisation.complete_cycle(
        db,
        ACTOR,
        "CYC-1",
        "2027-01-02T09:00",
        1000,
        300,
        30,
        "fail",
        failure_reason="temperature excursion",
    )
    assert cycle["status"] == "failed"
    pack = sterile_packs.get_pack(db, "SP-1")
    assert pack["status"] == "quarantined"
    assert pack["quarantine_reason"] == "temperature excursion"
    with pytest.raises(StateError):
        sterilisation.complete_cycle(db, ACTOR, "CYC-1", "2027-01-02T10:00", 1340, 300, 30, "pass")


def test_cycle_abort_and_overdue(db: Database) -> None:
    seed_hospital(db)
    make_pack_type(db)
    sterile_packs.assemble_pack(db, ACTOR, "SP-1", "PACK-GOWN", "2027-01-01")
    sterilisation.create_cycle(db, ACTOR, "CYC-1", "steam", "S1", "2027-01-02T08:00", ["SP-1"], 10)
    # Steam maximum exposure is 60 minutes.
    assert sterilisation.overdue_cycles(db, "2027-01-02T08:59") == []
    overdue = sterilisation.overdue_cycles(db, "2027-01-02T09:30")
    assert [(row["code"], row["elapsed_minutes"]) for row in overdue] == [("CYC-1", 90)]
    sterilisation.abort_cycle(db, ACTOR, "CYC-1", "2027-01-02T09:35", "steriliser fault")
    assert sterile_packs.get_pack(db, "SP-1")["status"] == "assembled"


def test_pack_issue_return_reprocess(db: Database) -> None:
    seed_hospital(db)
    make_pack_type(db)
    make_sterile_packs(db, ["SP-1", "SP-2"])
    issued = sterile_packs.issue_pack(
        db, ACTOR, "SP-1", "HOSP-1", "2027-01-10T09:00", site_code="main"
    )
    assert issued["holder_customer_code"] == "HOSP-1"
    with pytest.raises(StateError, match="not sterile"):
        sterile_packs.issue_pack(db, ACTOR, "SP-1", "HOSP-1", "2027-01-10T10:00")
    # Sealed, unexpired return goes back to sterile.
    returned = sterile_packs.return_pack(db, ACTOR, "SP-1", "2027-01-12T09:00", seal_intact=True)
    assert returned["status"] == "sterile"
    assert returned["holder_customer_code"] is None
    # Opened pack returns soiled, then reprocesses via a thermal batch.
    sterile_packs.issue_pack(db, ACTOR, "SP-2", "HOSP-1", "2027-01-10T09:00", site_code="main")
    sterile_packs.open_pack(db, ACTOR, "SP-2", "2027-01-10T11:00")
    soiled = sterile_packs.return_pack(db, ACTOR, "SP-2", "2027-01-11T09:00", seal_intact=False)
    assert soiled["status"] == "returned_soiled"
    make_wash_batch(db, code="WB-REPRO", quantity=3)
    reprocessed = pack_maintenance.reprocess_pack(db, ACTOR, "SP-2", "WB-REPRO", "2027-01-12T09:00")
    assert reprocessed["status"] == "assembled"
    assert reprocessed["expires_on"] is None
    with pytest.raises(StateError):
        pack_maintenance.reprocess_pack(db, ACTOR, "SP-1", "WB-REPRO", "2027-01-12T10:00")


def test_pack_expiry_sweep_and_availability(db: Database) -> None:
    seed_hospital(db)
    make_pack_type(db, shelf_life_days=30)
    make_sterile_packs(db, ["SP-1", "SP-2"])  # expires 2027-02-01
    with pytest.raises(StateError, match="expired"):
        sterile_packs.issue_pack(db, ACTOR, "SP-1", "HOSP-1", "2027-02-02T09:00", site_code="main")
    expiring = pack_maintenance.expiring_packs(db, "2027-01-25", 10)
    assert [(row["code"], row["days_left"]) for row in expiring] == [
        ("SP-1", 7),
        ("SP-2", 7),
    ]
    result = pack_maintenance.expire_packs(db, ACTOR, "2027-02-02")
    assert result == {"as_of": "2027-02-02", "expired": 2, "pack_codes": ["SP-1", "SP-2"]}
    assert pack_maintenance.expire_packs(db, ACTOR, "2027-02-03")["expired"] == 0
    availability = pack_maintenance.pack_availability(db, "2027-02-02")
    assert availability[0]["sterile_packs"] == 0
    assert availability[0]["value_cents"] == 0


def test_pack_quarantine_release_rules(db: Database) -> None:
    seed_hospital(db)
    make_pack_type(db)
    make_sterile_packs(db, ["SP-1"])
    sterile_packs.assemble_pack(db, ACTOR, "SP-2", "PACK-GOWN", "2027-01-01")
    pack_maintenance.quarantine_pack(db, ACTOR, "SP-1", "dropped tray", "2027-01-05T09:00")
    released = pack_maintenance.release_pack_quarantine(
        db, ACTOR, "SP-1", "sterile", "2027-01-06T09:00", note="inspected"
    )
    assert released["status"] == "sterile"
    pack_maintenance.quarantine_pack(db, ACTOR, "SP-2", "suspect contents", "2027-01-05T09:00")
    with pytest.raises(StateError, match="never sterilised"):
        pack_maintenance.release_pack_quarantine(db, ACTOR, "SP-2", "sterile", "2027-01-06T09:00")
    retired = pack_maintenance.release_pack_quarantine(
        db, ACTOR, "SP-2", "retired", "2027-01-06T09:00"
    )
    assert retired["status"] == "retired"
    # Retiring the type is refused while SP-1 circulates sterile.
    with pytest.raises(ConflictError, match="in circulation"):
        pack_types.set_pack_type_status(db, ACTOR, "PACK-GOWN", "retired")


def test_assemble_requires_thermal_batch(db: Database) -> None:
    seed_hospital(db)
    make_pack_type(db)
    make_wash_batch(db, code="WB-STD", program="standard", item="TWL-1", quantity=3)
    with pytest.raises(ConflictError, match="thermal"):
        sterile_packs.assemble_pack(
            db, ACTOR, "SP-1", "PACK-GOWN", "2027-01-03", wash_batch_code="WB-STD"
        )
    make_wash_batch(db, code="WB-THERM", quantity=3)
    pack = sterile_packs.assemble_pack(
        db, ACTOR, "SP-1", "PACK-GOWN", "2027-01-03", wash_batch_code="WB-THERM"
    )
    assert pack["wash_batch_code"] == "WB-THERM"
