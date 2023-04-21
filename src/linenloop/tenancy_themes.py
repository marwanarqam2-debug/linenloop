"""Document themes: branding a tenant's customer documents carry.

A theme is validated presentation data -- colours, a font family from
a closed list, logo/header/footer text -- assigned to tenants and
rendered into a header/footer preview that follows the existing
document conventions (plain-text title block, escaped HTML). Text on
background must meet a 4.5:1 contrast ratio: a theme nobody can read
is a defect, not a brand choice, so it is refused at write time and
the preview reports the ratios it was judged by.
"""

from __future__ import annotations

import re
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

THEME_STATUSES = ("active", "retired")
# One declaration of the editable theme fields: update validation, the
# CLI change set and the export column list all derive from this tuple
# so the three can never drift apart.
THEME_FIELDS = (
    "name",
    "primary_colour",
    "accent_colour",
    "background_colour",
    "text_colour",
    "font_family",
    "logo_text",
    "header_text",
    "footer_text",
)
# Generic families and widely available faces only: documents render
# in mail clients and print stylesheets where web fonts cannot load.
FONT_FAMILIES = ("sans-serif", "serif", "monospace", "Helvetica", "Arial", "Georgia")
_COLOUR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
MIN_TEXT_CONTRAST = 4.5
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}

DEFAULT_THEME: dict[str, Any] = {
    "code": "",
    "name": "Default",
    "primary_colour": "#1f4e79",
    "accent_colour": "#c98a2d",
    "background_colour": "#ffffff",
    "text_colour": "#222222",
    "font_family": "sans-serif",
    "logo_text": "",
    "header_text": "",
    "footer_text": "",
    "status": "active",
}


def require_colour(value: str, field: str) -> str:
    cleaned = value.strip().lower()
    if not _COLOUR_RE.match(cleaned):
        raise ValidationError(f"{field} must be a #rrggbb colour: {value!r}")
    return cleaned


def _luminance(colour: str) -> float:
    channels = [int(colour[index : index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [
        channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(foreground: str, background: str) -> float:
    """WCAG contrast ratio between two #rrggbb colours, 1.0 to 21.0."""
    fore = _luminance(require_colour(foreground, "foreground colour"))
    back = _luminance(require_colour(background, "background colour"))
    lighter, darker = max(fore, back), min(fore, back)
    return round((lighter + 0.05) / (darker + 0.05), 2)


def _require_font(value: str) -> str:
    # Font names are case-significant in CSS output; match
    # case-insensitively and store the canonical spelling.
    for family in FONT_FAMILIES:
        if value.strip().lower() == family.lower():
            return family
    raise ValidationError(f"font family must be one of {', '.join(FONT_FAMILIES)}: {value!r}")


def _validate_theme_fields(fields: dict[str, str]) -> dict[str, str]:
    for field in (
        "primary_colour",
        "accent_colour",
        "background_colour",
        "text_colour",
    ):
        fields[field] = require_colour(fields[field], field.replace("_", " "))
    fields["font_family"] = _require_font(fields["font_family"])
    ratio = contrast_ratio(fields["text_colour"], fields["background_colour"])
    if ratio < MIN_TEXT_CONTRAST:
        raise ValidationError(
            f"text colour {fields['text_colour']} on background"
            f" {fields['background_colour']} has contrast {ratio}:1;"
            f" at least {MIN_TEXT_CONTRAST}:1 is required"
        )
    return fields


@mutation
def add_theme(
    db: Database,
    actor: str,
    code: str,
    name: str,
    primary_colour: str = "#1f4e79",
    accent_colour: str = "#c98a2d",
    background_colour: str = "#ffffff",
    text_colour: str = "#222222",
    font_family: str = "sans-serif",
    logo_text: str = "",
    header_text: str = "",
    footer_text: str = "",
) -> Row:
    code = v.require_code(code, "theme code")
    ensure_new_code(db, "document_themes", code, "theme")
    fields = _validate_theme_fields(
        {
            "primary_colour": primary_colour,
            "accent_colour": accent_colour,
            "background_colour": background_colour,
            "text_colour": text_colour,
            "font_family": font_family,
        }
    )
    now = utc_now()
    cursor = db.execute(
        "INSERT INTO document_themes (code, name, primary_colour, accent_colour,"
        " background_colour, text_colour, font_family, logo_text, header_text,"
        " footer_text, status, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            fields["primary_colour"],
            fields["accent_colour"],
            fields["background_colour"],
            fields["text_colour"],
            fields["font_family"],
            v.optional_text(logo_text, "logo text", 80),
            v.optional_text(header_text, "header text", 300),
            v.optional_text(footer_text, "footer text", 300),
            now,
            now,
        ),
    )
    db.audit(actor, "theme.add", "document_theme", int(cursor.lastrowid or 0), {"code": code})
    return get_theme(db, code)


def get_theme(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, "SELECT * FROM document_themes WHERE code = ?", code, "theme", "theme code"
    )


def list_themes(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    filters: list[tuple[str, object]] = []
    if status is not None:
        filters.append(("status", v.require_choice(status, THEME_STATUSES, "status")))
    return list_coded(db, "document_themes", limit, *filters)


@mutation
def update_theme(db: Database, actor: str, code: str, **changes: str) -> Row:
    """Update theme fields; the merged result is re-validated whole.

    Validating only the changed field would let a background edit
    strand existing text below the contrast floor.
    """
    theme = get_theme(db, code)
    allowed = set(THEME_FIELDS)
    unknown = sorted(set(changes) - allowed)
    if unknown:
        raise ValidationError(f"unknown theme field(s): {', '.join(unknown)}")
    if not changes:
        raise StateError("nothing to update")
    merged = {field: str(theme[field]) for field in allowed}
    for field, value in changes.items():
        if field == "name":
            merged[field] = v.require_text(value, "name")
        elif field in ("logo_text", "header_text", "footer_text"):
            merged[field] = v.optional_text(value, field.replace("_", " "), 300)
        else:
            merged[field] = value
    _validate_theme_fields(merged)
    # Column names come from the fixed allowlist above, never input.
    assignments = ", ".join(f"{field} = ?" for field in sorted(changes))
    db.execute(
        f"UPDATE document_themes SET {assignments}, updated_at = ? WHERE id = ?",  # noqa: S608
        (*(merged[field] for field in sorted(changes)), utc_now(), theme["id"]),
    )
    db.audit(
        actor,
        "theme.update",
        "document_theme",
        int(theme["id"]),
        {"code": code, "fields": sorted(changes)},
    )
    return get_theme(db, code)


@mutation
def set_theme_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Retire or reactivate a theme.

    Retiring refuses while tenants still use the theme: their next
    document would silently fall back to default branding.
    """
    status = v.require_choice(status, THEME_STATUSES, "status")
    theme = get_theme(db, code)
    check_transition(str(theme["status"]), status, _TRANSITIONS, "theme", code)
    if status == "retired":
        users = db.query_one("SELECT COUNT(*) AS n FROM tenants WHERE theme_code = ?", (code,))
        if users and int(users["n"]) > 0:
            raise ConflictError(
                f"theme {code} is assigned to {users['n']} tenant(s); unassign it first"
            )
    db.execute(
        "UPDATE document_themes SET status = ?, updated_at = ? WHERE id = ?",
        (status, utc_now(), theme["id"]),
    )
    db.audit(
        actor,
        "theme.status",
        "document_theme",
        int(theme["id"]),
        {"code": code, "from": theme["status"], "to": status},
    )
    return get_theme(db, code)


@mutation
def assign_theme(db: Database, actor: str, tenant_code: str, theme_code: str) -> Row:
    """Brand a tenant's documents with a theme."""
    tenant = require_active_tenant(db, tenant_code)
    theme = get_theme(db, theme_code)
    if theme["status"] != "active":
        raise StateError(f"theme {theme_code} is {theme['status']}")
    db.execute(
        "UPDATE tenants SET theme_code = ?, updated_at = ? WHERE id = ?",
        (theme_code, utc_now(), tenant["id"]),
    )
    db.audit(
        actor,
        "tenant.theme",
        "tenant",
        int(tenant["id"]),
        {
            "code": tenant_code,
            "theme": theme_code,
            "previous": tenant["theme_code"] or "",
        },
    )
    return get_tenant(db, tenant_code)


@mutation
def unassign_theme(db: Database, actor: str, tenant_code: str) -> Row:
    tenant = get_tenant(db, tenant_code)
    if not tenant["theme_code"]:
        raise StateError(f"tenant {tenant_code} has no theme assigned")
    db.execute(
        "UPDATE tenants SET theme_code = NULL, updated_at = ? WHERE id = ?",
        (utc_now(), tenant["id"]),
    )
    db.audit(
        actor,
        "tenant.theme",
        "tenant",
        int(tenant["id"]),
        {"code": tenant_code, "theme": "", "previous": tenant["theme_code"]},
    )
    return get_tenant(db, tenant_code)


def tenant_theme(db: Database, tenant_code: str) -> dict[str, Any]:
    """A tenant's effective theme, defaulting when none is assigned."""
    tenant = get_tenant(db, tenant_code)
    if tenant["theme_code"]:
        theme = dict(get_theme(db, str(tenant["theme_code"])))
        theme["source"] = "assigned"
        return theme
    return {**DEFAULT_THEME, "source": "default"}


def theme_usage(db: Database) -> list[dict[str, Any]]:
    """Themes with their tenant counts, unused ones included."""
    rows = db.query(
        "SELECT th.code, th.name, th.status, COUNT(t.id) AS tenants"
        " FROM document_themes th LEFT JOIN tenants t ON t.theme_code = th.code"
        " GROUP BY th.code, th.name, th.status ORDER BY th.code"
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
