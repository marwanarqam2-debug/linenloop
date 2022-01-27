"""Customers: the hotels, hospitals and restaurants that rent linen."""

from __future__ import annotations

from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.validation import (
    optional_text,
    require_choice,
    require_code,
    require_email,
    require_int,
    require_text,
)

CUSTOMER_KINDS = ("hotel", "hospital", "restaurant", "spa", "care_home", "other")
CUSTOMER_STATUSES = ("active", "suspended", "closed")

# Closed customers are terminal: reopening one would resurrect contracts and
# balances that were settled at closure, so a returning customer is a new
# record linked by code history in the audit trail.
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}


def add_customer(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    email: str = "",
    phone: str = "",
    address: str = "",
    credit_limit_cents: int = 0,
    payment_terms_days: int = 30,
) -> Row:
    actor = require_actor(actor)
    code = require_code(code)
    with db.write():
        if db.query_one("SELECT id FROM customers WHERE code = ?", (code,)):
            raise ConflictError(f"customer code already exists: {code}")
        cursor = db.execute(
            "INSERT INTO customers (code, name, kind, email, phone, address,"
            " credit_limit_cents, payment_terms_days, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                require_text(name, "name"),
                require_choice(kind, CUSTOMER_KINDS, "kind"),
                require_email(email),
                optional_text(phone, "phone", 50),
                optional_text(address, "address"),
                require_int(credit_limit_cents, "credit limit", minimum=0),
                require_int(payment_terms_days, "payment terms days", 0, 365),
                utc_now(),
            ),
        )
        customer_id = int(cursor.lastrowid or 0)
        db.audit(actor, "customer.add", "customer", customer_id, {"code": code})
    return get_customer(db, code)


def get_customer(db: Database, code: str) -> Row:
    row = db.query_one("SELECT * FROM customers WHERE code = ?", (require_code(code),))
    if row is None:
        raise NotFoundError(f"no such customer: {code}")
    return row


def list_customers(
    db: Database, status: str | None = None, kind: str | None = None, limit: int = 500
) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT * FROM customers"
        " WHERE (? IS NULL OR status = ?) AND (? IS NULL OR kind = ?)"
        " ORDER BY code LIMIT ?",
        (status, status, kind, kind, limit),
    )


def set_customer_status(db: Database, actor: str, code: str, status: str) -> Row:
    actor = require_actor(actor)
    status = require_choice(status, CUSTOMER_STATUSES, "status")
    with db.write():
        customer = get_customer(db, code)
        current = str(customer["status"])
        if status == current:
            raise StateError(f"customer {code} is already {status}")
        if status not in _TRANSITIONS[current]:
            raise StateError(f"customer {code} cannot move from {current} to {status}")
        if status == "closed":
            open_invoices = db.query_one(
                "SELECT COUNT(*) AS n FROM invoices WHERE customer_id = ?"
                " AND status IN ('draft', 'issued', 'overdue')",
                (customer["id"],),
            )
            if open_invoices and int(open_invoices["n"]) > 0:
                raise ConflictError(
                    f"customer {code} has {open_invoices['n']} open invoice(s);"
                    " settle or void them before closing"
                )
        db.execute("UPDATE customers SET status = ? WHERE id = ?", (status, customer["id"]))
        db.audit(
            actor,
            "customer.status",
            "customer",
            int(customer["id"]),
            {"from": current, "to": status},
        )
    return get_customer(db, code)
