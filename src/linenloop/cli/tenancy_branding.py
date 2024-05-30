"""Theme and locale command groups (branding and formatting)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from linenloop import tenancy_locales, tenancy_theme_preview, tenancy_themes
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG


def _changes(args: Args, fields: tuple[str, ...]) -> dict[str, Any]:
    return {field: getattr(args, field) for field in fields if getattr(args, field) is not None}


# --- theme ----------------------------------------------------------------


def _theme_add(db: Database, a: Args) -> Result:
    return (
        tenancy_themes.add_theme(
            db,
            c.actor_from(a),
            a.code,
            a.name,
            a.primary_colour,
            a.accent_colour,
            a.background_colour,
            a.text_colour,
            a.font_family,
            a.logo_text or "",
            a.header_text or "",
            a.footer_text or "",
        ),
        0,
    )


_theme_list = c.call_handler(tenancy_themes.list_themes, "status", "limit")


_theme_show = c.call_handler(tenancy_themes.get_theme, "code")


def _theme_update(db: Database, a: Args) -> Result:
    changes = _changes(a, tenancy_themes.THEME_FIELDS)
    return tenancy_themes.update_theme(db, c.actor_from(a), a.code, **changes), 0


_theme_assign = c.call_handler(tenancy_themes.assign_theme, "tenant", "code", actor=True)


_theme_unassign = c.call_handler(tenancy_themes.unassign_theme, "tenant", actor=True)


def _theme_usage(db: Database, a: Args) -> Result:
    rows = tenancy_themes.theme_usage(db)
    return rows, 1 if any(row["unused"] for row in rows) else 0


def _theme_preview(db: Database, a: Args) -> Result:
    return (
        tenancy_theme_preview.render_theme_preview(
            db, a.code, a.tenant, a.title or "Invoice INV-1"
        ),
        0,
    )


def _register_theme(groups: SubParsers) -> None:
    g = c.add_group(groups, "theme", "document branding themes")
    colour = c.defaulted
    c.register_table(
        g,
        {
            "add": (
                "register a document theme",
                _theme_add,
                (
                    req("--code"),
                    req("--name"),
                    colour("--primary-colour", "#1f4e79"),
                    colour("--accent-colour", "#c98a2d"),
                    colour("--background-colour", "#ffffff"),
                    colour("--text-colour", "#222222"),
                    colour("--font-family", "sans-serif"),
                    "--logo-text",
                    "--header-text",
                    "--footer-text",
                ),
            ),
            "list": ("list themes", _theme_list, ("--status", LIMIT)),
            "show": ("show one theme", _theme_show, ("code",)),
            "update": (
                "update theme fields",
                _theme_update,
                (
                    "code",
                    "--name",
                    "--primary-colour",
                    "--accent-colour",
                    "--background-colour",
                    "--text-colour",
                    "--font-family",
                    "--logo-text",
                    "--header-text",
                    "--footer-text",
                ),
            ),
            "activate": (
                "activate a theme",
                c.status_handler(tenancy_themes.set_theme_status, "active"),
                ("code",),
            ),
            "retire": (
                "retire an unused theme",
                c.status_handler(tenancy_themes.set_theme_status, "retired"),
                ("code",),
            ),
            "assign": (
                "brand a tenant with a theme",
                _theme_assign,
                (req("--tenant"), req("--code")),
            ),
            "unassign": (
                "remove a tenant's theme",
                _theme_unassign,
                (req("--tenant"),),
            ),
            "usage": (
                "themes and tenant counts (exit 1 when any unused)",
                _theme_usage,
                (),
            ),
            "preview": (
                "header/footer preview for a theme or tenant",
                _theme_preview,
                ("--code", "--tenant", "--title"),
            ),
        },
    )


# --- locale ---------------------------------------------------------------


_locale_add = c.call_handler(
    tenancy_locales.add_locale,
    "code",
    "name",
    "date_pattern",
    "grouping_separator",
    "decimal_separator",
    "week_start",
    "timezone_name",
    "time_format",
    actor=True,
)


_locale_list = c.call_handler(tenancy_locales.list_locales, "status", "limit")


_locale_show = c.call_handler(tenancy_locales.get_locale, "code")


def _locale_update(db: Database, a: Args) -> Result:
    changes = _changes(a, tenancy_locales.LOCALE_FIELDS)
    return tenancy_locales.update_locale(db, c.actor_from(a), a.code, **changes), 0


_locale_assign = c.call_handler(tenancy_locales.assign_locale, "tenant", "code", actor=True)


_locale_unassign = c.call_handler(tenancy_locales.unassign_locale, "tenant", actor=True)


def _locale_usage(db: Database, a: Args) -> Result:
    rows = tenancy_locales.locale_usage(db)
    return rows, 1 if any(row["unused"] for row in rows) else 0


def _locale_preview(db: Database, a: Args) -> Result:
    return (
        tenancy_locales.locale_preview(
            db, a.code, a.tenant, a.on or "2027-01-05", a.cents, a.basis_points
        ),
        0,
    )


def _register_locale(groups: SubParsers) -> None:
    g = c.add_group(groups, "locale", "locale formatting profiles")
    dft = c.defaulted
    c.register_table(
        g,
        {
            "add": (
                "register a locale profile",
                _locale_add,
                (
                    req("--code"),
                    req("--name"),
                    dft("--date-pattern", "YYYY-MM-DD"),
                    dft("--grouping-separator", ","),
                    dft("--decimal-separator", "."),
                    dft("--week-start", "mon"),
                    dft("--timezone-name", "UTC"),
                    dft("--time-format", "24h"),
                ),
            ),
            "list": ("list locale profiles", _locale_list, ("--status", LIMIT)),
            "show": ("show one locale profile", _locale_show, ("code",)),
            "update": (
                "update locale profile fields",
                _locale_update,
                (
                    "code",
                    "--name",
                    "--date-pattern",
                    "--grouping-separator",
                    "--decimal-separator",
                    "--week-start",
                    "--timezone-name",
                    "--time-format",
                ),
            ),
            "activate": (
                "activate a locale profile",
                c.status_handler(tenancy_locales.set_locale_status, "active"),
                ("code",),
            ),
            "retire": (
                "retire an unused locale profile",
                c.status_handler(tenancy_locales.set_locale_status, "retired"),
                ("code",),
            ),
            "assign": (
                "assign a locale profile to a tenant",
                _locale_assign,
                (req("--tenant"), req("--code")),
            ),
            "unassign": (
                "remove a tenant's locale profile",
                _locale_unassign,
                (req("--tenant"),),
            ),
            "usage": (
                "profiles and tenant counts (exit 1 when any unused)",
                _locale_usage,
                (),
            ),
            "preview": (
                "sample date/number/money renderings",
                _locale_preview,
                (
                    "--code",
                    "--tenant",
                    "--on",
                    int_arg("--cents", 123456),
                    int_arg("--basis-points", 1234),
                ),
            ),
        },
    )


def register(groups: SubParsers) -> None:
    _register_theme(groups)
    _register_locale(groups)
