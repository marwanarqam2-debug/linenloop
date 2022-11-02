"""Approval policies: amount bands that set quorum, role and SLA.

A policy covers one approval kind over an inclusive amount band
(``max_amount_cents`` null means unbounded). Bands for a kind may not
overlap among active policies, so resolution is never ambiguous; the
"most specific" rule still matters for restored data and is defined
as the narrowest band, then the highest floor. Creating a band that
overlaps an active one is refused rather than silently shadowed --
an operator widening a band should retire the old policy first, so
the change is visible in the audit trail.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.staff import STAFF_ROLES
from linenloop.workflows import ENTITY_KINDS

APPROVAL_KINDS = ENTITY_KINDS
POLICY_STATUSES = ("active", "retired")
# Fallback when no policy covers a kind/amount: one approver, two days.
DEFAULT_REQUIRED_APPROVALS = 1
DEFAULT_SLA_HOURS = 48


def _band_width(policy: Row) -> int:
    if policy["max_amount_cents"] is None:
        return 1 << 62
    return int(policy["max_amount_cents"]) - int(policy["min_amount_cents"])


@mutation
def create_policy(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    min_amount_cents: int,
    max_amount_cents: int | None,
    required_approvals: int = 1,
    required_role: str = "",
    sla_hours: int = DEFAULT_SLA_HOURS,
) -> Row:
    code = v.require_code(code, "policy code")
    kind = v.require_choice(kind, APPROVAL_KINDS, "approval kind")
    v.require_int(min_amount_cents, "minimum amount", 0)
    if max_amount_cents is not None:
        v.require_int(max_amount_cents, "maximum amount", 0)
        if max_amount_cents < min_amount_cents:
            raise ConflictError("policy maximum must not be below its minimum")
    v.require_int(required_approvals, "required approvals", 1, 10)
    v.require_int(sla_hours, "SLA hours", 1, 24 * 365)
    required_role = required_role.strip().lower()
    if required_role:
        required_role = v.require_choice(required_role, STAFF_ROLES, "required role")
    ensure_new_code(db, "approval_policies", code, "approval policy")
    overlap = db.query_one(
        "SELECT code FROM approval_policies WHERE kind = ? AND status = 'active'"
        " AND min_amount_cents <= COALESCE(?, 9223372036854775807)"
        " AND COALESCE(max_amount_cents, 9223372036854775807) >= ?",
        (kind, max_amount_cents, min_amount_cents),
    )
    if overlap:
        raise ConflictError(
            f"{kind} policy band overlaps active policy {overlap['code']};"
            " retire it before replacing the band"
        )
    cursor = db.execute(
        "INSERT INTO approval_policies (code, kind, min_amount_cents, max_amount_cents,"
        " required_approvals, required_role, sla_hours, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)",
        (
            code,
            kind,
            min_amount_cents,
            max_amount_cents,
            required_approvals,
            required_role,
            sla_hours,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "approval_policy.create",
        "approval_policy",
        int(cursor.lastrowid or 0),
        {"code": code, "kind": kind, "min": min_amount_cents, "max": max_amount_cents},
    )
    return get_policy(db, code)


def get_policy(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, "SELECT * FROM approval_policies WHERE code = ?", code, "approval policy"
    )


def list_policies(
    db: Database, kind: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    if kind is not None:
        kind = v.require_choice(kind, APPROVAL_KINDS, "approval kind")
    status = v.check_listing(limit, status, POLICY_STATUSES)
    return db.query(
        "SELECT * FROM approval_policies WHERE (? IS NULL OR kind = ?)"
        " AND (? IS NULL OR status = ?) ORDER BY kind, min_amount_cents LIMIT ?",
        (kind, kind, status, status, limit),
    )


@mutation
def retire_policy(db: Database, actor: str, code: str) -> Row:
    policy = get_policy(db, code)
    if policy["status"] == "retired":
        raise StateError(f"approval policy {code} is already retired")
    db.execute("UPDATE approval_policies SET status = 'retired' WHERE id = ?", (policy["id"],))
    db.audit(actor, "approval_policy.retire", "approval_policy", int(policy["id"]), {"code": code})
    return get_policy(db, code)


def resolve_policy(db: Database, kind: str, amount_cents: int) -> Row | None:
    """The active policy covering kind+amount, most specific band first."""
    kind = v.require_choice(kind, APPROVAL_KINDS, "approval kind")
    v.require_int(amount_cents, "amount", 0)
    rows = db.query(
        "SELECT * FROM approval_policies WHERE kind = ? AND status = 'active'"
        " AND min_amount_cents <= ?"
        " AND (max_amount_cents IS NULL OR max_amount_cents >= ?)",
        (kind, amount_cents, amount_cents),
    )
    if not rows:
        return None
    rows.sort(key=lambda row: (_band_width(row), -int(row["min_amount_cents"]), str(row["code"])))
    return rows[0]


def explain_policy(db: Database, kind: str, amount_cents: int) -> dict[str, Any]:
    """Policy test: which policy a request would get, and why."""
    kind = v.require_choice(kind, APPROVAL_KINDS, "approval kind")
    v.require_int(amount_cents, "amount", 0)
    bands = list_policies(db, kind=kind, status="active")
    policy = resolve_policy(db, kind, amount_cents)
    considered = [
        {
            "code": band["code"],
            "min_amount_cents": band["min_amount_cents"],
            "max_amount_cents": band["max_amount_cents"],
            "covers": int(band["min_amount_cents"]) <= amount_cents
            and (band["max_amount_cents"] is None or int(band["max_amount_cents"]) >= amount_cents),
        }
        for band in bands
    ]
    if policy is None:
        return {
            "kind": kind,
            "amount_cents": amount_cents,
            "matched": False,
            "policy_code": "",
            "required_approvals": DEFAULT_REQUIRED_APPROVALS,
            "required_role": "",
            "sla_hours": DEFAULT_SLA_HOURS,
            "why": "no active policy covers this amount; defaults apply",
            "considered": considered,
        }
    ceiling = "unbounded" if policy["max_amount_cents"] is None else str(policy["max_amount_cents"])
    return {
        "kind": kind,
        "amount_cents": amount_cents,
        "matched": True,
        "policy_code": policy["code"],
        "required_approvals": policy["required_approvals"],
        "required_role": policy["required_role"],
        "sla_hours": policy["sla_hours"],
        "why": (
            f"amount {amount_cents} falls in band"
            f" {policy['min_amount_cents']}..{ceiling} of {policy['code']}"
            " (narrowest covering band wins)"
        ),
        "considered": considered,
    }


# Seed bands: small amounts move fast with one approver; large amounts
# need a supervisor, and the top band needs two people. Amounts are
# cents, so the breaks are 1,000 / 10,000 in major currency units.
DEFAULT_POLICIES: tuple[dict[str, Any], ...] = (
    {
        "code": "PUR-SMALL",
        "kind": "purchase",
        "min": 0,
        "max": 99999,
        "approvals": 1,
        "role": "",
        "sla": 48,
    },
    {
        "code": "PUR-MID",
        "kind": "purchase",
        "min": 100000,
        "max": 999999,
        "approvals": 1,
        "role": "supervisor",
        "sla": 72,
    },
    {
        "code": "PUR-LARGE",
        "kind": "purchase",
        "min": 1000000,
        "max": None,
        "approvals": 2,
        "role": "supervisor",
        "sla": 120,
    },
    {
        "code": "CRD-SMALL",
        "kind": "credit",
        "min": 0,
        "max": 499999,
        "approvals": 1,
        "role": "",
        "sla": 72,
    },
    {
        "code": "CRD-LARGE",
        "kind": "credit",
        "min": 500000,
        "max": None,
        "approvals": 2,
        "role": "supervisor",
        "sla": 120,
    },
    {
        "code": "CON-SMALL",
        "kind": "contract",
        "min": 0,
        "max": 999999,
        "approvals": 1,
        "role": "supervisor",
        "sla": 120,
    },
    {
        "code": "CON-LARGE",
        "kind": "contract",
        "min": 1000000,
        "max": None,
        "approvals": 2,
        "role": "supervisor",
        "sla": 168,
    },
    {
        "code": "GEN-STD",
        "kind": "general",
        "min": 0,
        "max": None,
        "approvals": 1,
        "role": "",
        "sla": 48,
    },
)


@mutation
def seed_default_policies(db: Database, actor: str) -> dict[str, Any]:
    """Insert the default bands that do not exist yet (idempotent)."""
    created: list[str] = []
    skipped: list[str] = []
    for spec in DEFAULT_POLICIES:
        existing = db.query_one(
            "SELECT code FROM approval_policies WHERE code = ?", (spec["code"],)
        )
        if existing:
            skipped.append(str(spec["code"]))
            continue
        create_policy(
            db,
            actor,
            str(spec["code"]),
            str(spec["kind"]),
            int(spec["min"]),
            spec["max"],
            required_approvals=int(spec["approvals"]),
            required_role=str(spec["role"]),
            sla_hours=int(spec["sla"]),
        )
        created.append(str(spec["code"]))
    return {"created": created, "skipped": skipped}
