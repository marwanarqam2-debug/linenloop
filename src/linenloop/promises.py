"""Promises to pay: recorded commitments and broken-promise handling.

A promise is a dated commitment against one invoice's balance, with
the balance at promise time snapshotted so "did they pay what they
promised" is arithmetic, not recollection: the promise is kept when
the balance has fallen by at least the promised amount, broken when
the promised date (plus any stated grace) passes without that fall.
A broken promise has consequences in the open: dunning advances at
least one step for that invoice, and a new promise after a broken
one needs an explicit override reason -- the second promise is a
decision, not a reset button.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from linenloop import validation as v
from linenloop.billing import get_invoice
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.finance2_common import require_cents
from linenloop.records import ensure_new_code, fetch_by_code, list_select

PROMISE_STATUSES = ("active", "kept", "broken", "cancelled")
PROMISE_CHANNELS = ("phone", "email", "letter", "portal", "in_person", "other")
_SELECT = (
    "SELECT pp.*, inv.code AS invoice_code, cu.code AS customer_code"
    " FROM payment_promises pp JOIN invoices inv ON inv.id = pp.invoice_id"
    " JOIN customers cu ON cu.id = inv.customer_id"
)


def _present(db: Database, row: Row) -> Row:
    invoice = get_invoice(db, str(row["invoice_code"]))
    paid_since = int(row["balance_at_promise_cents"]) - int(invoice["balance_cents"])
    row["current_balance_cents"] = int(invoice["balance_cents"])
    row["balance_reduction_cents"] = paid_since
    row["remaining_promised_cents"] = max(0, int(row["amount_cents"]) - paid_since)
    return row


@mutation
def record_promise(
    db: Database,
    actor: str,
    code: str,
    invoice_code: str,
    amount_cents: int,
    promised_on: str,
    grace_days: int,
    channel: str,
    contact: str = "",
    override_reason: str = "",
) -> Row:
    code = v.require_code(code)
    amount = require_cents(amount_cents, "promised amount", minimum=1)
    promised = v.parse_date(promised_on, "promised date")
    v.require_int(grace_days, "grace days", 0, 60)
    channel = v.require_choice(channel, PROMISE_CHANNELS, "channel")
    invoice = get_invoice(db, invoice_code)
    if invoice["status"] not in ("issued", "overdue"):
        raise StateError(
            f"invoice {invoice_code} is {invoice['status']}; promises need an open invoice"
        )
    if amount > int(invoice["balance_cents"]):
        raise ConflictError(
            f"promise of {amount} exceeds the {invoice['balance_cents']}"
            f" cent balance on {invoice_code}"
        )
    active = db.query_one(
        "SELECT code FROM payment_promises WHERE invoice_id = ? AND status = 'active'",
        (invoice["id"],),
    )
    if active:
        raise ConflictError(f"invoice {invoice_code} already has active promise {active['code']}")
    broken = db.query_one(
        "SELECT COUNT(*) AS n FROM payment_promises WHERE invoice_id = ? AND status = 'broken'",
        (invoice["id"],),
    )
    if broken and int(broken["n"]) > 0 and not override_reason.strip():
        raise ConflictError(
            f"invoice {invoice_code} has {broken['n']} broken promise(s);"
            " a new promise needs an override reason"
        )
    ensure_new_code(db, "payment_promises", code, "payment promise")
    cursor = db.execute(
        "INSERT INTO payment_promises (code, invoice_id, amount_cents,"
        " balance_at_promise_cents, promised_on, grace_days, channel, contact,"
        " override_reason, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            invoice["id"],
            amount,
            int(invoice["balance_cents"]),
            promised.isoformat(),
            grace_days,
            channel,
            v.optional_text(contact, "contact", 100),
            v.optional_text(override_reason, "override reason"),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "promise.record",
        "payment_promise",
        int(cursor.lastrowid or 0),
        {"code": code, "invoice": invoice_code, "amount_cents": amount},
    )
    return get_promise(db, code)


def get_promise(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE pp.code = ?", code, "payment promise")
    return _present(db, row)


def list_promises(
    db: Database,
    status: str | None = None,
    invoice_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    checked = v.check_listing(limit, status, PROMISE_STATUSES)
    rows = list_select(
        db,
        _SELECT,
        "pp.promised_on, pp.code",
        limit,
        ("pp.status", checked),
        ("inv.code", invoice_code),
    )
    return [_present(db, row) for row in rows]


@mutation
def cancel_promise(db: Database, actor: str, code: str, reason: str) -> Row:
    promise = get_promise(db, code)
    if promise["status"] != "active":
        raise StateError(f"payment promise {code} is {promise['status']}, not active")
    db.execute(
        "UPDATE payment_promises SET status = 'cancelled', cancel_reason = ? WHERE id = ?",
        (v.require_text(reason, "reason"), promise["id"]),
    )
    db.audit(actor, "promise.cancel", "payment_promise", int(promise["id"]), {"code": code})
    return get_promise(db, code)


@mutation
def evaluate_promises(db: Database, actor: str, as_of: str) -> dict[str, Any]:
    """Settle every active promise against the balance as of a date.

    Kept is checked first and at any date -- paying early and in
    full is kept, not "not yet due". Broken needs the promised date
    plus grace to have passed. Anything else stays active and is
    reported as still open, with the exact shortfall.
    """
    day = v.parse_date(as_of, "as-of date")
    rows = list_promises(db, status="active", limit=10000)
    kept: list[Row] = []
    broken: list[Row] = []
    still_open: list[Row] = []
    for row in rows:
        reduction = int(row["balance_reduction_cents"])
        due = v.parse_date(str(row["promised_on"]), "promised date") + timedelta(
            days=int(row["grace_days"])
        )
        if reduction >= int(row["amount_cents"]):
            outcome = "kept"
        elif day > due:
            outcome = "broken"
        else:
            still_open.append(row)
            continue
        db.execute(
            "UPDATE payment_promises SET status = ?, evaluated_on = ?, broken_on = ? WHERE id = ?",
            (
                outcome,
                day.isoformat(),
                day.isoformat() if outcome == "broken" else None,
                row["id"],
            ),
        )
        db.audit(
            actor,
            f"promise.{outcome}",
            "payment_promise",
            int(row["id"]),
            {
                "code": row["code"],
                "invoice": row["invoice_code"],
                "promised_cents": int(row["amount_cents"]),
                "reduction_cents": reduction,
            },
        )
        (kept if outcome == "kept" else broken).append(get_promise(db, str(row["code"])))
    return {
        "as_of": day.isoformat(),
        "kept": kept,
        "broken": broken,
        "still_open": still_open,
        "broken_total_cents": sum(int(r["remaining_promised_cents"]) for r in broken),
    }


def active_promise_for(db: Database, invoice_id: int) -> Row | None:
    return db.query_one(
        "SELECT * FROM payment_promises WHERE invoice_id = ? AND status = 'active'",
        (invoice_id,),
    )


def broken_since(db: Database, invoice_id: int, after_step_on: str | None) -> bool:
    """Whether a promise broke after the invoice's last dunning step."""
    if after_step_on is None:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM payment_promises WHERE invoice_id = ? AND status = 'broken'",
            (invoice_id,),
        )
    else:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM payment_promises WHERE invoice_id = ?"
            " AND status = 'broken' AND broken_on > ?",
            (invoice_id, after_step_on),
        )
    return bool(row and int(row["n"]) > 0)


def promise_summary(db: Database, as_of: str) -> dict[str, Any]:
    """Promise outcomes by status, with the broken shortfall totalled."""
    v.parse_date(as_of, "as-of date")
    rows = db.query(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(amount_cents), 0) AS total"
        " FROM payment_promises GROUP BY status ORDER BY status"
    )
    by_status = {
        str(row["status"]): {"count": int(row["n"]), "amount_cents": int(row["total"])}
        for row in rows
    }
    total = sum(entry["count"] for entry in by_status.values())
    broken_count = by_status.get("broken", {}).get("count", 0)
    settled = broken_count + by_status.get("kept", {}).get("count", 0)
    return {
        "as_of": as_of,
        "by_status": by_status,
        "total": total,
        # Exact basis points, not a float percentage nobody can audit.
        "broken_rate_bps": (broken_count * 10000 // settled) if settled else None,
    }
