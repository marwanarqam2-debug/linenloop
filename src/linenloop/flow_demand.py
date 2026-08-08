"""Demand profiles: what each node is asked for over a period.

Lines edit only in draft; activating freezes the ask plans,
bottleneck runs and scenarios reason about and requires a positive
gram line. A retired profile stays readable but accepts no work.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.flow_common import (
    insert_child_row,
    require_bps,
    require_count,
)
from linenloop.flow_networks import get_node, optional_network_id, require_network
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    stamp,
)

PROFILE_SOURCES = ("manual", "forecast", "contract")
PROFILE_STATUSES = ("draft", "active", "retired")
_PROFILE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
_PROFILE_SELECT = (
    "SELECT x.*, n.code AS network_code FROM flow_demand_profiles x"
    " JOIN flow_networks n ON n.id = x.network_id"
)
_LINE_SELECT = (
    "SELECT d.*, nd.code AS node_code FROM flow_demand_lines d"
    " JOIN flow_nodes nd ON nd.id = d.node_id"
)


@mutation
def add_profile(
    db: Database,
    actor: str,
    code: str,
    network: str,
    name: str,
    period_start: str,
    period_end: str,
    source: str = "manual",
) -> Row:
    code = v.require_code(code, "profile code")
    parent = require_network(db, network)
    start, end = v.parse_period(period_start, period_end)
    create_coded(
        db,
        actor,
        "flow_demand_profiles",
        "flow_demand_profile",
        "demand profile",
        {
            "code": code,
            "network_id": parent["id"],
            "name": v.require_text(name, "profile name"),
            "period_start": start.isoformat(),
            "period_end": end.isoformat(),
            "source": v.require_choice(source, PROFILE_SOURCES, "profile source"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_profile(db, code)


def get_profile(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _PROFILE_SELECT, code, "demand profile")


def list_profiles(
    db: Database, network: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PROFILE_STATUSES)
    network_id = optional_network_id(db, network)
    return list_select(
        db,
        _PROFILE_SELECT,
        "x.code",
        limit,
        ("x.network_id", network_id),
        ("x.status", cleaned),
    )


def profile_days(profile: Row) -> int:
    """Inclusive days the profile's period spans."""
    start = v.parse_date(str(profile["period_start"]), "period start")
    end = v.parse_date(str(profile["period_end"]), "period end")
    return (end - start).days + 1


def demand_lines(db: Database, profile_id: int) -> list[Row]:
    return db.query(f"{_LINE_SELECT} WHERE d.profile_id = ? ORDER BY nd.code", (profile_id,))


def profile_detail(db: Database, code: str) -> Row:
    profile = get_profile(db, code)
    lines = demand_lines(db, int(profile["id"]))
    profile["lines"] = lines
    profile["total_demand_grams"] = sum(int(line["demand_grams"]) for line in lines)
    profile["total_demand_pieces"] = sum(int(line["demand_pieces"]) for line in lines)
    profile["period_days"] = profile_days(profile)
    return profile


@mutation
def add_demand_line(
    db: Database,
    actor: str,
    profile: str,
    node: str,
    demand_grams: int,
    demand_pieces: int = 0,
    priority_bps: int = 5000,
) -> Row:
    parent = get_profile(db, profile)
    if parent["status"] != "draft":
        raise StateError(
            f"demand profile {profile} is {parent['status']}; lines edit only in draft"
        )
    target = get_node(db, node)
    if int(target["network_id"]) != int(parent["network_id"]):
        raise ConflictError(f"flow node {node} is not in profile {profile}'s network")
    if target["status"] == "retired":
        raise StateError(f"flow node {node} is retired; demand cannot be asked of it")
    grams = require_count(demand_grams, "demand grams", 0, 10**12)
    pieces = require_count(demand_pieces, "demand pieces", 0, 10**9)
    if grams == 0 and pieces == 0:
        raise ConflictError("a demand line asking for nothing is not a line")
    existing = db.query_one(
        "SELECT id FROM flow_demand_lines WHERE profile_id = ? AND node_id = ?",
        (parent["id"], target["id"]),
    )
    if existing is not None:
        raise ConflictError(f"demand profile {profile} already asks node {node}")
    line_id = insert_child_row(
        db,
        "flow_demand_lines",
        {
            "profile_id": parent["id"],
            "node_id": target["id"],
            "demand_grams": grams,
            "demand_pieces": pieces,
            "priority_bps": require_bps(priority_bps, "priority basis points"),
        },
    )
    audit_row(
        db,
        actor,
        "flow_demand_line.create",
        "flow_demand_profile",
        int(parent["id"]),
        {"profile": profile, "node": node, "demand_grams": grams},
    )
    row = db.query_one(f"{_LINE_SELECT} WHERE d.id = ?", (line_id,))
    if row is None:  # just-inserted row vanished: broken invariant
        raise StateError("flow row vanished after insert")
    return row


def list_demand_lines(db: Database, profile: str, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    parent = get_profile(db, profile)
    return demand_lines(db, int(parent["id"]))[:limit]


@mutation
def set_profile_status(db: Database, actor: str, code: str, status: str) -> Row:
    profile = get_profile(db, code)
    if status.strip().lower() == "active":
        totals = db.query_one(
            "SELECT COUNT(*) AS n, COALESCE(SUM(demand_grams), 0) AS grams"
            " FROM flow_demand_lines WHERE profile_id = ?",
            (profile["id"],),
        )
        if not totals or int(totals["n"]) == 0 or int(totals["grams"]) <= 0:
            raise StateError(
                f"demand profile {code} needs a positive gram line before it activates"
            )
    move_status(
        db,
        actor,
        "flow_demand_profiles",
        "flow_demand_profile",
        "demand profile",
        profile,
        status,
        _PROFILE_TRANSITIONS,
    )
    return get_profile(db, code)


def require_active_profile(db: Database, code: str) -> Row:
    profile = get_profile(db, code)
    if profile["status"] != "active":
        raise StateError(
            f"demand profile {code} is {profile['status']}; only an active profile accepts this"
        )
    return profile
