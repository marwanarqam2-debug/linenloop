"""Tenancy tables. Composed into the snapshot spec.

Order matters for foreign keys on import: themes and locale profiles
before the tenants that reference them by code, tenants before their
members and flag overrides, flags before overrides and history.
Configuration values and history carry the ``tenant_id = 0`` global
sentinel and no foreign key, but still follow ``tenants`` so a reader
meets the registry before its settings. History travels with the
export on purpose: restoring into a fresh database should not erase
who changed a tenant's configuration, or when.
"""

from __future__ import annotations

from linenloop.tenancy_locales import LOCALE_FIELDS
from linenloop.tenancy_themes import THEME_FIELDS

_HISTORY_TAIL = (
    "action",
    "old_value",
    "new_value",
    "actor",
    "reason",
    "changed_at",
)

TABLES: dict[str, tuple[str, ...]] = {
    "document_themes": ("id", "code", *THEME_FIELDS, "status", "created_at", "updated_at"),
    "locale_profiles": ("id", "code", *LOCALE_FIELDS, "status", "created_at", "updated_at"),
    "tenants": (
        "id",
        "code",
        "name",
        "kind",
        "contact_email",
        "notes",
        "theme_code",
        "locale_code",
        "status",
        "created_at",
        "updated_at",
    ),
    "tenant_members": (
        "id",
        "tenant_id",
        "entity_kind",
        "entity_ref",
        "note",
        "assigned_by",
        "assigned_at",
    ),
    "tenant_config_values": (
        "id",
        "tenant_id",
        "config_key",
        "value_text",
        "updated_by",
        "updated_at",
    ),
    "tenant_config_history": ("id", "tenant_id", "config_key", *_HISTORY_TAIL),
    "feature_flags": (
        "id",
        "code",
        "name",
        "description",
        "base_enabled",
        "rollout_percent",
        "status",
        "created_at",
        "updated_at",
    ),
    "tenant_flag_overrides": (
        "id",
        "flag_id",
        "tenant_id",
        "state",
        "updated_by",
        "updated_at",
    ),
    "tenant_flag_history": ("id", "flag_id", "tenant_id", *_HISTORY_TAIL),
}
