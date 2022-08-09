"""Bulk scan imports: every anomaly kind, stored lines, reconciliation."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_plant, seed_customer_item
from linenloop import piece_lifecycle as life
from linenloop import pieces, scans
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError
from linenloop.sites import add_site


@pytest.fixture()
def fleet(db: Database) -> None:
    seed_customer_item(db)
    make_plant(db)
    add_site(db, ACTOR, "HTL-01", "north", "North Wing")
    add_site(db, ACTOR, "HTL-01", "annex", "Annex")
    pieces.register_piece_range(db, ACTOR, "SHT-Q", "SHT", 1, 6, plant_code="NORTH")


def test_parse_scan_text() -> None:
    text = "# gate 3 export\nSHT-1, SHT-2\n\nSHT-3 SHT-4\n"
    assert scans.parse_scan_text(text) == ["SHT-1", "SHT-2", "SHT-3", "SHT-4"]


def test_import_accepts_and_moves(db: Database, fleet: None) -> None:
    result = scans.import_scans(
        db,
        ACTOR,
        "SC-1",
        "deliver",
        ["SHT-000001", "SHT-000002", "SHT-000003"],
        customer_code="HTL-01",
        site_code="north",
        scanned_at="2027-01-02T10:00",
    )
    assert result["accepted"] == 3
    assert result["status"] == "complete"
    assert pieces.get_piece(db, "SHT-000002")["status"] == "at_customer"
    assert scans.get_scan_import(db, "SC-1")["accepted"] == 3
    assert len(scans.scan_lines(db, "SC-1")) == 3


def test_import_reports_every_anomaly_kind(db: Database, fleet: None) -> None:
    life.move_piece(
        db,
        ACTOR,
        "SHT-000004",
        "deliver",
        customer_code="HTL-01",
        site_code="north",
        scanned_at="2027-01-02T10:00",
    )
    result = scans.import_scans(
        db,
        ACTOR,
        "SC-2",
        "collect",
        ["SHT-000004", "SHT-000004", "GHOST-1", "SHT-000005"],
        customer_code="HTL-01",
        site_code="annex",
        scanned_at="2027-01-03T09:00",
    )
    outcomes = {line["tag"]: line["outcome"] for line in result["anomaly_lines"]}  # type: ignore[union-attr]
    assert result["accepted"] == 0
    assert result["status"] == "partial"
    assert outcomes["GHOST-1"] == "unknown_tag"
    # SHT-000005 is still at the plant: collecting it is impossible.
    assert outcomes["SHT-000005"] == "illegal_transition"
    lines = scans.scan_lines(db, "SC-2")
    assert [line["outcome"] for line in lines] == [
        "wrong_site",
        "duplicate",
        "unknown_tag",
        "illegal_transition",
    ]
    # Anomalous pieces did not move.
    assert pieces.get_piece(db, "SHT-000004")["status"] == "at_customer"


def test_import_stale_clock_anomaly(db: Database, fleet: None) -> None:
    life.move_piece(db, ACTOR, "SHT-000001", "dispatch", scanned_at="2027-01-05T08:00")
    result = scans.import_scans(
        db,
        ACTOR,
        "SC-3",
        "deliver",
        ["SHT-000001"],
        customer_code="HTL-01",
        scanned_at="2027-01-04T08:00",
    )
    assert result["anomaly_lines"][0]["outcome"] == "stale_clock"  # type: ignore[index]


def test_import_header_errors_fail_the_file(db: Database, fleet: None) -> None:
    with pytest.raises(Exception, match="no such site"):
        scans.import_scans(
            db,
            ACTOR,
            "SC-4",
            "deliver",
            ["SHT-000001"],
            customer_code="HTL-01",
            site_code="nowhere",
        )
    assert scans.list_scan_imports(db) == []
    with pytest.raises(ValidationError, match="no tags"):
        scans.import_scans(db, ACTOR, "SC-5", "deliver", [], customer_code="HTL-01")


def test_duplicate_import_code_refused(db: Database, fleet: None) -> None:
    scans.import_scans(db, ACTOR, "SC-1", "dispatch", ["SHT-000001"])
    with pytest.raises(ConflictError):
        scans.import_scans(db, ACTOR, "SC-1", "dispatch", ["SHT-000002"])


def test_anomaly_summary_groups_by_source(db: Database, fleet: None) -> None:
    scans.import_scans(
        db,
        ACTOR,
        "SC-1",
        "dispatch",
        ["GHOST-1", "GHOST-2"],
        scanned_at="2027-01-02T08:00",
        source="rfid_gate",
    )
    rows = scans.anomaly_summary(db, "2027-01-01", "2027-01-31")
    assert rows == [{"source": "rfid_gate", "outcome": "unknown_tag", "lines": 2}]


def test_reconcile_manifest_names_gaps(db: Database, fleet: None) -> None:
    result = scans.reconcile_manifest(
        db,
        ["SHT-000001", "SHT-000002", "SHT-000003"],
        ["SHT-000001", "SHT-000002", "SHT-000002", "SHT-000006", "GHOST-9"],
    )
    assert result["matched"] == 2
    assert result["missing"] == ["SHT-000003"]
    assert result["extra"] == ["GHOST-9", "SHT-000006"]
    assert result["unknown_tags"] == ["GHOST-9"]
    assert result["duplicate_scans"] == ["SHT-000002"]
