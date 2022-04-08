"""Deliveries and collections: the route work that moves stock.

A delivery belongs to a contract and carries two kinds of lines: clean
stock to deliver (plant -> transit -> customer) and soiled stock to collect
(customer -> wash). Quantities planned and quantities actually moved are
both recorded, because the variance is where losses and disputes live.
"""

from __future__ import annotations

from linenloop.contracts import get_contract
from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.inventory import move_stock
from linenloop.items import get_item
from linenloop.plants import require_active_plant
from linenloop.validation import (
    optional_text,
    parse_date,
    parse_weekdays,
    require_choice,
    require_code,
    require_int,
)

DELIVERY_STATUSES = ("planned", "picked", "dispatched", "delivered", "cancelled")
LINE_KINDS = ("deliver", "collect")


def plan_delivery(
    db: Database,
    actor: str,
    code: str,
    contract_code: str,
    scheduled_on: str,
    route_name: str = "",
    driver: str = "",
    allow_off_day: bool = False,
    plant_code: str | None = None,
) -> Row:
    actor = require_actor(actor)
    code = require_code(code)
    day = parse_date(scheduled_on, "scheduled date")
    with db.write():
        contract = get_contract(db, contract_code)
        if contract["status"] != "active":
            raise StateError(
                f"contract {contract_code} is {contract['status']};"
                " deliveries need an active contract"
            )
        weekdays = parse_weekdays(str(contract["delivery_weekdays"]))
        if day.weekday() not in weekdays and not allow_off_day:
            raise ValidationError(
                f"{day.isoformat()} is not a delivery day for contract"
                f" {contract_code} ({contract['delivery_weekdays']});"
                " pass allow_off_day for an exceptional run"
            )
        if db.query_one("SELECT id FROM deliveries WHERE code = ?", (code,)):
            raise ConflictError(f"delivery code already exists: {code}")
        # Deliveries inherit the contract's plant unless explicitly
        # reassigned (a neighbouring plant covering a breakdown, say).
        if plant_code:
            plant_id: int | None = int(require_active_plant(db, plant_code)["id"])
        else:
            plant_id = int(contract["plant_id"]) if contract["plant_id"] else None
        cursor = db.execute(
            "INSERT INTO deliveries (code, contract_id, scheduled_on, route_name,"
            " driver, plant_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                contract["id"],
                day.isoformat(),
                optional_text(route_name, "route", 100),
                optional_text(driver, "driver", 100),
                plant_id,
                utc_now(),
            ),
        )
        delivery_id = int(cursor.lastrowid or 0)
        db.audit(
            actor,
            "delivery.plan",
            "delivery",
            delivery_id,
            {"code": code, "contract": contract_code},
        )
    return get_delivery(db, code)


def get_delivery(db: Database, code: str) -> Row:
    row = db.query_one(
        "SELECT d.*, c.code AS contract_code, cu.code AS customer_code,"
        " p.code AS plant_code"
        " FROM deliveries d JOIN contracts c ON c.id = d.contract_id"
        " JOIN customers cu ON cu.id = c.customer_id"
        " LEFT JOIN plants p ON p.id = d.plant_id WHERE d.code = ?",
        (require_code(code),),
    )
    if row is None:
        raise NotFoundError(f"no such delivery: {code}")
    return row


def list_deliveries(
    db: Database, status: str | None = None, contract_code: str | None = None, limit: int = 500
) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT d.*, c.code AS contract_code, cu.code AS customer_code,"
        " p.code AS plant_code"
        " FROM deliveries d JOIN contracts c ON c.id = d.contract_id"
        " JOIN customers cu ON cu.id = c.customer_id"
        " LEFT JOIN plants p ON p.id = d.plant_id"
        " WHERE (? IS NULL OR d.status = ?) AND (? IS NULL OR c.code = ?)"
        " ORDER BY d.scheduled_on, d.code LIMIT ?",
        (status, status, contract_code, contract_code, limit),
    )


def add_delivery_line(
    db: Database, actor: str, delivery_code: str, item_code: str, kind: str, quantity: int
) -> Row:
    actor = require_actor(actor)
    kind = require_choice(kind, LINE_KINDS, "line kind")
    require_int(quantity, "quantity", 1, 1000000)
    with db.write():
        delivery = get_delivery(db, delivery_code)
        if delivery["status"] != "planned":
            raise StateError(
                f"delivery {delivery_code} is {delivery['status']};"
                " lines can only change while planned"
            )
        item = get_item(db, item_code)
        db.execute(
            "INSERT INTO delivery_lines (delivery_id, item_id, kind, quantity_planned)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT(delivery_id, item_id, kind)"
            " DO UPDATE SET quantity_planned = excluded.quantity_planned",
            (delivery["id"], item["id"], kind, quantity),
        )
        db.audit(
            actor,
            "delivery.line",
            "delivery",
            int(delivery["id"]),
            {"item": item_code, "kind": kind, "quantity": quantity},
        )
    return get_delivery(db, delivery_code)


def list_delivery_lines(db: Database, delivery_code: str) -> list[Row]:
    delivery = get_delivery(db, delivery_code)
    return db.query(
        "SELECT i.code AS item_code, dl.kind, dl.quantity_planned, dl.quantity_actual,"
        " dl.quantity_damaged"
        " FROM delivery_lines dl JOIN items i ON i.id = dl.item_id"
        " WHERE dl.delivery_id = ? ORDER BY dl.kind, i.code",
        (delivery["id"],),
    )


def _set_status(db: Database, actor: str, delivery: Row, status: str) -> None:
    db.execute("UPDATE deliveries SET status = ? WHERE id = ?", (status, delivery["id"]))
    db.audit(
        actor,
        "delivery.status",
        "delivery",
        int(delivery["id"]),
        {"from": delivery["status"], "to": status},
    )


def pick_delivery(db: Database, actor: str, code: str) -> Row:
    """Move planned clean stock plant -> transit, ready to load."""
    actor = require_actor(actor)
    with db.write():
        delivery = get_delivery(db, code)
        if delivery["status"] != "planned":
            raise StateError(f"delivery {code} is {delivery['status']}, not planned")
        lines = [line for line in list_delivery_lines(db, code) if line["kind"] == "deliver"]
        if not lines and not list_delivery_lines(db, code):
            raise StateError(f"delivery {code} has no lines")
        for line in lines:
            move_stock(
                db,
                actor,
                str(line["item_code"]),
                "plant",
                "transit",
                int(line["quantity_planned"]),
                reason=f"pick {code}",
                plant_code=delivery["plant_code"],
            )
        _set_status(db, actor, delivery, "picked")
    return get_delivery(db, code)


def dispatch_delivery(db: Database, actor: str, code: str) -> Row:
    actor = require_actor(actor)
    with db.write():
        delivery = get_delivery(db, code)
        if delivery["status"] != "picked":
            raise StateError(f"delivery {code} is {delivery['status']}, not picked")
        _set_status(db, actor, delivery, "dispatched")
    return get_delivery(db, code)


def complete_delivery(
    db: Database,
    actor: str,
    code: str,
    delivered: dict[str, int] | None = None,
    collected: dict[str, int] | None = None,
    damaged: dict[str, int] | None = None,
) -> Row:
    """Record actuals and settle stock: clean in, soiled out to wash.

    ``delivered``/``collected`` map item codes to actual quantities; items
    not named default to their planned quantity. ``damaged`` counts pieces
    within the collected quantity that are damaged: they go to repair
    instead of wash and are recorded for damage charges. Undelivered clean
    stock returns transit -> plant. Unknown item codes are refused, never
    ignored.
    """
    actor = require_actor(actor)
    delivered = delivered or {}
    collected = collected or {}
    damaged = damaged or {}
    with db.write():
        delivery = get_delivery(db, code)
        if delivery["status"] != "dispatched":
            raise StateError(f"delivery {code} is {delivery['status']}, not dispatched")
        lines = list_delivery_lines(db, code)
        known = {(str(line["item_code"]), str(line["kind"])) for line in lines}
        for item_code in delivered:
            if (item_code, "deliver") not in known:
                raise ValidationError(f"no deliver line for item {item_code} on {code}")
        for item_code in collected:
            if (item_code, "collect") not in known:
                raise ValidationError(f"no collect line for item {item_code} on {code}")
        for item_code in damaged:
            if (item_code, "collect") not in known:
                raise ValidationError(f"no collect line for item {item_code} on {code}")
        customer_code = str(delivery["customer_code"])
        for line in lines:
            item_code = str(line["item_code"])
            planned = int(line["quantity_planned"])
            damaged_qty = 0
            if line["kind"] == "deliver":
                actual = require_int(
                    delivered.get(item_code, planned), "delivered quantity", 0, planned
                )
                if actual:
                    move_stock(
                        db,
                        actor,
                        item_code,
                        "transit",
                        "customer",
                        actual,
                        customer_code=customer_code,
                        reason=f"deliver {code}",
                        plant_code=delivery["plant_code"],
                    )
                if planned - actual:
                    move_stock(
                        db,
                        actor,
                        item_code,
                        "transit",
                        "plant",
                        planned - actual,
                        reason=f"undelivered {code}",
                        plant_code=delivery["plant_code"],
                    )
            else:
                actual = require_int(
                    collected.get(item_code, planned), "collected quantity", 0, 1000000
                )
                damaged_qty = require_int(damaged.get(item_code, 0), "damaged quantity", 0, actual)
                if actual - damaged_qty:
                    move_stock(
                        db,
                        actor,
                        item_code,
                        "customer",
                        "wash",
                        actual - damaged_qty,
                        customer_code=customer_code,
                        reason=f"collect {code}",
                        plant_code=delivery["plant_code"],
                    )
                if damaged_qty:
                    move_stock(
                        db,
                        actor,
                        item_code,
                        "customer",
                        "repair",
                        damaged_qty,
                        customer_code=customer_code,
                        reason=f"damaged on {code}",
                        plant_code=delivery["plant_code"],
                    )
            item = get_item(db, item_code)
            db.execute(
                "UPDATE delivery_lines SET quantity_actual = ?, quantity_damaged = ?"
                " WHERE delivery_id = ? AND item_id = ? AND kind = ?",
                (actual, damaged_qty, delivery["id"], item["id"], line["kind"]),
            )
        _set_status(db, actor, delivery, "delivered")
    return get_delivery(db, code)


def cancel_delivery(db: Database, actor: str, code: str) -> Row:
    actor = require_actor(actor)
    with db.write():
        delivery = get_delivery(db, code)
        if delivery["status"] not in ("planned", "picked"):
            raise StateError(
                f"delivery {code} is {delivery['status']}; only planned or"
                " picked deliveries can be cancelled"
            )
        if delivery["status"] == "picked":
            for line in list_delivery_lines(db, code):
                if line["kind"] == "deliver":
                    move_stock(
                        db,
                        actor,
                        str(line["item_code"]),
                        "transit",
                        "plant",
                        int(line["quantity_planned"]),
                        reason=f"cancel {code}",
                        plant_code=delivery["plant_code"],
                    )
        _set_status(db, actor, delivery, "cancelled")
    return get_delivery(db, code)
