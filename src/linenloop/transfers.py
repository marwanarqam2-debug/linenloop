"""Inter-plant transfers: planning clean stock moves between sites.

A transfer is planned here (header and lines); dispatch, receipt,
loss write-off, return and cancellation live in
:mod:`linenloop.transfer_execution`, where every state change moves
real stock in the same transaction as the status flip.
"""

from __future__ import annotations

from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.plants import require_active_plant
from linenloop.records import ensure_new_code
from linenloop.validation import (
    check_listing,
    optional_text,
    parse_date,
    require_code,
    require_int,
)

TRANSFER_STATUSES = (
    "planned",
    "in_transit",
    "partially_received",
    "received",
    "returned",
    "cancelled",
)
_OPEN = ("planned", "in_transit", "partially_received")


@mutation
def create_transfer(
    db: Database,
    actor: str,
    code: str,
    from_plant_code: str,
    to_plant_code: str,
    scheduled_on: str | None = None,
    driver: str = "",
    notes: str = "",
) -> Row:
    code = require_code(code, "transfer code")
    if from_plant_code == to_plant_code:
        raise ValidationError("source and destination plants must differ")
    day = parse_date(scheduled_on, "scheduled date") if scheduled_on else None
    source = require_active_plant(db, from_plant_code)
    target = require_active_plant(db, to_plant_code)
    ensure_new_code(db, "transfers", code, "transfer")
    cursor = db.execute(
        "INSERT INTO transfers (code, from_plant_id, to_plant_id, scheduled_on,"
        " driver, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            source["id"],
            target["id"],
            day.isoformat() if day else None,
            optional_text(driver, "driver", 100),
            optional_text(notes, "notes"),
            utc_now(),
        ),
    )
    transfer_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "transfer.create",
        "transfer",
        transfer_id,
        {"code": code, "from": from_plant_code, "to": to_plant_code},
    )
    return get_transfer(db, code)


def get_transfer(db: Database, code: str) -> Row:
    row = db.query_one(
        "SELECT t.*, fp.code AS from_plant_code, tp.code AS to_plant_code,"
        " COALESCE(SUM(tl.quantity), 0) AS pieces,"
        " COALESCE(SUM(tl.received_quantity + tl.damaged_quantity"
        " + tl.lost_quantity + tl.returned_quantity), 0)"
        "   AS accounted_pieces"
        " FROM transfers t JOIN plants fp ON fp.id = t.from_plant_id"
        " JOIN plants tp ON tp.id = t.to_plant_id"
        " LEFT JOIN transfer_lines tl ON tl.transfer_id = t.id"
        " WHERE t.code = ? GROUP BY t.id",
        (require_code(code, "transfer code"),),
    )
    if row is None:
        raise NotFoundError(f"no such transfer: {code}")
    row["outstanding_pieces"] = int(row["pieces"]) - int(row["accounted_pieces"])
    return row


def list_transfers(
    db: Database,
    status: str | None = None,
    plant_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = check_listing(limit, status, TRANSFER_STATUSES)
    rows = db.query(
        "SELECT t.*, fp.code AS from_plant_code, tp.code AS to_plant_code,"
        " COALESCE(SUM(tl.quantity), 0) AS pieces"
        " FROM transfers t JOIN plants fp ON fp.id = t.from_plant_id"
        " JOIN plants tp ON tp.id = t.to_plant_id"
        " LEFT JOIN transfer_lines tl ON tl.transfer_id = t.id"
        " WHERE (? IS NULL OR t.status = ?)"
        "   AND (? IS NULL OR fp.code = ? OR tp.code = ?)"
        " GROUP BY t.id ORDER BY t.id DESC LIMIT ?",
        (status, status, plant_code, plant_code, plant_code, limit),
    )
    return rows


def list_transfer_lines(db: Database, code: str) -> list[Row]:
    transfer = get_transfer(db, code)
    return db.query(
        "SELECT i.code AS item_code, tl.quantity, tl.received_quantity,"
        " tl.damaged_quantity, tl.lost_quantity, tl.returned_quantity,"
        " tl.quantity - tl.received_quantity - tl.damaged_quantity"
        " - tl.lost_quantity - tl.returned_quantity"
        "   AS outstanding_quantity"
        " FROM transfer_lines tl JOIN items i ON i.id = tl.item_id"
        " WHERE tl.transfer_id = ? ORDER BY i.code",
        (transfer["id"],),
    )


@mutation
def add_transfer_line(db: Database, actor: str, code: str, item_code: str, quantity: int) -> Row:
    require_int(quantity, "quantity", 1, 1000000)
    transfer = get_transfer(db, code)
    if transfer["status"] != "planned":
        raise StateError(f"transfer {code} is {transfer['status']}; lines join while planned")
    item = get_item(db, item_code)
    if item["status"] == "retired":
        raise StateError(f"item {item_code} is retired")
    existing = db.query_one(
        "SELECT quantity FROM transfer_lines WHERE transfer_id = ? AND item_id = ?",
        (transfer["id"], item["id"]),
    )
    already = int(existing["quantity"]) if existing else 0
    db.execute(
        "INSERT INTO transfer_lines (transfer_id, item_id, quantity) VALUES (?, ?, ?)"
        " ON CONFLICT(transfer_id, item_id) DO UPDATE SET quantity = excluded.quantity",
        (transfer["id"], item["id"], already + quantity),
    )
    db.audit(
        actor,
        "transfer.line",
        "transfer",
        int(transfer["id"]),
        {"item": item_code, "quantity": quantity},
    )
    return get_transfer(db, code)
