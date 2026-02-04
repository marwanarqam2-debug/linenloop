"""Shared record plumbing: code lookup, uniqueness, status transitions.

Every coded entity repeats the same three shapes -- refuse a duplicate
code, fetch by code or raise a typed not-found, and validate a status
move against a transition table. They live here once, with table names
checked against a closed allowlist because identifiers cannot be bound
parameters. Entity-specific guards (open work, credit limits, stock
held) stay in the entity modules where they belong.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

from linenloop.db import Database, Row
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.records_tables import CODED_TABLES as _CODED_TABLES
from linenloop.records_write import (
    audit_row,
    child_inserter,
    column_tuple,
    create_coded,
    ensure_new_code,
    insert_audited,
    insert_child,
    insert_coded,
    stamp,
    update_child,
    upsert_child,
)
from linenloop.validation import check_listing, require_choice, require_code, require_int

__all__ = [
    "audit_row",
    "check_transition",
    "child_inserter",
    "column_tuple",
    "create_coded",
    "ensure_new_code",
    "fetch_by_code",
    "fetch_coded_row",
    "fetch_customer_assessment",
    "insert_audited",
    "insert_child",
    "insert_coded",
    "list_by_status",
    "list_child_rows",
    "list_coded",
    "list_coded_by_status",
    "list_coded_columns",
    "list_select",
    "move_status",
    "optional_where",
    "record_status_change",
    "require_active_row",
    "require_second_person",
    "row_by_id",
    "stamp",
    "sum_query",
    "update_child",
    "upsert_child",
]


def fetch_by_code(db: Database, sql: str, code: str, label: str, field: str = "code") -> Row:
    """Run a by-code query, raising the typed not-found when absent."""
    row = db.query_one(sql, (require_code(code, field),))
    if row is None:
        raise NotFoundError(f"no such {label}: {code}")
    return row


def check_transition(
    current: str,
    target: str,
    transitions: dict[str, tuple[str, ...]],
    label: str,
    code: str,
) -> None:
    """Validate a status move, including the already-there case."""
    if target == current:
        raise StateError(f"{label} {code} is already {target}")
    if target not in transitions[current]:
        raise StateError(f"{label} {code} cannot move from {current} to {target}")


def record_status_change(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    code: str,
    row: Row,
    status: str,
    detail: dict[str, object] | None = None,
    extra: Mapping[str, object] | None = None,
    allowed: frozenset[str] | None = None,
) -> None:
    """Apply a coded entity's status move and audit it.

    Transition validation and entity-specific guards run before this
    call, in that order; what remains -- the update and the
    ``<entity>.status`` audit entry -- is identical for every coded
    entity and lives here once. The audit detail defaults to
    code/from/to; entities whose trail historically carries a
    different shape pass it explicitly.
    """
    if table not in (_CODED_TABLES if allowed is None else allowed):
        raise StateError(f"table {table} is not a coded entity table")
    current = str(row["status"])
    assignments = ["status = ?"]
    params: list[object] = [status]
    for column, value in (extra or {}).items():
        if not column.isidentifier():
            raise StateError(f"status stamp column {column!r} is not a plain identifier")
        assignments.append(f"{column} = ?")
        params.append(value)
    params.append(row["id"])
    db.execute(f"UPDATE {table} SET {', '.join(assignments)} WHERE id = ?", tuple(params))  # noqa: S608
    db.audit(
        actor,
        f"{entity}.status",
        entity,
        int(row["id"]),
        detail if detail is not None else {"code": code, "from": current, "to": status},
    )


def move_status(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    row: Row,
    status: str,
    transitions: dict[str, tuple[str, ...]],
    detail: dict[str, object] | None = None,
    extra: Mapping[str, object] | None = None,
    allowed: frozenset[str] | None = None,
    validate_choice: bool = True,
) -> None:
    """Validate and apply a coded entity's status move, audited.

    The vertical commons each wrapped this sequence -- choice check,
    transition check, update plus ``<entity>.status`` audit -- with
    only the label, stamp columns, and table allowlist differing.
    Entity-specific guards still run in the caller, before this.
    """
    target = require_choice(status, tuple(transitions), "status") if validate_choice else status
    code = str(row["code"])
    check_transition(str(row["status"]), target, transitions, label, code)
    record_status_change(
        db, actor, table, entity, code, row, target, detail, extra=extra, allowed=allowed
    )


def optional_where(*filters: tuple[str, object]) -> tuple[str, tuple[object, ...]]:
    """Build ``WHERE (? IS NULL OR col = ?) AND ...`` for optional filters.

    Column expressions are code literals, validated to plain identifiers
    (optionally table-qualified) because they cannot be bound parameters.
    """
    clauses: list[str] = []
    params: list[object] = []
    for column, value in filters:
        parts = column.split(".")
        if len(parts) > 2 or not all(part.isidentifier() for part in parts):
            raise StateError(f"filter column {column!r} is not a plain identifier")
        clauses.append(f"(? IS NULL OR {column} = ?)")
        params.extend((value, value))
    if not clauses:
        return "", ()
    return " WHERE " + " AND ".join(clauses), tuple(params)


def sum_query(db: Database, sql: str, params: tuple[object, ...]) -> int:
    """Run an aggregate query aliased ``total``; NULL reads as zero."""
    row = db.query_one(sql, params)
    return int(row["total"]) if row and row["total"] is not None else 0


def list_coded_columns(
    db: Database, table: str, columns: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    """List a coded table with an explicit column list.

    Entities carrying secrets (password hashes, signing secrets) must
    never SELECT *: the caller names the safe columns, validated as
    plain identifiers because they cannot be bound parameters.
    """
    if table not in _CODED_TABLES:
        raise StateError(f"table {table} is not a coded entity table")
    names = [name.strip() for name in columns.split(",")]
    # Plain identifiers, plus the one derived shape secret-bearing
    # entities need: "(secret_column <> '') AS has_secret".
    derived = re.compile(r"^\([A-Za-z_][A-Za-z0-9_]* <> ''\) AS [A-Za-z_][A-Za-z0-9_]*$")
    if not names or not all(name.isidentifier() or derived.match(name) for name in names):
        raise StateError(f"column list {columns!r} is not plain identifiers")
    require_int(limit, "limit", 1, 10000)
    where, params = optional_where(*filters)
    sql = f"SELECT {', '.join(names)} FROM {table}{where} ORDER BY code LIMIT ?"  # noqa: S608
    return db.query(sql, (*params, limit))


def list_coded(db: Database, table: str, limit: int, *filters: tuple[str, object]) -> list[Row]:
    """List a coded table by code with optional equality filters."""
    if table not in _CODED_TABLES:
        raise StateError(f"table {table} is not a coded entity table")
    return list_select(db, f"SELECT * FROM {table}", "code", limit, *filters)  # noqa: S608


def _check_order_by(order_by: str) -> str:
    """Validate an ORDER BY list of plain (qualified) identifiers."""
    terms = [term.strip() for term in order_by.split(",")]
    for term in terms:
        column, _, direction = term.partition(" ")
        parts = column.split(".")
        if len(parts) > 2 or not all(part.isidentifier() for part in parts):
            raise StateError(f"order column {column!r} is not a plain identifier")
        if direction and direction.upper() not in {"ASC", "DESC"}:
            raise StateError(f"order direction {direction!r} is not ASC or DESC")
    if not terms or not all(terms):
        raise StateError("order_by must name at least one column")
    return ", ".join(terms)


def list_select(
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    """List rows from a module's joined ``_SELECT`` with optional filters.

    The joined-list shape -- optional equality filters, a fixed order,
    a bound limit -- was repeated in every entity module; it lives
    here once. ``select`` is a code literal from the owning module
    (never user input, exactly like ``fetch_by_code``'s SQL); filter
    columns and order terms are validated plain identifiers because
    they cannot be bound parameters, and every value is bound.
    """
    require_int(limit, "limit", 1, 10000)
    where, params = optional_where(*filters)
    sql = f"{select}{where} ORDER BY {_check_order_by(order_by)} LIMIT ?"
    return db.query(sql, (*params, limit))


def list_by_status(
    db: Database,
    select: str,
    alias: str,
    statuses: tuple[str, ...],
    status: str | None,
    limit: int,
    order_by: str | None = None,
) -> list[Row]:
    """List a joined ``_SELECT`` filtered by one validated status.

    The energy round's five list functions were this shape verbatim;
    the status vocabulary and table alias are the only real inputs.
    """
    cleaned = check_listing(limit, status, statuses)
    return list_select(db, select, order_by or f"{alias}.code", limit, (f"{alias}.status", cleaned))


def list_child_rows(
    db: Database,
    table: str,
    fk_column: str,
    fk_value: int,
    limit: int,
    *,
    newest_first: bool = False,
) -> list[Row]:
    """List child rows of one parent, oldest or newest first.

    Event/run history tables repeat this shape; identifiers are
    validated plain names because they cannot be bound parameters.
    """
    if not table.isidentifier() or not fk_column.isidentifier():
        raise StateError(f"child table {table!r}.{fk_column!r} is not plain identifiers")
    require_int(limit, "limit", 1, 10000)
    direction = "DESC" if newest_first else "ASC"
    sql = f"SELECT * FROM {table} WHERE {fk_column} = ? ORDER BY id {direction} LIMIT ?"  # noqa: S608
    return db.query(sql, (fk_value, limit))


def list_coded_by_status(
    db: Database, table: str, statuses: tuple[str, ...], status: str | None, limit: int
) -> list[Row]:
    """List a coded table filtered by one validated status."""
    cleaned = check_listing(limit, status, statuses)
    return list_coded(db, table, limit, ("status", cleaned))


def fetch_customer_assessment(db: Database, table: str, label: str, code: str) -> Row:
    """Fetch a customer assessment row with its factors decoded.

    Credit and churn assessments share the shape (customer join plus
    a JSON factors column); the table is validated as a coded entity
    table because identifiers cannot be bound parameters.
    """
    if table not in _CODED_TABLES:
        raise StateError(f"table {table} is not a coded entity table")
    row = fetch_by_code(
        db,
        f"SELECT a.*, cu.code AS customer_code FROM {table} a"  # noqa: S608
        " JOIN customers cu ON cu.id = a.customer_id WHERE a.code = ?",
        code,
        label,
        "assessment code",
    )
    row["factors"] = json.loads(str(row["factors"]))
    return row


def fetch_coded_row(db: Database, select: str, code: str, label: str) -> Row:
    """Fetch one coded row from a joined ``_SELECT`` aliased ``x``.

    ``select`` is a code literal from the owning module, exactly as
    with :func:`fetch_by_code`; the code value is always bound.
    """
    return fetch_by_code(db, f"{select} WHERE x.code = ?", code, label, f"{label} code")


def row_by_id(db: Database, table: str, row_id: int) -> Row:
    """Fetch a just-inserted row by id; absence is a broken invariant."""
    if not table.isidentifier():
        raise StateError(f"table {table!r} is not a plain identifier")
    row = db.query_one(f"SELECT * FROM {table} WHERE id = ?", (row_id,))  # noqa: S608
    if row is None:
        raise StateError(f"{table} row {row_id} vanished after insert")
    return row


def require_active_row(row: Row, label: str, code: str) -> None:
    """Refuse work against a coded row that is not active."""
    if str(row["status"]) != "active":
        raise ConflictError(f"{label} {code} is {row['status']}, not active")


def require_second_person(actor: str, other: str, what: str) -> None:
    """Segregation of duties: the decider is never the originator.

    Comparison is case- and whitespace-insensitive, matching how
    actor names are recorded. A blank ``other`` means nobody has
    acted yet, so there is no originator to conflict with.
    """
    if other and actor.strip().lower() == other.strip().lower():
        raise ConflictError(
            f"segregation of duties: {what} needs a second person; {other} originated it"
        )
