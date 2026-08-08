"""Flow networks, nodes and transport links.

Nodes are where work can be done (plant, wash line, finishing,
dispatch, buffer) with exact gram/piece hourly capacities, operating
minutes and efficiency bps; a named plant must exist. Links are
directed and carry the per-tonne price and hourly ceiling balancing
must respect. Retiring a node refuses while an adopted plan, open
TOC cycle or active DBR policy depends on it.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.flow_common import (
    insert_child_row,
    require_cents,
    require_count,
)
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    stamp,
)

NETWORK_STATUSES = ("active", "paused", "retired")
NODE_KINDS = ("plant", "wash_line", "finishing", "dispatch", "buffer")
NODE_STATUSES = ("active", "maintenance", "retired")
_NETWORK_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "retired"),
    "paused": ("active", "retired"),
    "retired": (),
}
_NODE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}
_NETWORK_SELECT = "SELECT x.* FROM flow_networks x"
_NODE_SELECT = (
    "SELECT x.*, n.code AS network_code FROM flow_nodes x"
    " JOIN flow_networks n ON n.id = x.network_id"
)
_LINK_SELECT = (
    "SELECT l.*, f.code AS from_code, t.code AS to_code, n.code AS network_code"
    " FROM flow_links l JOIN flow_nodes f ON f.id = l.from_node_id"
    " JOIN flow_nodes t ON t.id = l.to_node_id"
    " JOIN flow_networks n ON n.id = l.network_id"
)


@mutation
def add_network(
    db: Database, actor: str, code: str, name: str, owner: str, description: str = ""
) -> Row:
    code = v.require_code(code, "network code")
    create_coded(
        db,
        actor,
        "flow_networks",
        "flow_network",
        "flow network",
        {
            "code": code,
            "name": v.require_text(name, "network name"),
            "owner": v.require_code(owner, "owner code"),
            "description": v.optional_text(description, "description"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_network(db, code)


def get_network(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _NETWORK_SELECT, code, "flow network")


def optional_network_id(db: Database, network: str | None) -> int | None:
    """A network filter's id, or None for every network."""
    return int(get_network(db, network)["id"]) if network else None


def list_networks(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, NETWORK_STATUSES)
    return list_select(db, _NETWORK_SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def set_network_status(db: Database, actor: str, code: str, status: str) -> Row:
    network = get_network(db, code)
    if status.strip().lower() == "retired":
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM flow_nodes WHERE network_id = ?"
            " AND status IN ('active', 'maintenance')",
            (network["id"],),
        )
        if live and int(live["n"]) > 0:
            raise StateError(
                f"flow network {code} still has {live['n']} live node(s); retire them first"
            )
    move_status(
        db,
        actor,
        "flow_networks",
        "flow_network",
        "flow network",
        network,
        status,
        _NETWORK_TRANSITIONS,
    )
    return get_network(db, code)


def require_network(db: Database, code: str, *, active: bool = False) -> Row:
    """The network named ``code``; retired (or non-active) refuses."""
    network = get_network(db, code)
    if network["status"] == "retired":
        raise StateError(f"flow network {code} is retired")
    if active and network["status"] != "active":
        raise StateError(
            f"flow network {code} is {network['status']}; only an active network accepts this"
        )
    return network


@mutation
def add_node(
    db: Database,
    actor: str,
    code: str,
    network: str,
    name: str,
    node_kind: str,
    capacity_grams_per_hour: int,
    capacity_pieces_per_hour: int,
    plant_code: str = "",
    operating_minutes_per_day: int = 960,
    efficiency_bps: int = 10000,
) -> Row:
    code = v.require_code(code, "node code")
    parent = require_network(db, network)
    plant = plant_code.strip()
    if plant:
        row = db.query_one(
            "SELECT status FROM plants WHERE code = ?", (v.require_code(plant, "plant code"),)
        )
        if row is None:
            raise ConflictError(f"no such plant: {plant}")
        if row["status"] == "closed":
            raise StateError(f"plant {plant} is closed; a node cannot sit in it")
    create_coded(
        db,
        actor,
        "flow_nodes",
        "flow_node",
        "flow node",
        {
            "code": code,
            "network_id": parent["id"],
            "plant_code": plant,
            "name": v.require_text(name, "node name"),
            "node_kind": v.require_choice(node_kind, NODE_KINDS, "node kind"),
            "capacity_grams_per_hour": require_count(
                capacity_grams_per_hour, "capacity grams per hour", 1, 10**9
            ),
            "capacity_pieces_per_hour": require_count(
                capacity_pieces_per_hour, "capacity pieces per hour", 1, 10**7
            ),
            "operating_minutes_per_day": require_count(
                operating_minutes_per_day, "operating minutes per day", 1, 1440
            ),
            "efficiency_bps": require_count(efficiency_bps, "efficiency basis points", 1, 10000),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_node(db, code)


def get_node(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _NODE_SELECT, code, "flow node")


def list_nodes(
    db: Database, network: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, NODE_STATUSES)
    network_id = optional_network_id(db, network)
    return list_select(
        db,
        _NODE_SELECT,
        "x.code",
        limit,
        ("x.network_id", network_id),
        ("x.status", cleaned),
    )


def nodes_in_network(db: Database, network_id: int) -> list[Row]:
    """Every node of a network in code order (the allocation order)."""
    return db.query("SELECT * FROM flow_nodes WHERE network_id = ? ORDER BY code", (network_id,))


@mutation
def set_node_status(db: Database, actor: str, code: str, status: str) -> Row:
    node = get_node(db, code)
    if status.strip().lower() == "retired":
        blockers = db.query_one(
            "SELECT (SELECT COUNT(*) FROM flow_allocations a"
            "  JOIN flow_plans p ON p.id = a.plan_id"
            "  WHERE p.status = 'adopted'"
            "    AND (a.source_node_id = ? OR a.serving_node_id = ?))"
            " + (SELECT COUNT(*) FROM flow_toc_cycles"
            "  WHERE constraint_node_id = ? AND status = 'open')"
            " + (SELECT COUNT(*) FROM flow_dbr_policies"
            "  WHERE drum_node_id = ? AND status = 'active') AS n",
            (node["id"], node["id"], node["id"], node["id"]),
        )
        if blockers and int(blockers["n"]) > 0:
            raise StateError(
                f"flow node {code} is still depended on by an adopted plan,"
                " open TOC cycle or active DBR policy"
            )
    move_status(db, actor, "flow_nodes", "flow_node", "flow node", node, status, _NODE_TRANSITIONS)
    return get_node(db, code)


@mutation
def add_link(
    db: Database,
    actor: str,
    network: str,
    from_node: str,
    to_node: str,
    max_grams_per_hour: int,
    transport_cents_per_tonne: int = 0,
    transit_minutes: int = 0,
) -> Row:
    parent = require_network(db, network)
    source = get_node(db, from_node)
    target = get_node(db, to_node)
    for node, label in ((source, from_node), (target, to_node)):
        if int(node["network_id"]) != int(parent["id"]):
            raise ConflictError(f"flow node {label} is not in network {network}")
        if node["status"] == "retired":
            raise StateError(f"flow node {label} is retired; links cannot touch it")
    if source["id"] == target["id"]:
        raise ConflictError("a flow link from a node to itself moves nothing")
    existing = db.query_one(
        "SELECT id FROM flow_links WHERE from_node_id = ? AND to_node_id = ?",
        (source["id"], target["id"]),
    )
    if existing is not None:
        raise ConflictError(f"flow link {from_node} -> {to_node} already exists")
    link_id = insert_child_row(
        db,
        "flow_links",
        {
            "network_id": parent["id"],
            "from_node_id": source["id"],
            "to_node_id": target["id"],
            "transport_cents_per_tonne": require_cents(
                transport_cents_per_tonne, "transport cents per tonne"
            ),
            "transit_minutes": require_count(transit_minutes, "transit minutes", 0, 10080),
            "max_grams_per_hour": require_count(max_grams_per_hour, "max grams per hour", 1, 10**9),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    audit_row(
        db,
        actor,
        "flow_link.create",
        "flow_link",
        link_id,
        {"network": network, "from": from_node, "to": to_node},
    )
    row = db.query_one(f"{_LINK_SELECT} WHERE l.id = ?", (link_id,))
    if row is None:  # just-inserted row vanished: broken invariant
        raise StateError("flow row vanished after insert")
    return row


def list_links(db: Database, network: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    network_id = optional_network_id(db, network)
    return list_select(db, _LINK_SELECT, "f.code, t.code", limit, ("l.network_id", network_id))


def links_in_network(db: Database, network_id: int) -> list[Row]:
    return db.query(
        "SELECT * FROM flow_links WHERE network_id = ? ORDER BY from_node_id, to_node_id",
        (network_id,),
    )
