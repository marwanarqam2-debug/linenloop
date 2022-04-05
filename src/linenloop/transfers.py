"""Inter-plant transfers: clean stock moving between laundry sites.

A transfer is planned, dispatched (source plant pool -> transit pool held
against the destination plant), then received in one or more receipts.
Receipts may be partial and may split into good pieces (to the destination
shelf) and damaged pieces (to its repair pool). Pieces that never arrive
are written off explicitly as lost, never silently dropped, and an
in-transit transfer can be returned whole to its source. Every state
change moves real stock in the same transaction as the status flip.
"""

from __future__ import annotations

from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.inventory import apply_pool_delta, record_movement
from linenloop.items import get_item
from linenloop.plants import get_plant, require_active_plant
from linenloop.validation import (
    optional_text,
    parse_date,
    require_choice,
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
    actor = require_actor(actor)
    code = require_code(code, "transfer code")
    if from_plant_code == to_plant_code:
        raise ValidationError("source and destination plants must differ")
    day = parse_date(scheduled_on, "scheduled date") if scheduled_on else None
    with db.write():
        source = require_active_plant(db, from_plant_code)
        target = require_active_plant(db, to_plant_code)
        if db.query_one("SELECT id FROM transfers WHERE code = ?", (code,)):
            raise ConflictError(f"transfer code already exists: {code}")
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
    require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = require_choice(status, TRANSFER_STATUSES, "status")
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


def add_transfer_line(db: Database, actor: str, code: str, item_code: str, quantity: int) -> Row:
    actor = require_actor(actor)
    require_int(quantity, "quantity", 1, 1000000)
    with db.write():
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


def _lines_with_items(db: Database, transfer_id: int) -> list[Row]:
    return db.query(
        "SELECT tl.*, i.code AS item_code FROM transfer_lines tl"
        " JOIN items i ON i.id = tl.item_id WHERE tl.transfer_id = ? ORDER BY i.code",
        (transfer_id,),
    )


def dispatch_transfer(db: Database, actor: str, code: str) -> Row:
    actor = require_actor(actor)
    with db.write():
        transfer = get_transfer(db, code)
        if transfer["status"] != "planned":
            raise StateError(f"transfer {code} is {transfer['status']}, not planned")
        require_active_plant(db, str(transfer["from_plant_code"]))
        require_active_plant(db, str(transfer["to_plant_code"]))
        lines = _lines_with_items(db, int(transfer["id"]))
        if not lines:
            raise StateError(f"transfer {code} has no lines")
        for line in lines:
            quantity = int(line["quantity"])
            apply_pool_delta(
                db,
                int(line["item_id"]),
                "plant",
                -quantity,
                plant_id=int(transfer["from_plant_id"]),
            )
            apply_pool_delta(
                db,
                int(line["item_id"]),
                "transit",
                quantity,
                plant_id=int(transfer["to_plant_id"]),
            )
            record_movement(
                db,
                actor,
                int(line["item_id"]),
                "plant",
                "transit",
                quantity,
                f"transfer {code} dispatch",
                from_plant_id=int(transfer["from_plant_id"]),
                to_plant_id=int(transfer["to_plant_id"]),
            )
        db.execute(
            "UPDATE transfers SET status = 'in_transit', dispatched_at = ? WHERE id = ?",
            (utc_now(), transfer["id"]),
        )
        db.audit(actor, "transfer.dispatch", "transfer", int(transfer["id"]), {"code": code})
    return get_transfer(db, code)


def _account(
    db: Database,
    actor: str,
    transfer: Row,
    quantities: dict[str, int],
    column: str,
    target_location: str,
    reason: str,
) -> None:
    """Move ``quantities`` out of transit into ``target_location``.

    Shared by good receipt (to shelf), damaged receipt (to repair) and
    loss write-off (to retired): all three account for transit pieces and
    differ only in destination pool and the line column they increment.
    """
    lines = {str(line["item_code"]): line for line in _lines_with_items(db, int(transfer["id"]))}
    for item_code, quantity in quantities.items():
        if item_code not in lines:
            raise ValidationError(f"no line for item {item_code} on transfer {transfer['code']}")
        require_int(quantity, "quantity", 0, 1000000)
        if quantity == 0:
            continue
        line = lines[item_code]
        outstanding = (
            int(line["quantity"])
            - int(line["received_quantity"])
            - int(line["damaged_quantity"])
            - int(line["lost_quantity"])
            - int(line["returned_quantity"])
        )
        if quantity > outstanding:
            raise ConflictError(
                f"{item_code}: {quantity} exceeds {outstanding} outstanding"
                f" on transfer {transfer['code']}"
            )
        apply_pool_delta(
            db,
            int(line["item_id"]),
            "transit",
            -quantity,
            plant_id=int(transfer["to_plant_id"]),
        )
        apply_pool_delta(
            db,
            int(line["item_id"]),
            target_location,
            quantity,
            plant_id=int(transfer["to_plant_id"]) if target_location != "retired" else 0,
        )
        # Column comes from this module's own call sites, never user input.
        db.execute(
            f"UPDATE transfer_lines SET {column} = {column} + ?"  # noqa: S608
            " WHERE transfer_id = ? AND item_id = ?",
            (quantity, transfer["id"], line["item_id"]),
        )
        record_movement(
            db,
            actor,
            int(line["item_id"]),
            "transit",
            target_location,
            quantity,
            reason,
            from_plant_id=int(transfer["to_plant_id"]),
            to_plant_id=int(transfer["to_plant_id"]) if target_location != "retired" else 0,
        )


def _refresh_status(db: Database, transfer_id: int) -> str:
    row = db.query_one(
        "SELECT COALESCE(SUM(quantity), 0) AS total,"
        " COALESCE(SUM(received_quantity + damaged_quantity"
        " + lost_quantity + returned_quantity), 0) AS done"
        " FROM transfer_lines WHERE transfer_id = ?",
        (transfer_id,),
    )
    total = int(row["total"]) if row else 0
    done = int(row["done"]) if row else 0
    if done >= total:
        db.execute(
            "UPDATE transfers SET status = 'received', received_at = ? WHERE id = ?",
            (utc_now(), transfer_id),
        )
        return "received"
    db.execute("UPDATE transfers SET status = 'partially_received' WHERE id = ?", (transfer_id,))
    return "partially_received"


def receive_transfer(
    db: Database,
    actor: str,
    code: str,
    received: dict[str, int] | None = None,
    damaged: dict[str, int] | None = None,
) -> Row:
    """Receive pieces; omitted items default to everything outstanding.

    Passing explicit quantities makes a partial receipt. Damaged pieces
    are counted separately and land in the destination repair pool.
    """
    actor = require_actor(actor)
    with db.write():
        transfer = get_transfer(db, code)
        if transfer["status"] not in ("in_transit", "partially_received"):
            raise StateError(f"transfer {code} is {transfer['status']}; nothing to receive")
        if received is None and not damaged:
            received = {
                str(line["item_code"]): int(line["outstanding_quantity"])
                for line in list_transfer_lines(db, code)
                if int(line["outstanding_quantity"]) > 0
            }
        _account(
            db,
            actor,
            transfer,
            received or {},
            "received_quantity",
            "plant",
            f"transfer {code} received",
        )
        _account(
            db,
            actor,
            transfer,
            damaged or {},
            "damaged_quantity",
            "repair",
            f"transfer {code} damaged on arrival",
        )
        status = _refresh_status(db, int(transfer["id"]))
        db.audit(
            actor,
            "transfer.receive",
            "transfer",
            int(transfer["id"]),
            {"received": received or {}, "damaged": damaged or {}, "status": status},
        )
    return get_transfer(db, code)


def write_off_transfer_loss(
    db: Database, actor: str, code: str, lost: dict[str, int], reason: str = "lost in transit"
) -> Row:
    actor = require_actor(actor)
    if not lost:
        raise ValidationError("name the lost quantities, e.g. SHT-Q=3")
    with db.write():
        transfer = get_transfer(db, code)
        if transfer["status"] not in ("in_transit", "partially_received"):
            raise StateError(f"transfer {code} is {transfer['status']}; no transit stock to lose")
        _account(
            db,
            actor,
            transfer,
            lost,
            "lost_quantity",
            "retired",
            f"transfer {code}: {optional_text(reason, 'reason', 200)}",
        )
        status = _refresh_status(db, int(transfer["id"]))
        db.audit(
            actor,
            "transfer.loss",
            "transfer",
            int(transfer["id"]),
            {"lost": lost, "status": status},
        )
    return get_transfer(db, code)


def return_transfer(db: Database, actor: str, code: str) -> Row:
    """Send everything still in transit back to the source plant shelf."""
    actor = require_actor(actor)
    with db.write():
        transfer = get_transfer(db, code)
        if transfer["status"] not in ("in_transit", "partially_received"):
            raise StateError(f"transfer {code} is {transfer['status']}; nothing to return")
        for line in _lines_with_items(db, int(transfer["id"])):
            outstanding = (
                int(line["quantity"])
                - int(line["received_quantity"])
                - int(line["damaged_quantity"])
                - int(line["lost_quantity"])
                - int(line["returned_quantity"])
            )
            if outstanding == 0:
                continue
            apply_pool_delta(
                db,
                int(line["item_id"]),
                "transit",
                -outstanding,
                plant_id=int(transfer["to_plant_id"]),
            )
            apply_pool_delta(
                db,
                int(line["item_id"]),
                "plant",
                outstanding,
                plant_id=int(transfer["from_plant_id"]),
            )
            record_movement(
                db,
                actor,
                int(line["item_id"]),
                "transit",
                "plant",
                outstanding,
                f"transfer {code} returned",
                from_plant_id=int(transfer["to_plant_id"]),
                to_plant_id=int(transfer["from_plant_id"]),
            )
            db.execute(
                "UPDATE transfer_lines SET returned_quantity = returned_quantity + ?"
                " WHERE transfer_id = ? AND item_id = ?",
                (outstanding, transfer["id"], line["item_id"]),
            )
        db.execute(
            "UPDATE transfers SET status = 'returned', received_at = ? WHERE id = ?",
            (utc_now(), transfer["id"]),
        )
        db.audit(actor, "transfer.return", "transfer", int(transfer["id"]), {"code": code})
    return get_transfer(db, code)


def cancel_transfer(db: Database, actor: str, code: str) -> Row:
    actor = require_actor(actor)
    with db.write():
        transfer = get_transfer(db, code)
        if transfer["status"] != "planned":
            raise StateError(
                f"transfer {code} is {transfer['status']}; only planned transfers cancel"
                " (return an in-transit one instead)"
            )
        db.execute("UPDATE transfers SET status = 'cancelled' WHERE id = ?", (transfer["id"],))
        db.audit(actor, "transfer.cancel", "transfer", int(transfer["id"]), {"code": code})
    return get_transfer(db, code)


def open_transfers(db: Database, plant_code: str | None = None) -> list[Row]:
    """Transfers still owing pieces, oldest dispatch first."""
    if plant_code is not None:
        get_plant(db, plant_code)
    return db.query(
        "SELECT t.code, t.status, fp.code AS from_plant_code, tp.code AS to_plant_code,"
        " t.scheduled_on, t.dispatched_at,"
        " SUM(tl.quantity - tl.received_quantity - tl.damaged_quantity"
        " - tl.lost_quantity - tl.returned_quantity)"
        "   AS outstanding_pieces"
        " FROM transfers t JOIN plants fp ON fp.id = t.from_plant_id"
        " JOIN plants tp ON tp.id = t.to_plant_id"
        " JOIN transfer_lines tl ON tl.transfer_id = t.id"
        " WHERE t.status IN ('in_transit', 'partially_received')"
        "   AND (? IS NULL OR fp.code = ? OR tp.code = ?)"
        " GROUP BY t.id HAVING outstanding_pieces > 0 ORDER BY t.dispatched_at, t.code",
        (plant_code, plant_code, plant_code),
    )
