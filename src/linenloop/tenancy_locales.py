"""Locale profiles: stored formatting preferences, assigned per tenant.

Profiles are operator-declared data, not a bundled country list: the
software stores the shape of dates and numbers an organisation wants
and renders with it (see :mod:`linenloop.tenancy_format`), while UI
text remains English and money remains USD cents.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_coded,
)
from linenloop.tenancy import get_tenant, require_active_tenant
from linenloop.tenancy_format import (
    DEFAULT_PROFILE,
    format_preview,
    validate_profile_fields,
    week_start_name,
)

LOCALE_STATUSES = ("active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}
_PROFILE_FIELDS = (
    "date_pattern",
    "grouping_separator",
    "decimal_separator",
    "week_start",
    "timezone_name",
    "time_format",
)


def _present(row: Row) -> dict[str, Any]:
    presented = dict(row)
    presented["week_start_name"] = week_start_name(row)
    return presented


@mutation
def add_locale(
    db: Database,
    actor: str,
    code: str,
    name: str,
    date_pattern: str = "YYYY-MM-DD",
    grouping_separator: str = ",",
    decimal_separator: str = ".",
    week_start: int | str = 0,
    timezone_name: str = "UTC",
    time_format: str = "24h",
) -> dict[str, Any]:
    code = v.require_code(code, "locale code")
    ensure_new_code(db, "locale_profiles", code, "locale profile")
    fields = validate_profile_fields(
        {
            "date_pattern": date_pattern,
            "grouping_separator": grouping_separator,
            "decimal_separator": decimal_separator,
            "week_start": week_start,
            "timezone_name": timezone_name,
            "time_format": time_format,
        }
    )
    now = utc_now()
    cursor = db.execute(
        "INSERT INTO locale_profiles (code, name, date_pattern, grouping_separator,"
        " decimal_separator, week_start, timezone_name, time_format, status,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            fields["date_pattern"],
            fields["grouping_separator"],
            fields["decimal_separator"],
            fields["week_start"],
            fields["timezone_name"],
            fields["time_format"],
            now,
            now,
        ),
    )
    db.audit(
        actor,
        "locale.add",
        "locale_profile",
        int(cursor.lastrowid or 0),
        {"code": code},
    )
    return get_locale(db, code)


def get_locale(db: Database, code: str) -> dict[str, Any]:
    row = fetch_by_code(
        db,
        "SELECT * FROM locale_profiles WHERE code = ?",
        code,
        "locale profile",
        "locale code",
    )
    return _present(row)


def list_locales(db: Database, status: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
    filters: list[tuple[str, object]] = []
    if status is not None:
        filters.append(("status", v.require_choice(status, LOCALE_STATUSES, "status")))
    return [_present(row) for row in list_coded(db, "locale_profiles", limit, *filters)]


@mutation
def update_locale(db: Database, actor: str, code: str, **changes: Any) -> dict[str, Any]:
    """Update profile fields; the merged profile is re-validated whole."""
    row = fetch_by_code(
        db,
        "SELECT * FROM locale_profiles WHERE code = ?",
        code,
        "locale profile",
        "locale code",
    )
    allowed = {"name", *_PROFILE_FIELDS}
    unknown = sorted(set(changes) - allowed)
    if unknown:
        raise ValidationError(f"unknown locale field(s): {', '.join(unknown)}")
    if not changes:
        raise StateError("nothing to update")
    merged: dict[str, Any] = {field: row[field] for field in _PROFILE_FIELDS}
    for field in _PROFILE_FIELDS:
        if field in changes:
            merged[field] = changes[field]
    fields = validate_profile_fields(merged)
    name = v.require_text(str(changes["name"]), "name") if "name" in changes else row["name"]
    db.execute(
        "UPDATE locale_profiles SET name = ?, date_pattern = ?, grouping_separator = ?,"
        " decimal_separator = ?, week_start = ?, timezone_name = ?, time_format = ?,"
        " updated_at = ? WHERE id = ?",
        (
            name,
            fields["date_pattern"],
            fields["grouping_separator"],
            fields["decimal_separator"],
            fields["week_start"],
            fields["timezone_name"],
            fields["time_format"],
            utc_now(),
            row["id"],
        ),
    )
    db.audit(
        actor,
        "locale.update",
        "locale_profile",
        int(row["id"]),
        {"code": code, "fields": sorted(changes)},
    )
    return get_locale(db, code)


@mutation
def set_locale_status(db: Database, actor: str, code: str, status: str) -> dict[str, Any]:
    """Retire or reactivate a profile; retiring refuses while in use."""
    status = v.require_choice(status, LOCALE_STATUSES, "status")
    row = fetch_by_code(
        db,
        "SELECT * FROM locale_profiles WHERE code = ?",
        code,
        "locale profile",
        "locale code",
    )
    check_transition(str(row["status"]), status, _TRANSITIONS, "locale profile", code)
    if status == "retired":
        users = db.query_one("SELECT COUNT(*) AS n FROM tenants WHERE locale_code = ?", (code,))
        if users and int(users["n"]) > 0:
            raise ConflictError(
                f"locale profile {code} is assigned to {users['n']} tenant(s); unassign it first"
            )
    db.execute(
        "UPDATE locale_profiles SET status = ?, updated_at = ? WHERE id = ?",
        (status, utc_now(), row["id"]),
    )
    db.audit(
        actor,
        "locale.status",
        "locale_profile",
        int(row["id"]),
        {"code": code, "from": row["status"], "to": status},
    )
    return get_locale(db, code)


@mutation
def assign_locale(db: Database, actor: str, tenant_code: str, locale_code: str) -> Row:
    tenant = require_active_tenant(db, tenant_code)
    profile = get_locale(db, locale_code)
    if profile["status"] != "active":
        raise StateError(f"locale profile {locale_code} is {profile['status']}")
    db.execute(
        "UPDATE tenants SET locale_code = ?, updated_at = ? WHERE id = ?",
        (locale_code, utc_now(), tenant["id"]),
    )
    db.audit(
        actor,
        "tenant.locale",
        "tenant",
        int(tenant["id"]),
        {
            "code": tenant_code,
            "locale": locale_code,
            "previous": tenant["locale_code"] or "",
        },
    )
    return get_tenant(db, tenant_code)


@mutation
def unassign_locale(db: Database, actor: str, tenant_code: str) -> Row:
    tenant = get_tenant(db, tenant_code)
    if not tenant["locale_code"]:
        raise StateError(f"tenant {tenant_code} has no locale profile assigned")
    db.execute(
        "UPDATE tenants SET locale_code = NULL, updated_at = ? WHERE id = ?",
        (utc_now(), tenant["id"]),
    )
    db.audit(
        actor,
        "tenant.locale",
        "tenant",
        int(tenant["id"]),
        {"code": tenant_code, "locale": "", "previous": tenant["locale_code"]},
    )
    return get_tenant(db, tenant_code)


def tenant_locale(db: Database, tenant_code: str) -> dict[str, Any]:
    """A tenant's effective profile, defaulting when none is assigned."""
    tenant = get_tenant(db, tenant_code)
    if tenant["locale_code"]:
        profile = get_locale(db, str(tenant["locale_code"]))
        profile["source"] = "assigned"
        return profile
    profile = dict(DEFAULT_PROFILE)
    profile["week_start_name"] = week_start_name(profile)
    profile["source"] = "default"
    return profile


def locale_usage(db: Database) -> list[dict[str, Any]]:
    rows = db.query(
        "SELECT lp.code, lp.name, lp.status, COUNT(t.id) AS tenants"
        " FROM locale_profiles lp LEFT JOIN tenants t ON t.locale_code = lp.code"
        " GROUP BY lp.code, lp.name, lp.status ORDER BY lp.code"
    )
    return [
        {
            "code": row["code"],
            "name": row["name"],
            "status": row["status"],
            "tenants": int(row["tenants"]),
            "unused": int(row["tenants"]) == 0,
        }
        for row in rows
    ]


def locale_preview(
    db: Database,
    locale_code: str | None = None,
    tenant_code: str | None = None,
    on: str = "2027-01-05",
    cents: int = 123456,
    basis_points: int = 1234,
) -> dict[str, Any]:
    """Sample renderings for a profile or a tenant's effective profile."""
    if bool(locale_code) == bool(tenant_code):
        raise ValidationError("name exactly one of a locale profile or a tenant to preview")
    profile = (
        tenant_locale(db, str(tenant_code)) if tenant_code else get_locale(db, str(locale_code))
    )
    preview = format_preview(profile, on=on, cents=cents, basis_points=basis_points)
    preview["tenant_code"] = tenant_code or ""
    preview["source"] = profile.get("source", "assigned")
    return preview
