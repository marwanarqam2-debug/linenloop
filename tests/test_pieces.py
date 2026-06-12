"""Piece register: tag rules, commissioning, ranges, coverage."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_item, make_plant, seed_customer_item
from linenloop import pieces
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError


def test_register_and_get_piece(db: Database) -> None:
    seed_customer_item(db)
    make_plant(db)
    piece = pieces.register_piece(
        db, ACTOR, "SHT-000001", "SHT-Q", plant_code="NORTH", commissioned_on="2027-01-05"
    )
    assert piece["status"] == "plant_clean"
    assert piece["item_code"] == "SHT-Q"
    assert piece["plant_code"] == "NORTH"
    assert piece["wash_count"] == 0
    assert pieces.get_piece(db, "SHT-000001")["id"] == piece["id"]


def test_duplicate_tag_refused(db: Database) -> None:
    seed_customer_item(db)
    pieces.register_piece(db, ACTOR, "SHT-1", "SHT-Q")
    with pytest.raises(ConflictError, match="already registered"):
        pieces.register_piece(db, ACTOR, "SHT-1", "SHT-Q")


def test_rfid_tags_normalise_to_upper_case(db: Database) -> None:
    seed_customer_item(db)
    piece = pieces.register_piece(db, ACTOR, "e280116060000204a1b2c3d4", "SHT-Q", tag_kind="rfid")
    assert piece["tag"] == "E280116060000204A1B2C3D4"
    assert pieces.get_piece(db, "e280116060000204a1b2c3d4")["tag"] == piece["tag"]
    assert pieces.infer_tag_kind("e280116060000204a1b2c3d4") == "rfid"
    assert pieces.infer_tag_kind("SHT-1") == "barcode"


@pytest.mark.parametrize(
    "tag,kind",
    [
        ("short", "rfid"),
        ("zzzz116060000204a1b2c3d4", "rfid"),
        ("x", "barcode"),
        ("has space", "barcode"),
        ("SHT-1", "qr"),
    ],
)
def test_bad_tags_refused(tag: str, kind: str) -> None:
    with pytest.raises(ValidationError):
        pieces.require_tag(tag, kind)


def test_numeric_barcode_check_digit() -> None:
    body = "400638133393"
    good = body + str(pieces.luhn_check_digit(body))
    assert pieces.require_tag(good, "barcode") == good
    bad = body + str((pieces.luhn_check_digit(body) + 1) % 10)
    with pytest.raises(ValidationError, match="check digit"):
        pieces.require_tag(bad, "barcode")
    # Short numeric operator codes carry no check digit.
    assert pieces.require_tag("12345", "barcode") == "12345"


def test_register_range_is_all_or_nothing(db: Database) -> None:
    seed_customer_item(db)
    result = pieces.register_piece_range(db, ACTOR, "SHT-Q", "SHT", 1, 5)
    assert result["registered"] == 5
    assert result["first_tag"] == "SHT-000001"
    assert result["last_tag"] == "SHT-000005"
    with pytest.raises(ConflictError, match="nothing was commissioned"):
        pieces.register_piece_range(db, ACTOR, "SHT-Q", "SHT", 4, 5)
    assert len(pieces.list_pieces(db)) == 5


def test_register_on_retired_item_refused(db: Database) -> None:
    seed_customer_item(db)
    from linenloop.items import retire_item

    retire_item(db, ACTOR, "SHT-Q")
    with pytest.raises(StateError, match="retired"):
        pieces.register_piece(db, ACTOR, "SHT-9", "SHT-Q")


def test_list_filters_and_counts(db: Database) -> None:
    seed_customer_item(db)
    make_item(db, code="TWL-B", name="Bath towel", category="towel")
    pieces.register_piece_range(db, ACTOR, "SHT-Q", "SHT", 1, 3)
    pieces.register_piece(db, ACTOR, "TWL-1", "TWL-B", wash_count=12)
    assert len(pieces.list_pieces(db, item_code="SHT-Q")) == 3
    assert len(pieces.list_pieces(db, status="plant_clean")) == 4
    with pytest.raises(ValidationError):
        pieces.list_pieces(db, status="missing")
    counts = {(row["item_code"], row["status"]): row for row in pieces.piece_counts(db)}
    assert counts[("TWL-B", "plant_clean")]["total_washes"] == 12
    assert counts[("SHT-Q", "plant_clean")]["pieces"] == 3


def test_tagged_coverage_states_the_gap(db: Database) -> None:
    seed_customer_item(db, stock=100)
    pieces.register_piece_range(db, ACTOR, "SHT-Q", "SHT", 1, 10)
    row = next(r for r in pieces.tagged_coverage(db) if r["item_code"] == "SHT-Q")
    assert row["tagged_pieces"] == 10
    assert row["pooled_pieces"] == 100


def test_unknown_piece_not_found(db: Database) -> None:
    with pytest.raises(NotFoundError):
        pieces.get_piece(db, "NOPE-1")
    assert pieces.find_piece(db, "NOPE-1") is None


def test_export_round_trip_and_doctor(db: Database) -> None:
    from linenloop.health import health_report
    from linenloop.portability import export_snapshot, import_snapshot

    seed_customer_item(db)
    pieces.register_piece_range(db, ACTOR, "SHT-Q", "SHT", 1, 3)
    snapshot = export_snapshot(db)
    assert snapshot["version"] == 68
    assert len(snapshot["pieces"]) == 3
    fresh = Database(":memory:")
    fresh.migrate()
    import_snapshot(fresh, ACTOR, snapshot)
    assert len(pieces.list_pieces(fresh)) == 3
    fresh.close()
    checks = {check["name"]: check["status"] for check in health_report(db)["checks"]}
    assert checks["piece_wash_counts"] == "ok"
    assert checks["scan_import_totals"] == "ok"
