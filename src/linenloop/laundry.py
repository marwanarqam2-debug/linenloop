"""Wash batches: soiled stock through the plant and back to the shelf.

A batch has one wash program and a machine capacity in grams. Lines may
only join a batch whose program matches the item's wash program -- thermal
disinfection loads and delicates must never mix -- and the total dry weight
may not exceed capacity. Finishing a batch moves its stock wash -> plant;
failing one sends it to repair for inspection instead of silently returning
suspect stock to the shelf.
"""

from __future__ import annotations

from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.inventory import move_stock
from linenloop.items import WASH_PROGRAMS, get_item
from linenloop.machines import record_machine_cycle, require_machine_for_batch
from linenloop.plants import resolve_plant_id
from linenloop.validation import optional_text, require_choice, require_code, require_int

BATCH_STATUSES = ("queued", "washing", "drying", "finishing", "done", "failed")
_NEXT: dict[str, str] = {
    "queued": "washing",
    "washing": "drying",
    "drying": "finishing",
    "finishing": "done",
}


def create_batch(
    db: Database,
    actor: str,
    code: str,
    program: str,
    capacity_grams: int = 0,
    machine: str = "",
    plant_code: str | None = None,
    machine_code: str | None = None,
) -> Row:
    """Create a queued batch, optionally bound to a plant and machine.

    Naming a machine validates program and capacity against the registry
    and defaults the batch capacity to the machine's; naming a plant puts
    the batch's stock movements in that plant's wash/repair/shelf pools.
    The free-text ``machine`` label remains for unregistered equipment.
    """
    actor = require_actor(actor)
    code = require_code(code)
    program = require_choice(program, WASH_PROGRAMS, "wash program")
    require_int(capacity_grams, "capacity grams", 0, 10000000)
    with db.write():
        if db.query_one("SELECT id FROM wash_batches WHERE code = ?", (code,)):
            raise ConflictError(f"wash batch code already exists: {code}")
        plant_id = resolve_plant_id(db, plant_code) or None
        machine_id: int | None = None
        label = optional_text(machine, "machine", 100)
        if machine_code:
            registered = require_machine_for_batch(db, machine_code, program, capacity_grams or 1)
            machine_id = int(registered["id"])
            label = machine_code
            if plant_id is None:
                plant_id = int(registered["plant_id"])
            elif plant_id != int(registered["plant_id"]):
                raise ConflictError(
                    f"machine {machine_code} is at {registered['plant_code']}, not {plant_code}"
                )
            if capacity_grams == 0:
                capacity_grams = int(registered["capacity_grams"])
        if capacity_grams == 0:
            raise ConflictError("a batch needs a capacity, or a registered machine to take it from")
        cursor = db.execute(
            "INSERT INTO wash_batches (code, program, machine, capacity_grams,"
            " plant_id, machine_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (code, program, label, capacity_grams, plant_id, machine_id, utc_now()),
        )
        batch_id = int(cursor.lastrowid or 0)
        db.audit(actor, "wash.create", "wash_batch", batch_id, {"code": code})
    return get_batch(db, code)


def get_batch(db: Database, code: str) -> Row:
    row = db.query_one(
        "SELECT b.*, p.code AS plant_code, m.code AS machine_code,"
        " COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS load_grams,"
        " COALESCE(SUM(wl.quantity), 0) AS pieces"
        " FROM wash_batches b"
        " LEFT JOIN plants p ON p.id = b.plant_id"
        " LEFT JOIN machines m ON m.id = b.machine_id"
        " LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
        " LEFT JOIN items i ON i.id = wl.item_id"
        " WHERE b.code = ? GROUP BY b.id",
        (require_code(code),),
    )
    if row is None:
        raise NotFoundError(f"no such wash batch: {code}")
    return row


def list_batches(
    db: Database, status: str | None = None, program: str | None = None, limit: int = 500
) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT * FROM wash_batches"
        " WHERE (? IS NULL OR status = ?) AND (? IS NULL OR program = ?)"
        " ORDER BY id DESC LIMIT ?",
        (status, status, program, program, limit),
    )


def list_batch_lines(db: Database, code: str) -> list[Row]:
    batch = get_batch(db, code)
    return db.query(
        "SELECT i.code AS item_code, wl.quantity,"
        " wl.quantity * i.weight_grams AS weight_grams"
        " FROM wash_lines wl JOIN items i ON i.id = wl.item_id"
        " WHERE wl.batch_id = ? ORDER BY i.code",
        (batch["id"],),
    )


def add_batch_line(db: Database, actor: str, batch_code: str, item_code: str, quantity: int) -> Row:
    actor = require_actor(actor)
    require_int(quantity, "quantity", 1, 1000000)
    with db.write():
        batch = get_batch(db, batch_code)
        if batch["status"] != "queued":
            raise StateError(f"batch {batch_code} is {batch['status']}; lines join while queued")
        item = get_item(db, item_code)
        if item["wash_program"] != batch["program"]:
            raise ConflictError(
                f"item {item_code} washes on {item['wash_program']},"
                f" batch {batch_code} runs {batch['program']}"
            )
        existing = db.query_one(
            "SELECT quantity FROM wash_lines WHERE batch_id = ? AND item_id = ?",
            (batch["id"], item["id"]),
        )
        already = int(existing["quantity"]) if existing else 0
        new_load = int(batch["load_grams"]) + quantity * int(item["weight_grams"])
        if new_load > int(batch["capacity_grams"]):
            raise ConflictError(
                f"batch {batch_code} capacity exceeded: {new_load}g over {batch['capacity_grams']}g"
            )
        db.execute(
            "INSERT INTO wash_lines (batch_id, item_id, quantity) VALUES (?, ?, ?)"
            " ON CONFLICT(batch_id, item_id) DO UPDATE SET quantity = excluded.quantity",
            (batch["id"], item["id"], already + quantity),
        )
        db.audit(
            actor,
            "wash.line",
            "wash_batch",
            int(batch["id"]),
            {"item": item_code, "quantity": quantity},
        )
    return get_batch(db, batch_code)


def advance_batch(db: Database, actor: str, code: str) -> Row:
    """Move a batch one stage forward; finishing returns stock to the plant."""
    actor = require_actor(actor)
    with db.write():
        batch = get_batch(db, code)
        current = str(batch["status"])
        if current not in _NEXT:
            raise StateError(f"batch {code} is {current} and cannot advance")
        if current == "queued" and int(batch["pieces"]) == 0:
            raise StateError(f"batch {code} is empty")
        target = _NEXT[current]
        if target == "done":
            for line in list_batch_lines(db, code):
                move_stock(
                    db,
                    actor,
                    str(line["item_code"]),
                    "wash",
                    "plant",
                    int(line["quantity"]),
                    reason=f"wash {code}",
                    plant_code=batch["plant_code"],
                )
            db.execute(
                "UPDATE wash_batches SET status = 'done', finished_at = ? WHERE id = ?",
                (utc_now(), batch["id"]),
            )
            if batch["machine_id"]:
                record_machine_cycle(db, int(batch["machine_id"]))
        else:
            db.execute("UPDATE wash_batches SET status = ? WHERE id = ?", (target, batch["id"]))
        db.audit(
            actor, "wash.advance", "wash_batch", int(batch["id"]), {"from": current, "to": target}
        )
    return get_batch(db, code)


def fail_batch(db: Database, actor: str, code: str, reason: str = "failed inspection") -> Row:
    actor = require_actor(actor)
    with db.write():
        batch = get_batch(db, code)
        if batch["status"] in ("done", "failed"):
            raise StateError(f"batch {code} is already {batch['status']}")
        for line in list_batch_lines(db, code):
            move_stock(
                db,
                actor,
                str(line["item_code"]),
                "wash",
                "repair",
                int(line["quantity"]),
                reason=f"{code}: {reason}",
                plant_code=batch["plant_code"],
            )
        db.execute(
            "UPDATE wash_batches SET status = 'failed', finished_at = ? WHERE id = ?",
            (utc_now(), batch["id"]),
        )
        db.audit(actor, "wash.fail", "wash_batch", int(batch["id"]), {"reason": reason})
    return get_batch(db, code)
