"""Repair reporting: backlog by plant/item and cost summary."""

from __future__ import annotations

from linenloop.db import Database, Row
from linenloop.errors import ValidationError
from linenloop.money import labour_cents
from linenloop.plants import get_plant
from linenloop.validation import parse_date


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
        row["labour_cents"] = labour_cents(
            int(row["labour_minutes"]), int(row["labour_rate_cents_per_hour"])
        )
        row["total_cost_cents"] = int(row["labour_cents"]) + int(row["parts_cents"])
        del row["labour_rate_cents_per_hour"]
    return rows
