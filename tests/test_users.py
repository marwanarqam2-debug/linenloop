"""Users: password policy, PBKDF2 storage, lockout, lifecycle."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import users
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.staff import add_staff

GOOD = "Correct-Horse-9"
AT = "2027-03-01T09:00"


def make_user(db: Database, code: str = "ada", **kwargs: object) -> dict[str, object]:
    kwargs.setdefault("password", GOOD)
    return users.create_user(db, ACTOR, code, "Ada Lovelace", **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("password", "code", "expected"),
    [
        ("Short-1", "ada", ["too_short"]),
        ("alllowercase9", "ada", ["mixed_classes"]),
        ("ALLUPPERCASE9", "ada", ["mixed_classes"]),
        ("12345678901", "ada", ["mixed_classes"]),
        ("ada", "ada", ["too_short", "equals_code", "mixed_classes"]),
        (" Long-Enough-9", "ada", ["edge_whitespace"]),
        (GOOD, "ada", []),
        ("passphrase with spaces 7", "ada", []),
    ],
)
def test_password_policy_names_failures(password: str, code: str, expected: list[str]) -> None:
    failures = users.password_policy_failures(password, code)
    assert [failure.split(":")[0] for failure in failures] == expected


def test_create_get_list_never_expose_password_material(db: Database) -> None:
    created = make_user(db, email="ada@example.com")
    assert created["code"] == "ada"
    assert created["status"] == "active"
    assert created["has_password"] == 1
    for row in (created, users.get_user(db, "ada"), users.list_users(db)[0]):
        assert "password_hash" not in row
        assert "password_salt" not in row
        assert "password_iterations" not in row
    stored = db.query_one("SELECT * FROM app_users WHERE code = 'ada'")
    assert stored is not None
    assert stored["password_hash"] != GOOD
    assert len(str(stored["password_hash"])) == 64
    assert len(str(stored["password_salt"])) == 32
    assert stored["password_iterations"] == users.PASSWORD_ITERATIONS


def test_same_password_hashes_differ_per_user(db: Database) -> None:
    make_user(db, "ada")
    make_user(db, "grace")
    rows = db.query("SELECT password_hash, password_salt FROM app_users ORDER BY code")
    assert rows[0]["password_salt"] != rows[1]["password_salt"]
    assert rows[0]["password_hash"] != rows[1]["password_hash"]


def test_create_without_password_cannot_log_in(db: Database) -> None:
    created = users.create_user(db, ACTOR, "nopw", "No Password")
    assert created["has_password"] == 0
    assert users.verify_password(db, "nopw", GOOD) is False
    result = users.authenticate(db, "nopw", GOOD, AT)
    assert result == {"code": "nopw", "ok": False, "reason": "no_password", "locked_until": ""}


def test_create_refuses_duplicates_and_bad_email(db: Database) -> None:
    make_user(db, email="ada@example.com")
    with pytest.raises(ConflictError, match="already exists"):
        make_user(db)
    with pytest.raises(ConflictError, match="email already belongs"):
        users.create_user(db, ACTOR, "other", "Other", email="ADA@example.com")
    with pytest.raises(ValidationError, match="not a valid email"):
        users.create_user(db, ACTOR, "third", "Third", email="not-an-email")
    with pytest.raises(ValidationError, match="password refused: too_short"):
        users.create_user(db, ACTOR, "fourth", "Fourth", password="tiny")  # noqa: S106


def test_staff_link_must_exist(db: Database) -> None:
    with pytest.raises(NotFoundError, match="no such staff member"):
        users.create_user(db, ACTOR, "ada", "Ada", staff_code="WSH-9")
    add_staff(db, ACTOR, "WSH-1", "Wren", "washer_operator")
    created = users.create_user(db, ACTOR, "ada", "Ada", staff_code="WSH-1")
    assert created["staff_code"] == "WSH-1"


def test_authenticate_success_stamps_and_audits(db: Database) -> None:
    make_user(db)
    result = users.authenticate(db, "ada", GOOD, AT)
    assert result == {"code": "ada", "ok": True, "reason": "ok", "locked_until": ""}
    row = users.get_user(db, "ada")
    assert row["last_login_at"] == "2027-03-01T09:00:00"
    assert row["failed_login_count"] == 0
    audit = db.query("SELECT actor, action FROM audit_log WHERE action = 'user.login'")
    assert audit == [{"actor": "ada", "action": "user.login"}]


def test_authenticate_unknown_and_disabled(db: Database) -> None:
    assert users.authenticate(db, "ghost", GOOD, AT)["reason"] == "unknown_user"
    make_user(db)
    users.disable_user(db, ACTOR, "ada")
    result = users.authenticate(db, "ada", GOOD, AT)
    assert result["ok"] is False
    assert result["reason"] == "disabled"
    failures = db.query(
        "SELECT actor FROM audit_log WHERE action = 'user.login_failed' ORDER BY id"
    )
    assert [row["actor"] for row in failures] == ["ghost", "ada"]


def test_lockout_after_five_failures_then_expiry(db: Database) -> None:
    make_user(db)
    for attempt in range(1, 6):
        result = users.authenticate(db, "ada", "Wrong-Horse-9", AT)
        assert result["ok"] is False
        assert result["reason"] == "bad_password"
        if attempt < 5:
            assert result["locked_until"] == ""
    assert result["locked_until"] == "2027-03-01T09:15:00"
    assert users.get_user(db, "ada")["failed_login_count"] == 5
    # Even the right password is refused while locked.
    locked = users.authenticate(db, "ada", GOOD, "2027-03-01T09:10")
    assert locked["reason"] == "locked"
    assert locked["locked_until"] == "2027-03-01T09:15:00"
    # After the lock expires the right password works and resets.
    assert users.authenticate(db, "ada", GOOD, "2027-03-01T09:15")["ok"] is True
    row = users.get_user(db, "ada")
    assert row["failed_login_count"] == 0
    assert row["locked_until"] == ""


def test_success_before_lockout_resets_counter(db: Database) -> None:
    make_user(db)
    users.authenticate(db, "ada", "Wrong-Horse-9", AT)
    users.authenticate(db, "ada", "Wrong-Horse-9", AT)
    assert users.get_user(db, "ada")["failed_login_count"] == 2
    assert users.authenticate(db, "ada", GOOD, AT)["ok"] is True
    assert users.get_user(db, "ada")["failed_login_count"] == 0


def test_set_password_and_unlock_clear_lockout(db: Database) -> None:
    make_user(db)
    for _ in range(5):
        users.authenticate(db, "ada", "Wrong-Horse-9", AT)
    users.unlock_user(db, ACTOR, "ada")
    assert users.authenticate(db, "ada", GOOD, AT)["ok"] is True
    with pytest.raises(StateError, match="not locked"):
        users.unlock_user(db, ACTOR, "ada")
    users.set_password(db, ACTOR, "ada", "New-Password-42")
    assert users.verify_password(db, "ada", GOOD) is False
    assert users.verify_password(db, "ada", "New-Password-42") is True
    with pytest.raises(ValidationError, match="mixed_classes"):
        users.set_password(db, ACTOR, "ada", "alllowercase99")


def test_disable_enable_and_update(db: Database) -> None:
    make_user(db, email="ada@example.com")
    assert users.disable_user(db, ACTOR, "ada")["status"] == "disabled"
    with pytest.raises(StateError, match="already disabled"):
        users.disable_user(db, ACTOR, "ada")
    assert [row["code"] for row in users.list_users(db, status="disabled")] == ["ada"]
    assert users.enable_user(db, ACTOR, "ada")["status"] == "active"
    updated = users.update_user(db, ACTOR, "ada", name="Ada L.", email="ada@new.example.com")
    assert updated["name"] == "Ada L."
    assert updated["email"] == "ada@new.example.com"
    with pytest.raises(StateError, match="nothing to change"):
        users.update_user(db, ACTOR, "ada")
    with pytest.raises(NotFoundError, match="no such user"):
        users.get_user(db, "ghost")
    with pytest.raises(ValidationError, match="status must be one of"):
        users.list_users(db, status="sleepy")
