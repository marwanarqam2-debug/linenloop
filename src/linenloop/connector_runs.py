"""Connector execution: dry-run validation and applied imports.

Execution reuses the CSV import transaction discipline exactly: one
transaction for the file, a savepoint per row, good rows commit,
failures are collected with their row numbers, and partial success
is raised as :class:`PartialError` *after* commit so it can never
read as success. A dry run attempts every row through the real
domain creators and rolls each savepoint back, so "would import"
means the same rules, not a parallel approximation -- the run and
its row errors are still recorded, because a dry run that found
problems is evidence an operator will want tomorrow.

Source files are bounded (size, rows, columns, cell length), read
under an optional base directory, and only the basename and SHA-256
are stored: the history proves *which* file ran without recording
where on someone's disk it lived.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from linenloop import validation as v
from linenloop.connector_source import convert_row, parse_source
from linenloop.connectors import connector_mapping, get_connector
from linenloop.customers import add_customer
from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import PartialError, StateError, ValidationError
from linenloop.items import add_item
from linenloop.plants import add_plant
from linenloop.platform_common import (
    MAX_SOURCE_BYTES,
    canonical_json,
    read_bounded_text,
    sha256_text,
)
from linenloop.records import fetch_by_code
from linenloop.vehicles import add_vehicle

RUN_MODES = ("dry_run", "apply")
RUN_STATUSES = ("ok", "partial", "failed")


def _create_record(db: Database, actor: str, entity: str, values: dict[str, Any]) -> str:
    """Drive the domain creator for one converted row; return its code."""
    if entity == "customers":
        row = add_customer(
            db,
            actor,
            values["code"],
            values["name"],
            values["kind"],
            email=values.get("email") or "",
            phone=values.get("phone") or "",
            address=values.get("address") or "",
            credit_limit_cents=values.get("credit_limit") or 0,
            payment_terms_days=values.get("payment_terms_days") or 30,
        )
    elif entity == "items":
        row = add_item(
            db,
            actor,
            values["code"],
            values["name"],
            values["category"],
            values["rental"],
            values["replacement"],
            size_label=values.get("size_label") or "",
            fabric=values.get("fabric") or "",
            weight_grams=values.get("weight_grams") or 0,
            wash_program=values.get("wash_program") or "standard",
        )
    elif entity == "plants":
        row = add_plant(
            db,
            actor,
            values["code"],
            values["name"],
            address=values.get("address") or "",
            daily_capacity_grams=values.get("daily_capacity_grams") or 0,
            make_default=bool(values.get("is_default")),
        )
    else:  # vehicles
        row = add_vehicle(
            db,
            actor,
            values["code"],
            values["name"],
            values["capacity_grams"],
            values["capacity_pieces"],
            registration=values.get("registration") or "",
        )
    return str(row["code"])


def _run_code(db: Database, connector: Row) -> str:
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM connector_runs WHERE connector_id = ?",
        (connector["id"],),
    )
    number = int(row["n"]) + 1 if row else 1
    while db.query_one(
        "SELECT id FROM connector_runs WHERE code = ?",
        (f"{connector['code']}-{number:04d}",),
    ):
        number += 1
    return f"{connector['code']}-{number:04d}"


def run_connector(
    db: Database,
    actor: str,
    code: str,
    path: str | Path,
    mode: str = "dry_run",
    base_dir: str | Path | None = None,
) -> Row:
    """Run a connector over a source file; see module docstring.

    ``apply`` with row failures commits the good rows, records the
    run, then raises :class:`PartialError` naming the run code.
    ``dry_run`` always returns the run row; its ``rows_failed``
    drives the CLI's exit 1.
    """
    actor = require_actor(actor)
    mode = v.require_choice(mode, RUN_MODES, "connector run mode")
    connector = get_connector(db, code)
    if connector["status"] != "active":
        raise StateError(f"connector {code} is {connector['status']}; it cannot run")
    mapping = connector_mapping(connector)
    text = read_bounded_text(path, "connector source", base_dir, MAX_SOURCE_BYTES)
    columns, rows = parse_source(str(connector["source_format"]), text)
    if connector["source_format"] == "csv":
        missing = sorted(
            {spec["source"] for spec in mapping.values() if "source" in spec} - set(columns)
        )
        if missing:
            raise ValidationError(
                f"connector source is missing mapped column(s): {', '.join(missing)}"
            )
    used = {spec["source"] for spec in mapping.values() if "source" in spec}
    ignored = sorted(set(columns) - used)
    entity = str(connector["target_entity"])
    created: list[str] = []
    errors: list[tuple[int, str, str]] = []
    seen_codes: set[str] = set()
    started = utc_now()
    with db.write():
        run_code = _run_code(db, connector)
        cursor = db.execute(
            "INSERT INTO connector_runs (code, connector_id, mode, source_name,"
            " source_sha256, status, actor, started_at, finished_at)"
            " VALUES (?, ?, ?, ?, ?, 'failed', ?, ?, ?)",
            (
                run_code,
                connector["id"],
                mode,
                Path(str(path)).name,
                sha256_text(text),
                actor,
                started,
                started,
            ),
        )
        run_id = int(cursor.lastrowid or 0)
        for row_number, raw in rows:
            values, field_errors = convert_row(entity, mapping, raw)
            if field_errors:
                errors.extend((row_number, f, m) for f, m in field_errors)
                continue
            record_code = str(values.get("code", ""))
            if record_code in seen_codes:
                errors.append((row_number, "code", f"code {record_code} appears twice in the file"))
                continue
            seen_codes.add(record_code)
            db.execute("SAVEPOINT connector_row")
            try:
                created_code = _create_record(db, actor, entity, values)
            except Exception as exc:  # row failures are data, recorded below
                db.execute("ROLLBACK TO connector_row")
                errors.append((row_number, "", str(exc)))
            else:
                if mode == "dry_run":
                    # Prove the row, keep nothing: the creator's rows
                    # and audit entries roll back with the savepoint.
                    db.execute("ROLLBACK TO connector_row")
                created.append(created_code)
            finally:
                db.execute("RELEASE connector_row")
        failed_rows = len({row_number for row_number, _f, _m in errors})
        status = "ok" if not errors else ("partial" if created else "failed")
        summary = {"created": created, "ignored_columns": ignored}
        db.execute(
            "UPDATE connector_runs SET status = ?, rows_total = ?, rows_ok = ?,"
            " rows_failed = ?, summary = ?, finished_at = ? WHERE id = ?",
            (
                status,
                len(rows),
                len(created),
                failed_rows,
                canonical_json(summary),
                utc_now(),
                run_id,
            ),
        )
        for row_number, field, message in errors:
            db.execute(
                "INSERT OR IGNORE INTO connector_row_errors"
                " (run_id, row_number, field, message) VALUES (?, ?, ?, ?)",
                (run_id, row_number, field, message[:500]),
            )
        db.audit(
            actor,
            "connector.run",
            "connector_run",
            run_id,
            {
                "code": run_code,
                "mode": mode,
                "status": status,
                "rows_ok": len(created),
                "rows_failed": failed_rows,
            },
        )
    run = get_connector_run(db, run_code)
    if mode == "apply" and errors:
        raise PartialError(
            f"connector {code} run {run_code} partially applied:"
            f" {len(created)} created, {run['rows_failed']} row(s) failed"
        )
    return run


def get_connector_run(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT r.*, c.code AS connector_code FROM connector_runs r"
        " JOIN connectors c ON c.id = r.connector_id WHERE r.code = ?",
        code,
        "connector run",
        "run code",
    )
    row["summary"] = json.loads(str(row["summary"]))
    return row


def list_connector_runs(
    db: Database,
    connector_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, RUN_STATUSES)
    if connector_code is not None:
        get_connector(db, connector_code)
    return db.query(
        "SELECT r.*, c.code AS connector_code FROM connector_runs r"
        " JOIN connectors c ON c.id = r.connector_id"
        " WHERE (? IS NULL OR c.code = ?) AND (? IS NULL OR r.status = ?)"
        " ORDER BY r.id DESC LIMIT ?",
        (connector_code, connector_code, status, status, limit),
    )


def list_row_errors(db: Database, run_code: str, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    run = get_connector_run(db, run_code)
    return db.query(
        "SELECT * FROM connector_row_errors WHERE run_id = ? ORDER BY row_number, field LIMIT ?",
        (run["id"], limit),
    )
