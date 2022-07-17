"""Index-linked price escalation.

Escalation clauses tie contract prices to a published index (CPI, a
laundry-cost index) with a cap and a floor. Applying one is an audited
event: the index movement since the base period, clamped by cap/floor,
reprices every contract-line override and the minimum charge, and the
same period can never be applied twice. Renewals are proposed, priced
and decided before they exist; approving one creates the successor
contract with lines copied at the agreed price change.
"""

from __future__ import annotations

import re

from linenloop import validation as v
from linenloop.contracts import get_contract
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError
from linenloop.records import ensure_new_code, fetch_by_code

_PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def require_period(period: str) -> str:
    if not _PERIOD_RE.match(period or ""):
        raise ConflictError(f"period must be YYYY-MM, got {period!r}")
    return period


@mutation
def add_index(db: Database, actor: str, code: str, name: str, publisher: str = "") -> Row:
    code = v.require_code(code, "index code")
    ensure_new_code(db, "price_indices", code, "index code")
    cursor = db.execute(
        "INSERT INTO price_indices (code, name, publisher, created_at) VALUES (?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.optional_text(publisher, "publisher", 120),
            utc_now(),
        ),
    )
    db.audit(actor, "index.add", "price_index", cursor.lastrowid, {"code": code})
    return get_index(db, code)


def get_index(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, "SELECT * FROM price_indices WHERE code = ?", code, "price index", "index code"
    )


@mutation
def record_index_value(
    db: Database, actor: str, index_code: str, period: str, value_milli: int
) -> Row:
    index = get_index(db, index_code)
    period = require_period(period)
    v.require_int(value_milli, "index value (milli)", 1, 100000000)
    existing = db.query_one(
        "SELECT value_milli FROM index_values WHERE index_id = ? AND period = ?",
        (index["id"], period),
    )
    if existing and int(existing["value_milli"]) != value_milli:
        raise ConflictError(
            f"{index_code} {period} already published as {existing['value_milli']};"
            " published index values are not revised here"
        )
    db.execute(
        "INSERT OR IGNORE INTO index_values (index_id, period, value_milli) VALUES (?, ?, ?)",
        (index["id"], period, value_milli),
    )
    db.audit(
        actor,
        "index.value",
        "price_index",
        int(index["id"]),
        {"period": period, "value_milli": value_milli},
    )
    return {"index_code": index_code, "period": period, "value_milli": value_milli}


def index_value(db: Database, index_code: str, period: str) -> int:
    index = get_index(db, index_code)
    row = db.query_one(
        "SELECT value_milli FROM index_values WHERE index_id = ? AND period = ?",
        (index["id"], require_period(period)),
    )
    if row is None:
        raise NotFoundError(f"no {index_code} value published for {period}")
    return int(row["value_milli"])


def index_change_bps(base_milli: int, current_milli: int) -> int:
    """Movement in basis points, rounded half away from zero."""
    if base_milli <= 0:
        raise ConflictError("base index value must be positive")
    numerator = (current_milli - base_milli) * 10000
    return (
        (numerator + base_milli // 2) // base_milli
        if numerator >= 0
        else -((-numerator + base_milli // 2) // base_milli)
    )


def clamp_bps(change_bps: int, cap_bps: int, floor_bps: int) -> int:
    applied = change_bps
    if cap_bps > 0:
        applied = min(applied, cap_bps)
    if floor_bps != 0:
        applied = max(applied, floor_bps)
    return applied


@mutation
def set_escalation_clause(
    db: Database,
    actor: str,
    contract_code: str,
    index_code: str,
    base_period: str,
    cap_bps: int = 0,
    floor_bps: int = 0,
) -> Row:
    contract = get_contract(db, contract_code)
    index = get_index(db, index_code)
    base_period = require_period(base_period)
    index_value(db, index_code, base_period)  # base must be published
    v.require_int(cap_bps, "cap basis points", 0, 10000)
    v.require_int(floor_bps, "floor basis points", -10000, 10000)
    if cap_bps and floor_bps > cap_bps:
        raise ConflictError("escalation floor must not exceed the cap")
    db.execute(
        "INSERT INTO contract_escalations (contract_id, index_id, base_period, cap_bps,"
        " floor_bps, created_at) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(contract_id) DO UPDATE SET index_id = excluded.index_id,"
        " base_period = excluded.base_period, cap_bps = excluded.cap_bps,"
        " floor_bps = excluded.floor_bps",
        (contract["id"], index["id"], base_period, cap_bps, floor_bps, utc_now()),
    )
    db.audit(
        actor,
        "contract.escalation_clause",
        "contract",
        int(contract["id"]),
        {"index": index_code, "base_period": base_period},
    )
    return get_escalation_clause(db, contract_code)


def get_escalation_clause(db: Database, contract_code: str) -> Row:
    contract = get_contract(db, contract_code)
    row = db.query_one(
        "SELECT e.*, i.code AS index_code FROM contract_escalations e"
        " JOIN price_indices i ON i.id = e.index_id WHERE e.contract_id = ?",
        (contract["id"],),
    )
    if row is None:
        raise NotFoundError(f"contract {contract_code} has no escalation clause")
    return {"contract_code": contract_code, **row}


def _reprice(cents: int, applied_bps: int) -> int:
    return max(0, (cents * (10000 + applied_bps) + 5000) // 10000)


@mutation
def apply_escalation(db: Database, actor: str, contract_code: str, period: str) -> Row:
    clause = get_escalation_clause(db, contract_code)
    period = require_period(period)
    if period <= str(clause["base_period"]):
        raise ConflictError("escalation period must be after the base period")
    already = db.query_one(
        "SELECT id FROM escalation_events WHERE contract_id = ? AND period = ?",
        (clause["contract_id"], period),
    )
    if already:
        raise ConflictError(f"escalation for {contract_code} {period} already applied")
    base = index_value(db, str(clause["index_code"]), str(clause["base_period"]))
    current = index_value(db, str(clause["index_code"]), period)
    change = index_change_bps(base, current)
    applied = clamp_bps(change, int(clause["cap_bps"]), int(clause["floor_bps"]))
    lines = db.query(
        "SELECT item_id, rental_cents FROM contract_lines"
        " WHERE contract_id = ? AND rental_cents IS NOT NULL",
        (clause["contract_id"],),
    )
    for line in lines:
        db.execute(
            "UPDATE contract_lines SET rental_cents = ? WHERE contract_id = ? AND item_id = ?",
            (_reprice(int(line["rental_cents"]), applied), clause["contract_id"], line["item_id"]),
        )
    contract = get_contract(db, contract_code)
    minimum = _reprice(int(contract["minimum_charge_cents"]), applied)
    db.execute(
        "UPDATE contracts SET minimum_charge_cents = ? WHERE id = ?",
        (minimum, clause["contract_id"]),
    )
    db.execute(
        "UPDATE contract_escalations SET last_applied_period = ? WHERE contract_id = ?",
        (period, clause["contract_id"]),
    )
    cursor = db.execute(
        "INSERT INTO escalation_events (contract_id, period, index_change_bps, applied_bps,"
        " lines_changed, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (clause["contract_id"], period, change, applied, len(lines), actor, utc_now()),
    )
    db.audit(
        actor,
        "contract.escalation_apply",
        "contract",
        int(clause["contract_id"]),
        {"period": period, "applied_bps": applied},
    )
    return {
        "id": cursor.lastrowid,
        "contract_code": contract_code,
        "period": period,
        "index_change_bps": change,
        "applied_bps": applied,
        "lines_changed": len(lines),
        "minimum_charge_cents": minimum,
    }


def escalation_history(db: Database, contract_code: str) -> list[Row]:
    contract = get_contract(db, contract_code)
    return db.query(
        "SELECT period, index_change_bps, applied_bps, lines_changed, actor, created_at"
        " FROM escalation_events WHERE contract_id = ? ORDER BY period",
        (contract["id"],),
    )


# Renewals live in their own module; re-exported for existing callers.
from linenloop.renewals import (  # noqa: E402
    RENEWAL_STATUSES,
    decide_renewal,
    expiring_contracts,
    get_renewal,
    list_renewals,
    propose_renewal,
)

__all__ = [
    "RENEWAL_STATUSES",
    "add_index",
    "apply_escalation",
    "clamp_bps",
    "decide_renewal",
    "escalation_history",
    "expiring_contracts",
    "get_escalation_clause",
    "get_index",
    "get_renewal",
    "index_change_bps",
    "index_value",
    "list_renewals",
    "propose_renewal",
    "record_index_value",
    "require_period",
    "set_escalation_clause",
]
