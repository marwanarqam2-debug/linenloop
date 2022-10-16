"""Access review reports: who can do what, and who has gone quiet.

These are the questions an access review actually asks. The matrix
shows users against roles with effective permissions; dormancy finds
accounts and keys that have not been used inside a window (the ones
that should probably be disabled); the failed-login report reads the
audit trail ``authenticate`` writes; and the review export flattens
user/role/permission to one row per grant for a spreadsheet sign-off.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.rate_limit import key_usage_totals
from linenloop.roles import effective_permissions, user_role_codes
from linenloop.users import list_users


def permission_matrix(db: Database) -> list[dict[str, Any]]:
    """One row per user: roles held and effective permissions."""
    rows: list[dict[str, Any]] = []
    for user in list_users(db, limit=10000):
        code = str(user["code"])
        roles = user_role_codes(db, code)
        permissions = effective_permissions(db, code)
        rows.append(
            {
                "user_code": code,
                "name": user["name"],
                "status": user["status"],
                "roles": ",".join(roles),
                "role_count": len(roles),
                "permissions": ",".join(permissions),
                "permission_count": len(permissions),
                "is_admin": "admin.users" in permissions,
            }
        )
    return rows


def access_review_rows(db: Database) -> list[dict[str, Any]]:
    """Flat user/role/permission rows; users with no roles still appear.

    A review that silently drops role-less users cannot distinguish
    "reviewed, holds nothing" from "never looked at", so they get a
    row with empty role and permission.
    """
    rows: list[dict[str, Any]] = []
    grants = db.query(
        "SELECT u.code AS user_code, u.status AS user_status, r.code AS role_code,"
        " r.status AS role_status, rp.permission AS permission"
        " FROM app_users u"
        " LEFT JOIN user_roles ur ON ur.user_id = u.id"
        " LEFT JOIN roles r ON r.id = ur.role_id"
        " LEFT JOIN role_permissions rp ON rp.role_id = r.id"
        " ORDER BY u.code, r.code, rp.permission"
    )
    for grant in grants:
        rows.append(
            {
                "user_code": grant["user_code"],
                "user_status": grant["user_status"],
                "role_code": grant["role_code"] or "",
                "role_status": grant["role_status"] or "",
                "permission": grant["permission"] or "",
            }
        )
    return rows


def dormant_users(db: Database, as_of: str, days: int = 90) -> list[dict[str, Any]]:
    """Active users with no login and no key use inside the window.

    Never-used accounts count as dormant from creation: a login that
    has never happened in ``days`` is the same risk whether the
    account is old or merely unused since it was made.
    """
    v.require_int(days, "days", 1, 3650)
    cutoff = (v.parse_date(as_of, "as of") - timedelta(days=days)).isoformat()
    key_use = {
        str(row["user_code"]): str(row["last_used_at"] or "")
        for row in db.query(
            "SELECT u.code AS user_code, MAX(k.last_used_at) AS last_used_at"
            " FROM app_users u LEFT JOIN api_keys k ON k.user_id = u.id"
            " GROUP BY u.code"
        )
    }
    rows: list[dict[str, Any]] = []
    for user in list_users(db, status="active", limit=10000):
        last_login = str(user["last_login_at"] or "")
        last_key = key_use.get(str(user["code"]), "")
        last_seen = max(last_login, last_key)
        if last_seen and last_seen[:10] >= cutoff:
            continue
        rows.append(
            {
                "user_code": user["code"],
                "name": user["name"],
                "created_at": user["created_at"],
                "last_login_at": last_login,
                "last_key_used_at": last_key,
                "dormant_since": last_seen[:10] if last_seen else str(user["created_at"])[:10],
            }
        )
    return rows


def key_usage_summary(db: Database) -> list[dict[str, Any]]:
    """Per-key lifetime use joined with persisted request totals."""
    totals = {str(row["key_code"]): row for row in key_usage_totals(db)}
    rows: list[dict[str, Any]] = []
    for key in db.query(
        "SELECT k.code, u.code AS user_code, k.name, k.scopes, k.status,"
        " k.expires_on, k.last_used_at, k.use_count"
        " FROM api_keys k JOIN app_users u ON u.id = k.user_id ORDER BY k.code"
    ):
        total = totals.get(str(key["code"]))
        rows.append(
            {
                **key,
                "persisted_requests": int(total["requests"]) if total else 0,
                "first_bucket": total["first_bucket"] if total else "",
                "last_bucket": total["last_bucket"] if total else "",
            }
        )
    return rows


def failed_login_report(db: Database, period_start: str, period_end: str) -> list[dict[str, Any]]:
    """Failed logins per targeted account from the audit trail.

    Grouped by the account targeted (the audit actor for login
    attempts), with the reason breakdown kept: five ``bad_password``
    against a real user is a different story from five
    ``unknown_user`` probes, and the report should not merge them.
    """
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT actor, detail, created_at FROM audit_log"
        " WHERE action = 'user.login_failed'"
        " AND substr(created_at, 1, 10) BETWEEN ? AND ? ORDER BY created_at",
        (start.isoformat(), end.isoformat()),
    )
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = grouped.setdefault(
            str(row["actor"]),
            {
                "user_code": row["actor"],
                "failures": 0,
                "bad_password": 0,
                "locked": 0,
                "unknown_user": 0,
                "disabled": 0,
                "no_password": 0,
                "last_failed_at": "",
            },
        )
        entry["failures"] += 1
        entry["last_failed_at"] = row["created_at"]
        try:
            reason = str(json.loads(str(row["detail"])).get("reason", ""))
        except (ValueError, AttributeError):
            reason = ""
        if reason in entry:
            entry[reason] += 1
    return sorted(grouped.values(), key=lambda item: (-int(item["failures"]), item["user_code"]))


def access_summary(db: Database, as_of: str) -> dict[str, Any]:
    """Headline counts for a dashboard or the CLI summary leaf."""
    day = v.parse_date(as_of, "as of")
    counts = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM app_users) AS users,"
        " (SELECT COUNT(*) FROM app_users WHERE status = 'active') AS active_users,"
        " (SELECT COUNT(*) FROM app_users WHERE locked_until <> '') AS locked_users,"
        " (SELECT COUNT(*) FROM roles) AS roles,"
        " (SELECT COUNT(*) FROM api_keys WHERE status = 'active') AS active_keys,"
        " (SELECT COUNT(*) FROM webhook_subscriptions WHERE status = 'active')"
        "   AS active_webhooks,"
        " (SELECT COUNT(*) FROM webhook_deliveries WHERE status = 'dead')"
        "   AS dead_deliveries"
    )
    summary: dict[str, Any] = dict(counts) if counts else {}
    summary["as_of"] = day.isoformat()
    summary["dormant_users_90d"] = len(dormant_users(db, day.isoformat(), 90))
    summary["admins"] = ",".join(
        str(row["user_code"]) for row in permission_matrix(db) if row["is_admin"]
    )
    summary["expiring_keys_30d"] = len(
        db.query(
            "SELECT id FROM api_keys WHERE status = 'active' AND expires_on IS NOT NULL"
            " AND expires_on <= ?",
            ((day + timedelta(days=30)).isoformat(),),
        )
    )
    return summary


def unused_keys(db: Database, as_of: str, days: int = 90) -> list[Row]:
    """Active keys never used, or not used inside the window."""
    v.require_int(days, "days", 1, 3650)
    cutoff = (
        date.fromisoformat(v.parse_date(as_of, "as of").isoformat()) - timedelta(days=days)
    ).isoformat()
    return db.query(
        "SELECT k.code, u.code AS user_code, k.name, k.scopes, k.created_at,"
        " k.last_used_at, k.use_count FROM api_keys k"
        " JOIN app_users u ON u.id = k.user_id"
        " WHERE k.status = 'active'"
        " AND (k.last_used_at = '' OR substr(k.last_used_at, 1, 10) < ?)"
        " ORDER BY k.code",
        (cutoff,),
    )
