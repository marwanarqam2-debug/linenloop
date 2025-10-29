"""Trade-credit insurance policies and per-customer insured limits.

A policy is the insurer's promise in numbers: an indemnity share
(basis points of an eligible loss), a per-claim excess the house
absorbs first, and an aggregate limit across all claims in the
term. An insured limit is the insurer-approved ceiling for one
customer under one policy; cover never exceeds it. Limits move
``active <-> suspended -> withdrawn`` and only one live limit per
customer per policy may stand, so two approvals cannot quietly
double the cover. :func:`cover_check` answers the pre-shipment
question -- how much of this exposure is actually insured today --
from the best single live limit, never by summing policies.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.capital_common import (
    bps_share,
    customer_code,
    require_bps,
    require_cents,
    stamp,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_active_row,
)

POLICY_STATUSES = ("draft", "active", "expired", "cancelled")
_POLICY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("expired", "cancelled"),
    "expired": (),
    "cancelled": (),
}
LIMIT_STATUSES = ("active", "suspended", "withdrawn")
_LIMIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "withdrawn"),
    "suspended": ("active", "withdrawn"),
    "withdrawn": (),
}

_POLICY_SELECT = "SELECT x.* FROM capital_policies x"
_LIMIT_SELECT = (
    "SELECT x.*, p.code AS policy_code, p.insurer AS insurer,"
    " p.indemnity_bps AS indemnity_bps, p.excess_cents AS excess_cents"
    " FROM capital_insured_limits x JOIN capital_policies p ON p.id = x.policy_id"
)


@mutation
def add_policy(
    db: Database,
    actor: str,
    code: str,
    name: str,
    insurer: str,
    starts_on: str,
    ends_on: str,
    indemnity_bps: int,
    aggregate_limit_cents: int,
    excess_cents: int = 0,
    premium_cents: int = 0,
) -> Row:
    code = v.require_code(code, "policy code")
    start, end = v.parse_period(starts_on, ends_on)
    indemnity = require_bps(indemnity_bps, "indemnity bps")
    if indemnity == 0:
        raise ValidationError("indemnity bps must be at least 1: a 0% policy insures nothing")
    create_coded(
        db,
        actor,
        "capital_policies",
        "capital_policy",
        "credit policy",
        {
            "code": code,
            "name": v.require_text(name, "policy name"),
            "insurer": v.require_text(insurer, "insurer"),
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "indemnity_bps": indemnity,
            "excess_cents": require_cents(excess_cents, "excess cents"),
            "aggregate_limit_cents": require_cents(
                aggregate_limit_cents, "aggregate limit cents", 1
            ),
            "premium_cents": require_cents(premium_cents, "premium cents"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_policy(db, code)


def get_policy(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _POLICY_SELECT, code, "credit policy")


def list_policies(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, POLICY_STATUSES)
    return list_select(db, _POLICY_SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def set_policy_status(db: Database, actor: str, code: str, status: str) -> Row:
    policy = get_policy(db, code)
    move_status(
        db,
        actor,
        "capital_policies",
        "capital_policy",
        "credit policy",
        policy,
        status,
        _POLICY_TRANSITIONS,
    )
    return get_policy(db, code)


@mutation
def add_limit(
    db: Database,
    actor: str,
    code: str,
    policy_code: str,
    customer: str,
    limit_cents: int,
    approved_on: str,
    expires_on: str,
) -> Row:
    code = v.require_code(code, "insured limit code")
    customer = customer_code(customer)
    approved = v.parse_date(approved_on, "approved on")
    expires = v.parse_date(expires_on, "expires on")
    if expires < approved:
        raise ValidationError("insured limit expires before it is approved")
    amount = require_cents(limit_cents, "insured limit cents", 1)
    policy = get_policy(db, policy_code)
    require_active_row(policy, "credit policy", policy_code)
    if approved.isoformat() < str(policy["starts_on"]) or expires.isoformat() > str(
        policy["ends_on"]
    ):
        raise ValidationError(
            f"insured limit {approved}..{expires} sits outside policy {policy_code} term"
            f" {policy['starts_on']}..{policy['ends_on']}"
        )
    live = db.query_one(
        "SELECT code FROM capital_insured_limits WHERE policy_id = ? AND customer_code = ?"
        " AND status IN ('active', 'suspended')",
        (policy["id"], customer),
    )
    if live:
        raise ConflictError(
            f"customer {customer} already has live insured limit {live['code']}"
            f" under policy {policy_code}; withdraw it first"
        )
    create_coded(
        db,
        actor,
        "capital_insured_limits",
        "capital_insured_limit",
        "insured limit",
        {
            "code": code,
            "policy_id": int(policy["id"]),
            "customer_code": customer,
            "limit_cents": amount,
            "approved_on": approved.isoformat(),
            "expires_on": expires.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_limit(db, code)


def get_limit(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _LIMIT_SELECT, code, "insured limit")


def list_limits(
    db: Database,
    policy_code: str | None = None,
    customer: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, LIMIT_STATUSES)
    return list_select(
        db,
        _LIMIT_SELECT,
        "x.customer_code, x.code",
        limit,
        ("p.code", policy_code or None),
        ("x.customer_code", customer or None),
        ("x.status", cleaned),
    )


@mutation
def set_limit_status(db: Database, actor: str, code: str, status: str) -> Row:
    limit_row = get_limit(db, code)
    move_status(
        db,
        actor,
        "capital_insured_limits",
        "capital_insured_limit",
        "insured limit",
        limit_row,
        status,
        _LIMIT_TRANSITIONS,
    )
    return get_limit(db, code)


def live_limit(db: Database, customer: str, on: str) -> Row | None:
    """The best single live insured limit for a customer on a date.

    Best means the highest ceiling; ties break by limit code so the
    answer is deterministic. Policies are never summed -- two 60%
    policies do not make 120% cover.
    """
    return db.query_one(
        f"{_LIMIT_SELECT} WHERE x.customer_code = ? AND x.status = 'active'"
        " AND p.status = 'active' AND x.approved_on <= ? AND x.expires_on >= ?"
        " AND p.starts_on <= ? AND p.ends_on >= ?"
        " ORDER BY x.limit_cents DESC, x.code LIMIT 1",
        (customer, on, on, on, on),
    )


def covered_amount(
    loss_cents: int, limit_cents: int, excess_cents: int, indemnity_bps: int
) -> tuple[int, int]:
    """``(eligible, covered)`` for one loss: cap, excess, indemnity.

    The order is the policy's order: the insured limit caps the
    loss first, the excess comes off the capped loss, and the
    indemnity share applies to what remains, rounded once.
    """
    eligible = max(0, min(loss_cents, limit_cents) - excess_cents)
    return eligible, bps_share(eligible, indemnity_bps)


def cover_check(db: Database, customer: str, amount_cents: int, on: str) -> Row:
    """How much of an exposure is insured today, to the cent."""
    customer = customer_code(customer)
    amount = require_cents(amount_cents, "exposure cents", 1)
    day = v.parse_date(on, "cover date").isoformat()
    limit_row = live_limit(db, customer, day)
    if limit_row is None:
        return {
            "customer_code": customer,
            "on": day,
            "amount_cents": amount,
            "policy_code": "",
            "limit_code": "",
            "limit_cents": 0,
            "eligible_cents": 0,
            "covered_cents": 0,
            "uncovered_cents": amount,
            "fully_covered": False,
        }
    eligible, covered = covered_amount(
        amount,
        int(limit_row["limit_cents"]),
        int(limit_row["excess_cents"]),
        int(limit_row["indemnity_bps"]),
    )
    return {
        "customer_code": customer,
        "on": day,
        "amount_cents": amount,
        "policy_code": str(limit_row["policy_code"]),
        "limit_code": str(limit_row["code"]),
        "limit_cents": int(limit_row["limit_cents"]),
        "eligible_cents": eligible,
        "covered_cents": covered,
        "uncovered_cents": amount - covered,
        "fully_covered": covered == amount,
    }


def require_live_limit(db: Database, customer: str, on: str) -> Row:
    """The live limit a claim attaches to, or a loud refusal."""
    limit_row = live_limit(db, customer, on)
    if limit_row is None:
        raise StateError(f"customer {customer} has no live insured limit on {on}")
    return limit_row
