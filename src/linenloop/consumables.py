"""Consumables: chemicals and packaging stock, by plant.

Quantities are integer base units (millilitres, grams, pieces) so dosing
arithmetic never floats. Every change writes a movement; receipts also
open a cost layer, and issues consume layers oldest-first, which is what
makes FIFO valuation and issue costing the same mechanism rather than
two reports that can disagree. Balances never go negative: running out
of detergent is a fact to surface, not a number to fudge.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.plants import resolve_plant_id
from linenloop.records import ensure_new_code, fetch_by_code

CONSUMABLE_CATEGORIES = ("chemical", "packaging", "fuel", "spare_part", "other")
CONSUMABLE_UNITS = ("ml", "g", "piece", "litre", "kg")
CONSUMABLE_STATUSES = ("active", "retired")


@mutation
def add_consumable(
    db: Database,
    actor: str,
    code: str,
    name: str,
    category: str,
    unit: str = "ml",
    reorder_level: int = 0,
    safety_stock: int = 0,
    storage_location: str = "",
    hazard_class: str = "",
) -> Row:
    code = v.require_code(code, "consumable code")
    ensure_new_code(db, "consumables", code, "consumable")
    cursor = db.execute(
        "INSERT INTO consumables (code, name, category, unit, reorder_level, safety_stock,"
        " storage_location, hazard_class, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.require_choice(category, CONSUMABLE_CATEGORIES, "category"),
            v.require_choice(unit, CONSUMABLE_UNITS, "unit"),
            v.require_int(reorder_level, "reorder level", 0, 1000000000),
            v.require_int(safety_stock, "safety stock", 0, 1000000000),
            v.optional_text(storage_location, "storage location", 100),
            v.optional_text(hazard_class, "hazard class", 50),
            utc_now(),
        ),
    )
    consumable_id = int(cursor.lastrowid or 0)
    db.audit(actor, "consumable.add", "consumable", consumable_id, {"code": code})
    return get_consumable(db, code)


def get_consumable(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, "SELECT * FROM consumables WHERE code = ?", code, "consumable", "consumable code"
    )


def list_consumables(
    db: Database, category: str | None = None, plant_code: str | None = None
) -> list[Row]:
    if category is not None:
        category = v.require_choice(category, CONSUMABLE_CATEGORIES, "category")
    plant_id = resolve_plant_id(db, plant_code, required_active=False) if plant_code else None
    return db.query(
        "SELECT c.*, COALESCE(SUM(b.quantity), 0) AS on_hand"
        " FROM consumables c LEFT JOIN consumable_balances b"
        "   ON b.consumable_id = c.id AND (? IS NULL OR b.plant_id = ?)"
        " WHERE (? IS NULL OR c.category = ?) GROUP BY c.id ORDER BY c.code",
        (plant_id, plant_id, category, category),
    )


def balance(db: Database, code: str, plant_code: str | None = None) -> int:
    consumable = get_consumable(db, code)
    plant_id = resolve_plant_id(db, plant_code, required_active=False)
    row = db.query_one(
        "SELECT quantity FROM consumable_balances WHERE consumable_id = ? AND plant_id = ?",
        (consumable["id"], plant_id),
    )
    return int(row["quantity"]) if row else 0


def _apply_delta(
    db: Database,
    actor: str,
    consumable: Row,
    plant_id: int,
    delta: int,
    reason: str,
    reference: str,
    unit_cost_millicents: int = 0,
) -> int:
    row = db.query_one(
        "SELECT quantity FROM consumable_balances WHERE consumable_id = ? AND plant_id = ?",
        (consumable["id"], plant_id),
    )
    current = int(row["quantity"]) if row else 0
    updated = current + delta
    if updated < 0:
        raise ConflictError(
            f"{consumable['code']} has {current} {consumable['unit']} on hand;"
            f" issuing {-delta} would take it negative"
        )
    db.execute(
        "INSERT INTO consumable_balances (consumable_id, plant_id, quantity) VALUES (?, ?, ?)"
        " ON CONFLICT (consumable_id, plant_id) DO UPDATE SET quantity = excluded.quantity",
        (consumable["id"], plant_id, updated),
    )
    db.execute(
        "INSERT INTO consumable_movements (consumable_id, plant_id, delta, unit_cost_millicents,"
        " reason, reference, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            consumable["id"],
            plant_id,
            delta,
            unit_cost_millicents,
            reason,
            reference,
            actor,
            utc_now(),
        ),
    )
    return updated


@mutation
def receive_consumable(
    db: Database,
    actor: str,
    code: str,
    quantity: int,
    total_cost_cents: int = 0,
    plant_code: str | None = None,
    reference: str = "",
    received_on: str | None = None,
) -> Row:
    consumable = get_consumable(db, code)
    if consumable["status"] != "active":
        raise StateError(f"consumable {code} is retired")
    v.require_int(quantity, "quantity", 1, 1000000000)
    v.require_int(total_cost_cents, "total cost", 0, 100000000)
    plant_id = resolve_plant_id(db, plant_code)
    on_hand = _apply_delta(
        db,
        actor,
        consumable,
        plant_id,
        quantity,
        "receipt",
        reference,
        total_cost_cents * 1000 // quantity,
    )
    db.execute(
        "INSERT INTO stock_layers (consumable_id, plant_id, quantity_remaining,"
        " quantity_received, total_cost_cents, received_on, source_ref, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            consumable["id"],
            plant_id,
            quantity,
            quantity,
            total_cost_cents,
            v.parse_date(received_on, "received date").isoformat()
            if received_on
            else date.today().isoformat(),
            reference,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "consumable.receive",
        "consumable",
        int(consumable["id"]),
        {"code": code, "quantity": quantity},
    )
    return {**get_consumable(db, code), "on_hand": on_hand}


def consume_layers(db: Database, consumable_id: int, plant_id: int, quantity: int) -> int:
    """Consume FIFO layers; return the cost of the quantity in cents.

    A layer remembers what the whole receipt cost, so consuming part of
    a drum prices pro-rata exactly instead of rounding a per-millilitre
    price to whole cents. Shortfalls (stock that predates layers) cost
    at the newest layer's rate, never silently at zero.
    """
    remaining = quantity
    total_cents = 0
    layers = db.query(
        "SELECT * FROM stock_layers WHERE consumable_id = ? AND plant_id = ?"
        " AND quantity_remaining > 0 ORDER BY received_on, id",
        (consumable_id, plant_id),
    )
    for layer in layers:
        if remaining <= 0:
            break
        take = min(remaining, int(layer["quantity_remaining"]))
        db.execute(
            "UPDATE stock_layers SET quantity_remaining = quantity_remaining - ? WHERE id = ?",
            (take, layer["id"]),
        )
        total_cents += round(
            take * int(layer["total_cost_cents"]) / int(layer["quantity_received"])
        )
        remaining -= take
    if remaining > 0 and layers:
        newest = layers[-1]
        total_cents += round(
            remaining * int(newest["total_cost_cents"]) / int(newest["quantity_received"])
        )
    return total_cents


@mutation
def issue_consumable(
    db: Database,
    actor: str,
    code: str,
    quantity: int,
    plant_code: str | None = None,
    reason: str = "issue",
    reference: str = "",
) -> Row:
    consumable = get_consumable(db, code)
    v.require_int(quantity, "quantity", 1, 1000000000)
    plant_id = resolve_plant_id(db, plant_code)
    on_hand = _apply_delta(db, actor, consumable, plant_id, -quantity, reason, reference)
    cost_cents = consume_layers(db, int(consumable["id"]), plant_id, quantity)
    db.audit(
        actor,
        "consumable.issue",
        "consumable",
        int(consumable["id"]),
        {"code": code, "quantity": quantity, "cost_cents": cost_cents},
    )
    return {**get_consumable(db, code), "on_hand": on_hand, "issue_cost_cents": cost_cents}


@mutation
def adjust_consumable(
    db: Database,
    actor: str,
    code: str,
    delta: int,
    plant_code: str | None = None,
    reason: str = "stocktake",
) -> Row:
    consumable = get_consumable(db, code)
    if delta == 0:
        raise ConflictError("adjustment delta must not be zero")
    plant_id = resolve_plant_id(db, plant_code)
    on_hand = _apply_delta(db, actor, consumable, plant_id, delta, reason, "")
    if delta > 0:
        db.execute(
            "INSERT INTO stock_layers (consumable_id, plant_id, quantity_remaining,"
            " quantity_received, total_cost_cents, received_on, source_ref, created_at)"
            " VALUES (?, ?, ?, ?, 0, ?, 'adjustment', ?)",
            (consumable["id"], plant_id, delta, delta, date.today().isoformat(), utc_now()),
        )
    else:
        consume_layers(db, int(consumable["id"]), plant_id, -delta)
    db.audit(actor, "consumable.adjust", "consumable", int(consumable["id"]), {"delta": delta})
    return {**get_consumable(db, code), "on_hand": on_hand}


def list_movements(db: Database, code: str | None = None, limit: int = 200) -> list[Row]:
    return db.query(
        "SELECT m.*, c.code AS consumable_code, p.code AS plant_code"
        " FROM consumable_movements m JOIN consumables c ON c.id = m.consumable_id"
        " LEFT JOIN plants p ON p.id = m.plant_id"
        " WHERE (? IS NULL OR c.code = ?) ORDER BY m.id DESC LIMIT ?",
        (code, code, v.require_int(limit, "limit", 1, 10000)),
    )


def reorder_report(db: Database, plant_code: str | None = None) -> list[Row]:
    """Consumables at or below reorder level, with days of cover.

    Cover uses the last 28 days of issues; a consumable with no recent
    usage reports ``None`` cover rather than infinity dressed as a number.
    """
    plant_id = resolve_plant_id(db, plant_code, required_active=False) if plant_code else None
    since = (date.today() - timedelta(days=28)).isoformat()
    rows = db.query(
        "SELECT c.code AS consumable_code, c.name, c.unit, c.reorder_level,"
        " c.safety_stock, COALESCE(SUM(b.quantity), 0) AS on_hand,"
        " COALESCE((SELECT -SUM(m.delta) FROM consumable_movements m"
        "   WHERE m.consumable_id = c.id AND m.delta < 0"
        "   AND substr(m.created_at, 1, 10) >= ?"
        "   AND (? IS NULL OR m.plant_id = ?)), 0) AS issued_28d"
        " FROM consumables c LEFT JOIN consumable_balances b"
        "   ON b.consumable_id = c.id AND (? IS NULL OR b.plant_id = ?)"
        " WHERE c.status = 'active' GROUP BY c.id"
        " HAVING on_hand <= c.reorder_level ORDER BY c.code",
        (since, plant_id, plant_id, plant_id, plant_id),
    )
    result: list[Row] = []
    for row in rows:
        issued = int(row["issued_28d"])
        cover = round(int(row["on_hand"]) * 28 / issued, 1) if issued > 0 else None
        result.append(
            {
                **row,
                "shortfall": max(0, int(row["reorder_level"]) - int(row["on_hand"])),
                "days_cover": cover,
                "below_safety_stock": int(row["on_hand"]) < int(row["safety_stock"]),
            }
        )
    return result
