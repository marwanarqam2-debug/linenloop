"""Inventory planning: reorder points, order quantities, suggestions.

The maths is textbook and stated plainly: reorder point is lead-time
demand plus safety stock at a service level; economic order quantity
balances ordering cost against holding cost. Suggestions group what is
below reorder level by cheapest supplier and round up to pack and
minimum-order quantities, then -- only when asked -- draft the purchase
orders for a human to approve. Nothing here orders by itself.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta

from linenloop import validation as v
from linenloop.consumables import balance
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.forecasting import service_z
from linenloop.purchase_orders import add_po_line, create_purchase_order
from linenloop.suppliers import cheapest_source


@dataclass(frozen=True)
class ReorderPlan:
    daily_usage: float
    lead_time_days: int
    service_level_percent: int
    lead_time_demand: float
    safety_stock: float
    reorder_point: int


def reorder_plan(
    daily_usage: float,
    usage_stddev: float,
    lead_time_days: int,
    service_level_percent: int = 95,
) -> ReorderPlan:
    if daily_usage < 0 or usage_stddev < 0:
        raise ConflictError("usage and its variation must not be negative")
    v.require_int(lead_time_days, "lead time days", 0, 365)
    z = service_z(service_level_percent)
    lead_demand = daily_usage * lead_time_days
    safety = z * usage_stddev * math.sqrt(lead_time_days)
    return ReorderPlan(
        daily_usage=daily_usage,
        lead_time_days=lead_time_days,
        service_level_percent=service_level_percent,
        lead_time_demand=round(lead_demand, 2),
        safety_stock=round(safety, 2),
        reorder_point=math.ceil(lead_demand + safety),
    )


def economic_order_quantity(
    annual_demand: float, order_cost_cents: int, holding_cost_cents_per_unit_year: float
) -> int:
    """EOQ in base units, rounded up; zero demand orders nothing."""
    if annual_demand < 0 or holding_cost_cents_per_unit_year < 0:
        raise ConflictError("demand and holding cost must not be negative")
    v.require_int(order_cost_cents, "order cost", 0, 100000000)
    if annual_demand == 0 or order_cost_cents == 0 or holding_cost_cents_per_unit_year == 0:
        return 0
    return math.ceil(
        math.sqrt(2 * annual_demand * order_cost_cents / holding_cost_cents_per_unit_year)
    )


def usage_stats(db: Database, consumable_code: str, days: int = 90) -> Row:
    """Mean and spread of daily issues over the window, zero-filled."""
    v.require_int(days, "days", 1, 3650)
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = db.query(
        "SELECT substr(m.created_at, 1, 10) AS day, -SUM(m.delta) AS issued"
        " FROM consumable_movements m JOIN consumables c ON c.id = m.consumable_id"
        " WHERE c.code = ? AND m.delta < 0 AND substr(m.created_at, 1, 10) >= ?"
        " GROUP BY day",
        (v.require_code(consumable_code, "consumable code"), since),
    )
    by_day = {str(row["day"]): int(row["issued"]) for row in rows}
    series = [
        by_day.get((date.today() - timedelta(days=offset)).isoformat(), 0) for offset in range(days)
    ]
    mean = sum(series) / days
    variance = sum((value - mean) ** 2 for value in series) / days
    return {
        "consumable_code": consumable_code,
        "window_days": days,
        "total_issued": sum(series),
        "daily_mean": round(mean, 3),
        "daily_stddev": round(math.sqrt(variance), 3),
        "active_days": sum(1 for value in series if value > 0),
    }


def purchase_suggestions(
    db: Database, plant_code: str | None = None, service_level_percent: int = 95
) -> list[Row]:
    """What to order, from whom, and how many packs -- as a proposal."""
    consumables = db.query("SELECT * FROM consumables WHERE status = 'active' ORDER BY code")
    suggestions: list[Row] = []
    for consumable in consumables:
        code = str(consumable["code"])
        on_hand = balance(db, code, plant_code)
        stats = usage_stats(db, code)
        offers = cheapest_source(db, code)
        if not offers:
            if on_hand <= int(consumable["reorder_level"]):
                suggestions.append(
                    {
                        "consumable_code": code,
                        "on_hand": on_hand,
                        "supplier_code": None,
                        "sku": None,
                        "packs": 0,
                        "reason": "below reorder level but no supplier lists it",
                    }
                )
            continue
        offer = offers[0]
        supplier = db.query_one(
            "SELECT lead_time_days FROM suppliers WHERE code = ?", (offer["supplier_code"],)
        )
        lead = int(supplier["lead_time_days"]) if supplier else 7
        plan = reorder_plan(
            float(stats["daily_mean"]),
            float(stats["daily_stddev"]),
            lead,
            service_level_percent,
        )
        threshold = max(plan.reorder_point, int(consumable["reorder_level"]))
        if on_hand > threshold:
            continue
        target = threshold + math.ceil(float(stats["daily_mean"]) * 30)
        shortfall = max(target - on_hand, int(consumable["safety_stock"]))
        pack = int(offer["pack_quantity"])
        packs = max(math.ceil(shortfall / pack), int(offer["min_order_quantity"]))
        suggestions.append(
            {
                "consumable_code": code,
                "on_hand": on_hand,
                "reorder_point": threshold,
                "daily_usage": stats["daily_mean"],
                "supplier_code": offer["supplier_code"],
                "sku": offer["sku"],
                "packs": packs,
                "pack_quantity": pack,
                "estimated_cost_cents": packs * int(offer["unit_price_cents"]),
                "reason": "at or below reorder point",
            }
        )
    return suggestions


@mutation
def draft_suggested_orders(
    db: Database, actor: str, code_prefix: str, plant_code: str | None = None
) -> list[Row]:
    """Draft one purchase order per supplier from current suggestions."""
    prefix = v.require_code(code_prefix, "order code prefix")
    suggestions = [row for row in purchase_suggestions(db, plant_code) if row["supplier_code"]]
    if not suggestions:
        raise ConflictError("nothing is below its reorder point; no orders to draft")
    by_supplier: dict[str, list[Row]] = {}
    for row in suggestions:
        by_supplier.setdefault(str(row["supplier_code"]), []).append(row)
    drafted: list[Row] = []
    for index, supplier_code in enumerate(sorted(by_supplier), start=1):
        order_code = f"{prefix}-{index}"
        create_purchase_order(
            db,
            actor,
            order_code,
            supplier_code,
            plant_code=plant_code,
            notes="drafted from reorder suggestions",
        )
        for row in by_supplier[supplier_code]:
            add_po_line(db, actor, order_code, str(row["sku"]), int(row["packs"]))
        drafted.append(
            {
                "purchase_order_code": order_code,
                "supplier_code": supplier_code,
                "lines": len(by_supplier[supplier_code]),
                "estimated_cost_cents": sum(
                    int(row["estimated_cost_cents"]) for row in by_supplier[supplier_code]
                ),
            }
        )
    db.audit(
        actor, "inventory_planning.draft_orders", "purchase_order", None, {"orders": len(drafted)}
    )
    return drafted
