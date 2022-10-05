"""Doctor checks for users, roles, API keys and webhooks."""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check


def access_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "app_users" in table_set:
        count_check(
            db,
            checks,
            "user_password_hashes",
            "SELECT COUNT(*) AS n FROM app_users WHERE status = 'active'"
            " AND password_hash <> ''"
            " AND (password_salt = '' OR password_iterations < 10000)",
            "stored password hashes carry salt and a sane iteration count",
            "{n} user(s) with a weak or unsalted password hash",
        )
        count_check(
            db,
            checks,
            "user_emails_unique",
            "SELECT COUNT(*) AS n FROM (SELECT lower(email) AS e FROM app_users"
            " WHERE email <> '' GROUP BY e HAVING COUNT(*) > 1)",
            "no two users share an email address",
            "{n} email address(es) shared by more than one user",
        )
        count_check(
            db,
            checks,
            "user_lockout_state",
            "SELECT COUNT(*) AS n FROM app_users"
            " WHERE failed_login_count < 0"
            " OR (locked_until <> '' AND failed_login_count = 0)",
            "lockout state is internally consistent",
            "{n} user(s) with inconsistent lockout state",
        )
        count_check(
            db,
            checks,
            "admin_present",
            "SELECT CASE WHEN EXISTS (SELECT 1 FROM user_roles ur"
            " JOIN role_permissions rp ON rp.role_id = ur.role_id"
            " JOIN app_users u ON u.id = ur.user_id"
            " WHERE rp.permission = 'admin.users' AND u.status = 'active')"
            " OR NOT EXISTS (SELECT 1 FROM app_users) THEN 0 ELSE 1 END AS n",
            "an active user can administer users (or no users exist yet)",
            "users exist but none active holds admin.users; access is unmanageable",
        )
    if "api_keys" in table_set:
        count_check(
            db,
            checks,
            "api_key_hashes",
            "SELECT COUNT(*) AS n FROM api_keys"
            " WHERE length(key_hash) <> 64 OR key_prefix NOT LIKE 'llk_%'",
            "API keys are stored as SHA-256 hashes with an llk_ prefix",
            "{n} API key(s) without a proper hash/prefix pair",
        )
        count_check(
            db,
            checks,
            "api_keys_of_disabled_users",
            "SELECT COUNT(*) AS n FROM api_keys k JOIN app_users u ON u.id = k.user_id"
            " WHERE k.status = 'active' AND u.status <> 'active'",
            "no active API key belongs to a disabled user",
            "{n} active API key(s) belong to disabled users",
        )
    if "webhook_subscriptions" in table_set:
        count_check(
            db,
            checks,
            "webhook_urls_https",
            "SELECT COUNT(*) AS n FROM webhook_subscriptions WHERE status = 'active'"
            " AND url NOT LIKE 'https://%'"
            " AND url NOT LIKE 'http://localhost%'"
            " AND url NOT LIKE 'http://127.0.0.1%'",
            "active webhook URLs are https (or localhost http)",
            "{n} active webhook(s) point at a non-https URL",
        )
        count_check(
            db,
            checks,
            "webhook_dead_deliveries",
            "SELECT COUNT(*) AS n FROM webhook_deliveries WHERE status = 'dead'",
            "no webhook delivery has exhausted its retries",
            "{n} webhook deliver(ies) dead after exhausting retries",
        )
        count_check(
            db,
            checks,
            "webhook_delivery_state",
            "SELECT COUNT(*) AS n FROM webhook_deliveries"
            " WHERE attempts < 0 OR attempts > 5"
            " OR (status = 'sent' AND sent_at = '')"
            " OR (status = 'dead' AND attempts < 5)",
            "webhook delivery attempts and status agree",
            "{n} webhook deliver(ies) with inconsistent attempt state",
        )
    if "api_usage" in table_set:
        count_check(
            db,
            checks,
            "api_usage_counts",
            "SELECT COUNT(*) AS n FROM api_usage WHERE request_count <= 0",
            "usage buckets only exist for minutes with requests",
            "{n} usage bucket(s) with a non-positive count",
        )
    return checks
