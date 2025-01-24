"""Language packs for documents: templates, translations, completeness.

A document template owns English source strings keyed by name, each
with ``{placeholder}`` slots. Translations are data rows per
language; a translation must carry exactly the source string's
placeholder set, so a rendered document can never silently drop a
customer name or an amount. Setting a translation (re)starts it as
``draft`` -- editing an approved string withdraws its approval --
and approval is segregated from translation. Completeness counts
approved strings only: a draft translation is work in progress, not
a document the business can send. Rendering falls back to the
English source for missing or unapproved strings and names every
fallback, so the gap is visible on the result, never hidden.
"""

from __future__ import annotations

import re

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.intl_common import (
    audit,
    create_row,
    get_row,
    insert_line,
    language_tag,
    list_rows,
    placeholders_of,
    stamp,
)

_LANGUAGE_SELECT = "SELECT x.* FROM intl_languages x"
_TEMPLATE_SELECT = "SELECT x.* FROM intl_templates x"
DOCUMENT_KINDS = (
    "delivery_note",
    "invoice",
    "customs_declaration",
    "service_agreement",
    "care_label",
    "statement",
)
DIRECTIONS = ("ltr", "rtl")
_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


@mutation
def add_language(
    db: Database,
    actor: str,
    code: str,
    name: str,
    native_name: str,
    direction: str = "ltr",
) -> Row:
    code = language_tag(code, "language code")
    if code == "en":
        raise ValidationError("English is the source language; it needs no language pack")
    create_row(
        db,
        actor,
        "intl_languages",
        "intl_language",
        "language",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "native_name": v.require_text(native_name, "native name"),
            "direction": v.require_choice(direction, DIRECTIONS, "text direction"),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_language(db, code)


def get_language(db: Database, code: str) -> Row:
    return get_row(db, _LANGUAGE_SELECT, language_tag(code, "language code"), "language")


def list_languages(db: Database, limit: int = 500) -> list[Row]:
    v.check_listing(limit)
    return list_rows(db, _LANGUAGE_SELECT, "x.code", limit)


@mutation
def add_template(db: Database, actor: str, code: str, name: str, document_kind: str) -> Row:
    code = v.require_code(code, "template code")
    create_row(
        db,
        actor,
        "intl_templates",
        "intl_template",
        "document template",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "document_kind": v.require_choice(document_kind, DOCUMENT_KINDS, "document kind"),
            "source_language": "en",
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_template(db, code)


def get_template(db: Database, code: str) -> Row:
    row = get_row(db, _TEMPLATE_SELECT, code, "document template")
    row["strings"] = template_strings(db, int(row["id"]))
    return row


def template_strings(db: Database, template_id: int) -> list[Row]:
    return db.query(
        "SELECT string_key, source_text, placeholders FROM intl_template_strings"
        " WHERE template_id = ? ORDER BY string_key",
        (template_id,),
    )


def list_templates(db: Database, limit: int = 500) -> list[Row]:
    v.check_listing(limit)
    return list_rows(db, _TEMPLATE_SELECT, "x.code", limit)


def validate_string_key(value: str) -> str:
    cleaned = value.strip()
    if not _KEY_RE.match(cleaned):
        raise ValidationError(f"string key must be lowercase snake_case: {value!r}")
    return cleaned


@mutation
def add_template_string(
    db: Database, actor: str, template_code: str, string_key: str, source_text: str
) -> Row:
    template = get_template(db, template_code)
    if template["status"] != "active":
        raise StateError(f"template {template_code} is retired; strings are frozen")
    key = validate_string_key(string_key)
    text = v.require_text(source_text, "source text", 2000)
    placeholders = placeholders_of(text, "source text")
    duplicate = db.query_one(
        "SELECT id FROM intl_template_strings WHERE template_id = ? AND string_key = ?",
        (template["id"], key),
    )
    if duplicate:
        raise ConflictError(
            f"template {template_code} already has string {key};"
            " a new key keeps existing translations honest"
        )
    insert_line(
        db,
        "intl_template_strings",
        {
            "template_id": int(template["id"]),
            "string_key": key,
            "source_text": text,
            "placeholders": ",".join(placeholders),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    audit(
        db,
        actor,
        "intl_template.string",
        "intl_template",
        int(template["id"]),
        {"code": template_code, "string_key": key},
    )
    return get_template(db, template_code)
