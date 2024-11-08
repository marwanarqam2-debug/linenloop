"""Cruise turnaround plans: the disembark/embark linen swap window.

A turnaround is planned against one port call and one ship
programme: sets coming off with disembarking passengers, sets made
up for embarking passengers, and crew sets, all inside a stated
swap window that must sit inside the call. Required pieces are
exact (embark sets at pieces-per-berth plus crew sets at crew
pieces). Capacity is the port laundry's daily capacity prorated to
the window, less overlapping live commitments at that port. The
plan stores required, capacity, shortfall and feasibility as a
snapshot: an infeasible plan cannot become ready. Read views live
in :mod:`linenloop.maritime_turnaround_views`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.maritime_calls import get_port_call
from linenloop.maritime_common import (
    audit,
    change_status,
    create_row,
    get_row,
    insert_child,
    moment_text,
    parse_window,
    prorated_capacity,
    require_count,
    stamp,
)
from linenloop.maritime_ship import programme_lines, require_programme_for_vessel
from linenloop.maritime_vessels import get_vessel

TURNAROUND_SELECT = (
    "SELECT x.*, c.code AS port_call_code, c.port_id, c.vessel_id,"
    " p.code AS port_code, ve.code AS vessel_code,"
    " pr.code AS programme_code, vo.code AS voyage_code"
    " FROM maritime_turnarounds x"
    " JOIN maritime_port_calls c ON c.id = x.port_call_id"
    " JOIN maritime_ports p ON p.id = c.port_id"
    " JOIN maritime_vessels ve ON ve.id = c.vessel_id"
    " JOIN maritime_ship_programmes pr ON pr.id = x.programme_id"
    " LEFT JOIN maritime_voyages vo ON vo.id = c.voyage_id"
)
STATUSES = ("planned", "ready", "in_progress", "completed", "cancelled")
_TRANSITIONS = {
    "planned": ("ready", "cancelled"),
    "ready": ("in_progress", "cancelled"),
    "in_progress": ("completed",),
    "completed": (),
    "cancelled": (),
}
_LIVE = "('planned', 'ready', 'in_progress')"


@mutation
def plan_turnaround(
    db: Database,
    actor: str,
    code: str,
    port_call_code: str,
    programme_code: str,
    window_start: str,
    window_end: str,
    disembark_sets: int,
    embark_sets: int,
    crew_sets: int,
) -> Row:
    """Plan a turnaround and judge its feasibility in the window."""
    code = v.require_code(code, "turnaround code")
    call = get_port_call(db, port_call_code)
    if call["status"] in ("departed", "cancelled"):
        raise StateError(f"port call {port_call_code} is {call['status']}; no turnaround can plan")
    vessel = get_vessel(db, str(call["vessel_code"]))
    programme = require_programme_for_vessel(db, programme_code, vessel)
    start, end, minutes = parse_window(
        window_start, window_end, "window start", "window end", 1440 * 3
    )
    start_text, end_text = moment_text(start), moment_text(end)
    if start_text < str(call["arrives_at"]) or end_text > str(call["departs_at"]):
        raise ValidationError(
            f"swap window {start_text}..{end_text} falls outside port call "
            f"{port_call_code} ({call['arrives_at']}..{call['departs_at']})"
        )
    disembark = require_count(disembark_sets, "disembark sets")
    embark = require_count(embark_sets, "embark sets")
    crew = require_count(crew_sets, "crew sets")
    if embark == 0 and crew == 0:
        raise ValidationError("a turnaround must make up embark or crew sets")
    if disembark > int(vessel["berths"]) or embark > int(vessel["berths"]):
        raise ValidationError(
            f"set counts exceed vessel {vessel['code']} berths ({vessel['berths']})"
        )
    if crew > int(vessel["crew"]):
        raise ValidationError(f"crew sets exceed vessel {vessel['code']} crew ({vessel['crew']})")
    existing = db.query_one(
        "SELECT code FROM maritime_turnarounds WHERE port_call_id = ?", (call["id"],)
    )
    if existing:
        raise ConflictError(
            f"port call {port_call_code} already holds turnaround {existing['code']}"
        )
    vessel_clash = db.query_one(
        f"SELECT t.code FROM maritime_turnarounds t"  # noqa: S608
        " JOIN maritime_port_calls c ON c.id = t.port_call_id"
        f" WHERE c.vessel_id = ? AND t.status IN {_LIVE}"
        " AND t.window_start < ? AND ? < t.window_end ORDER BY t.window_start LIMIT 1",
        (vessel["id"], end_text, start_text),
    )
    if vessel_clash:
        raise ConflictError(
            f"vessel {vessel['code']} already holds turnaround "
            f"{vessel_clash['code']} overlapping this window"
        )
    required = embark * int(programme["pieces_per_berth"]) + crew * int(
        programme["crew_pieces_per_crew"]
    )
    port = db.query_one(
        "SELECT laundry_capacity_pieces_per_day FROM maritime_ports WHERE id = ?",
        (call["port_id"],),
    )
    gross = prorated_capacity(int(port["laundry_capacity_pieces_per_day"]) if port else 0, minutes)
    committed_row = db.query_one(
        f"SELECT COALESCE(SUM(t.required_pieces), 0) AS committed"  # noqa: S608
        " FROM maritime_turnarounds t"
        " JOIN maritime_port_calls c ON c.id = t.port_call_id"
        f" WHERE c.port_id = ? AND t.status IN {_LIVE}"
        " AND t.window_start < ? AND ? < t.window_end",
        (call["port_id"], end_text, start_text),
    )
    committed = int(committed_row["committed"]) if committed_row else 0
    capacity = max(gross - committed, 0)
    shortfall = max(required - capacity, 0)
    turnaround_id = create_row(
        db,
        actor,
        "maritime_turnarounds",
        "maritime_turnaround",
        "turnaround",
        {
            "code": code,
            "port_call_id": call["id"],
            "programme_id": programme["id"],
            "window_start": start_text,
            "window_end": end_text,
            "disembark_sets": disembark,
            "embark_sets": embark,
            "crew_sets": crew,
            "required_pieces": required,
            "capacity_pieces": capacity,
            "shortfall_pieces": shortfall,
            "feasible": 1 if shortfall == 0 else 0,
            "delivered_pieces": 0,
            "collected_pieces": 0,
            "unit_price_cents": programme["unit_price_cents"],
            "charge_cents": 0,
            "completion_note": "",
            "status": "planned",
            "created_by": actor,
            "created_at": stamp(),
            "completed_by": "",
            "completed_on": "",
        },
        {
            "code": code,
            "port_call": port_call_code,
            "required_pieces": required,
            "capacity_pieces": capacity,
            "feasible": shortfall == 0,
        },
    )
    for line in programme_lines(db, programme_code):
        insert_child(
            db,
            "maritime_turnaround_lines",
            {
                "turnaround_id": turnaround_id,
                "item_kind": line["item_kind"],
                "required_pieces": int(line["pieces_per_set"]) * embark,
            },
        )
    return shaped_turnaround(db, code)


def get_turnaround(db: Database, code: str) -> Row:
    return get_row(db, TURNAROUND_SELECT, code, "turnaround")


def shaped_turnaround(db: Database, code: str) -> Row:
    """One turnaround with its requirement lines and negative flag."""
    turnaround = get_turnaround(db, code)
    turnaround["lines"] = db.query(
        "SELECT item_kind, required_pieces FROM maritime_turnaround_lines"
        " WHERE turnaround_id = ? ORDER BY item_kind",
        (turnaround["id"],),
    )
    turnaround["negative"] = not bool(turnaround["feasible"]) and turnaround["status"] in (
        "planned",
        "ready",
        "in_progress",
    )
    return turnaround


@mutation
def advance_turnaround(
    db: Database,
    actor: str,
    code: str,
    status: str,
    delivered_pieces: int | None = None,
    collected_pieces: int | None = None,
    on: str | None = None,
    note: str | None = None,
) -> Row:
    """Move a turnaround through ready/in-progress/completed/cancelled.

    Ready is gated on feasibility and a confirmed or berthed call.
    Completion records delivered and collected pieces, charges
    delivered pieces at the snapshot price, and refuses a short
    delivery without a stated note -- the shortfall is then on the
    record, not discovered by the next sailing.
    """
    turnaround = get_turnaround(db, code)
    target = v.require_choice(status, STATUSES, "status")
    if target == "ready":
        if not turnaround["feasible"]:
            raise ConflictError(
                f"turnaround {code} is infeasible: shortfall "
                f"{turnaround['shortfall_pieces']} pieces in its window"
            )
        call = get_port_call(db, str(turnaround["port_call_code"]))
        if call["status"] not in ("confirmed", "in_port"):
            raise StateError(
                f"port call {call['code']} is {call['status']}; "
                "confirm it before the turnaround is ready"
            )
    if target != "completed" and (delivered_pieces is not None or collected_pieces is not None):
        raise ValidationError("delivered/collected pieces are recorded at completion")
    change_status(
        db,
        actor,
        "maritime_turnarounds",
        "maritime_turnaround",
        "turnaround",
        turnaround,
        code,
        target,
        _TRANSITIONS,
    )
    if target == "completed":
        if delivered_pieces is None or collected_pieces is None:
            raise ValidationError("completion needs --delivered-pieces and --collected-pieces")
        delivered = require_count(delivered_pieces, "delivered pieces")
        collected = require_count(collected_pieces, "collected pieces")
        required = int(turnaround["required_pieces"])
        if delivered > required:
            raise ValidationError(f"delivered pieces ({delivered}) exceed required ({required})")
        completion_note = v.optional_text(note, "completion note", 1000)
        if delivered < required and not completion_note:
            raise ValidationError(
                f"delivered {delivered} of {required} pieces; "
                "a completion note must state the shortfall"
            )
        completed_on = v.parse_date(on or "", "completed on").isoformat() if on else ""
        if not completed_on:
            raise ValidationError("completion needs --on (the completion date)")
        charge = delivered * int(turnaround["unit_price_cents"])
        db.execute(
            "UPDATE maritime_turnarounds SET delivered_pieces = ?,"
            " collected_pieces = ?, charge_cents = ?, completion_note = ?,"
            " completed_by = ?, completed_on = ? WHERE id = ?",
            (delivered, collected, charge, completion_note, actor, completed_on, turnaround["id"]),
        )
        audit(
            db,
            actor,
            "maritime_turnaround.complete",
            "maritime_turnaround",
            int(turnaround["id"]),
            {
                "code": code,
                "delivered_pieces": delivered,
                "collected_pieces": collected,
                "charge_cents": charge,
            },
        )
    return shaped_turnaround(db, code)


__all__ = [
    "STATUSES",
    "TURNAROUND_SELECT",
    "advance_turnaround",
    "get_turnaround",
    "plan_turnaround",
    "shaped_turnaround",
]
