"""Schema migration v23: access control and the HTTP API surface.

Users, roles and API keys are the authentication layer the audit actor
never claimed to be (see ``docs/security.md``): passwords are stored
only as PBKDF2 hashes with per-user salt and iteration count, API keys
only as SHA-256 hashes of the full key, and neither secret is ever
selected back out by the domain modules. Webhook signing secrets are
the one deliberate exception -- HMAC signing needs the secret itself,
so it is stored in its own column, shown once at creation, and never
returned by list/get (documented in :mod:`linenloop.webhooks`).
Usage buckets persist rate-limit counts per key per minute so limits
survive a server restart.
"""

from __future__ import annotations

ACCESS_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        23,
        """
        CREATE TABLE app_users (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT '',
            staff_code TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            password_hash TEXT NOT NULL DEFAULT '',
            password_salt TEXT NOT NULL DEFAULT '',
            password_iterations INTEGER NOT NULL DEFAULT 0,
            failed_login_count INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT NOT NULL DEFAULT '',
            last_login_at TEXT NOT NULL DEFAULT '',
            password_changed_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_app_users_email ON app_users(lower(email));
        CREATE INDEX idx_app_users_status ON app_users(status, code);
        CREATE TABLE roles (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE role_permissions (
            role_id INTEGER NOT NULL REFERENCES roles(id),
            permission TEXT NOT NULL,
            PRIMARY KEY (role_id, permission)
        );
        CREATE INDEX idx_role_permissions_permission
            ON role_permissions(permission, role_id);
        CREATE TABLE user_roles (
            user_id INTEGER NOT NULL REFERENCES app_users(id),
            role_id INTEGER NOT NULL REFERENCES roles(id),
            PRIMARY KEY (user_id, role_id)
        );
        CREATE INDEX idx_user_roles_role ON user_roles(role_id, user_id);
        CREATE TABLE api_keys (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            user_id INTEGER NOT NULL REFERENCES app_users(id),
            name TEXT NOT NULL,
            key_prefix TEXT NOT NULL,
            key_hash TEXT NOT NULL,
            scopes TEXT NOT NULL DEFAULT 'read',
            expires_on TEXT,
            last_used_at TEXT NOT NULL DEFAULT '',
            use_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            rotated_from_code TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_api_keys_prefix ON api_keys(key_prefix, status);
        CREATE INDEX idx_api_keys_user ON api_keys(user_id, status);
        CREATE TABLE api_usage (
            id INTEGER PRIMARY KEY,
            key_code TEXT NOT NULL,
            minute_bucket TEXT NOT NULL,
            request_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE (key_code, minute_bucket)
        );
        CREATE INDEX idx_api_usage_bucket ON api_usage(minute_bucket, key_code);
        CREATE TABLE webhook_subscriptions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            url TEXT NOT NULL,
            event_kinds TEXT NOT NULL,
            secret TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_webhook_subscriptions_status
            ON webhook_subscriptions(status, code);
        CREATE TABLE webhook_deliveries (
            id INTEGER PRIMARY KEY,
            subscription_id INTEGER NOT NULL REFERENCES webhook_subscriptions(id),
            event_kind TEXT NOT NULL,
            entity_code TEXT NOT NULL,
            payload TEXT NOT NULL,
            signature TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            next_attempt_at TEXT NOT NULL DEFAULT '',
            last_error TEXT NOT NULL DEFAULT '',
            sent_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_webhook_deliveries_due
            ON webhook_deliveries(status, next_attempt_at);
        CREATE INDEX idx_webhook_deliveries_subscription
            ON webhook_deliveries(subscription_id, created_at);
        """,
    ),
)
