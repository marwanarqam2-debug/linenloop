"""API keys: issuance, scopes, authentication, rotation, expiry."""

from __future__ import annotations

import hashlib

import pytest

from conftest import ACTOR
from linenloop import api_keys, users
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


@pytest.fixture()
def owner(db: Database) -> str:
    users.create_user(db, ACTOR, "ada", "Ada")
    return "ada"


@pytest.mark.parametrize(
    ("scopes", "required", "expected"),
    [
        ("read", "customers.read", True),
        ("read", "customers.write", False),
        ("read", "reports.read", True),
        ("read", "admin.users", False),
        ("write", "deliveries.write", True),
        ("write", "deliveries.read", True),
        ("write", "admin.users", False),
        ("*", "admin.users", True),
        ("customers.*", "customers.write", True),
        ("customers.*", "items.read", False),
        ("customers.read,invoices.read", "invoices.read", True),
        ("customers.read", "customers.write", False),
    ],
)
def test_scope_allows(scopes: str, required: str, expected: bool) -> None:
    assert api_keys.scope_allows(scopes, required) is expected


def test_parse_scopes_normalises_and_refuses() -> None:
    assert api_keys.parse_scopes(" Read, customers.read ,read") == ["read", "customers.read"]
    with pytest.raises(ValidationError, match="at least one"):
        api_keys.parse_scopes(" , ")
    with pytest.raises(ValidationError, match="unknown scope"):
        api_keys.parse_scopes("customers.delete")
    with pytest.raises(ValidationError, match="unknown scope"):
        api_keys.parse_scopes("nope.*")


def test_issue_shows_plaintext_once_and_hashes_at_rest(db: Database, owner: str) -> None:
    issued = api_keys.issue_api_key(
        db, ACTOR, "KEY-1", owner, "Dashboard", "customers.read,read", "2027-12-31"
    )
    plaintext = str(issued["plaintext"])
    assert plaintext.startswith("llk_")
    assert issued["key_prefix"] == plaintext[:12]
    assert issued["scopes"] == "customers.read,read"
    assert issued["status"] == "active"
    assert issued["expires_on"] == "2027-12-31"
    stored = db.query_one("SELECT key_hash FROM api_keys WHERE code = 'KEY-1'")
    assert stored is not None
    assert stored["key_hash"] == hashlib.sha256(plaintext.encode()).hexdigest()
    for row in (api_keys.get_api_key(db, "KEY-1"), api_keys.list_api_keys(db)[0]):
        assert "key_hash" not in row
        assert "plaintext" not in row
    with pytest.raises(ConflictError, match="already exists"):
        api_keys.issue_api_key(db, ACTOR, "KEY-1", owner, "Again")


def test_issue_refuses_disabled_owner_and_bad_scope(db: Database, owner: str) -> None:
    users.disable_user(db, ACTOR, owner)
    with pytest.raises(StateError, match="disabled"):
        api_keys.issue_api_key(db, ACTOR, "KEY-1", owner, "Dashboard")
    users.enable_user(db, ACTOR, owner)
    with pytest.raises(ValidationError, match="unknown scope"):
        api_keys.issue_api_key(db, ACTOR, "KEY-1", owner, "Dashboard", "everything")


def test_authenticate_key_outcomes(db: Database, owner: str) -> None:
    issued = api_keys.issue_api_key(db, ACTOR, "KEY-1", owner, "Dashboard", "customers.read")
    plaintext = str(issued["plaintext"])
    ok = api_keys.authenticate_key(db, plaintext, "customers.read", "2027-03-01")
    assert ok == {
        "ok": True,
        "reason": "ok",
        "key_code": "KEY-1",
        "user_code": "ada",
        "scopes": "customers.read",
    }
    row = api_keys.get_api_key(db, "KEY-1")
    assert row["use_count"] == 1
    assert row["last_used_at"] != ""
    assert api_keys.authenticate_key(db, plaintext, "customers.write")["reason"] == (
        "insufficient_scope"
    )
    assert api_keys.authenticate_key(db, "llk_not-a-real-key-at-all")["reason"] == "unknown_key"
    assert api_keys.authenticate_key(db, "garbage")["reason"] == "unknown_key"
    assert api_keys.authenticate_key(db, "")["reason"] == "unknown_key"
    # Failed checks do not count as use.
    assert api_keys.get_api_key(db, "KEY-1")["use_count"] == 1


def test_revoked_expired_and_disabled_owner_keys_refuse(db: Database, owner: str) -> None:
    first = api_keys.issue_api_key(db, ACTOR, "KEY-1", owner, "One")
    api_keys.revoke_api_key(db, ACTOR, "KEY-1")
    assert api_keys.authenticate_key(db, str(first["plaintext"]))["reason"] == "revoked"
    with pytest.raises(StateError, match="already revoked"):
        api_keys.revoke_api_key(db, ACTOR, "KEY-1")

    second = api_keys.issue_api_key(db, ACTOR, "KEY-2", owner, "Two", "read", "2027-03-31")
    assert api_keys.authenticate_key(db, str(second["plaintext"]), None, "2027-03-31")["ok"]
    expired = api_keys.authenticate_key(db, str(second["plaintext"]), None, "2027-04-01")
    assert expired["reason"] == "expired"
    assert api_keys.get_api_key(db, "KEY-2")["status"] == "expired"

    third = api_keys.issue_api_key(db, ACTOR, "KEY-3", owner, "Three")
    users.disable_user(db, ACTOR, owner)
    assert api_keys.authenticate_key(db, str(third["plaintext"]))["reason"] == "owner_disabled"
    assert [row["code"] for row in api_keys.list_api_keys(db, status="revoked")] == ["KEY-1"]
    assert [row["code"] for row in api_keys.list_api_keys(db, user_code="ada")] == [
        "KEY-1",
        "KEY-2",
        "KEY-3",
    ]


def test_rotate_replaces_and_links(db: Database, owner: str) -> None:
    issued = api_keys.issue_api_key(
        db, ACTOR, "KEY-1", owner, "Dashboard", "invoices.read", "2027-12-31"
    )
    rotated = api_keys.rotate_api_key(db, ACTOR, "KEY-1", "KEY-2")
    assert rotated["code"] == "KEY-2"
    assert rotated["rotated_from_code"] == "KEY-1"
    assert rotated["scopes"] == "invoices.read"
    assert rotated["expires_on"] == "2027-12-31"
    assert rotated["plaintext"] != issued["plaintext"]
    assert api_keys.get_api_key(db, "KEY-1")["status"] == "revoked"
    assert api_keys.authenticate_key(db, str(issued["plaintext"]))["reason"] == "revoked"
    assert api_keys.authenticate_key(db, str(rotated["plaintext"]), "invoices.read")["ok"]
    with pytest.raises(StateError, match="only active keys rotate"):
        api_keys.rotate_api_key(db, ACTOR, "KEY-1", "KEY-3")


def test_expiring_keys_report(db: Database, owner: str) -> None:
    api_keys.issue_api_key(db, ACTOR, "KEY-1", owner, "Soon", "read", "2027-03-20")
    api_keys.issue_api_key(db, ACTOR, "KEY-2", owner, "Later", "read", "2027-09-01")
    api_keys.issue_api_key(db, ACTOR, "KEY-3", owner, "Never", "read")
    api_keys.issue_api_key(db, ACTOR, "KEY-4", owner, "Past", "read", "2027-02-01")
    rows = api_keys.expiring_keys(db, "2027-03-01", 30)
    assert [(row["code"], row["days_left"]) for row in rows] == [
        ("KEY-4", -28),
        ("KEY-1", 19),
    ]
