"""Webhook subscriptions and signed, retried deliveries.

Honest secret handling: HMAC signing needs the secret itself, so
unlike passwords and API keys it cannot be stored only as a hash.
It lives in its own column, is generated (or accepted) at creation
and shown exactly once in that return value, and is never selected
by get/list -- rows carry ``has_secret`` instead. The database file
is 0600 and snapshots contain the column, so both are credential
material; that is documented rather than disguised as encryption
with a key stored next to the data.

Delivery is explicit: ``enqueue`` fans an event out to matching
active subscriptions, ``attempt_delivery`` performs one attempt
through an injected transport (no network in this module, so tests
inject fakes and the CLI injects urllib). Failures back off
1/5/15/60/240 minutes and die after five attempts.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from collections.abc import Callable
from datetime import timedelta
from typing import Any
from urllib.parse import urlparse

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code

EVENT_KINDS = (
    "customer.created",
    "contract.activated",
    "delivery.dispatched",
    "delivery.completed",
    "invoice.issued",
    "payment.received",
    "user.disabled",
    "apikey.revoked",
)
SUBSCRIPTION_STATUSES = ("active", "disabled")
DELIVERY_STATUSES = ("pending", "sent", "failed", "dead")
MAX_ATTEMPTS = 5
BACKOFF_MINUTES = (1, 5, 15, 60, 240)
_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")

Transport = Callable[[str, str, dict[str, str]], int]

_SAFE_COLUMNS = "id, code, url, event_kinds, status, created_at, (secret <> '') AS has_secret"


def parse_event_kinds(event_kinds: str) -> list[str]:
    parts = [part.strip().lower() for part in event_kinds.split(",") if part.strip()]
    if not parts:
        raise ValidationError("event kinds must name at least one event or *")
    cleaned: list[str] = []
    for part in parts:
        if part != "*" and part not in EVENT_KINDS:
            raise ValidationError(
                f"unknown event kind: {part!r} (known: {', '.join(EVENT_KINDS)}, or *)"
            )
        if part not in cleaned:
            cleaned.append(part)
    return cleaned


def require_event_kind(event_kind: str) -> str:
    cleaned = event_kind.strip().lower()
    if cleaned not in EVENT_KINDS:
        raise ValidationError(f"unknown event kind: {event_kind!r}")
    return cleaned


def validate_webhook_url(url: str) -> str:
    """HTTPS anywhere; plain HTTP only to a local host (dev receivers).

    Credentials and fragments in the URL are refused: credentials
    would leak into logs and listings, and a fragment is never sent
    to a server, so its presence means the URL was pasted wrong.
    """
    cleaned = v.require_text(url, "url", 500)
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise ValidationError(f"url must be an https URL with a host: {url!r}")
    if parsed.scheme == "http" and parsed.hostname not in _LOCAL_HOSTS:
        raise ValidationError("http webhook URLs are only allowed for localhost receivers")
    if parsed.username or parsed.password:
        raise ValidationError("url must not embed credentials")
    if parsed.fragment:
        raise ValidationError("url must not carry a fragment")
    return cleaned


def sign_payload(secret: str, body: str | bytes) -> str:
    """Hex HMAC-SHA256 of the exact body bytes receivers will read."""
    raw = body.encode("utf-8") if isinstance(body, str) else body
    return hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()


def verify_signature(secret: str, body: str | bytes, signature: str) -> bool:
    return hmac.compare_digest(sign_payload(secret, body), signature.strip().lower())


@mutation
def create_subscription(
    db: Database,
    actor: str,
    code: str,
    url: str,
    event_kinds: str,
    secret: str | None = None,
) -> dict[str, Any]:
    """Create a subscription; the secret is returned this once only."""
    code = v.require_code(code, "webhook code")
    url = validate_webhook_url(url)
    kinds = parse_event_kinds(event_kinds)
    if secret is not None and len(secret) < 16:
        raise ValidationError("webhook secret must be at least 16 characters")
    ensure_new_code(db, "webhook_subscriptions", code, "webhook subscription")
    shown_secret = secret or secrets.token_urlsafe(32)
    cursor = db.execute(
        "INSERT INTO webhook_subscriptions (code, url, event_kinds, secret, status, created_at)"
        " VALUES (?, ?, ?, ?, 'active', ?)",
        (code, url, ",".join(kinds), shown_secret, utc_now()),
    )
    db.audit(
        actor,
        "webhook.create",
        "webhook_subscription",
        int(cursor.lastrowid or 0),
        {"code": code, "url": url, "event_kinds": ",".join(kinds)},
    )
    return {**get_subscription(db, code), "secret": shown_secret}


def get_subscription(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        f"SELECT {_SAFE_COLUMNS} FROM webhook_subscriptions WHERE code = ?",  # noqa: S608
        code,
        "webhook subscription",
        "webhook code",
    )


def list_subscriptions(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, SUBSCRIPTION_STATUSES)
    return db.query(
        f"SELECT {_SAFE_COLUMNS} FROM webhook_subscriptions"  # noqa: S608
        " WHERE (? IS NULL OR status = ?) ORDER BY code LIMIT ?",
        (status, status, limit),
    )


def _set_status(db: Database, actor: str, code: str, status: str) -> Row:
    subscription = get_subscription(db, code)
    if subscription["status"] == status:
        raise StateError(f"webhook subscription {code} is already {status}")
    db.execute(
        "UPDATE webhook_subscriptions SET status = ? WHERE id = ?",
        (status, subscription["id"]),
    )
    db.audit(
        actor,
        "webhook.status",
        "webhook_subscription",
        int(subscription["id"]),
        {"from": subscription["status"], "to": status},
    )
    return get_subscription(db, code)


@mutation
def disable_subscription(db: Database, actor: str, code: str) -> Row:
    return _set_status(db, actor, code, "disabled")


@mutation
def enable_subscription(db: Database, actor: str, code: str) -> Row:
    return _set_status(db, actor, code, "active")


def _matches(event_kinds: str, event_kind: str) -> bool:
    kinds = event_kinds.split(",")
    return "*" in kinds or event_kind in kinds


@mutation
def enqueue(
    db: Database,
    actor: str,
    event_kind: str,
    entity_code: str,
    payload: dict[str, Any],
    at: str,
) -> list[Row]:
    """Fan one event out to matching active subscriptions.

    The stored payload wraps the caller's dict with the event kind,
    entity and enqueue moment, serialised once with sorted keys --
    the signature covers those exact bytes, so what was signed is
    what a retry sends, however the caller's dict later mutates.
    Returns the created delivery rows (empty when nothing matches;
    an event nobody subscribes to is not an error).
    """
    event_kind = require_event_kind(event_kind)
    entity_code = v.require_code(entity_code, "entity code")
    moment = v.parse_moment(at, "enqueue time")
    body = json.dumps(
        {
            "event": event_kind,
            "entity_code": entity_code,
            "occurred_at": moment.isoformat(timespec="seconds"),
            "data": payload,
        },
        sort_keys=True,
    )
    subscriptions = db.query(
        "SELECT id, code, event_kinds, secret FROM webhook_subscriptions"
        " WHERE status = 'active' ORDER BY code"
    )
    created: list[Row] = []
    for subscription in subscriptions:
        if not _matches(str(subscription["event_kinds"]), event_kind):
            continue
        cursor = db.execute(
            "INSERT INTO webhook_deliveries (subscription_id, event_kind, entity_code,"
            " payload, signature, status, attempts, next_attempt_at, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'pending', 0, ?, ?)",
            (
                subscription["id"],
                event_kind,
                entity_code,
                body,
                sign_payload(str(subscription["secret"]), body),
                moment.isoformat(timespec="seconds"),
                utc_now(),
            ),
        )
        created.append(get_delivery(db, int(cursor.lastrowid or 0)))
    db.audit(
        actor,
        "webhook.enqueue",
        "webhook_delivery",
        None,
        {"event": event_kind, "entity": entity_code, "deliveries": len(created)},
    )
    return created


def get_delivery(db: Database, delivery_id: int) -> Row:
    v.require_int(delivery_id, "delivery id", minimum=1)
    row = db.query_one(
        "SELECT d.*, s.code AS subscription_code, s.url AS subscription_url"
        " FROM webhook_deliveries d"
        " JOIN webhook_subscriptions s ON s.id = d.subscription_id WHERE d.id = ?",
        (delivery_id,),
    )
    if row is None:
        raise NotFoundError(f"no such webhook delivery: {delivery_id}")
    return row


def list_deliveries(
    db: Database,
    subscription_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, DELIVERY_STATUSES)
    return db.query(
        "SELECT d.*, s.code AS subscription_code, s.url AS subscription_url"
        " FROM webhook_deliveries d"
        " JOIN webhook_subscriptions s ON s.id = d.subscription_id"
        " WHERE (? IS NULL OR s.code = ?) AND (? IS NULL OR d.status = ?)"
        " ORDER BY d.id LIMIT ?",
        (subscription_code, subscription_code, status, status, limit),
    )


def retry_due(db: Database, at: str, limit: int = 100) -> list[Row]:
    """Pending/failed deliveries whose next attempt is due by ``at``."""
    v.require_int(limit, "limit", 1, 10000)
    moment = v.parse_moment(at, "time").isoformat(timespec="seconds")
    return db.query(
        "SELECT d.*, s.code AS subscription_code, s.url AS subscription_url"
        " FROM webhook_deliveries d"
        " JOIN webhook_subscriptions s ON s.id = d.subscription_id"
        " WHERE d.status IN ('pending', 'failed') AND d.next_attempt_at <= ?"
        " AND s.status = 'active' ORDER BY d.next_attempt_at, d.id LIMIT ?",
        (moment, limit),
    )


@mutation
def attempt_delivery(
    db: Database, actor: str, delivery_id: int, transport: Transport, at: str
) -> Row:
    """Perform one delivery attempt through the injected transport.

    The transport receives (url, body, headers) and returns an HTTP
    status, or raises for a connection-level failure. 2xx is sent;
    anything else records the failure, schedules the next attempt by
    the backoff table, and marks the delivery dead on the fifth
    failure. The outcome is returned, not raised: a failed webhook
    is a recorded state, not an exception in the caller's work.
    """
    moment = v.parse_moment(at, "attempt time")
    delivery = get_delivery(db, delivery_id)
    if delivery["status"] not in ("pending", "failed"):
        raise StateError(
            f"webhook delivery {delivery_id} is {delivery['status']};"
            " only pending or failed deliveries can be attempted"
        )
    headers = {
        "Content-Type": "application/json",
        "X-Linenloop-Event": str(delivery["event_kind"]),
        "X-Linenloop-Signature": str(delivery["signature"]),
        "X-Linenloop-Delivery": str(delivery_id),
    }
    error = ""
    try:
        status_code = transport(
            str(delivery["subscription_url"]), str(delivery["payload"]), headers
        )
        if not 200 <= status_code < 300:
            error = f"HTTP {status_code}"
    except Exception as exc:  # transport failures are data, not crashes
        error = f"{type(exc).__name__}: {exc}"[:500]
    attempts = int(delivery["attempts"]) + 1
    if not error:
        db.execute(
            "UPDATE webhook_deliveries SET status = 'sent', attempts = ?,"
            " sent_at = ?, last_error = '', next_attempt_at = '' WHERE id = ?",
            (attempts, moment.isoformat(timespec="seconds"), delivery_id),
        )
        db.audit(actor, "webhook.sent", "webhook_delivery", delivery_id, {"attempts": attempts})
    elif attempts >= MAX_ATTEMPTS:
        db.execute(
            "UPDATE webhook_deliveries SET status = 'dead', attempts = ?,"
            " last_error = ?, next_attempt_at = '' WHERE id = ?",
            (attempts, error, delivery_id),
        )
        db.audit(
            actor,
            "webhook.dead",
            "webhook_delivery",
            delivery_id,
            {"attempts": attempts, "error": error},
        )
    else:
        delay = BACKOFF_MINUTES[min(attempts - 1, len(BACKOFF_MINUTES) - 1)]
        next_at = (moment + timedelta(minutes=delay)).isoformat(timespec="seconds")
        db.execute(
            "UPDATE webhook_deliveries SET status = 'failed', attempts = ?,"
            " last_error = ?, next_attempt_at = ? WHERE id = ?",
            (attempts, error, next_at, delivery_id),
        )
        db.audit(
            actor,
            "webhook.failed",
            "webhook_delivery",
            delivery_id,
            {"attempts": attempts, "error": error, "next_attempt_at": next_at},
        )
    return get_delivery(db, delivery_id)


def delivery_report(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Delivery counts by subscription, event and status in a period."""
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT s.code AS subscription_code, d.event_kind, d.status,"
        " COUNT(*) AS deliveries, SUM(d.attempts) AS attempts"
        " FROM webhook_deliveries d"
        " JOIN webhook_subscriptions s ON s.id = d.subscription_id"
        " WHERE substr(d.created_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY s.code, d.event_kind, d.status"
        " ORDER BY s.code, d.event_kind, d.status",
        (start.isoformat(), end.isoformat()),
    )
