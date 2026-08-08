"""Theory of constraints: the five focusing steps, ledgered.

A cycle names one constraint and walks identify, exploit,
subordinate, elevate, repeat in order, each step owned, dated and
closed with an outcome -- skipping subordinate to buy capacity is
the failure TOC exists to prevent. Completing ``repeat`` closes
the cycle and relieves its constraint-history entry.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.flow_common import (
    insert_child_row,
    require_bps,
)
from linenloop.flow_networks import get_node, optional_network_id, require_network
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    stamp,
)

TOC_STEPS = ("identify", "exploit", "subordinate", "elevate", "repeat")
CYCLE_STATUSES = ("open", "completed", "abandoned")
_CYCLE_SELECT = (
    "SELECT x.*, n.code AS network_code, c.code AS constraint_code"
    " FROM flow_toc_cycles x JOIN flow_networks n ON n.id = x.network_id"
    " JOIN flow_nodes c ON c.id = x.constraint_node_id"
)
_HISTORY_SELECT = (
    "SELECT h.*, nd.code AS node_code, n.code AS network_code"
    " FROM flow_constraint_history h JOIN flow_nodes nd ON nd.id = h.node_id"
    " JOIN flow_networks n ON n.id = h.network_id"
)


def get_cycle(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _CYCLE_SELECT, code, "TOC cycle")


def cycle_detail(db: Database, code: str) -> Row:
    cycle = get_cycle(db, code)
    cycle["steps"] = db.query(
        "SELECT * FROM flow_toc_steps WHERE cycle_id = ? ORDER BY position",
        (cycle["id"],),
    )
    cycle["constraint_history"] = db.query(
        f"{_HISTORY_SELECT} WHERE h.network_id = ? ORDER BY h.identified_on, h.id",
        (cycle["network_id"],),
    )
    return cycle


def list_cycles(
    db: Database, network: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CYCLE_STATUSES)
    network_id = optional_network_id(db, network)
    return list_select(
        db,
        _CYCLE_SELECT,
        "x.code",
        limit,
        ("x.network_id", network_id),
        ("x.status", cleaned),
    )


@mutation
def add_cycle(
    db: Database,
    actor: str,
    code: str,
    network: str,
    name: str,
    constraint_node: str,
    owner: str,
    started_on: str,
    step_days: int = 14,
) -> Row:
    code = v.require_code(code, "TOC cycle code")
    parent = require_network(db, network, active=True)
    constraint = get_node(db, constraint_node)
    if int(constraint["network_id"]) != int(parent["id"]):
        raise ConflictError(f"flow node {constraint_node} is not in network {network}")
    if constraint["status"] == "retired":
        raise StateError(f"flow node {constraint_node} is retired; it constrains nothing")
    open_cycle = db.query_one(
        "SELECT code FROM flow_toc_cycles WHERE network_id = ? AND status = 'open'",
        (parent["id"],),
    )
    if open_cycle is not None:
        raise ConflictError(
            f"network {network} already has open TOC cycle {open_cycle['code']};"
            " one constraint at a time"
        )
    start = v.parse_date(started_on, "cycle start date")
    v.require_int(step_days, "step days", 1, 365)
    cycle_id = create_coded(
        db,
        actor,
        "flow_toc_cycles",
        "flow_toc_cycle",
        "TOC cycle",
        {
            "code": code,
            "network_id": parent["id"],
            "name": v.require_text(name, "cycle name"),
            "constraint_node_id": constraint["id"],
            "current_step": TOC_STEPS[0],
            "started_on": start.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "constraint": constraint_node},
    )
    step_owner = v.require_code(owner, "step owner code")
    for position, step in enumerate(TOC_STEPS, start=1):
        insert_child_row(
            db,
            "flow_toc_steps",
            {
                "cycle_id": cycle_id,
                "step": step,
                "position": position,
                "owner": step_owner,
                "due_on": (start + timedelta(days=step_days * position)).isoformat(),
            },
        )
    insert_child_row(
        db,
        "flow_constraint_history",
        {
            "network_id": parent["id"],
            "node_id": constraint["id"],
            "cycle_id": cycle_id,
            "identified_on": start.isoformat(),
            "relieved_on": "",
            "utilisation_bps": 0,
            "note": f"constraint of TOC cycle {code}",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return cycle_detail(db, code)


@mutation
def complete_step(db: Database, actor: str, code: str, step: str, on: str, outcome: str) -> Row:
    cycle = get_cycle(db, code)
    if cycle["status"] != "open":
        raise StateError(f"TOC cycle {code} is {cycle['status']}; its steps are closed")
    chosen = v.require_choice(step, TOC_STEPS, "TOC step")
    if chosen != cycle["current_step"]:
        raise StateError(
            f"TOC cycle {code} is at step {cycle['current_step']};"
            f" {chosen} cannot complete out of order"
        )
    day = v.parse_date(on, "step completion date")
    if day.isoformat() < str(cycle["started_on"]):
        raise StateError(f"step {chosen} cannot complete before the cycle started")
    text = v.require_text(outcome, "step outcome", 500)
    db.execute(
        "UPDATE flow_toc_steps SET status = 'done', completed_on = ?, outcome = ?"
        " WHERE cycle_id = ? AND step = ?",
        (day.isoformat(), text, cycle["id"], chosen),
    )
    position = TOC_STEPS.index(chosen)
    if chosen == TOC_STEPS[-1]:
        db.execute(
            "UPDATE flow_toc_cycles SET current_step = 'done', status = 'completed',"
            " completed_on = ? WHERE id = ?",
            (day.isoformat(), cycle["id"]),
        )
        db.execute(
            "UPDATE flow_constraint_history SET relieved_on = ?"
            " WHERE cycle_id = ? AND relieved_on = ''",
            (day.isoformat(), cycle["id"]),
        )
    else:
        db.execute(
            "UPDATE flow_toc_cycles SET current_step = ? WHERE id = ?",
            (TOC_STEPS[position + 1], cycle["id"]),
        )
    audit_row(
        db,
        actor,
        "flow_toc_step.complete",
        "flow_toc_cycle",
        int(cycle["id"]),
        {"cycle": code, "step": chosen, "on": day.isoformat()},
    )
    return cycle_detail(db, code)


@mutation
def abandon_cycle(db: Database, actor: str, code: str, on: str, reason: str) -> Row:
    cycle = get_cycle(db, code)
    if cycle["status"] != "open":
        raise StateError(f"TOC cycle {code} is {cycle['status']}; it cannot be abandoned")
    day = v.parse_date(on, "abandon date")
    v.require_text(reason, "abandon reason", 500)
    db.execute(
        "UPDATE flow_toc_cycles SET status = 'abandoned', completed_on = ? WHERE id = ?",
        (day.isoformat(), cycle["id"]),
    )
    audit_row(
        db,
        actor,
        "flow_toc_cycle.abandon",
        "flow_toc_cycle",
        int(cycle["id"]),
        {"cycle": code, "reason": reason.strip()},
    )
    return get_cycle(db, code)


@mutation
def record_constraint(
    db: Database,
    actor: str,
    network: str,
    node: str,
    identified_on: str,
    utilisation_bps: int,
    note: str = "",
    relieved_on: str = "",
) -> Row:
    parent = require_network(db, network)
    target = get_node(db, node)
    if int(target["network_id"]) != int(parent["id"]):
        raise ConflictError(f"flow node {node} is not in network {network}")
    identified = v.parse_date(identified_on, "identified date")
    relieved = ""
    if relieved_on.strip():
        relieved_day = v.parse_date(relieved_on, "relieved date")
        if relieved_day < identified:
            raise StateError("a constraint cannot be relieved before it was identified")
        relieved = relieved_day.isoformat()
    history_id = insert_child_row(
        db,
        "flow_constraint_history",
        {
            "network_id": parent["id"],
            "node_id": target["id"],
            "cycle_id": None,
            "identified_on": identified.isoformat(),
            "relieved_on": relieved,
            "utilisation_bps": require_bps(utilisation_bps, "utilisation basis points", 1_000_000),
            "note": v.optional_text(note, "note"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    audit_row(
        db,
        actor,
        "flow_constraint.record",
        "flow_network",
        int(parent["id"]),
        {"network": network, "node": node, "identified_on": identified.isoformat()},
    )
    row = db.query_one(f"{_HISTORY_SELECT} WHERE h.id = ?", (history_id,))
    if row is None:  # just-inserted row vanished: broken invariant
        raise StateError("flow row vanished after insert")
    return row


def list_constraint_history(
    db: Database, network: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    network_id = optional_network_id(db, network)
    return list_select(
        db, _HISTORY_SELECT, "h.identified_on, h.id", limit, ("h.network_id", network_id)
    )
