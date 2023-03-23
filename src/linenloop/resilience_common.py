"""Shared plumbing for the resilience modules.

Backup drills, maintenance, scale reports and doctor checks all need
the same handful of facts -- which user tables exist, how many rows
each holds, the schema version, the file size, a file hash -- and each
re-deriving them would drift (one counting ``schema_version``, another
not) exactly when an operator is comparing numbers across reports
during an incident. They live here once.

Table names interpolated into SQL always come from ``sqlite_master``
introspection validated against that same live list, never from caller
input: identifiers cannot be bound parameters, so the allowlist is the
schema itself.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from linenloop import validation as v
from linenloop.db import Database
from linenloop.errors import EnvironmentError_, ValidationError

# Tables that exist in every database but are not operational data:
# excluded from counts, export-drift and growth alike.
SYSTEM_TABLES = frozenset({"schema_version", "sqlite_stat1", "sqlite_stat4", "sqlite_sequence"})


def user_tables(db: Database) -> list[str]:
    """Every non-system table, sorted; the identifier allowlist."""
    rows = db.query(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
        " AND name NOT LIKE 'sqlite_%' ORDER BY name"
    )
    return [str(row["name"]) for row in rows if str(row["name"]) not in SYSTEM_TABLES]


def require_table(db: Database, table: str) -> str:
    """Validate ``table`` against the live schema, or refuse it."""
    cleaned = table.strip()
    if cleaned not in user_tables(db):
        raise ValidationError(f"no such table in this database: {table!r}")
    return cleaned


def table_columns(db: Database, table: str) -> list[str]:
    """Column names of a validated table, in declaration order."""
    require_table(db, table)
    return [str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")]


def table_counts(db: Database, tables: list[str] | None = None) -> dict[str, int]:
    """Row count per user table (or per validated subset)."""
    names = user_tables(db) if tables is None else [require_table(db, t) for t in tables]
    counts: dict[str, int] = {}
    for name in names:
        row = db.query_one(f"SELECT COUNT(*) AS n FROM {name}")  # noqa: S608 - schema allowlist
        counts[name] = int(row["n"]) if row else 0
    return counts


def schema_version(db: Database) -> int:
    """The applied migration version, 0 for an uninitialised file."""
    exists = db.query_one(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'"
    )
    if exists is None:
        return 0
    row = db.query_one("SELECT version FROM schema_version")
    return int(row["version"]) if row else 0


def pragma_int(db: Database, pragma: str) -> int:
    """Read an integer PRAGMA by name from a closed allowlist."""
    allowed = {"page_count", "page_size", "freelist_count", "busy_timeout", "user_version"}
    if pragma not in allowed:
        raise ValidationError(f"pragma is not readable here: {pragma!r}")
    row = db.query_one(f"PRAGMA {pragma}")
    return int(next(iter(row.values()))) if row else 0


def db_bytes(db: Database) -> int:
    """Logical database size: page_count x page_size.

    Logical rather than file size so an in-memory database reports a
    meaningful number and a not-yet-checkpointed WAL does not make
    growth reports jump around.
    """
    return pragma_int(db, "page_count") * pragma_int(db, "page_size")


def wal_bytes(db: Database) -> int:
    """Size of the ``-wal`` sidecar, 0 when absent or in-memory."""
    if str(db.path) == ":memory:":
        return 0
    sidecar = Path(str(db.path) + "-wal")
    return sidecar.stat().st_size if sidecar.exists() else 0


def fragmentation_bps(db: Database) -> int:
    """Freelist pages as basis points of all pages."""
    pages = pragma_int(db, "page_count")
    if pages == 0:
        return 0
    return pragma_int(db, "freelist_count") * 10000 // pages


def sha256_file(path: str | Path) -> str:
    """Streamed SHA-256 of a file; refuses a missing file loudly."""
    target = Path(path)
    if not target.is_file():
        raise EnvironmentError_(f"file not found: {path}")
    digest = hashlib.sha256()
    try:
        with target.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 256), b""):
                digest.update(chunk)
    except OSError as exc:
        raise EnvironmentError_(f"cannot read {path}: {exc}") from exc
    return digest.hexdigest()


def canonical_json(value: Any) -> str:
    """The one JSON spelling hashes are taken over: sorted, compact."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def dump_json(value: Any) -> str:
    """JSON for a stored column: sorted keys, human-diffable spacing."""
    return json.dumps(value, sort_keys=True)


def load_json_object(text: str, field: str) -> dict[str, Any]:
    """Parse a stored JSON object column, refusing anything else."""
    try:
        parsed = json.loads(text or "{}")
    except json.JSONDecodeError as exc:
        raise ValidationError(f"{field} is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValidationError(f"{field} must be a JSON object")
    return parsed


def require_existing_file(path: str | Path, field: str = "path") -> Path:
    """A path that must already be a regular file; never created here."""
    cleaned = v.require_text(str(path), field, max_length=1000)
    target = Path(cleaned).expanduser()
    if not target.is_file():
        raise EnvironmentError_(f"{field} is not an existing file: {path}")
    return target


def require_fresh_target(path: str | Path, field: str = "target") -> Path:
    """A path that must not exist yet: outputs never overwrite silently."""
    cleaned = v.require_text(str(path), field, max_length=1000)
    target = Path(cleaned).expanduser()
    if target.exists():
        raise EnvironmentError_(f"{field} already exists, refusing to overwrite: {path}")
    return target


def parse_moment(value: str, field: str) -> datetime:
    """Parse an ISO datetime, treating a naive value as UTC.

    Stored timestamps are UTC ISO strings; an operator typing a bare
    date or a naive datetime means UTC here, and comparing naive to
    aware would otherwise crash mid-report.
    """
    text = value.strip()
    if len(text) == 10:
        text = f"{text}T00:00:00"
    parsed = v.parse_moment(text, field)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def age_days(moment: str, as_of: datetime) -> int:
    """Whole days from an ISO timestamp to ``as_of`` (may be negative)."""
    return (as_of - parse_moment(moment, "timestamp")).days


def fk_index_gaps(db: Database) -> list[dict[str, Any]]:
    """Foreign-key columns with no index leading on them.

    An FK column that is not the first column of any index (or a
    single-column primary key / unique constraint) makes parent
    deletes and joins scan the child table; at scale that is the
    difference between a report and an outage.
    """
    gaps: list[dict[str, Any]] = []
    for table in user_tables(db):
        indexed_first: set[str] = set()
        for index in db.query(f"PRAGMA index_list({table})"):
            columns = db.query(f"PRAGMA index_info({index['name']})")
            if columns:
                indexed_first.add(str(columns[0]["name"]))
        for column in db.query(f"PRAGMA table_info({table})"):
            if int(column["pk"]) == 1:
                indexed_first.add(str(column["name"]))
        seen: set[str] = set()
        for fk in db.query(f"PRAGMA foreign_key_list({table})"):
            source = str(fk["from"])
            if source in seen:
                continue
            seen.add(source)
            if source not in indexed_first:
                gaps.append(
                    {
                        "table": table,
                        "column": source,
                        "references": f"{fk['table']}.{fk['to'] or 'id'}",
                    }
                )
    return gaps
