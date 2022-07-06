"""Customer statement runs: opening, movements, closing -- reconciled.

A statement is a snapshot, not a live query: generating a run freezes
each customer's opening balance (everything issued, paid and credited
before the period), the period's invoices, payments and credit notes,
and the closing balance the identity implies. Deposit applications are
shown separately for clarity but already sit inside payments, so the
identity never subtracts them twice. Runs are generated, then sent;
a sent run is immutable history.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import ensure_new_code, fetch_by_code

RUN_STATUSES = ("generated", "sent")


def _sum(db: Database, sql: str, params: tuple[object, ...]) -> int:
    row = db.query_one(sql, params)
    return int(row["total"]) if row and row["total"] is not None else 0


def _customer_figures(db: Database, customer_id: int, start: str, end: str) -> dict[str, int]:
    invoiced_before = _sum(
        db,
        "SELECT SUM(total_cents) AS total FROM invoices WHERE customer_id = ?"
        " AND issued_on IS NOT NULL AND issued_on < ? AND status != 'void'",
        (customer_id, start),
    )
    paid_before = _sum(
        db,
        "SELECT SUM(p.amount_cents) AS total FROM payments p"
        " JOIN invoices i ON i.id = p.invoice_id"
        " WHERE i.customer_id = ? AND p.paid_on < ?",
        (customer_id, start),
    )
    credited_before = _sum(
        db,
        "SELECT SUM(cn.amount_cents) AS total FROM credit_notes cn"
        " JOIN invoices i ON i.id = cn.invoice_id"
        " WHERE i.customer_id = ? AND cn.status = 'issued'"
        " AND substr(cn.created_at, 1, 10) < ?",
        (customer_id, start),
    )
    invoiced = _sum(
        db,
        "SELECT SUM(total_cents) AS total FROM invoices WHERE customer_id = ?"
        " AND issued_on BETWEEN ? AND ? AND status != 'void'",
        (customer_id, start, end),
    )
    paid = _sum(
        db,
        "SELECT SUM(p.amount_cents) AS total FROM payments p"
        " JOIN invoices i ON i.id = p.invoice_id"
        " WHERE i.customer_id = ? AND p.paid_on BETWEEN ? AND ?",
        (customer_id, start, end),
    )
    credited = _sum(
        db,
        "SELECT SUM(cn.amount_cents) AS total FROM credit_notes cn"
        " JOIN invoices i ON i.id = cn.invoice_id"
        " WHERE i.customer_id = ? AND cn.status = 'issued'"
        " AND substr(cn.created_at, 1, 10) BETWEEN ? AND ?",
        (customer_id, start, end),
    )
    deposits_applied = _sum(
        db,
        "SELECT SUM(a.amount_cents) AS total FROM deposit_applications a"
        " JOIN deposits d ON d.id = a.deposit_id"
        " WHERE d.customer_id = ? AND a.kind = 'applied'"
        " AND a.applied_on BETWEEN ? AND ?",
        (customer_id, start, end),
    )
    opening = invoiced_before - paid_before - credited_before
    return {
        "opening_cents": opening,
        "invoiced_cents": invoiced,
        "paid_cents": paid,
        "credited_cents": credited,
        "deposits_applied_cents": deposits_applied,
        "closing_cents": opening + invoiced - paid - credited,
    }


@mutation
def generate_statement_run(
    db: Database, actor: str, code: str, period_start: str, period_end: str
) -> Row:
    code = v.require_code(code, "statement run code")
    ensure_new_code(db, "statement_runs", code, "statement run code")
    start, end = v.parse_period(period_start, period_end)
    cursor = db.execute(
        "INSERT INTO statement_runs (code, period_start, period_end, created_at)"
        " VALUES (?, ?, ?, ?)",
        (code, start.isoformat(), end.isoformat(), utc_now()),
    )
    run_id = int(cursor.lastrowid or 0)
    customers = db.query("SELECT id, code FROM customers ORDER BY code")
    generated = 0
    for customer in customers:
        figures = _customer_figures(db, int(customer["id"]), start.isoformat(), end.isoformat())
        if not any(figures.values()):
            continue
        db.execute(
            "INSERT INTO statements (run_id, customer_id, opening_cents, invoiced_cents,"
            " paid_cents, credited_cents, deposits_applied_cents, closing_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                customer["id"],
                figures["opening_cents"],
                figures["invoiced_cents"],
                figures["paid_cents"],
                figures["credited_cents"],
                figures["deposits_applied_cents"],
                figures["closing_cents"],
            ),
        )
        generated += 1
    db.audit(actor, "statement.run_generate", "statement_run", run_id, {"statements": generated})
    return {**get_statement_run(db, code), "statements_generated": generated}


def get_statement_run(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT r.*, (SELECT COUNT(*) FROM statements s WHERE s.run_id = r.id) AS statements,"
        " (SELECT COALESCE(SUM(closing_cents), 0) FROM statements s WHERE s.run_id = r.id)"
        " AS total_closing_cents FROM statement_runs r WHERE r.code = ?",
        code,
        "statement run",
        "statement run code",
    )


def list_statement_runs(db: Database, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT r.*, (SELECT COUNT(*) FROM statements s WHERE s.run_id = r.id) AS statements"
        " FROM statement_runs r ORDER BY r.period_start DESC, r.code LIMIT ?",
        (limit,),
    )


def list_statements(db: Database, run_code: str) -> list[Row]:
    run = get_statement_run(db, run_code)
    return db.query(
        "SELECT s.*, cu.code AS customer_code FROM statements s"
        " JOIN customers cu ON cu.id = s.customer_id WHERE s.run_id = ?"
        " ORDER BY cu.code",
        (run["id"],),
    )


def customer_statement(db: Database, run_code: str, customer_code: str) -> Row:
    run = get_statement_run(db, run_code)
    customer = get_customer(db, customer_code)
    row = db.query_one(
        "SELECT * FROM statements WHERE run_id = ? AND customer_id = ?",
        (run["id"], customer["id"]),
    )
    if row is None:
        raise ConflictError(f"no statement for {customer_code} in run {run_code}")
    invoices = db.query(
        "SELECT code, issued_on, due_on, total_cents, status FROM invoices"
        " WHERE customer_id = ? AND issued_on BETWEEN ? AND ? AND status != 'void'"
        " ORDER BY issued_on, code",
        (customer["id"], run["period_start"], run["period_end"]),
    )
    payments = db.query(
        "SELECT i.code AS invoice_code, p.amount_cents, p.method, p.paid_on"
        " FROM payments p JOIN invoices i ON i.id = p.invoice_id"
        " WHERE i.customer_id = ? AND p.paid_on BETWEEN ? AND ? ORDER BY p.paid_on",
        (customer["id"], run["period_start"], run["period_end"]),
    )
    return {
        **row,
        "run_code": run_code,
        "customer_code": customer_code,
        "period_start": run["period_start"],
        "period_end": run["period_end"],
        "invoices": invoices,
        "payments": payments,
    }


@mutation
def send_statement_run(db: Database, actor: str, code: str) -> Row:
    run = get_statement_run(db, code)
    if run["status"] != "generated":
        raise StateError(f"statement run {code} is {run['status']}; only generated runs send")
    db.execute("UPDATE statement_runs SET status = 'sent' WHERE id = ?", (run["id"],))
    db.execute("UPDATE statements SET status = 'sent' WHERE run_id = ?", (run["id"],))
    db.audit(actor, "statement.run_send", "statement_run", int(run["id"]), {})
    return get_statement_run(db, code)
