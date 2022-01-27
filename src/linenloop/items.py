"""The item catalogue: every rentable linen type the plant handles."""

from __future__ import annotations

from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.validation import (
    optional_text,
    require_choice,
    require_code,
    require_int,
    require_text,
)

ITEM_CATEGORIES = (
    "sheet",
    "duvet_cover",
    "pillowcase",
    "towel",
    "bath_mat",
    "tablecloth",
    "napkin",
    "uniform",
    "gown",
    "blanket",
    "other",
)
WASH_PROGRAMS = ("standard", "whites_hot", "colours", "delicate", "thermal_disinfect")
ITEM_STATUSES = ("active", "retired")


def add_item(
    db: Database,
    actor: str,
    code: str,
    name: str,
    category: str,
    rental_cents: int,
    replacement_cents: int,
    size_label: str = "",
    fabric: str = "",
    weight_grams: int = 0,
    wash_program: str = "standard",
) -> Row:
    actor = require_actor(actor)
    code = require_code(code)
    with db.write():
        if db.query_one("SELECT id FROM items WHERE code = ?", (code,)):
            raise ConflictError(f"item code already exists: {code}")
        cursor = db.execute(
            "INSERT INTO items (code, name, category, size_label, fabric,"
            " weight_grams, rental_cents, replacement_cents, wash_program, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                require_text(name, "name"),
                require_choice(category, ITEM_CATEGORIES, "category"),
                optional_text(size_label, "size", 50),
                optional_text(fabric, "fabric", 100),
                require_int(weight_grams, "weight grams", 0, 100000),
                require_int(rental_cents, "rental price", minimum=0),
                require_int(replacement_cents, "replacement price", minimum=0),
                require_choice(wash_program, WASH_PROGRAMS, "wash program"),
                utc_now(),
            ),
        )
        item_id = int(cursor.lastrowid or 0)
        db.audit(actor, "item.add", "item", item_id, {"code": code})
    return get_item(db, code)


def get_item(db: Database, code: str) -> Row:
    row = db.query_one("SELECT * FROM items WHERE code = ?", (require_code(code),))
    if row is None:
        raise NotFoundError(f"no such item: {code}")
    return row


def list_items(
    db: Database, category: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT * FROM items"
        " WHERE (? IS NULL OR category = ?) AND (? IS NULL OR status = ?)"
        " ORDER BY code LIMIT ?",
        (category, category, status, status, limit),
    )


def set_item_price(
    db: Database,
    actor: str,
    code: str,
    rental_cents: int | None = None,
    replacement_cents: int | None = None,
) -> Row:
    """Change catalogue prices. Existing contract-line overrides are untouched."""
    actor = require_actor(actor)
    if rental_cents is None and replacement_cents is None:
        raise StateError("nothing to change: pass a rental and/or replacement price")
    with db.write():
        item = get_item(db, code)
        new_rental = (
            item["rental_cents"]
            if rental_cents is None
            else require_int(rental_cents, "rental price", minimum=0)
        )
        new_replacement = (
            item["replacement_cents"]
            if replacement_cents is None
            else require_int(replacement_cents, "replacement price", minimum=0)
        )
        db.execute(
            "UPDATE items SET rental_cents = ?, replacement_cents = ? WHERE id = ?",
            (new_rental, new_replacement, item["id"]),
        )
        db.audit(
            actor,
            "item.price",
            "item",
            int(item["id"]),
            {"rental_cents": new_rental, "replacement_cents": new_replacement},
        )
    return get_item(db, code)


def retire_item(db: Database, actor: str, code: str) -> Row:
    actor = require_actor(actor)
    with db.write():
        item = get_item(db, code)
        if item["status"] == "retired":
            raise StateError(f"item {code} is already retired")
        in_use = db.query_one(
            "SELECT COUNT(*) AS n FROM contract_lines cl"
            " JOIN contracts c ON c.id = cl.contract_id"
            " WHERE cl.item_id = ? AND c.status = 'active'",
            (item["id"],),
        )
        if in_use and int(in_use["n"]) > 0:
            raise ConflictError(
                f"item {code} is on {in_use['n']} active contract(s);"
                " remove it there before retiring"
            )
        db.execute("UPDATE items SET status = 'retired' WHERE id = ?", (item["id"],))
        db.audit(actor, "item.retire", "item", int(item["id"]), {"code": code})
    return get_item(db, code)
