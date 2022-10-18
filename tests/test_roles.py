"""Roles: catalogue, grants, assignment guards, seeded defaults."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import roles, users
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError


def make_user(db: Database, code: str) -> None:
    users.create_user(db, ACTOR, code, code.title())


def test_catalogue_covers_existing_domains() -> None:
    for permission in (
        "customers.read",
        "customers.write",
        "contracts.write",
        "deliveries.write",
        "invoices.read",
        "purchasing.write",
        "people.read",
        "finance.write",
        "reports.read",
        "admin.users",
        "admin.api_keys",
        "admin.webhooks",
    ):
        assert permission in roles.PERMISSIONS
    catalogue = roles.permission_catalogue()
    assert len(catalogue) == len(roles.PERMISSIONS)
    assert {"permission": "admin.users", "area": "admin", "action": "users"} in catalogue


def test_create_grant_revoke_role(db: Database) -> None:
    created = roles.create_role(db, ACTOR, "ops", "Operations", "Plant floor")
    assert created["permissions"] == ""
    assert created["user_count"] == 0
    granted = roles.grant_permission(db, ACTOR, "ops", "deliveries.write")
    assert granted["permissions"] == "deliveries.write"
    roles.grant_permission(db, ACTOR, "ops", "customers.read")
    assert roles.role_permissions(db, "ops") == ["customers.read", "deliveries.write"]
    with pytest.raises(ConflictError, match="already holds"):
        roles.grant_permission(db, ACTOR, "ops", "customers.read")
    with pytest.raises(ValidationError, match="unknown permission"):
        roles.grant_permission(db, ACTOR, "ops", "customers.delete")
    revoked = roles.revoke_permission(db, ACTOR, "ops", "customers.read")
    assert revoked["permissions"] == "deliveries.write"
    with pytest.raises(StateError, match="does not hold"):
        roles.revoke_permission(db, ACTOR, "ops", "customers.read")
    with pytest.raises(ConflictError, match="already exists"):
        roles.create_role(db, ACTOR, "ops", "Again")


def test_assign_effective_and_require(db: Database) -> None:
    make_user(db, "ada")
    roles.seed_default_roles(db, ACTOR)
    assert roles.effective_permissions(db, "ada") == []
    result = roles.assign_role(db, ACTOR, "ada", "driver")
    assert result == {"user_code": "ada", "roles": "driver"}
    assert roles.effective_permissions(db, "ada") == [
        "customers.read",
        "deliveries.read",
        "deliveries.write",
        "items.read",
    ]
    assert roles.has_permission(db, "ada", "deliveries.write") is True
    assert roles.has_permission(db, "ada", "finance.write") is False
    roles.require_permission(db, "ada", "deliveries.read")
    with pytest.raises(StateError, match=r"lacks permission finance\.write"):
        roles.require_permission(db, "ada", "finance.write")
    with pytest.raises(ConflictError, match="already holds role"):
        roles.assign_role(db, ACTOR, "ada", "driver")
    roles.assign_role(db, ACTOR, "ada", "viewer")
    assert "reports.read" in roles.effective_permissions(db, "ada")
    assert roles.unassign_role(db, ACTOR, "ada", "driver")["roles"] == "viewer"
    with pytest.raises(StateError, match="does not hold role"):
        roles.unassign_role(db, ACTOR, "ada", "driver")
    with pytest.raises(NotFoundError, match="no such role"):
        roles.assign_role(db, ACTOR, "ada", "ghost")


def test_disabled_user_and_role_grant_nothing(db: Database) -> None:
    make_user(db, "ada")
    roles.seed_default_roles(db, ACTOR)
    roles.assign_role(db, ACTOR, "ada", "operator")
    assert roles.effective_permissions(db, "ada")
    roles.set_role_status(db, ACTOR, "operator", "disabled")
    assert roles.effective_permissions(db, "ada") == []
    roles.set_role_status(db, ACTOR, "operator", "active")
    assert roles.effective_permissions(db, "ada")
    users.disable_user(db, ACTOR, "ada")
    assert roles.effective_permissions(db, "ada") == []
    with pytest.raises(StateError, match="already disabled"):
        _disable_twice(db)


def _disable_twice(db: Database) -> None:
    roles.set_role_status(db, ACTOR, "viewer", "disabled")
    roles.set_role_status(db, ACTOR, "viewer", "disabled")


def test_delete_role_with_users_refused(db: Database) -> None:
    make_user(db, "ada")
    roles.create_role(db, ACTOR, "ops", "Operations")
    roles.assign_role(db, ACTOR, "ada", "ops")
    with pytest.raises(ConflictError, match="still has 1 user"):
        roles.delete_role(db, ACTOR, "ops")
    roles.unassign_role(db, ACTOR, "ada", "ops")
    assert roles.delete_role(db, ACTOR, "ops") == {"code": "ops", "deleted": 1}
    with pytest.raises(NotFoundError, match="no such role"):
        roles.get_role(db, "ops")


def test_last_admin_guards(db: Database) -> None:
    make_user(db, "ada")
    make_user(db, "grace")
    roles.seed_default_roles(db, ACTOR)
    roles.assign_role(db, ACTOR, "ada", "admin")
    # Sole admin cannot be unassigned, revoked or disabled away.
    with pytest.raises(StateError, match=r"no active user holding admin\.users"):
        roles.unassign_role(db, ACTOR, "ada", "admin")
    with pytest.raises(StateError, match="leave no active administrator"):
        roles.revoke_permission(db, ACTOR, "admin", "admin.users")
    with pytest.raises(StateError, match="leave no active administrator"):
        roles.set_role_status(db, ACTOR, "admin", "disabled")
    # A second admin unlocks all three paths.
    roles.assign_role(db, ACTOR, "grace", "admin")
    assert roles.unassign_role(db, ACTOR, "ada", "admin")["roles"] == ""
    with pytest.raises(StateError, match="leave no active administrator"):
        roles.revoke_permission(db, ACTOR, "admin", "admin.users")


def test_admin_via_second_role_survives_unassign(db: Database) -> None:
    make_user(db, "ada")
    roles.seed_default_roles(db, ACTOR)
    roles.create_role(db, ACTOR, "root", "Root")
    roles.grant_permission(db, ACTOR, "root", "admin.users")
    roles.assign_role(db, ACTOR, "ada", "admin")
    roles.assign_role(db, ACTOR, "ada", "root")
    assert roles.unassign_role(db, ACTOR, "ada", "admin")["roles"] == "root"
    assert roles.has_permission(db, "ada", "admin.users") is True


def test_seed_default_roles_idempotent_and_non_destructive(db: Database) -> None:
    first = roles.seed_default_roles(db, ACTOR)
    assert [row["code"] for row in first] == ["admin", "operator", "viewer", "finance", "driver"]
    admin_permissions = roles.role_permissions(db, "admin")
    assert admin_permissions == sorted(roles.PERMISSIONS)
    assert roles.role_permissions(db, "viewer") == sorted(
        permission for permission in roles.PERMISSIONS if permission.endswith(".read")
    )
    # Operator edits survive a re-seed; nothing is duplicated.
    roles.revoke_permission(db, ACTOR, "operator", "reports.read")
    second = roles.seed_default_roles(db, ACTOR)
    assert len(second) == 5
    assert "reports.read" not in roles.role_permissions(db, "operator")
    assert len(roles.list_roles(db)) == 5
    assert [row["code"] for row in roles.list_roles(db, status="active")] == [
        "admin",
        "driver",
        "finance",
        "operator",
        "viewer",
    ]
