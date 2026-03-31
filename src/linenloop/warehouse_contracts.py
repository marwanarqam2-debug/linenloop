"""Data contracts: a producer's promise to a named consumer.

A contract binds a producer to a consumer over one dataset with
two SLA terms -- freshness in hours, completeness in basis
points -- evaluated in :mod:`linenloop.warehouse_sla`. Its schema
lives in versions: typed columns drafted, then published by a
second person under the compatibility rules in
:mod:`linenloop.warehouse_compatibility`. A contract activates
only once a version is published (a promise with no schema is not
a promise), deprecates when consumers should migrate, and
retires at the end; producer and consumer must differ, because a
team promising itself nothing is bookkeeping theatre.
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
    require_bps,
    require_count,
    require_identifier,
    stamp,
)

CONTRACT_STATUSES = ("draft", "active", "deprecated", "retired")
_CONTRACT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("deprecated",),
    "deprecated": ("retired",),
    "retired": (),
}
COLUMN_TYPES = ("integer", "cents", "bps", "text", "date", "boolean")
_CONTRACT_SELECT = "SELECT x.* FROM warehouse_contracts x"
_VERSION_SELECT = (
    "SELECT x.*, c.code AS contract_code, c.status AS contract_status,"
    " c.producer AS producer, c.consumer AS consumer"
    " FROM warehouse_contract_versions x"
    " JOIN warehouse_contracts c ON c.id = x.contract_id"
)


@mutation
def add_contract(
    db: Database,
    actor: str,
    code: str,
    name: str,
    producer: str,
    consumer: str,
    dataset: str,
    freshness_sla_hours: int,
    completeness_min_bps: int,
    owner: str,
) -> Row:
    code = v.require_code(code, "contract code")
    producer = party_code(producer, "producer code")
    consumer = party_code(consumer, "consumer code")
    if producer.lower() == consumer.lower():
        raise ValidationError("a data contract needs distinct producer and consumer")
    create_coded(
        db,
        actor,
        "warehouse_contracts",
        "warehouse_contract",
        "data contract",
        {
            "code": code,
            "name": v.require_text(name, "contract name"),
            "producer": producer,
            "consumer": consumer,
            "dataset": dataset_or_refuse(dataset).key,
            "freshness_sla_hours": require_count(
                freshness_sla_hours, "freshness SLA hours", 1, 8760
            ),
            "completeness_min_bps": require_bps(completeness_min_bps, "completeness minimum bps")
            or _refuse_zero_completeness(),
            "owner": party_code(owner, "owner code"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_contract(db, code)


def _refuse_zero_completeness() -> int:
    raise ValidationError("completeness minimum bps must be at least 1")


def get_contract(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _CONTRACT_SELECT, code, "data contract")


def contract_detail(db: Database, code: str) -> Row:
    """One contract with its versions and open-breach count."""
    contract = get_contract(db, code)
    contract["versions"] = db.query(
        "SELECT code, major, minor, status, compatibility, breaking_count,"
        " nonbreaking_count, fingerprint, published_by, published_on"
        " FROM warehouse_contract_versions WHERE contract_id = ?"
        " ORDER BY major, minor",
        (contract["id"],),
    )
    breaches = db.query_one(
        "SELECT COUNT(*) AS n FROM warehouse_breaches"
        " WHERE contract_id = ? AND status IN ('open', 'acknowledged')",
        (contract["id"],),
    )
    contract["open_breaches"] = int(breaches["n"]) if breaches else 0
    return contract


def list_contracts(
    db: Database,
    status: str | None = None,
    producer: str | None = None,
    consumer: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CONTRACT_STATUSES)
    return list_select(
        db,
        _CONTRACT_SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("x.producer", producer or None),
        ("x.consumer", consumer or None),
    )


@mutation
def set_contract_status(db: Database, actor: str, code: str, status: str) -> Row:
    contract = get_contract(db, code)
    if status.strip().lower() == "active":
        published = db.query_one(
            "SELECT COUNT(*) AS n FROM warehouse_contract_versions"
            " WHERE contract_id = ? AND status = 'published'",
            (contract["id"],),
        )
        if not published or int(published["n"]) == 0:
            raise StateError(
                f"data contract {code} has no published schema version; it cannot activate"
            )
    move_status(
        db,
        actor,
        "warehouse_contracts",
        "warehouse_contract",
        "data contract",
        contract,
        status,
        _CONTRACT_TRANSITIONS,
    )
    return get_contract(db, code)


@mutation
def add_contract_version(
    db: Database, actor: str, code: str, contract_code: str, major: int, minor: int = 0
) -> Row:
    code = v.require_code(code, "version code")
    contract = get_contract(db, contract_code)
    if contract["status"] == "retired":
        raise StateError(f"data contract {contract_code} is retired; it takes no versions")
    major = require_count(major, "major version", 1, 10000)
    minor = require_count(minor, "minor version", 0, 10000)
    clash = db.query_one(
        "SELECT code FROM warehouse_contract_versions"
        " WHERE contract_id = ? AND major = ? AND minor = ?",
        (contract["id"], major, minor),
    )
    if clash:
        raise ConflictError(
            f"data contract {contract_code} already has version {major}.{minor} ({clash['code']})"
        )
    create_coded(
        db,
        actor,
        "warehouse_contract_versions",
        "warehouse_contract_version",
        "contract version",
        {
            "code": code,
            "contract_id": int(contract["id"]),
            "major": major,
            "minor": minor,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_version(db, code)


def get_version(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _VERSION_SELECT, code, "contract version")


def version_columns(db: Database, version_id: int) -> list[Row]:
    return db.query(
        "SELECT * FROM warehouse_contract_columns WHERE version_id = ? ORDER BY position",
        (version_id,),
    )


def version_detail(db: Database, code: str) -> Row:
    """One schema version with columns and classified changes."""
    version = get_version(db, code)
    version["columns"] = version_columns(db, int(version["id"]))
    version["changes"] = db.query(
        "SELECT column_name, change_kind, breaking, detail"
        " FROM warehouse_compatibility_changes WHERE version_id = ?"
        " ORDER BY breaking DESC, column_name, change_kind",
        (version["id"],),
    )
    return version


@mutation
def add_contract_column(
    db: Database,
    actor: str,
    version_code: str,
    column_name: str,
    column_type: str,
    nullable: bool = True,
    is_key: bool = False,
) -> Row:
    version = get_version(db, version_code)
    if version["status"] != "draft":
        raise StateError(
            f"contract version {version_code} is {version['status']}; its schema is frozen"
        )
    name = require_identifier(column_name, "contract column")
    kind = v.require_choice(column_type, COLUMN_TYPES, "column type")
    if is_key and nullable:
        raise ValidationError(f"key column {name} cannot be nullable")
    existing = version_columns(db, int(version["id"]))
    if any(str(row["column_name"]) == name for row in existing):
        raise ConflictError(f"contract version {version_code} already has column {name}")
    insert_child_row(
        db,
        "warehouse_contract_columns",
        {
            "version_id": int(version["id"]),
            "position": len(existing) + 1,
            "column_name": name,
            "column_type": kind,
            "nullable": 1 if nullable else 0,
            "is_key": 1 if is_key else 0,
        },
    )
    audit_row(
        db,
        actor,
        "warehouse_contract_version.column_add",
        "warehouse_contract_version",
        int(version["id"]),
        {"code": version_code, "column": name, "type": kind},
    )
    return version_detail(db, version_code)
