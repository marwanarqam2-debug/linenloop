"""Franchise agreements: term, rates, renewal, termination.

The agreement is the contract: term dates, royalty/marketing rates in
basis points on a named revenue base, a monthly minimum royalty,
initial fee, and the notice/cure/transfer terms later modules enforce.
Lifecycle: draft -> active <-> suspended, and from live states to
terminated (for cause / without cause / mutual, each with its own
guard), expired (only once the term has run out) or superseded (only
by activating its renewal). Every figure is explicit at creation;
renewal carries terms forward only as a stated rule, overrides named.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.franchise_common import (
    parse_on,
    require_bps_field,
    require_cents,
    require_days,
)
from linenloop.franchisees import require_franchisee
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
    record_status_change,
)

REVENUE_BASES = ("gross", "net_of_tax", "net_of_tax_refunds", "net_of_all")
AGREEMENT_STATUSES = ("draft", "active", "suspended", "expired", "terminated", "superseded")
TERMINATION_KINDS = ("for_cause", "without_cause", "mutual")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "terminated"),
    "active": ("suspended", "expired", "terminated", "superseded"),
    "suspended": ("active", "expired", "terminated"),
    "expired": (),
    "terminated": (),
    "superseded": (),
}
_SELECT = (
    "SELECT a.*, f.code AS franchisee_code, p.code AS predecessor_code "
    "FROM franchise_agreements a JOIN franchisees f ON f.id = a.franchisee_id "
    "LEFT JOIN franchise_agreements p ON p.id = a.predecessor_id"
)
_TERM_FIELDS = [
    "royalty_bps",
    "marketing_bps",
    "minimum_royalty_cents",
    "revenue_base",
    "initial_fee_cents",
    "renewal_term_months",
    "notice_days",
    "cure_days",
    "transfer_fee_bps",
]


def _validate_terms(values: dict[str, Any]) -> dict[str, object]:
    royalty = require_bps_field(values["royalty_bps"], "royalty basis points", 5000)
    marketing = require_bps_field(values["marketing_bps"], "marketing basis points", 2000)
    if royalty + marketing > 10000:
        raise ValidationError("royalty plus marketing rates exceed 100% of the revenue base")
    return {
        "royalty_bps": royalty,
        "marketing_bps": marketing,
        "minimum_royalty_cents": require_cents(
            values["minimum_royalty_cents"], "minimum royalty", minimum=0
        ),
        "revenue_base": v.require_choice(
            str(values["revenue_base"]), REVENUE_BASES, "revenue base"
        ),
        "initial_fee_cents": require_cents(values["initial_fee_cents"], "initial fee", minimum=0),
        "renewal_term_months": require_days(
            values["renewal_term_months"], "renewal term months", 1, 240
        ),
        "notice_days": require_days(values["notice_days"], "notice days", 0, 730),
        "cure_days": require_days(values["cure_days"], "cure days", 1, 365),
        "transfer_fee_bps": require_bps_field(
            values["transfer_fee_bps"], "transfer fee basis points", 5000
        ),
    }


def _insert(
    db: Database,
    actor: str,
    code: str,
    franchisee_id: int,
    predecessor_id: int | None,
    starts: date,
    ends: date,
    terms: dict[str, object],
) -> int:
    columns = ", ".join(_TERM_FIELDS)
    marks = ", ".join("?" for _ in _TERM_FIELDS)
    cursor = db.execute(
        f"INSERT INTO franchise_agreements (code, franchisee_id, predecessor_id,"  # noqa: S608
        f" starts_on, ends_on, {columns}, created_by, created_at)"
        f" VALUES (?, ?, ?, ?, ?, {marks}, ?, ?)",
        (
            code,
            franchisee_id,
            predecessor_id,
            starts.isoformat(),
            ends.isoformat(),
            *(terms[field] for field in _TERM_FIELDS),
            actor,
            utc_now(),
        ),
    )
    return int(cursor.lastrowid or 0)


@mutation
def add_agreement(
    db: Database,
    actor: str,
    code: str,
    franchisee_code: str,
    starts_on: str,
    ends_on: str,
    royalty_bps: int,
    marketing_bps: int,
    minimum_royalty_cents: int,
    revenue_base: str,
    initial_fee_cents: int,
    renewal_term_months: int,
    notice_days: int,
    cure_days: int,
    transfer_fee_bps: int,
) -> Row:
    """Draft an agreement. No rate, fee or term has a default."""
    code = v.require_code(code, "agreement code")
    starts, ends = v.parse_period(starts_on, ends_on)
    if ends <= starts:
        raise ValidationError("agreement end must be after its start")
    if (ends - starts).days > 365 * 30:
        raise ValidationError("agreement term exceeds 30 years")
    terms = _validate_terms(
        {
            "royalty_bps": royalty_bps,
            "marketing_bps": marketing_bps,
            "minimum_royalty_cents": minimum_royalty_cents,
            "revenue_base": revenue_base,
            "initial_fee_cents": initial_fee_cents,
            "renewal_term_months": renewal_term_months,
            "notice_days": notice_days,
            "cure_days": cure_days,
            "transfer_fee_bps": transfer_fee_bps,
        }
    )
    franchisee = require_franchisee(db, franchisee_code, "prospect", "active")
    ensure_new_code(db, "franchise_agreements", code, "franchise agreement")
    agreement_id = _insert(db, actor, code, int(franchisee["id"]), None, starts, ends, terms)
    db.audit(
        actor,
        "franchise_agreement.add",
        "franchise_agreement",
        agreement_id,
        {"code": code, "franchisee": franchisee_code},
    )
    return get_agreement(db, code)


def get_agreement(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, _SELECT + " WHERE a.code = ?", code, "franchise agreement", "agreement code"
    )


def list_agreements(
    db: Database, status: str | None = None, franchisee_code: str | None = None, limit: int = 500
) -> list[Row]:
    checked = v.check_listing(limit, status, AGREEMENT_STATUSES)
    return list_select(
        db, _SELECT, "a.code", limit, ("a.status", checked), ("f.code", franchisee_code)
    )


def arrears_count(db: Database, agreement_id: int, as_of: date) -> int:
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM royalty_statements WHERE agreement_id = ? "
        "AND status = 'issued' AND paid_cents < total_due_cents AND due_on < ?",
        (agreement_id, as_of.isoformat()),
    )
    return int(row["n"]) if row else 0


def open_overdue_findings(db: Database, agreement_id: int, as_of: date) -> int:
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM franchise_audit_findings fi "
        "JOIN franchise_audits au ON au.id = fi.audit_id WHERE au.agreement_id = ? "
        "AND fi.status = 'open' AND fi.due_on < ? AND fi.severity IN ('major', 'critical')",
        (agreement_id, as_of.isoformat()),
    )
    return int(row["n"]) if row else 0


@mutation
def activate_agreement(db: Database, actor: str, code: str, signed_on: str) -> Row:
    """Sign and activate a draft; supersedes its predecessor if live.

    The franchisee must already be active -- activation never silently
    promotes a prospect -- and signature must not postdate the term
    start, because royalty cannot accrue under an unsigned agreement.
    """
    signed = parse_on(signed_on, "signed date")
    row = get_agreement(db, code)
    check_transition(str(row["status"]), "active", _TRANSITIONS, "franchise agreement", code)
    if signed > date.fromisoformat(str(row["starts_on"])):
        raise ValidationError(f"signed date {signed_on} is after the term start {row['starts_on']}")
    require_franchisee(db, str(row["franchisee_code"]), "active")
    db.execute(
        "UPDATE franchise_agreements SET signed_on = ? WHERE id = ?",
        (signed.isoformat(), row["id"]),
    )
    record_status_change(
        db,
        actor,
        "franchise_agreements",
        "franchise_agreement",
        code,
        row,
        "active",
        {"code": code, "from": row["status"], "to": "active", "signed_on": signed.isoformat()},
    )
    if row["predecessor_id"]:
        predecessor = db.query_one(
            "SELECT * FROM franchise_agreements WHERE id = ?", (row["predecessor_id"],)
        )
        if predecessor and predecessor["status"] in ("active", "suspended"):
            record_status_change(
                db,
                actor,
                "franchise_agreements",
                "franchise_agreement",
                str(predecessor["code"]),
                predecessor,
                "superseded",
                {
                    "code": predecessor["code"],
                    "from": predecessor["status"],
                    "to": "superseded",
                    "by": code,
                },
            )
    return get_agreement(db, code)


@mutation
def set_agreement_status(db: Database, actor: str, code: str, status: str, on: str) -> Row:
    """Suspend, resume or expire. Expiry needs the term actually over."""
    status = v.require_choice(status, ("suspended", "active", "expired"), "status")
    day = parse_on(on, "status date")
    row = get_agreement(db, code)
    check_transition(str(row["status"]), status, _TRANSITIONS, "franchise agreement", code)
    if status == "expired" and day <= date.fromisoformat(str(row["ends_on"])):
        raise StateError(f"agreement {code} runs to {row['ends_on']}; it cannot expire on {on}")
    if status == "active" and row["status"] == "draft":
        raise StateError(f"agreement {code} is a draft; activate it with a signed date")
    record_status_change(
        db, actor, "franchise_agreements", "franchise_agreement", code, row, status
    )
    return get_agreement(db, code)
