"""Slowly-changing dimensions: tracked attributes as dated history.

``capture_snapshot`` diffs the current tracked attributes of customers,
items and contracts against their open history rows and closes/opens
intervals for what changed. Intervals are inclusive at both ends
(``effective_from`` .. ``effective_to``, open when ``effective_to`` is
NULL), so ``value_as_of`` is a plain range lookup. A change captured
on the same day its interval opened rewrites that interval's value
instead of creating a zero-length predecessor: within one day, only
the latest captured value is knowable, and pretending otherwise would
fabricate precision the snapshot cadence does not have.

Values are stored as text (numbers as their decimal form) because one
history table serves every attribute; the tracked-attribute registry
below knows each attribute's type and converts back on read. The
registry is also the identifier allowlist: table and column names in
snapshot queries come only from it.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, ValidationError

# kind -> (table, {attribute: type}). Types are "text" or "number";
# numbers are integer cents/counts throughout the schema.
TRACKED: dict[str, tuple[str, dict[str, str]]] = {
    "customer": (
        "customers",
        {
            "status": "text",
            "credit_limit_cents": "number",
            "payment_terms_days": "number",
            "kind": "text",
        },
    ),
    "item": (
        "items",
        {
            "rental_cents": "number",
            "replacement_cents": "number",
            "status": "text",
        },
    ),
    "contract": (
        "contracts",
        {
            "status": "text",
            "minimum_charge_cents": "number",
        },
    ),
}
ENTITY_KINDS = tuple(TRACKED)


def _kind(kind: object) -> str:
    if not isinstance(kind, str) or kind not in TRACKED:
        raise ValidationError(f"entity kind must be one of {', '.join(ENTITY_KINDS)}: {kind!r}")
    return next(key for key in TRACKED if key == kind)


def _attribute(kind: str, attribute: object) -> str:
    attributes = TRACKED[kind][1]
    if not isinstance(attribute, str) or attribute not in attributes:
        raise ValidationError(
            f"attribute must be a tracked {kind} attribute ({', '.join(attributes)}): {attribute!r}"
        )
    return next(key for key in attributes if key == attribute)


def _stored(value: Any) -> str | None:
    return None if value is None else str(value)


def _typed(kind: str, attribute: str, value: Any) -> Any:
    if value is None:
        return None
    if TRACKED[kind][1][attribute] == "number":
        return int(value)
    return str(value)


def _current_rows(db: Database, kind: str) -> list[Row]:
    table, attributes = TRACKED[kind]
    columns = ", ".join(f'"{name}"' for name in attributes)
    # Table and columns are registry constants, never caller text.
    return db.query(f'SELECT code, {columns} FROM "{table}" ORDER BY code')  # noqa: S608


def _open_rows(db: Database, kind: str) -> dict[tuple[str, str], Row]:
    rows = db.query(
        "SELECT * FROM scd_history WHERE entity_kind = ? AND effective_to IS NULL",
        (kind,),
    )
    return {(str(r["entity_code"]), str(r["attribute"])): r for r in rows}


@mutation
def capture_snapshot(
    db: Database,
    actor: str,
    kind: str = "all",
    effective_on: str | None = None,
    source: str = "snapshot",
) -> Row:
    """Diff current tracked attributes into history; report the change.

    Entities present in history but gone from their table keep their
    open intervals (deletion is not a tracked attribute change) and
    are counted as ``missing`` so the gap is visible, not silent.
    """
    kinds = list(ENTITY_KINDS) if kind == "all" else [_kind(kind)]
    effective = (
        v.parse_date(effective_on, "effective on")
        if effective_on
        else date.fromisoformat(utc_now()[:10])
    )
    source = v.require_text(source, "source", 100)
    now = utc_now()
    opened = closed = unchanged = missing = entities = 0
    changed: list[Row] = []
    for entity_kind in kinds:
        attributes = TRACKED[entity_kind][1]
        open_rows = _open_rows(db, entity_kind)
        seen: set[str] = set()
        for row in _current_rows(db, entity_kind):
            code = str(row["code"])
            seen.add(code)
            entities += 1
            for attribute in attributes:
                value = _stored(row[attribute])
                current = open_rows.get((code, attribute))
                if current is not None and current["new_value"] == value:
                    unchanged += 1
                    continue
                old_value = current["new_value"] if current else None
                if current is not None and str(current["effective_from"]) == effective.isoformat():
                    # Same-day recapture: rewrite the open interval.
                    db.execute(
                        "UPDATE scd_history SET new_value = ?, changed_by = ?,"
                        " source = ? WHERE id = ?",
                        (value, actor, source, int(current["id"])),
                    )
                else:
                    if current is not None:
                        db.execute(
                            "UPDATE scd_history SET effective_to = ? WHERE id = ?",
                            (
                                (effective - timedelta(days=1)).isoformat(),
                                int(current["id"]),
                            ),
                        )
                        closed += 1
                    db.execute(
                        "INSERT INTO scd_history (entity_kind, entity_code, attribute,"
                        " old_value, new_value, effective_from, effective_to,"
                        " changed_by, source, created_at)"
                        " VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
                        (
                            entity_kind,
                            code,
                            attribute,
                            old_value,
                            value,
                            effective.isoformat(),
                            actor,
                            source,
                            now,
                        ),
                    )
                    opened += 1
                changed.append(
                    {
                        "kind": entity_kind,
                        "code": code,
                        "attribute": attribute,
                        "old_value": _typed(entity_kind, attribute, old_value),
                        "new_value": _typed(entity_kind, attribute, value),
                        "initial": current is None,
                    }
                )
        missing += len({code for code, _attr in open_rows} - seen)
    db.audit(
        actor,
        "scd.capture",
        "scd_history",
        None,
        {
            "kinds": kinds,
            "effective_on": effective.isoformat(),
            "opened": opened,
            "closed": closed,
        },
    )
    return {
        "kinds": kinds,
        "effective_on": effective.isoformat(),
        "source": source,
        "entities": entities,
        "opened": opened,
        "closed": closed,
        "unchanged": unchanged,
        "missing": missing,
        "changed": changed,
    }


def _present(kind: str, row: Row) -> Row:
    attribute = str(row["attribute"])
    return {
        "id": row["id"],
        "kind": kind,
        "code": row["entity_code"],
        "attribute": attribute,
        "old_value": _typed(kind, attribute, row["old_value"]),
        "new_value": _typed(kind, attribute, row["new_value"]),
        "effective_from": row["effective_from"],
        "effective_to": row["effective_to"],
        "changed_by": row["changed_by"],
        "source": row["source"],
        "created_at": row["created_at"],
    }


def value_as_of(db: Database, kind: str, code: str, attribute: str, on: str) -> Row:
    """The tracked value in force on a date, or ``found`` false.

    Before the first capture there is no honest answer, so the result
    says so instead of projecting today's value backwards.
    """
    kind = _kind(kind)
    attribute = _attribute(kind, attribute)
    code = v.require_code(code, "entity code")
    day = v.parse_date(on, "as-of date")
    row = db.query_one(
        "SELECT * FROM scd_history WHERE entity_kind = ? AND entity_code = ?"
        " AND attribute = ? AND effective_from <= ?"
        " AND (effective_to IS NULL OR effective_to >= ?)"
        " ORDER BY effective_from DESC LIMIT 1",
        (kind, code, attribute, day.isoformat(), day.isoformat()),
    )
    if row is None:
        return {
            "kind": kind,
            "code": code,
            "attribute": attribute,
            "on": day.isoformat(),
            "found": False,
            "value": None,
            "effective_from": None,
            "effective_to": None,
        }
    return {
        "kind": kind,
        "code": code,
        "attribute": attribute,
        "on": day.isoformat(),
        "found": True,
        "value": _typed(kind, attribute, row["new_value"]),
        "effective_from": row["effective_from"],
        "effective_to": row["effective_to"],
    }


def history_for(
    db: Database,
    kind: str,
    code: str,
    attribute: str | None = None,
    limit: int = 500,
) -> list[Row]:
    kind = _kind(kind)
    code = v.require_code(code, "entity code")
    if attribute is not None:
        attribute = _attribute(kind, attribute)
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        "SELECT * FROM scd_history WHERE entity_kind = ? AND entity_code = ?"
        " AND (? IS NULL OR attribute = ?)"
        " ORDER BY attribute, effective_from, id LIMIT ?",
        (kind, code, attribute, attribute, limit),
    )
    return [_present(kind, row) for row in rows]


def changes(
    db: Database,
    period_start: str,
    period_end: str,
    kind: str | None = None,
    limit: int = 1000,
) -> list[Row]:
    """Intervals that began in a period, initial captures flagged."""
    start, end = v.parse_period(period_start, period_end)
    if kind is not None:
        kind = _kind(kind)
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        "SELECT * FROM scd_history"
        " WHERE effective_from BETWEEN ? AND ? AND (? IS NULL OR entity_kind = ?)"
        " ORDER BY effective_from, entity_kind, entity_code, attribute LIMIT ?",
        (start.isoformat(), end.isoformat(), kind, kind, limit),
    )
    result: list[Row] = []
    for row in rows:
        presented = _present(str(row["entity_kind"]), row)
        presented["initial"] = row["old_value"] is None
        result.append(presented)
    return result


def reconstruct(db: Database, kind: str, code: str, on: str) -> Row:
    """All tracked attributes of one entity as of a date.

    ``complete`` is false, with the missing attributes named, when the
    date predates the first capture of some attribute; a partial
    reconstruction is labelled rather than padded with current values.
    The entity itself need not still exist -- history outlives it --
    but a code with no history at all is a not-found.
    """
    kind = _kind(kind)
    code = v.require_code(code, "entity code")
    day = v.parse_date(on, "as-of date")
    attributes: dict[str, Any] = {}
    missing: list[str] = []
    for attribute in TRACKED[kind][1]:
        found = value_as_of(db, kind, code, attribute, day.isoformat())
        if found["found"]:
            attributes[attribute] = found["value"]
        else:
            missing.append(attribute)
    if len(missing) == len(TRACKED[kind][1]):
        known = db.query_one(
            "SELECT id FROM scd_history WHERE entity_kind = ? AND entity_code = ? LIMIT 1",
            (kind, code),
        )
        if known is None:
            raise NotFoundError(f"no {kind} history for code: {code}")
    return {
        "kind": kind,
        "code": code,
        "on": day.isoformat(),
        "attributes": attributes,
        "missing": missing,
        "complete": not missing,
    }
