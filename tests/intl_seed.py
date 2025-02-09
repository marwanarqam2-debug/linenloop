"""Shared seeding for the international operations tests.

Everything seeds through the real domain paths. The arithmetic the
tests assert is fixed here:

* plants NORTH (UK, Europe/London) and DELTA (EG, Africa/Cairo),
  both assigned from 2027-01-01;
* tariff UK->EG commodity 6302.21: 1200 bps + 30c/unit, minimum
  500c. Line of 100 sheets at 1250c declares 125000c; ad-valorem
  15000c + specific 3000c = 18000c duty;
* tariff UK->EG commodity 6302.60: 500 bps, no specific, minimum
  1000c. Line of 40 towels at 400c declares 16000c; ad-valorem
  800c, so the 1000c minimum binds;
* transfer TR-1 totals: 140 pieces, 141000c declared, 19000c duty,
  120000 g (sheets 1000 g, towels 500 g), shipping 2027-02-01;
* template DN (delivery note) fully approved in French, one draft
  string in Arabic, so exactly one language pair is incomplete.
"""

from __future__ import annotations

from conftest import make_item, make_plant
from linenloop import (
    intl_countries,
    intl_declarations,
    intl_languages,
    intl_tariffs,
    intl_transfer_flow,
    intl_transfers,
    intl_translations,
    intl_windows,
)
from linenloop.db import Database, Row

ACTOR = "sam"
REVIEWER = "rue"
TRANSLATOR = "fay"
DECLARED_CENTS = 141000
DUTY_CENTS = 19000


def registry(db: Database) -> None:
    intl_countries.add_region(db, ACTOR, "EMEA", "Europe, Middle East and Africa")
    intl_countries.add_country(
        db,
        ACTOR,
        "UK",
        "United Kingdom",
        "EMEA",
        "GB",
        "GBP",
        "en",
        "Europe/London",
    )
    intl_countries.add_country(db, ACTOR, "EG", "Egypt", "EMEA", "EG", "EGP", "ar", "Africa/Cairo")
    make_plant(db, code="NORTH", name="North plant")
    make_plant(db, code="DELTA", name="Delta plant")
    intl_countries.add_assignment(
        db,
        ACTOR,
        "ASG-NORTH",
        "NORTH",
        "UK",
        "primary",
        "Europe/London",
        "2027-01-01",
    )
    intl_countries.add_assignment(
        db,
        ACTOR,
        "ASG-DELTA",
        "DELTA",
        "EG",
        "primary",
        "Africa/Cairo",
        "2027-01-01",
    )
    make_item(db, code="SHT-Q", weight_grams=1000)
    make_item(db, code="TWL-B", name="Bath towel", category="towel", weight_grams=500)


def tariffs(db: Database) -> None:
    intl_tariffs.add_commodity(db, ACTOR, "6302.21", "Cotton bed linen", "piece")
    intl_tariffs.add_commodity(db, ACTOR, "6302.60", "Cotton towels", "piece")
    intl_tariffs.add_tariff(
        db,
        ACTOR,
        "T-UK-EG-SHEET",
        "UK",
        "EG",
        "6302.21",
        1200,
        30,
        500,
        "2027-01-01",
        "",
        "operator tariff table 2027",
    )
    intl_tariffs.add_tariff(
        db,
        ACTOR,
        "T-UK-EG-TOWEL",
        "UK",
        "EG",
        "6302.60",
        500,
        0,
        1000,
        "2027-01-01",
        "",
        "operator tariff table 2027",
    )


def draft_transfer(db: Database, code: str = "TR-1") -> Row:
    transfer = intl_transfers.create_transfer(
        db,
        ACTOR,
        code,
        "NORTH",
        "DELTA",
        "UK",
        "EG",
        "2027-02-01",
        "2027-02-10",
    )
    intl_transfers.add_transfer_line(db, ACTOR, code, "SHT-Q", "6302.21", 100, 1250)
    intl_transfers.add_transfer_line(db, ACTOR, code, "TWL-B", "6302.60", 40, 400)
    return transfer


def declared_transfer(db: Database, code: str = "TR-1") -> Row:
    draft_transfer(db, code)
    return intl_transfer_flow.declare_transfer(db, ACTOR, code, "2027-01-28")


def filed_declaration(db: Database, code: str = "DEC-1") -> Row:
    intl_declarations.create_declaration(db, ACTOR, code, "TR-1")
    return intl_declarations.decide_declaration(
        db, ACTOR, code, "filed", "2027-01-29", broker_ref="BRK-9"
    )


def received_transfer(db: Database) -> Row:
    """TR-1 taken through declaration, dispatch, clearance, receipt."""
    declared_transfer(db)
    filed_declaration(db)
    intl_declarations.decide_declaration(db, REVIEWER, "DEC-1", "accepted", "2027-01-30")
    intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "in_transit", "2027-02-01")
    intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "cleared", "2027-02-05")
    return intl_transfer_flow.advance_transfer(db, ACTOR, "TR-1", "received", "2027-02-09")


def language_pack(db: Database) -> None:
    intl_languages.add_language(db, ACTOR, "fr", "French", "Francais")
    intl_languages.add_language(db, ACTOR, "ar", "Arabic", "Arabic (native)", "rtl")
    intl_languages.add_template(db, ACTOR, "DN", "Delivery note", "delivery_note")
    intl_languages.add_template_string(
        db,
        ACTOR,
        "DN",
        "greeting",
        "Hello {customer}, your linen arrives on {date}.",
    )
    intl_languages.add_template_string(db, ACTOR, "DN", "total", "Total pieces: {pieces}.")
    intl_translations.set_translation(
        db,
        TRANSLATOR,
        "DN",
        "fr",
        "greeting",
        "Bonjour {customer}, votre linge arrive le {date}.",
    )
    intl_translations.set_translation(
        db, TRANSLATOR, "DN", "fr", "total", "Pieces au total : {pieces}."
    )
    intl_translations.approve_translation(db, REVIEWER, "DN", "fr", "greeting", "2027-01-20")
    intl_translations.approve_translation(db, REVIEWER, "DN", "fr", "total", "2027-01-20")
    intl_translations.set_translation(
        db, TRANSLATOR, "DN", "ar", "greeting", "Marhaba {customer} {date}."
    )


def windows(db: Database) -> None:
    intl_windows.add_window(
        db,
        ACTOR,
        "WIN-NORTH",
        "NORTH",
        "UK",
        "mon,tue,wed,thu,fri",
        "06:00",
        "09:00",
        "Europe/London",
    )
    intl_windows.add_window(
        db,
        ACTOR,
        "WIN-DELTA",
        "DELTA",
        "EG",
        "sun,mon,tue,wed,thu",
        "07:00",
        "10:00",
        "Africa/Cairo",
    )


def full_seed(db: Database) -> None:
    registry(db)
    tariffs(db)
    language_pack(db)
    windows(db)
