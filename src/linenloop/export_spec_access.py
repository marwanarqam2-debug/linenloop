"""Access and API tables. Composed into the snapshot spec (export v20).

Parents come before children so a snapshot restore can insert in spec
order with foreign keys on. Secret-bearing columns (password hashes,
key hashes, webhook secrets) are part of the snapshot because a
restore without them would silently invalidate every credential; the
snapshot file itself is therefore credential material and must be
handled like the database file (0600, never committed).
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "app_users": column_tuple(
        "id code name email staff_code status password_hash password_salt "
        "password_iterations failed_login_count locked_until last_login_at "
        "password_changed_at created_at "
    ),
    "roles": column_tuple("id code name description status created_at"),
    "role_permissions": column_tuple("role_id permission"),
    "user_roles": column_tuple("user_id role_id"),
    "api_keys": column_tuple(
        "id code user_id name key_prefix key_hash scopes expires_on last_used_at "
        "use_count status rotated_from_code created_at "
    ),
    "api_usage": column_tuple("id key_code minute_bucket request_count created_at"),
    "webhook_subscriptions": column_tuple("id code url event_kinds secret status created_at"),
    "webhook_deliveries": column_tuple(
        "id subscription_id event_kind entity_code payload signature status attempts "
        "next_attempt_at last_error sent_at created_at "
    ),
}
