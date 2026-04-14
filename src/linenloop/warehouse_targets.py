"""Warehouse export targets: where exported data lands.

A target is a named destination -- a warehouse schema, a lake
prefix, a BI extract folder, a plain file drop -- with the format
every job writing to it renders (CSV or JSON lines) and a
retention window. Jobs bind to a target, so pausing a target
stops every job that feeds it at once, which is the lever an
operator wants when the downstream warehouse is down; retiring
refuses while live jobs still point at it, because their run
history must stay explainable.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
)
from linenloop.warehouse_common import (
    party_code,
    require_count,
    stamp,
)

TARGET_KINDS = ("warehouse", "lake", "bi", "file")
TARGET_FORMATS = ("csv", "jsonl")
TARGET_STATUSES = ("active", "paused", "retired")
_TARGET_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "retired"),
    "paused": ("active", "retired"),
    "retired": (),
}
_TARGET_SELECT = "SELECT x.* FROM warehouse_targets x"


@mutation
def add_target(
    db: Database,
    actor: str,
    code: str,
    name: str,
    target_kind: str,
    destination: str,
    owner: str,
    format: str = "csv",
    retention_days: int = 365,
) -> Row:
    code = v.require_code(code, "target code")
    create_coded(
        db,
        actor,
        "warehouse_targets",
        "warehouse_target",
        "export target",
        {
            "code": code,
            "name": v.require_text(name, "target name"),
            "target_kind": v.require_choice(target_kind, TARGET_KINDS, "target kind"),
            "format": v.require_choice(format, TARGET_FORMATS, "export format"),
            "destination": v.require_text(destination, "destination", 500),
            "owner": party_code(owner, "owner code"),
            "retention_days": require_count(retention_days, "retention days", 1, 36500),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_target(db, code)


def get_target(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _TARGET_SELECT, code, "export target")


def list_targets(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, TARGET_STATUSES)
    return list_select(db, _TARGET_SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def set_target_status(db: Database, actor: str, code: str, status: str) -> Row:
    target = get_target(db, code)
    if status.strip().lower() == "retired":
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM warehouse_jobs"
            " WHERE target_id = ? AND status IN ('draft', 'active', 'paused')",
            (target["id"],),
        )
        if live and int(live["n"]) > 0:
            raise StateError(
                f"export target {code} still has {live['n']} live job(s); retire them first"
            )
    move_status(
        db,
        actor,
        "warehouse_targets",
        "warehouse_target",
        "export target",
        target,
        status,
        _TARGET_TRANSITIONS,
    )
    return get_target(db, code)


def require_active_target(db: Database, target_id: int, code: str) -> Row:
    """The target a run may write to, or a loud refusal."""
    row = db.query_one("SELECT * FROM warehouse_targets WHERE id = ?", (target_id,))
    if row is None:
        raise StateError(f"export target for job {code} vanished")
    if row["status"] != "active":
        raise StateError(
            f"export target {row['code']} is {row['status']}; only an active target accepts runs"
        )
    return row
