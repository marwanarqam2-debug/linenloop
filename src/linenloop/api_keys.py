"""API keys: scoped, expiring, hashed at rest, shown exactly once.

A key is ``llk_`` plus 32 bytes of URL-safe randomness. Only its
SHA-256 hash and a 12-character prefix are stored; the prefix is the
lookup index, the hash comparison is constant time, and the plaintext
exists only in the return value of issue/rotate. Scopes are
permission names from :mod:`linenloop.roles`, the shorthands ``read``
(any ``*.read``) and ``write`` (any ``*.write``, implying read), an
area wildcard (``customers.*``), or ``*``. A key also dies with its
owner: a disabled user's keys refuse authentication even while the
key row itself is still active.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import date
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.roles import PERMISSIONS
from linenloop.users import get_user

KEY_PREFIX = "llk_"
PREFIX_LENGTH = 12
KEY_STATUSES = ("active", "revoked", "expired")
SHORTHANDS = ("read", "write", "*")
_AREAS = tuple(sorted({permission.split(".")[0] for permission in PERMISSIONS}))

_SAFE_COLUMNS = (
    "k.id, k.code, k.user_id, u.code AS user_code, k.name, k.key_prefix,"
    " k.scopes, k.expires_on, k.last_used_at, k.use_count, k.status,"
    " k.rotated_from_code, k.created_at"
)
_FROM = " FROM api_keys k JOIN app_users u ON u.id = k.user_id"


def parse_scopes(scopes: str) -> list[str]:
    """Validate and normalise a comma-separated scope list.

    Order is preserved, duplicates dropped: the stored string is what
    the operator asked for, cleaned, so listings read back as issued.
    """
    parts = [part.strip().lower() for part in scopes.split(",") if part.strip()]
    if not parts:
        raise ValidationError("scopes must name at least one permission or shorthand")
    cleaned: list[str] = []
    for part in parts:
        known = part in SHORTHANDS or part in PERMISSIONS
        wildcard = part.endswith(".*") and part[:-2] in _AREAS
        if not (known or wildcard):
            raise ValidationError(
                f"unknown scope: {part!r} (a permission, an area.* wildcard, or read/write/*)"
            )
        if part not in cleaned:
            cleaned.append(part)
    return cleaned


def scope_allows(scopes: str, required: str) -> bool:
    """True when a stored scope list covers one required permission."""
    for part in parse_scopes(scopes):
        if part == "*" or part == required:
            return True
        if part == "read" and required.endswith(".read"):
            return True
        if part == "write" and (required.endswith(".write") or required.endswith(".read")):
            return True
        if part.endswith(".*") and required.startswith(part[:-1]):
            return True
    return False


def _hash_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def _new_plaintext() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


@mutation
def issue_api_key(
    db: Database,
    actor: str,
    code: str,
    user_code: str,
    name: str,
    scopes: str = "read",
    expires_on: str | None = None,
) -> dict[str, Any]:
    """Issue a key; the returned dict carries the plaintext once.

    The plaintext is deliberately not part of any later get/list row,
    so a caller that drops this return value must rotate, not recover.
    """
    code = v.require_code(code, "api key code")
    user = get_user(db, user_code)
    if user["status"] != "active":
        raise StateError(f"user {user_code} is disabled; keys need an active owner")
    scope_list = parse_scopes(scopes)
    expires = v.parse_date(expires_on, "expires on").isoformat() if expires_on else None
    ensure_new_code(db, "api_keys", code, "api key")
    plaintext = _new_plaintext()
    cursor = db.execute(
        "INSERT INTO api_keys (code, user_id, name, key_prefix, key_hash, scopes,"
        " expires_on, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)",
        (
            code,
            user["id"],
            v.require_text(name, "name"),
            plaintext[:PREFIX_LENGTH],
            _hash_key(plaintext),
            ",".join(scope_list),
            expires,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "apikey.issue",
        "api_key",
        int(cursor.lastrowid or 0),
        {"code": code, "user": user_code, "scopes": ",".join(scope_list)},
    )
    return {**get_api_key(db, code), "plaintext": plaintext}


def get_api_key(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"SELECT {_SAFE_COLUMNS}{_FROM} WHERE k.code = ?", code, "api key", "api key code"
    )


def list_api_keys(
    db: Database,
    user_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, KEY_STATUSES)
    return db.query(
        f"SELECT {_SAFE_COLUMNS}{_FROM}"
        " WHERE (? IS NULL OR u.code = ?) AND (? IS NULL OR k.status = ?)"
        " ORDER BY k.code LIMIT ?",
        (user_code, user_code, status, status, limit),
    )


def _key_result(ok: bool, reason: str, row: Row | None = None) -> dict[str, Any]:
    return {
        "ok": ok,
        "reason": reason,
        "key_code": str(row["code"]) if row else "",
        "user_code": str(row["user_code"]) if row else "",
        "scopes": str(row["scopes"]) if row else "",
    }


def authenticate_key(
    db: Database,
    plaintext: str,
    required_scope: str | None = None,
    on_date: str | None = None,
) -> dict[str, Any]:
    """Authenticate a presented key, optionally against a scope.

    Returns a result dict (never raises for a bad key) so the HTTP
    layer can map reasons to 401 versus 403: ``unknown_key``,
    ``revoked``, ``expired`` and ``owner_disabled`` are 401;
    ``insufficient_scope`` is 403. A successful check stamps
    ``last_used_at`` and bumps ``use_count`` in its own transaction;
    failed checks change nothing except that an expired-but-active
    key is flipped to ``expired`` so listings tell the truth.
    """
    presented = (plaintext or "").strip()
    if not presented.startswith(KEY_PREFIX) or len(presented) <= PREFIX_LENGTH:
        return _key_result(False, "unknown_key")
    candidates = db.query(
        "SELECT k.*, u.code AS user_code, u.status AS user_status"
        " FROM api_keys k JOIN app_users u ON u.id = k.user_id"
        " WHERE k.key_prefix = ?",
        (presented[:PREFIX_LENGTH],),
    )
    presented_hash = _hash_key(presented)
    row: Row | None = None
    for candidate in candidates:
        if hmac.compare_digest(presented_hash, str(candidate["key_hash"])):
            row = candidate
            break
    if row is None:
        return _key_result(False, "unknown_key")
    if row["status"] == "revoked":
        return _key_result(False, "revoked", row)
    today = v.parse_date(on_date, "date") if on_date else date.today()
    if row["status"] == "expired" or (
        row["expires_on"] and date.fromisoformat(str(row["expires_on"])) < today
    ):
        if row["status"] != "expired":
            with db.write():
                db.execute("UPDATE api_keys SET status = 'expired' WHERE id = ?", (row["id"],))
                db.audit(
                    str(row["user_code"]),
                    "apikey.expired",
                    "api_key",
                    int(row["id"]),
                    {"code": row["code"]},
                )
        return _key_result(False, "expired", row)
    if row["user_status"] != "active":
        return _key_result(False, "owner_disabled", row)
    if required_scope is not None and not scope_allows(str(row["scopes"]), required_scope):
        return _key_result(False, "insufficient_scope", row)
    with db.write():
        db.execute(
            "UPDATE api_keys SET last_used_at = ?, use_count = use_count + 1 WHERE id = ?",
            (utc_now(), row["id"]),
        )
    return _key_result(True, "ok", row)


@mutation
def revoke_api_key(db: Database, actor: str, code: str) -> Row:
    key = get_api_key(db, code)
    if key["status"] == "revoked":
        raise StateError(f"api key {code} is already revoked")
    db.execute("UPDATE api_keys SET status = 'revoked' WHERE id = ?", (key["id"],))
    db.audit(actor, "apikey.revoke", "api_key", int(key["id"]), {"code": code})
    return get_api_key(db, code)


@mutation
def rotate_api_key(
    db: Database,
    actor: str,
    code: str,
    new_code: str,
    expires_on: str | None = None,
) -> dict[str, Any]:
    """Revoke ``code`` and issue its replacement with the same scopes.

    The new row names the old in ``rotated_from_code`` so an auditor
    can follow a key's lineage; the old plaintext stops working the
    moment this commits, which is the point of rotating.
    """
    old = get_api_key(db, code)
    if old["status"] != "active":
        raise StateError(f"api key {code} is {old['status']}; only active keys rotate")
    new_code = v.require_code(new_code, "api key code")
    ensure_new_code(db, "api_keys", new_code, "api key")
    expires = (
        v.parse_date(expires_on, "expires on").isoformat()
        if expires_on
        else (str(old["expires_on"]) if old["expires_on"] else None)
    )
    plaintext = _new_plaintext()
    db.execute("UPDATE api_keys SET status = 'revoked' WHERE id = ?", (old["id"],))
    cursor = db.execute(
        "INSERT INTO api_keys (code, user_id, name, key_prefix, key_hash, scopes,"
        " expires_on, status, rotated_from_code, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
        (
            new_code,
            old["user_id"],
            old["name"],
            plaintext[:PREFIX_LENGTH],
            _hash_key(plaintext),
            old["scopes"],
            expires,
            code,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "apikey.rotate",
        "api_key",
        int(cursor.lastrowid or 0),
        {"from": code, "to": new_code},
    )
    return {**get_api_key(db, new_code), "plaintext": plaintext}


def expiring_keys(db: Database, as_of: str, within_days: int = 30) -> list[dict[str, Any]]:
    """Active keys expiring within the window, already-expired included."""
    v.require_int(within_days, "within days", 0, 3650)
    rows = db.query(
        f"SELECT {_SAFE_COLUMNS}{_FROM}"
        " WHERE k.status = 'active' AND k.expires_on IS NOT NULL ORDER BY k.expires_on, k.code"
    )
    return v.within_expiry_window(rows, v.parse_date(as_of, "as of"), within_days)
