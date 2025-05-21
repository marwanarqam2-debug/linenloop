"""Till sessions: open, movements, close, exact reconciliation.

One till session per store at a time. Expected cash is stated
exactly: opening float, plus cash cycle sales and cash order
payments, minus cash refunds paid from the till, plus float in,
minus float out, payouts and safe drops. Closing counts the
drawer against that figure to the cent; any variance needs a
reason and stays on the record. Card and app money never enters
expected cash.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.retail_common import (
    TILL_MOVEMENT_KINDS,
    audit,
    create_row,
    get_row,
    insert_child_row,
    parse_day,
    require_cents,
    stamp,
)
from linenloop.retail_stores import require_active_store

_TILL_SELECT = (
    "SELECT x.*, s.code AS store_code FROM retail_till_sessions x"
    " JOIN retail_stores s ON s.id = x.store_id"
)


def get_till(db: Database, code: str) -> Row:
    return get_row(db, _TILL_SELECT, code, "till session")


def _sum(db: Database, sql: str, till_id: int) -> int:
    row = db.query_one(sql, (till_id,))
    return int(row["total"]) if row and row["total"] is not None else 0


def till_breakdown(db: Database, till: Row) -> dict[str, int]:
    """Every cent that should be in the drawer, by source."""
    till_id = int(till["id"])
    parts = {
        "opening_float_cents": int(till["opening_float_cents"]),
        "cash_cycle_sales_cents": _sum(
            db,
            "SELECT SUM(amount_cents) AS total FROM retail_cycle_sales"
            " WHERE till_session_id = ? AND tender = 'cash'",
            till_id,
        ),
        "cash_order_payments_cents": _sum(
            db,
            "SELECT SUM(amount_cents) AS total FROM retail_order_payments"
            " WHERE till_session_id = ? AND tender = 'cash'",
            till_id,
        ),
        "cash_refunds_cents": _sum(
            db,
            "SELECT SUM(amount_cents) AS total FROM retail_refunds"
            " WHERE pay_till_session_id = ? AND status = 'paid'"
            " AND pay_tender = 'cash'",
            till_id,
        ),
        "float_in_cents": _movement(db, till_id, "float_in"),
        "float_out_cents": _movement(db, till_id, "float_out"),
        "payouts_cents": _movement(db, till_id, "payout"),
        "drops_cents": _movement(db, till_id, "drop"),
    }
    parts["expected_cash_cents"] = (
        parts["opening_float_cents"]
        + parts["cash_cycle_sales_cents"]
        + parts["cash_order_payments_cents"]
        - parts["cash_refunds_cents"]
        + parts["float_in_cents"]
        - parts["float_out_cents"]
        - parts["payouts_cents"]
        - parts["drops_cents"]
    )
    return parts


def _movement(db: Database, till_id: int, kind: str) -> int:
    row = db.query_one(
        "SELECT SUM(amount_cents) AS total FROM retail_till_movements"
        " WHERE till_session_id = ? AND kind = ?",
        (till_id, kind),
    )
    return int(row["total"]) if row and row["total"] is not None else 0


def require_open_till(db: Database, code: str, store_id: int) -> Row:
    till = get_till(db, code)
    if till["status"] != "open":
        raise StateError(f"till session {code} is {till['status']}; money needs an open till")
    if int(till["store_id"]) != store_id:
        raise ValidationError(f"till session {code} belongs to another store")
    return till


@mutation
def open_till(
    db: Database, actor: str, code: str, store_code: str, opened_on: str, float_cents: int
) -> dict[str, object]:
    """Open the store's till with a counted opening float."""
    code = v.require_code(code, "till session code")
    store = require_active_store(db, store_code)
    parse_day(opened_on, "opened on")
    already = db.query_one(
        "SELECT code FROM retail_till_sessions WHERE store_id = ? AND status = 'open'",
        (store["id"],),
    )
    if already:
        raise ConflictError(f"store {store_code} already has open till session {already['code']}")
    create_row(
        db,
        actor,
        "retail_till_sessions",
        "retail_till_session",
        "till session",
        {
            "code": code,
            "store_id": store["id"],
            "opened_on": opened_on.strip(),
            "opening_float_cents": require_cents(float_cents, "opening float", 0),
            "status": "open",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "store": store_code},
    )
    return till_statement(db, code)


def till_statement(db: Database, code: str) -> dict[str, object]:
    """Expected cash by source, counted cash and variance if closed."""
    till = get_till(db, code)
    parts = till_breakdown(db, till)
    counted = till["counted_cash_cents"]
    variance = till["variance_cents"]
    return {
        **till,
        **parts,
        "counted_cash_cents": counted,
        "variance_cents": variance,
        "reconciled": till["status"] == "closed"
        and variance == 0
        and till["expected_cash_cents"] == parts["expected_cash_cents"],
        "has_variance": variance is not None and int(variance) != 0,
    }


@mutation
def till_movement(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    amount_cents: int,
    on_date: str,
    reference: str,
    reason: str = "",
) -> dict[str, object]:
    """Record a payout, safe drop or float move against an open till."""
    till = get_till(db, code)
    if till["status"] != "open":
        raise StateError(f"till session {code} is {till['status']}; movements need it open")
    kind = v.require_choice(kind, TILL_MOVEMENT_KINDS, "movement kind")
    amount = require_cents(amount_cents, "amount", 1)
    parse_day(on_date, "on")
    if kind in ("payout", "drop", "float_out"):
        expected = till_breakdown(db, till)["expected_cash_cents"]
        if amount > expected:
            raise ValidationError(
                f"{kind} of {amount} cents exceeds the {expected} cents expected in till {code}"
            )
    insert_child_row(
        db,
        "retail_till_movements",
        {
            "till_session_id": till["id"],
            "kind": kind,
            "amount_cents": amount,
            "on_date": on_date.strip(),
            "reference": v.require_text(reference, "reference", 100),
            "reason": v.optional_text(reason, "reason", 500),
            "actor": actor,
            "created_at": stamp(),
        },
    )
    audit(
        db,
        actor,
        f"retail_till.{kind}",
        "retail_till_session",
        int(till["id"]),
        {"code": code, "amount_cents": amount, "reference": reference.strip()},
    )
    return till_statement(db, code)


@mutation
def close_till(
    db: Database,
    actor: str,
    code: str,
    counted_cash_cents: int,
    closed_on: str,
    variance_reason: str = "",
) -> dict[str, object]:
    """Count the drawer and close; variance needs a stated reason."""
    till = get_till(db, code)
    if till["status"] != "open":
        raise StateError(f"till session {code} is already {till['status']}")
    counted = require_cents(counted_cash_cents, "counted cash", 0)
    parse_day(closed_on, "closed on")
    if closed_on.strip() < str(till["opened_on"]):
        raise ValidationError("a till cannot close before it opened")
    expected = till_breakdown(db, till)["expected_cash_cents"]
    variance = counted - expected
    if variance != 0 and not variance_reason.strip():
        raise ValidationError(
            f"till {code} is {variance} cents from expected; a variance reason is required"
        )
    db.execute(
        "UPDATE retail_till_sessions SET status = 'closed', counted_cash_cents = ?,"
        " expected_cash_cents = ?, variance_cents = ?, variance_reason = ?,"
        " closed_on = ?, closed_by = ? WHERE id = ?",
        (
            counted,
            expected,
            variance,
            v.optional_text(variance_reason, "variance reason", 500),
            closed_on.strip(),
            actor,
            till["id"],
        ),
    )
    audit(
        db,
        actor,
        "retail_till.close",
        "retail_till_session",
        int(till["id"]),
        {"code": code, "expected_cash_cents": expected, "variance_cents": variance},
    )
    return till_statement(db, code)
