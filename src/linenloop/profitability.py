"""Customer profitability: revenue against the costs we can attribute.

Attribution is stated, not implied. Revenue is invoiced rental and
charges; credits reduce it. Direct costs are the ones traceable to the
customer without allocation games: loss/damage shortfalls not recovered,
claim excesses borne, and deposit forfeitures counted as recovery.
Plant-level costs (chemicals, labour, energy) are reported alongside
per kilogram washed so margin conversations start from measured inputs
rather than a single invented profit number.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row


def _sum(db: Database, sql: str, params: tuple[object, ...]) -> int:
    row = db.query_one(sql, params)
    return int(row["total"]) if row and row["total"] is not None else 0


def customer_profitability(db: Database, period_start: str, period_end: str) -> list[Row]:
    start, end = v.parse_period(period_start, period_end)
    window = (start.isoformat(), end.isoformat())
    customers = db.query(
        "SELECT id, code, name FROM customers WHERE status != 'closed' ORDER BY code"
    )
    rows: list[Row] = []
    for customer in customers:
        cid = int(customer["id"])
        revenue = _sum(
            db,
            "SELECT SUM(subtotal_cents) AS total FROM invoices WHERE customer_id = ?"
            " AND issued_on BETWEEN ? AND ? AND status != 'void'",
            (cid, *window),
        )
        credits = _sum(
            db,
            "SELECT SUM(cn.amount_cents) AS total FROM credit_notes cn"
            " JOIN invoices i ON i.id = cn.invoice_id WHERE i.customer_id = ?"
            " AND cn.status = 'issued' AND substr(cn.created_at, 1, 10) BETWEEN ? AND ?",
            (cid, *window),
        )
        charges = _sum(
            db,
            "SELECT SUM(amount_cents) AS total FROM charges WHERE customer_id = ?"
            " AND incurred_on BETWEEN ? AND ? AND status IN ('invoiced', 'paid')",
            (cid, *window),
        )
        waived = _sum(
            db,
            "SELECT SUM(amount_cents) AS total FROM charges WHERE customer_id = ?"
            " AND incurred_on BETWEEN ? AND ? AND status = 'waived'",
            (cid, *window),
        )
        claim_excess = _sum(
            db,
            "SELECT SUM(excess_cents) AS total FROM claims WHERE customer_id = ?"
            " AND status = 'settled' AND closed_on BETWEEN ? AND ?",
            (cid, *window),
        )
        claim_recovery = _sum(
            db,
            "SELECT SUM(settled_cents) AS total FROM claims WHERE customer_id = ?"
            " AND status = 'settled' AND closed_on BETWEEN ? AND ?",
            (cid, *window),
        )
        forfeited = _sum(
            db,
            "SELECT SUM(a.amount_cents) AS total FROM deposit_applications a"
            " JOIN deposits d ON d.id = a.deposit_id WHERE d.customer_id = ?"
            " AND a.kind = 'forfeited' AND a.applied_on BETWEEN ? AND ?",
            (cid, *window),
        )
        deliveries = _sum(
            db,
            "SELECT COUNT(*) AS total FROM deliveries d"
            " JOIN contracts c ON c.id = d.contract_id WHERE c.customer_id = ?"
            " AND d.scheduled_on BETWEEN ? AND ? AND d.status = 'delivered'",
            (cid, *window),
        )
        pieces = _sum(
            db,
            "SELECT SUM(dl.quantity_actual) AS total FROM delivery_lines dl"
            " JOIN deliveries d ON d.id = dl.delivery_id"
            " JOIN contracts c ON c.id = d.contract_id WHERE c.customer_id = ?"
            " AND dl.kind = 'deliver' AND d.scheduled_on BETWEEN ? AND ?",
            (cid, *window),
        )
        net_revenue = revenue - credits
        direct_costs = waived + claim_excess
        contribution = net_revenue - direct_costs + forfeited
        if not any((revenue, credits, charges, waived, claim_excess, forfeited)):
            continue
        rows.append(
            {
                "customer_code": customer["code"],
                "customer_name": customer["name"],
                "revenue_cents": revenue,
                "credits_cents": credits,
                "net_revenue_cents": net_revenue,
                "charges_recovered_cents": charges,
                "charges_waived_cents": waived,
                "claim_excess_cents": claim_excess,
                "claim_recovery_cents": claim_recovery,
                "deposits_forfeited_cents": forfeited,
                "contribution_cents": contribution,
                "contribution_percent": round(100 * contribution / net_revenue, 2)
                if net_revenue
                else None,
                "deliveries": deliveries,
                "pieces_delivered": pieces,
                "revenue_per_piece_cents": round(net_revenue / pieces, 2) if pieces else None,
            }
        )
    return sorted(rows, key=lambda row: -int(row["contribution_cents"]))


def plant_unit_costs(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Chemical and consumable cost per plant from the movement ledger."""
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT COALESCE(p.code, 'unassigned') AS plant_code,"
        " COUNT(DISTINCT m.consumable_id) AS consumables_used,"
        " -SUM(m.delta) AS base_units_issued,"
        " SUM(-m.delta * m.unit_cost_millicents) / 1000 AS issued_cost_cents"
        " FROM consumable_movements m LEFT JOIN plants p ON p.id = m.plant_id"
        " WHERE m.delta < 0 AND substr(m.created_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY p.code ORDER BY p.code",
        (start.isoformat(), end.isoformat()),
    )
