"""Webhooks: URL rules, signing, fan-out, backoff, death."""

from __future__ import annotations

import hashlib
import hmac
import json

import pytest

from conftest import ACTOR
from linenloop import webhook_deliveries, webhooks
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError

AT = "2027-03-01T09:00"
SIGNING = "a-very-long-signing-secret"


@pytest.mark.parametrize(
    "url",
    [
        "https://hooks.example.com/linenloop",
        "http://localhost:9000/hook",
        "http://127.0.0.1/hook",
    ],
)
def test_valid_webhook_urls(url: str) -> None:
    assert webhooks.validate_webhook_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.example.com/hook",
        "ftp://hooks.example.com/hook",
        "https://user:pass@hooks.example.com/hook",
        "https://hooks.example.com/hook#frag",
        "not-a-url",
        "",
    ],
)
def test_invalid_webhook_urls(url: str) -> None:
    with pytest.raises(ValidationError):
        webhooks.validate_webhook_url(url)


def test_sign_and_verify_payload() -> None:
    body = '{"event": "delivery.completed"}'
    expected = hmac.new(SIGNING.encode(), body.encode(), hashlib.sha256).hexdigest()
    assert webhooks.sign_payload(SIGNING, body) == expected
    assert webhooks.sign_payload(SIGNING, body.encode()) == expected
    assert webhooks.verify_signature(SIGNING, body, expected) is True
    assert webhooks.verify_signature(SIGNING, body, "0" * 64) is False
    assert webhooks.verify_signature("other-secret-value", body, expected) is False


def subscribe(db: Database, code: str = "HOOK-1", events: str = "delivery.completed") -> dict:
    return webhooks.create_subscription(
        db, ACTOR, code, "https://hooks.example.com/x", events, SIGNING
    )


def test_create_shows_secret_once(db: Database) -> None:
    created = subscribe(db)
    assert created["secret"] == SIGNING
    assert created["has_secret"] == 1
    generated = webhooks.create_subscription(
        db, ACTOR, "HOOK-2", "https://hooks.example.com/y", "*"
    )
    assert len(str(generated["secret"])) >= 32
    for row in (webhooks.get_subscription(db, "HOOK-1"), webhooks.list_subscriptions(db)[0]):
        assert "secret" not in row
    with pytest.raises(ValidationError, match="unknown event kind"):
        webhooks.create_subscription(db, ACTOR, "HOOK-3", "https://h.example.com", "nope")
    with pytest.raises(ValidationError, match="at least 16"):
        webhooks.create_subscription(db, ACTOR, "HOOK-3", "https://h.example.com", "*", "short")


def test_enqueue_fans_out_to_matching_active_only(db: Database) -> None:
    subscribe(db, "HOOK-1", "delivery.completed")
    subscribe(db, "HOOK-2", "*")
    subscribe(db, "HOOK-3", "invoice.issued")
    subscribe(db, "HOOK-4", "delivery.completed")
    webhooks.disable_subscription(db, ACTOR, "HOOK-4")
    created = webhook_deliveries.enqueue(
        db, ACTOR, "delivery.completed", "D-1", {"pieces": 100}, AT
    )
    assert [row["subscription_code"] for row in created] == ["HOOK-1", "HOOK-2"]
    delivery = created[0]
    assert delivery["status"] == "pending"
    assert delivery["attempts"] == 0
    assert delivery["next_attempt_at"] == "2027-03-01T09:00:00"
    payload = json.loads(str(delivery["payload"]))
    assert payload == {
        "data": {"pieces": 100},
        "entity_code": "D-1",
        "event": "delivery.completed",
        "occurred_at": "2027-03-01T09:00:00",
    }
    assert delivery["signature"] == webhooks.sign_payload(SIGNING, str(delivery["payload"]))
    assert webhook_deliveries.enqueue(db, ACTOR, "payment.received", "INV-1", {}, AT) == [
        row
        for row in webhook_deliveries.list_deliveries(db)
        if row["subscription_code"] == "HOOK-2" and row["event_kind"] == "payment.received"
    ]
    with pytest.raises(ValidationError, match="unknown event kind"):
        webhook_deliveries.enqueue(db, ACTOR, "nope", "D-1", {}, AT)


def test_attempt_success_sends_signed_headers(db: Database) -> None:
    subscribe(db)
    delivery = webhook_deliveries.enqueue(db, ACTOR, "delivery.completed", "D-1", {}, AT)[0]
    seen: dict[str, object] = {}

    def transport(url: str, body: str, headers: dict[str, str]) -> int:
        seen.update(url=url, body=body, headers=headers)
        return 204

    result = webhook_deliveries.attempt_delivery(db, ACTOR, int(delivery["id"]), transport, AT)
    assert result["status"] == "sent"
    assert result["attempts"] == 1
    assert result["sent_at"] == "2027-03-01T09:00:00"
    assert result["next_attempt_at"] == ""
    assert seen["url"] == "https://hooks.example.com/x"
    headers = seen["headers"]
    assert isinstance(headers, dict)
    assert headers["X-Linenloop-Event"] == "delivery.completed"
    assert headers["X-Linenloop-Signature"] == delivery["signature"]
    with pytest.raises(StateError, match="only pending or failed"):
        webhook_deliveries.attempt_delivery(db, ACTOR, int(delivery["id"]), transport, AT)


def test_attempt_backoff_schedule_and_death(db: Database) -> None:
    subscribe(db)
    delivery_id = int(
        webhook_deliveries.enqueue(db, ACTOR, "delivery.completed", "D-1", {}, AT)[0]["id"]
    )

    def failing(url: str, body: str, headers: dict[str, str]) -> int:
        return 500

    expected_next = [
        "2027-03-01T09:01:00",
        "2027-03-01T09:05:00",
        "2027-03-01T09:15:00",
        "2027-03-01T10:00:00",
    ]
    for index, next_at in enumerate(expected_next, start=1):
        result = webhook_deliveries.attempt_delivery(db, ACTOR, delivery_id, failing, AT)
        assert result["status"] == "failed"
        assert result["attempts"] == index
        assert result["last_error"] == "HTTP 500"
        assert result["next_attempt_at"] == next_at
    result = webhook_deliveries.attempt_delivery(db, ACTOR, delivery_id, failing, AT)
    assert result["status"] == "dead"
    assert result["attempts"] == 5
    assert result["next_attempt_at"] == ""
    with pytest.raises(StateError, match="dead"):
        webhook_deliveries.attempt_delivery(db, ACTOR, delivery_id, failing, AT)


def test_attempt_transport_exception_is_recorded(db: Database) -> None:
    subscribe(db)
    delivery_id = int(
        webhook_deliveries.enqueue(db, ACTOR, "delivery.completed", "D-1", {}, AT)[0]["id"]
    )

    def exploding(url: str, body: str, headers: dict[str, str]) -> int:
        raise ConnectionError("refused")

    result = webhook_deliveries.attempt_delivery(db, ACTOR, delivery_id, exploding, AT)
    assert result["status"] == "failed"
    assert result["last_error"] == "ConnectionError: refused"


def test_retry_due_and_report(db: Database) -> None:
    subscribe(db)
    first = webhook_deliveries.enqueue(db, ACTOR, "delivery.completed", "D-1", {}, AT)[0]
    webhook_deliveries.enqueue(db, ACTOR, "delivery.completed", "D-2", {}, "2027-03-01T12:00")
    due = webhook_deliveries.retry_due(db, "2027-03-01T10:00")
    assert [row["id"] for row in due] == [first["id"]]
    assert due[0]["subscription_url"] == "https://hooks.example.com/x"
    webhook_deliveries.attempt_delivery(db, ACTOR, int(first["id"]), lambda u, b, h: 200, AT)
    assert webhook_deliveries.retry_due(db, "2027-03-01T10:00") == []
    assert [row["id"] for row in webhook_deliveries.list_deliveries(db, status="sent")] == [
        first["id"]
    ]
    report = webhook_deliveries.delivery_report(db, "2020-01-01", "2030-01-01")
    by_status = {row["status"]: row["deliveries"] for row in report}
    assert by_status == {"pending": 1, "sent": 1}
    with pytest.raises(StateError, match="already disabled"):
        webhooks.disable_subscription(db, ACTOR, "HOOK-1")
        webhooks.disable_subscription(db, ACTOR, "HOOK-1")
