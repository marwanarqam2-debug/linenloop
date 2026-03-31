"""Warehouse export jobs: dataset, column mappings, watermark.

A job binds one catalogue dataset to one target. Its column
mappings are the contract with the downstream schema: each names
a source column (allowlisted, with its catalogue type), a target
column identifier, a target type and the one coercion that
bridges them, plus nullability and an optional default. Mappings
are editable only while the job is a draft -- once a job is
active its shape is what consumers read, and reshaping it under
them is a new job, exactly as a report definition's dataset is
immutable. Incremental jobs carry a watermark column (number or
date) and the last value successfully exported; the watermark
advances only on a succeeded run, and resetting it (a backfill)
is an audited act allowed only while the job is not active.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
)
from linenloop.warehouse_common import (
    dataset_or_refuse,
    insert_child_row,
    party_code,
    require_count,
    require_identifier,
    source_column_type,
    stamp,
    validate_coercion,
)
from linenloop.warehouse_targets import get_target

LOAD_MODES = ("full", "incremental")
JOB_STATUSES = ("draft", "active", "paused", "retired")
_JOB_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("paused", "retired"),
    "paused": ("active", "retired"),
    "retired": (),
}
_JOB_SELECT = (
    "SELECT x.*, t.code AS target_code, t.format AS target_format,"
    " t.status AS target_status FROM warehouse_jobs x"
    " JOIN warehouse_targets t ON t.id = x.target_id"
)


@mutation
def add_job(
    db: Database,
    actor: str,
    code: str,
    name: str,
    target_code: str,
    dataset: str,
    owner: str,
    load_mode: str = "full",
    watermark_column: str = "",
    max_retries: int = 3,
) -> Row:
    code = v.require_code(code, "job code")
    target = get_target(db, target_code)
    if target["status"] == "retired":
        raise StateError(f"export target {target_code} is retired; it takes no new jobs")
    ds = dataset_or_refuse(dataset)
    mode = v.require_choice(load_mode, LOAD_MODES, "load mode")
    watermark = watermark_column.strip()
    if mode == "incremental" and not watermark:
        raise ValidationError("an incremental job needs a watermark column")
    if watermark:
        kind = source_column_type(ds, watermark, "watermark column")
        if kind not in ("number", "date"):
            raise ValidationError(
                f"watermark column {watermark} is {kind};"
                " only a number or date column can order an incremental load"
            )
    create_coded(
        db,
        actor,
        "warehouse_jobs",
        "warehouse_job",
        "export job",
        {
            "code": code,
            "name": v.require_text(name, "job name"),
            "target_id": int(target["id"]),
            "dataset": ds.key,
            "load_mode": mode,
            "watermark_column": watermark,
            "max_retries": require_count(max_retries, "max retries", 0, 20),
            "owner": party_code(owner, "owner code"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_job(db, code)


def get_job(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _JOB_SELECT, code, "export job")


def job_detail(db: Database, code: str) -> Row:
    """One job with its column mappings in export order."""
    job = get_job(db, code)
    job["columns"] = job_columns(db, int(job["id"]))
    return job


def job_columns(db: Database, job_id: int) -> list[Row]:
    return db.query(
        "SELECT * FROM warehouse_job_columns WHERE job_id = ? ORDER BY position",
        (job_id,),
    )


def list_jobs(
    db: Database,
    status: str | None = None,
    dataset: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, JOB_STATUSES)
    ds_key = dataset_or_refuse(dataset).key if dataset else None
    return list_select(
        db, _JOB_SELECT, "x.code", limit, ("x.status", cleaned), ("x.dataset", ds_key)
    )


@mutation
def add_job_column(
    db: Database,
    actor: str,
    job_code: str,
    source_column: str,
    target_column: str,
    target_type: str,
    coercion: str = "identity",
    nullable: bool = True,
    default_value: str = "",
) -> Row:
    job = get_job(db, job_code)
    if job["status"] != "draft":
        raise StateError(
            f"export job {job_code} is {job['status']}; column mappings are editable only in draft"
        )
    ds = dataset_or_refuse(str(job["dataset"]))
    source = source_column.strip()
    source_type = source_column_type(ds, source)
    target = require_identifier(target_column, "target column")
    chosen_type, chosen_coercion = validate_coercion(source, source_type, target_type, coercion)
    default = default_value.strip()
    if default and chosen_type in ("integer", "cents", "milli"):
        try:
            int(default)
        except ValueError:
            raise ValidationError(
                f"default value for a {chosen_type} column must be an integer: {default!r}"
            ) from None
    if default and chosen_type == "date":
        v.parse_date(default, "default value")
    existing = job_columns(db, int(job["id"]))
    if any(str(row["target_column"]) == target for row in existing):
        raise ConflictError(f"export job {job_code} already maps a column to {target}")
    insert_child_row(
        db,
        "warehouse_job_columns",
        {
            "job_id": int(job["id"]),
            "position": len(existing) + 1,
            "source_column": source,
            "target_column": target,
            "source_type": source_type,
            "target_type": chosen_type,
            "coercion": chosen_coercion,
            "nullable": 1 if nullable else 0,
            "default_value": default,
        },
    )
    audit_row(
        db,
        actor,
        "warehouse_job.column_add",
        "warehouse_job",
        int(job["id"]),
        {"code": job_code, "source_column": source, "target_column": target},
    )
    return job_detail(db, job_code)


@mutation
def set_job_status(db: Database, actor: str, code: str, status: str) -> Row:
    job = get_job(db, code)
    if status.strip().lower() == "active":
        if not job_columns(db, int(job["id"])):
            raise StateError(f"export job {code} has no column mappings; it cannot activate")
        if job["target_status"] == "retired":
            raise StateError(
                f"export target {job['target_code']} is retired; job {code} cannot activate"
            )
    move_status(
        db,
        actor,
        "warehouse_jobs",
        "warehouse_job",
        "export job",
        job,
        status,
        _JOB_TRANSITIONS,
    )
    return get_job(db, code)


@mutation
def reset_watermark(db: Database, actor: str, code: str, value: str = "") -> Row:
    """Rewind a job's watermark for a backfill; audited, not while active."""
    job = get_job(db, code)
    if job["status"] == "active":
        raise StateError(f"export job {code} is active; pause it before resetting its watermark")
    if not job["watermark_column"]:
        raise StateError(f"export job {code} has no watermark column to reset")
    cleaned = value.strip()
    if cleaned:
        ds = dataset_or_refuse(str(job["dataset"]))
        kind = source_column_type(ds, str(job["watermark_column"]), "watermark column")
        if kind == "number":
            try:
                cleaned = str(int(cleaned))
            except ValueError:
                raise ValidationError(f"watermark value must be an integer: {value!r}") from None
        else:
            cleaned = v.parse_date(cleaned, "watermark value").isoformat()
    db.execute("UPDATE warehouse_jobs SET watermark_value = ? WHERE id = ?", (cleaned, job["id"]))
    audit_row(
        db,
        actor,
        "warehouse_job.watermark_reset",
        "warehouse_job",
        int(job["id"]),
        {"code": code, "from": str(job["watermark_value"]), "to": cleaned},
    )
    return get_job(db, code)
