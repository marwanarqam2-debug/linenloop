"""Margin guardrails: approval bands, discount authority, exceptions.

Three tables, one decision. Margin bands say which role must approve a
quote at a given margin; the discount authority matrix says how much
discount each role may give, up to what value, and never below what
margin. A quote request snapshots its band, required role and whether
it is an exception -- discount beyond the requester's authority, margin
below their floor, value beyond their limit, or a band that demands a
second pair of eyes. Exceptions need two approvers, neither of them
the requester and not the same person twice. Standard quotes still
need one approver who is not the requester: self-approval is not
approval, whatever the margin.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.records import list_coded
from linenloop.tenders_common import (
    fetch_coded,
    margin_bps,
    new_coded,
    optional_customer_id,
    require_distinct_person,
    require_role,
    role_at_least,
)

SUBJECT_KINDS = ("tender", "contract", "rate_card", "quote")
QUOTE_STATUSES = ("pending", "awaiting_second", "approved", "rejected")
_SELECT = (
    "SELECT q.*, cu.code AS customer_code FROM quote_approvals q"
    " LEFT JOIN customers cu ON cu.id = q.customer_id WHERE q.code = ?"
)


@mutation
def add_margin_band(
    db: Database,
    actor: str,
    code: str,
    name: str,
    min_margin_bps: int,
    max_margin_bps: int,
    approver_role: str,
    max_discount_bps: int = 0,
    requires_second: bool = False,
) -> Row:
    """Add an approval band; active bands may not overlap."""
    code = new_coded(db, "margin_bands", code, "margin band", "band code")
    v.require_int(min_margin_bps, "minimum margin basis points", -10000, 10000)
    v.require_int(max_margin_bps, "maximum margin basis points", -10000, 10000)
    if max_margin_bps < min_margin_bps:
        raise StateError("band maximum margin must not be below its minimum")
    v.require_int(max_discount_bps, "maximum discount basis points", 0, 10000)
    overlap = db.query_one(
        "SELECT code FROM margin_bands WHERE status = 'active'"
        " AND min_margin_bps <= ? AND max_margin_bps >= ?",
        (max_margin_bps, min_margin_bps),
    )
    if overlap:
        raise ConflictError(f"margin band overlaps active band {overlap['code']}")
    cursor = db.execute(
        "INSERT INTO margin_bands (code, name, min_margin_bps, max_margin_bps, approver_role,"
        " max_discount_bps, requires_second, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            min_margin_bps,
            max_margin_bps,
            require_role(approver_role, "approver role"),
            max_discount_bps,
            1 if requires_second else 0,
            utc_now(),
        ),
    )
    db.audit(actor, "margin.band_add", "margin_band", int(cursor.lastrowid or 0), {"code": code})
    return get_margin_band(db, code)


def get_margin_band(db: Database, code: str) -> Row:
    return fetch_coded(
        db, "SELECT * FROM margin_bands WHERE code = ?", code, "margin band", "band code"
    )


def list_margin_bands(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, ("active", "retired"), "status")
    return list_coded(db, "margin_bands", limit, ("status", status))


@mutation
def retire_margin_band(db: Database, actor: str, code: str) -> Row:
    band = get_margin_band(db, code)
    if band["status"] == "retired":
        raise StateError(f"margin band {code} is already retired")
    db.execute("UPDATE margin_bands SET status = 'retired' WHERE id = ?", (band["id"],))
    db.audit(actor, "margin.band_retire", "margin_band", int(band["id"]), {"code": code})
    return get_margin_band(db, code)


def band_for_margin(db: Database, margin: int) -> Row | None:
    """The active band containing a margin, or None if unbanded."""
    return db.query_one(
        "SELECT * FROM margin_bands WHERE status = 'active'"
        " AND min_margin_bps <= ? AND max_margin_bps >= ? ORDER BY min_margin_bps",
        (margin, margin),
    )


@mutation
def set_discount_authority(
    db: Database,
    actor: str,
    role: str,
    max_discount_bps: int,
    max_value_cents: int = 0,
    min_margin_bps: int = 0,
) -> Row:
    """Set one row of the authority matrix (0 value means unlimited)."""
    role = require_role(role)
    v.require_int(max_discount_bps, "maximum discount basis points", 0, 10000)
    v.require_int(max_value_cents, "maximum value", minimum=0)
    v.require_int(min_margin_bps, "minimum margin basis points", -10000, 10000)
    db.execute(
        "INSERT INTO discount_authorities (role, max_discount_bps, max_value_cents,"
        " min_margin_bps, created_at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT(role) DO UPDATE SET max_discount_bps = excluded.max_discount_bps,"
        " max_value_cents = excluded.max_value_cents,"
        " min_margin_bps = excluded.min_margin_bps",
        (role, max_discount_bps, max_value_cents, min_margin_bps, utc_now()),
    )
    db.audit(
        actor,
        "margin.authority_set",
        "discount_authority",
        None,
        {"role": role, "max_discount_bps": max_discount_bps},
    )
    return get_discount_authority(db, role)


def get_discount_authority(db: Database, role: str) -> Row:
    role = require_role(role)
    row = db.query_one("SELECT * FROM discount_authorities WHERE role = ?", (role,))
    if row is None:
        raise NotFoundError(f"no discount authority set for role {role}")
    return row


def list_discount_authorities(db: Database) -> list[Row]:
    return db.query(
        "SELECT role, max_discount_bps, max_value_cents, min_margin_bps"
        " FROM discount_authorities ORDER BY role"
    )


def evaluate_quote(
    db: Database, revenue_cents: int, cost_cents: int, discount_bps: int, requester_role: str
) -> Row:
    """Pure guardrail evaluation: band, required role, exception reasons."""
    v.require_int(cost_cents, "cost cents", minimum=0)
    v.require_int(discount_bps, "discount basis points", 0, 10000)
    requester_role = require_role(requester_role, "requester role")
    margin = margin_bps(revenue_cents, cost_cents)
    band = band_for_margin(db, margin)
    reasons: list[str] = []
    if band is None:
        reasons.append(f"margin {margin} bps falls in no active band")
    elif discount_bps > int(band["max_discount_bps"]) and int(band["max_discount_bps"]):
        reasons.append(
            f"discount {discount_bps} bps exceeds band {band['code']} cap"
            f" {band['max_discount_bps']} bps"
        )
    if band is not None and band["requires_second"]:
        reasons.append(f"band {band['code']} requires a second approver")
    authority = db.query_one("SELECT * FROM discount_authorities WHERE role = ?", (requester_role,))
    if authority is None:
        reasons.append(f"no discount authority set for role {requester_role}")
    else:
        if discount_bps > int(authority["max_discount_bps"]):
            reasons.append(
                f"discount {discount_bps} bps exceeds {requester_role} authority"
                f" {authority['max_discount_bps']} bps"
            )
        if margin < int(authority["min_margin_bps"]):
            reasons.append(
                f"margin {margin} bps is below {requester_role} floor"
                f" {authority['min_margin_bps']} bps"
            )
        limit = int(authority["max_value_cents"])
        if limit and revenue_cents > limit:
            reasons.append(f"value {revenue_cents} exceeds {requester_role} limit {limit}")
    return {
        "revenue_cents": revenue_cents,
        "cost_cents": cost_cents,
        "margin_bps": margin,
        "discount_bps": discount_bps,
        "requester_role": requester_role,
        "band_code": str(band["code"]) if band else None,
        "required_role": str(band["approver_role"]) if band else "finance",
        "exception_required": bool(reasons),
        "exception_reasons": reasons,
        "approvals_needed": 2 if reasons else 1,
    }


@mutation
def request_quote_approval(
    db: Database,
    actor: str,
    code: str,
    subject_kind: str,
    subject_code: str,
    revenue_cents: int,
    cost_cents: int,
    discount_bps: int = 0,
    requester_role: str = "rep",
    customer_code: str | None = None,
) -> Row:
    code = new_coded(db, "quote_approvals", code, "quote approval", "quote code")
    subject_kind = v.require_choice(subject_kind, SUBJECT_KINDS, "subject kind")
    subject_code = v.require_code(subject_code, "subject code")
    verdict = evaluate_quote(db, revenue_cents, cost_cents, discount_bps, requester_role)
    cursor = db.execute(
        "INSERT INTO quote_approvals (code, subject_kind, subject_code, customer_id,"
        " revenue_cents, cost_cents, margin_bps, discount_bps, band_code, required_role,"
        " exception_required, exception_reason, requested_by, requester_role, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            subject_kind,
            subject_code,
            optional_customer_id(db, customer_code),
            revenue_cents,
            cost_cents,
            verdict["margin_bps"],
            discount_bps,
            verdict["band_code"] or "",
            verdict["required_role"],
            1 if verdict["exception_required"] else 0,
            "; ".join(verdict["exception_reasons"]),
            actor,
            verdict["requester_role"],
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "quote.request",
        "quote_approval",
        int(cursor.lastrowid or 0),
        {
            "code": code,
            "margin_bps": verdict["margin_bps"],
            "exception": verdict["exception_required"],
        },
    )
    return get_quote_approval(db, code)


def get_quote_approval(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "quote approval", "quote code")


def list_quote_approvals(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, QUOTE_STATUSES, "status")
    return list_coded(db, "quote_approvals", limit, ("status", status))


@mutation
def approve_quote(db: Database, actor: str, code: str, approver_role: str, note: str = "") -> Row:
    """Approve; exceptions move to awaiting_second, then need another."""
    approver_role = require_role(approver_role, "approver role")
    quote = get_quote_approval(db, code)
    if quote["status"] not in ("pending", "awaiting_second"):
        raise StateError(f"quote {code} is {quote['status']}; it cannot be approved")
    require_distinct_person(actor, str(quote["requested_by"]), f"quote {code} approval")
    if not role_at_least(approver_role, str(quote["required_role"])):
        raise StateError(
            f"quote {code} needs a {quote['required_role']} approver, not {approver_role}"
        )
    if quote["status"] == "pending" and quote["exception_required"]:
        db.execute(
            "UPDATE quote_approvals SET status = 'awaiting_second',"
            " first_approver = ?, decision_note = ? WHERE id = ?",
            (actor, v.optional_text(note, "note", 1000), quote["id"]),
        )
        db.audit(actor, "quote.first_approval", "quote_approval", int(quote["id"]), {"code": code})
        return get_quote_approval(db, code)
    if quote["status"] == "awaiting_second":
        require_distinct_person(
            actor, str(quote["first_approver"]), f"quote {code} second approval"
        )
        db.execute(
            "UPDATE quote_approvals SET status = 'approved', second_approver = ?,"
            " decision_note = ?, decided_at = ? WHERE id = ?",
            (actor, v.optional_text(note, "note", 1000), utc_now(), quote["id"]),
        )
    else:
        db.execute(
            "UPDATE quote_approvals SET status = 'approved', first_approver = ?,"
            " decision_note = ?, decided_at = ? WHERE id = ?",
            (actor, v.optional_text(note, "note", 1000), utc_now(), quote["id"]),
        )
    db.audit(
        actor,
        "quote.approve",
        "quote_approval",
        int(quote["id"]),
        {"code": code, "exception": bool(quote["exception_required"])},
    )
    return get_quote_approval(db, code)


@mutation
def reject_quote(db: Database, actor: str, code: str, note: str = "") -> Row:
    quote = get_quote_approval(db, code)
    if quote["status"] not in ("pending", "awaiting_second"):
        raise StateError(f"quote {code} is {quote['status']}; it cannot be rejected")
    require_distinct_person(actor, str(quote["requested_by"]), f"quote {code} rejection")
    db.execute(
        "UPDATE quote_approvals SET status = 'rejected', first_approver = ?,"
        " decision_note = ?, decided_at = ? WHERE id = ?",
        (actor, v.optional_text(note, "note", 1000), utc_now(), quote["id"]),
    )
    db.audit(actor, "quote.reject", "quote_approval", int(quote["id"]), {"code": code})
    return get_quote_approval(db, code)


def approval_queue(db: Database) -> list[Row]:
    """Quotes awaiting a decision, exceptions first, oldest first."""
    return db.query(
        "SELECT code, subject_kind, subject_code, revenue_cents, margin_bps, discount_bps,"
        " band_code, required_role, exception_required, exception_reason, status,"
        " requested_by, created_at FROM quote_approvals"
        " WHERE status IN ('pending', 'awaiting_second')"
        " ORDER BY exception_required DESC, created_at, code"
    )


def guardrail_summary(db: Database) -> Row:
    """Band coverage and quote outcomes, for the commercial review."""
    bands = list_margin_bands(db, status="active")
    counts = {
        str(row["status"]): int(row["n"])
        for row in db.query("SELECT status, COUNT(*) AS n FROM quote_approvals GROUP BY status")
    }
    exceptions = db.query_one(
        "SELECT COUNT(*) AS n FROM quote_approvals WHERE exception_required = 1"
    )
    return {
        "active_bands": len(bands),
        "band_coverage": [(b["code"], b["min_margin_bps"], b["max_margin_bps"]) for b in bands],
        "authorities": list_discount_authorities(db),
        "quotes_by_status": counts,
        "exception_quotes": int(exceptions["n"]) if exceptions else 0,
    }


def band_coverage_gaps(db: Database) -> list[Row]:
    """Margin ranges no active band covers, between -10000 and 10000 bps.

    A gap means quotes in that range fall through to a finance
    exception; naming the gaps lets the commercial team close them
    deliberately instead of discovering them mid-negotiation.
    """
    bands = sorted(
        list_margin_bands(db, status="active"), key=lambda band: int(band["min_margin_bps"])
    )
    gaps: list[Row] = []
    covered_to = -10001
    for band in bands:
        low, high = int(band["min_margin_bps"]), int(band["max_margin_bps"])
        if low > covered_to + 1:
            gaps.append({"gap_from_bps": covered_to + 1, "gap_to_bps": low - 1})
        covered_to = max(covered_to, high)
    if covered_to < 10000:
        gaps.append({"gap_from_bps": covered_to + 1, "gap_to_bps": 10000})
    return gaps


def stale_quotes(db: Database, older_than_days: int = 14) -> list[Row]:
    """Pending quotes older than the threshold; approvals rot quietly."""
    v.require_int(older_than_days, "older than days", 0, 3650)
    cutoff = (date.today() - timedelta(days=older_than_days)).isoformat()
    return db.query(
        "SELECT code, subject_kind, subject_code, revenue_cents, margin_bps, status,"
        " requested_by, created_at FROM quote_approvals"
        " WHERE status IN ('pending', 'awaiting_second') AND substr(created_at, 1, 10) < ?"
        " ORDER BY created_at, code",
        (cutoff,),
    )
