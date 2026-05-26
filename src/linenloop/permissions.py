"""The permission catalogue and the default role compositions.

Split out of :mod:`linenloop.roles` (round CA): permissions are code --
the closed set the software knows how to check, named ``area.action``
after the existing domains -- while roles are data operators compose
from this catalogue. Keeping the catalogue in its own module lets
callers validate, display and check permission names without importing
the role-mutation machinery. ``roles`` re-exports
every public name here, so existing import paths are unchanged.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from linenloop.users import get_user

__all__ = [
    "ADMIN_PERMISSION",
    "DEFAULT_ROLES",
    "PERMISSIONS",
    "effective_permissions",
    "has_permission",
    "permission_catalogue",
    "require_permission",
    "require_permission_name",
]

PERMISSIONS: tuple[str, ...] = (
    "customers.read",
    "customers.write",
    "items.read",
    "items.write",
    "contracts.read",
    "contracts.write",
    "deliveries.read",
    "deliveries.write",
    "invoices.read",
    "invoices.write",
    "purchasing.read",
    "purchasing.write",
    "people.read",
    "people.write",
    "plants.read",
    "plants.write",
    "inventory.read",
    "inventory.write",
    "finance.read",
    "finance.write",
    "reports.read",
    "admin.users",
    "admin.api_keys",
    "admin.webhooks",
    "admin.roles",
)
ADMIN_PERMISSION = "admin.users"

_READ = tuple(permission for permission in PERMISSIONS if permission.endswith(".read"))


def _areas(*names: str, write: bool = True) -> tuple[str, ...]:
    """Read (and optionally write) permissions for whole areas."""
    suffixes = ("read", "write") if write else ("read",)
    return tuple(f"{name}.{suffix}" for name in names for suffix in suffixes)


DEFAULT_ROLES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "admin": ("Administrator", "Every permission, including access administration", PERMISSIONS),
    "operator": (
        "Operator",
        "Day-to-day plant and customer operations",
        (
            *_areas("customers", "items", "contracts", "deliveries", "inventory", "plants"),
            "reports.read",
        ),
    ),
    "viewer": ("Viewer", "Read-only across operational areas", _READ),
    "finance": (
        "Finance",
        "Invoicing, purchasing and the ledger",
        (
            *_areas("invoices", "purchasing", "finance"),
            "customers.read",
            "contracts.read",
            "reports.read",
        ),
    ),
    "driver": (
        "Driver",
        "Route work: see and complete deliveries",
        ("deliveries.read", "deliveries.write", "customers.read", "items.read"),
    ),
}


def require_permission_name(permission: str) -> str:
    cleaned = permission.strip().lower()
    if cleaned not in PERMISSIONS:
        raise ValidationError(
            f"unknown permission: {permission!r} (catalogue: {', '.join(PERMISSIONS)})"
        )
    return cleaned


def permission_catalogue() -> list[dict[str, Any]]:
    """The catalogue as rows, grouped by area, for CLI and docs."""
    return [
        {
            "permission": permission,
            "area": permission.split(".")[0],
            "action": permission.split(".")[1],
        }
        for permission in PERMISSIONS
    ]


def effective_permissions(db: Database, user_code: str) -> list[str]:
    """Sorted permissions from every active role the user holds.

    A disabled user has no effective permissions whatever roles they
    hold: disabling is the kill switch and must not need role edits.
    """
    user = get_user(db, user_code)
    if user["status"] != "active":
        return []
    rows = db.query(
        "SELECT DISTINCT rp.permission FROM user_roles ur"
        " JOIN roles r ON r.id = ur.role_id AND r.status = 'active'"
        " JOIN role_permissions rp ON rp.role_id = r.id"
        " WHERE ur.user_id = ? ORDER BY rp.permission",
        (user["id"],),
    )
    return [str(row["permission"]) for row in rows]


def has_permission(db: Database, user_code: str, permission: str) -> bool:
    return require_permission_name(permission) in effective_permissions(db, user_code)


def require_permission(db: Database, user_code: str, permission: str) -> None:
    """Raise unless the user effectively holds ``permission``."""
    permission = require_permission_name(permission)
    if permission not in effective_permissions(db, user_code):
        raise StateError(f"user {user_code} lacks permission {permission}")
