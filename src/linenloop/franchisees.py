"""Franchisee registry: the royalty-bearing operators.

A franchisee is not a tenant. Tenants group data that must stay apart;
a franchisee is a commercial counterparty who operates plants and
territories under an agreement and pays royalty on a defined revenue
base. The registry therefore carries legal identity and a lifecycle
(prospect -> active -> suspended -> exited), and exiting is refused
while agreements or opening projects are still live, so an exited
franchisee never silently owns current obligations.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_coded_by_status,
    record_status_change,
)

ENTITY_KINDS = ("company", "partnership", "sole_trader", "cooperative")
FRANCHISEE_STATUSES = ("prospect", "active", "suspended", "exited")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "prospect": ("active", "exited"),
    "active": ("suspended", "exited"),
    "suspended": ("active", "exited"),
    "exited": (),
}

_SELECT = "SELECT * FROM franchisees"


@mutation
def add_franchisee(
    db: Database,
    actor: str,
    code: str,
    name: str,
    legal_name: str,
    entity_kind: str,
    contact_email: str = "",
    registration_ref: str = "",
) -> Row:
    """Register a prospect franchisee; legal name is stated, not assumed."""
    code = v.require_code(code, "franchisee code")
    ensure_new_code(db, "franchisees", code, "franchisee")
    cursor = db.execute(
        "INSERT INTO franchisees (code, name, legal_name, entity_kind,"
        " contact_email, registration_ref, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.require_text(legal_name, "legal name"),
            v.require_choice(entity_kind, ENTITY_KINDS, "entity kind"),
            v.require_email(contact_email, "contact email"),
            v.optional_text(registration_ref, "registration reference", 100),
            actor,
            utc_now(),
        ),
    )
    db.audit(actor, "franchisee.add", "franchisee", int(cursor.lastrowid or 0), {"code": code})
    return get_franchisee(db, code)


def get_franchisee(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE code = ?", code, "franchisee", "franchisee code")
    counts = db.query_one(
        "SELECT (SELECT COUNT(*) FROM franchise_agreements WHERE franchisee_id = ?) "
        "AS agreements, (SELECT COUNT(*) FROM franchise_agreements "
        "WHERE franchisee_id = ? AND status IN ('active', 'suspended')) AS live_agreements, "
        "(SELECT COUNT(*) FROM franchise_opening_projects WHERE franchisee_id = ? "
        "AND status NOT IN ('launched', 'abandoned')) AS open_projects",
        (row["id"], row["id"], row["id"]),
    )
    if counts:
        row.update(counts)
    return row


def list_franchisees(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    return list_coded_by_status(db, "franchisees", FRANCHISEE_STATUSES, status, limit)


@mutation
def set_franchisee_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, FRANCHISEE_STATUSES, "status")
    row = get_franchisee(db, code)
    check_transition(str(row["status"]), status, _TRANSITIONS, "franchisee", code)
    if status == "exited":
        if int(row["live_agreements"]) > 0:
            raise ConflictError(
                f"franchisee {code} still holds {row['live_agreements']} live "
                "agreement(s); terminate or transfer them before exit"
            )
        if int(row["open_projects"]) > 0:
            raise ConflictError(
                f"franchisee {code} still has {row['open_projects']} open "
                "opening project(s); launch or abandon them before exit"
            )
    record_status_change(db, actor, "franchisees", "franchisee", code, row, status)
    return get_franchisee(db, code)


def require_franchisee(db: Database, code: str, *statuses: str) -> Row:
    """Fetch a franchisee that must be in one of ``statuses`` (if given)."""
    from linenloop.errors import StateError

    row = get_franchisee(db, code)
    if statuses and row["status"] not in statuses:
        raise StateError(
            f"franchisee {code} is {row['status']}; this needs {' or '.join(statuses)}"
        )
    return row
