"""Internal error tracking: crashes are recorded, grouped, resolvable.

Domain errors (bad input, refused transitions) are answers, not bugs,
and never land here. Unexpected exceptions are fingerprinted by type
and message, counted across occurrences, and listed until an operator
marks them resolved. If ``LINENLOOP_ERROR_WEBHOOK_URL`` is set, each
new occurrence is also POSTed as JSON to that endpoint -- the shape a
webhook relay into an external tracker expects -- with a short timeout;
a failing webhook never masks the original error.
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.request
from collections.abc import Callable
from typing import Any

from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError

WEBHOOK_ENV = "LINENLOOP_ERROR_WEBHOOK_URL"


def fingerprint(error_type: str, message: str) -> str:
    return hashlib.sha256(f"{error_type}\n{message}".encode()).hexdigest()[:16]


def record_error(
    db: Database,
    command: str,
    actor: str,
    exc: BaseException,
    *,
    webhook_url: str | None = None,
    opener: Callable[..., Any] | None = None,
) -> Row:
    """Record one unexpected exception; returns the grouped event row."""
    error_type = type(exc).__name__
    message = str(exc)[:500]
    print_id = fingerprint(error_type, message)
    now = utc_now()
    with db.write():
        existing = db.query_one(
            "SELECT * FROM error_events WHERE fingerprint = ? AND status = 'open'",
            (print_id,),
        )
        if existing:
            db.execute(
                "UPDATE error_events SET occurrences = occurrences + 1,"
                " last_seen_at = ?, command = ?, actor = ? WHERE id = ?",
                (now, command, actor, existing["id"]),
            )
            event_id = int(existing["id"])
        else:
            cursor = db.execute(
                "INSERT INTO error_events (fingerprint, command, actor, error_type,"
                " message, first_seen_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (print_id, command, actor, error_type, message, now, now),
            )
            event_id = int(cursor.lastrowid or 0)
    event = get_error_event(db, event_id)
    url = webhook_url if webhook_url is not None else os.environ.get(WEBHOOK_ENV, "")
    if url:
        _post_webhook(url, event, opener)
    return event


def _post_webhook(url: str, event: Row, opener: Callable[..., Any] | None) -> bool:
    payload = json.dumps(
        {
            "service": "linenloop",
            "fingerprint": event["fingerprint"],
            "command": event["command"],
            "error_type": event["error_type"],
            "message": event["message"],
            "occurrences": event["occurrences"],
            "last_seen_at": event["last_seen_at"],
        }
    ).encode("utf-8")
    if not url.startswith(("https://", "http://")):
        return False
    # Scheme checked above: operator-configured http(s) webhook only.
    request = urllib.request.Request(  # noqa: S310
        url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        open_fn = opener or urllib.request.urlopen
        with open_fn(request, timeout=2) as response:
            return 200 <= int(response.status) < 300
    except Exception:
        # The webhook is best-effort; the recorded event is the truth.
        return False


def get_error_event(db: Database, event_id: int) -> Row:
    row = db.query_one("SELECT * FROM error_events WHERE id = ?", (event_id,))
    if row is None:
        raise NotFoundError(f"no such error event: {event_id}")
    return row


def list_error_events(db: Database, status: str | None = "open", limit: int = 100) -> list[Row]:
    return db.query(
        "SELECT * FROM error_events WHERE (? IS NULL OR status = ?)"
        " ORDER BY last_seen_at DESC, id DESC LIMIT ?",
        (status, status, limit),
    )


@mutation
def resolve_error_event(db: Database, actor: str, event_id: int) -> Row:
    event = get_error_event(db, event_id)
    if event["status"] != "open":
        raise StateError(f"error event {event_id} is already {event['status']}")
    db.execute(
        "UPDATE error_events SET status = 'resolved', resolved_by = ?,"
        " resolved_at = ? WHERE id = ?",
        (actor, utc_now(), event_id),
    )
    db.audit(actor, "error_event.resolve", "error_event", event_id, {})
    return get_error_event(db, event_id)
