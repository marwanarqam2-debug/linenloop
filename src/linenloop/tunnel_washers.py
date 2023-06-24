"""Tunnel washers: registry, compartments and tracked runs.

A tunnel washer is registered against a machine of kind ``tunnel``
(one model per machine) and described by its compartments in position
order. The pure arithmetic -- throughput, bottleneck, what-if --
lives in :mod:`linenloop.tunnel_model`; this module owns the records
and the run state machine: batches queue, enter the first active
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.machines import get_machine
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.tunnel_model import (
    COMPARTMENT_KINDS,
    COMPARTMENT_STATUSES,
    CompartmentSpec,
    TunnelSpec,
    capacity_report,
    occupancy,
    progression,
    required_transfer,
    validate_tunnel,
    what_if,
)

TUNNEL_STATUSES = ("active", "paused", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "retired"),
    "paused": ("active", "retired"),
    "retired": (),
}
_SELECT = (
    "SELECT t.*, m.code AS machine_code, m.plant_id AS plant_id,"
    " p.code AS plant_code, m.programs AS programs"
    " FROM tunnel_washers t JOIN machines m ON m.id = t.machine_id"
    " JOIN plants p ON p.id = m.plant_id"
)


@mutation
def add_tunnel(
    db: Database,
    actor: str,
    code: str,
    machine_code: str,
    name: str,
    transfer_seconds: int,
    batch_capacity_grams: int = 0,
) -> Row:
    """Register a tunnel model on a ``tunnel`` machine."""
    code = v.require_code(code, "tunnel code")
    v.require_int(transfer_seconds, "transfer seconds", 5, 3600)
    v.require_int(batch_capacity_grams, "batch capacity grams", 0, 100000000)
    machine = get_machine(db, machine_code)
    if machine["kind"] != "tunnel":
        raise ConflictError(
            f"machine {machine_code} is a {machine['kind']}; a tunnel model needs kind 'tunnel'"
        )
    if machine["status"] == "retired":
        raise StateError(f"machine {machine_code} is retired")
    capacity = batch_capacity_grams or int(machine["capacity_grams"])
    if capacity > int(machine["capacity_grams"]):
        raise ConflictError(
            f"batch capacity {capacity}g exceeds machine {machine_code}"
            f" capacity {machine['capacity_grams']}g"
        )
    ensure_new_code(db, "tunnel_washers", code, "tunnel washer")
    if db.query_one("SELECT id FROM tunnel_washers WHERE machine_id = ?", (machine["id"],)):
        raise ConflictError(f"machine {machine_code} already has a tunnel model")
    cursor = db.execute(
        "INSERT INTO tunnel_washers (code, machine_id, name, transfer_seconds,"
        " batch_capacity_grams, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            machine["id"],
            v.require_text(name, "name"),
            transfer_seconds,
            capacity,
            utc_now(),
        ),
    )
    tunnel_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "tunnel.add",
        "tunnel_washer",
        tunnel_id,
        {"code": code, "machine": machine_code, "transfer_seconds": transfer_seconds},
    )
    return get_tunnel(db, code)


def get_tunnel(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE t.code = ?", code, "tunnel washer", "tunnel code")
    row["compartment_count"] = int(
        (
            db.query_one(
                "SELECT COUNT(*) AS n FROM tunnel_compartments WHERE tunnel_id = ?",
                (row["id"],),
            )
            or {"n": 0}
        )["n"]
    )
    return row


def list_tunnels(
    db: Database,
    plant_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, TUNNEL_STATUSES)
    return db.query(
        _SELECT + " WHERE (? IS NULL OR p.code = ?) AND (? IS NULL OR t.status = ?)"
        " ORDER BY p.code, t.code LIMIT ?",
        (plant_code, plant_code, status, status, limit),
    )


@mutation
def set_tunnel_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, TUNNEL_STATUSES, "status")
    tunnel = get_tunnel(db, code)
    check_transition(str(tunnel["status"]), status, _TRANSITIONS, "tunnel washer", code)
    if status in ("paused", "retired"):
        open_runs = db.query_one(
            "SELECT COUNT(*) AS n FROM tunnel_runs WHERE tunnel_id = ?"
            " AND status IN ('planned', 'running')",
            (tunnel["id"],),
        )
        if open_runs and int(open_runs["n"]) > 0:
            raise ConflictError(f"tunnel {code} has {open_runs['n']} open run(s)")
    db.execute("UPDATE tunnel_washers SET status = ? WHERE id = ?", (status, tunnel["id"]))
    db.audit(
        actor,
        "tunnel.status",
        "tunnel_washer",
        int(tunnel["id"]),
        {"code": code, "from": tunnel["status"], "to": status},
    )
    return get_tunnel(db, code)


@mutation
def add_compartment(
    db: Database,
    actor: str,
    tunnel_code: str,
    position: int,
    name: str,
    kind: str = "mainwash",
    min_dwell_seconds: int = 0,
    capacity_grams: int = 0,
) -> Row:
    """Add one compartment; positions are explicit and unique per tunnel."""
    tunnel = get_tunnel(db, tunnel_code)
    if tunnel["status"] == "retired":
        raise StateError(f"tunnel {tunnel_code} is retired")
    v.require_int(position, "position", 1, 40)
    kind = v.require_choice(kind, COMPARTMENT_KINDS, "compartment kind")
    v.require_int(min_dwell_seconds, "minimum dwell seconds", 0, 7200)
    v.require_int(capacity_grams, "capacity grams", 0, 100000000)
    if db.query_one(
        "SELECT id FROM tunnel_compartments WHERE tunnel_id = ? AND position = ?",
        (tunnel["id"], position),
    ):
        raise ConflictError(f"tunnel {tunnel_code} already has a compartment at {position}")
    capacity = capacity_grams or int(tunnel["batch_capacity_grams"])
    cursor = db.execute(
        "INSERT INTO tunnel_compartments (tunnel_id, position, name, kind,"
        " min_dwell_seconds, capacity_grams) VALUES (?, ?, ?, ?, ?, ?)",
        (
            tunnel["id"],
            position,
            v.require_text(name, "name", 100),
            kind,
            min_dwell_seconds,
            capacity,
        ),
    )
    compartment_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "tunnel.compartment_add",
        "tunnel_washer",
        int(tunnel["id"]),
        {"code": tunnel_code, "position": position, "kind": kind},
    )
    row = db.query_one("SELECT * FROM tunnel_compartments WHERE id = ?", (compartment_id,))
    if row is None:  # pragma: no cover - just inserted
        raise StateError("compartment vanished after insert")
    row["tunnel_code"] = tunnel_code
    return row


def list_compartments(db: Database, tunnel_code: str) -> list[Row]:
    tunnel = get_tunnel(db, tunnel_code)
    rows = db.query(
        "SELECT * FROM tunnel_compartments WHERE tunnel_id = ? ORDER BY position",
        (tunnel["id"],),
    )
    for row in rows:
        row["tunnel_code"] = tunnel_code
    return rows


@mutation
def set_compartment_status(
    db: Database, actor: str, tunnel_code: str, position: int, status: str
) -> Row:
    status = v.require_choice(status, COMPARTMENT_STATUSES, "status")
    tunnel = get_tunnel(db, tunnel_code)
    row = db.query_one(
        "SELECT * FROM tunnel_compartments WHERE tunnel_id = ? AND position = ?",
        (tunnel["id"], position),
    )
    if row is None:
        raise NotFoundError(f"tunnel {tunnel_code} has no compartment at position {position}")
    if str(row["status"]) == status:
        raise StateError(f"compartment {position} of {tunnel_code} is already {status}")
    if status in ("bypassed", "blocked"):
        occupied = db.query_one(
            "SELECT COUNT(*) AS n FROM tunnel_run_batches b"
            " JOIN tunnel_runs r ON r.id = b.run_id"
            " WHERE r.tunnel_id = ? AND r.status = 'running'"
            " AND b.status = 'in_tunnel' AND b.compartment_position = ?",
            (tunnel["id"], position),
        )
        if occupied and int(occupied["n"]) > 0:
            raise ConflictError(
                f"compartment {position} of {tunnel_code} holds a batch in a running run"
            )
    db.execute("UPDATE tunnel_compartments SET status = ? WHERE id = ?", (status, row["id"]))
    db.audit(
        actor,
        "tunnel.compartment_status",
        "tunnel_washer",
        int(tunnel["id"]),
        {
            "code": tunnel_code,
            "position": position,
            "from": row["status"],
            "to": status,
        },
    )
    updated = db.query_one("SELECT * FROM tunnel_compartments WHERE id = ?", (row["id"],))
    if updated is None:  # pragma: no cover - just updated
        raise StateError("compartment vanished after update")
    updated["tunnel_code"] = tunnel_code
    return updated


def spec_from_db(db: Database, tunnel_code: str) -> TunnelSpec:
    tunnel = get_tunnel(db, tunnel_code)
    compartments = tuple(
        CompartmentSpec(
            position=int(row["position"]),
            name=str(row["name"]),
            kind=str(row["kind"]),
            min_dwell_seconds=int(row["min_dwell_seconds"]),
            capacity_grams=int(row["capacity_grams"]),
            status=str(row["status"]),
        )
        for row in list_compartments(db, tunnel_code)
    )
    return validate_tunnel(
        TunnelSpec(
            code=tunnel_code,
            transfer_seconds=int(tunnel["transfer_seconds"]),
            batch_capacity_grams=int(tunnel["batch_capacity_grams"]),
            compartments=compartments,
        )
    )


def capacity(
    db: Database,
    tunnel_code: str,
    batch_grams: int | None = None,
    shift_minutes: int = 480,
) -> Row:
    return capacity_report(spec_from_db(db, tunnel_code), batch_grams, shift_minutes)


def progression_report(
    db: Database, tunnel_code: str, batch_count: int, batch_grams: int | None = None
) -> list[Row]:
    return progression(spec_from_db(db, tunnel_code), batch_count, batch_grams)


def occupancy_report(db: Database, tunnel_code: str, ticks: int) -> list[Row]:
    return occupancy(spec_from_db(db, tunnel_code), ticks)


def what_if_report(
    db: Database,
    tunnel_code: str,
    transfer_seconds: tuple[int, ...],
    batch_grams: tuple[int, ...],
    shift_minutes: int = 480,
) -> list[Row]:
    return what_if(spec_from_db(db, tunnel_code), transfer_seconds, batch_grams, shift_minutes)


def required_transfer_report(
    db: Database,
    tunnel_code: str,
    target_grams_per_hour: int,
    batch_grams: int | None = None,
) -> Row:
    return required_transfer(spec_from_db(db, tunnel_code), target_grams_per_hour, batch_grams)
