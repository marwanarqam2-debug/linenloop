"""Proof of delivery: hashes, exceptions, coverage."""

from __future__ import annotations

import hashlib

import pytest

from linenloop import proof_of_delivery as pod
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.customers import add_customer
from linenloop.db import Database, Row
from linenloop.deliveries import (
    add_delivery_line,
    complete_delivery,
    dispatch_delivery,
    pick_delivery,
    plan_delivery,
)
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.inventory import move_stock, receive_stock
from linenloop.items import add_item
from linenloop.plants import add_plant
from linenloop.sites import add_site

ACTOR = "sam"
PHOTO_HASH = "a" * 64


@pytest.fixture()
def seeded(db: Database) -> None:
    add_plant(db, ACTOR, "NORTH", "North plant", latitude=51.5, longitude=-0.12)
    add_customer(db, ACTOR, "HTL-01", "Harbour Hotel", "hotel")
    add_site(db, ACTOR, "HTL-01", "north", "North Wing", latitude=51.51, longitude=-0.12)
    add_item(db, ACTOR, "SHT-Q", "Queen sheet", "sheet", 185, 2400, weight_grams=650)
    add_contract(db, ACTOR, "C-1", "HTL-01", "2027-01-01", site_code="north", plant_code="NORTH")
    set_contract_line(db, ACTOR, "C-1", "SHT-Q", 100)
    set_contract_status(db, ACTOR, "C-1", "active")
    receive_stock(db, ACTOR, "SHT-Q", 500)
    move_stock(db, ACTOR, "SHT-Q", "plant", "customer", 200, customer_code="HTL-01")


def run_delivery(db: Database, code: str, on: str = "2027-02-01", complete: bool = True) -> None:
    plan_delivery(db, ACTOR, code, "C-1", on)
    add_delivery_line(db, ACTOR, code, "SHT-Q", "collect", 10)
    pick_delivery(db, ACTOR, code)
    dispatch_delivery(db, ACTOR, code)
    if complete:
        complete_delivery(db, ACTOR, code)


def record(db: Database, code: str, delivery: str, receiver: str, at: str, **kwargs: object) -> Row:
    return pod.record_pod(db, ACTOR, code, delivery, receiver, at, **kwargs)  # type: ignore[arg-type]


def test_record_and_verify_signature(db: Database, seeded: None) -> None:
    run_delivery(db, "D-1")
    row = pod.record_pod(
        db,
        ACTOR,
        "POD-1",
        "D-1",
        "Ana",
        "2027-02-01T09:15",
        signature_payload="Ana Hotel",
        signature_method="typed",
        latitude=51.51,
        longitude=-0.12,
    )
    assert row["delivery_code"] == "D-1"
    assert row["exception_kind"] == "none"
    assert row["signature_hash"] == hashlib.sha256(b"Ana Hotel").hexdigest()
    assert pod.verify_signature(db, "POD-1", "Ana Hotel")["verified"] is True
    assert pod.verify_signature(db, "POD-1", "Ana HoteI")["verified"] is False
    assert [p["code"] for p in pod.pods_for_delivery(db, "D-1")] == ["POD-1"]


def test_duplicate_clean_proof_refused_exception_reattempt_allowed(
    db: Database, seeded: None
) -> None:
    run_delivery(db, "D-1")
    pod.record_pod(db, ACTOR, "POD-1", "D-1", "Ana", "2027-02-01T09:15", signature_payload="Ana")
    with pytest.raises(ConflictError):
        pod.record_pod(
            db, ACTOR, "POD-2", "D-1", "Ana", "2027-02-01T10:00", signature_payload="Ana"
        )
    run_delivery(db, "D-2", "2027-02-03")
    pod.record_pod(
        db,
        ACTOR,
        "POD-3",
        "D-2",
        "",
        "2027-02-03T09:00",
        exception_kind="refused",
        condition_notes="gate locked",
    )
    # A re-attempt after an exception is exactly what should happen.
    retry = pod.record_pod(
        db, ACTOR, "POD-4", "D-2", "Ana", "2027-02-03T15:00", signature_payload="Ana"
    )
    assert retry["exception_kind"] == "none"
    assert [p["code"] for p in pod.pods_for_delivery(db, "D-2")] == ["POD-3", "POD-4"]


def test_proof_needs_dispatched_delivery_and_signature(db: Database, seeded: None) -> None:
    plan_delivery(db, ACTOR, "D-1", "C-1", "2027-02-01")
    with pytest.raises(StateError):
        pod.record_pod(
            db, ACTOR, "POD-1", "D-1", "Ana", "2027-02-01T09:00", signature_payload="Ana"
        )
    run_delivery(db, "D-2", "2027-02-03", complete=False)
    with pytest.raises(ValidationError):  # signed proof, no payload
        pod.record_pod(db, ACTOR, "POD-2", "D-2", "Ana", "2027-02-03T09:00")
    with pytest.raises(ValidationError):  # signed proof, no receiver
        pod.record_pod(db, ACTOR, "POD-2", "D-2", "", "2027-02-03T09:00", signature_payload="Ana")
    # Refused needs neither receiver nor signature.
    row = pod.record_pod(
        db, ACTOR, "POD-2", "D-2", "", "2027-02-03T09:00", exception_kind="refused"
    )
    assert row["signature_hash"] == ""
    assert pod.verify_signature(db, "POD-2", "anything")["verified"] is False


def test_photo_metadata_validation(db: Database, seeded: None) -> None:
    run_delivery(db, "D-1")
    row = pod.record_pod(
        db,
        ACTOR,
        "POD-1",
        "D-1",
        "",
        "2027-02-01T09:15",
        exception_kind="left_safe",
        photo_ref="photos/d1.jpg",
        photo_hash=PHOTO_HASH,
        photo_taken_at="2027-02-01T09:14",
    )
    assert row["photo_hash"] == PHOTO_HASH
    run_delivery(db, "D-2", "2027-02-03")
    with pytest.raises(ValidationError):  # hash not hex 64
        record(
            db,
            "POD-2",
            "D-2",
            "Ana",
            "2027-02-03T09:00",
            signature_payload="Ana",
            photo_ref="p.jpg",
            photo_hash="xyz",
            photo_taken_at="2027-02-03T08:59",
        )
    with pytest.raises(ValidationError):  # photo after receipt
        record(
            db,
            "POD-2",
            "D-2",
            "Ana",
            "2027-02-03T09:00",
            signature_payload="Ana",
            photo_ref="p.jpg",
            photo_hash=PHOTO_HASH,
            photo_taken_at="2027-02-03T09:01",
        )
    with pytest.raises(ValidationError):  # hash without reference
        record(
            db,
            "POD-2",
            "D-2",
            "Ana",
            "2027-02-03T09:00",
            signature_payload="Ana",
            photo_hash=PHOTO_HASH,
        )
    with pytest.raises(ValidationError):  # half a coordinate pair
        record(
            db,
            "POD-2",
            "D-2",
            "Ana",
            "2027-02-03T09:00",
            signature_payload="Ana",
            latitude=51.51,
        )


def test_coverage_and_exception_reports(db: Database, seeded: None) -> None:
    run_delivery(db, "D-1", "2027-02-01")
    pod.record_pod(db, ACTOR, "POD-1", "D-1", "Ana", "2027-02-01T09:00", signature_payload="Ana")
    run_delivery(db, "D-2", "2027-02-03")
    record(
        db,
        "POD-2",
        "D-2",
        "Ana",
        "2027-02-03T09:00",
        signature_payload="Ana",
        exception_kind="short",
        condition_notes="2 bags short",
    )
    run_delivery(db, "D-3", "2027-02-05")
    report = pod.coverage_report(db, "2027-02-01", "2027-02-28")
    assert report["delivered"] == 3
    assert report["with_clean_pod"] == 1
    assert report["without_clean_pod"] == 2
    assert report["coverage_bps"] == 3333
    assert [(m["delivery_code"], m["exceptions"]) for m in report["missing"]] == [
        ("D-2", "short"),
        ("D-3", ""),
    ]
    summary = pod.exception_summary(db, "2027-02-01", "2027-02-28")
    assert summary["records"] == 2
    assert summary["exception_records"] == 1
    assert summary["exception_bps"] == 5000
    assert summary["by_kind"]["none"] == {"records": 1, "deliveries": 1}
    assert summary["by_kind"]["short"] == {"records": 1, "deliveries": 1}
    assert summary["by_kind"]["damaged"] == {"records": 0, "deliveries": 0}
    assert pod.coverage_report(db, "2027-03-01", "2027-03-31")["coverage_bps"] == 10000
