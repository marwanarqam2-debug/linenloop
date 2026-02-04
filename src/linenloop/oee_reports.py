"""OEE runs and period reports: availability x performance x quality.

An OEE run fixes one machine, one period, the ideal cycle time and
the piece counts; the stop events in :mod:`linenloop.oee_losses`
supply the lost minutes. Planned production time is the period (or
the named planned minutes) minus planned stops; availability is what
survives unplanned stops; performance compares ideal-cycle time for
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ValidationError
from linenloop.machines import get_machine
from linenloop.oee_loss_reports import loss_minutes_by_category, pareto_rows
from linenloop.production_common import bps_of, div_round
from linenloop.records import check_transition, ensure_new_code, fetch_by_code

RUN_STATUSES = ("draft", "finalised", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("finalised", "cancelled"),
    "finalised": (),
    "cancelled": (),
}
RUN_SELECT = (
    "SELECT r.*, m.code AS machine_code, p.code AS plant_code FROM oee_runs r"
    " JOIN machines m ON m.id = r.machine_id JOIN plants p ON p.id = m.plant_id"
)
WORLD_CLASS_OEE_BPS = 8500


@mutation
def create_run(
    db: Database,
    actor: str,
    code: str,
    machine_code: str,
    period_start: str,
    period_end: str,
    ideal_cycle_milli_minutes: int,
    total_pieces: int = 0,
    good_pieces: int = 0,
    rewash_pieces: int = 0,
    reject_pieces: int = 0,
    planned_minutes: int | None = None,
) -> Row:
    """Record one machine-period's counts for OEE computation."""
    code = v.require_code(code, "run code")
    start = v.parse_moment(period_start, "period start")
    end = v.parse_moment(period_end, "period end")
    if end <= start:
        raise ValidationError("period end must be after period start")
    v.require_int(ideal_cycle_milli_minutes, "ideal cycle milli-minutes", 1, 100000000)
    for value, field in (
        (total_pieces, "total pieces"),
        (good_pieces, "good pieces"),
        (rewash_pieces, "rewash pieces"),
        (reject_pieces, "reject pieces"),
    ):
        v.require_int(value, field, 0, 100000000)
    if good_pieces + rewash_pieces + reject_pieces > total_pieces:
        raise ValidationError("good + rewash + reject pieces cannot exceed total pieces")
    period_minutes = int((end - start).total_seconds() // 60)
    if planned_minutes is not None:
        v.require_int(planned_minutes, "planned minutes", 1, period_minutes)
    machine = get_machine(db, machine_code)
    ensure_new_code(db, "oee_runs", code, "OEE run")
    cursor = db.execute(
        "INSERT INTO oee_runs (code, machine_id, period_start, period_end,"
        " planned_minutes, ideal_cycle_milli_minutes, total_pieces, good_pieces,"
        " rewash_pieces, reject_pieces, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            machine["id"],
            start.isoformat(timespec="minutes"),
            end.isoformat(timespec="minutes"),
            planned_minutes,
            ideal_cycle_milli_minutes,
            total_pieces,
            good_pieces,
            rewash_pieces,
            reject_pieces,
            actor,
            utc_now(),
        ),
    )
    run_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "oee.run_create",
        "oee_run",
        run_id,
        {"code": code, "machine": machine_code, "total_pieces": total_pieces},
    )
    return get_run(db, code)


def get_run(db: Database, code: str) -> Row:
    return fetch_by_code(db, RUN_SELECT + " WHERE r.code = ?", code, "OEE run", "run code")


def list_runs(
    db: Database,
    machine_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, RUN_STATUSES)
    return db.query(
        RUN_SELECT + " WHERE (? IS NULL OR m.code = ?) AND (? IS NULL OR r.status = ?)"
        " ORDER BY r.period_start, r.code LIMIT ?",
        (machine_code, machine_code, status, status, limit),
    )


def _compute(
    planned_base_minutes: int,
    planned_stop_minutes: int,
    unplanned_stop_minutes: int,
    ideal_cycle_milli: int,
    total_pieces: int,
    good_pieces: int,
) -> Row:
    planned_production = max(0, planned_base_minutes - planned_stop_minutes)
    operating = max(0, planned_production - unplanned_stop_minutes)
    availability = bps_of(operating, planned_production)
    ideal_milli = ideal_cycle_milli * total_pieces
    performance = bps_of(ideal_milli, operating * 1000)
    quality = bps_of(good_pieces, total_pieces)
    capped_performance = min(performance, 10000)
    oee = div_round(availability * capped_performance * quality, 10000 * 10000)
    valuable_milli = ideal_cycle_milli * good_pieces
    return {
        "planned_minutes": planned_base_minutes,
        "planned_stop_minutes": planned_stop_minutes,
        "planned_production_minutes": planned_production,
        "unplanned_stop_minutes": unplanned_stop_minutes,
        "operating_minutes": operating,
        "availability_bps": availability,
        "performance_bps": performance,
        "performance_capped_bps": capped_performance,
        "performance_over_ideal": performance > 10000,
        "quality_bps": quality,
        "oee_bps": oee,
        "total_pieces": total_pieces,
        "good_pieces": good_pieces,
        "valuable_milli_minutes": valuable_milli,
        "availability_loss_milli_minutes": unplanned_stop_minutes * 1000,
        "performance_loss_milli_minutes": max(0, operating * 1000 - ideal_milli),
        "quality_loss_milli_minutes": ideal_cycle_milli * (total_pieces - good_pieces),
    }


def synthetic_entry(code: str, kind: str, milli_minutes: int) -> Row:
    return {
        "category_code": code,
        "kind": kind,
        "is_planned": 0,
        "minutes": milli_minutes // 1000,
        "milli_minutes": milli_minutes,
        "events": 0,
        "source": "computed",
        "open_events": 0,
    }


def compute_run(db: Database, code: str, include_maintenance: bool = False) -> Row:
    """OEE for one run, from its counts and the stops in its window."""
    run = get_run(db, code)
    start = v.parse_moment(str(run["period_start"]))
    end = v.parse_moment(str(run["period_end"]))
    entries = loss_minutes_by_category(
        db,
        start,
        end,
        machine_code=str(run["machine_code"]),
        include_maintenance=include_maintenance,
    )
    planned_stop = sum(int(e["minutes"]) for e in entries if e["is_planned"])
    unplanned_stop = sum(int(e["minutes"]) for e in entries if not e["is_planned"])
    period_minutes = int((end - start).total_seconds() // 60)
    base = int(run["planned_minutes"]) if run["planned_minutes"] is not None else period_minutes
    result = _compute(
        base,
        planned_stop,
        unplanned_stop,
        int(run["ideal_cycle_milli_minutes"]),
        int(run["total_pieces"]),
        int(run["good_pieces"]),
    )
    result.update(
        {
            "code": code,
            "machine_code": run["machine_code"],
            "plant_code": run["plant_code"],
            "status": run["status"],
            "period_start": run["period_start"],
            "period_end": run["period_end"],
            "period_minutes": period_minutes,
            "rewash_pieces": run["rewash_pieces"],
            "reject_pieces": run["reject_pieces"],
            "include_maintenance": include_maintenance,
            "open_events": sum(int(e["open_events"]) for e in entries),
            "losses": pareto_rows(
                [
                    *[e for e in entries if not e["is_planned"]],
                    synthetic_entry(
                        "performance_loss",
                        "performance",
                        int(result["performance_loss_milli_minutes"]),
                    ),
                    synthetic_entry(
                        "quality_loss",
                        "quality",
                        int(result["quality_loss_milli_minutes"]),
                    ),
                ]
            ),
        }
    )
    return result


@mutation
def finalise_run(db: Database, actor: str, code: str, include_maintenance: bool = False) -> Row:
    """Freeze a run's computed A/P/Q/OEE onto the record."""
    run = get_run(db, code)
    check_transition(str(run["status"]), "finalised", _TRANSITIONS, "OEE run", code)
    result = compute_run(db, code, include_maintenance)
    db.execute(
        "UPDATE oee_runs SET status = 'finalised', availability_bps = ?,"
        " performance_bps = ?, quality_bps = ?, oee_bps = ?, finalised_at = ?"
        " WHERE id = ?",
        (
            result["availability_bps"],
            result["performance_bps"],
            result["quality_bps"],
            result["oee_bps"],
            utc_now(),
            run["id"],
        ),
    )
    db.audit(
        actor,
        "oee.run_finalise",
        "oee_run",
        int(run["id"]),
        {"code": code, "oee_bps": result["oee_bps"]},
    )
    result["status"] = "finalised"
    return result


@mutation
def cancel_run(db: Database, actor: str, code: str) -> Row:
    run = get_run(db, code)
    check_transition(str(run["status"]), "cancelled", _TRANSITIONS, "OEE run", code)
    db.execute("UPDATE oee_runs SET status = 'cancelled' WHERE id = ?", (run["id"],))
    db.audit(actor, "oee.run_cancel", "oee_run", int(run["id"]), {"code": code})
    return get_run(db, code)
