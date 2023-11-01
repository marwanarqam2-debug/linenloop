"""Admin diagnostics bundle: support evidence without the secrets.

A bundle is what an operator sends when something is wrong: build
and schema versions, doctor checks, table counts, platform state
by status, recent error events and audit action counts. It is
built from an allowlist of sections -- never by dumping tables --
and the assembled document then passes through the redactor in
:mod:`linenloop.platform_common` as a second line of defence, so
an error message that embedded an email or a bearer token is
scrubbed even though no section intended to include one.

Deliberately absent: customer/item rows, config values (keys and
scopes only), connector mappings and defaults, plugin manifest
bodies, webhook secrets, API key hashes, file paths, actor names
in error history. The stored bundle is the redacted document
itself with its hash, so what was sent can be re-shown exactly.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from linenloop import __version__
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.export_spec import EXPORT_VERSION
from linenloop.health import health_report
from linenloop.platform_common import (
    canonical_json,
    document_sha256,
    redact_document,
    write_bounded_text,
)
from linenloop.records import fetch_by_code, list_coded_columns
from linenloop.resilience_common import schema_version, user_tables

BUNDLE_FORMAT = "linenloop-diagnostics"
BUNDLE_VERSION = 1
MAX_RECENT_ERRORS = 100
# table -> status column (bundles name theirs health_status).
_PLATFORM_TABLES = {
    "plugins": "status",
    "connectors": "status",
    "connector_runs": "status",
    "jobs": "status",
    "job_runs": "status",
    "config_change_sets": "status",
    "diagnostics_bundles": "health_status",
}


def _status_counts(db: Database, table: str) -> dict[str, int]:
    # Table/column names come from the literal dict above, never input.
    column = _PLATFORM_TABLES[table]
    sql = f"SELECT {column} AS status, COUNT(*) AS n FROM {table} GROUP BY {column}"  # noqa: S608
    rows = db.query(sql)
    return {str(row["status"]): int(row["n"]) for row in rows}


def _recent_errors(db: Database, limit: int) -> list[dict[str, Any]]:
    if limit == 0:
        return []
    rows = db.query(
        "SELECT error_type, command, message, status, occurrences, last_seen_at"
        " FROM error_events ORDER BY last_seen_at DESC, id DESC LIMIT ?",
        (limit,),
    )
    # actor is omitted on purpose: who was working is not needed to
    # diagnose what broke, and usernames are personal data.
    return [dict(row) for row in rows]


def _audit_action_counts(db: Database, limit: int = 5000) -> dict[str, int]:
    rows = db.query("SELECT action FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))
    counts: dict[str, int] = {}
    for row in rows:
        action = str(row["action"])
        counts[action] = counts.get(action, 0) + 1
    return dict(sorted(counts.items()))


def _config_summary(db: Database) -> dict[str, Any]:
    rows = db.query(
        "SELECT config_key, tenant_id FROM tenant_config_values ORDER BY config_key, tenant_id"
    )
    return {
        "values_set": len(rows),
        # Keys and scope only; values may carry free text (document
        # footers, sender names) that a bundle has no business in.
        "keys": [
            {"key": row["config_key"], "scope": "global" if row["tenant_id"] == 0 else "tenant"}
            for row in rows
        ],
    }


def build_bundle(db: Database, recent_errors: int = 20) -> dict[str, Any]:
    """Assemble and redact a bundle document. Reads only."""
    v.require_int(recent_errors, "recent errors", 0, MAX_RECENT_ERRORS)
    report = health_report(db)
    tables = user_tables(db)
    table_set = set(tables)
    document: dict[str, Any] = {
        "format": BUNDLE_FORMAT,
        "version": BUNDLE_VERSION,
        "generated_at": utc_now(),
        "versions": {
            "linenloop": __version__,
            "schema": schema_version(db),
            "export": EXPORT_VERSION,
        },
        "health": {
            "status": report["status"],
            "checks": report["checks"],
        },
        "counts": report["counts"],
        "platform": {
            table: _status_counts(db, table) for table in _PLATFORM_TABLES if table in table_set
        },
        "recent_errors": _recent_errors(db, recent_errors) if "error_events" in table_set else [],
        "recent_audit_actions": _audit_action_counts(db),
        "config": _config_summary(db) if "tenant_config_values" in table_set else {},
    }
    redacted, count = redact_document(document)
    redacted["redaction_count"] = count
    result: dict[str, Any] = redacted
    return result


def _next_code(db: Database) -> str:
    row = db.query_one("SELECT COUNT(*) AS n FROM diagnostics_bundles")
    number = int(row["n"]) + 1 if row else 1
    while db.query_one(
        "SELECT id FROM diagnostics_bundles WHERE code = ?", (f"DIAG-{number:04d}",)
    ):
        number += 1
    return f"DIAG-{number:04d}"


@mutation
def create_bundle(db: Database, actor: str, recent_errors: int = 20) -> dict[str, Any]:
    """Build, persist and return a redacted diagnostics bundle."""
    document = build_bundle(db, recent_errors)
    code = _next_code(db)
    cursor = db.execute(
        "INSERT INTO diagnostics_bundles (code, health_status, document,"
        " document_sha256, redaction_count, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            document["health"]["status"],
            canonical_json(document),
            document_sha256(document),
            document["redaction_count"],
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "diagnostics.bundle",
        "diagnostics_bundle",
        int(cursor.lastrowid or 0),
        {
            "code": code,
            "health": document["health"]["status"],
            "redactions": document["redaction_count"],
        },
    )
    return {"code": code, **document}


def write_bundle_file(
    db: Database,
    actor: str,
    path: str | Path,
    base_dir: str | Path | None = None,
    recent_errors: int = 20,
    force: bool = False,
) -> dict[str, Any]:
    """Create a bundle and write it 0600 under the declared base."""
    bundle = create_bundle(db, actor, recent_errors)
    text = json.dumps(bundle, indent=2, sort_keys=True) + "\n"
    written = write_bounded_text(path, text, "diagnostics bundle", base_dir, force)
    return {
        "code": bundle["code"],
        "path": str(written),
        "health_status": bundle["health"]["status"],
        "redaction_count": bundle["redaction_count"],
    }


def get_bundle(db: Database, code: str) -> dict[str, Any]:
    row = fetch_by_code(
        db,
        "SELECT * FROM diagnostics_bundles WHERE code = ?",
        code,
        "diagnostics bundle",
        "bundle code",
    )
    return {"code": row["code"], **json.loads(str(row["document"]))}


def list_bundles(db: Database, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    # Explicit columns: listings never carry the bundle document.
    return list_coded_columns(
        db,
        "diagnostics_bundles",
        "id, code, health_status, document_sha256, redaction_count, actor, created_at",
        limit,
    )
