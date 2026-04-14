"""Contract schema compatibility: breaking versus non-breaking.

Publishing a schema version diffs it against the currently
published one and classifies every change. Non-breaking: adding
a nullable column, relaxing nullability, widening a type along
the closed lattice (boolean to integer, cents or bps to integer,
integer or date to text). Breaking: removing a column, adding a
non-nullable column, tightening nullability, any other type
change, or changing the key set. The classification then
dictates the version bump -- breaking demands a new major with
minor zero, non-breaking the same major with a greater minor --
and publishing enforces it, so a version number is a promise a
consumer can rely on rather than a label. Publishing is a
second-person act; the classified changes and a SHA-256 schema
fingerprint are stored with the version, and a breaking publish
against an active contract opens a compatibility breach for the
consumer to acknowledge.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import (
    audit_row,
    require_second_person,
)
from linenloop.warehouse_common import (
    checksum_text,
    insert_child_row,
)
from linenloop.warehouse_contracts import get_version, version_columns, version_detail

# Type changes a consumer reading the old type survives.
WIDENING = frozenset(
    {
        ("boolean", "integer"),
        ("boolean", "text"),
        ("cents", "integer"),
        ("bps", "integer"),
        ("integer", "text"),
        ("date", "text"),
        ("cents", "text"),
        ("bps", "text"),
    }
)


def classify_changes(old: list[Row], new: list[Row]) -> list[dict[str, object]]:
    """Diff two column sets into classified changes, name order."""
    old_by_name = {str(row["column_name"]): row for row in old}
    new_by_name = {str(row["column_name"]): row for row in new}
    changes: list[dict[str, object]] = []

    def add(name: str, kind: str, breaking: bool, detail: str) -> None:
        changes.append(
            {
                "column_name": name,
                "change_kind": kind,
                "breaking": 1 if breaking else 0,
                "detail": detail,
            }
        )

    for name in sorted(new_by_name.keys() - old_by_name.keys()):
        column = new_by_name[name]
        nullable = bool(int(column["nullable"]))
        add(
            name,
            "column_added",
            not nullable,
            f"added {column['column_type']} column"
            + (" (nullable)" if nullable else " (not nullable)"),
        )
    for name in sorted(old_by_name.keys() - new_by_name.keys()):
        add(name, "column_removed", True, f"removed {old_by_name[name]['column_type']} column")
    for name in sorted(old_by_name.keys() & new_by_name.keys()):
        before, after = old_by_name[name], new_by_name[name]
        if before["column_type"] != after["column_type"]:
            widening = (str(before["column_type"]), str(after["column_type"])) in WIDENING
            add(
                name,
                "type_changed",
                not widening,
                f"{before['column_type']} -> {after['column_type']}"
                + (" (widening)" if widening else " (narrowing)"),
            )
        if int(before["nullable"]) != int(after["nullable"]):
            tightened = int(after["nullable"]) == 0
            add(
                name,
                "nullability_changed",
                tightened,
                "nullable -> not nullable" if tightened else "not nullable -> nullable",
            )
        if int(before["is_key"]) != int(after["is_key"]):
            add(
                name,
                "key_changed",
                True,
                "joined the key" if int(after["is_key"]) else "left the key",
            )
    return changes


def schema_fingerprint(columns: list[Row]) -> str:
    """SHA-256 over the canonical column specification lines."""
    lines = [
        f"{row['column_name']}:{row['column_type']}"
        f":{'null' if int(row['nullable']) else 'notnull'}"
        f":{'key' if int(row['is_key']) else '-'}"
        for row in columns
    ]
    return checksum_text("\n".join(lines) + "\n")


def _published_version(db: Database, contract_id: int) -> Row | None:
    return db.query_one(
        "SELECT * FROM warehouse_contract_versions"
        " WHERE contract_id = ? AND status = 'published'"
        " ORDER BY major DESC, minor DESC LIMIT 1",
        (contract_id,),
    )


def check_compatibility(db: Database, version_code: str) -> Row:
    """Dry-run classification for a draft; stored verdict once published."""
    version = get_version(db, version_code)
    if version["status"] != "draft":
        detail = version_detail(db, version_code)
        return {
            "version_code": version_code,
            "contract_code": version["contract_code"],
            "compatibility": version["compatibility"],
            "breaking_count": version["breaking_count"],
            "nonbreaking_count": version["nonbreaking_count"],
            "changes": detail["changes"],
        }
    published = _published_version(db, int(version["contract_id"]))
    new_columns = version_columns(db, int(version["id"]))
    if published is None:
        return {
            "version_code": version_code,
            "contract_code": version["contract_code"],
            "compatibility": "initial",
            "breaking_count": 0,
            "nonbreaking_count": 0,
            "changes": [],
        }
    changes = classify_changes(version_columns(db, int(published["id"])), new_columns)
    breaking = sum(1 for change in changes if change["breaking"])
    return {
        "version_code": version_code,
        "contract_code": version["contract_code"],
        "compatibility": "breaking" if breaking else "compatible",
        "breaking_count": breaking,
        "nonbreaking_count": len(changes) - breaking,
        "changes": changes,
    }


@mutation
def publish_version(db: Database, actor: str, code: str, on: str) -> Row:
    """Publish a draft schema version under the compatibility rules."""
    version = get_version(db, code)
    if version["status"] != "draft":
        raise StateError(f"contract version {code} is {version['status']}; it cannot publish")
    require_second_person(actor, str(version["created_by"]), f"publishing version {code}")
    day = v.parse_date(on, "published on").isoformat()
    columns = version_columns(db, int(version["id"]))
    if not columns:
        raise ValidationError(f"contract version {code} has no columns; it cannot publish")
    if not any(int(row["is_key"]) for row in columns):
        raise ValidationError(f"contract version {code} names no key column")
    published = _published_version(db, int(version["contract_id"]))
    major, minor = int(version["major"]), int(version["minor"])
    changes: list[dict[str, object]] = []
    compatibility = "initial"
    if published is not None:
        changes = classify_changes(version_columns(db, int(published["id"])), columns)
        breaking = sum(1 for change in changes if change["breaking"])
        compatibility = "breaking" if breaking else "compatible"
        prev_major, prev_minor = int(published["major"]), int(published["minor"])
        if breaking and not (major > prev_major and minor == 0):
            raise ValidationError(
                f"version {code} is breaking against {prev_major}.{prev_minor};"
                f" it must publish as a new major with minor 0, not {major}.{minor}"
            )
        if not breaking and not (major == prev_major and minor > prev_minor):
            raise ValidationError(
                f"version {code} is compatible with {prev_major}.{prev_minor};"
                f" it must publish as {prev_major}.<greater minor>, not {major}.{minor}"
            )
    breaking_count = sum(1 for change in changes if change["breaking"])
    for change in changes:
        insert_child_row(
            db, "warehouse_compatibility_changes", {"version_id": int(version["id"]), **change}
        )
    if published is not None:
        db.execute(
            "UPDATE warehouse_contract_versions SET status = 'superseded' WHERE id = ?",
            (published["id"],),
        )
    db.execute(
        "UPDATE warehouse_contract_versions SET status = 'published',"
        " compatibility = ?, breaking_count = ?, nonbreaking_count = ?,"
        " fingerprint = ?, published_by = ?, published_on = ? WHERE id = ?",
        (
            compatibility,
            breaking_count,
            len(changes) - breaking_count,
            schema_fingerprint(columns),
            actor,
            day,
            version["id"],
        ),
    )
    audit_row(
        db,
        actor,
        "warehouse_contract_version.publish",
        "warehouse_contract_version",
        int(version["id"]),
        {"code": code, "compatibility": compatibility, "breaking": breaking_count},
    )
    if compatibility == "breaking" and version["contract_status"] == "active":
        from linenloop.warehouse_sla import open_breach

        open_breach(
            db,
            actor,
            int(version["contract_id"]),
            None,
            "compatibility",
            breaking_count,
            0,
            f"breaking schema version {major}.{minor} published ({code})",
            day,
        )
    return version_detail(db, code)
