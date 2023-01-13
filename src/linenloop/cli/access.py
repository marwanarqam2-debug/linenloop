"""Access command groups: user, role, apikey."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import access_reports, api_keys, roles, users
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


# --- user ---------------------------------------------------------------


def _user_add(db: Database, a: Args) -> Result:
    return users.create_user(
        db, c.actor_from(a), a.code, a.name, a.email or "", a.staff or "", a.password
    ), 0


def _user_show(db: Database, a: Args) -> Result:
    return users.get_user(db, a.code), 0


def _user_list(db: Database, a: Args) -> Result:
    return users.list_users(db, a.status, a.limit), 0


def _user_password(db: Database, a: Args) -> Result:
    return users.set_password(db, c.actor_from(a), a.code, a.password), 0


def _user_authenticate(db: Database, a: Args) -> Result:
    result = users.authenticate(db, a.code, a.password, a.at)
    return result, 0 if result["ok"] else 1


def _user_update(db: Database, a: Args) -> Result:
    return users.update_user(db, c.actor_from(a), a.code, a.name, a.email, a.staff), 0


def _register_user(groups: SubParsers) -> None:
    g = c.add_group(groups, "user", "application users and password authentication")
    c.register_table(
        g,
        {
            "add": (
                "create a user (password optional; unset means cannot log in)",
                _user_add,
                (
                    req("--code"),
                    req("--name"),
                    dft("--email", ""),
                    "--staff",
                    "--password",
                ),
            ),
            "show": ("show one user (never any password material)", _user_show, ("code",)),
            "passwd": (
                "set/reset a password (clears lockout)",
                _user_password,
                ("code", req("--password")),
            ),
            "authenticate": (
                "try a login at a moment (exit 1 when refused)",
                _user_authenticate,
                ("code", req("--password"), req("--at")),
            ),
            "update": (
                "rename, re-email or relink to staff",
                _user_update,
                ("code", "--name", "--email", "--staff"),
            ),
        },
    )
    c.list_leaf(g, "list users", _user_list, "--status")
    c.code_leaf(g, "disable", "disable a user", users.disable_user)
    c.code_leaf(g, "enable", "enable a user", users.enable_user)
    c.code_leaf(g, "unlock", "clear a login lockout", users.unlock_user)


# --- role ---------------------------------------------------------------


def _role_add(db: Database, a: Args) -> Result:
    return roles.create_role(db, c.actor_from(a), a.code, a.name, a.description), 0


def _role_show(db: Database, a: Args) -> Result:
    return roles.get_role(db, a.code), 0


def _role_list(db: Database, a: Args) -> Result:
    return roles.list_roles(db, a.status, a.limit), 0


def _role_grant(db: Database, a: Args) -> Result:
    return roles.grant_permission(db, c.actor_from(a), a.code, a.permission), 0


def _role_revoke(db: Database, a: Args) -> Result:
    return roles.revoke_permission(db, c.actor_from(a), a.code, a.permission), 0


def _role_assign(db: Database, a: Args) -> Result:
    return roles.assign_role(db, c.actor_from(a), a.user, a.code), 0


def _role_unassign(db: Database, a: Args) -> Result:
    return roles.unassign_role(db, c.actor_from(a), a.user, a.code), 0


def _role_permissions(db: Database, a: Args) -> Result:
    return roles.permission_catalogue(), 0


def _role_effective(db: Database, a: Args) -> Result:
    permissions = roles.effective_permissions(db, a.user)
    return {
        "user_code": a.user,
        "roles": ",".join(roles.user_role_codes(db, a.user)),
        "permissions": ",".join(permissions),
        "permission_count": len(permissions),
    }, 0


def _role_seed(db: Database, a: Args) -> Result:
    return roles.seed_default_roles(db, c.actor_from(a)), 0


def _role_matrix(db: Database, a: Args) -> Result:
    return access_reports.permission_matrix(db), 0


def _register_role(groups: SubParsers) -> None:
    g = c.add_group(groups, "role", "roles and the permission catalogue")
    c.register_table(
        g,
        {
            "add": (
                "create a role",
                _role_add,
                (req("--code"), req("--name"), dft("--description", "")),
            ),
            "show": ("show one role with its permissions", _role_show, ("code",)),
            "grant": (
                "grant a permission to a role",
                _role_grant,
                ("code", req("--permission")),
            ),
            "revoke": (
                "revoke a permission from a role",
                _role_revoke,
                ("code", req("--permission")),
            ),
            "assign": (
                "assign a role to a user",
                _role_assign,
                ("code", req("--user")),
            ),
            "unassign": (
                "remove a role from a user",
                _role_unassign,
                ("code", req("--user")),
            ),
            "permissions": ("the permission catalogue", _role_permissions, ()),
            "effective": (
                "a user's effective permissions",
                _role_effective,
                (req("--user"),),
            ),
            "seed-defaults": (
                "create admin/operator/viewer/finance/driver if absent",
                _role_seed,
                (),
            ),
            "matrix": ("users x roles permission matrix", _role_matrix, ()),
        },
    )
    c.list_leaf(g, "list roles", _role_list, "--status")
    c.code_leaf(g, "delete", "delete an unused role", roles.delete_role)


# --- apikey -------------------------------------------------------------


def _key_issue(db: Database, a: Args) -> Result:
    return api_keys.issue_api_key(
        db, c.actor_from(a), a.code, a.user, a.name, a.scopes, a.expires_on
    ), 0


def _key_show(db: Database, a: Args) -> Result:
    return api_keys.get_api_key(db, a.code), 0


def _key_list(db: Database, a: Args) -> Result:
    return api_keys.list_api_keys(db, a.user, a.status, a.limit), 0


def _key_rotate(db: Database, a: Args) -> Result:
    return api_keys.rotate_api_key(db, c.actor_from(a), a.code, a.new_code, a.expires_on), 0


def _key_expiring(db: Database, a: Args) -> Result:
    rows = api_keys.expiring_keys(db, a.as_of, a.within_days)
    return rows, 1 if rows else 0


def _key_authenticate(db: Database, a: Args) -> Result:
    result = api_keys.authenticate_key(db, a.plaintext, a.scope, a.on_date)
    return result, 0 if result["ok"] else 1


def _register_apikey(groups: SubParsers) -> None:
    g = c.add_group(groups, "apikey", "scoped API keys (plaintext shown once)")
    c.register_table(
        g,
        {
            "issue": (
                "issue a key; plaintext is in this output only",
                _key_issue,
                (
                    req("--code"),
                    req("--user"),
                    req("--name"),
                    dft("--scopes", "read"),
                    "--expires-on",
                ),
            ),
            "show": ("show one key (never the hash)", _key_show, ("code",)),
            "rotate": (
                "revoke and reissue with the same scopes",
                _key_rotate,
                ("code", req("--new-code"), "--expires-on"),
            ),
            "expiring": (
                "keys expiring soon (exit 1 when any)",
                _key_expiring,
                (req("--as-of"), int_arg("--within-days", 30)),
            ),
            "authenticate": (
                "check a presented key (exit 1 when refused)",
                _key_authenticate,
                (req("--plaintext"), "--scope", "--on-date"),
            ),
        },
    )
    c.list_leaf(g, "list API keys", _key_list, "--user", "--status")
    c.code_leaf(g, "revoke", "revoke an API key", api_keys.revoke_api_key)


def register(groups: SubParsers) -> None:
    _register_user(groups)
    _register_role(groups)
    _register_apikey(groups)
