"""Sterile pack types: the declared contents of a theatre pack.

A type names a sterilisation method, shelf life, storage bounds
and a unit price in integer cents, plus its item lines. Lines
change only while draft; retiring with packs in circulation is
refused."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.healthcare_common import (
    STERILISATION_METHODS,
    count_rows,
    insert_row,
    move_status,
    require_cents,
    require_count,
    upsert_line,
)
from linenloop.items import get_item
from linenloop.records import ensure_new_code, fetch_by_code, list_select

PACK_TYPE_STATUSES = ("draft", "active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
_SELECT = (
    "SELECT t.*, (SELECT COUNT(*) FROM pack_type_lines l"
    "   WHERE l.pack_type_id = t.id) AS line_count,"
    " (SELECT COALESCE(SUM(l.quantity), 0) FROM pack_type_lines l"
    "   WHERE l.pack_type_id = t.id) AS pieces_per_pack,"
    " (SELECT COALESCE(SUM(l.quantity * i.replacement_cents), 0)"
    "   FROM pack_type_lines l JOIN items i ON i.id = l.item_id"
    "   WHERE l.pack_type_id = t.id) AS contents_value_cents,"
    " (SELECT COUNT(*) FROM sterile_packs p WHERE p.pack_type_id = t.id"
    "   AND p.status = 'sterile') AS sterile_packs"
    " FROM sterile_pack_types t"
)


@mutation
def create_pack_type(
    db: Database,
    actor: str,
    code: str,
    name: str,
    method: str,
    shelf_life_days: int,
    price_cents: int,
    storage_min_c_x10: int = 150,
    storage_max_c_x10: int = 250,
    description: str = "",
) -> Row:
    code = v.require_code(code, "pack type code")
    method = v.require_choice(method, tuple(STERILISATION_METHODS), "sterilisation method")
    low = require_count(storage_min_c_x10, "storage minimum", -200, 600)
    high = require_count(storage_max_c_x10, "storage maximum", -200, 600)
    if high <= low:
        raise ValidationError("storage maximum must exceed storage minimum")
    ensure_new_code(db, "sterile_pack_types", code, "sterile pack type")
    type_id = insert_row(
        db,
        "sterile_pack_types",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "method": method,
            "shelf_life_days": require_count(shelf_life_days, "shelf life days", 1, 730),
            "price_cents": require_cents(price_cents, "pack price"),
            "storage_min_c_x10": low,
            "storage_max_c_x10": high,
            "description": v.optional_text(description, "description", 1000),
            "created_by": actor,
            "created_at": utc_now(),
        },
    )
    db.audit(actor, "pack_type.create", "sterile_pack_type", type_id, {"code": code})
    return get_pack_type(db, code)


def get_pack_type(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{_SELECT} WHERE t.code = ?", code, "sterile pack type", "pack type code"
    )


def list_pack_types(
    db: Database,
    method: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, PACK_TYPE_STATUSES)
    method = (
        v.require_choice(method, tuple(STERILISATION_METHODS), "sterilisation method")
        if method
        else None
    )
    return list_select(db, _SELECT, "t.code", limit, ("t.method", method), ("t.status", status))


@mutation
def set_pack_type_line(
    db: Database, actor: str, pack_type_code: str, item_code: str, quantity: int
) -> Row:
    pack_type = get_pack_type(db, pack_type_code)
    if pack_type["status"] != "draft":
        raise StateError(
            f"pack type {pack_type_code} is {pack_type['status']}; contents change while draft"
        )
    item = get_item(db, item_code)
    if item["status"] != "active":
        raise StateError(f"item {item_code} is {item['status']}")
    upsert_line(
        db,
        "pack_type_lines",
        {"pack_type_id": int(pack_type["id"]), "item_id": int(item["id"])},
        {"quantity": require_count(quantity, "quantity", 1, 10000)},
    )
    db.audit(
        actor,
        "pack_type.line",
        "sterile_pack_type",
        int(pack_type["id"]),
        {"code": pack_type_code, "item": item_code},
    )
    return get_pack_type(db, pack_type_code)


def list_pack_type_lines(db: Database, pack_type_code: str) -> list[Row]:
    pack_type = get_pack_type(db, pack_type_code)
    return db.query(
        "SELECT i.code AS item_code, i.name AS item_name, l.quantity,"
        " l.quantity * i.replacement_cents AS value_cents"
        " FROM pack_type_lines l JOIN items i ON i.id = l.item_id"
        " WHERE l.pack_type_id = ? ORDER BY i.code",
        (pack_type["id"],),
    )


@mutation
def set_pack_type_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, PACK_TYPE_STATUSES, "status")
    pack_type = get_pack_type(db, code)
    if status == "active" and int(pack_type["line_count"]) == 0:
        raise StateError(f"pack type {code} has no contents; add lines first")
    if status == "retired":
        circulating = count_rows(
            db,
            "SELECT COUNT(*) AS n FROM sterile_packs WHERE pack_type_id = ?"
            " AND status IN ('sterile', 'issued', 'reserved', 'sterilising')",
            (pack_type["id"],),
        )
        if circulating:
            raise ConflictError(
                f"pack type {code} has {circulating} pack(s) in circulation;"
                " recall or expire them before retiring"
            )
    move_status(
        db,
        actor,
        "sterile_pack_types",
        "sterile_pack_type",
        pack_type,
        status,
        _TRANSITIONS,
        "sterile pack type",
    )
    return get_pack_type(db, code)
