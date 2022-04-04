"""Operational reports: derivations over the ledger, computed in SQL.

Reports never write. Each returns plain rows the CLI renders as text or
JSON, so the same numbers feed a terminal, a spreadsheet, or a scheduler.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop.billing import outstanding_cents
from linenloop.customers import get_customer
from linenloop.db import Database, Row
from linenloop.errors import ValidationError
from linenloop.validation import parse_date, require_int


def par_shortages(db: Database) -> list[Row]:
    """Active contract lines where on-site stock is below par level."""
    return db.query(
        "SELECT cu.code AS customer_code, c.code AS contract_code,"
        " s.code AS site_code, i.code AS item_code, cl.par_level,"
        " COALESCE(b.quantity, 0) AS on_site,"
        " cl.par_level - COALESCE(b.quantity, 0) AS shortage"
        " FROM contract_lines cl"
        " JOIN contracts c ON c.id = cl.contract_id AND c.status = 'active'"
        " JOIN customers cu ON cu.id = c.customer_id"
        " JOIN items i ON i.id = cl.item_id"
        " LEFT JOIN customer_sites s ON s.id = c.site_id"
        " LEFT JOIN stock_balances b ON b.item_id = cl.item_id"
        "   AND b.location = 'customer' AND b.customer_id = cu.id"
        " WHERE COALESCE(b.quantity, 0) < cl.par_level"
        " ORDER BY shortage DESC, cu.code, i.code"
    )


def customer_balances(db: Database) -> list[Row]:
    rows = db.query(
        "SELECT cu.code AS customer_code, cu.name AS customer_name,"
        " cu.credit_limit_cents,"
        " COALESCE(SUM(CASE WHEN inv.status IN ('issued', 'overdue')"
        "   THEN inv.total_cents - COALESCE(p.paid, 0) END), 0) AS outstanding_cents,"
        " COALESCE(SUM(CASE WHEN inv.status = 'overdue'"
        "   THEN inv.total_cents - COALESCE(p.paid, 0) END), 0) AS overdue_cents"
        " FROM customers cu"
        " LEFT JOIN invoices inv ON inv.customer_id = cu.id"
        " LEFT JOIN (SELECT invoice_id, SUM(amount_cents) AS paid"
        "            FROM payments GROUP BY invoice_id) p ON p.invoice_id = inv.id"
        " GROUP BY cu.id ORDER BY outstanding_cents DESC, cu.code"
    )
    return rows


def revenue_by_customer(db: Database, period_start: str, period_end: str) -> list[Row]:
    start = parse_date(period_start, "period start")
    end = parse_date(period_end, "period end")
    return db.query(
        "SELECT cu.code AS customer_code,"
        " COUNT(inv.id) AS invoices,"
        " COALESCE(SUM(inv.subtotal_cents), 0) AS subtotal_cents,"
        " COALESCE(SUM(inv.tax_cents), 0) AS tax_cents,"
        " COALESCE(SUM(inv.total_cents), 0) AS total_cents"
        " FROM invoices inv JOIN customers cu ON cu.id = inv.customer_id"
        " WHERE inv.status IN ('issued', 'paid', 'overdue')"
        "   AND inv.period_start >= ? AND inv.period_end <= ?"
        " GROUP BY cu.id ORDER BY total_cents DESC, cu.code",
        (start.isoformat(), end.isoformat()),
    )


def delivery_variance(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Planned versus actual per item: where routes lose or gain stock."""
    start = parse_date(period_start, "period start")
    end = parse_date(period_end, "period end")
    return db.query(
        "SELECT i.code AS item_code, dl.kind,"
        " SUM(dl.quantity_planned) AS planned,"
        " COALESCE(SUM(dl.quantity_actual), 0) AS actual,"
        " COALESCE(SUM(dl.quantity_actual), 0) - SUM(dl.quantity_planned) AS variance"
        " FROM delivery_lines dl"
        " JOIN deliveries d ON d.id = dl.delivery_id AND d.status = 'delivered'"
        " JOIN items i ON i.id = dl.item_id"
        " WHERE d.scheduled_on BETWEEN ? AND ?"
        " GROUP BY i.id, dl.kind ORDER BY i.code, dl.kind",
        (start.isoformat(), end.isoformat()),
    )


def wash_throughput(db: Database) -> list[Row]:
    return db.query(
        "SELECT program, status, COUNT(*) AS batches FROM wash_batches"
        " GROUP BY program, status ORDER BY program, status"
    )


def stock_value(db: Database) -> list[Row]:
    """Replacement value of stock by pool: what the circulating asset is worth."""
    return db.query(
        "SELECT b.location, SUM(b.quantity) AS pieces,"
        " SUM(b.quantity * i.replacement_cents) AS replacement_value_cents"
        " FROM stock_balances b JOIN items i ON i.id = b.item_id"
        " WHERE b.quantity != 0 GROUP BY b.location ORDER BY b.location"
    )


def customer_position(db: Database, customer_code: str) -> Row:
    customer = get_customer(db, customer_code)
    contracts = db.query_one(
        "SELECT COUNT(*) AS n FROM contracts WHERE customer_id = ? AND status = 'active'",
        (customer["id"],),
    )
    return {
        "customer_code": customer_code,
        "status": customer["status"],
        "active_contracts": int(contracts["n"]) if contracts else 0,
        "outstanding_cents": outstanding_cents(db, int(customer["id"])),
        "credit_limit_cents": int(customer["credit_limit_cents"]),
    }


def list_audit(
    db: Database, entity: str | None = None, actor: str | None = None, limit: int = 100
) -> list[Row]:
    return db.query(
        "SELECT id, actor, action, entity, entity_id, detail, created_at"
        " FROM audit_log"
        " WHERE (? IS NULL OR entity = ?) AND (? IS NULL OR actor = ?)"
        " ORDER BY id DESC LIMIT ?",
        (entity, entity, actor, actor, limit),
    )


def open_charges(db: Database) -> list[Row]:
    """Pending and disputed loss/damage charges by customer and kind."""
    return db.query(
        "SELECT cu.code AS customer_code, ch.kind, ch.status,"
        " COUNT(*) AS charges, SUM(ch.amount_cents) AS amount_cents"
        " FROM charges ch JOIN customers cu ON cu.id = ch.customer_id"
        " WHERE ch.status IN ('pending', 'disputed')"
        " GROUP BY cu.id, ch.kind, ch.status"
        " ORDER BY amount_cents DESC, cu.code, ch.kind"
    )


def route_day_summary(db: Database, scheduled_on: str) -> list[Row]:
    """Routes for one day with stop counts and planned pieces."""
    day = parse_date(scheduled_on, "scheduled date")
    return db.query(
        "SELECT r.code AS route_code, r.name AS route_name, r.status,"
        " v.code AS vehicle_code, r.driver, COUNT(DISTINCT rs.id) AS stops,"
        " COALESCE(SUM(CASE WHEN dl.kind = 'deliver' THEN dl.quantity_planned END), 0)"
        "   AS deliver_pieces,"
        " COALESCE(SUM(CASE WHEN dl.kind = 'collect' THEN dl.quantity_planned END), 0)"
        "   AS collect_pieces"
        " FROM routes r JOIN vehicles v ON v.id = r.vehicle_id"
        " LEFT JOIN route_stops rs ON rs.route_id = r.id"
        " LEFT JOIN delivery_lines dl ON dl.delivery_id = rs.delivery_id"
        " WHERE r.scheduled_on = ? GROUP BY r.id ORDER BY r.code",
        (day.isoformat(),),
    )


def customer_statement(
    db: Database, customer_code: str, period_start: str, period_end: str
) -> dict[str, object]:
    """Chronological ledger for a customer: invoices debit, payments credit.

    Draft and void invoices never reach a statement. Pending charges are
    listed separately as a memo total because they are not yet owed.
    """
    customer = get_customer(db, customer_code)
    start = parse_date(period_start, "period start")
    end = parse_date(period_end, "period end")
    if end < start:
        raise ValidationError("period end must not be before period start")
    entries = db.query(
        "SELECT issued_on AS entry_date, 'invoice' AS kind, code AS reference,"
        " total_cents AS debit_cents, 0 AS credit_cents FROM invoices"
        " WHERE customer_id = ? AND status IN ('issued', 'paid', 'overdue')"
        " AND issued_on BETWEEN ? AND ?"
        " UNION ALL"
        " SELECT p.paid_on, 'payment', inv.code, 0, p.amount_cents"
        " FROM payments p JOIN invoices inv ON inv.id = p.invoice_id"
        " WHERE inv.customer_id = ? AND p.paid_on BETWEEN ? AND ?"
        " ORDER BY entry_date, kind, reference",
        (
            customer["id"],
            start.isoformat(),
            end.isoformat(),
            customer["id"],
            start.isoformat(),
            end.isoformat(),
        ),
    )
    balance = 0
    for entry in entries:
        balance += int(entry["debit_cents"]) - int(entry["credit_cents"])
        entry["balance_cents"] = balance
    pending = db.query_one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total FROM charges"
        " WHERE customer_id = ? AND status = 'pending'",
        (customer["id"],),
    )
    return {
        "customer_code": customer_code,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "entries": entries,
        "closing_balance_cents": balance,
        "pending_charges_cents": int(pending["total"]) if pending else 0,
    }


def item_loss_rates(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Collection shortfall and damage per item: where stock leaks."""
    start = parse_date(period_start, "period start")
    end = parse_date(period_end, "period end")
    rows = db.query(
        "SELECT i.code AS item_code,"
        " SUM(dl.quantity_planned) AS planned,"
        " COALESCE(SUM(dl.quantity_actual), 0) AS collected,"
        " COALESCE(SUM(dl.quantity_damaged), 0) AS damaged"
        " FROM delivery_lines dl"
        " JOIN deliveries d ON d.id = dl.delivery_id AND d.status = 'delivered'"
        " JOIN items i ON i.id = dl.item_id"
        " WHERE dl.kind = 'collect' AND d.scheduled_on BETWEEN ? AND ?"
        " GROUP BY i.id ORDER BY i.code",
        (start.isoformat(), end.isoformat()),
    )
    for row in rows:
        planned = int(row["planned"])
        shortfall = planned - int(row["collected"])
        row["shortfall"] = shortfall
        row["shortfall_basis_points"] = (shortfall * 10000 // planned) if planned else 0
    return rows


def wash_backlog(db: Database) -> list[Row]:
    """Unfinished wash work by program and stage, oldest first in detail."""
    return db.query(
        "SELECT b.program, b.status, COUNT(DISTINCT b.id) AS batches,"
        " COALESCE(SUM(wl.quantity), 0) AS pieces,"
        " COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS grams,"
        " MIN(b.created_at) AS oldest_created_at"
        " FROM wash_batches b"
        " LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
        " LEFT JOIN items i ON i.id = wl.item_id"
        " WHERE b.status IN ('queued', 'washing', 'drying', 'finishing')"
        " GROUP BY b.program, b.status ORDER BY b.program, b.status"
    )


def contracts_expiring(db: Database, as_of: str, within_days: int = 90) -> list[Row]:
    """Active contracts ending soon, so renewals are not a surprise."""
    day = parse_date(as_of, "as-of date")
    require_int(within_days, "within days", 0, 3650)
    return db.query(
        "SELECT c.code AS contract_code, cu.code AS customer_code,"
        " s.code AS site_code, c.ends_on,"
        " CAST(julianday(c.ends_on) - julianday(?) AS INTEGER) AS days_left"
        " FROM contracts c JOIN customers cu ON cu.id = c.customer_id"
        " LEFT JOIN customer_sites s ON s.id = c.site_id"
        " WHERE c.status = 'active' AND c.ends_on IS NOT NULL"
        " AND c.ends_on BETWEEN ? AND ? ORDER BY c.ends_on, c.code",
        (day.isoformat(), day.isoformat(), (day + timedelta(days=within_days)).isoformat()),
    )


def vehicle_utilisation(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Routes, stops and pieces per vehicle over a period."""
    start = parse_date(period_start, "period start")
    end = parse_date(period_end, "period end")
    return db.query(
        "SELECT v.code AS vehicle_code, COUNT(DISTINCT r.id) AS routes,"
        " COUNT(DISTINCT rs.id) AS stops,"
        " COALESCE(SUM(dl.quantity_planned), 0) AS planned_pieces"
        " FROM vehicles v"
        " LEFT JOIN routes r ON r.vehicle_id = v.id"
        "   AND r.scheduled_on BETWEEN ? AND ? AND r.status != 'cancelled'"
        " LEFT JOIN route_stops rs ON rs.route_id = r.id"
        " LEFT JOIN delivery_lines dl ON dl.delivery_id = rs.delivery_id"
        " GROUP BY v.id ORDER BY routes DESC, v.code",
        (start.isoformat(), end.isoformat()),
    )
