"""Shared sourcing reads: usage, stock, offers and on-order, in batches.

The plan generator, VMI compliance and spare optimisation all need
the same four facts per consumable. Each is one query for the whole
set -- never a query per consumable -- so a plan over every chemical
in the store costs the same round trips as a plan over one.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row


def usage_by_consumable(
    db: Database, as_of: date, window_days: int
) -> dict[int, tuple[float, float, int]]:
    """(daily mean, daily stddev, total issued) per consumable id.

    Daily issues are zero-filled across the window ending on ``as_of``
    (inclusive), matching ``inventory_planning.usage_stats`` but for
    every consumable at once and anchored to a stated date instead of
    today, so a plan can be reproduced after the fact.
    """
    v.require_int(window_days, "window days", 1, 3650)
    start = as_of - timedelta(days=window_days - 1)
    rows = db.query(
        "SELECT m.consumable_id, substr(m.created_at, 1, 10) AS day,"
        " -SUM(m.delta) AS issued FROM consumable_movements m"
        " WHERE m.delta < 0 AND substr(m.created_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY m.consumable_id, day",
        (start.isoformat(), as_of.isoformat()),
    )
    daily: dict[int, dict[str, int]] = {}
    for row in rows:
        daily.setdefault(int(row["consumable_id"]), {})[str(row["day"])] = int(row["issued"])
    result: dict[int, tuple[float, float, int]] = {}
    for consumable_id, by_day in daily.items():
        series = [
            by_day.get((start + timedelta(days=offset)).isoformat(), 0)
            for offset in range(window_days)
        ]
        mean = sum(series) / window_days
        variance = sum((value - mean) ** 2 for value in series) / window_days
        result[consumable_id] = (mean, math.sqrt(variance), sum(series))
    return result


def on_hand_by_consumable(db: Database, plant_id: int | None) -> dict[int, int]:
    """Owned balance per consumable id; consignment stock is not owned."""
    rows = db.query(
        "SELECT consumable_id, SUM(quantity) AS quantity FROM consumable_balances"
        " WHERE (? IS NULL OR plant_id = ?) GROUP BY consumable_id",
        (plant_id, plant_id),
    )
    return {int(row["consumable_id"]): int(row["quantity"]) for row in rows}


def on_order_by_consumable(db: Database, plant_id: int | None) -> dict[int, int]:
    """Base units already committed on open purchase orders, per consumable.

    Outstanding packs convert at the catalogue pack quantity for the
    ordered sku; an order line whose sku left the catalogue counts at
    one base unit per pack rather than vanishing.
    """
    rows = db.query(
        "SELECT l.consumable_id,"
        " SUM((l.quantity - l.received_quantity) * COALESCE(p.pack_quantity, 1)) AS quantity"
        " FROM purchase_order_lines l"
        " JOIN purchase_orders po ON po.id = l.purchase_order_id"
        " LEFT JOIN supplier_products p"
        "   ON p.supplier_id = po.supplier_id AND p.sku = l.sku"
        " WHERE l.consumable_id IS NOT NULL"
        " AND po.status IN ('approved', 'sent', 'partially_received')"
        " AND (? IS NULL OR po.plant_id = ?)"
        " GROUP BY l.consumable_id",
        (plant_id, plant_id),
    )
    return {int(row["consumable_id"]): int(row["quantity"] or 0) for row in rows}


def cheapest_offers(db: Database) -> dict[int, Row]:
    """Cheapest active offer per consumable id, cost per base unit first."""
    rows = db.query(
        "SELECT p.*, s.code AS supplier_code, s.lead_time_days,"
        " CAST(p.unit_price_cents AS REAL) / p.pack_quantity AS cost_per_unit_cents"
        " FROM supplier_products p JOIN suppliers s ON s.id = p.supplier_id"
        " WHERE p.consumable_id IS NOT NULL AND p.status = 'active'"
        " AND s.status = 'active'"
        " ORDER BY cost_per_unit_cents, s.code, p.sku"
    )
    offers: dict[int, Row] = {}
    for row in rows:
        offers.setdefault(int(row["consumable_id"]), row)
    return offers


def plant_filter(db: Database, plant_code: str | None) -> tuple[int | None, Row | None]:
    """(plant id or None for all plants, plant row) for a plan/report scope."""
    if plant_code is None:
        return None, None
    from linenloop.plants import get_plant

    plant = get_plant(db, plant_code)
    return int(plant["id"]), plant


def stock_maps(
    db: Database,
) -> tuple[dict[tuple[int, int], int], dict[tuple[int, int], int]]:
    """(on hand, on order) keyed by (consumable id, plant id), two queries.

    Plant id 0 is the unassigned pool. Callers spanning many
    agreements use these instead of querying per agreement; a
    plant-less agreement sums across plants via :func:`map_total`.
    """
    on_hand = {
        (int(row["consumable_id"]), int(row["plant_id"])): int(row["quantity"])
        for row in db.query(
            "SELECT consumable_id, plant_id, SUM(quantity) AS quantity"
            " FROM consumable_balances GROUP BY consumable_id, plant_id"
        )
    }
    on_order = {
        (int(row["consumable_id"]), int(row["plant_id"] or 0)): int(row["quantity"] or 0)
        for row in db.query(
            "SELECT l.consumable_id, po.plant_id,"
            " SUM((l.quantity - l.received_quantity)"
            "   * COALESCE(p.pack_quantity, 1)) AS quantity"
            " FROM purchase_order_lines l"
            " JOIN purchase_orders po ON po.id = l.purchase_order_id"
            " LEFT JOIN supplier_products p"
            "   ON p.supplier_id = po.supplier_id AND p.sku = l.sku"
            " WHERE l.consumable_id IS NOT NULL"
            " AND po.status IN ('approved', 'sent', 'partially_received')"
            " GROUP BY l.consumable_id, po.plant_id"
        )
    }
    return on_hand, on_order


def map_total(mapping: dict[tuple[int, int], int], consumable_id: int, plant_id: int | None) -> int:
    """One consumable's total in a stock map, at a plant or everywhere."""
    if plant_id is not None:
        return mapping.get((consumable_id, plant_id), 0)
    return sum(quantity for (cid, _plant), quantity in mapping.items() if cid == consumable_id)
