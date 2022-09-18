"""Accounting periods and the month-end close checklist.

A period is a calendar month. Closing runs a checklist -- every
required item must be signed off before the period can close, and
closing is a second-person act: whoever signed the last required item
cannot also close the month. A closed period can be reopened with a
reason; a locked period cannot, and both refuse back-dated posting
through :func:`require_open_for_date`, which journal posting,
depreciation and cash recording all consult.
"""

from __future__ import annotations

import calendar
from datetime import date

from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.validation import optional_text, parse_date, require_code, require_text

PERIOD_STATUSES = ("open", "closed", "locked")

# (key, label, required) seeded into every new period. The list is the
# close routine the runbook describes; operators may add their own
# items but cannot delete the seeded ones.
DEFAULT_CHECKLIST: tuple[tuple[str, str, bool], ...] = (
    ("invoices_issued", "All deliveries invoiced for the month", True),
    ("payments_allocated", "Customer payments allocated to invoices", True),
    ("supplier_invoices_matched", "Supplier invoices matched to orders", True),
    ("depreciation_posted", "Depreciation posted for the month", True),
    ("stock_counted", "Stock count reconciled to pools", True),
    ("journals_posted", "All draft journals posted or deleted", True),
    ("bank_reconciled", "Bank statement reconciled", False),
    ("service_credits_assessed", "Service credits assessed for the month", False),
)


def period_bounds(code: str) -> tuple[date, date]:
    """First and last day of a ``YYYY-MM`` period code."""
    code = require_code(code, "period")
    parts = code.split("-")
    if len(parts) != 2 or len(parts[0]) != 4 or len(parts[1]) != 2:
        raise ValidationError(f"period must be YYYY-MM: {code!r}")
    try:
        year, month = int(parts[0]), int(parts[1])
        last = calendar.monthrange(year, month)[1]
    except (ValueError, calendar.IllegalMonthError) as exc:
        raise ValidationError(f"period must be YYYY-MM: {code!r}") from exc
    return date(year, month, 1), date(year, month, last)


def period_code_for(on: date) -> str:
    return f"{on.year:04d}-{on.month:02d}"


@mutation
def create_period(db: Database, actor: str, code: str) -> Row:
    starts, ends = period_bounds(code)
    ensure_new_code(db, "accounting_periods", code, "period")
    cursor = db.execute(
        "INSERT INTO accounting_periods (code, starts_on, ends_on, created_at) VALUES (?, ?, ?, ?)",
        (code, starts.isoformat(), ends.isoformat(), utc_now()),
    )
    period_id = int(cursor.lastrowid or 0)
    for key, label, required in DEFAULT_CHECKLIST:
        db.execute(
            "INSERT INTO close_checklist_items (period_id, item_key, label, required)"
            " VALUES (?, ?, ?, ?)",
            (period_id, key, label, 1 if required else 0),
        )
    db.audit(actor, "period.create", "accounting_period", period_id, {"code": code})
    return get_period(db, code)


def get_period(db: Database, code: str) -> Row:
    return fetch_by_code(db, "SELECT * FROM accounting_periods WHERE code = ?", code, "period")


def list_periods(db: Database, status: str | None = None) -> list[Row]:
    rows = db.query("SELECT * FROM accounting_periods ORDER BY code")
    if status is not None:
        rows = [row for row in rows if row["status"] == status]
    return rows


def checklist(db: Database, code: str) -> list[Row]:
    period = get_period(db, code)
    return db.query(
        "SELECT item_key, label, required, done_by, done_at, note"
        " FROM close_checklist_items WHERE period_id = ? ORDER BY id",
        (period["id"],),
    )


@mutation
def add_checklist_item(
    db: Database, actor: str, code: str, item_key: str, label: str, required: bool = False
) -> Row:
    period = get_period(db, code)
    if period["status"] != "open":
        raise StateError(f"period {code} is {period['status']}; checklist is frozen")
    item_key = require_code(item_key, "item key")
    label = require_text(label, "label")
    existing = db.query_one(
        "SELECT id FROM close_checklist_items WHERE period_id = ? AND item_key = ?",
        (period["id"], item_key),
    )
    if existing:
        raise ConflictError(f"checklist item already exists: {item_key}")
    db.execute(
        "INSERT INTO close_checklist_items (period_id, item_key, label, required)"
        " VALUES (?, ?, ?, ?)",
        (period["id"], item_key, label, 1 if required else 0),
    )
    db.audit(
        actor,
        "period.checklist_add",
        "accounting_period",
        int(period["id"]),
        {"code": code, "item": item_key},
    )
    return get_period(db, code)


@mutation
def complete_checklist_item(
    db: Database, actor: str, code: str, item_key: str, note: str = ""
) -> Row:
    period = get_period(db, code)
    if period["status"] != "open":
        raise StateError(f"period {code} is {period['status']}; checklist is frozen")
    item = db.query_one(
        "SELECT * FROM close_checklist_items WHERE period_id = ? AND item_key = ?",
        (period["id"], require_code(item_key, "item key")),
    )
    if item is None:
        raise ValidationError(f"no checklist item {item_key!r} on period {code}")
    if item["done_at"]:
        raise StateError(f"checklist item {item_key} already signed off by {item['done_by']}")
    db.execute(
        "UPDATE close_checklist_items SET done_by = ?, done_at = ?, note = ? WHERE id = ?",
        (actor, utc_now(), optional_text(note, "note"), item["id"]),
    )
    db.audit(
        actor,
        "period.checklist_done",
        "accounting_period",
        int(period["id"]),
        {"code": code, "item": item_key},
    )
    return get_period(db, code)


def outstanding_items(db: Database, code: str) -> list[Row]:
    """Required checklist items not yet signed off."""
    return [row for row in checklist(db, code) if row["required"] and not row["done_at"]]


@mutation
def close_period(db: Database, actor: str, code: str) -> Row:
    period = get_period(db, code)
    if period["status"] != "open":
        raise StateError(f"period {code} is already {period['status']}")
    outstanding = outstanding_items(db, code)
    if outstanding:
        keys = ", ".join(str(row["item_key"]) for row in outstanding)
        raise StateError(f"period {code} cannot close; outstanding: {keys}")
    signers = {str(row["done_by"]) for row in checklist(db, code) if row["required"]}
    if signers == {actor}:
        raise StateError("the person who signed every required item cannot close the period")
    db.execute(
        "UPDATE accounting_periods SET status = 'closed', closed_by = ?, closed_at = ?"
        " WHERE id = ?",
        (actor, utc_now(), period["id"]),
    )
    db.audit(actor, "period.close", "accounting_period", int(period["id"]), {"code": code})
    return get_period(db, code)


@mutation
def lock_period(db: Database, actor: str, code: str) -> Row:
    period = get_period(db, code)
    if period["status"] != "closed":
        raise StateError(f"period {code} must be closed before locking (is {period['status']})")
    db.execute("UPDATE accounting_periods SET status = 'locked' WHERE id = ?", (period["id"],))
    db.audit(actor, "period.lock", "accounting_period", int(period["id"]), {"code": code})
    return get_period(db, code)


@mutation
def reopen_period(db: Database, actor: str, code: str, reason: str) -> Row:
    period = get_period(db, code)
    if period["status"] == "locked":
        raise StateError(f"period {code} is locked and cannot be reopened")
    if period["status"] == "open":
        raise StateError(f"period {code} is already open")
    reason = require_text(reason, "reason")
    db.execute(
        "UPDATE accounting_periods SET status = 'open', closed_by = '', closed_at = NULL"
        " WHERE id = ?",
        (period["id"],),
    )
    db.audit(
        actor,
        "period.reopen",
        "accounting_period",
        int(period["id"]),
        {"code": code, "reason": reason},
    )
    return get_period(db, code)


def require_open_for_date(db: Database, on: str, action: str) -> None:
    """Refuse ``action`` dated inside a closed or locked period.

    Dates with no period row are allowed: periods are created as the
    finance team reaches them, and the lock only bites where a month
    has actually been closed.
    """
    day = parse_date(on, "date")
    row = db.query_one(
        "SELECT code, status FROM accounting_periods"
        " WHERE starts_on <= ? AND ends_on >= ? AND status <> 'open'",
        (day.isoformat(), day.isoformat()),
    )
    if row is not None:
        raise StateError(
            f"cannot {action} on {day.isoformat()}: period {row['code']} is {row['status']}"
        )
