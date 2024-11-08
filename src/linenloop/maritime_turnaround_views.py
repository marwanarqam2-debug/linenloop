"""Turnaround read views: detail, listing and deadline feasibility.

The write side (planning and advancing a swap) lives in
:mod:`linenloop.maritime_turnarounds`; these views read the stored
feasibility snapshot back without recomputing it against capacity
that may since have changed, so the answer an operator sees is the
answer the plan was judged by.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.maritime_common import list_rows, minutes_between
from linenloop.maritime_ports import get_port
from linenloop.maritime_turnarounds import (
    STATUSES,
    TURNAROUND_SELECT,
    shaped_turnaround,
)


def turnaround_detail(db: Database, code: str) -> Row:
    turnaround = shaped_turnaround(db, code)
    turnaround["window_minutes"] = minutes_between(
        v.parse_moment(str(turnaround["window_start"]), "window start"),
        v.parse_moment(str(turnaround["window_end"]), "window end"),
    )
    return turnaround


def list_turnarounds(
    db: Database,
    code: str | None = None,
    port: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> Row | list[Row]:
    if code:
        return turnaround_detail(db, code)
    cleaned = v.check_listing(limit, status, STATUSES)
    port_id = get_port(db, port)["id"] if port else None
    return list_rows(
        db,
        TURNAROUND_SELECT,
        "x.window_start, x.code",
        limit,
        ("x.status", cleaned),
        ("c.port_id", port_id),
    )


def turnaround_feasibility(db: Database, code: str) -> dict[str, object]:
    """The deadline answer for one plan, with its arithmetic stated."""
    turnaround = turnaround_detail(db, code)
    required = int(turnaround["required_pieces"])
    capacity = int(turnaround["capacity_pieces"])
    return {
        "code": code,
        "port_code": turnaround["port_code"],
        "vessel_code": turnaround["vessel_code"],
        "window_start": turnaround["window_start"],
        "window_end": turnaround["window_end"],
        "window_minutes": turnaround["window_minutes"],
        "required_pieces": required,
        "capacity_pieces": capacity,
        "shortfall_pieces": int(turnaround["shortfall_pieces"]),
        "headroom_pieces": capacity - required,
        "feasible": bool(turnaround["feasible"]),
        "status": turnaround["status"],
        "negative": not bool(turnaround["feasible"]),
    }


__all__ = [
    "list_turnarounds",
    "turnaround_detail",
    "turnaround_feasibility",
]
