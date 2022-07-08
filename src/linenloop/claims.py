"""Insurance and loss claims: from incident to settlement.

Linen disappears, a delivery van clips a loading bay, a customer's
guest is scalded by a faulty ironer feed. Claims link the commercial
recovery to the operational record (incident and/or delivery), track
the excess the business bears itself, and refuse settlement above the
claimed amount or closure without an outcome. Ageing and recovery
rates keep the insurer honest.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, optional_where

CLAIM_KINDS = ("loss", "damage", "liability", "business_interruption")
CLAIM_STATUSES = ("opened", "submitted", "assessing", "settled", "rejected", "withdrawn")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "opened": ("submitted", "withdrawn"),
    "submitted": ("assessing", "settled", "rejected", "withdrawn"),
    "assessing": ("settled", "rejected", "withdrawn"),
    "settled": (),
    "rejected": (),
    "withdrawn": (),
}

_SELECT = (
    "SELECT cl.*, cu.code AS customer_code, i.code AS incident_code,"
    " d.code AS delivery_code FROM claims cl"
    " JOIN customers cu ON cu.id = cl.customer_id"
    " LEFT JOIN incidents i ON i.id = cl.incident_id"
    " LEFT JOIN deliveries d ON d.id = cl.delivery_id"
)


@mutation
def open_claim(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    kind: str,
    claimed_cents: int,
    opened_on: str,
    description: str = "",
    excess_cents: int = 0,
    incident_code: str | None = None,
    delivery_code: str | None = None,
    insurer: str = "",
) -> Row:
    code = v.require_code(code, "claim code")
    ensure_new_code(db, "claims", code, "claim code")
    customer = get_customer(db, customer_code)
    kind = v.require_choice(kind, CLAIM_KINDS, "claim kind")
    v.require_int(claimed_cents, "claimed amount", 1, 100000000)
    v.require_int(excess_cents, "excess", 0, 100000000)
    if excess_cents > claimed_cents:
        raise ConflictError("the excess cannot exceed the amount claimed")
    opened = v.parse_date(opened_on, "opened date")
    incident_id = delivery_id = None
    if incident_code:
        row = db.query_one(
            "SELECT id FROM incidents WHERE code = ?",
            (v.require_code(incident_code, "incident code"),),
        )
        if row is None:
            raise ConflictError(f"no such incident: {incident_code}")
        incident_id = int(row["id"])
    if delivery_code:
        row = db.query_one(
            "SELECT id FROM deliveries WHERE code = ?",
            (v.require_code(delivery_code, "delivery code"),),
        )
        if row is None:
            raise ConflictError(f"no such delivery: {delivery_code}")
        delivery_id = int(row["id"])
    cursor = db.execute(
        "INSERT INTO claims (code, customer_id, incident_id, delivery_id, kind, description,"
        " claimed_cents, excess_cents, insurer, opened_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            incident_id,
            delivery_id,
            kind,
            v.optional_text(description, "description", 500),
            claimed_cents,
            excess_cents,
            v.optional_text(insurer, "insurer", 120),
            opened.isoformat(),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "claim.open",
        "claim",
        cursor.lastrowid,
        {"customer": customer_code, "kind": kind, "claimed_cents": claimed_cents},
    )
    return get_claim(db, code)


def get_claim(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE cl.code = ?", code, "claim", "claim code")
    row["net_recoverable_cents"] = max(0, int(row["claimed_cents"]) - int(row["excess_cents"]))
    row["shortfall_cents"] = int(row["claimed_cents"]) - int(row["settled_cents"])
    return row


def list_claims(
    db: Database, status: str | None = None, customer_code: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, CLAIM_STATUSES)
    where, params = optional_where(("cl.status", status), ("cu.code", customer_code))
    rows = db.query(
        f"{_SELECT}{where} ORDER BY cl.opened_on, cl.code LIMIT ?",
        (*params, limit),
    )
    for row in rows:
        row["net_recoverable_cents"] = max(0, int(row["claimed_cents"]) - int(row["excess_cents"]))
    return rows


@mutation
def submit_claim(db: Database, actor: str, code: str, insurer: str, insurer_reference: str) -> Row:
    claim = get_claim(db, code)
    check_transition(str(claim["status"]), "submitted", _TRANSITIONS, "claim", code)
    db.execute(
        "UPDATE claims SET status = 'submitted', insurer = ?, insurer_reference = ? WHERE id = ?",
        (
            v.require_text(insurer, "insurer"),
            v.require_text(insurer_reference, "reference"),
            claim["id"],
        ),
    )
    db.audit(
        actor,
        "claim.submit",
        "claim",
        int(claim["id"]),
        {"insurer": insurer, "reference": insurer_reference},
    )
    return get_claim(db, code)


@mutation
def set_claim_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, CLAIM_STATUSES, "status")
    if status in ("settled", "submitted"):
        raise StateError(f"use the dedicated command to move a claim to {status}")
    claim = get_claim(db, code)
    check_transition(str(claim["status"]), status, _TRANSITIONS, "claim", code)
    closed = date.today().isoformat() if status in ("rejected", "withdrawn") else None
    db.execute(
        "UPDATE claims SET status = ?, closed_on = ? WHERE id = ?", (status, closed, claim["id"])
    )
    db.audit(actor, "claim.status", "claim", int(claim["id"]), {"to": status})
    return get_claim(db, code)


@mutation
def settle_claim(db: Database, actor: str, code: str, settled_cents: int, settled_on: str) -> Row:
    claim = get_claim(db, code)
    check_transition(str(claim["status"]), "settled", _TRANSITIONS, "claim", code)
    v.require_int(settled_cents, "settled amount", 0, 100000000)
    if settled_cents > int(claim["claimed_cents"]):
        raise ConflictError(
            f"settlement {settled_cents} exceeds the {claim['claimed_cents']} claimed"
        )
    day = v.parse_date(settled_on, "settled date")
    if day.isoformat() < str(claim["opened_on"]):
        raise ConflictError("a claim cannot settle before it opened")
    db.execute(
        "UPDATE claims SET status = 'settled', settled_cents = ?, closed_on = ? WHERE id = ?",
        (settled_cents, day.isoformat(), claim["id"]),
    )
    db.audit(actor, "claim.settle", "claim", int(claim["id"]), {"settled_cents": settled_cents})
    return get_claim(db, code)


def claim_ageing(db: Database, as_of: str | None = None) -> list[Row]:
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    rows = db.query(
        "SELECT status, COUNT(*) AS claims, SUM(claimed_cents) AS claimed_cents,"
        " SUM(settled_cents) AS settled_cents,"
        " CAST(julianday(?) - julianday(MIN(opened_on)) AS INTEGER) AS oldest_days"
        " FROM claims GROUP BY status ORDER BY status",
        (day.isoformat(),),
    )
    return rows


def recovery_rate(db: Database, period_start: str, period_end: str) -> Row:
    start, end = v.parse_period(period_start, period_end)
    row = db.query_one(
        "SELECT COUNT(*) AS settled_claims, COALESCE(SUM(claimed_cents), 0) AS claimed_cents,"
        " COALESCE(SUM(settled_cents), 0) AS settled_cents,"
        " COALESCE(SUM(excess_cents), 0) AS excess_cents FROM claims"
        " WHERE status = 'settled' AND closed_on BETWEEN ? AND ?",
        (start.isoformat(), end.isoformat()),
    )
    row = row or {"settled_claims": 0, "claimed_cents": 0, "settled_cents": 0, "excess_cents": 0}
    claimed = int(row["claimed_cents"])
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        **row,
        "recovery_percent": round(100 * int(row["settled_cents"]) / claimed, 2)
        if claimed
        else None,
    }
