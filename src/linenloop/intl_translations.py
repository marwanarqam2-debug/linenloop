"""Translations: setting, approval, completeness and rendering.

A translation must carry exactly the source string's placeholder
set. Setting one restarts it as ``draft`` -- editing an approved
string withdraws its approval -- and approval is segregated from
translation. Completeness counts approved strings only. Rendering
falls back to the English source for missing or unapproved strings
and names every fallback.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.intl_common import (
    audit,
    insert_line,
    language_tag,
    placeholders_of,
    ratio_bps,
    stamp,
)
from linenloop.intl_languages import get_language, get_template, validate_string_key


@mutation
def set_translation(
    db: Database,
    actor: str,
    template_code: str,
    language_code: str,
    string_key: str,
    translated_text: str,
) -> dict[str, object]:
    """Set one translated string; approval resets to draft on any edit."""
    template = get_template(db, template_code)
    language = get_language(db, language_code)
    if language["status"] != "active":
        raise StateError(f"language {language_code} is retired")
    key = validate_string_key(string_key)
    source = next((s for s in template["strings"] if s["string_key"] == key), None)
    if source is None:
        raise ValidationError(f"template {template_code} has no source string {key} to translate")
    text = v.require_text(translated_text, "translated text", 2000)
    expected = tuple(str(source["placeholders"]).split(",")) if source["placeholders"] else ()
    actual = placeholders_of(text, "translated text")
    if actual != expected:
        raise ValidationError(
            f"translation of {key} must carry placeholders"
            f" {', '.join(expected) or '(none)'}; got {', '.join(actual) or '(none)'}"
        )
    existing = db.query_one(
        "SELECT id FROM intl_translations WHERE template_id = ?"
        " AND language_id = ? AND string_key = ?",
        (template["id"], language["id"], key),
    )
    if existing:
        db.execute(
            "UPDATE intl_translations SET translated_text = ?, status = 'draft',"
            " translator = ?, reviewed_by = '', reviewed_on = '', updated_at = ?"
            " WHERE id = ?",
            (text, actor, stamp(), existing["id"]),
        )
        row_id = int(existing["id"])
    else:
        row_id = insert_line(
            db,
            "intl_translations",
            {
                "template_id": int(template["id"]),
                "language_id": int(language["id"]),
                "string_key": key,
                "translated_text": text,
                "status": "draft",
                "translator": actor,
                "created_at": stamp(),
                "updated_at": stamp(),
            },
        )
    audit(
        db,
        actor,
        "intl_translation.set",
        "intl_translation",
        row_id,
        {"template": template_code, "language": language_code, "string_key": key},
    )
    return completeness(db, template_code, language_code)


@mutation
def approve_translation(
    db: Database,
    actor: str,
    template_code: str,
    language_code: str,
    string_key: str,
    on: str,
) -> dict[str, object]:
    template = get_template(db, template_code)
    language = get_language(db, language_code)
    key = validate_string_key(string_key)
    row = db.query_one(
        "SELECT * FROM intl_translations WHERE template_id = ?"
        " AND language_id = ? AND string_key = ?",
        (template["id"], language["id"], key),
    )
    if row is None:
        raise ValidationError(f"no {language_code} translation of {template_code}/{key} to approve")
    if row["status"] == "approved":
        raise StateError(f"translation {template_code}/{key} ({language_code}) is approved")
    if actor == row["translator"]:
        raise StateError(
            f"translation {template_code}/{key} was written by {actor};"
            " approval needs a different actor"
        )
    when = v.parse_date(on, "approval date")
    db.execute(
        "UPDATE intl_translations SET status = 'approved', reviewed_by = ?,"
        " reviewed_on = ?, updated_at = ? WHERE id = ?",
        (actor, when.isoformat(), stamp(), row["id"]),
    )
    audit(
        db,
        actor,
        "intl_translation.approve",
        "intl_translation",
        int(row["id"]),
        {"template": template_code, "language": language_code, "string_key": key},
    )
    return completeness(db, template_code, language_code)


def completeness(db: Database, template_code: str, language_code: str) -> dict[str, object]:
    """Approved coverage of one template in one language, gaps named."""
    template = get_template(db, template_code)
    strings = template["strings"]
    if language_tag(language_code, "language code") == "en":
        return {
            "template_code": template_code,
            "language_code": "en",
            "total_strings": len(strings),
            "translated": len(strings),
            "approved": len(strings),
            "missing_keys": [],
            "unapproved_keys": [],
            "completeness_bps": 10000 if strings else 0,
            "complete": bool(strings),
        }
    language = get_language(db, language_code)
    rows = db.query(
        "SELECT string_key, status FROM intl_translations"
        " WHERE template_id = ? AND language_id = ?",
        (template["id"], language["id"]),
    )
    by_key = {str(r["string_key"]): str(r["status"]) for r in rows}
    keys = [str(s["string_key"]) for s in strings]
    missing = [key for key in keys if key not in by_key]
    unapproved = [key for key in keys if by_key.get(key) == "draft"]
    approved = sum(1 for key in keys if by_key.get(key) == "approved")
    return {
        "template_code": template_code,
        "language_code": language_code,
        "total_strings": len(keys),
        "translated": len(keys) - len(missing),
        "approved": approved,
        "missing_keys": missing,
        "unapproved_keys": unapproved,
        "completeness_bps": ratio_bps(approved, len(keys)),
        "complete": bool(keys) and approved == len(keys),
    }


def render_template(
    db: Database,
    template_code: str,
    language_code: str,
    values: dict[str, object],
) -> dict[str, object]:
    """Render every string; unapproved/missing fall back to English, named."""
    template = get_template(db, template_code)
    strings = template["strings"]
    if not strings:
        raise StateError(f"template {template_code} has no source strings to render")
    needed: set[str] = set()
    for string in strings:
        if string["placeholders"]:
            needed.update(str(string["placeholders"]).split(","))
    supplied = set(values)
    if supplied != needed:
        raise ValidationError(
            f"render values must be exactly {', '.join(sorted(needed)) or '(none)'};"
            f" missing {', '.join(sorted(needed - supplied)) or '-'}"
            f" extra {', '.join(sorted(supplied - needed)) or '-'}"
        )
    texts: dict[str, str] = {}
    if language_tag(language_code, "language code") != "en":
        language = get_language(db, language_code)
        rows = db.query(
            "SELECT string_key, translated_text FROM intl_translations"
            " WHERE template_id = ? AND language_id = ? AND status = 'approved'",
            (template["id"], language["id"]),
        )
        texts = {str(r["string_key"]): str(r["translated_text"]) for r in rows}
    rendered: dict[str, str] = {}
    fallback: list[str] = []
    for string in strings:
        key = str(string["string_key"])
        text = texts.get(key)
        if text is None and language_code != "en":
            fallback.append(key)
            text = str(string["source_text"])
        elif text is None:
            text = str(string["source_text"])
        rendered[key] = text.format(**{name: str(values[name]) for name in needed})
    return {
        "template_code": template_code,
        "language_code": language_code,
        "strings": rendered,
        "fallback_keys": fallback,
        "complete": not fallback,
    }
