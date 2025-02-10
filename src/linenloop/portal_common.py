"""Shared plumbing for the customer portal round.

Quantities are whole pieces and money is integer cents; floats and
bools are refused at every boundary, exactly as floats are refused
as money elsewhere, and order values are quantity times the
contract rental price snapshot -- no rounding anywhere. Ratios are
basis points via :mod:`linenloop.arithmetic`, rounded once, half
away from zero.

Attribution, not authentication: account codes, approvers,
delegates and actors name who the operator recorded as acting.
Nothing here verifies identity; see :mod:`linenloop.migrations_portal`.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import ceil_div, ratio_bps
from linenloop.contracts import get_contract
from linenloop.customers import get_customer
from linenloop.db import Database, Row, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.records import create_coded, fetch_by_code, insert_child, list_select
from linenloop.sites import get_site

__all__ = [
    "ACCESS_LEVELS",
    "ACCOUNT_STATUSES",
    "CHILD_TABLES",
    "EVENT_KINDS",
    "ROLES",
    "ROLE_RANK",
    "audit",
    "ceil_div",
    "create_row",
    "customer_row",
    "effective_range",
    "fetch_account",
    "fetch_coded",
    "insert_child_row",
    "list_rows",
    "parse_moment_text",
    "ratio_bps",
    "require_access",
    "require_active_account",
    "require_cents",
    "require_pieces",
    "resolve_contract",
    "resolve_item",
    "resolve_site",
    "role_at_least",
    "stamp",
]

ROLES = ("viewer", "orderer", "approver", "admin")
ROLE_RANK = {role: rank + 1 for rank, role in enumerate(ROLES)}
ACCESS_LEVELS = ("view", "order", "approve")
ACCESS_RANK = {level: rank + 1 for rank, level in enumerate(ACCESS_LEVELS)}
ACCOUNT_STATUSES = ("invited", "active", "suspended", "closed")
EVENT_KINDS = (
    "order_submitted",
    "order_approved",
    "order_rejected",
    "approval_requested",
    "delivery_short",
    "sla_pack_published",
    "credit_issued",
)
CHILD_TABLES = frozenset(
    {
        "portal_site_grants",
        "portal_rule_lines",
        "portal_order_lines",
        "portal_approval_steps",
        "portal_usage_lines",
        "portal_sla_lines",
        "portal_notification_prefs",
    }
)
MAX_PIECES = 1_000_000
MAX_CENTS = 10**12


def require_pieces(value: int, field: str, minimum: int = 0) -> int:
    """Whole pieces; bools and floats are not quantities."""
    if type(value) is not int:
        raise ValidationError(f"{field} must be whole pieces, not {type(value).__name__}")
    return v.require_int(value, field, minimum, MAX_PIECES)


def require_cents(value: int, field: str, minimum: int = 0) -> int:
    """Integer cents; fractional cents never enter an order value."""
    if type(value) is not int:
        raise ValidationError(f"{field} must be integer cents, not {type(value).__name__}")
    if abs(value) > MAX_CENTS:
        raise ValidationError(f"{field} is unreasonably large: {value}")
    return v.require_int(value, field, minimum)


def customer_row(db: Database, customer_code: str) -> Row:
    return get_customer(db, customer_code)


def resolve_site(db: Database, customer_code: str, site_code: str) -> Row:
    return get_site(db, customer_code, site_code)


def resolve_contract(db: Database, contract_code: str) -> Row:
    return get_contract(db, contract_code)


def resolve_item(db: Database, item_code: str) -> Row:
    return get_item(db, item_code)


_ACCOUNT_SELECT = (
    "SELECT a.*, cu.code AS customer_code, s.code AS site_code"
    " FROM portal_accounts a JOIN customers cu ON cu.id = a.customer_id"
    " LEFT JOIN customer_sites s ON s.id = a.site_id"
)


def fetch_account(db: Database, code: str) -> Row:
    return fetch_by_code(db, _ACCOUNT_SELECT + " WHERE a.code = ?", code, "portal account")


def fetch_coded(db: Database, select: str, code: str, label: str) -> Row:
    return fetch_by_code(db, f"{select} WHERE x.code = ?", code, label, f"{label} code")


def require_active_account(db: Database, code: str) -> Row:
    account = fetch_account(db, code)
    if account["status"] != "active":
        raise StateError(f"portal account {code} is {account['status']}, not active")
    return account


def role_at_least(account: Row, role: str) -> bool:
    return ROLE_RANK[str(account["role"])] >= ROLE_RANK[role]


def require_role(account: Row, role: str, action: str) -> None:
    if not role_at_least(account, role):
        raise StateError(
            f"portal account {account['code']} is a {account['role']};"
            f" {action} needs {role} or above"
        )


def effective_access(db: Database, account: Row, site_id: int | None) -> str | None:
    """The account's access level at one site, or None for no access.

    Site grants, when any are active, are the whole scope: an
    account granted two sites reaches exactly those two, whatever
    its home site says. Without grants the home site (when set) is
    the scope; with neither, the account reaches every site of its
    customer. The role caps the level -- a viewer with an ``order``
    grant still only views -- and a grant caps it from the other
    side, so an approver granted ``view`` at a site cannot approve
    there. ``site_id`` of None is the customer-wide scope, reached
    only by unscoped accounts.
    """
    role_cap = {"viewer": "view", "orderer": "order", "approver": "approve", "admin": "approve"}[
        str(account["role"])
    ]
    grants = db.query(
        "SELECT site_id, access FROM portal_site_grants WHERE account_id = ? AND status = 'active'",
        (account["id"],),
    )
    if grants:
        if site_id is None:
            return None
        for grant in grants:
            if int(grant["site_id"]) == site_id:
                level = str(grant["access"])
                return level if ACCESS_RANK[level] <= ACCESS_RANK[role_cap] else role_cap
        return None
    home = account["site_id"]
    if home is not None and site_id != int(home):
        return None
    return role_cap


def require_access(db: Database, account: Row, site_id: int | None, level: str, action: str) -> str:
    """Refuse unless the account reaches ``level`` at the site."""
    granted = effective_access(db, account, site_id)
    if granted is None or ACCESS_RANK[granted] < ACCESS_RANK[level]:
        where = "customer-wide" if site_id is None else f"site id {site_id}"
        raise StateError(
            f"portal account {account['code']} has "
            f"{granted or 'no'} access {where}; {action} needs {level}"
        )
    return granted


def effective_range(effective_from: str, effective_to: str | None) -> tuple[date, date | None]:
    start = v.parse_date(effective_from, "effective from")
    end = v.parse_date(effective_to, "effective to") if effective_to else None
    if end is not None and end < start:
        raise ValidationError("effective to must not be before effective from")
    return start, end


def ranges_overlap(a_from: date, a_to: date | None, b_from: str, b_to: str | None) -> bool:
    """Inclusive date-range overlap; an open end reaches forever."""
    other_from = date.fromisoformat(b_from)
    other_to = date.fromisoformat(b_to) if b_to else date.max
    return a_from <= other_to and other_from <= (a_to or date.max)


def parse_moment_text(value: str, field: str = "placed at") -> tuple[date, str]:
    """An explicit ``YYYY-MM-DDTHH:MM`` moment as (day, HH:MM).

    Placement moments are supplied, never read from the clock, so
    window and cut-off decisions replay exactly in tests and audits.
    """
    moment = v.parse_moment(value, field)
    if moment.second or moment.microsecond:
        raise ValidationError(f"{field} must be whole minutes: {value!r}")
    return moment.date(), moment.strftime("%H:%M")


def add_days(day: date, days: int) -> date:
    return day + timedelta(days=days)


def create_row(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
) -> int:
    return create_coded(db, actor, table, entity, label, values, detail)


def insert_child_row(db: Database, table: str, values: Mapping[str, Any]) -> int:
    return insert_child(db, table, dict(values), CHILD_TABLES)


def list_rows(
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    return list_select(db, select, order_by, limit, *filters)


def audit(
    db: Database,
    actor: str,
    action: str,
    entity: str,
    row_id: int | None,
    detail: Mapping[str, object],
) -> None:
    db.audit(actor, action, entity, row_id, dict(detail))


def stamp() -> str:
    return utc_now()


def refuse_duplicate_email(db: Database, customer_id: int, email: str) -> None:
    """One live account per email per customer; closed frees it."""
    row = db.query_one(
        "SELECT code FROM portal_accounts WHERE customer_id = ? AND email = ?"
        " AND status <> 'closed'",
        (customer_id, email),
    )
    if row:
        raise ConflictError(f"email {email} already has portal account {row['code']}")
