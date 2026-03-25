"""Warehouse exports: payloads, checksums, watermarks, retries."""

from __future__ import annotations

import hashlib

import pytest

from conftest import ACTOR, make_customer
from linenloop import warehouse_jobs, warehouse_runs, warehouse_targets
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from warehouse_seed import EXPECTED_CSV, warehouse_world


def test_incremental_run_payload_checksum_and_watermark(db: Database) -> None:
    warehouse_world(db)
    run = warehouse_runs.execute_run(db, ACTOR, "RUN-1", "EXP-CUST", "2027-02-02")
    assert run["status"] == "succeeded"
    assert run["payload"] == EXPECTED_CSV
    assert run["row_count"] == 2
    assert run["byte_count"] == len(EXPECTED_CSV.encode("utf-8"))
    assert run["checksum"] == hashlib.sha256(EXPECTED_CSV.encode("utf-8")).hexdigest()
    assert (run["watermark_from"], run["watermark_to"]) == ("", "2")
    assert warehouse_jobs.get_job(db, "EXP-CUST")["watermark_value"] == "2"
    # Nothing new past the watermark: header only, watermark held.
    empty = warehouse_runs.execute_run(db, ACTOR, "RUN-2", "EXP-CUST", "2027-02-03")
    assert empty["row_count"] == 0
    assert empty["payload"] == "customer_code,kind,credit_limit_cents,terms_milli\n"
    assert (empty["watermark_from"], empty["watermark_to"]) == ("2", "2")
    # A new customer ships alone on the next incremental run.
    make_customer(
        db,
        code="HTL-03",
        name="Spa",
        kind="hotel",
        credit_limit_cents=100000,
        payment_terms_days=7,
    )
    third = warehouse_runs.execute_run(db, ACTOR, "RUN-3", "EXP-CUST", "2027-02-04")
    assert third["row_count"] == 1
    assert third["payload"].endswith("HTL-03,HOTEL,100000,7000\n")
    assert (third["watermark_from"], third["watermark_to"]) == ("2", "3")
    rendered = warehouse_runs.render_run(db, "RUN-1")
    assert rendered["payload"] == EXPECTED_CSV
    assert rendered["format"] == "csv"


def test_jsonl_target_renders_compact_lines(db: Database) -> None:
    warehouse_world(db)
    warehouse_targets.add_target(
        db,
        ACTOR,
        "LAKE-1",
        "Lake drop",
        "lake",
        "s3://linen/customers",
        "DATA-TEAM",
        format="jsonl",
    )
    warehouse_jobs.add_job(
        db, ACTOR, "EXP-JSON", "Customers JSON", "LAKE-1", "customers", "DATA-TEAM"
    )
    warehouse_jobs.add_job_column(
        db, ACTOR, "EXP-JSON", "code", "customer_code", "text", nullable=False
    )
    warehouse_jobs.add_job_column(
        db, ACTOR, "EXP-JSON", "credit_limit_cents", "credit_limit_cents", "cents"
    )
    warehouse_jobs.set_job_status(db, ACTOR, "EXP-JSON", "active")
    run = warehouse_runs.execute_run(db, ACTOR, "RUN-J", "EXP-JSON", "2027-02-02")
    assert run["payload"] == (
        '{"customer_code":"HTL-01","credit_limit_cents":500000}\n'
        '{"customer_code":"HTL-02","credit_limit_cents":250000}\n'
    )


def test_failed_run_ledgers_and_retry_budget(db: Database) -> None:
    warehouse_world(db)
    # kind is text; parsing it as an integer fails on the first row.
    warehouse_jobs.add_job(
        db,
        ACTOR,
        "EXP-BAD",
        "Broken mapping",
        "WH-1",
        "customers",
        "DATA-TEAM",
        max_retries=1,
    )
    warehouse_jobs.add_job_column(
        db, ACTOR, "EXP-BAD", "kind", "kind_code", "integer", coercion="parse_int"
    )
    warehouse_jobs.set_job_status(db, ACTOR, "EXP-BAD", "active")
    failed = warehouse_runs.execute_run(db, ACTOR, "RUN-B1", "EXP-BAD", "2027-02-02")
    assert failed["status"] == "failed"
    assert failed["payload"] == "" and failed["checksum"] == ""
    assert "hotel" in failed["error_text"]
    assert failed["attempt"] == 1
    retry = warehouse_runs.retry_run(db, ACTOR, "RUN-B2", "RUN-B1", "2027-02-03")
    assert retry["status"] == "failed" and retry["attempt"] == 2
    assert retry["retry_of_id"] == failed["id"]
    with pytest.raises(StateError, match="retries"):
        warehouse_runs.retry_run(db, ACTOR, "RUN-B3", "RUN-B2", "2027-02-04")
    warehouse_runs.execute_run(db, ACTOR, "RUN-OK", "EXP-CUST", "2027-02-04")
    with pytest.raises(StateError, match="only a failed run"):
        warehouse_runs.retry_run(db, ACTOR, "RUN-B4", "RUN-OK", "2027-02-05")


def test_row_cap_fails_without_advancing_watermark(db: Database) -> None:
    warehouse_world(db)
    run = warehouse_runs.execute_run(db, ACTOR, "RUN-CAP", "EXP-CUST", "2027-02-02", max_rows=1)
    assert run["status"] == "failed"
    assert "row cap" in run["error_text"]
    assert warehouse_jobs.get_job(db, "EXP-CUST")["watermark_value"] == ""


def test_mapping_validation(db: Database) -> None:
    warehouse_world(db)
    warehouse_jobs.add_job(db, ACTOR, "EXP-X", "Draft job", "WH-1", "customers", "DATA-TEAM")
    with pytest.raises(ValidationError, match="\\*_cents"):
        warehouse_jobs.add_job_column(
            db, ACTOR, "EXP-X", "payment_terms_days", "terms_cents", "cents"
        )
    with pytest.raises(ValidationError, match="no coercion bridges"):
        warehouse_jobs.add_job_column(db, ACTOR, "EXP-X", "credit_limit_cents", "credit_on", "date")
    with pytest.raises(ValidationError, match="customers column"):
        warehouse_jobs.add_job_column(db, ACTOR, "EXP-X", "email", "email", "text")
    warehouse_jobs.add_job_column(db, ACTOR, "EXP-X", "code", "customer_code", "text")
    with pytest.raises(ConflictError, match="already maps"):
        warehouse_jobs.add_job_column(db, ACTOR, "EXP-X", "name", "customer_code", "text")
    with pytest.raises(ValidationError, match="dataset must be one of"):
        warehouse_jobs.add_job(db, ACTOR, "EXP-Y", "Nope", "WH-1", "secrets", "DATA-TEAM")
    with pytest.raises(ValidationError, match="watermark column"):
        warehouse_jobs.add_job(
            db,
            ACTOR,
            "EXP-Z",
            "Nope",
            "WH-1",
            "customers",
            "DATA-TEAM",
            load_mode="incremental",
        )
    # Active mappings are frozen.
    with pytest.raises(StateError, match="only in draft"):
        warehouse_jobs.add_job_column(db, ACTOR, "EXP-CUST", "name", "customer_name", "text")


def test_paused_target_and_job_block_runs(db: Database) -> None:
    warehouse_world(db)
    warehouse_targets.set_target_status(db, ACTOR, "WH-1", "paused")
    with pytest.raises(StateError, match="only an active target"):
        warehouse_runs.execute_run(db, ACTOR, "RUN-P", "EXP-CUST", "2027-02-02")
    warehouse_targets.set_target_status(db, ACTOR, "WH-1", "active")
    warehouse_jobs.set_job_status(db, ACTOR, "EXP-CUST", "paused")
    with pytest.raises(StateError, match="only an active job"):
        warehouse_runs.execute_run(db, ACTOR, "RUN-P2", "EXP-CUST", "2027-02-02")
    # Watermark reset is a paused-job act, audited as a backfill.
    warehouse_jobs.set_job_status(db, ACTOR, "EXP-CUST", "active")
    warehouse_runs.execute_run(db, ACTOR, "RUN-P3", "EXP-CUST", "2027-02-02")
    with pytest.raises(StateError, match="pause it before resetting"):
        warehouse_jobs.reset_watermark(db, ACTOR, "EXP-CUST")
    warehouse_jobs.set_job_status(db, ACTOR, "EXP-CUST", "paused")
    reset = warehouse_jobs.reset_watermark(db, ACTOR, "EXP-CUST", "1")
    assert reset["watermark_value"] == "1"
    warehouse_jobs.set_job_status(db, ACTOR, "EXP-CUST", "active")
    backfill = warehouse_runs.execute_run(db, ACTOR, "RUN-P4", "EXP-CUST", "2027-02-05")
    assert backfill["row_count"] == 1
    assert "HTL-02" in backfill["payload"] and "HTL-01" not in backfill["payload"]


def test_retire_target_refuses_over_live_jobs(db: Database) -> None:
    warehouse_world(db)
    with pytest.raises(StateError, match="live job"):
        warehouse_targets.set_target_status(db, ACTOR, "WH-1", "retired")
    warehouse_jobs.set_job_status(db, ACTOR, "EXP-CUST", "retired")
    retired = warehouse_targets.set_target_status(db, ACTOR, "WH-1", "retired")
    assert retired["status"] == "retired"
