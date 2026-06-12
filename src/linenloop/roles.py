"""Roles: operator compositions of the permission catalogue.

Permissions are code, not data (see :mod:`linenloop.permissions`,
whose public names are re-exported here); roles are data -- operators
compose them from the catalogue -- and users collect permissions
through every active role they hold. Two guards keep the system administrable: a role with
users cannot be deleted, and the last active holder of
``admin.users`` cannot lose it by revoke, unassign or role deletion
paths, because an access system nobody can administer is a lockout
with extra steps.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.permissions import (
    ADMIN_PERMISSION,
    DEFAULT_ROLES,
    PERMISSIONS,
    effective_permissions,
    has_permission,
    permission_catalogue,
    require_permission,
    require_permission_name,
)
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.users import get_user

# Catalogue and permission-check names are re-exported from permissions
# so ``linenloop.roles`` remains the single import path for callers.
__all__ = [
    "ADMIN_PERMISSION",
    "DEFAULT_ROLES",
    "PERMISSIONS",
    "ROLE_STATUSES",
    "assign_role",
    "create_role",
    "delete_role",
    "effective_permissions",
    "get_role",
    "grant_permission",
    "has_permission",
    "list_roles",
    "permission_catalogue",
    "require_permission",
    "require_permission_name",
    "revoke_permission",
    "role_permissions",
    "seed_default_roles",
    "set_role_status",
    "unassign_role",
    "user_role_codes",
]

ROLE_STATUSES = ("active", "disabled")


@mutation
def create_role(db: Database, actor: str, code: str, name: str, description: str = "") -> Row:
    code = v.require_code(code, "role code")
    ensure_new_code(db, "roles", code, "role")
    cursor = db.execute(
        "INSERT INTO roles (code, name, description, status, created_at)"
        " VALUES (?, ?, ?, 'active', ?)",
        (
            code,
            v.require_text(name, "name"),
            v.optional_text(description, "description"),
            utc_now(),
        ),
    )
    db.audit(actor, "role.create", "role", int(cursor.lastrowid or 0), {"code": code})
    return get_role(db, code)


def get_role(db: Database, code: str) -> Row:
    row = fetch_by_code(db, "SELECT * FROM roles WHERE code = ?", code, "role", "role code")
    row["permissions"] = ",".join(role_permissions(db, code))
    counts = db.query_one("SELECT COUNT(*) AS n FROM user_roles WHERE role_id = ?", (row["id"],))
    row["user_count"] = int(counts["n"]) if counts else 0
    return row


def list_roles(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, ROLE_STATUSES)
    rows = list_coded(db, "roles", limit, ("status", status))
    for row in rows:
        row["permissions"] = ",".join(role_permissions(db, str(row["code"])))
    return rows


def role_permissions(db: Database, role_code: str) -> list[str]:
    role = fetch_by_code(db, "SELECT id FROM roles WHERE code = ?", role_code, "role", "role code")
    rows = db.query(
        "SELECT permission FROM role_permissions WHERE role_id = ? ORDER BY permission",
        (role["id"],),
    )
    return [str(row["permission"]) for row in rows]


def user_role_codes(db: Database, user_code: str) -> list[str]:
    user = get_user(db, user_code)
    rows = db.query(
        "SELECT r.code FROM user_roles ur JOIN roles r ON r.id = ur.role_id"
        " WHERE ur.user_id = ? ORDER BY r.code",
        (user["id"],),
    )
    return [str(row["code"]) for row in rows]


def _admin_holders(db: Database) -> list[str]:
    rows = db.query(
        "SELECT u.code FROM app_users u"
        " JOIN user_roles ur ON ur.user_id = u.id"
        " JOIN roles r ON r.id = ur.role_id AND r.status = 'active'"
        " JOIN role_permissions rp ON rp.role_id = r.id AND rp.permission = ?"
        " WHERE u.status = 'active' ORDER BY u.code",
        (ADMIN_PERMISSION,),
    )
    return [str(row["code"]) for row in rows]


def _guard_last_admin(db: Database, losing_user_code: str | None) -> None:
    holders = _admin_holders(db)
    if losing_user_code is not None:
        holders = [code for code in holders if code != losing_user_code]
    if not holders:
        raise StateError(
            "refused: this would leave no active user holding admin.users;"
            " grant it to someone else first"
        )


@mutation
def grant_permission(db: Database, actor: str, role_code: str, permission: str) -> Row:
    permission = require_permission_name(permission)
    role = get_role(db, role_code)
    if permission in role_permissions(db, role_code):
        raise ConflictError(f"role {role_code} already holds {permission}")
    db.execute(
        "INSERT INTO role_permissions (role_id, permission) VALUES (?, ?)",
        (role["id"], permission),
    )
    db.audit(
        actor, "role.grant", "role", int(role["id"]), {"code": role_code, "permission": permission}
    )
    return get_role(db, role_code)


def _admin_holders_excluding(db: Database, role_id: int) -> int:
    """Active users holding admin.users through some other active role."""
    row = db.query_one(
        "SELECT COUNT(DISTINCT u.id) AS n FROM app_users u"
        " JOIN user_roles ur ON ur.user_id = u.id"
        " JOIN roles r ON r.id = ur.role_id AND r.status = 'active' AND r.id <> ?"
        " JOIN role_permissions rp ON rp.role_id = r.id AND rp.permission = ?"
        " WHERE u.status = 'active'",
        (role_id, ADMIN_PERMISSION),
    )
    return int(row["n"]) if row else 0


@mutation
def revoke_permission(db: Database, actor: str, role_code: str, permission: str) -> Row:
    permission = require_permission_name(permission)
    role = get_role(db, role_code)
    if permission not in role_permissions(db, role_code):
        raise StateError(f"role {role_code} does not hold {permission}")
    # Only a lockout if somebody currently relies on this role for
    # admin.users and no other active role would still grant it.
    if (
        permission == ADMIN_PERMISSION
        and _admin_holders_excluding(db, int(role["id"])) == 0
        and _admin_holders(db)
    ):
        raise StateError(
            "refused: revoking admin.users here would leave no active"
            " administrator; grant it elsewhere first"
        )
    db.execute(
        "DELETE FROM role_permissions WHERE role_id = ? AND permission = ?",
        (role["id"], permission),
    )
    db.audit(
        actor, "role.revoke", "role", int(role["id"]), {"code": role_code, "permission": permission}
    )
    return get_role(db, role_code)


@mutation
def assign_role(db: Database, actor: str, user_code: str, role_code: str) -> Row:
    user = get_user(db, user_code)
    role = get_role(db, role_code)
    if role_code in user_role_codes(db, user_code):
        raise ConflictError(f"user {user_code} already holds role {role_code}")
    db.execute("INSERT INTO user_roles (user_id, role_id) VALUES (?, ?)", (user["id"], role["id"]))
    db.audit(
        actor, "role.assign", "app_user", int(user["id"]), {"user": user_code, "role": role_code}
    )
    return {"user_code": user_code, "roles": ",".join(user_role_codes(db, user_code))}


@mutation
def unassign_role(db: Database, actor: str, user_code: str, role_code: str) -> Row:
    user = get_user(db, user_code)
    role = get_role(db, role_code)
    if role_code not in user_role_codes(db, user_code):
        raise StateError(f"user {user_code} does not hold role {role_code}")
    if ADMIN_PERMISSION in role_permissions(db, role_code):
        # The user may keep admin.users through another role; only
        # guard when this unassignment actually removes their hold.
        remaining = [
            code
            for code in user_role_codes(db, user_code)
            if code != role_code and ADMIN_PERMISSION in role_permissions(db, code)
        ]
        if not remaining and user_code in _admin_holders(db):
            _guard_last_admin(db, losing_user_code=user_code)
    db.execute("DELETE FROM user_roles WHERE user_id = ? AND role_id = ?", (user["id"], role["id"]))
    db.audit(
        actor, "role.unassign", "app_user", int(user["id"]), {"user": user_code, "role": role_code}
    )
    return {"user_code": user_code, "roles": ",".join(user_role_codes(db, user_code))}


@mutation
def delete_role(db: Database, actor: str, code: str) -> Row:
    """Delete an unused role; a role with users must be emptied first."""
    role = get_role(db, code)
    if int(role["user_count"]) > 0:
        raise ConflictError(
            f"role {code} still has {role['user_count']} user(s); unassign them before deleting"
        )
    db.execute("DELETE FROM role_permissions WHERE role_id = ?", (role["id"],))
    db.execute("DELETE FROM roles WHERE id = ?", (role["id"],))
    db.audit(actor, "role.delete", "role", int(role["id"]), {"code": code})
    return {"code": code, "deleted": 1}


@mutation
def set_role_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, ROLE_STATUSES, "status")
    role = get_role(db, code)
    if role["status"] == status:
        raise StateError(f"role {code} is already {status}")
    if (
        status == "disabled"
        and ADMIN_PERMISSION in role_permissions(db, code)
        and _admin_holders(db)
        and _admin_holders_excluding(db, int(role["id"])) == 0
    ):
        raise StateError("refused: disabling this role would leave no active administrator")
    db.execute("UPDATE roles SET status = ? WHERE id = ?", (status, role["id"]))
    db.audit(actor, "role.status", "role", int(role["id"]), {"from": role["status"], "to": status})
    return get_role(db, code)


@mutation
def seed_default_roles(db: Database, actor: str) -> list[Row]:
    """Create the five default roles if absent; never edits existing ones.

    Idempotent by design so it can run at install and after upgrades:
    an operator's edited ``operator`` role is theirs, and re-seeding
    must not silently widen or narrow it. Missing permissions on a
    pre-existing default role are likewise left alone and reported
    through the returned rows for the operator to judge.
    """
    created: list[str] = []
    for code, (name, description, permissions) in DEFAULT_ROLES.items():
        existing = db.query_one("SELECT id FROM roles WHERE code = ?", (code,))
        if existing is not None:
            continue
        cursor = db.execute(
            "INSERT INTO roles (code, name, description, status, created_at)"
            " VALUES (?, ?, ?, 'active', ?)",
            (code, name, description, utc_now()),
        )
        role_id = int(cursor.lastrowid or 0)
        for permission in permissions:
            db.execute(
                "INSERT INTO role_permissions (role_id, permission) VALUES (?, ?)",
                (role_id, permission),
            )
        created.append(code)
    if created:
        db.audit(actor, "role.seed", "role", None, {"created": ",".join(created)})
    return [get_role(db, code) for code in DEFAULT_ROLES]
