"""Repair execution: starting, recording work, completing and cancelling orders."""

from __future__ import annotations

from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.inventory import apply_pool_delta, record_movement
from linenloop.repairs import _repair_line, get_repair_order
from linenloop.validation import (
    require_int,
)


@mutation
def start_repair(db: Database, actor: str, code: str) -> Row:
    order = get_repair_order(db, code)
    if order["status"] != "inspecting":
        raise StateError(f"repair order {code} is {order['status']}; inspect before starting work")
    if int(order["pieces"]) == 0:
        raise StateError(f"repair order {code} has no lines")
    db.execute("UPDATE repair_orders SET status = 'in_repair' WHERE id = ?", (order["id"],))
    db.audit(actor, "repair.start", "repair_order", int(order["id"]), {"code": code})
    return get_repair_order(db, code)


@mutation
def record_repair_work(
    db: Database,
    actor: str,
    code: str,
    item_code: str,
    labour_minutes: int = 0,
    parts_cents: int = 0,
    repaired: int = 0,
) -> Row:
    """Bench work on one line: time, parts, and pieces finished so far."""
    require_int(labour_minutes, "labour minutes", 0, 1000000)
    require_int(parts_cents, "parts cost", 0, 100000000)
    require_int(repaired, "repaired quantity", 0, 1000000)
    if labour_minutes == 0 and parts_cents == 0 and repaired == 0:
        raise ValidationError("record at least labour, parts, or finished pieces")
    order = get_repair_order(db, code)
    if order["status"] != "in_repair":
        raise StateError(f"repair order {code} is {order['status']}, not in repair")
    item, line = _repair_line(db, order, code, item_code)
    if int(line["repaired_quantity"]) + repaired > int(line["repairable_quantity"]):
        raise ConflictError(
            f"{item_code}: only {line['repairable_quantity']} piece(s) were judged repairable"
        )
    db.execute(
        "UPDATE repair_lines SET labour_minutes = labour_minutes + ?,"
        " parts_cents = parts_cents + ?, repaired_quantity = repaired_quantity + ?"
        " WHERE order_id = ? AND item_id = ?",
        (labour_minutes, parts_cents, repaired, order["id"], item["id"]),
    )
    db.audit(
        actor,
        "repair.work",
        "repair_order",
        int(order["id"]),
        {
            "item": item_code,
            "labour_minutes": labour_minutes,
            "parts_cents": parts_cents,
            "repaired": repaired,
        },
    )
    return get_repair_order(db, code)


@mutation
def complete_repair_order(db: Database, actor: str, code: str) -> Row:
    """Close the order, moving every outcome to its destination pool."""
    order = get_repair_order(db, code)
    if order["status"] != "in_repair":
        raise StateError(f"repair order {code} is {order['status']}, not in repair")
    lines = db.query(
        "SELECT rl.*, i.code AS item_code FROM repair_lines rl"
        " JOIN items i ON i.id = rl.item_id WHERE rl.order_id = ? ORDER BY i.code",
        (order["id"],),
    )
    for line in lines:
        if int(line["inspected_quantity"]) != int(line["quantity"]):
            raise StateError(
                f"{line['item_code']}: {line['inspected_quantity']} of"
                f" {line['quantity']} inspected; inspect the rest first"
            )
        if int(line["repaired_quantity"]) != int(line["repairable_quantity"]):
            raise StateError(
                f"{line['item_code']}: {line['repaired_quantity']} of"
                f" {line['repairable_quantity']} repairable pieces finished"
            )
    plant_id = int(order["plant_id"] or 0)
    moves = (
        ("repaired_quantity", "plant", "repaired"),
        ("returned_quantity", "wash", "returned as-is"),
        ("condemned_quantity", "retired", "condemned"),
    )
    for line in lines:
        for column, target, label in moves:
            quantity = int(line[column])
            if quantity == 0:
                continue
            apply_pool_delta(db, int(line["item_id"]), "repair", -quantity, plant_id=plant_id)
            apply_pool_delta(
                db,
                int(line["item_id"]),
                target,
                quantity,
                plant_id=plant_id if target != "retired" else 0,
            )
            record_movement(
                db,
                actor,
                int(line["item_id"]),
                "repair",
                target,
                quantity,
                f"repair {code}: {label}",
                from_plant_id=plant_id,
                to_plant_id=plant_id if target != "retired" else 0,
            )
    db.execute(
        "UPDATE repair_orders SET status = 'completed', completed_at = ? WHERE id = ?",
        (utc_now(), order["id"]),
    )
    db.audit(
        actor,
        "repair.complete",
        "repair_order",
        int(order["id"]),
        {"code": code, "total_cost_cents": order["total_cost_cents"]},
    )
    return get_repair_order(db, code)


@mutation
def cancel_repair_order(db: Database, actor: str, code: str) -> Row:
    order = get_repair_order(db, code)
    if order["status"] not in ("open", "inspecting"):
        raise StateError(
            f"repair order {code} is {order['status']}; work in progress must complete, not cancel"
        )
    db.execute("UPDATE repair_orders SET status = 'cancelled' WHERE id = ?", (order["id"],))
    db.audit(actor, "repair.cancel", "repair_order", int(order["id"]), {"code": code})
    return get_repair_order(db, code)
