"""Sorting and grading runs: one lot, four streams, to the gram.

Sorting is where a sealed lot stops being a composition estimate
and becomes physical streams: reuse for what can go back into
service, recycle for fibre recovery, downcycle for lower-grade
uses such as wiping cloths or insulation, and landfill for the
rest. Each outcome is one child row in integer grams with an
optional destination code. A run opens only on a sealed lot and
moves it to ``sorting``; completing the run refuses unless the
outcome grams sum to the lot total exactly -- mass is conserved,
never rounded into existence -- and stamps the diversion rate
(everything not landfilled) in basis points on the run.

Cancelling an open run returns the lot to ``sealed`` so a fresh
run can be opened; a completed run is final, because shipments
are promised against its stream grams. Only one live run may
exist per lot, so two graders cannot split the same textile into
two different truths.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import ratio_bps
from linenloop.circular_common import (
    CHILD_TABLES,
    outcome,
    party_code,
    require_grams,
)
from linenloop.circular_lots import get_lot
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    insert_child,
    row_by_id,
    stamp,
)

RUN_STATUSES = ("open", "completed", "cancelled")
_RUN_SELECT = (
    "SELECT x.*, l.code AS lot_code, l.total_grams AS lot_total_grams,"
    " l.status AS lot_status FROM circular_sorting_runs x"
    " JOIN circular_lots l ON l.id = x.lot_id"
)


@mutation
def add_sorting_run(
    db: Database,
    actor: str,
    code: str,
    lot_code: str,
    sorted_on: str,
    operator_code: str,
) -> Row:
    code = v.require_code(code, "sorting run code")
    lot = get_lot(db, lot_code)
    live = db.query_one(
        "SELECT code FROM circular_sorting_runs"
        " WHERE lot_id = ? AND status IN ('open', 'completed')",
        (lot["id"],),
    )
    if live:
        raise ConflictError(f"lot {lot_code} already has live sorting run {live['code']}")
    if lot["status"] != "sealed":
        raise StateError(f"lot {lot_code} is {lot['status']}; sorting opens only on a sealed lot")
    day = v.parse_date(sorted_on, "sorted on")
    if day.isoformat() < str(lot["sealed_on"]):
        raise ValidationError(f"sorted on must not be before sealed on ({lot['sealed_on']})")
    create_coded(
        db,
        actor,
        "circular_sorting_runs",
        "circular_sorting_run",
        "sorting run",
        {
            "code": code,
            "lot_id": lot["id"],
            "sorted_on": day.isoformat(),
            "operator_code": party_code(operator_code, "operator code"),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "lot": lot_code},
    )
    db.execute("UPDATE circular_lots SET status = 'sorting' WHERE id = ?", (lot["id"],))
    return sorting_detail(db, code)


def get_sorting_run(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _RUN_SELECT, code, "sorting run")


def run_outcomes(db: Database, run_id: int) -> list[Row]:
    """Outcome rows in stream order, reuse first, landfill last."""
    order = {"reuse": 0, "recycle": 1, "downcycle": 2, "landfill": 3}
    rows = db.query(
        "SELECT outcome_kind, grams, destination_code"
        " FROM circular_sorting_outcomes WHERE run_id = ?",
        (run_id,),
    )
    return sorted(rows, key=lambda row: order[str(row["outcome_kind"])])


def outcome_grams(db: Database, run_id: int) -> dict[str, int]:
    """Stream grams by outcome kind; absent streams read as zero."""
    result = {"reuse": 0, "recycle": 0, "downcycle": 0, "landfill": 0}
    for row in run_outcomes(db, run_id):
        result[str(row["outcome_kind"])] = int(row["grams"])
    return result


def completed_run_for_lot(db: Database, lot_id: int) -> Row | None:
    """The completed run shipments draw stream grams against."""
    return db.query_one(
        "SELECT * FROM circular_sorting_runs WHERE lot_id = ? AND status = 'completed'",
        (lot_id,),
    )


def sorting_detail(db: Database, code: str) -> Row:
    """One run with outcomes, running total and remaining grams."""
    run = get_sorting_run(db, code)
    outcomes = run_outcomes(db, int(run["id"]))
    run["outcomes"] = outcomes
    run["recorded_grams"] = sum(int(row["grams"]) for row in outcomes)
    run["remaining_grams"] = int(run["lot_total_grams"]) - int(run["recorded_grams"])
    return run


@mutation
def add_outcome(
    db: Database,
    actor: str,
    run_code: str,
    outcome_kind: str,
    grams: int,
    destination_code: str = "",
) -> Row:
    """Record one stream's grams for an open run.

    One row per outcome kind, and the running total may never
    pass the lot total: over-recording is refused at entry so
    completion only has to check exactness, not excess.
    """
    run = get_sorting_run(db, run_code)
    if run["status"] != "open":
        raise StateError(f"sorting run {run_code} is {run['status']}, not open")
    kind = outcome(outcome_kind)
    amount = require_grams(grams, "outcome grams", 1)
    existing = db.query_one(
        "SELECT id FROM circular_sorting_outcomes WHERE run_id = ? AND outcome_kind = ?",
        (run["id"], kind),
    )
    if existing:
        raise ConflictError(f"sorting run {run_code} already records {kind}")
    recorded = sum(outcome_grams(db, int(run["id"])).values())
    if recorded + amount > int(run["lot_total_grams"]):
        raise ValidationError(
            f"sorting run {run_code} would record {recorded + amount} grams"
            f" against a {run['lot_total_grams']}-gram lot; mass is conserved"
        )
    destination = party_code(destination_code, "destination code") if destination_code else ""
    row_id = insert_child(
        db,
        "circular_sorting_outcomes",
        {
            "run_id": run["id"],
            "outcome_kind": kind,
            "grams": amount,
            "destination_code": destination,
        },
        CHILD_TABLES,
    )
    audit_row(
        db,
        actor,
        "circular_sorting_run.outcome",
        "circular_sorting_run",
        int(run["id"]),
        {"code": run_code, "outcome_kind": kind, "grams": amount},
    )
    row = row_by_id(db, "circular_sorting_outcomes", row_id)
    row["run_code"] = run_code
    row["recorded_grams"] = recorded + amount
    row["remaining_grams"] = int(run["lot_total_grams"]) - recorded - amount
    return row


@mutation
def complete_sorting(db: Database, actor: str, code: str, on: str) -> Row:
    """Complete a run whose outcomes reconcile to the gram.

    The diversion rate -- reuse, recycle and downcycle over the
    lot total -- is stamped on the run in basis points, and the
    lot moves to ``sorted`` so shipments may draw on its streams.
    """
    run = get_sorting_run(db, code)
    if run["status"] != "open":
        raise StateError(f"sorting run {code} is {run['status']}, not open")
    day = v.parse_date(on, "completed on")
    if day.isoformat() < str(run["sorted_on"]):
        raise ValidationError(f"completed on must not be before sorted on ({run['sorted_on']})")
    streams = outcome_grams(db, int(run["id"]))
    total = sum(streams.values())
    if total != int(run["lot_total_grams"]):
        raise ValidationError(
            f"sorting run {code} records {total} of {run['lot_total_grams']} grams;"
            " outcomes must reconcile to the gram before completing"
        )
    landfill = streams["landfill"]
    diversion = ratio_bps(total - landfill, total)
    db.execute(
        "UPDATE circular_sorting_runs SET status = 'completed',"
        " outcome_grams = ?, landfill_grams = ?, diversion_bps = ?,"
        " completed_by = ?, completed_on = ? WHERE id = ?",
        (total, landfill, diversion, actor, day.isoformat(), run["id"]),
    )
    db.execute("UPDATE circular_lots SET status = 'sorted' WHERE id = ?", (run["lot_id"],))
    audit_row(
        db,
        actor,
        "circular_sorting_run.complete",
        "circular_sorting_run",
        int(run["id"]),
        {"code": code, "outcome_grams": total, "diversion_bps": diversion},
    )
    return sorting_detail(db, code)


@mutation
def cancel_sorting(db: Database, actor: str, code: str, reason: str) -> Row:
    """Cancel an open run and return the lot to sealed."""
    run = get_sorting_run(db, code)
    if run["status"] != "open":
        raise StateError(f"sorting run {code} is {run['status']}, not open")
    reason = v.require_text(reason, "cancellation reason", 500)
    db.execute(
        "UPDATE circular_sorting_runs SET status = 'cancelled' WHERE id = ?",
        (run["id"],),
    )
    db.execute("UPDATE circular_lots SET status = 'sealed' WHERE id = ?", (run["lot_id"],))
    audit_row(
        db,
        actor,
        "circular_sorting_run.cancel",
        "circular_sorting_run",
        int(run["id"]),
        {"code": code, "reason": reason},
    )
    return sorting_detail(db, code)
