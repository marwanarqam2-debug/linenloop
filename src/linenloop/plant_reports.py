"""Plant-level reports: capacity, transfer performance, repair yield.

Kept apart from :mod:`linenloop.reports` because these derivations group
by plant and machine rather than by customer; both modules are read-only
SQL over the same ledger.
"""

from __future__ import annotations

from linenloop.db import Database, Row
from linenloop.errors import ValidationError
from linenloop.validation import parse_date


def _period(period_start: str, period_end: str) -> tuple[str, str]:
    start = parse_date(period_start, "period start")
    end = parse_date(period_end, "period end")
    if end < start:
        raise ValidationError("period end must not be before period start")
    return start.isoformat(), end.isoformat()


def plant_capacity(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Washed weight per plant against its declared daily capacity.

    Utilisation is basis points of ``daily_capacity_grams * days``;
    plants that never declared a capacity report ``None`` rather than a
    fabricated percentage.
    """
    start, end = _period(period_start, period_end)
    days = (parse_date(end) - parse_date(start)).days + 1
    rows = db.query(
        "SELECT p.code AS plant_code, p.status, p.daily_capacity_grams,"
        " COUNT(DISTINCT b.id) AS batches_done,"
        " COALESCE(SUM(wl.quantity), 0) AS pieces_washed,"
        " COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS grams_washed,"
        " COUNT(DISTINCT m.id) AS machines,"
        " COALESCE(SUM(CASE WHEN m.status = 'active' THEN 1 ELSE 0 END), 0)"
        "   AS active_machines"
        " FROM plants p"
        " LEFT JOIN wash_batches b ON b.plant_id = p.id AND b.status = 'done'"
        "   AND date(b.finished_at) BETWEEN ? AND ?"
        " LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
        " LEFT JOIN items i ON i.id = wl.item_id"
        " LEFT JOIN machines m ON m.plant_id = p.id AND m.status != 'retired'"
        " GROUP BY p.id ORDER BY p.code",
        (start, end),
    )
    for row in rows:
        capacity = int(row["daily_capacity_grams"]) * days
        row["period_days"] = days
        row["capacity_grams"] = capacity
        row["utilisation_bps"] = int(row["grams_washed"]) * 10000 // capacity if capacity else None
    return rows


def transfer_performance(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Transfer outcomes by lane: received, damaged, lost, still owing."""
    start, end = _period(period_start, period_end)
    rows = db.query(
        "SELECT fp.code AS from_plant_code, tp.code AS to_plant_code,"
        " COUNT(DISTINCT t.id) AS transfers,"
        " COALESCE(SUM(tl.quantity), 0) AS pieces,"
        " COALESCE(SUM(tl.received_quantity), 0) AS received_pieces,"
        " COALESCE(SUM(tl.damaged_quantity), 0) AS damaged_pieces,"
        " COALESCE(SUM(tl.lost_quantity), 0) AS lost_pieces,"
        " COALESCE(SUM(tl.returned_quantity), 0) AS returned_pieces"
        " FROM transfers t"
        " JOIN plants fp ON fp.id = t.from_plant_id"
        " JOIN plants tp ON tp.id = t.to_plant_id"
        " LEFT JOIN transfer_lines tl ON tl.transfer_id = t.id"
        " WHERE date(t.created_at) BETWEEN ? AND ? AND t.status != 'cancelled'"
        " GROUP BY fp.id, tp.id ORDER BY fp.code, tp.code",
        (start, end),
    )
    for row in rows:
        pieces = int(row["pieces"])
        accounted = sum(
            int(row[key])
            for key in (
                "received_pieces",
                "damaged_pieces",
                "lost_pieces",
                "returned_pieces",
            )
        )
        row["outstanding_pieces"] = pieces - accounted
        row["loss_bps"] = int(row["lost_pieces"]) * 10000 // pieces if pieces else 0
        row["damage_bps"] = int(row["damaged_pieces"]) * 10000 // pieces if pieces else 0
    return rows


def repair_yield(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Inspection outcomes by item: how much of the repair pool survives."""
    start, end = _period(period_start, period_end)
    rows = db.query(
        "SELECT i.code AS item_code,"
        " COALESCE(SUM(rl.quantity), 0) AS pieces,"
        " COALESCE(SUM(rl.inspected_quantity), 0) AS inspected_pieces,"
        " COALESCE(SUM(rl.repaired_quantity), 0) AS repaired_pieces,"
        " COALESCE(SUM(rl.condemned_quantity), 0) AS condemned_pieces,"
        " COALESCE(SUM(rl.returned_quantity), 0) AS returned_pieces"
        " FROM repair_orders o"
        " JOIN repair_lines rl ON rl.order_id = o.id"
        " JOIN items i ON i.id = rl.item_id"
        " WHERE o.opened_on IS NOT NULL AND o.opened_on BETWEEN ? AND ?"
        "   AND o.status != 'cancelled'"
        " GROUP BY i.id ORDER BY i.code",
        (start, end),
    )
    for row in rows:
        inspected = int(row["inspected_pieces"])
        row["condemn_bps"] = int(row["condemned_pieces"]) * 10000 // inspected if inspected else 0
        row["repair_bps"] = int(row["repaired_pieces"]) * 10000 // inspected if inspected else 0
    return rows


def machine_cycles(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Completed batches and load factor per registered machine."""
    start, end = _period(period_start, period_end)
    rows = db.query(
        "SELECT m.code AS machine_code, p.code AS plant_code, m.kind, m.status,"
        " m.cycle_count AS lifetime_cycles,"
        " COUNT(DISTINCT b.id) AS batches_done,"
        " COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS grams_washed,"
        " m.capacity_grams"
        " FROM machines m JOIN plants p ON p.id = m.plant_id"
        " LEFT JOIN wash_batches b ON b.machine_id = m.id AND b.status = 'done'"
        "   AND date(b.finished_at) BETWEEN ? AND ?"
        " LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
        " LEFT JOIN items i ON i.id = wl.item_id"
        " GROUP BY m.id ORDER BY p.code, m.code",
        (start, end),
    )
    for row in rows:
        batches = int(row["batches_done"])
        capacity = int(row["capacity_grams"]) * batches
        row["load_factor_bps"] = int(row["grams_washed"]) * 10000 // capacity if capacity else None
    return rows


def stock_ageing(db: Database) -> list[Row]:
    """Pools holding stock with no movement recently, by plant and pool.

    A repair pool nobody touches and a transit pool that never lands are
    both money sitting still; this surfaces the stalest pools first.
    """
    return db.query(
        "SELECT COALESCE(p.code, '-') AS plant_code, b.location,"
        " COALESCE(SUM(b.quantity), 0) AS pieces,"
        " COUNT(DISTINCT b.item_id) AS items,"
        " (SELECT MAX(m.created_at) FROM stock_movements m"
        "   WHERE m.to_location = b.location"
        "     AND COALESCE(m.to_plant_id, 0) = b.plant_id) AS last_movement_at"
        " FROM stock_balances b LEFT JOIN plants p ON p.id = b.plant_id"
        " WHERE b.quantity != 0 AND b.location IN ('repair', 'transit', 'wash')"
        " GROUP BY b.plant_id, b.location"
        " ORDER BY last_movement_at IS NOT NULL, last_movement_at, plant_code"
    )
