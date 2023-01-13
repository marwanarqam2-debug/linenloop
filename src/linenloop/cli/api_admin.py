"""API administration command groups: webhook, api."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, Any

from linenloop import access_reports, api_routes, api_server, openapi, rate_limit, webhooks
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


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
    _register_webhook(groups)
    _register_api(groups)
