"""Linen packs: what one set for a unit kind contains and costs.

A pack is the linen for one unit kind -- sheets, duvet covers,
towels -- priced per set with an exact par: the number of sets a
changeover must have ready so the unit can be remade while the
soiled set is in the wash. Lines name catalogue items and
snapshot each item's replacement price when the line is added,
so a later catalogue price move never rewrites what a pack was
worth when it was approved. A pack is drafted, filled, then
activated by a second person; only an active pack can be
scheduled onto a changeover, and its lines freeze at activation
because changeovers already quoted against them.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
    stamp,
)
from linenloop.stay_common import UNIT_KINDS, insert_child_row, require_cents, require_count

PACK_STATUSES = ("draft", "active", "retired")
PACK_UNIT_KINDS = ("any", *UNIT_KINDS)
_PACK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
_PACK_SELECT = "SELECT x.* FROM stay_packs x"


@mutation
def add_pack(
    db: Database,
    actor: str,
    code: str,
    name: str,
    price_cents: int,
    unit_kind: str = "any",
    par_sets: int = 1,
) -> Row:
    """Draft a linen pack priced per set at an exact par."""
    code = v.require_code(code, "pack code")
    create_coded(
        db,
        actor,
        "stay_packs",
        "stay_pack",
        "linen pack",
        {
            "code": code,
            "name": v.require_text(name, "pack name"),
            "unit_kind": v.require_choice(unit_kind, PACK_UNIT_KINDS, "pack unit kind"),
            "par_sets": require_count(par_sets, "par sets", 1, 20),
            "price_cents": require_cents(price_cents, "pack price cents", 1),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_pack(db, code)


def get_pack(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _PACK_SELECT, code, "linen pack")


def list_packs(
    db: Database,
    status: str | None = None,
    unit_kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PACK_STATUSES)
    kind_cleaned = (
        v.require_choice(unit_kind, PACK_UNIT_KINDS, "pack unit kind") if unit_kind else None
    )
    return list_select(
        db, _PACK_SELECT, "x.code", limit, ("x.status", cleaned), ("x.unit_kind", kind_cleaned)
    )


def pack_detail(db: Database, code: str) -> Row:
    """One pack with its lines, piece count and replacement value."""
    pack = get_pack(db, code)
    lines = db.query(
        "SELECT l.qty_per_set, l.replacement_cents, i.code AS item_code,"
        " i.name AS item_name FROM stay_pack_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.pack_id = ? ORDER BY i.code",
        (pack["id"],),
    )
    pieces = sum(int(line["qty_per_set"]) for line in lines)
    replacement = sum(int(line["qty_per_set"]) * int(line["replacement_cents"]) for line in lines)
    return {
        **pack,
        "lines": lines,
        "line_count": len(lines),
        "pieces_per_set": pieces,
        "replacement_cents_per_set": replacement,
        "par_pieces": pieces * int(pack["par_sets"]),
        "par_charge_cents": int(pack["price_cents"]) * int(pack["par_sets"]),
    }


@mutation
def add_pack_line(
    db: Database,
    actor: str,
    pack_code: str,
    item_code: str,
    qty_per_set: int,
) -> Row:
    """Add a catalogue item to a draft pack at its current price."""
    pack = get_pack(db, pack_code)
    if pack["status"] != "draft":
        raise StateError(
            f"linen pack {pack_code} is {pack['status']}; only a draft pack takes lines"
        )
    item = get_item(db, item_code)
    if item["status"] != "active":
        raise StateError(f"item {item_code} is {item['status']}; only an active item joins a pack")
    qty = require_count(qty_per_set, "quantity per set", 1, 100)
    clash = db.query_one(
        "SELECT id FROM stay_pack_lines WHERE pack_id = ? AND item_id = ?",
        (pack["id"], item["id"]),
    )
    if clash is not None:
        raise ConflictError(f"linen pack {pack_code} already carries item {item_code}")
    insert_child_row(
        db,
        "stay_pack_lines",
        {
            "pack_id": int(pack["id"]),
            "item_id": int(item["id"]),
            "qty_per_set": qty,
            "replacement_cents": int(item["replacement_cents"]),
        },
    )
    audit_row(
        db,
        actor,
        "stay_pack.line_add",
        "stay_pack",
        int(pack["id"]),
        {"code": pack_code, "item": item_code, "qty_per_set": qty},
    )
    return pack_detail(db, pack_code)


@mutation
def set_pack_status(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    """Activate a filled pack (second person, dated) or retire it."""
    pack = get_pack(db, code)
    target = status.strip().lower()
    extra: dict[str, object] = {}
    if target == "active":
        require_second_person(actor, str(pack["created_by"]), f"activating pack {code}")
        if not on:
            raise ValidationError("activating a pack needs an --on date")
        detail = pack_detail(db, code)
        if int(detail["line_count"]) == 0:
            raise StateError(f"linen pack {code} has no lines; an empty pack cannot activate")
        extra = {
            "approved_by": actor,
            "approved_on": v.parse_date(on, "approved on").isoformat(),
        }
    if target == "retired" and pack["status"] == "active":
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM stay_changeovers"
            " WHERE pack_id = ? AND status IN ('scheduled', 'in_progress')",
            (pack["id"],),
        )
        if live and int(live["n"]) > 0:
            raise StateError(f"linen pack {code} still has {live['n']} scheduled changeover(s)")
    move_status(
        db,
        actor,
        "stay_packs",
        "stay_pack",
        "linen pack",
        pack,
        status,
        _PACK_TRANSITIONS,
        extra=extra,
    )
    return get_pack(db, code)


def require_pack_for_unit(db: Database, pack_code: str, unit: Row) -> Row:
    """An active pack that fits ``unit``'s kind, or a refusal."""
    pack = get_pack(db, pack_code)
    if pack["status"] != "active":
        raise StateError(
            f"linen pack {pack_code} is {pack['status']}; only an active pack is scheduled"
        )
    if pack["unit_kind"] not in ("any", unit["unit_kind"]):
        raise ValidationError(
            f"linen pack {pack_code} fits {pack['unit_kind']} units,"
            f" not {unit['unit_kind']} unit {unit['code']}"
        )
    return pack
