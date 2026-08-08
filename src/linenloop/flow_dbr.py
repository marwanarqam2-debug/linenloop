"""Drum-buffer-rope: release work at the constraint's pace.

Buffer and rope grams derive from the drum's effective rate,
rounded up; the rope may not exceed the buffer. Checking a queue
reports penetration in basis points and its green/yellow/red third.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.flow_common import (
    buffer_grams,
    ratio_bps,
    require_count,
)
from linenloop.flow_networks import get_node, optional_network_id, require_network
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    stamp,
)

DBR_STATUSES = ("active", "retired")
_DBR_TRANSITIONS: dict[str, tuple[str, ...]] = {"active": ("retired",), "retired": ()}
_POLICY_SELECT = (
    "SELECT x.*, n.code AS network_code, d.code AS drum_code"
    " FROM flow_dbr_policies x JOIN flow_networks n ON n.id = x.network_id"
    " JOIN flow_nodes d ON d.id = x.drum_node_id"
)


def effective_grams_per_hour(node: Row) -> int:
    """A node's hourly rate after efficiency, floored once."""
    return int(node["capacity_grams_per_hour"]) * int(node["efficiency_bps"]) // 10000


def get_policy(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _POLICY_SELECT, code, "DBR policy")


def list_policies(
    db: Database, network: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, DBR_STATUSES)
    network_id = optional_network_id(db, network)
    return list_select(
        db,
        _POLICY_SELECT,
        "x.code",
        limit,
        ("x.network_id", network_id),
        ("x.status", cleaned),
    )


@mutation
def add_policy(
    db: Database,
    actor: str,
    code: str,
    network: str,
    drum_node: str,
    buffer_minutes: int,
    rope_minutes: int,
    release_interval_minutes: int,
) -> Row:
    code = v.require_code(code, "DBR policy code")
    parent = require_network(db, network, active=True)
    drum = get_node(db, drum_node)
    if int(drum["network_id"]) != int(parent["id"]):
        raise ConflictError(f"flow node {drum_node} is not in network {network}")
    if drum["status"] != "active":
        raise StateError(f"drum node {drum_node} is {drum['status']}; the drum must run")
    buffer_m = require_count(buffer_minutes, "buffer minutes", 1, 10080)
    rope_m = require_count(rope_minutes, "rope minutes", 1, 10080)
    interval = require_count(release_interval_minutes, "release interval minutes", 1, 1440)
    if rope_m > buffer_m:
        raise ConflictError(
            "rope minutes cannot exceed buffer minutes;"
            " releasing ahead of the buffer floods the floor"
        )
    if interval > int(drum["operating_minutes_per_day"]):
        raise ConflictError("release interval exceeds the drum's operating day")
    existing = db.query_one(
        "SELECT code FROM flow_dbr_policies WHERE network_id = ? AND status = 'active'",
        (parent["id"],),
    )
    if existing is not None:
        raise ConflictError(
            f"network {network} already runs DBR policy {existing['code']}; retire it first"
        )
    rate = effective_grams_per_hour(drum)
    create_coded(
        db,
        actor,
        "flow_dbr_policies",
        "flow_dbr_policy",
        "DBR policy",
        {
            "code": code,
            "network_id": parent["id"],
            "drum_node_id": drum["id"],
            "buffer_minutes": buffer_m,
            "rope_minutes": rope_m,
            "release_interval_minutes": interval,
            "buffer_grams": buffer_grams(rate, buffer_m),
            "rope_grams": buffer_grams(rate, rope_m),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "drum": drum_node},
    )
    return get_policy(db, code)


@mutation
def set_policy_status(db: Database, actor: str, code: str, status: str) -> Row:
    policy = get_policy(db, code)
    move_status(
        db,
        actor,
        "flow_dbr_policies",
        "flow_dbr_policy",
        "DBR policy",
        policy,
        status,
        _DBR_TRANSITIONS,
    )
    return get_policy(db, code)


def check_buffer(db: Database, code: str, queue_grams: int) -> Row:
    """Buffer penetration for a queue in front of the drum.

    Penetration is queue over buffer in basis points; the zone is
    the classic third -- green below a third, yellow to two
    thirds, red beyond -- and releases per day states how often
    the rope lets work go at the drum's operating day.
    """
    policy = get_policy(db, code)
    if policy["status"] != "active":
        raise StateError(f"DBR policy {code} is {policy['status']}; it governs nothing")
    queue = require_count(queue_grams, "queue grams", 0, 10**12)
    drum = get_node(db, str(policy["drum_code"]))
    penetration = ratio_bps(queue, int(policy["buffer_grams"]))
    zone = "green" if penetration < 3334 else "yellow" if penetration < 6667 else "red"
    return {
        "code": code,
        "drum_code": policy["drum_code"],
        "queue_grams": queue,
        "buffer_grams": int(policy["buffer_grams"]),
        "rope_grams": int(policy["rope_grams"]),
        "penetration_bps": penetration,
        "zone": zone,
        "drum_grams_per_hour": effective_grams_per_hour(drum),
        "releases_per_day": int(drum["operating_minutes_per_day"])
        // int(policy["release_interval_minutes"]),
        "starved": queue == 0,
        "overfull": queue > int(policy["buffer_grams"]),
    }
