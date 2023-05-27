"""Tunnel runs: batches advancing compartment by compartment.

Advancing is an explicit operator action (the CLI stands in for the
machine's transfer signal), so a run's history is exactly the
transfers recorded, never a wall-clock guess.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.items import WASH_PROGRAMS
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.tunnel_model import capacity_report
from linenloop.tunnel_washers import capacity, get_tunnel, spec_from_db

RUN_STATUSES = ("planned", "running", "done", "cancelled")


@mutation
def create_run(
    db: Database,
    actor: str,
    code: str,
    tunnel_code: str,
    program: str,
    batch_grams: int,
    batch_codes: tuple[str, ...] = (),
    batch_count: int = 0,
) -> Row:
    """Plan a run of batches through the tunnel."""
    code = v.require_code(code, "run code")
    program = v.require_choice(program, WASH_PROGRAMS, "wash program")
    v.require_int(batch_grams, "batch grams", 1, 100000000)
    v.require_int(batch_count, "batch count", 0, 1000)
    if batch_codes and batch_count:
        raise ValidationError("name batch codes or a batch count, not both")
    if not batch_codes and not batch_count:
        raise ValidationError("a tunnel run needs batch codes or a batch count")
    if len(set(batch_codes)) != len(batch_codes):
        raise ValidationError("batch codes must not repeat within a run")
    tunnel = get_tunnel(db, tunnel_code)
    if tunnel["status"] != "active":
        raise StateError(f"tunnel {tunnel_code} is {tunnel['status']}; it takes no runs")
    if program not in str(tunnel["programs"]).split(","):
        raise ConflictError(
            f"machine {tunnel['machine_code']} does not run {program} (runs {tunnel['programs']})"
        )
    report = capacity(db, tunnel_code, batch_grams)
    if not report["feasible"]:
        reasons = "; ".join(str(r) for r in report["infeasible_reasons"])
        raise ConflictError(f"tunnel {tunnel_code} cannot run this load: {reasons}")
    for batch_code in batch_codes:
        batch = db.query_one("SELECT * FROM wash_batches WHERE code = ?", (batch_code,))
        if batch is None:
            raise NotFoundError(f"no such wash batch: {batch_code}")
        if str(batch["program"]) != program:
            raise ConflictError(f"wash batch {batch_code} is {batch['program']}, not {program}")
        if str(batch["status"]) != "queued":
            raise StateError(f"wash batch {batch_code} is {batch['status']}, not queued")
    ensure_new_code(db, "tunnel_runs", code, "tunnel run")
    cursor = db.execute(
        "INSERT INTO tunnel_runs (code, tunnel_id, program, batch_grams, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (code, tunnel["id"], program, batch_grams, actor, utc_now()),
    )
    run_id = int(cursor.lastrowid or 0)
    codes = batch_codes or tuple("" for _ in range(batch_count))
    for sequence, batch_code in enumerate(codes, start=1):
        db.execute(
            "INSERT INTO tunnel_run_batches (run_id, sequence, batch_code) VALUES (?, ?, ?)",
            (run_id, sequence, batch_code),
        )
    db.audit(
        actor,
        "tunnel.run_create",
        "tunnel_run",
        run_id,
        {
            "code": code,
            "tunnel": tunnel_code,
            "program": program,
            "batches": len(codes),
        },
    )
    return get_run(db, code)


def get_run(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT r.*, t.code AS tunnel_code FROM tunnel_runs r"
        " JOIN tunnel_washers t ON t.id = r.tunnel_id WHERE r.code = ?",
        code,
        "tunnel run",
        "run code",
    )
    counts = db.query(
        "SELECT status, COUNT(*) AS n FROM tunnel_run_batches WHERE run_id = ? GROUP BY status",
        (row["id"],),
    )
    row["batch_counts"] = {str(c["status"]): int(c["n"]) for c in counts}
    row["batches"] = run_batches(db, code)
    return row


def run_batches(db: Database, code: str) -> list[Row]:
    row = fetch_by_code(db, "SELECT id FROM tunnel_runs WHERE code = ?", code, "tunnel run")
    return db.query(
        "SELECT sequence, batch_code, compartment_position, status, transfers,"
        " entered_at, exited_at FROM tunnel_run_batches WHERE run_id = ? ORDER BY sequence",
        (row["id"],),
    )


def list_runs(
    db: Database,
    tunnel_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, RUN_STATUSES)
    return db.query(
        "SELECT r.*, t.code AS tunnel_code FROM tunnel_runs r"
        " JOIN tunnel_washers t ON t.id = r.tunnel_id"
        " WHERE (? IS NULL OR t.code = ?) AND (? IS NULL OR r.status = ?)"
        " ORDER BY r.created_at, r.code LIMIT ?",
        (tunnel_code, tunnel_code, status, status, limit),
    )


@mutation
def advance_run(db: Database, actor: str, code: str, steps: int = 1, at: str | None = None) -> Row:
    """Record ``steps`` transfers: every batch moves one compartment on."""
    v.require_int(steps, "steps", 1, 1000)
    run = get_run(db, code)
    if run["status"] in ("done", "cancelled"):
        raise StateError(f"tunnel run {code} is {run['status']}")
    spec = spec_from_db(db, str(run["tunnel_code"]))
    if spec.blocked:
        raise ConflictError(
            f"tunnel {run['tunnel_code']} has blocked compartment(s):"
            f" {', '.join(str(c.position) for c in spec.blocked)}"
        )
    active_positions = [c.position for c in spec.active]
    report = capacity_report(spec, int(run["batch_grams"]))
    transfer = int(report["effective_transfer_seconds"])
    moment = v.parse_moment(at, "transfer at") if at else datetime.fromisoformat(utc_now())
    for step in range(steps):
        stamp = (moment + timedelta(seconds=step * transfer)).isoformat(timespec="seconds")
        batches = db.query(
            "SELECT * FROM tunnel_run_batches WHERE run_id = ? ORDER BY sequence",
            (run["id"],),
        )
        occupied = {int(b["compartment_position"]) for b in batches if b["status"] == "in_tunnel"}
        # Move from the exit end backwards so a compartment frees
        # before the batch behind it claims it.
        for batch in sorted(
            (b for b in batches if b["status"] == "in_tunnel"),
            key=lambda b: -int(b["compartment_position"]),
        ):
            current = int(batch["compartment_position"])
            index = active_positions.index(current) if current in active_positions else -1
            occupied.discard(current)
            if index < 0 or index == len(active_positions) - 1:
                db.execute(
                    "UPDATE tunnel_run_batches SET status = 'done', compartment_position = 0,"
                    " transfers = transfers + 1, exited_at = ? WHERE id = ?",
                    (stamp, batch["id"]),
                )
            else:
                nxt = active_positions[index + 1]
                occupied.add(nxt)
                db.execute(
                    "UPDATE tunnel_run_batches SET compartment_position = ?,"
                    " transfers = transfers + 1 WHERE id = ?",
                    (nxt, batch["id"]),
                )
        queued = [b for b in batches if b["status"] == "queued"]
        if queued and active_positions[0] not in occupied:
            nxt_batch = queued[0]
            db.execute(
                "UPDATE tunnel_run_batches SET status = 'in_tunnel',"
                " compartment_position = ?, entered_at = ? WHERE id = ?",
                (active_positions[0], stamp, nxt_batch["id"]),
            )
        remaining = db.query_one(
            "SELECT COUNT(*) AS n FROM tunnel_run_batches WHERE run_id = ? AND status != 'done'",
            (run["id"],),
        )
        if remaining is not None and int(remaining["n"]) == 0:
            db.execute(
                "UPDATE tunnel_runs SET status = 'done', finished_at = ? WHERE id = ?",
                (stamp, run["id"]),
            )
            break
        db.execute("UPDATE tunnel_runs SET status = 'running' WHERE id = ?", (run["id"],))
    db.audit(
        actor,
        "tunnel.run_advance",
        "tunnel_run",
        int(run["id"]),
        {"code": code, "steps": steps},
    )
    return get_run(db, code)


@mutation
def cancel_run(db: Database, actor: str, code: str) -> Row:
    run = get_run(db, code)
    if run["status"] in ("done", "cancelled"):
        raise StateError(f"tunnel run {code} is already {run['status']}")
    db.execute("UPDATE tunnel_runs SET status = 'cancelled' WHERE id = ?", (run["id"],))
    db.audit(actor, "tunnel.run_cancel", "tunnel_run", int(run["id"]), {"code": code})
    return get_run(db, code)
