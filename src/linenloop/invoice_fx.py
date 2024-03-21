"""Multi-currency invoicing preparation: derived amounts, revaluation.

Assigning a currency to an invoice derives the foreign subtotal, tax,
total and balance from the USD ledger amounts at the rate in force
on a stated date, and stores the snapshot. The invoice itself is not
touched: USD remains what is owed, collected and journalled, and the
foreign figures are the presentation the customer would see.

Rounding identity, stated once: the foreign total and foreign tax
are each converted from their USD amounts (half-up, once); the
foreign subtotal is total less tax, so subtotal + tax = total holds
exactly in the foreign currency even when independent conversion of
the subtotal would differ by a minor unit. The balance converts from
the USD balance at assignment; later payments make the snapshot
stale, which the revaluation report flags instead of hiding.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.billing import get_invoice
from linenloop.currencies import rate_fraction, rate_on, require_active_currency
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.finance2_common import (
    format_minor,
    minor_to_usd_cents,
    usd_cents_to_minor,
)
from linenloop.records import list_select

_SELECT = (
    "SELECT fx.*, inv.code AS invoice_code, inv.status AS invoice_status,"
    " inv.total_cents AS current_total_cents,"
    " inv.total_cents"
    " - COALESCE((SELECT SUM(amount_cents) FROM payments p WHERE p.invoice_id = inv.id), 0)"
    " - COALESCE((SELECT SUM(amount_cents) FROM credit_notes cn"
    "     WHERE cn.invoice_id = inv.id AND cn.status = 'issued'), 0)"
    " AS current_balance_cents FROM invoice_fx_amounts fx"
    " JOIN invoices inv ON inv.id = fx.invoice_id"
)
_ASSIGNABLE = ("draft", "issued", "overdue")


def _present(row: Row) -> Row:
    exponent = int(row["minor_exponent"])
    for field in ("subtotal", "tax", "total", "balance"):
        row[f"foreign_{field}_amount"] = format_minor(int(row[f"foreign_{field}_minor"]), exponent)
    row["stale"] = int(row["current_balance_cents"]) != int(row["usd_balance_cents"])
    return row


@mutation
def assign_invoice_currency(
    db: Database, actor: str, invoice_code: str, currency_code: str, as_of: str
) -> Row:
    """Derive and store an invoice's foreign-currency presentation."""
    day = v.parse_date(as_of, "as-of date")
    invoice = get_invoice(db, invoice_code)
    if invoice["status"] not in _ASSIGNABLE:
        raise StateError(
            f"invoice {invoice_code} is {invoice['status']}; currency preparation"
            " needs a draft, issued or overdue invoice"
        )
    currency = require_active_currency(db, currency_code)
    existing = db.query_one(
        "SELECT currency_code FROM invoice_fx_amounts WHERE invoice_id = ?",
        (invoice["id"],),
    )
    if existing:
        raise ConflictError(
            f"invoice {invoice_code} already carries {existing['currency_code']}"
            " preparation amounts; the snapshot is immutable"
        )
    rate = rate_on(db, str(currency["code"]), day.isoformat())
    fraction = rate_fraction(rate)
    exponent = int(currency["minor_exponent"])
    foreign_total = usd_cents_to_minor(int(invoice["total_cents"]), fraction, exponent)
    foreign_tax = usd_cents_to_minor(int(invoice["tax_cents"]), fraction, exponent)
    foreign_balance = usd_cents_to_minor(int(invoice["balance_cents"]), fraction, exponent)
    cursor = db.execute(
        "INSERT INTO invoice_fx_amounts (invoice_id, currency_code, minor_exponent,"
        " rate_numerator, rate_denominator, rate_text, rate_effective_on, as_of,"
        " usd_subtotal_cents, usd_tax_cents, usd_total_cents, usd_balance_cents,"
        " foreign_subtotal_minor, foreign_tax_minor, foreign_total_minor,"
        " foreign_balance_minor, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            invoice["id"],
            currency["code"],
            exponent,
            fraction.numerator,
            fraction.denominator,
            rate["rate"],
            rate["effective_on"],
            day.isoformat(),
            int(invoice["subtotal_cents"]),
            int(invoice["tax_cents"]),
            int(invoice["total_cents"]),
            int(invoice["balance_cents"]),
            foreign_total - foreign_tax,
            foreign_tax,
            foreign_total,
            foreign_balance,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "invoice_fx.assign",
        "invoice_fx_amount",
        int(cursor.lastrowid or 0),
        {"invoice": invoice_code, "currency": currency["code"], "rate": rate["rate"]},
    )
    return get_invoice_fx(db, invoice_code)


def get_invoice_fx(db: Database, invoice_code: str) -> Row:
    invoice = get_invoice(db, invoice_code)
    row = db.query_one(_SELECT + " WHERE fx.invoice_id = ?", (invoice["id"],))
    if row is None:
        raise NotFoundError(f"invoice {invoice_code} has no currency preparation amounts")
    return _present(row)


def list_invoice_fx(db: Database, currency_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    rows = list_select(db, _SELECT, "inv.code", limit, ("fx.currency_code", currency_code))
    return [_present(row) for row in rows]


def revaluation_report(db: Database, as_of: str) -> dict[str, Any]:
    """What open foreign balances are worth in USD at today's rates.

    Each prepared balance is converted back at the rate in force on
    ``as_of`` and compared with the USD balance it was derived from:
    the difference is the unrealised gain or loss preparation would
    crystallise. It is a report, not a journal -- the USD ledger is
    unchanged, and invoices whose balance has moved since assignment
    are flagged stale rather than revalued on a fiction.
    """
    day = v.parse_date(as_of, "as-of date")
    rows = list_invoice_fx(db, limit=10000)
    lines: list[dict[str, Any]] = []
    totals: dict[str, dict[str, int]] = {}
    for row in rows:
        if row["invoice_status"] not in ("issued", "overdue"):
            continue
        rate = rate_on(db, str(row["currency_code"]), day.isoformat())
        revalued = minor_to_usd_cents(
            int(row["foreign_balance_minor"]),
            rate_fraction(rate),
            int(row["minor_exponent"]),
        )
        gain = revalued - int(row["usd_balance_cents"])
        lines.append(
            {
                "invoice_code": row["invoice_code"],
                "currency_code": row["currency_code"],
                "foreign_balance_minor": int(row["foreign_balance_minor"]),
                "foreign_balance_amount": row["foreign_balance_amount"],
                "assigned_rate": row["rate_text"],
                "current_rate": rate["rate"],
                "usd_balance_cents": int(row["usd_balance_cents"]),
                "revalued_usd_cents": revalued,
                "gain_loss_cents": gain,
                "stale": bool(row["stale"]),
            }
        )
        bucket = totals.setdefault(
            str(row["currency_code"]),
            {
                "usd_balance_cents": 0,
                "revalued_usd_cents": 0,
                "gain_loss_cents": 0,
                "invoices": 0,
            },
        )
        bucket["usd_balance_cents"] += int(row["usd_balance_cents"])
        bucket["revalued_usd_cents"] += revalued
        bucket["gain_loss_cents"] += gain
        bucket["invoices"] += 1
    return {
        "as_of": day.isoformat(),
        "lines": lines,
        "by_currency": dict(sorted(totals.items())),
        "total_gain_loss_cents": sum(line["gain_loss_cents"] for line in lines),
        "stale_invoices": [line["invoice_code"] for line in lines if line["stale"]],
    }
