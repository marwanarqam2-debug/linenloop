"""Write shapes for coded entities: insert, audit, child rows.

Split from :mod:`linenloop.records` (read shapes) at the seam every
vertical already observes: creators and child-row writes here,
fetch/list/transition reads there. ``records`` re-exports these
names so existing imports keep working; new code may import either.
Table names are checked against closed allowlists because
identifiers cannot be bound parameters; values always are bound.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

from linenloop.db import Database, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records_tables import CODED_TABLES as _CODED_TABLES


def ensure_new_code(db: Database, table: str, code: str, label: str) -> None:
    """Refuse ``code`` if a row in ``table`` already carries it."""
    if table not in _CODED_TABLES:
        raise StateError(f"table {table} is not a coded entity table")
    if db.query_one(f"SELECT id FROM {table} WHERE code = ?", (code,)):  # noqa: S608
        raise ConflictError(f"{label} code already exists: {code}")


def insert_audited(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    action: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
    allowed: frozenset[str] | None = None,
) -> int:
    """Insert one row and audit it; the one audited write shape.

    ``allowed`` is the caller's closed table allowlist (identifiers
    cannot be bound parameters); it defaults to the coded-entity
    tables. Column names are validated plain identifiers; values
    always are bound. The audit detail defaults to the row's code
    when it carries one.
    """
    if table not in (_CODED_TABLES if allowed is None else allowed):
        raise StateError(f"table {table} is not an allowed audited table")
    columns = tuple(values)
    if not columns or not all(name.isidentifier() for name in columns):
        raise StateError(f"insert columns {columns!r} are not plain identifiers")
    marks = ", ".join("?" for _ in columns)
    cursor = db.execute(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})",  # noqa: S608
        tuple(values[name] for name in columns),
    )
    row_id = int(cursor.lastrowid or 0)
    if detail is None:
        code = values.get("code")
        detail = {"code": code} if isinstance(code, str) else {}
    db.audit(actor, action, entity, row_id, detail)
    return row_id


def insert_coded(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
    action: str | None = None,
    allowed: frozenset[str] | None = None,
) -> int:
    """Insert one coded row and audit its creation; return the row id.

    Entity-specific validation runs before this call, in the owning
    module, exactly as with :func:`record_status_change`.
    """
    return insert_audited(
        db, actor, table, entity, action or f"{entity}.create", values, detail, allowed
    )


def create_coded(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
    action: str | None = None,
    allowed: frozenset[str] | None = None,
) -> int:
    """Refuse a duplicate code, then insert and audit the new row.

    The full creator tail for coded entities: uniqueness check against
    ``values["code"]``, insert, ``<entity>.create`` audit. Returns the
    new row id; the caller re-fetches through its own getter so joined
    or derived fields are shaped in exactly one place.
    """
    code = values.get("code")
    if not isinstance(code, str) or not code:
        raise StateError(f"create_coded for {table} needs a non-blank code value")
    ensure_new_code(db, table, code, label)
    return insert_coded(db, actor, table, entity, values, detail, action, allowed)


def column_tuple(names: str) -> tuple[str, ...]:
    """Column names from a space-separated declaration.

    Export specs declare hundreds of columns; one string per table
    keeps the declaration readable without a line per column.
    """
    columns = tuple(names.split())
    if not columns or not all(name.isidentifier() for name in columns):
        raise StateError(f"column list {names!r} is not plain identifiers")
    return columns


def _checked_child(table: str, values: dict[str, object], allowed: frozenset[str]) -> list[str]:
    if table not in allowed:
        raise StateError(f"table {table} is not an allowed child table")
    columns = list(values)
    if not columns or not all(column.isidentifier() for column in columns):
        raise StateError(f"column list {columns!r} is not plain identifiers")
    return columns


def insert_child(
    db: Database, table: str, values: dict[str, object], allowed: frozenset[str]
) -> int:
    """Insert one child/line row from a column mapping; return its id.

    Child rows carry no code and no audit entry of their own -- the
    parent mutation is audited -- but the insert shape repeats in
    every vertical. The caller passes its closed table allowlist
    because identifiers cannot be bound parameters; values always are.
    """
    columns = _checked_child(table, values, allowed)
    marks = ", ".join("?" for _ in columns)
    cursor = db.execute(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})",  # noqa: S608
        tuple(values[column] for column in columns),
    )
    return int(cursor.lastrowid or 0)


def update_child(
    db: Database, table: str, row_id: int, values: dict[str, object], allowed: frozenset[str]
) -> None:
    """Update named columns of one child row by id (allowlisted table)."""
    columns = _checked_child(table, values, allowed)
    sets = ", ".join(f"{column} = ?" for column in columns)
    db.execute(
        f"UPDATE {table} SET {sets} WHERE id = ?",  # noqa: S608
        (*[values[column] for column in columns], row_id),
    )


def upsert_child(
    db: Database,
    table: str,
    keys: dict[str, object],
    values: dict[str, object],
    allowed: frozenset[str],
) -> None:
    """Insert or replace a line row keyed by its natural key columns."""
    merged = {**keys, **values}
    columns = _checked_child(table, merged, allowed)
    marks = ", ".join("?" for _ in columns)
    db.execute(
        f"INSERT OR REPLACE INTO {table} ({', '.join(columns)}) VALUES ({marks})",  # noqa: S608
        tuple(merged[column] for column in columns),
    )


def audit_row(
    db: Database,
    actor: str,
    action: str,
    entity: str,
    row_id: int | None,
    detail: Mapping[str, object],
) -> None:
    """Audit one mutation; the vertical commons each wrapped this.

    The detail mapping is copied so later caller mutation cannot
    rewrite the trail entry being written.
    """
    db.audit(actor, action, entity, row_id, dict(detail))


def stamp() -> str:
    """Current UTC timestamp in stored form (see ``db.utc_now``)."""
    return utc_now()


def child_inserter(
    allowed: frozenset[str],
) -> Callable[[Database, str, Mapping[str, object]], int]:
    """Bind a vertical's child-table allowlist into its inserter.

    Child rows carry no audit of their own; the parent mutation is
    audited. Each vertical previously re-declared this two-line
    wrapper around :func:`insert_child`.
    """

    def insert_child_row(db: Database, table: str, values: Mapping[str, object]) -> int:
        return insert_child(db, table, dict(values), allowed)

    return insert_child_row
