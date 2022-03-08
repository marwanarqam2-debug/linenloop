"""Customer contacts: who to call about what.

Contacts have a role (operations, billing, housekeeping, general) because
the person who signs invoices is rarely the person who meets the driver.
At most one active contact per customer and role is primary: making a new
contact primary demotes the previous one in the same transaction, so
"call the primary" always has exactly one answer. Contacts may attach to
a site for site-specific staff, or float at customer level.
"""

from __future__ import annotations

from linenloop.customers import get_customer
from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.sites import get_site
from linenloop.validation import (
    optional_text,
    require_choice,
    require_email,
    require_int,
    require_text,
)

CONTACT_ROLES = ("operations", "billing", "housekeeping", "general")
CONTACT_STATUSES = ("active", "inactive")


def _demote_primaries(db: Database, customer_id: int, role: str, keep_id: int | None) -> None:
    db.execute(
        "UPDATE contacts SET is_primary = 0"
        " WHERE customer_id = ? AND role = ? AND is_primary = 1"
        " AND (? IS NULL OR id != ?)",
        (customer_id, role, keep_id, keep_id),
    )


def add_contact(
    db: Database,
    actor: str,
    customer_code: str,
    name: str,
    role: str = "general",
    email: str = "",
    phone: str = "",
    site_code: str | None = None,
    primary: bool = False,
) -> Row:
    actor = require_actor(actor)
    role = require_choice(role, CONTACT_ROLES, "role")
    cleaned_email = require_email(email)
    cleaned_phone = optional_text(phone, "phone", 50)
    if not cleaned_email and not cleaned_phone:
        raise StateError("a contact needs an email address or a phone number")
    with db.write():
        customer = get_customer(db, customer_code)
        if customer["status"] == "closed":
            raise StateError(f"customer {customer_code} is closed")
        site_id = None
        if site_code:
            site_id = int(get_site(db, customer_code, site_code)["id"])
        cursor = db.execute(
            "INSERT INTO contacts (customer_id, site_id, name, role, email, phone,"
            " is_primary, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                customer["id"],
                site_id,
                require_text(name, "name"),
                role,
                cleaned_email,
                cleaned_phone,
                1 if primary else 0,
                utc_now(),
            ),
        )
        contact_id = int(cursor.lastrowid or 0)
        if primary:
            _demote_primaries(db, int(customer["id"]), role, contact_id)
        db.audit(
            actor,
            "contact.add",
            "contact",
            contact_id,
            {"customer": customer_code, "role": role, "primary": primary},
        )
    return get_contact(db, contact_id)


def get_contact(db: Database, contact_id: int) -> Row:
    require_int(contact_id, "contact id", minimum=1)
    row = db.query_one(
        "SELECT ct.*, cu.code AS customer_code, s.code AS site_code FROM contacts ct"
        " JOIN customers cu ON cu.id = ct.customer_id"
        " LEFT JOIN customer_sites s ON s.id = ct.site_id WHERE ct.id = ?",
        (contact_id,),
    )
    if row is None:
        raise NotFoundError(f"no such contact: {contact_id}")
    return row


def list_contacts(
    db: Database,
    customer_code: str | None = None,
    role: str | None = None,
    status: str | None = "active",
    limit: int = 500,
) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    if role is not None:
        role = require_choice(role, CONTACT_ROLES, "role")
    if status is not None:
        status = require_choice(status, CONTACT_STATUSES, "status")
    return db.query(
        "SELECT ct.*, cu.code AS customer_code, s.code AS site_code FROM contacts ct"
        " JOIN customers cu ON cu.id = ct.customer_id"
        " LEFT JOIN customer_sites s ON s.id = ct.site_id"
        " WHERE (? IS NULL OR cu.code = ?) AND (? IS NULL OR ct.role = ?)"
        " AND (? IS NULL OR ct.status = ?)"
        " ORDER BY cu.code, ct.role, ct.is_primary DESC, ct.name LIMIT ?",
        (customer_code, customer_code, role, role, status, status, limit),
    )


def primary_contact(db: Database, customer_code: str, role: str) -> Row:
    """The one contact to call for a role; refuses ambiguity and absence."""
    role = require_choice(role, CONTACT_ROLES, "role")
    rows = db.query(
        "SELECT ct.*, cu.code AS customer_code, s.code AS site_code FROM contacts ct"
        " JOIN customers cu ON cu.id = ct.customer_id"
        " LEFT JOIN customer_sites s ON s.id = ct.site_id"
        " WHERE cu.code = ? AND ct.role = ? AND ct.status = 'active' AND ct.is_primary = 1",
        (customer_code, role),
    )
    if not rows:
        raise NotFoundError(f"no primary {role} contact for {customer_code}")
    if len(rows) > 1:  # only reachable through data corruption; say so
        raise ConflictError(f"{customer_code} has {len(rows)} primary {role} contacts")
    return rows[0]


def set_primary_contact(db: Database, actor: str, contact_id: int) -> Row:
    actor = require_actor(actor)
    with db.write():
        contact = get_contact(db, contact_id)
        if contact["status"] != "active":
            raise StateError(f"contact {contact_id} is {contact['status']}")
        _demote_primaries(db, int(contact["customer_id"]), str(contact["role"]), contact_id)
        db.execute("UPDATE contacts SET is_primary = 1 WHERE id = ?", (contact_id,))
        db.audit(actor, "contact.primary", "contact", contact_id, {"role": contact["role"]})
    return get_contact(db, contact_id)


def deactivate_contact(db: Database, actor: str, contact_id: int) -> Row:
    actor = require_actor(actor)
    with db.write():
        contact = get_contact(db, contact_id)
        if contact["status"] == "inactive":
            raise StateError(f"contact {contact_id} is already inactive")
        # Deactivating the primary leaves the role without one; that is
        # visible through primary_contact failing, not hidden by silently
        # promoting whoever happens to be next.
        db.execute(
            "UPDATE contacts SET status = 'inactive', is_primary = 0 WHERE id = ?",
            (contact_id,),
        )
        db.audit(actor, "contact.deactivate", "contact", contact_id, {})
    return get_contact(db, contact_id)
