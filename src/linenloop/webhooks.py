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
import secrets
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, list_coded_columns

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
    return list_coded_columns(db, "webhook_subscriptions", _SAFE_COLUMNS, limit, ("status", status))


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
