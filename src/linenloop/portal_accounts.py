"""Portal accounts and site grants: who may act for a customer.

An account belongs to one customer, optionally homed at one site,
with a role -- viewer, orderer, approver, admin -- that caps what
it may do anywhere. Site grants narrow that further per site.
Accounts move invited -> active -> suspended -> active, and closed
is terminal: a returning person is a new account, so the trail of
the old one is never rewritten. Closing is refused while the
account has orders awaiting approval or live delegations, because
either would strand work nobody can decide.

Attribution, not authentication: an account code names who the
operator recorded as acting. It is not a login and proves nothing
about identity.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.portal_common import (
    ACCESS_LEVELS,
    ACCOUNT_STATUSES,
    ROLES,
    audit,
    create_row,
    customer_row,
    effective_access,
    fetch_account,
    insert_child_row,
    list_rows,
    refuse_duplicate_email,
    require_active_account,
    resolve_site,
    stamp,
)
from linenloop.records import check_transition, record_status_change

_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "invited": ("active", "closed"),
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}

_SELECT = (
    "SELECT a.*, cu.code AS customer_code, s.code AS site_code"
    " FROM portal_accounts a JOIN customers cu ON cu.id = a.customer_id"
    " LEFT JOIN customer_sites s ON s.id = a.site_id"
)


@mutation
def add_account(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    display_name: str,
    email: str,
    role: str,
    site_code: str = "",
    on: str = "",
) -> Row:
    """Invite a portal account for a customer, optionally site-homed."""
    code = v.require_code(code, "portal account code")
    role = v.require_choice(role, ROLES, "role")
    email = v.require_email(email)
    if not email:
        raise ValidationError("email must not be blank for a portal account")
    customer = customer_row(db, customer_code)
    if customer["status"] == "closed":
        raise StateError(f"customer {customer_code} is closed")
    site_id = None
    if site_code:
        site_id = int(resolve_site(db, customer_code, site_code)["id"])
    refuse_duplicate_email(db, int(customer["id"]), email)
    create_row(
        db,
        actor,
        "portal_accounts",
        "portal_account",
        "portal account",
        {
            "code": code,
            "customer_id": int(customer["id"]),
            "site_id": site_id,
            "display_name": v.require_text(display_name, "display name"),
            "email": email,
            "role": role,
            "status": "invited",
            "invited_by": actor,
            "created_at": stamp(),
            "status_changed_on": v.parse_date(on, "on").isoformat() if on else "",
        },
        {"code": code, "customer": customer_code, "role": role},
    )
    return get_account(db, code)


def get_account(db: Database, code: str) -> dict[str, object]:
    """One account with its active site grants named."""
    account = fetch_account(db, code)
    grants = db.query(
        "SELECT s.code AS site_code, g.access, g.status FROM portal_site_grants g"
        " JOIN customer_sites s ON s.id = g.site_id WHERE g.account_id = ?"
        " ORDER BY s.code",
        (account["id"],),
    )
    return {**account, "grants": grants}


def list_accounts(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    role: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, ACCOUNT_STATUSES, "status")
    if role is not None:
        role = v.require_choice(role, ROLES, "role")
    return list_rows(
        db,
        _SELECT,
        "a.code",
        limit,
        ("cu.code", customer_code),
        ("a.status", status),
        ("a.role", role),
    )


@mutation
def set_account_status(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    status = v.require_choice(status, ACCOUNT_STATUSES, "status")
    account = fetch_account(db, code)
    check_transition(str(account["status"]), status, _TRANSITIONS, "portal account", code)
    if status == "active":
        customer = customer_row(db, str(account["customer_code"]))
        if customer["status"] != "active":
            raise StateError(
                f"customer {account['customer_code']} is {customer['status']};"
                " portal accounts activate only for active customers"
            )
    if status == "closed":
        pending = db.query_one(
            "SELECT COUNT(*) AS n FROM portal_orders WHERE account_id = ?"
            " AND status = 'pending_approval'",
            (account["id"],),
        )
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM portal_delegations WHERE status = 'active'"
            " AND (from_account_id = ? OR to_account_id = ?)",
            (account["id"], account["id"]),
        )
        if pending and int(pending["n"]):
            raise ConflictError(
                f"portal account {code} has {pending['n']} order(s) awaiting"
                " approval; decide or cancel them before closing"
            )
        if live and int(live["n"]):
            raise ConflictError(
                f"portal account {code} has {live['n']} live delegation(s);"
                " revoke them before closing"
            )
    record_status_change(db, actor, "portal_accounts", "portal_account", code, account, status)
    if on:
        db.execute(
            "UPDATE portal_accounts SET status_changed_on = ? WHERE id = ?",
            (v.parse_date(on, "on").isoformat(), account["id"]),
        )
    return fetch_account(db, code)


@mutation
def grant_site(
    db: Database, actor: str, account_code: str, site_code: str, access: str
) -> dict[str, object]:
    """Grant (or re-grant) one site at an access level.

    The site must belong to the account's customer. Re-granting a
    revoked site reactivates the same row, so grant history is one
    row per site, not a pile of duplicates.
    """
    access = v.require_choice(access, ACCESS_LEVELS, "access")
    account = fetch_account(db, account_code)
    if account["status"] == "closed":
        raise StateError(f"portal account {account_code} is closed")
    site = resolve_site(db, str(account["customer_code"]), site_code)
    existing = db.query_one(
        "SELECT id, status, access FROM portal_site_grants WHERE account_id = ? AND site_id = ?",
        (account["id"], site["id"]),
    )
    if existing and existing["status"] == "active" and existing["access"] == access:
        raise ConflictError(
            f"portal account {account_code} already has {access} access to {site_code}"
        )
    if existing:
        db.execute(
            "UPDATE portal_site_grants SET access = ?, status = 'active',"
            " granted_by = ?, revoked_by = '', revoked_on = '' WHERE id = ?",
            (access, actor, existing["id"]),
        )
        grant_id = int(existing["id"])
    else:
        grant_id = insert_child_row(
            db,
            "portal_site_grants",
            {
                "account_id": int(account["id"]),
                "site_id": int(site["id"]),
                "access": access,
                "status": "active",
                "granted_by": actor,
                "created_at": stamp(),
            },
        )
    audit(
        db,
        actor,
        "portal_site_grant.grant",
        "portal_site_grant",
        grant_id,
        {"account": account_code, "site": site_code, "access": access},
    )
    return get_account(db, account_code)


@mutation
def revoke_site(
    db: Database, actor: str, account_code: str, site_code: str, on: str
) -> dict[str, object]:
    account = fetch_account(db, account_code)
    site = resolve_site(db, str(account["customer_code"]), site_code)
    grant = db.query_one(
        "SELECT id, status FROM portal_site_grants WHERE account_id = ? AND site_id = ?",
        (account["id"], site["id"]),
    )
    if grant is None or grant["status"] != "active":
        raise StateError(f"portal account {account_code} has no live grant for {site_code}")
    db.execute(
        "UPDATE portal_site_grants SET status = 'revoked', revoked_by = ?,"
        " revoked_on = ? WHERE id = ?",
        (actor, v.parse_date(on, "on").isoformat(), grant["id"]),
    )
    audit(
        db,
        actor,
        "portal_site_grant.revoke",
        "portal_site_grant",
        int(grant["id"]),
        {"account": account_code, "site": site_code},
    )
    return get_account(db, account_code)


def account_access(db: Database, account_code: str, site_code: str = "") -> dict[str, object]:
    """Effective access of an account at a site (or customer-wide)."""
    account = require_active_account(db, account_code)
    site_id = None
    if site_code:
        site_id = int(resolve_site(db, str(account["customer_code"]), site_code)["id"])
    return {
        "account": account_code,
        "customer_code": account["customer_code"],
        "site_code": site_code or None,
        "role": account["role"],
        "access": effective_access(db, account, site_id),
    }
