"""Themes, document preview, locale profiles and pure formatting."""

from __future__ import annotations

import random
from datetime import date
from decimal import Decimal

import pytest

from conftest import ACTOR
from linenloop import (
    tenancy,
    tenancy_format,
    tenancy_locales,
    tenancy_theme_preview,
    tenancy_themes,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError

EURO = {
    "code": "EU",
    "date_pattern": "DD.MM.YYYY",
    "grouping_separator": ".",
    "decimal_separator": ",",
    "week_start": 0,
    "timezone_name": "Europe/Berlin",
    "time_format": "24h",
}
US = {
    "code": "US",
    "date_pattern": "MM/DD/YYYY",
    "grouping_separator": ",",
    "decimal_separator": ".",
    "week_start": 6,
    "timezone_name": "America/New_York",
    "time_format": "12h",
}


def seed_tenant(db: Database) -> None:
    tenancy.add_tenant(db, ACTOR, "ACME", "Acme")


# --- themes ---------------------------------------------------------------


def test_add_theme_defaults_and_normalisation(db: Database) -> None:
    theme = tenancy_themes.add_theme(
        db, ACTOR, "ACME-TH", "Acme", primary_colour="#AABBCC", font_family="helvetica"
    )
    assert theme["primary_colour"] == "#aabbcc"
    assert theme["font_family"] == "Helvetica"
    assert theme["background_colour"] == "#ffffff"
    assert theme["status"] == "active"


def test_theme_validation(db: Database) -> None:
    with pytest.raises(ValidationError, match="#rrggbb"):
        tenancy_themes.add_theme(db, ACTOR, "T1", "T", primary_colour="blue")
    with pytest.raises(ValidationError, match="font family"):
        tenancy_themes.add_theme(db, ACTOR, "T1", "T", font_family="Comic Sans")
    with pytest.raises(ValidationError, match="contrast"):
        tenancy_themes.add_theme(
            db, ACTOR, "T1", "T", text_colour="#bbbbbb", background_colour="#ffffff"
        )


def test_contrast_ratio_exact_values() -> None:
    assert tenancy_themes.contrast_ratio("#000000", "#ffffff") == 21.0
    assert tenancy_themes.contrast_ratio("#ffffff", "#ffffff") == 1.0
    assert tenancy_themes.contrast_ratio("#222222", "#ffffff") == 15.91


def test_update_theme_revalidates_whole(db: Database) -> None:
    tenancy_themes.add_theme(db, ACTOR, "ACME-TH", "Acme")
    updated = tenancy_themes.update_theme(db, ACTOR, "ACME-TH", logo_text="Acme Linen")
    assert updated["logo_text"] == "Acme Linen"
    # Darkening only the background strands the existing dark text.
    with pytest.raises(ValidationError, match="contrast"):
        tenancy_themes.update_theme(db, ACTOR, "ACME-TH", background_colour="#333333")
    assert tenancy_themes.get_theme(db, "ACME-TH")["background_colour"] == "#ffffff"
    with pytest.raises(ValidationError, match="unknown theme field"):
        tenancy_themes.update_theme(db, ACTOR, "ACME-TH", sparkle="yes")


def test_assign_theme_and_tenant_theme(db: Database) -> None:
    seed_tenant(db)
    assert tenancy_themes.tenant_theme(db, "ACME")["source"] == "default"
    tenancy_themes.add_theme(db, ACTOR, "ACME-TH", "Acme")
    tenant = tenancy_themes.assign_theme(db, ACTOR, "ACME", "ACME-TH")
    assert tenant["theme_code"] == "ACME-TH"
    effective = tenancy_themes.tenant_theme(db, "ACME")
    assert (effective["code"], effective["source"]) == ("ACME-TH", "assigned")
    tenancy_themes.unassign_theme(db, ACTOR, "ACME")
    assert tenancy_themes.tenant_theme(db, "ACME")["source"] == "default"
    with pytest.raises(StateError, match="no theme assigned"):
        tenancy_themes.unassign_theme(db, ACTOR, "ACME")


def test_retire_theme_refuses_while_assigned(db: Database) -> None:
    seed_tenant(db)
    tenancy_themes.add_theme(db, ACTOR, "ACME-TH", "Acme")
    tenancy_themes.assign_theme(db, ACTOR, "ACME", "ACME-TH")
    with pytest.raises(ConflictError, match="assigned to 1 tenant"):
        tenancy_themes.set_theme_status(db, ACTOR, "ACME-TH", "retired")
    tenancy_themes.unassign_theme(db, ACTOR, "ACME")
    assert tenancy_themes.set_theme_status(db, ACTOR, "ACME-TH", "retired")["status"] == "retired"
    with pytest.raises(StateError, match="is retired"):
        tenancy_themes.assign_theme(db, ACTOR, "ACME", "ACME-TH")
    assert tenancy_themes.set_theme_status(db, ACTOR, "ACME-TH", "active")["status"] == "active"


def test_theme_usage(db: Database) -> None:
    seed_tenant(db)
    tenancy_themes.add_theme(db, ACTOR, "USED", "Used")
    tenancy_themes.add_theme(db, ACTOR, "IDLE", "Idle")
    tenancy_themes.assign_theme(db, ACTOR, "ACME", "USED")
    usage = tenancy_themes.theme_usage(db)
    assert [(u["code"], u["tenants"], u["unused"]) for u in usage] == [
        ("IDLE", 0, True),
        ("USED", 1, False),
    ]


def test_theme_preview_text_and_html_escaping(db: Database) -> None:
    seed_tenant(db)
    tenancy_themes.add_theme(
        db,
        ACTOR,
        "ACME-TH",
        "Acme",
        logo_text="Acme <Linen>",
        header_text="Industrial laundry",
        footer_text="Thank you & goodbye",
    )
    tenancy_themes.assign_theme(db, ACTOR, "ACME", "ACME-TH")
    preview = tenancy_theme_preview.render_theme_preview(db, tenant_code="ACME")
    assert preview["theme_code"] == "ACME-TH"
    assert preview["text_contrast"] == 15.91
    assert preview["text_preview"].startswith("Acme <Linen>\nIndustrial laundry\n")
    assert "Invoice INV-1\n=============" in preview["text_preview"]
    assert preview["text_preview"].endswith("Thank you & goodbye\n")
    assert "Acme &lt;Linen&gt;" in preview["html_preview"]
    assert "Thank you &amp; goodbye" in preview["html_preview"]
    assert "<Linen>" not in preview["html_preview"]


def test_theme_preview_default_and_argument_rules(db: Database) -> None:
    seed_tenant(db)
    preview = tenancy_theme_preview.render_theme_preview(db, tenant_code="ACME", title="Statement")
    assert preview["source"] == "default"
    assert preview["logo_text"] == "Default"
    with pytest.raises(ValidationError, match="exactly one"):
        tenancy_theme_preview.render_theme_preview(db)
    with pytest.raises(ValidationError, match="exactly one"):
        tenancy_theme_preview.render_theme_preview(db, theme_code="X", tenant_code="ACME")


# --- locale profiles ------------------------------------------------------


def test_add_locale_and_present(db: Database) -> None:
    profile = tenancy_locales.add_locale(
        db,
        ACTOR,
        "EU",
        "Euro style",
        date_pattern="dd.mm.yyyy",
        grouping_separator=".",
        decimal_separator=",",
        week_start="mon",
        timezone_name="Europe/Berlin",
    )
    assert profile["date_pattern"] == "DD.MM.YYYY"
    assert profile["week_start"] == 0
    assert profile["week_start_name"] == "mon"
    assert profile["timezone_name"] == "Europe/Berlin"


def test_locale_validation(db: Database) -> None:
    with pytest.raises(ValidationError, match="must differ"):
        tenancy_locales.add_locale(
            db, ACTOR, "X1", "X", grouping_separator=".", decimal_separator="."
        )
    with pytest.raises(ValidationError, match="date pattern"):
        tenancy_locales.add_locale(db, ACTOR, "X1", "X", date_pattern="YYYY/MM/DD")
    with pytest.raises(ValidationError, match="timezone name"):
        tenancy_locales.add_locale(db, ACTOR, "X1", "X", timezone_name="Berlin")
    with pytest.raises(ValidationError, match="week start"):
        tenancy_locales.add_locale(db, ACTOR, "X1", "X", week_start="funday")
    with pytest.raises(ValidationError, match="separator"):
        tenancy_locales.add_locale(db, ACTOR, "X1", "X", grouping_separator=";")


def test_update_locale_revalidates_whole(db: Database) -> None:
    tenancy_locales.add_locale(
        db, ACTOR, "EU", "Euro", grouping_separator=".", decimal_separator=","
    )
    updated = tenancy_locales.update_locale(db, ACTOR, "EU", week_start="sun")
    assert updated["week_start_name"] == "sun"
    with pytest.raises(ValidationError, match="must differ"):
        tenancy_locales.update_locale(db, ACTOR, "EU", decimal_separator=".")
    assert tenancy_locales.get_locale(db, "EU")["decimal_separator"] == ","


def test_assign_locale_and_retire_guard(db: Database) -> None:
    seed_tenant(db)
    assert tenancy_locales.tenant_locale(db, "ACME")["source"] == "default"
    tenancy_locales.add_locale(db, ACTOR, "EU", "Euro")
    tenant = tenancy_locales.assign_locale(db, ACTOR, "ACME", "EU")
    assert tenant["locale_code"] == "EU"
    assert tenancy_locales.tenant_locale(db, "ACME")["code"] == "EU"
    with pytest.raises(ConflictError, match="assigned to 1 tenant"):
        tenancy_locales.set_locale_status(db, ACTOR, "EU", "retired")
    tenancy_locales.unassign_locale(db, ACTOR, "ACME")
    retired = tenancy_locales.set_locale_status(db, ACTOR, "EU", "retired")
    assert retired["status"] == "retired"
    with pytest.raises(StateError, match="is retired"):
        tenancy_locales.assign_locale(db, ACTOR, "ACME", "EU")


def test_locale_preview(db: Database) -> None:
    tenancy_locales.add_locale(
        db,
        ACTOR,
        "EU",
        "Euro",
        date_pattern="DD.MM.YYYY",
        grouping_separator=".",
        decimal_separator=",",
        timezone_name="Europe/Berlin",
    )
    preview = tenancy_locales.locale_preview(db, locale_code="EU")
    assert preview["date"] == "05.01.2027"
    assert preview["number"] == "1.234.567"
    assert preview["money"] == "USD 1.234,56"
    assert preview["percent"] == "12,34%"
    assert preview["timezone_name"] == "Europe/Berlin"


# --- pure formatting ------------------------------------------------------


def test_format_date_patterns() -> None:
    day = date(2027, 1, 5)
    assert tenancy_format.format_date(day, EURO) == "05.01.2027"
    assert tenancy_format.format_date(day, US) == "01/05/2027"
    assert (
        tenancy_format.format_date("2027-12-24", {**US, "date_pattern": "D MMM YYYY"})
        == "24 Dec 2027"
    )
    assert tenancy_format.format_date(day, tenancy_format.DEFAULT_PROFILE) == "2027-01-05"


def test_format_time_and_datetime() -> None:
    assert tenancy_format.format_datetime("2027-01-05T13:05", US) == "01/05/2027 1:05 pm"
    assert tenancy_format.format_datetime("2027-01-05T00:05", US) == "01/05/2027 12:05 am"
    assert tenancy_format.format_time("2027-01-05T13:05", EURO) == "13:05"


def test_format_number_grouping_and_rounding() -> None:
    assert tenancy_format.format_number(1234567, EURO) == "1.234.567"
    assert tenancy_format.format_number(-1234567, US) == "-1,234,567"
    assert tenancy_format.format_number("1234.5", EURO, decimals=2) == "1.234,50"
    # Half-up, not banker's: 2.5 rounds to 3 at zero decimals.
    assert tenancy_format.format_number(Decimal("2.5"), US) == "3"
    assert tenancy_format.format_number(0, US, decimals=2) == "0.00"
    space = {**EURO, "grouping_separator": " "}
    assert tenancy_format.format_number(1234567, space) == "1 234 567"
    with pytest.raises(ValidationError, match="not a number"):
        tenancy_format.format_number("lots", US)


def test_format_money_and_percent() -> None:
    assert tenancy_format.format_money(123456, US) == "USD 1,234.56"
    assert tenancy_format.format_money(-500, US) == "-USD 5.00"
    assert tenancy_format.format_money(0, EURO) == "USD 0,00"
    assert tenancy_format.format_percent(1234, US) == "12.34%"
    assert tenancy_format.format_percent(-250, EURO) == "-2,50%"
    assert tenancy_format.format_percent(10000, US, decimals=0) == "100%"


def test_week_start_of() -> None:
    # 2027-01-05 is a Tuesday.
    assert date(2027, 1, 5).weekday() == 1
    assert tenancy_format.week_start_of("2027-01-05", EURO) == date(2027, 1, 4)
    assert tenancy_format.week_start_of("2027-01-05", US) == date(2027, 1, 3)
    sunday = {**EURO, "week_start": 6}
    assert tenancy_format.week_start_of("2027-01-03", sunday) == date(2027, 1, 3)


def test_format_number_property_roundtrip() -> None:
    """Seeded property: stripping separators recovers the digits."""
    rng = random.Random(20261224)
    for profile in (EURO, US):
        grouping = str(profile["grouping_separator"])
        decimal = str(profile["decimal_separator"])
        for _ in range(60):
            cents = rng.randint(-10_000_000, 10_000_000)
            rendered = tenancy_format.format_money(cents, profile)
            assert rendered.startswith("-USD ") or rendered.startswith("USD ")
            digits = rendered.replace("-USD ", "").replace("USD ", "")
            digits = digits.replace(grouping, "").replace(decimal, ".")
            assert Decimal(digits) == Decimal(abs(cents)) / 100
            assert (cents < 0) == rendered.startswith("-")
