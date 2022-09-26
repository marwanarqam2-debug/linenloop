"""Hotel room-type par modelling.

Par level is modelled, not guessed: rooms x occupancy x pieces per
room x par sets (in use, in wash, on the shelf -- conventionally
three). Each room type declares its pieces per room per item; the
model rolls every active room type at a customer up to a required
par per item and compares it with the contract par and the stock
actually held at the customer, so under-par contracts are visible
before they become shortages. All factors are milli-units so the
arithmetic is exact integer work, rounding up: half a sheet is a
sheet.
"""

from __future__ import annotations

import math
from typing import Any

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.items import get_item
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.sites import get_site


@mutation
def add_room_type(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    name: str,
    rooms: int,
    site_code: str | None = None,
    occupancy_bps: int = 10000,
    par_sets_milli: int = 3000,
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "room_types", code, "room type")
    customer = get_customer(db, customer_code)
    site_id = int(get_site(db, customer_code, site_code)["id"]) if site_code else None
    v.require_int(rooms, "rooms", minimum=1, maximum=100000)
    v.require_int(occupancy_bps, "occupancy bps", minimum=1, maximum=10000)
    v.require_int(par_sets_milli, "par sets milli", minimum=1000, maximum=10000)
    cursor = db.execute(
        "INSERT INTO room_types (code, customer_id, site_id, name, rooms,"
        " occupancy_bps, par_sets_milli, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            site_id,
            v.require_text(name, "name"),
            rooms,
            occupancy_bps,
            par_sets_milli,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "room_type.add",
        "room_type",
        int(cursor.lastrowid or 0),
        {"code": code, "customer": customer_code, "rooms": rooms},
    )
    return get_room_type(db, code)


_SELECT = (
    "SELECT rt.*, c.code AS customer_code, s.code AS site_code FROM room_types rt"
    " JOIN customers c ON c.id = rt.customer_id"
    " LEFT JOIN customer_sites s ON s.id = rt.site_id"
)


def get_room_type(db: Database, code: str) -> Row:
    room_type = fetch_by_code(db, _SELECT + " WHERE rt.code = ?", code, "room type")
    room_type["lines"] = db.query(
        "SELECT i.code AS item_code, rtl.pieces_per_room_milli FROM room_type_lines rtl"
        " JOIN items i ON i.id = rtl.item_id WHERE rtl.room_type_id = ? ORDER BY i.code",
        (room_type["id"],),
    )
    return room_type


def list_room_types(db: Database, customer_code: str | None = None) -> list[Row]:
    rows = db.query(_SELECT + " ORDER BY rt.code")
    if customer_code is not None:
        rows = [row for row in rows if row["customer_code"] == customer_code]
    return rows


@mutation
def set_room_line(
    db: Database, actor: str, room_type_code: str, item_code: str, pieces_per_room_milli: int
) -> Row:
    room_type = get_room_type(db, room_type_code)
    if room_type["status"] != "active":
        raise StateError(f"room type {room_type_code} is {room_type['status']}")
    item = get_item(db, item_code)
    v.require_int(pieces_per_room_milli, "pieces per room milli", minimum=1, maximum=100000)
    db.execute(
        "INSERT INTO room_type_lines (room_type_id, item_id, pieces_per_room_milli)"
        " VALUES (?, ?, ?)"
        " ON CONFLICT(room_type_id, item_id)"
        " DO UPDATE SET pieces_per_room_milli = excluded.pieces_per_room_milli",
        (room_type["id"], item["id"], pieces_per_room_milli),
    )
    db.audit(
        actor,
        "room_type.line",
        "room_type",
        int(room_type["id"]),
        {"code": room_type_code, "item": item_code},
    )
    return get_room_type(db, room_type_code)


@mutation
def retire_room_type(db: Database, actor: str, code: str) -> Row:
    room_type = get_room_type(db, code)
    if room_type["status"] == "retired":
        raise StateError(f"room type {code} is already retired")
    db.execute("UPDATE room_types SET status = 'retired' WHERE id = ?", (room_type["id"],))
    db.audit(actor, "room_type.retire", "room_type", int(room_type["id"]), {"code": code})
    return get_room_type(db, code)


def required_par(room_type: Row, pieces_per_room_milli: int) -> int:
    """Ceiling of rooms x occupancy x pieces/room x par sets."""
    numerator = (
        int(room_type["rooms"])
        * int(room_type["occupancy_bps"])
        * pieces_per_room_milli
        * int(room_type["par_sets_milli"])
    )
    denominator = 10000 * 1000 * 1000
    return math.ceil(numerator / denominator)


def par_model(db: Database, customer_code: str) -> dict[str, Any]:
    """Required par per item versus contract par and customer stock."""
    customer = get_customer(db, customer_code)
    required: dict[str, int] = {}
    for room_type in list_room_types(db, customer_code):
        if room_type["status"] != "active":
            continue
        full = get_room_type(db, str(room_type["code"]))
        for line in full["lines"]:
            item_code = str(line["item_code"])
            required[item_code] = required.get(item_code, 0) + required_par(
                full, int(line["pieces_per_room_milli"])
            )
    contract_par: dict[str, int] = {}
    for row in db.query(
        "SELECT i.code AS item_code, SUM(cl.par_level) AS par FROM contract_lines cl"
        " JOIN contracts c ON c.id = cl.contract_id AND c.status = 'active'"
        " JOIN items i ON i.id = cl.item_id WHERE c.customer_id = ?"
        " GROUP BY i.code",
        (customer["id"],),
    ):
        contract_par[str(row["item_code"])] = int(row["par"])
    held: dict[str, int] = {}
    for row in db.query(
        "SELECT i.code AS item_code, SUM(sb.quantity) AS qty FROM stock_balances sb"
        " JOIN items i ON i.id = sb.item_id"
        " WHERE sb.location = 'customer' AND sb.customer_id = ? GROUP BY i.code",
        (customer["id"],),
    ):
        held[str(row["item_code"])] = int(row["qty"])
    items: list[dict[str, Any]] = []
    for item_code in sorted(set(required) | set(contract_par)):
        req = required.get(item_code, 0)
        par = contract_par.get(item_code, 0)
        items.append(
            {
                "item_code": item_code,
                "required_par": req,
                "contract_par": par,
                "held_at_customer": held.get(item_code, 0),
                "par_gap": req - par,
                "under_par": req > par,
            }
        )
    return {
        "customer_code": customer_code,
        "items": items,
        "under_par_items": [i["item_code"] for i in items if i["under_par"]],
    }


def occupancy_scenario(db: Database, customer_code: str, occupancy_bps: int) -> dict[str, Any]:
    """Required par if every room type ran at a given occupancy."""
    v.require_int(occupancy_bps, "occupancy bps", minimum=1, maximum=10000)
    get_customer(db, customer_code)
    required: dict[str, int] = {}
    for room_type in list_room_types(db, customer_code):
        if room_type["status"] != "active":
            continue
        full = get_room_type(db, str(room_type["code"]))
        scenario = {**full, "occupancy_bps": occupancy_bps}
        for line in full["lines"]:
            item_code = str(line["item_code"])
            required[item_code] = required.get(item_code, 0) + required_par(
                scenario, int(line["pieces_per_room_milli"])
            )
    return {
        "customer_code": customer_code,
        "occupancy_bps": occupancy_bps,
        "required_par": required,
    }
