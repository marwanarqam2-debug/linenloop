"""Warehouse export runs: execute, ledger, retry.

Executing a job reads its dataset through the catalogue
allowlist (identifiers from the mapping, values bound), applies
each column's coercion, renders the target's format
deterministically and ledgers the run: row count, payload byte
count, SHA-256 checksum, the watermark span it covered and the
payload itself, so what was shipped can be re-read exactly. An
incremental run exports rows past the watermark and advances it
to the greatest watermark value shipped -- only on success. A
coercion or nullability failure is not an exception that erases
history: it ledgers a failed run naming the column and value,
leaves the watermark where it was, and the CLI answers exit 1.
Retrying is a new attempt chained to the original, bounded by
``max_retries``; a succeeded run is never retried.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
)
from linenloop.warehouse_common import (
    checksum_text,
    coerce_value,
    dataset_or_refuse,
    render_payload,
    require_count,
    stamp,
)
from linenloop.warehouse_jobs import get_job, job_columns
from linenloop.warehouse_targets import require_active_target

RUN_STATUSES = ("succeeded", "failed")
_RUN_SELECT = (
    "SELECT x.*, j.code AS job_code, j.dataset AS dataset,"
    " t.code AS target_code, t.format AS target_format"
    " FROM warehouse_runs x"
    " JOIN warehouse_jobs j ON j.id = x.job_id"
    " JOIN warehouse_targets t ON t.id = j.target_id"
)
MAX_RUN_ROWS = 100000


def _source_rows(
    db: Database, job: Row, columns: list[Row], max_rows: int
) -> tuple[list[Row], str]:
    """Source rows for one run plus the watermark they reach.

    Ordering is by rowid so the payload is deterministic; one row
    past the cap is fetched so over-cap exports fail, not truncate.
    """
    ds = dataset_or_refuse(str(job["dataset"]))
    names = [str(column["source_column"]) for column in columns]
    watermark_column = str(job["watermark_column"])
    select_names = list(names)
    if watermark_column and watermark_column not in select_names:
        select_names.append(watermark_column)
    where = ""
    params: list[object] = []
    watermark_from = str(job["watermark_value"])
    if job["load_mode"] == "incremental" and watermark_from:
        kind = ds.columns[watermark_column][0]
        bound: object = int(watermark_from) if kind == "number" else watermark_from
        where = f" WHERE {watermark_column} > ?"
        params.append(bound)
    sql = (
        f"SELECT {', '.join(select_names)} FROM {ds.table}{where}"  # noqa: S608
        " ORDER BY rowid LIMIT ?"
    )
    rows = db.query(sql, (*params, max_rows + 1))
    if len(rows) > max_rows:
        raise ValidationError(
            f"export exceeds the row cap of {max_rows}; raise --max-rows or narrow the watermark"
        )
    watermark_to = watermark_from
    if watermark_column and rows:
        values = [row[watermark_column] for row in rows if row[watermark_column] is not None]
        if values:
            watermark_to = str(max(values))
    return rows, watermark_to


def _coerce_rows(columns: list[Row], rows: list[Row]) -> list[dict[str, object]]:
    # First failure names its row, column and value.
    coerced: list[dict[str, object]] = []
    for index, row in enumerate(rows, start=1):
        out: dict[str, object] = {}
        for column in columns:
            source = str(column["source_column"])
            target = str(column["target_column"])
            value = row[source]
            if value is None or (isinstance(value, str) and value == ""):
                default = str(column["default_value"])
                if default:
                    # Defaults are stored as text and land as the
                    # target type directly, not through the source
                    # coercion (there is no source value to coerce).
                    out[target] = (
                        int(default)
                        if column["target_type"] in ("integer", "cents", "milli")
                        else default
                    )
                    continue
                elif int(column["nullable"]):
                    out[target] = None
                    continue
                else:
                    raise ValidationError(
                        f"row {index}: column {source} is empty but target {target} is not nullable"
                    )
            try:
                out[target] = coerce_value(value, str(column["coercion"]), source)
            except ValidationError as exc:
                raise ValidationError(f"row {index}: {exc}") from None
        coerced.append(out)
    return coerced


def _ledger(
    db: Database,
    actor: str,
    code: str,
    job: Row,
    attempt: int,
    retry_of_id: int | None,
    on: str,
    *,
    status: str,
    row_count: int = 0,
    payload: str = "",
    watermark_from: str = "",
    watermark_to: str = "",
    error_text: str = "",
) -> Row:
    create_coded(
        db,
        actor,
        "warehouse_runs",
        "warehouse_run",
        "export run",
        {
            "code": code,
            "job_id": int(job["id"]),
            "attempt": attempt,
            "retry_of_id": retry_of_id,
            "status": status,
            "started_on": on,
            "finished_on": on,
            "row_count": row_count,
            "byte_count": len(payload.encode("utf-8")),
            "checksum": checksum_text(payload) if status == "succeeded" else "",
            "watermark_from": watermark_from,
            "watermark_to": watermark_to,
            "payload": payload,
            "error_text": error_text,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "job": str(job["code"]), "status": status, "rows": row_count},
    )
    return get_run(db, code)


def _execute(
    db: Database,
    actor: str,
    code: str,
    job: Row,
    on: str,
    attempt: int,
    retry_of_id: int | None,
    max_rows: int,
) -> Row:
    if job["status"] != "active":
        raise StateError(f"export job {job['code']} is {job['status']}; only an active job runs")
    target = require_active_target(db, int(job["target_id"]), str(job["code"]))
    columns = job_columns(db, int(job["id"]))
    if not columns:
        raise StateError(f"export job {job['code']} has no column mappings")
    watermark_from = str(job["watermark_value"])
    try:
        rows, watermark_to = _source_rows(db, job, columns, max_rows)
        coerced = _coerce_rows(columns, rows)
    except ValidationError as exc:
        return _ledger(
            db,
            actor,
            code,
            job,
            attempt,
            retry_of_id,
            on,
            status="failed",
            watermark_from=watermark_from,
            watermark_to=watermark_from,
            error_text=str(exc),
        )
    payload = render_payload(
        str(target["format"]),
        [str(column["target_column"]) for column in columns],
        coerced,
    )
    run = _ledger(
        db,
        actor,
        code,
        job,
        attempt,
        retry_of_id,
        on,
        status="succeeded",
        row_count=len(coerced),
        payload=payload,
        watermark_from=watermark_from,
        watermark_to=watermark_to,
    )
    if job["watermark_column"] and watermark_to != watermark_from:
        db.execute(
            "UPDATE warehouse_jobs SET watermark_value = ? WHERE id = ?",
            (watermark_to, job["id"]),
        )
        audit_row(
            db,
            actor,
            "warehouse_job.watermark_advance",
            "warehouse_job",
            int(job["id"]),
            {"code": str(job["code"]), "from": watermark_from, "to": watermark_to},
        )
    return run


@mutation
def execute_run(
    db: Database,
    actor: str,
    code: str,
    job_code: str,
    on: str,
    max_rows: int = 10000,
) -> Row:
    code = v.require_code(code, "run code")
    day = v.parse_date(on, "run date").isoformat()
    cap = require_count(max_rows, "max rows", 1, MAX_RUN_ROWS)
    return _execute(db, actor, code, get_job(db, job_code), day, 1, None, cap)


@mutation
def retry_run(
    db: Database,
    actor: str,
    code: str,
    failed_code: str,
    on: str,
    max_rows: int = 10000,
) -> Row:
    code = v.require_code(code, "run code")
    day = v.parse_date(on, "run date").isoformat()
    cap = require_count(max_rows, "max rows", 1, MAX_RUN_ROWS)
    failed = get_run(db, failed_code)
    if failed["status"] != "failed":
        raise StateError(f"export run {failed_code} {failed['status']}; only a failed run retries")
    job = get_job(db, str(failed["job_code"]))
    attempt = int(failed["attempt"]) + 1
    if attempt > int(job["max_retries"]) + 1:
        raise StateError(
            f"export job {job['code']} allows {job['max_retries']} retries;"
            f" attempt {attempt} exceeds the budget"
        )
    return _execute(db, actor, code, job, day, attempt, int(failed["id"]), cap)


def get_run(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _RUN_SELECT, code, "export run")


def list_runs(
    db: Database,
    job_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, RUN_STATUSES)
    rows = list_select(
        db, _RUN_SELECT, "x.id", limit, ("j.code", job_code or None), ("x.status", cleaned)
    )
    for row in rows:
        row.pop("payload", None)
    return rows


def render_run(db: Database, code: str) -> Row:
    """The exact payload one run shipped, with its ledger facts."""
    run = get_run(db, code)
    return {
        "code": run["code"],
        "job_code": run["job_code"],
        "target_code": run["target_code"],
        "format": run["target_format"],
        "status": run["status"],
        "row_count": run["row_count"],
        "byte_count": run["byte_count"],
        "checksum": run["checksum"],
        "payload": run["payload"],
    }
