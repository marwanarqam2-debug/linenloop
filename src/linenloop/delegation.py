"""Delegation: acting for someone else, bounded and expiring.

A delegation lets a delegate decide approvals for a delegator, for one
approval kind or all kinds, inside a date window and up to an amount
cap (``max_amount_cents`` 0 means uncapped). Three shapes are refused
at creation because each would make authority unanswerable later:

* a duplicate active delegation for the same pair, scope and overlap;
* a direct reversal (A delegates to B while B delegates the same scope
  back to A over an overlapping window) -- each could then claim the
  other approved;
* any longer cycle reachable through overlapping active delegations.

``can_act_for`` resolves chains (delegate of a delegate) up to depth
three, with a visited set so restored cyclic data cannot loop it.
Every link in the chain must cover the kind, date and amount: authority
only ever narrows as it is passed on.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.approval_policy import APPROVAL_KINDS
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code

SCOPES = ("all", *APPROVAL_KINDS)
DELEGATION_STATUSES = ("active", "revoked")
MAX_CHAIN_DEPTH = 3


def _person(value: str, field: str) -> str:
    return v.require_text(value, field, 80)


def _scope(value: str) -> str:
    return v.require_choice(value, SCOPES, "delegation scope")


def _overlapping(db: Database, scope: str, starts: date, ends: date) -> list[Row]:
    """Active delegations whose scope and window intersect the new one.

    Scope ``all`` intersects every scope, so an all-kinds delegation
    and a purchase-only one still collide for cycle purposes.
    """
    return db.query(
        "SELECT * FROM delegations WHERE status = 'active'"
        " AND (scope = 'all' OR ? = 'all' OR scope = ?)"
        " AND starts_on <= ? AND ends_on >= ?",
        (scope, scope, ends.isoformat(), starts.isoformat()),
    )


def _reaches(rows: list[Row], start: str, target: str) -> bool:
    """Whether delegator->delegate edges lead from start to target."""
    edges: dict[str, list[str]] = {}
    for row in rows:
        edges.setdefault(str(row["delegator"]), []).append(str(row["delegate"]))
    seen: set[str] = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node == target:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack.extend(edges.get(node, []))
    return False


@mutation
def create_delegation(
    db: Database,
    actor: str,
    code: str,
    delegator: str,
    delegate: str,
    starts_on: str,
    ends_on: str,
    scope: str = "all",
    max_amount_cents: int = 0,
    reason: str = "",
) -> Row:
    code = v.require_code(code, "delegation code")
    delegator = _person(delegator, "delegator")
    delegate = _person(delegate, "delegate")
    if delegator == delegate:
        raise ValidationError("a person cannot delegate to themselves")
    scope = _scope(scope)
    starts, ends = v.parse_period(starts_on, ends_on)
    v.require_int(max_amount_cents, "maximum amount", 0)
    ensure_new_code(db, "delegations", code, "delegation")
    overlapping = _overlapping(db, scope, starts, ends)
    for row in overlapping:
        if row["delegator"] == delegator and row["delegate"] == delegate:
            raise ConflictError(
                f"{delegator} already delegates {row['scope']} to {delegate}"
                f" over an overlapping window ({row['code']})"
            )
    # The new edge delegator->delegate closes a cycle exactly when the
    # delegate can already reach the delegator through live edges.
    if _reaches(overlapping, delegate, delegator):
        raise ConflictError(
            f"delegating {scope} from {delegator} to {delegate} would close a delegation cycle"
        )
    cursor = db.execute(
        "INSERT INTO delegations (code, delegator, delegate, scope, starts_on, ends_on,"
        " max_amount_cents, status, reason, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
        (
            code,
            delegator,
            delegate,
            scope,
            starts.isoformat(),
            ends.isoformat(),
            max_amount_cents,
            v.optional_text(reason, "reason"),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "delegation.create",
        "delegation",
        int(cursor.lastrowid or 0),
        {"code": code, "delegator": delegator, "delegate": delegate, "scope": scope},
    )
    return get_delegation(db, code)


def get_delegation(db: Database, code: str) -> Row:
    return fetch_by_code(db, "SELECT * FROM delegations WHERE code = ?", code, "delegation")


def list_delegations(
    db: Database,
    person: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, DELEGATION_STATUSES)
    return db.query(
        "SELECT * FROM delegations WHERE (? IS NULL OR delegator = ? OR delegate = ?)"
        " AND (? IS NULL OR status = ?) ORDER BY starts_on, code LIMIT ?",
        (person, person, person, status, status, limit),
    )


@mutation
def revoke_delegation(db: Database, actor: str, code: str, reason: str = "") -> Row:
    delegation = get_delegation(db, code)
    if delegation["status"] == "revoked":
        raise StateError(f"delegation {code} is already revoked")
    db.execute(
        "UPDATE delegations SET status = 'revoked', reason = ? WHERE id = ?",
        (v.optional_text(reason, "reason") or delegation["reason"], delegation["id"]),
    )
    db.audit(actor, "delegation.revoke", "delegation", int(delegation["id"]), {"code": code})
    return get_delegation(db, code)


def active_delegates(db: Database, person: str, on: str) -> list[Row]:
    """Delegations under which others may act for ``person`` on a date."""
    day = v.parse_date(on, "date")
    return db.query(
        "SELECT * FROM delegations WHERE delegator = ? AND status = 'active'"
        " AND starts_on <= ? AND ends_on >= ? ORDER BY delegate, scope",
        (_person(person, "person"), day.isoformat(), day.isoformat()),
    )


def delegations_held(db: Database, person: str, on: str) -> list[Row]:
    """Delegations ``person`` holds as delegate on a date."""
    day = v.parse_date(on, "date")
    return db.query(
        "SELECT * FROM delegations WHERE delegate = ? AND status = 'active'"
        " AND starts_on <= ? AND ends_on >= ? ORDER BY delegator, scope",
        (_person(person, "person"), day.isoformat(), day.isoformat()),
    )


def _covers(row: Row, kind: str, amount_cents: int) -> bool:
    if row["scope"] not in ("all", kind):
        return False
    cap = int(row["max_amount_cents"])
    return cap == 0 or amount_cents <= cap


def can_act_for(
    db: Database,
    actor: str,
    for_person: str,
    kind: str,
    amount_cents: int,
    on: str,
) -> dict[str, Any]:
    """Whether ``actor`` may decide ``kind`` approvals for ``for_person``.

    Returns the chain of delegators the authority passes through
    (empty when actor is the person themselves). Chains are followed
    breadth-first to depth three; every link must cover kind and
    amount, so a capped delegation cannot be laundered through an
    uncapped one downstream.
    """
    actor = _person(actor, "actor")
    for_person = _person(for_person, "for person")
    kind = v.require_choice(kind, APPROVAL_KINDS, "approval kind")
    v.require_int(amount_cents, "amount", 0)
    day = v.parse_date(on, "date")
    if actor == for_person:
        return {"allowed": True, "chain": [], "via": "self"}
    rows = db.query(
        "SELECT * FROM delegations WHERE status = 'active' AND starts_on <= ? AND ends_on >= ?",
        (day.isoformat(), day.isoformat()),
    )
    covering = [row for row in rows if _covers(row, kind, amount_cents)]
    # Breadth-first from the actor backwards: who delegated to the
    # actor, who delegated to them, and so on up to the depth cap.
    frontier: list[tuple[str, list[str]]] = [(actor, [])]
    visited = {actor}
    for _depth in range(MAX_CHAIN_DEPTH):
        next_frontier: list[tuple[str, list[str]]] = []
        for person, chain in frontier:
            for row in covering:
                if row["delegate"] != person:
                    continue
                delegator = str(row["delegator"])
                if delegator == for_person:
                    return {
                        "allowed": True,
                        "chain": [delegator, *chain],
                        "via": "delegation",
                    }
                if delegator not in visited:
                    visited.add(delegator)
                    next_frontier.append((delegator, [delegator, *chain]))
        frontier = next_frontier
        if not frontier:
            break
    return {"allowed": False, "chain": [], "via": ""}


def expiring_delegations(db: Database, as_of: str, within_days: int = 14) -> list[Row]:
    """Active delegations ending soon (already-ended ones stay listed)."""
    day = v.parse_date(as_of, "as-of date")
    v.require_int(within_days, "within days", 0, 3650)
    rows = db.query("SELECT * FROM delegations WHERE status = 'active' ORDER BY ends_on, code")
    # Already-ended delegations stay in: hiding the most overdue one
    # because it lapsed yesterday is worse than listing it.
    horizon = day + timedelta(days=within_days)
    return [
        {**row, "days_left": (date.fromisoformat(str(row["ends_on"])) - day).days}
        for row in rows
        if date.fromisoformat(str(row["ends_on"])) <= horizon
    ]
