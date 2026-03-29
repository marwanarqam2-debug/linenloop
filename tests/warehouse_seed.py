"""Seed shapes for the warehouse round: target, job, metric, contract.

Two customers with hand-checkable credit limits (500000 and
250000 cents) feed an incremental CSV export whose payload is
known byte for byte; the same customers back a certified sum
metric sliced by kind, and a published 1.0 contract schema.
Actors are named per role because certification and publication
are second-person: sam drafts, jo certifies and publishes.
"""

from __future__ import annotations

from conftest import ACTOR, make_customer
from linenloop import (
    warehouse_compatibility,
    warehouse_contracts,
    warehouse_dimensions,
    warehouse_jobs,
    warehouse_metrics,
    warehouse_targets,
)
from linenloop.db import Database

SECOND = "jo"

EXPECTED_CSV = (
    "customer_code,kind,credit_limit_cents,terms_milli\n"
    "HTL-01,HOTEL,500000,30000\n"
    "HTL-02,HOSPITAL,250000,14000\n"
)


def seed_customers(db: Database) -> None:
    make_customer(
        db,
        code="HTL-01",
        name="Harbour Hotel",
        kind="hotel",
        credit_limit_cents=500000,
        payment_terms_days=30,
    )
    make_customer(
        db,
        code="HTL-02",
        name="City Hospital",
        kind="hospital",
        credit_limit_cents=250000,
        payment_terms_days=14,
    )


def warehouse_world(db: Database) -> None:
    """Customers, active incremental export job, metric, contract."""
    seed_customers(db)
    warehouse_targets.add_target(
        db,
        ACTOR,
        "WH-1",
        "Analytics warehouse",
        "warehouse",
        "wh.linenloop",
        "DATA-TEAM",
    )
    warehouse_jobs.add_job(
        db,
        ACTOR,
        "EXP-CUST",
        "Customers to warehouse",
        "WH-1",
        "customers",
        "DATA-TEAM",
        load_mode="incremental",
        watermark_column="id",
    )
    warehouse_jobs.add_job_column(
        db, ACTOR, "EXP-CUST", "code", "customer_code", "text", nullable=False
    )
    warehouse_jobs.add_job_column(db, ACTOR, "EXP-CUST", "kind", "kind", "text", coercion="upper")
    warehouse_jobs.add_job_column(
        db, ACTOR, "EXP-CUST", "credit_limit_cents", "credit_limit_cents", "cents"
    )
    warehouse_jobs.add_job_column(
        db,
        ACTOR,
        "EXP-CUST",
        "payment_terms_days",
        "terms_milli",
        "milli",
        coercion="scale1000",
    )
    warehouse_jobs.set_job_status(db, ACTOR, "EXP-CUST", "active")
    certified_metric(db)
    active_contract(db)


def certified_metric(db: Database) -> None:
    """Sum of credit limits, sliceable by customer kind, certified."""
    warehouse_dimensions.add_dimension(
        db, ACTOR, "DIM-KIND", "Customer kind", "customers", "kind", "DATA-TEAM"
    )
    warehouse_metrics.add_metric(
        db,
        ACTOR,
        "MET-CREDIT",
        "Total credit limit",
        "customers",
        "sum",
        "DATA-TEAM",
        "Sum of customer credit limits in cents",
        measure="credit_limit_cents",
        unit="cents",
    )
    warehouse_dimensions.link_metric_dimension(db, ACTOR, "MET-CREDIT", "DIM-KIND")
    warehouse_metrics.set_metric_status(db, SECOND, "MET-CREDIT", "certified", on="2027-02-01")


def active_contract(db: Database) -> None:
    """OPS -> BI-TEAM customers contract, schema 1.0 published, active."""
    warehouse_contracts.add_contract(
        db,
        ACTOR,
        "CON-1",
        "Customers feed",
        "OPS",
        "BI-TEAM",
        "customers",
        24,
        9900,
        "DATA-TEAM",
    )
    warehouse_contracts.add_contract_version(db, ACTOR, "VER-1", "CON-1", 1, 0)
    warehouse_contracts.add_contract_column(
        db, ACTOR, "VER-1", "customer_code", "text", nullable=False, is_key=True
    )
    warehouse_contracts.add_contract_column(db, ACTOR, "VER-1", "kind", "text")
    warehouse_contracts.add_contract_column(db, ACTOR, "VER-1", "credit_limit_cents", "cents")
    warehouse_compatibility.publish_version(db, SECOND, "VER-1", "2027-02-01")
    warehouse_contracts.set_contract_status(db, ACTOR, "CON-1", "active")
