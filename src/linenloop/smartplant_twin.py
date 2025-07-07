"""Digital twin structure: plant flow stages and their links.

The twin is a linear flow per plant -- intake, sort, wash, extract,
dry, iron, fold, pack, dispatch -- each node stating a rate in
pieces per hour per machine, how many machines run it, and its
buffer. Sequence orders the flow and is unique per plant, so the
chain has one unambiguous order. Links record transfer time and the
share of flow taking that edge; a link must run forward in sequence
(which makes cycles unrepresentable) and the shares out of one node
may not exceed the whole flow.

This module is structure only. The arithmetic over it -- snapshots,
bottleneck analysis, what-if throughput -- lives in
:mod:`linenloop.smartplant_twin_flow`.
"""

from __future__ import annotations

from typing import cast

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.plants import get_plant
from linenloop.records import check_transition, record_status_change
from linenloop.smartplant_common import (
    STAGES,
    audit,
    create_row,
    get_row,
    insert_child_row,
    list_rows,
    require_count,
    stamp,
)

_NODE_SELECT = (
    "SELECT x.*, p.code AS plant_code FROM smartplant_twin_nodes x"
    " JOIN plants p ON p.id = x.plant_id"
)
_LINK_SELECT = (
    "SELECT x.*, f.code AS from_node_code, t.code AS to_node_code,"
    " p.code AS plant_code FROM smartplant_twin_links x"
    " JOIN smartplant_twin_nodes f ON f.id = x.from_node_id"
    " JOIN smartplant_twin_nodes t ON t.id = x.to_node_id"
    " JOIN plants p ON p.id = x.plant_id"
)
_NODE_STATUSES = ("active", "offline", "retired")
_TRANSITIONS = {
    "active": ("offline", "retired"),
    "offline": ("active", "retired"),
    "retired": (),
}


@mutation
def add_node(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    name: str,
    stage: str,
    sequence: int,
    rate_pieces_per_hour: int,
    machines_count: int = 1,
    buffer_pieces: int = 0,
) -> Row:
    """Add one flow stage to a plant's twin."""
    code = v.require_code(code, "twin node code")
    plant = get_plant(db, plant_code)
    if plant["status"] != "active":
        raise StateError(f"plant {plant_code} is {plant['status']}; twins need an active plant")
    sequence = v.require_strict_int(sequence, "sequence", 1, 10_000)
    clash = db.query_one(
        "SELECT code FROM smartplant_twin_nodes WHERE plant_id = ? AND sequence = ?",
        (plant["id"], sequence),
    )
    if clash:
        raise ConflictError(
            f"plant {plant_code} already has node {clash['code']} at sequence {sequence}"
        )
    create_row(
        db,
        actor,
        "smartplant_twin_nodes",
        "smartplant_twin_node",
        "twin node",
        {
            "code": code,
            "plant_id": plant["id"],
            "name": v.require_text(name, "name"),
            "stage": v.require_choice(stage, STAGES, "stage"),
            "sequence": sequence,
            "rate_pieces_per_hour": require_count(rate_pieces_per_hour, "rate pieces per hour", 1),
            "machines_count": v.require_strict_int(machines_count, "machines count", 1, 10_000),
            "buffer_pieces": require_count(buffer_pieces, "buffer pieces", 0),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "plant": plant_code, "stage": stage.strip().lower()},
    )
    return get_node(db, code)


def get_node(db: Database, code: str) -> Row:
    return get_row(db, _NODE_SELECT, code, "twin node")


def list_nodes(
    db: Database, plant_code: str, status: str | None = None, limit: int = 500
) -> list[Row]:
    get_plant(db, plant_code)
    cleaned = v.check_listing(limit, status, _NODE_STATUSES)
    return list_rows(
        db,
        _NODE_SELECT,
        "x.sequence, x.code",
        limit,
        ("p.code", plant_code),
        ("x.status", cleaned),
    )


def plant_nodes(db: Database, plant_code: str) -> list[Row]:
    """All non-retired nodes of a plant in flow order (twin-flow input)."""
    get_plant(db, plant_code)
    return db.query(
        f"{_NODE_SELECT} WHERE p.code = ? AND x.status <> 'retired' ORDER BY x.sequence, x.code",
        (plant_code,),
    )


@mutation
def set_node_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, _NODE_STATUSES, "status")
    row = get_node(db, code)
    check_transition(str(row["status"]), status, _TRANSITIONS, "twin node", code)
    record_status_change(
        db, actor, "smartplant_twin_nodes", "smartplant_twin_node", code, row, status
    )
    return get_node(db, code)


@mutation
def add_link(
    db: Database,
    actor: str,
    from_node_code: str,
    to_node_code: str,
    transfer_minutes: int = 0,
    share_bps: int = 10_000,
) -> Row:
    """Link two stages forward in sequence with a flow share."""
    source = get_node(db, from_node_code)
    target = get_node(db, to_node_code)
    if int(source["plant_id"]) != int(target["plant_id"]):
        raise ValidationError(
            f"nodes {from_node_code} and {to_node_code} belong to different plants"
        )
    if int(target["sequence"]) <= int(source["sequence"]):
        raise ValidationError(
            f"link {from_node_code} -> {to_node_code} does not run forward in sequence"
            f" ({source['sequence']} -> {target['sequence']})"
        )
    duplicate = db.query_one(
        "SELECT id FROM smartplant_twin_links WHERE from_node_id = ? AND to_node_id = ?",
        (source["id"], target["id"]),
    )
    if duplicate:
        raise ConflictError(f"link {from_node_code} -> {to_node_code} already exists")
    share = v.require_strict_int(share_bps, "share bps", 1, 10_000)
    existing = db.query_one(
        "SELECT COALESCE(SUM(share_bps), 0) AS total FROM smartplant_twin_links"
        " WHERE from_node_id = ?",
        (source["id"],),
    )
    if existing and int(existing["total"]) + share > 10_000:
        raise ConflictError(
            f"shares out of {from_node_code} would total"
            f" {int(existing['total']) + share} bps, over the whole flow"
        )
    link_id = insert_child_row(
        db,
        "smartplant_twin_links",
        {
            "plant_id": source["plant_id"],
            "from_node_id": source["id"],
            "to_node_id": target["id"],
            "transfer_minutes": v.require_strict_int(
                transfer_minutes, "transfer minutes", 0, 100_000
            ),
            "share_bps": share,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    audit(
        db,
        actor,
        "smartplant_twin_link.create",
        "smartplant_twin_node",
        int(source["id"]),
        {"from": from_node_code, "to": to_node_code, "share_bps": share},
    )
    row = db.query_one(f"{_LINK_SELECT} WHERE x.id = ?", (link_id,))
    return cast(Row, row)  # just inserted in this transaction


def list_links(db: Database, plant_code: str, limit: int = 500) -> list[Row]:
    get_plant(db, plant_code)
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        f"{_LINK_SELECT} WHERE p.code = ? ORDER BY f.sequence, t.sequence LIMIT ?",
        (plant_code, limit),
    )
