"""Exchange ledger, quarantine decon workflow and sterile packs."""

from __future__ import annotations

import pytest

from clinic_seed import ACTOR, SECOND, ambulance_world, dental_world
from linenloop import clinic_exchanges, clinic_packs, clinic_quarantine
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_outstanding_reconciles_exactly(db: Database) -> None:
    dental_world(db)
    rows = clinic_exchanges.outstanding(db, programme_code="PROG-CHAIR")
    assert [
        (r["item_kind"], r["delivered_qty"], r["collected_qty"], r["outstanding_qty"]) for r in rows
    ] == [
        ("drape", 20, 10, 10),
        ("towel", 40, 18, 22),
    ]
    exchange = clinic_exchanges.get_exchange(db, "EX-2")
    assert exchange["variance_qty"] == 2 and exchange["flagged_qty"] == 2
    assert exchange["status"] == "reconciled" and exchange["reconciled_by"] == SECOND


def test_over_collection_and_bad_lines_refuse(db: Database) -> None:
    dental_world(db)
    with pytest.raises(ConflictError, match="exceeds the 22 it holds"):
        clinic_exchanges.record_exchange(
            db,
            ACTOR,
            "EX-X",
            "PROG-CHAIR",
            "CHAIR-1",
            "collection",
            "2027-02-10T08:00",
            "towel=0:23:0",
        )
    with pytest.raises(ValidationError, match="cannot exceed collected"):
        clinic_exchanges.record_exchange(
            db,
            ACTOR,
            "EX-Y",
            "PROG-CHAIR",
            "CHAIR-1",
            "exchange",
            "2027-02-10T08:00",
            "towel=5:3:4",
        )
    with pytest.raises(ValidationError, match="name item towel twice"):
        clinic_exchanges.record_exchange(
            db,
            ACTOR,
            "EX-Z",
            "PROG-CHAIR",
            "CHAIR-1",
            "exchange",
            "2027-02-10T08:00",
            "towel=5:0:0,towel=1:0:0",
        )
    with pytest.raises(ConflictError, match="does not belong"):
        clinic_exchanges.record_exchange(
            db,
            ACTOR,
            "EX-W",
            "PROG-CHAIR",
            "CHAIR-1",
            "exchange",
            "2027-02-10T08:00",
            "blanket=5:0:0",
        )


def test_flagged_return_opens_quarantine_with_deadline(db: Database) -> None:
    dental_world(db)
    case = clinic_quarantine.get_quarantine(db, "EX-2-Q")
    assert case["qty"] == 2 and case["status"] == "quarantined"
    assert case["flagged_at"] == "2027-02-08T08:00"
    assert case["due_at"] == "2027-02-09T08:00"  # one 24-hour SLA later
    overdue = clinic_quarantine.overdue_quarantines(db, "2027-02-10T08:00")
    assert [(row["code"], row["hours_overdue"]) for row in overdue] == [("EX-2-Q", 24)]


def test_quarantine_decon_second_person_and_breach(db: Database) -> None:
    dental_world(db)
    clinic_quarantine.move_quarantine(db, ACTOR, "EX-2-Q", "decon", on="2027-02-08T12:00")
    with pytest.raises(ConflictError, match="second person"):
        clinic_quarantine.move_quarantine(db, ACTOR, "EX-2-Q", "cleared", on="2027-02-09T07:00")
    cleared = clinic_quarantine.move_quarantine(
        db, SECOND, "EX-2-Q", "cleared", on="2027-02-10T08:00"
    )
    assert cleared["turnaround_hours"] == 48 and cleared["sla_breached"] == 1
    stats = clinic_quarantine.decon_stats(db, "DENT-1")
    assert stats["closed_cases"] == 1 and stats["breached_cases"] == 1
    assert stats["average_turnaround_milli_hours"] == 48000
    with pytest.raises(StateError, match="cannot move"):
        clinic_quarantine.move_quarantine(db, SECOND, "EX-2-Q", "decon", on="2027-02-11T08:00")


def test_reconcile_second_person_only_when_it_matters(db: Database) -> None:
    dental_world(db)
    # Balanced, unflagged: the recorder may reconcile their own exchange.
    clinic_exchanges.record_exchange(
        db,
        ACTOR,
        "EX-3",
        "PROG-CHAIR",
        "CHAIR-1",
        "exchange",
        "2027-02-12T08:00",
        "towel=10:10:0",
    )
    assert clinic_exchanges.reconcile_exchange(db, ACTOR, "EX-3", "2027-02-12")["status"] == (
        "reconciled"
    )
    # Variance: a second person must confirm the shortage is real.
    clinic_exchanges.record_exchange(
        db,
        ACTOR,
        "EX-4",
        "PROG-CHAIR",
        "CHAIR-1",
        "exchange",
        "2027-02-13T08:00",
        "towel=10:8:0",
    )
    with pytest.raises(ConflictError, match="second person"):
        clinic_exchanges.reconcile_exchange(db, ACTOR, "EX-4", "2027-02-13")
    disputed = clinic_exchanges.dispute_exchange(db, ACTOR, "EX-4", "two towels missing")
    assert disputed["status"] == "disputed"
    reconciled = clinic_exchanges.reconcile_exchange(db, SECOND, "EX-4", "2027-02-14")
    assert reconciled["status"] == "reconciled"


def test_hospital_exchange_needs_reference_and_programme(db: Database) -> None:
    ambulance_world(db)
    with pytest.raises(ValidationError, match="synthetic code"):
        clinic_exchanges.record_exchange(
            db,
            ACTOR,
            "EX-A3",
            "PROG-BLANK",
            "VEH-1",
            "hospital_exchange",
            "2027-02-06T22:00",
            "blanket=5:5:0",
            reference_code="ward 4",
        )
    with pytest.raises(ConflictError, match="needs a blanket_exchange programme"):
        clinic_exchanges.record_exchange(
            db,
            ACTOR,
            "EX-A4",
            "PROG-VEH",
            "VEH-1",
            "hospital_exchange",
            "2027-02-06T22:00",
            "blanket=5:5:0",
            reference_code="SYN-402",
        )
    case = clinic_quarantine.get_quarantine(db, "EX-A2-Q")
    assert case["qty"] == 3 and case["site_code"] == "AMB-1"


def test_pack_shelf_life_and_issue_rules(db: Database) -> None:
    dental_world(db)
    pack = clinic_packs.get_pack(db, "PACK-1")
    assert pack["expires_on"] == "2027-03-03"  # 30-day shelf from 1 February
    with pytest.raises(ConflictError, match="synthetic procedure reference"):
        clinic_packs.move_pack(db, ACTOR, "PACK-1", "issued", on="2027-02-10")
    with pytest.raises(StateError, match="expired on 2027-03-03"):
        clinic_packs.move_pack(
            db, ACTOR, "PACK-1", "issued", on="2027-03-04", reference_code="SYN-801"
        )
    issued = clinic_packs.move_pack(
        db, ACTOR, "PACK-1", "issued", on="2027-02-10", reference_code="SYN-801"
    )
    assert issued["status"] == "issued" and issued["reference_code"] == "SYN-801"
    used = clinic_packs.move_pack(db, ACTOR, "PACK-1", "used")
    assert used["status"] == "used"


def test_pack_expiry_sweep_and_expiring_report(db: Database) -> None:
    dental_world(db)
    clinic_packs.add_pack(db, ACTOR, "PACK-2", "PROG-STER", "dental_surgery", "2027-01-15")
    expiring = clinic_packs.expiring_packs(db, "2027-02-10", 7)
    assert [(row["code"], row["days_left"]) for row in expiring] == [("PACK-2", 4)]
    swept = clinic_packs.expire_sweep(db, ACTOR, "2027-02-15")
    assert swept["expired_count"] == 1 and swept["expired_codes"] == ["PACK-2"]
    assert clinic_packs.get_pack(db, "PACK-2")["status"] == "expired"
    destroyed = clinic_packs.move_pack(db, ACTOR, "PACK-2", "destroyed")
    assert destroyed["status"] == "destroyed"
    with pytest.raises(ValidationError, match="pack kind"):
        clinic_packs.add_pack(db, ACTOR, "PACK-3", "PROG-STER", "trauma", "2027-02-15")
