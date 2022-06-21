"""Purchasing reports: spend, price drift, lead times, commitments.

These answer the questions a buyer actually asks monthly: who did we
spend with, are catalogue prices drifting from what we last paid, do
suppliers deliver when promised, and how much money is committed on
orders not yet received.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row


def supplier_spend(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Invoiced and paid spend per supplier for a period."""
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT s.code AS supplier_code, s.name, COUNT(inv.id) AS invoices,"
        " COALESCE(SUM(inv.amount_cents), 0) AS invoiced_cents,"
        " COALESCE(SUM(inv.tax_cents), 0) AS tax_cents,"
        " COALESCE((SELECT SUM(pay.amount_cents) FROM supplier_payments pay"
        "   JOIN supplier_invoices i2 ON i2.id = pay.supplier_invoice_id"
        "   WHERE i2.supplier_id = s.id"
        "   AND pay.paid_on BETWEEN ? AND ?), 0) AS paid_cents"
        " FROM suppliers s LEFT JOIN supplier_invoices inv"
        "   ON inv.supplier_id = s.id AND inv.issued_on BETWEEN ? AND ?"
        " GROUP BY s.id HAVING invoices > 0 OR paid_cents > 0"
        " ORDER BY invoiced_cents DESC, s.code",
        (start.isoformat(), end.isoformat(), start.isoformat(), end.isoformat()),
    )


def price_variance(db: Database) -> list[Row]:
    """Catalogue price vs last ordered price per supplier product."""
    rows = db.query(
        "SELECT s.code AS supplier_code, p.sku, p.name,"
        " p.unit_price_cents AS catalogue_cents,"
        " (SELECT l.unit_price_cents FROM purchase_order_lines l"
        "   JOIN purchase_orders po ON po.id = l.purchase_order_id"
        "   WHERE po.supplier_id = s.id AND l.sku = p.sku"
        "   ORDER BY po.id DESC LIMIT 1) AS last_ordered_cents,"
        " (SELECT COUNT(*) FROM purchase_order_lines l"
        "   JOIN purchase_orders po ON po.id = l.purchase_order_id"
        "   WHERE po.supplier_id = s.id AND l.sku = p.sku) AS times_ordered"
        " FROM supplier_products p JOIN suppliers s ON s.id = p.supplier_id"
        " WHERE p.status = 'active' ORDER BY s.code, p.sku"
    )
    result: list[Row] = []
    for row in rows:
        last = row["last_ordered_cents"]
        drift = None
        if last is not None and int(last) > 0:
            drift = round(100 * (int(row["catalogue_cents"]) - int(last)) / int(last), 2)
        result.append({**row, "drift_percent": drift})
    return result


def lead_time_performance(db: Database) -> list[Row]:
    """Promised vs actual delivery days per supplier, from receipts."""
    rows = db.query(
        "SELECT s.code AS supplier_code, s.lead_time_days AS promised_days,"
        " po.ordered_on, MIN(r.received_on) AS first_receipt_on"
        " FROM purchase_orders po JOIN suppliers s ON s.id = po.supplier_id"
        " JOIN goods_receipts r ON r.purchase_order_id = po.id"
        " WHERE po.ordered_on IS NOT NULL GROUP BY po.id"
    )
    per_supplier: dict[str, dict[str, Any]] = {}
    for row in rows:
        actual = (
            date.fromisoformat(str(row["first_receipt_on"]))
            - date.fromisoformat(str(row["ordered_on"]))
        ).days
        bucket = per_supplier.setdefault(
            str(row["supplier_code"]),
            {
                "supplier_code": row["supplier_code"],
                "promised_days": int(row["promised_days"]),
                "orders": 0,
                "on_time": 0,
                "total_actual_days": 0,
            },
        )
        bucket["orders"] = int(bucket["orders"]) + 1
        bucket["total_actual_days"] = int(bucket["total_actual_days"]) + actual
        if actual <= int(row["promised_days"]):
            bucket["on_time"] = int(bucket["on_time"]) + 1
    result: list[Row] = []
    for code in sorted(per_supplier):
        bucket = per_supplier[code]
        orders = int(bucket["orders"])
        result.append(
            {
                "supplier_code": code,
                "promised_days": bucket["promised_days"],
                "orders": orders,
                "average_actual_days": round(int(bucket["total_actual_days"]) / orders, 1),
                "on_time_percent": round(100 * int(bucket["on_time"]) / orders, 1),
            }
        )
    return result


def open_commitments(db: Database) -> list[Row]:
    """Value ordered but not yet received, per supplier and plant."""
    return db.query(
        "SELECT s.code AS supplier_code, COALESCE(p.code, '-') AS plant_code,"
        " COUNT(DISTINCT po.id) AS orders,"
        " SUM((l.quantity - l.received_quantity) * l.unit_price_cents)"
        "   AS committed_cents,"
        " SUM(l.quantity - l.received_quantity) AS outstanding_packs"
        " FROM purchase_orders po JOIN suppliers s ON s.id = po.supplier_id"
        " LEFT JOIN plants p ON p.id = po.plant_id"
        " JOIN purchase_order_lines l ON l.purchase_order_id = po.id"
        " WHERE po.status IN ('approved', 'sent', 'partially_received')"
        " GROUP BY s.id, po.plant_id HAVING committed_cents > 0"
        " ORDER BY committed_cents DESC"
    )


def receipt_accuracy(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Accepted vs rejected packs per supplier for a period."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT s.code AS supplier_code, COUNT(DISTINCT r.id) AS receipts,"
        " COALESCE(SUM(l.quantity_accepted), 0) AS accepted,"
        " COALESCE(SUM(l.quantity_rejected), 0) AS rejected"
        " FROM goods_receipts r"
        " JOIN purchase_orders po ON po.id = r.purchase_order_id"
        " JOIN suppliers s ON s.id = po.supplier_id"
        " LEFT JOIN goods_receipt_lines l ON l.receipt_id = r.id"
        " WHERE r.received_on BETWEEN ? AND ? GROUP BY s.id ORDER BY s.code",
        (start.isoformat(), end.isoformat()),
    )
    result: list[Row] = []
    for row in rows:
        delivered = int(row["accepted"]) + int(row["rejected"])
        result.append(
            {
                **row,
                "rejection_percent": (
                    round(100 * int(row["rejected"]) / delivered, 2) if delivered else 0.0
                ),
            }
        )
    return result
