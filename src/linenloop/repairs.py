"""Repair orders: the bench workflow for the repair pool.

Damaged pieces collect in the ``repair`` pool. A repair order reserves
pieces from one plant's pool, inspection sorts them into repairable,
condemned and return-as-is, bench work records labour minutes and parts
cost per line, and completion moves each outcome to its pool: repaired to
the shelf, return-as-is back to wash, condemned to retired. Costing is
explicit -- labour at the order's hourly rate plus parts -- so a line
whose unit repair cost approaches replacement value is visible before
anyone spends the money, not after.
"""

from __future__ import annotations

from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.inventory import apply_pool_delta, pool_balance, record_movement
from linenloop.items import get_item
from linenloop.plants import get_plant, require_active_plant
from linenloop.validation import (
    optional_text,
    parse_date,
    require_choice,
    require_code,
    require_int,
)

REPAIR_STATUSES = ("open", "inspecting", "in_repair", "completed", "cancelled")
_OPEN = ("open", "inspecting", "in_repair")
# Repairing at or above this share of replacement value is flagged: the
# piece comes back old, a replacement comes back new with a full life.
ECONOMIC_LIMIT_BPS = 7000


def create_repair_order(
    db: Database,
    actor: str,
    code: str,
    plant_code: str | None = None,
    opened_on: str | None = None,
    labour_rate_cents_per_hour: int = 0,
    notes: str = "",
) -> Row:
    actor = require_actor(actor)
    code = require_code(code, "repair order code")
    require_int(labour_rate_cents_per_hour, "labour rate", 0, 1000000)
    day = parse_date(opened_on, "opened date") if opened_on else None
    with db.write():
        plant_id = int(require_active_plant(db, plant_code)["id"]) if plant_code else None
        if db.query_one("SELECT id FROM repair_orders WHERE code = ?", (code,)):
            raise ConflictError(f"repair order code already exists: {code}")
        cursor = db.execute(
            "INSERT INTO repair_orders (code, plant_id, opened_on,"
            " labour_rate_cents_per_hour, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                code,
                plant_id,
                day.isoformat() if day else None,
                labour_rate_cents_per_hour,
                optional_text(notes, "notes"),
                utc_now(),
            ),
        )
        order_id = int(cursor.lastrowid or 0)
        db.audit(
            actor,
            "repair.create",
            "repair_order",
            order_id,
            {"code": code, "plant": plant_code},
        )
    return get_repair_order(db, code)


def get_repair_order(db: Database, code: str) -> Row:
    row = db.query_one(
        "SELECT o.*, p.code AS plant_code,"
        " COALESCE(SUM(rl.quantity), 0) AS pieces,"
        " COALESCE(SUM(rl.inspected_quantity), 0) AS inspected_pieces,"
        " COALESCE(SUM(rl.repaired_quantity), 0) AS repaired_pieces,"
        " COALESCE(SUM(rl.condemned_quantity), 0) AS condemned_pieces,"
        " COALESCE(SUM(rl.returned_quantity), 0) AS returned_pieces,"
        " COALESCE(SUM(rl.labour_minutes), 0) AS labour_minutes,"
        " COALESCE(SUM(rl.parts_cents), 0) AS parts_cents"
        " FROM repair_orders o LEFT JOIN plants p ON p.id = o.plant_id"
        " LEFT JOIN repair_lines rl ON rl.order_id = o.id"
        " WHERE o.code = ? GROUP BY o.id",
        (require_code(code, "repair order code"),),
    )
    if row is None:
        raise NotFoundError(f"no such repair order: {code}")
    row["labour_cents"] = _labour_cents(
        int(row["labour_minutes"]), int(row["labour_rate_cents_per_hour"])
    )
    row["total_cost_cents"] = int(row["labour_cents"]) + int(row["parts_cents"])
    return row


def _labour_cents(minutes: int, rate_cents_per_hour: int) -> int:
    # Round half up to whole cents; fractional cents never enter the books.
    return (minutes * rate_cents_per_hour + 30) // 60


def list_repair_orders(
    db: Database,
    status: str | None = None,
    plant_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = require_choice(status, REPAIR_STATUSES, "status")
    return db.query(
        "SELECT o.*, p.code AS plant_code, COALESCE(SUM(rl.quantity), 0) AS pieces"
        " FROM repair_orders o LEFT JOIN plants p ON p.id = o.plant_id"
        " LEFT JOIN repair_lines rl ON rl.order_id = o.id"
        " WHERE (? IS NULL OR o.status = ?) AND (? IS NULL OR p.code = ?)"
        " GROUP BY o.id ORDER BY o.id DESC LIMIT ?",
        (status, status, plant_code, plant_code, limit),
    )


def list_repair_lines(db: Database, code: str) -> list[Row]:
    order = get_repair_order(db, code)
    rows = db.query(
        "SELECT i.code AS item_code, i.replacement_cents, rl.*"
        " FROM repair_lines rl JOIN items i ON i.id = rl.item_id"
        " WHERE rl.order_id = ? ORDER BY i.code",
        (order["id"],),
    )
    rate = int(order["labour_rate_cents_per_hour"])
    for row in rows:
        labour = _labour_cents(int(row["labour_minutes"]), rate)
        row["labour_cents"] = labour
        row["line_cost_cents"] = labour + int(row["parts_cents"])
        repaired = int(row["repaired_quantity"])
        row["unit_repair_cents"] = (
            (int(row["line_cost_cents"]) + repaired // 2) // repaired if repaired else None
        )
        replacement = int(row["replacement_cents"])
        unit = row["unit_repair_cents"]
        row["uneconomic"] = bool(
            unit is not None
            and replacement > 0
            and int(unit) * 10000 >= replacement * ECONOMIC_LIMIT_BPS
        )
    return rows


def _reserved(db: Database, item_id: int, plant_id: int | None) -> int:
    row = db.query_one(
        "SELECT COALESCE(SUM(rl.quantity), 0) AS n FROM repair_lines rl"
        " JOIN repair_orders o ON o.id = rl.order_id"
        " WHERE rl.item_id = ? AND o.status IN ('open', 'inspecting', 'in_repair')"
        "   AND COALESCE(o.plant_id, 0) = ?",
        (item_id, plant_id or 0),
    )
    return int(row["n"]) if row else 0


def add_repair_line(db: Database, actor: str, code: str, item_code: str, quantity: int) -> Row:
    actor = require_actor(actor)
    require_int(quantity, "quantity", 1, 1000000)
    with db.write():
        order = get_repair_order(db, code)
        if order["status"] not in ("open", "inspecting"):
            raise StateError(f"repair order {code} is {order['status']}; lines join while open")
        item = get_item(db, item_code)
        plant_code = str(order["plant_code"]) if order["plant_code"] else None
        available = pool_balance(db, item_code, "repair", plant_code=plant_code)
        reserved = _reserved(db, int(item["id"]), int(order["plant_id"] or 0) or None)
        if reserved + quantity > available:
            raise ConflictError(
                f"repair pool holds {available} {item_code} at"
                f" {plant_code or 'the unassigned pool'}, {reserved} already reserved;"
                f" cannot reserve {quantity} more"
            )
        existing = db.query_one(
            "SELECT quantity FROM repair_lines WHERE order_id = ? AND item_id = ?",
            (order["id"], item["id"]),
        )
        already = int(existing["quantity"]) if existing else 0
        db.execute(
            "INSERT INTO repair_lines (order_id, item_id, quantity) VALUES (?, ?, ?)"
            " ON CONFLICT(order_id, item_id) DO UPDATE SET quantity = excluded.quantity",
            (order["id"], item["id"], already + quantity),
        )
        db.audit(
            actor,
            "repair.line",
            "repair_order",
            int(order["id"]),
            {"item": item_code, "quantity": quantity},
        )
    return get_repair_order(db, code)


def inspect_repair_line(
    db: Database,
    actor: str,
    code: str,
    item_code: str,
    repairable: int = 0,
    condemned: int = 0,
    return_as_is: int = 0,
) -> Row:
    """Record inspection outcomes; they accumulate across inspections."""
    actor = require_actor(actor)
    for label, value in (
        ("repairable", repairable),
        ("condemned", condemned),
        ("return as is", return_as_is),
    ):
        require_int(value, label, 0, 1000000)
    inspected_now = repairable + condemned + return_as_is
    if inspected_now == 0:
        raise ValidationError("inspection must sort at least one piece")
    with db.write():
        order = get_repair_order(db, code)
        if order["status"] not in _OPEN:
            raise StateError(f"repair order {code} is {order['status']}; cannot inspect")
        item = get_item(db, item_code)
        line = db.query_one(
            "SELECT * FROM repair_lines WHERE order_id = ? AND item_id = ?",
            (order["id"], item["id"]),
        )
        if line is None:
            raise ValidationError(f"no line for item {item_code} on repair order {code}")
        if int(line["inspected_quantity"]) + inspected_now > int(line["quantity"]):
            raise ConflictError(
                f"{item_code}: inspecting {inspected_now} more exceeds"
                f" {int(line['quantity']) - int(line['inspected_quantity'])} uninspected"
            )
        db.execute(
            "UPDATE repair_lines SET inspected_quantity = inspected_quantity + ?,"
            " repairable_quantity = repairable_quantity + ?,"
            " condemned_quantity = condemned_quantity + ?,"
            " returned_quantity = returned_quantity + ?"
            " WHERE order_id = ? AND item_id = ?",
            (inspected_now, repairable, condemned, return_as_is, order["id"], item["id"]),
        )
        if order["status"] == "open":
            db.execute(
                "UPDATE repair_orders SET status = 'inspecting' WHERE id = ?", (order["id"],)
            )
        db.audit(
            actor,
            "repair.inspect",
            "repair_order",
            int(order["id"]),
            {
                "item": item_code,
                "repairable": repairable,
                "condemned": condemned,
                "return_as_is": return_as_is,
            },
        )
    return get_repair_order(db, code)


def start_repair(db: Database, actor: str, code: str) -> Row:
    actor = require_actor(actor)
    with db.write():
        order = get_repair_order(db, code)
        if order["status"] != "inspecting":
            raise StateError(
                f"repair order {code} is {order['status']}; inspect before starting work"
            )
        if int(order["pieces"]) == 0:
            raise StateError(f"repair order {code} has no lines")
        db.execute("UPDATE repair_orders SET status = 'in_repair' WHERE id = ?", (order["id"],))
        db.audit(actor, "repair.start", "repair_order", int(order["id"]), {"code": code})
    return get_repair_order(db, code)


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
    actor = require_actor(actor)
    require_int(labour_minutes, "labour minutes", 0, 1000000)
    require_int(parts_cents, "parts cost", 0, 100000000)
    require_int(repaired, "repaired quantity", 0, 1000000)
    if labour_minutes == 0 and parts_cents == 0 and repaired == 0:
        raise ValidationError("record at least labour, parts, or finished pieces")
    with db.write():
        order = get_repair_order(db, code)
        if order["status"] != "in_repair":
            raise StateError(f"repair order {code} is {order['status']}, not in repair")
        item = get_item(db, item_code)
        line = db.query_one(
            "SELECT * FROM repair_lines WHERE order_id = ? AND item_id = ?",
            (order["id"], item["id"]),
        )
        if line is None:
            raise ValidationError(f"no line for item {item_code} on repair order {code}")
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


def complete_repair_order(db: Database, actor: str, code: str) -> Row:
    """Close the order, moving every outcome to its destination pool."""
    actor = require_actor(actor)
    with db.write():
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


def cancel_repair_order(db: Database, actor: str, code: str) -> Row:
    actor = require_actor(actor)
    with db.write():
        order = get_repair_order(db, code)
        if order["status"] not in ("open", "inspecting"):
            raise StateError(
                f"repair order {code} is {order['status']}; work in progress"
                " must complete, not cancel"
            )
        db.execute("UPDATE repair_orders SET status = 'cancelled' WHERE id = ?", (order["id"],))
        db.audit(actor, "repair.cancel", "repair_order", int(order["id"]), {"code": code})
    return get_repair_order(db, code)


def repair_backlog(db: Database, plant_code: str | None = None) -> list[Row]:
    """Repair-pool pieces per plant/item, reserved versus still unassigned."""
    if plant_code is not None:
        get_plant(db, plant_code)
    return db.query(
        "SELECT COALESCE(p.code, '-') AS plant_code, i.code AS item_code,"
        " b.quantity AS pool_pieces,"
        " COALESCE((SELECT SUM(rl.quantity) FROM repair_lines rl"
        "   JOIN repair_orders o ON o.id = rl.order_id"
        "   WHERE rl.item_id = b.item_id"
        "     AND COALESCE(o.plant_id, 0) = b.plant_id"
        "     AND o.status IN ('open', 'inspecting', 'in_repair')), 0) AS reserved_pieces"
        " FROM stock_balances b JOIN items i ON i.id = b.item_id"
        " LEFT JOIN plants p ON p.id = b.plant_id"
        " WHERE b.location = 'repair' AND b.quantity != 0"
        "   AND (? IS NULL OR p.code = ?)"
        " ORDER BY plant_code, i.code",
        (plant_code, plant_code),
    )


def repair_cost_summary(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Completed repair cost by plant and item over a period."""
    start = parse_date(period_start, "period start")
    end = parse_date(period_end, "period end")
    if end < start:
        raise ValidationError("period end must not be before period start")
    rows = db.query(
        "SELECT COALESCE(p.code, '-') AS plant_code, i.code AS item_code,"
        " SUM(rl.repaired_quantity) AS repaired_pieces,"
        " SUM(rl.condemned_quantity) AS condemned_pieces,"
        " SUM(rl.labour_minutes) AS labour_minutes,"
        " SUM(rl.parts_cents) AS parts_cents,"
        " o.labour_rate_cents_per_hour"
        " FROM repair_orders o JOIN repair_lines rl ON rl.order_id = o.id"
        " JOIN items i ON i.id = rl.item_id LEFT JOIN plants p ON p.id = o.plant_id"
        " WHERE o.status = 'completed' AND o.opened_on IS NOT NULL"
        "   AND o.opened_on BETWEEN ? AND ?"
        " GROUP BY o.plant_id, rl.item_id, o.labour_rate_cents_per_hour"
        " ORDER BY plant_code, i.code",
        (start.isoformat(), end.isoformat()),
    )
    for row in rows:
        row["labour_cents"] = _labour_cents(
            int(row["labour_minutes"]), int(row["labour_rate_cents_per_hour"])
        )
        row["total_cost_cents"] = int(row["labour_cents"]) + int(row["parts_cents"])
        del row["labour_rate_cents_per_hour"]
    return rows
