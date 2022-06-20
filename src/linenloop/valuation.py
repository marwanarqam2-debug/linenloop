"""Stock valuation: FIFO and weighted-average, side by side.

FIFO values what is on the shelf at the cost of the layers still
sitting there. Weighted average values it at the mean cost of
everything ever received. Reporting both, with the difference named, is
the honest presentation: the methods disagree exactly when prices are
moving, and that disagreement is information for purchasing.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.plants import resolve_plant_id


def consumable_valuation(
    db: Database, plant_code: str | None = None, method: str = "fifo"
) -> list[Row]:
    method = v.require_choice(method, ("fifo", "weighted_average", "both"), "method")
    plant_id = resolve_plant_id(db, plant_code, required_active=False) if plant_code else None
    rows = db.query(
        "SELECT c.code AS consumable_code, c.name, c.unit,"
        " COALESCE(SUM(b.quantity), 0) AS on_hand,"
        " COALESCE((SELECT SUM(l.quantity_remaining * l.total_cost_cents"
        "     / l.quantity_received) FROM stock_layers l"
        "   WHERE l.consumable_id = c.id AND l.quantity_remaining > 0"
        "   AND (? IS NULL OR l.plant_id = ?)), 0) AS fifo_cents,"
        " COALESCE((SELECT SUM(m.delta) FROM consumable_movements m"
        "   WHERE m.consumable_id = c.id AND m.delta > 0"
        "   AND (? IS NULL OR m.plant_id = ?)), 0) AS received_quantity,"
        " COALESCE((SELECT SUM(m.delta * m.unit_cost_millicents) / 1000"
        "   FROM consumable_movements m"
        "   WHERE m.consumable_id = c.id AND m.delta > 0"
        "   AND (? IS NULL OR m.plant_id = ?)), 0) AS received_cost_cents"
        " FROM consumables c LEFT JOIN consumable_balances b"
        "   ON b.consumable_id = c.id AND (? IS NULL OR b.plant_id = ?)"
        " GROUP BY c.id ORDER BY c.code",
        (plant_id, plant_id) * 4,
    )
    result: list[Row] = []
    for row in rows:
        on_hand = int(row["on_hand"])
        fifo = round(float(row["fifo_cents"]))
        received_qty = int(row["received_quantity"])
        received_cost = float(row["received_cost_cents"])
        average = round(on_hand * received_cost / received_qty) if received_qty else 0
        entry: Row = {
            "consumable_code": row["consumable_code"],
            "name": row["name"],
            "unit": row["unit"],
            "on_hand": on_hand,
        }
        if method in ("fifo", "both"):
            entry["fifo_value_cents"] = fifo
        if method in ("weighted_average", "both"):
            entry["weighted_average_value_cents"] = average
        if method == "both":
            entry["difference_cents"] = fifo - average
        result.append(entry)
    return result


def valuation_totals(db: Database, plant_code: str | None = None) -> Row:
    rows = consumable_valuation(db, plant_code, "both")
    return {
        "plant_code": plant_code or "-",
        "consumables": len(rows),
        "fifo_value_cents": sum(int(row["fifo_value_cents"]) for row in rows),
        "weighted_average_value_cents": sum(
            int(row["weighted_average_value_cents"]) for row in rows
        ),
        "difference_cents": sum(int(row["difference_cents"]) for row in rows),
    }


def linen_valuation(db: Database, plant_code: str | None = None) -> list[Row]:
    """Linen stock at replacement cost, by item and pool."""
    plant_id = resolve_plant_id(db, plant_code, required_active=False) if plant_code else None
    return db.query(
        "SELECT i.code AS item_code, b.location, SUM(b.quantity) AS pieces,"
        " SUM(b.quantity) * i.replacement_cents AS replacement_value_cents,"
        " SUM(b.quantity) * i.rental_cents AS rental_value_cents"
        " FROM stock_balances b JOIN items i ON i.id = b.item_id"
        " WHERE b.quantity != 0 AND (? IS NULL OR b.plant_id = ?)"
        " GROUP BY i.id, b.location ORDER BY i.code, b.location",
        (plant_id, plant_id),
    )


def layer_detail(db: Database, consumable_code: str) -> list[Row]:
    """Open FIFO layers for one consumable, oldest first."""
    return db.query(
        "SELECT l.*, c.code AS consumable_code, p.code AS plant_code,"
        " CAST(l.quantity_remaining * l.total_cost_cents AS REAL)"
        "   / l.quantity_received AS remaining_value_cents"
        " FROM stock_layers l JOIN consumables c ON c.id = l.consumable_id"
        " LEFT JOIN plants p ON p.id = l.plant_id"
        " WHERE c.code = ? AND l.quantity_remaining > 0"
        " ORDER BY l.received_on, l.id",
        (v.require_code(consumable_code, "consumable code"),),
    )
