"""Subcontractor carriers: overflow work bought by the drop, kilo or km.

Rates are scoped to a delivery zone or a territory and effective-dated,
because carrier pricing is renegotiated seasonally and a quote must
resolve the rate in force on the day of work, not today's rate.
Overlapping rates for the same scope and kind are refused for the same
reason zone bands may not overlap: two answers to "what does this
cost" means the invoice decides. Assignments carry quoted and actual
amounts through completion, invoicing and payment so settlement can
show variance and what is still unpaid.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_coded,
    record_status_change,
)
from linenloop.territories import get_territory
from linenloop.zones import require_zone

CARRIER_STATUSES = ("active", "paused", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "retired"),
    "paused": ("active", "retired"),
    "retired": (),
}
SCOPE_KINDS = ("zone", "territory")
RATE_KINDS = ("per_drop", "per_kg", "per_km")
_OPEN_END = "9999-12-31"


@mutation
def add_carrier(
    db: Database,
    actor: str,
    code: str,
    name: str,
    contact_email: str = "",
    phone: str = "",
    payment_terms_days: int = 30,
) -> Row:
    code = v.require_code(code, "carrier code")
    v.require_int(payment_terms_days, "payment terms days", 0, 365)
    ensure_new_code(db, "carriers", code, "carrier")
    cursor = db.execute(
        "INSERT INTO carriers (code, name, contact_email, phone, payment_terms_days,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.require_email(contact_email, "contact email"),
            v.optional_text(phone, "phone", 50),
            payment_terms_days,
            utc_now(),
        ),
    )
    carrier_id = int(cursor.lastrowid or 0)
    db.audit(actor, "carrier.add", "carrier", carrier_id, {"code": code})
    return get_carrier(db, code)


def get_carrier(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, "SELECT * FROM carriers WHERE code = ?", code, "carrier", "carrier code"
    )


def list_carriers(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, CARRIER_STATUSES)
    return list_coded(db, "carriers", limit, ("status", status))


@mutation
def set_carrier_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, CARRIER_STATUSES, "status")
    carrier = get_carrier(db, code)
    check_transition(str(carrier["status"]), status, _TRANSITIONS, "carrier", code)
    if status == "retired":
        open_rows = db.query_one(
            "SELECT COUNT(*) AS n FROM carrier_assignments WHERE carrier_id = ?"
            " AND status IN ('assigned', 'completed', 'invoiced')",
            (carrier["id"],),
        )
        if open_rows and int(open_rows["n"]) > 0:
            raise ConflictError(
                f"carrier {code} has {open_rows['n']} open assignment(s);"
                " settle them before retiring it"
            )
    record_status_change(db, actor, "carriers", "carrier", code, carrier, status)
    return get_carrier(db, code)


def _check_scope(db: Database, scope_kind: str, scope_code: str) -> str:
    scope_kind = v.require_choice(scope_kind, SCOPE_KINDS, "scope kind")
    if scope_kind == "zone":
        require_zone(db, scope_code)
    else:
        territory = get_territory(db, scope_code)
        if territory["status"] == "retired":
            raise StateError(f"territory {scope_code} is retired")
    return scope_kind


@mutation
def add_rate(
    db: Database,
    actor: str,
    carrier_code: str,
    scope_kind: str,
    scope_code: str,
    kind: str,
    rate_cents: int,
    effective_from: str,
    effective_to: str | None = None,
) -> Row:
    kind = v.require_choice(kind, RATE_KINDS, "rate kind")
    scope_kind = _check_scope(db, scope_kind, scope_code)
    scope_code = v.require_code(scope_code, "scope code")
    v.require_int(rate_cents, "rate", 1, 10_000_000)
    start = v.parse_date(effective_from, "effective from")
    end = v.parse_date(effective_to, "effective to") if effective_to else None
    if end is not None and end < start:
        raise ValidationError("effective to must not be before effective from")
    carrier = get_carrier(db, carrier_code)
    clash = db.query_one(
        "SELECT id, effective_from, effective_to FROM carrier_rates"
        " WHERE carrier_id = ? AND scope_kind = ? AND scope_code = ? AND kind = ?"
        " AND effective_from <= ? AND ? <= COALESCE(effective_to, ?)"
        " ORDER BY effective_from LIMIT 1",
        (
            carrier["id"],
            scope_kind,
            scope_code,
            kind,
            (end or v.parse_date(_OPEN_END)).isoformat(),
            start.isoformat(),
            _OPEN_END,
        ),
    )
    if clash is not None:
        raise ConflictError(
            f"carrier {carrier_code} already has a {kind} rate for"
            f" {scope_kind} {scope_code} from {clash['effective_from']}"
            f" to {clash['effective_to'] or 'open'} overlapping this one"
        )
    cursor = db.execute(
        "INSERT INTO carrier_rates (carrier_id, scope_kind, scope_code, kind,"
        " rate_cents, effective_from, effective_to, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            carrier["id"],
            scope_kind,
            scope_code,
            kind,
            rate_cents,
            start.isoformat(),
            end.isoformat() if end else None,
            utc_now(),
        ),
    )
    rate_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "carrier.rate",
        "carrier_rate",
        rate_id,
        {"carrier": carrier_code, "scope": scope_code, "kind": kind},
    )
    return get_rate(db, rate_id)


def get_rate(db: Database, rate_id: int) -> Row:
    row = db.query_one(
        "SELECT r.*, c.code AS carrier_code FROM carrier_rates r"
        " JOIN carriers c ON c.id = r.carrier_id WHERE r.id = ?",
        (rate_id,),
    )
    if row is None:
        raise NotFoundError(f"no such carrier rate: {rate_id}")
    return row


def list_rates(db: Database, carrier_code: str) -> list[Row]:
    carrier = get_carrier(db, carrier_code)
    return db.query(
        "SELECT r.*, c.code AS carrier_code FROM carrier_rates r"
        " JOIN carriers c ON c.id = r.carrier_id WHERE r.carrier_id = ?"
        " ORDER BY r.scope_kind, r.scope_code, r.kind, r.effective_from",
        (carrier["id"],),
    )


def quote(
    db: Database,
    carrier_code: str,
    scope_kind: str,
    scope_code: str,
    kind: str,
    quantity: int,
    on: str,
) -> dict[str, Any]:
    """Price work from the rate in force on a date.

    ``quantity`` is drops for ``per_drop``, grams for ``per_kg`` and
    milli-kilometres for ``per_km`` -- the units the rest of the
    system already counts in. Fractional cents round up: the carrier
    will not round in our favour, so the quote must not either.
    """
    kind = v.require_choice(kind, RATE_KINDS, "rate kind")
    scope_kind = _check_scope(db, scope_kind, scope_code)
    v.require_int(quantity, "quantity", 1, 1_000_000_000)
    day = v.parse_date(on, "quote date")
    carrier = get_carrier(db, carrier_code)
    rate = db.query_one(
        "SELECT * FROM carrier_rates WHERE carrier_id = ? AND scope_kind = ?"
        " AND scope_code = ? AND kind = ? AND effective_from <= ?"
        " AND ? <= COALESCE(effective_to, ?) ORDER BY effective_from DESC LIMIT 1",
        (carrier["id"], scope_kind, scope_code, kind, day.isoformat(), day.isoformat(), _OPEN_END),
    )
    if rate is None:
        raise NotFoundError(
            f"carrier {carrier_code} has no {kind} rate for {scope_kind}"
            f" {scope_code} on {day.isoformat()}"
        )
    rate_cents = int(rate["rate_cents"])
    amount = rate_cents * quantity if kind == "per_drop" else -(-rate_cents * quantity // 1000)
    return {
        "carrier_code": carrier_code,
        "scope_kind": scope_kind,
        "scope_code": scope_code,
        "kind": kind,
        "quantity": quantity,
        "on": day.isoformat(),
        "rate_cents": rate_cents,
        "amount_cents": amount,
        "effective_from": rate["effective_from"],
        "effective_to": rate["effective_to"],
    }
