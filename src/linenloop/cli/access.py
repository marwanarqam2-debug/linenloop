"""Access command groups: user, role, apikey, webhook, api.

Secrets cross the terminal exactly where the domain shows them once:
``apikey issue``/``rotate`` and ``webhook add`` print the plaintext
or secret in their result, and no list/show leaf can reproduce them.
Passwords passed with ``--password`` land in shell history; the flag
exists for scripted provisioning, and interactive operators should
prefer a password manager feeding the same flag from the environment.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, Any

from linenloop import (
    access_reports,
    api_keys,
    api_routes,
    api_server,
    openapi,
    rate_limit,
    roles,
    users,
    webhooks,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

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


# --- webhook ------------------------------------------------------------


def _webhook_add(db: Database, a: Args) -> Result:
    return webhooks.create_subscription(db, c.actor_from(a), a.code, a.url, a.events, a.secret), 0


def _webhook_show(db: Database, a: Args) -> Result:
    return webhooks.get_subscription(db, a.code), 0


def _webhook_list(db: Database, a: Args) -> Result:
    return webhooks.list_subscriptions(db, a.status, a.limit), 0


def _webhook_enqueue(db: Database, a: Args) -> Result:
    try:
        payload: Any = json.loads(a.payload)
    except ValueError:
        raise ValidationError("--payload must be a JSON object") from None
    if not isinstance(payload, dict):
        raise ValidationError("--payload must be a JSON object")
    return webhooks.enqueue(db, c.actor_from(a), a.event, a.entity, payload, a.at), 0


def _webhook_deliveries(db: Database, a: Args) -> Result:
    return webhooks.list_deliveries(db, a.subscription, a.status, a.limit), 0


def _webhook_due(db: Database, a: Args) -> Result:
    rows = webhooks.retry_due(db, a.at, a.limit)
    return rows, 1 if rows else 0


def _webhook_report(db: Database, a: Args) -> Result:
    rows = webhooks.delivery_report(db, a.period_start, a.period_end)
    dead = sum(int(row["deliveries"]) for row in rows if row["status"] == "dead")
    return rows, 1 if dead else 0


def _http_transport(url: str, body: str, headers: dict[str, str]) -> int:
    """Real transport for the CLI attempt leaf; tests inject fakes."""
    request = urllib.request.Request(  # noqa: S310 -- validated at subscription
        url, data=body.encode("utf-8"), headers=headers, method="POST"
    )
    try:
        # URL scheme/host were validated at subscription creation.
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
            return int(response.status)
    except urllib.error.HTTPError as exc:
        return int(exc.code)


def _webhook_attempt(db: Database, a: Args) -> Result:
    result = webhooks.attempt_delivery(db, c.actor_from(a), a.delivery_id, _http_transport, a.at)
    return result, 0 if result["status"] == "sent" else 1


def _register_webhook(groups: SubParsers) -> None:
    g = c.add_group(groups, "webhook", "webhook subscriptions and deliveries")
    c.register_table(
        g,
        {
            "add": (
                "subscribe a URL to events; secret shown once",
                _webhook_add,
                (req("--code"), req("--url"), req("--events"), "--secret"),
            ),
            "show": ("show one subscription (never the secret)", _webhook_show, ("code",)),
            "enqueue": (
                "fan an event out to matching subscriptions",
                _webhook_enqueue,
                (
                    req("--event"),
                    req("--entity"),
                    dft("--payload", "{}"),
                    req("--at"),
                ),
            ),
            "deliveries": (
                "list deliveries",
                _webhook_deliveries,
                ("--subscription", "--status", LIMIT),
            ),
            "due": (
                "deliveries due for an attempt (exit 1 when any)",
                _webhook_due,
                (req("--at"), LIMIT),
            ),
            "attempt": (
                "attempt one delivery over HTTP (exit 1 unless sent)",
                _webhook_attempt,
                (int_arg("--delivery-id"), req("--at")),
            ),
            "report": (
                "delivery counts (exit 1 when any dead)",
                _webhook_report,
                PERIOD,
            ),
        },
    )
    c.list_leaf(g, "list subscriptions", _webhook_list, "--status")
    c.code_leaf(g, "disable", "disable a subscription", webhooks.disable_subscription)
    c.code_leaf(g, "enable", "enable a subscription", webhooks.enable_subscription)


# --- api ----------------------------------------------------------------


def _api_routes(db: Database, a: Args) -> Result:
    return api_routes.list_routes(), 0


def _api_openapi(db: Database, a: Args) -> Result:
    if a.out:
        return openapi.write_openapi(a.out), 0
    return openapi.build_openapi(), 0


def _api_drift(db: Database, a: Args) -> Result:
    problems = openapi.openapi_drift()
    return [{"problem": problem} for problem in problems], 1 if problems else 0


def _api_usage(db: Database, a: Args) -> Result:
    return rate_limit.usage_report(db, a.period_start, a.period_end), 0


def _api_prune(db: Database, a: Args) -> Result:
    return rate_limit.prune_usage(db, c.actor_from(a), a.before), 0


def _api_summary(db: Database, a: Args) -> Result:
    return access_reports.access_summary(db, a.as_of), 0


def _api_dormant(db: Database, a: Args) -> Result:
    rows = access_reports.dormant_users(db, a.as_of, a.days)
    return rows, 1 if rows else 0


def _api_failed_logins(db: Database, a: Args) -> Result:
    rows = access_reports.failed_login_report(db, a.period_start, a.period_end)
    return rows, 1 if rows else 0


def _api_serve(db: Database, a: Args) -> Result:
    # Blocking by design; the handler's db is only for path discovery,
    # the server opens its own connection per request.
    api_server.serve(a.db, a.host, a.port)
    return {"served": a.db, "host": a.host, "port": a.port}, 0


def _register_api(groups: SubParsers) -> None:
    g = c.add_group(groups, "api", "HTTP API routes, OpenAPI, usage and serving")
    c.register_table(
        g,
        {
            "routes": ("the route table", _api_routes, ()),
            "openapi": (
                "print the OpenAPI document, or write it with --out",
                _api_openapi,
                ("--out",),
            ),
            "drift": ("OpenAPI versus route table (exit 1 on drift)", _api_drift, ()),
            "usage": ("requests per key per day", _api_usage, PERIOD),
            "prune-usage": (
                "delete usage buckets before a date",
                _api_prune,
                (req("--before"),),
            ),
            "summary": ("access headline counts", _api_summary, (req("--as-of"),)),
            "dormant": (
                "dormant users (exit 1 when any)",
                _api_dormant,
                (req("--as-of"), int_arg("--days", 90)),
            ),
            "failed-logins": (
                "failed logins by account (exit 1 when any)",
                _api_failed_logins,
                PERIOD,
            ),
            "serve": (
                "serve the HTTP API (blocking)",
                _api_serve,
                (
                    dft("--host", api_server.DEFAULT_HOST),
                    int_arg("--port", api_server.DEFAULT_PORT),
                ),
            ),
        },
    )


def register(groups: SubParsers) -> None:
    _register_user(groups)
    _register_role(groups)
    _register_apikey(groups)
    _register_webhook(groups)
    _register_api(groups)
