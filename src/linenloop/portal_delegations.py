"""Approval policies and delegations.

A policy scopes to a customer (optionally one site) and states the
thresholds above which an order needs approval -- value in cents
or pieces, either tripping the chain -- the role required at the
first level, how many levels deep the chain runs (each next level
one role higher, capped at admin), and the hours before a pending
step is overdue. Policies are effective-dated and may not overlap
for one scope, exactly like ordering rules.

Delegation lets a named account decide with the delegator's role,
inside its validity window and value cap, for the same customer
only; the deciding step records both names (see
:mod:`linenloop.portal_approvals`). Overlapping delegations for
the same pair are refused, so authority at a date is unambiguous.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.portal_common import (
    ROLE_RANK,
    ROLES,
    audit,
    create_row,
    customer_row,
    effective_range,
    fetch_coded,
    list_rows,
    ranges_overlap,
    require_active_account,
    require_cents,
    require_pieces,
    resolve_site,
    role_at_least,
    stamp,
)
from linenloop.records import check_transition, record_status_change

POLICY_STATUSES = ("active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {"active": ("retired",), "retired": ()}

_SELECT = (
    "SELECT x.*, cu.code AS customer_code, s.code AS site_code"
    " FROM portal_approval_policies x JOIN customers cu ON cu.id = x.customer_id"
    " LEFT JOIN customer_sites s ON s.id = x.site_id"
)
_DELEGATION_SELECT = (
    "SELECT x.*, f.code AS from_account_code, t.code AS to_account_code,"
    " cu.code AS customer_code FROM portal_delegations x"
    " JOIN portal_accounts f ON f.id = x.from_account_id"
    " JOIN portal_accounts t ON t.id = x.to_account_id"
    " JOIN customers cu ON cu.id = x.customer_id"
)


@mutation
def add_policy(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    threshold_cents: int,
    threshold_pieces: int,
    required_role: str,
    effective_from: str,
    site_code: str = "",
    levels: int = 1,
    escalation_hours: int = 48,
    effective_to: str = "",
) -> Row:
    code = v.require_code(code, "approval policy code")
    required_role = v.require_choice(required_role, ROLES[1:], "required role")
    cents = require_cents(threshold_cents, "threshold cents", 0)
    pieces = require_pieces(threshold_pieces, "threshold pieces", 0)
    if type(levels) is not int or not 1 <= levels <= 3:
        raise ValidationError(f"levels must be 1, 2 or 3: {levels!r}")
    if type(escalation_hours) is not int or not 1 <= escalation_hours <= 24 * 30:
        raise ValidationError(f"escalation hours out of range: {escalation_hours!r}")
    if ROLE_RANK[required_role] + levels - 1 > ROLE_RANK["admin"] + 1:
        raise ValidationError("approval chain rises above admin")
    eff_from, eff_to = effective_range(effective_from, effective_to or None)
    customer = customer_row(db, customer_code)
    site_id = int(resolve_site(db, customer_code, site_code)["id"]) if site_code else None
    rows = db.query(
        "SELECT code, effective_from, effective_to FROM portal_approval_policies"
        " WHERE customer_id = ? AND status = 'active' AND site_id IS ?",
        (customer["id"], site_id),
    )
    for row in rows:
        if ranges_overlap(eff_from, eff_to, str(row["effective_from"]), row["effective_to"]):
            raise ConflictError(
                f"approval policy {row['code']} already covers this scope"
                f" from {row['effective_from']}; retire it or narrow the dates"
            )
    create_row(
        db,
        actor,
        "portal_approval_policies",
        "portal_approval_policy",
        "portal approval policy",
        {
            "code": code,
            "customer_id": int(customer["id"]),
            "site_id": site_id,
            "threshold_cents": cents,
            "threshold_pieces": pieces,
            "required_role": required_role,
            "levels": levels,
            "escalation_hours": escalation_hours,
            "effective_from": eff_from.isoformat(),
            "effective_to": eff_to.isoformat() if eff_to else None,
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "customer": customer_code},
    )
    return fetch_coded(db, _SELECT, code, "portal approval policy")


def list_policies(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, POLICY_STATUSES, "status")
    return list_rows(db, _SELECT, "x.code", limit, ("cu.code", customer_code), ("x.status", status))


@mutation
def retire_policy(db: Database, actor: str, code: str) -> Row:
    policy = fetch_coded(db, _SELECT, code, "portal approval policy")
    check_transition(str(policy["status"]), "retired", _TRANSITIONS, "approval policy", code)
    record_status_change(
        db, actor, "portal_approval_policies", "portal_approval_policy", code, policy, "retired"
    )
    return fetch_coded(db, _SELECT, code, "portal approval policy")


def resolve_policy(db: Database, customer_id: int, site_id: int | None, on: date) -> Row | None:
    """The policy in force for a scope; site-specific wins, none is None."""
    rows = db.query(
        "SELECT * FROM portal_approval_policies WHERE customer_id = ?"
        " AND status = 'active' AND effective_from <= ?"
        " AND (effective_to IS NULL OR effective_to >= ?)"
        " AND (site_id IS NULL OR site_id IS ?)",
        (customer_id, on.isoformat(), on.isoformat(), site_id),
    )
    if not rows:
        return None
    return max(rows, key=lambda row: (1 if row["site_id"] is not None else 0, int(row["id"])))


@mutation
def add_delegation(
    db: Database,
    actor: str,
    code: str,
    from_account_code: str,
    to_account_code: str,
    valid_from: str,
    valid_to: str,
    max_cents: int,
    reason: str,
) -> Row:
    """Delegate approval authority between two accounts of one customer."""
    if from_account_code == to_account_code:
        raise ValidationError("an account cannot delegate to itself")
    delegator = require_active_account(db, from_account_code)
    delegate = require_active_account(db, to_account_code)
    if int(delegator["customer_id"]) != int(delegate["customer_id"]):
        raise ConflictError("delegation crosses customers")
    if not role_at_least(delegator, "approver"):
        raise StateError(f"portal account {from_account_code} is not an approver")
    start, end = effective_range(valid_from, valid_to)
    if end is None:
        raise ValidationError("delegation needs an end date")
    overlap = db.query(
        "SELECT code, valid_from, valid_to FROM portal_delegations"
        " WHERE from_account_id = ? AND to_account_id = ? AND status = 'active'",
        (delegator["id"], delegate["id"]),
    )
    for row in overlap:
        if ranges_overlap(start, end, str(row["valid_from"]), str(row["valid_to"])):
            raise ConflictError(f"delegation {row['code']} already covers this pair then")
    create_row(
        db,
        actor,
        "portal_delegations",
        "portal_delegation",
        "portal delegation",
        {
            "code": v.require_code(code, "delegation code"),
            "from_account_id": int(delegator["id"]),
            "to_account_id": int(delegate["id"]),
            "customer_id": int(delegator["customer_id"]),
            "valid_from": start.isoformat(),
            "valid_to": end.isoformat(),
            "max_cents": require_cents(max_cents, "maximum cents", 0),
            "reason": v.require_text(reason, "reason"),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "from": from_account_code, "to": to_account_code},
    )
    return fetch_coded(db, _DELEGATION_SELECT, code, "portal delegation")


def list_delegations(db: Database, account_code: str | None = None, limit: int = 500) -> list[Row]:
    return list_rows(db, _DELEGATION_SELECT, "x.code", limit, ("t.code", account_code))


@mutation
def revoke_delegation(db: Database, actor: str, code: str, on: str) -> Row:
    delegation = fetch_coded(db, _DELEGATION_SELECT, code, "portal delegation")
    if delegation["status"] != "active":
        raise StateError(f"portal delegation {code} is {delegation['status']}")
    db.execute(
        "UPDATE portal_delegations SET status = 'revoked', revoked_by = ?,"
        " revoked_on = ? WHERE id = ?",
        (actor, v.parse_date(on, "on").isoformat(), delegation["id"]),
    )
    audit(
        db,
        actor,
        "portal_delegation.revoke",
        "portal_delegation",
        int(delegation["id"]),
        {"code": code},
    )
    return fetch_coded(db, _DELEGATION_SELECT, code, "portal delegation")
