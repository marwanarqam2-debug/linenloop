"""Application users: password authentication and lockout.

This is the authentication layer the audit actor never claimed to be.
Passwords are never stored or returned: only a PBKDF2-HMAC-SHA256
digest with a per-user random salt and the iteration count used, so
the cost factor can be raised later without invalidating old hashes
(verification replays the recorded count). Comparison is constant
time. Five consecutive failures lock the account for fifteen
minutes; a success clears the counter. ``authenticate`` returns a
result dict instead of raising for a bad password, because the
failure itself must commit (counter, audit) -- raising inside the
mutation transaction would roll back exactly the evidence we keep.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code

USER_STATUSES = ("active", "disabled")
PASSWORD_ITERATIONS = 210_000
MIN_PASSWORD_LENGTH = 10
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15
_SALT_BYTES = 16

# Safe projection: hash, salt and iteration count never leave the
# module through get/list; only the fact a password is set is shown.
_SAFE_COLUMNS = (
    "id, code, name, email, staff_code, status, failed_login_count,"
    " locked_until, last_login_at, password_changed_at, created_at,"
    " (password_hash <> '') AS has_password"
)


def password_policy_failures(password: str, code: str) -> list[str]:
    """Named policy failures for a candidate password; empty means OK.

    Names are stable machine-readable tokens (``too_short`` and so on)
    followed by the human rule, so a UI can map them without parsing
    prose. Mixed classes: at least three of lower/upper/digit/symbol,
    which refuses ``password123`` style single-pattern choices while
    still allowing a long passphrase with digits.
    """
    failures: list[str] = []
    if len(password) < MIN_PASSWORD_LENGTH:
        failures.append(f"too_short: at least {MIN_PASSWORD_LENGTH} characters")
    if password.lower() == code.strip().lower():
        failures.append("equals_code: password must not equal the user code")
    classes = {
        "lowercase": any(char.islower() for char in password),
        "uppercase": any(char.isupper() for char in password),
        "digit": any(char.isdigit() for char in password),
        "symbol": any(not char.isalnum() for char in password),
    }
    present = sum(1 for ok in classes.values() if ok)
    if present < 3:
        missing = ", ".join(name for name, ok in classes.items() if not ok)
        failures.append(f"mixed_classes: use at least three character classes (missing {missing})")
    if password.strip() != password:
        failures.append("edge_whitespace: no leading or trailing whitespace")
    return failures


def _hash_password(password: str, salt_hex: str, iterations: int) -> str:
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), iterations
    )
    return digest.hex()


def _store_password(db: Database, user_id: int, password: str) -> None:
    salt_hex = secrets.token_hex(_SALT_BYTES)
    db.execute(
        "UPDATE app_users SET password_hash = ?, password_salt = ?,"
        " password_iterations = ?, password_changed_at = ?,"
        " failed_login_count = 0, locked_until = '' WHERE id = ?",
        (
            _hash_password(password, salt_hex, PASSWORD_ITERATIONS),
            salt_hex,
            PASSWORD_ITERATIONS,
            utc_now(),
            user_id,
        ),
    )


def _check_email_free(db: Database, email: str, exclude_id: int | None = None) -> None:
    if not email:
        return
    row = db.query_one("SELECT id, code FROM app_users WHERE lower(email) = lower(?)", (email,))
    if row is not None and int(row["id"]) != exclude_id:
        raise ConflictError(f"email already belongs to user {row['code']}: {email}")


def _check_staff_link(db: Database, staff_code: str) -> str:
    cleaned = v.optional_text(staff_code, "staff code", 64)
    if not cleaned:
        return ""
    cleaned = v.require_code(cleaned, "staff code")
    if db.query_one("SELECT id FROM staff WHERE code = ?", (cleaned,)) is None:
        raise NotFoundError(f"no such staff member: {cleaned}")
    return cleaned


@mutation
def create_user(
    db: Database,
    actor: str,
    code: str,
    name: str,
    email: str = "",
    staff_code: str = "",
    password: str | None = None,
) -> Row:
    """Create a user, optionally with an initial password.

    Without a password the account exists for role/key ownership but
    cannot log in until ``set_password`` runs; that state is explicit
    (``has_password`` is 0) rather than a guessable default password.
    """
    code = v.require_code(code, "user code")
    name = v.require_text(name, "name")
    email = v.require_email(email)
    staff_code = _check_staff_link(db, staff_code)
    if password is not None:
        failures = password_policy_failures(password, code)
        if failures:
            raise ValidationError("password refused: " + "; ".join(failures))
    ensure_new_code(db, "app_users", code, "user")
    _check_email_free(db, email)
    cursor = db.execute(
        "INSERT INTO app_users (code, name, email, staff_code, status, created_at)"
        " VALUES (?, ?, ?, ?, 'active', ?)",
        (code, name, email, staff_code, utc_now()),
    )
    user_id = int(cursor.lastrowid or 0)
    if password is not None:
        _store_password(db, user_id, password)
    db.audit(actor, "user.create", "app_user", user_id, {"code": code, "email": email})
    return get_user(db, code)


def get_user(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        f"SELECT {_SAFE_COLUMNS} FROM app_users WHERE code = ?",  # noqa: S608
        code,
        "user",
        "user code",
    )


def list_users(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, USER_STATUSES)
    return db.query(
        f"SELECT {_SAFE_COLUMNS} FROM app_users"  # noqa: S608
        " WHERE (? IS NULL OR status = ?) ORDER BY code LIMIT ?",
        (status, status, limit),
    )


@mutation
def set_password(db: Database, actor: str, code: str, password: str) -> Row:
    """Set or reset a password; also clears any lockout.

    Resetting is the operator's unlock path, so it clears the failure
    counter -- otherwise a freshly reset account would still refuse
    the new password until the lock expired.
    """
    user = get_user(db, code)
    failures = password_policy_failures(password, str(user["code"]))
    if failures:
        raise ValidationError("password refused: " + "; ".join(failures))
    _store_password(db, int(user["id"]), password)
    db.audit(actor, "user.password", "app_user", int(user["id"]), {"code": code})
    return get_user(db, code)


def verify_password(db: Database, code: str, password: str) -> bool:
    """True when ``password`` matches the stored hash; no side effects.

    Unknown users and passwordless accounts verify False. This is a
    pure check for callers that manage their own accounting;
    ``authenticate`` is the login path with lockout and audit.
    """
    row = db.query_one(
        "SELECT password_hash, password_salt, password_iterations FROM app_users WHERE code = ?",
        (v.require_code(code, "user code"),),
    )
    if row is None or not row["password_hash"]:
        return False
    candidate = _hash_password(password, str(row["password_salt"]), int(row["password_iterations"]))
    return hmac.compare_digest(candidate, str(row["password_hash"]))


def _login_result(code: str, ok: bool, reason: str, locked_until: str = "") -> dict[str, Any]:
    return {"code": code, "ok": ok, "reason": reason, "locked_until": locked_until}


@mutation
def authenticate(db: Database, code: str, password: str, at: str) -> dict[str, Any]:
    """Attempt a login at moment ``at``; session-less result dict.

    The second positional argument is the user code, which doubles as
    the audit actor -- a login attempt is attributable to the account
    it targeted, success or failure. Reasons: ``ok``, ``unknown_user``,
    ``disabled``, ``no_password``, ``locked``, ``bad_password``.
    Callers must not distinguish unknown/bad to the person logging in;
    the distinction exists for the audit trail and reports.
    """
    code = v.require_code(code, "user code")
    moment = v.parse_moment(at, "login time")
    row = db.query_one("SELECT * FROM app_users WHERE code = ?", (code,))
    if row is None:
        db.audit(code, "user.login_failed", "app_user", None, {"reason": "unknown_user"})
        return _login_result(code, False, "unknown_user")
    user_id = int(row["id"])
    if row["status"] != "active":
        db.audit(code, "user.login_failed", "app_user", user_id, {"reason": "disabled"})
        return _login_result(code, False, "disabled")
    if not row["password_hash"]:
        db.audit(code, "user.login_failed", "app_user", user_id, {"reason": "no_password"})
        return _login_result(code, False, "no_password")
    locked_until = str(row["locked_until"] or "")
    if locked_until and moment < datetime.fromisoformat(locked_until):
        db.audit(code, "user.login_failed", "app_user", user_id, {"reason": "locked"})
        return _login_result(code, False, "locked", locked_until)
    candidate = _hash_password(password, str(row["password_salt"]), int(row["password_iterations"]))
    if hmac.compare_digest(candidate, str(row["password_hash"])):
        db.execute(
            "UPDATE app_users SET failed_login_count = 0, locked_until = '',"
            " last_login_at = ? WHERE id = ?",
            (moment.isoformat(timespec="seconds"), user_id),
        )
        db.audit(code, "user.login", "app_user", user_id, {"code": code})
        return _login_result(code, True, "ok")
    failures = int(row["failed_login_count"]) + 1
    new_lock = ""
    if failures >= MAX_FAILED_LOGINS:
        new_lock = (moment + timedelta(minutes=LOCKOUT_MINUTES)).isoformat(timespec="seconds")
    db.execute(
        "UPDATE app_users SET failed_login_count = ?, locked_until = ? WHERE id = ?",
        (failures, new_lock, user_id),
    )
    db.audit(
        code,
        "user.login_failed",
        "app_user",
        user_id,
        {"reason": "bad_password", "failures": failures, "locked_until": new_lock},
    )
    return _login_result(code, False, "bad_password", new_lock)


def _set_status(db: Database, actor: str, code: str, status: str) -> Row:
    user = get_user(db, code)
    if user["status"] == status:
        raise StateError(f"user {code} is already {status}")
    db.execute("UPDATE app_users SET status = ? WHERE id = ?", (status, user["id"]))
    db.audit(
        actor, "user.status", "app_user", int(user["id"]), {"from": user["status"], "to": status}
    )
    return get_user(db, code)


@mutation
def disable_user(db: Database, actor: str, code: str) -> Row:
    """Disable a user: logins refuse and their API keys stop working."""
    return _set_status(db, actor, code, "disabled")


@mutation
def enable_user(db: Database, actor: str, code: str) -> Row:
    return _set_status(db, actor, code, "active")


@mutation
def unlock_user(db: Database, actor: str, code: str) -> Row:
    """Clear the failure counter and lock without touching the password."""
    user = get_user(db, code)
    if not user["locked_until"] and int(user["failed_login_count"]) == 0:
        raise StateError(f"user {code} is not locked")
    db.execute(
        "UPDATE app_users SET failed_login_count = 0, locked_until = '' WHERE id = ?",
        (user["id"],),
    )
    db.audit(actor, "user.unlock", "app_user", int(user["id"]), {"code": code})
    return get_user(db, code)


@mutation
def update_user(
    db: Database,
    actor: str,
    code: str,
    name: str | None = None,
    email: str | None = None,
    staff_code: str | None = None,
) -> Row:
    """Rename, re-email or relink a user; omitted fields stay as they are."""
    if name is None and email is None and staff_code is None:
        raise StateError("nothing to change: pass name, email and/or staff_code")
    user = get_user(db, code)
    new_name = v.require_text(name, "name") if name is not None else str(user["name"])
    new_email = v.require_email(email) if email is not None else str(user["email"])
    new_staff = _check_staff_link(db, staff_code) if staff_code is not None else user["staff_code"]
    _check_email_free(db, new_email, exclude_id=int(user["id"]))
    db.execute(
        "UPDATE app_users SET name = ?, email = ?, staff_code = ? WHERE id = ?",
        (new_name, new_email, new_staff, user["id"]),
    )
    db.audit(actor, "user.update", "app_user", int(user["id"]), {"code": code})
    return get_user(db, code)
