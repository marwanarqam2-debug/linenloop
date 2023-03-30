"""Schema migration v29: tenancy and configuration.

Tenants are organisations whose data must stay apart. Membership is a
separate table rather than a ``tenant_id`` column added to every
existing entity: the entities predate tenancy, most databases will
assign them gradually, and one membership table makes the isolation
question ("which tenant owns this row, and does anything it points at
belong elsewhere?") answerable in one place. An entity belongs to at
most one tenant, enforced by the unique key on
``(entity_kind, entity_ref)``.

Configuration values and flag overrides use ``tenant_id = 0`` for the
global scope, the same sentinel convention as the unassigned plant
pool: a nullable scope column would defeat the unique key in SQLite,
where NULLs never compare equal. The sentinel has no foreign key, so
the domain validates the tenant and the doctor checks for orphans.

Themes and locale profiles are declared before ``tenants`` so a tenant
can reference its assigned theme and locale by code.
"""

from __future__ import annotations

TENANCY_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        29,
        """
        CREATE TABLE document_themes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            primary_colour TEXT NOT NULL DEFAULT '#1f4e79',
            accent_colour TEXT NOT NULL DEFAULT '#c98a2d',
            background_colour TEXT NOT NULL DEFAULT '#ffffff',
            text_colour TEXT NOT NULL DEFAULT '#222222',
            font_family TEXT NOT NULL DEFAULT 'sans-serif',
            logo_text TEXT NOT NULL DEFAULT '',
            header_text TEXT NOT NULL DEFAULT '',
            footer_text TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE locale_profiles (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            date_pattern TEXT NOT NULL DEFAULT 'YYYY-MM-DD',
            grouping_separator TEXT NOT NULL DEFAULT ',',
            decimal_separator TEXT NOT NULL DEFAULT '.',
            week_start INTEGER NOT NULL DEFAULT 0,
            timezone_name TEXT NOT NULL DEFAULT 'UTC',
            time_format TEXT NOT NULL DEFAULT '24h',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE tenants (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'operator',
            contact_email TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            theme_code TEXT REFERENCES document_themes(code),
            locale_code TEXT REFERENCES locale_profiles(code),
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX idx_tenants_status ON tenants(status, code);
        CREATE TABLE tenant_members (
            id INTEGER PRIMARY KEY,
            tenant_id INTEGER NOT NULL REFERENCES tenants(id),
            entity_kind TEXT NOT NULL,
            entity_ref TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            assigned_by TEXT NOT NULL,
            assigned_at TEXT NOT NULL,
            UNIQUE (entity_kind, entity_ref)
        );
        CREATE INDEX idx_tenant_members_tenant
            ON tenant_members(tenant_id, entity_kind, entity_ref);
        CREATE TABLE tenant_config_values (
            id INTEGER PRIMARY KEY,
            tenant_id INTEGER NOT NULL DEFAULT 0,
            config_key TEXT NOT NULL,
            value_text TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, config_key)
        );
        CREATE INDEX idx_tenant_config_key ON tenant_config_values(config_key, tenant_id);
        CREATE TABLE tenant_config_history (
            id INTEGER PRIMARY KEY,
            tenant_id INTEGER NOT NULL DEFAULT 0,
            config_key TEXT NOT NULL,
            action TEXT NOT NULL,
            old_value TEXT,
            new_value TEXT,
            actor TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            changed_at TEXT NOT NULL
        );
        CREATE INDEX idx_tenant_config_history
            ON tenant_config_history(config_key, tenant_id, id);
        CREATE TABLE feature_flags (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            base_enabled INTEGER NOT NULL DEFAULT 0,
            rollout_percent INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE tenant_flag_overrides (
            id INTEGER PRIMARY KEY,
            flag_id INTEGER NOT NULL REFERENCES feature_flags(id),
            tenant_id INTEGER NOT NULL REFERENCES tenants(id),
            state TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (flag_id, tenant_id)
        );
        CREATE INDEX idx_tenant_flag_overrides_tenant
            ON tenant_flag_overrides(tenant_id, flag_id);
        CREATE TABLE tenant_flag_history (
            id INTEGER PRIMARY KEY,
            flag_id INTEGER NOT NULL REFERENCES feature_flags(id),
            tenant_id INTEGER NOT NULL DEFAULT 0,
            action TEXT NOT NULL,
            old_value TEXT,
            new_value TEXT,
            actor TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            changed_at TEXT NOT NULL
        );
        CREATE INDEX idx_tenant_flag_history ON tenant_flag_history(flag_id, tenant_id, id);
        """,
    ),
)
