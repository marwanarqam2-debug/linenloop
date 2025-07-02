"""Digital twin arithmetic: snapshots, bottleneck analysis, what-if.

The model is deliberately small enough to audit: each active node's
capacity is ``rate_pieces_per_hour * machines_count``, the plant's
effective capacity is the minimum along the chain (the bottleneck),
throughput is demand capped at that minimum, and utilisation is
demand over capacity in basis points. Queue wait at a node is its
queued pieces over its capacity, ceilinged to whole minutes; lead
time is total wait plus link transfer minutes. Every figure is an
integer count of pieces, minutes or basis points.

A snapshot freezes one such evaluation with the operator's observed
queues. Bottleneck analysis ranks nodes by utilisation at a stated
demand. What-if applies machine-count and rate changes in memory
only -- it writes nothing -- and reports before/after so a capital
question ("one more ironer?") gets an exact answer from the model
the plant actually recorded.
"""

from __future__ import annotations

from typing import cast

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ValidationError
from linenloop.plants import get_plant
from linenloop.smartplant_common import (
    ceil_div,
    create_row,
    get_row,
    insert_child_row,
    moment_text,
    parse_moment,
    ratio_bps,
    require_count,
    round_div,
    stamp,
)
from linenloop.smartplant_twin import list_links, plant_nodes

_SNAPSHOT_SELECT = (
    "SELECT x.*, p.code AS plant_code FROM smartplant_twin_snapshots x"
    " JOIN plants p ON p.id = x.plant_id"
)


def _int(value: object) -> int:
    return cast(int, value)


def _evaluate(
    nodes: list[Row],
    demand_pph: int,
    capacities: dict[str, int],
    queues: dict[str, int] | None = None,
) -> dict[str, object]:
    """Flow arithmetic over active nodes with stated capacities."""
    queues = queues or {}
    lines: list[dict[str, object]] = []
    active = [node for node in nodes if node["status"] == "active"]
    for node in nodes:
        code = str(node["code"])
        capacity = capacities[code] if node["status"] == "active" else 0
        queue = queues.get(code, 0)
        lines.append(
            {
                "node_code": code,
                "stage": node["stage"],
                "sequence": node["sequence"],
                "status": node["status"],
                "capacity_pph": capacity,
                "utilisation_bps": ratio_bps(demand_pph, capacity) if capacity else 0,
                "queue_pieces": queue,
                "wait_minutes": ceil_div(queue * 60, capacity) if capacity and queue else 0,
            }
        )
    if active:
        bottleneck = min(
            active, key=lambda node: (capacities[str(node["code"])], int(node["sequence"]))
        )
        effective = capacities[str(bottleneck["code"])]
        bottleneck_code = str(bottleneck["code"])
    else:
        effective = 0
        bottleneck_code = ""
    throughput = min(demand_pph, effective)
    return {
        "demand_pieces_per_hour": demand_pph,
        "bottleneck_node_code": bottleneck_code,
        "effective_capacity_pph": effective,
        "throughput_pph": throughput,
        "shortfall_pph": demand_pph - throughput,
        "utilisation_bps": ratio_bps(demand_pph, effective) if effective else 0,
        "wip_pieces": sum(queues.get(str(node["code"]), 0) for node in nodes),
        "lines": lines,
    }


def _capacities(nodes: list[Row]) -> dict[str, int]:
    return {
        str(node["code"]): int(node["rate_pieces_per_hour"]) * int(node["machines_count"])
        for node in nodes
    }


def _checked_queues(nodes: list[Row], queues: dict[str, int]) -> dict[str, int]:
    known = {str(node["code"]) for node in nodes}
    checked: dict[str, int] = {}
    for code, quantity in queues.items():
        if code not in known:
            raise ValidationError(f"queue names unknown twin node: {code}")
        checked[code] = require_count(quantity, f"queue at {code}", 0)
    return checked


@mutation
def take_snapshot(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    taken_at: str,
    demand_pieces_per_hour: int,
    queues: dict[str, int] | None = None,
) -> dict[str, object]:
    """Freeze the twin's state at a moment with observed queues."""
    code = v.require_code(code, "snapshot code")
    plant = get_plant(db, plant_code)
    taken = parse_moment(taken_at, "taken at")
    demand = require_count(demand_pieces_per_hour, "demand pieces per hour", 0)
    nodes = plant_nodes(db, plant_code)
    if not nodes:
        raise ValidationError(f"plant {plant_code} has no twin nodes to snapshot")
    checked_queues = _checked_queues(nodes, queues or {})
    result = _evaluate(nodes, demand, _capacities(nodes), checked_queues)
    transfer = sum(
        int(link["transfer_minutes"]) for link in list_links(db, plant_code, limit=10_000)
    )
    lines = cast(list[dict[str, object]], result["lines"])
    lead_time = transfer + sum(_int(line["wait_minutes"]) for line in lines)
    snapshot_id = create_row(
        db,
        actor,
        "smartplant_twin_snapshots",
        "smartplant_twin_snapshot",
        "twin snapshot",
        {
            "code": code,
            "plant_id": plant["id"],
            "taken_at": moment_text(taken),
            "demand_pieces_per_hour": demand,
            "bottleneck_node_code": result["bottleneck_node_code"],
            "effective_capacity_pph": result["effective_capacity_pph"],
            "throughput_pph": result["throughput_pph"],
            "shortfall_pph": result["shortfall_pph"],
            "utilisation_bps": result["utilisation_bps"],
            "wip_pieces": result["wip_pieces"],
            "lead_time_minutes": lead_time,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "plant": plant_code, "bottleneck": result["bottleneck_node_code"]},
    )
    node_ids = {str(node["code"]): int(node["id"]) for node in nodes}
    for line in lines:
        insert_child_row(
            db,
            "smartplant_twin_snapshot_lines",
            {
                "snapshot_id": snapshot_id,
                "node_id": node_ids[str(line["node_code"])],
                "capacity_pph": line["capacity_pph"],
                "utilisation_bps": line["utilisation_bps"],
                "queue_pieces": line["queue_pieces"],
                "wait_minutes": line["wait_minutes"],
            },
        )
    return get_snapshot(db, code)


def get_snapshot(db: Database, code: str) -> dict[str, object]:
    header = get_row(db, _SNAPSHOT_SELECT, code, "twin snapshot")
    lines = db.query(
        "SELECT l.*, n.code AS node_code, n.stage AS stage, n.sequence AS sequence"
        " FROM smartplant_twin_snapshot_lines l"
        " JOIN smartplant_twin_nodes n ON n.id = l.node_id"
        " WHERE l.snapshot_id = ? ORDER BY n.sequence, n.code",
        (header["id"],),
    )
    return {**header, "lines": lines, "has_shortfall": int(header["shortfall_pph"]) > 0}


def bottleneck_analysis(
    db: Database, plant_code: str, demand_pieces_per_hour: int
) -> dict[str, object]:
    """Rank active stages by utilisation at a stated demand.

    ``has_shortfall`` (demand above effective capacity) is the CLI's
    negative answer; headroom is stated per node so the next
    constraint after the bottleneck is visible too.
    """
    demand = require_count(demand_pieces_per_hour, "demand pieces per hour", 0)
    nodes = plant_nodes(db, plant_code)
    if not nodes:
        raise ValidationError(f"plant {plant_code} has no twin nodes")
    result = _evaluate(nodes, demand, _capacities(nodes))
    lines = cast(list[dict[str, object]], result["lines"])
    ranked = sorted(
        (line for line in lines if line["status"] == "active"),
        key=lambda line: (-_int(line["utilisation_bps"]), _int(line["sequence"])),
    )
    for line in ranked:
        line["headroom_pph"] = _int(line["capacity_pph"]) - demand
    return {
        "plant_code": plant_code,
        "demand_pieces_per_hour": demand,
        "bottleneck_node_code": result["bottleneck_node_code"],
        "effective_capacity_pph": result["effective_capacity_pph"],
        "throughput_pph": result["throughput_pph"],
        "shortfall_pph": result["shortfall_pph"],
        "utilisation_bps": result["utilisation_bps"],
        "ranked": ranked,
        "has_shortfall": _int(result["shortfall_pph"]) > 0,
    }


def what_if(
    db: Database,
    plant_code: str,
    demand_pieces_per_hour: int,
    add_machines: dict[str, int] | None = None,
    rate_bps: dict[str, int] | None = None,
) -> dict[str, object]:
    """Throughput before/after machine or rate changes; writes nothing.

    ``add_machines`` maps node code to a signed machine delta;
    ``rate_bps`` maps node code to a rate multiplier in basis points
    (11000 is +10%). Changes to offline or unknown nodes refuse.
    """
    demand = require_count(demand_pieces_per_hour, "demand pieces per hour", 0)
    nodes = plant_nodes(db, plant_code)
    if not nodes:
        raise ValidationError(f"plant {plant_code} has no twin nodes")
    by_code = {str(node["code"]): node for node in nodes}
    capacities = _capacities(nodes)
    changed = dict(capacities)
    for code, delta in (add_machines or {}).items():
        node = by_code.get(code)
        if node is None or node["status"] != "active":
            raise ValidationError(f"what-if names unknown/offline twin node: {code}")
        delta = v.require_strict_int(delta, f"machine delta at {code}", -10_000, 10_000)
        machines = int(node["machines_count"]) + delta
        if machines < 1:
            raise ValidationError(f"what-if would leave {code} with {machines} machines")
        changed[code] = int(node["rate_pieces_per_hour"]) * machines
    for code, bps in (rate_bps or {}).items():
        node = by_code.get(code)
        if node is None or node["status"] != "active":
            raise ValidationError(f"what-if names unknown/offline twin node: {code}")
        bps = v.require_strict_int(bps, f"rate bps at {code}", 1, 100_000)
        machines = (
            changed[code] // int(node["rate_pieces_per_hour"])
            if code in (add_machines or {})
            else int(node["machines_count"])
        )
        new_rate = round_div(int(node["rate_pieces_per_hour"]) * bps, 10_000)
        changed[code] = new_rate * machines
    before = _evaluate(nodes, demand, capacities)
    after = _evaluate(nodes, demand, changed)
    summary = (
        "bottleneck_node_code",
        "effective_capacity_pph",
        "throughput_pph",
        "shortfall_pph",
        "utilisation_bps",
    )
    return {
        "plant_code": plant_code,
        "demand_pieces_per_hour": demand,
        "before": {key: before[key] for key in summary},
        "after": {key: after[key] for key in summary},
        "capacity_delta_pph": _int(after["effective_capacity_pph"])
        - _int(before["effective_capacity_pph"]),
        "throughput_delta_pph": _int(after["throughput_pph"]) - _int(before["throughput_pph"]),
        "still_short": _int(after["shortfall_pph"]) > 0,
    }
