"""Dock appointment lifecycle: confirm, check in, unload, complete.

Every transition carries an explicit operator timestamp. Check-in
more than two hours early or after the slot ends is refused (the
slot must be rescheduled, not silently stretched); unloading
cannot start while another vehicle is physically on the door;
completion prices detention beyond the scheduled end per started
quarter hour at the door's declared rate. No-show and cancellation
require a reason, because both are claims about the other party.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import dock_appointments as appts
from linenloop import supply_common as sc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition

ACTIONS = ("confirm", "check_in", "start", "complete", "no_show", "cancel")
_TARGET = {
    "confirm": "confirmed",
    "check_in": "checked_in",
    "start": "unloading",
    "complete": "completed",
    "no_show": "no_show",
    "cancel": "cancelled",
}
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "requested": ("confirmed", "cancelled"),
    "confirmed": ("checked_in", "no_show", "cancelled"),
    "checked_in": ("unloading",),
    "unloading": ("completed",),
    "completed": (),
    "no_show": (),
    "cancelled": (),
}


@mutation
def reschedule_appointment(
    db: Database, actor: str, code: str, scheduled_start: str, scheduled_end: str
) -> Row:
    appointment = appts.get_appointment(db, code)
    if appointment["status"] not in ("requested", "confirmed"):
        raise StateError(
            f"appointment {code} is {appointment['status']}; only requested or"
            " confirmed appointments reschedule"
        )
    start = sc.parse_moment(scheduled_start, "scheduled start")
    end = sc.parse_moment(scheduled_end, "scheduled end")
    appts.check_booking(db, appointment, start, end)
    db.execute(
        "UPDATE dock_appointments SET scheduled_start = ?, scheduled_end = ? WHERE id = ?",
        (sc.format_moment(start), sc.format_moment(end), appointment["id"]),
    )
    db.audit(
        actor,
        "dock_appointment.reschedule",
        "dock_appointment",
        int(appointment["id"]),
        {
            "code": code,
            "from": appointment["scheduled_start"],
            "to": sc.format_moment(start),
        },
    )
    return appts.get_appointment(db, code)


@mutation
def advance_appointment(
    db: Database, actor: str, code: str, action: str, at: str, reason: str = ""
) -> Row:
    action = v.require_choice(action, ACTIONS, "action")
    appointment = appts.get_appointment(db, code)
    target = _TARGET[action]
    check_transition(str(appointment["status"]), target, _TRANSITIONS, "dock appointment", code)
    moment = sc.parse_moment(at, "at")
    start = sc.parse_moment(str(appointment["scheduled_start"]), "scheduled start")
    end = sc.parse_moment(str(appointment["scheduled_end"]), "scheduled end")
    detail: dict[str, object] = {
        "code": code,
        "action": action,
        "at": sc.format_moment(moment),
    }

    if action == "confirm":
        if moment > end:
            raise ConflictError(f"appointment {code} ended {end}; it cannot be confirmed now")
        appts.check_booking(db, appointment, start, end)
        db.execute(
            "UPDATE dock_appointments SET status = 'confirmed' WHERE id = ?",
            (appointment["id"],),
        )
    elif action == "check_in":
        if moment < start - timedelta(hours=2):
            raise ConflictError(
                f"appointment {code} starts {start}; check-in opens two hours before"
            )
        if moment > end:
            raise ConflictError(f"appointment {code} ended {end}; reschedule or record a no-show")
        late = max(0, sc.minutes_between(start, moment))
        detail["late_minutes"] = late
        db.execute(
            "UPDATE dock_appointments SET status = 'checked_in', arrived_at = ?,"
            " late_minutes = ? WHERE id = ?",
            (sc.format_moment(moment), late, appointment["id"]),
        )
    elif action == "start":
        arrived = sc.parse_moment(str(appointment["arrived_at"]), "arrived at")
        if moment < arrived:
            raise ConflictError("unloading cannot start before the vehicle arrived")
        busy = db.query_one(
            "SELECT code FROM dock_appointments WHERE door_id = ?"
            " AND status = 'unloading' AND id != ?",
            (appointment["door_id"], appointment["id"]),
        )
        if busy is not None:
            raise ConflictError(f"dock door {appointment['door_code']} is unloading {busy['code']}")
        db.execute(
            "UPDATE dock_appointments SET status = 'unloading',"
            " unloading_started_at = ? WHERE id = ?",
            (sc.format_moment(moment), appointment["id"]),
        )
    elif action == "complete":
        began = sc.parse_moment(str(appointment["unloading_started_at"]), "unloading start")
        if moment <= began:
            raise ConflictError("completion must be after unloading started")
        door = db.query_one(
            "SELECT detention_cents_per_quarter FROM dock_doors WHERE id = ?",
            (appointment["door_id"],),
        )
        rate = int(door["detention_cents_per_quarter"]) if door else 0
        detention = max(0, sc.minutes_between(end, moment))
        cents = sc.ceil_div(detention, 15) * rate if detention else 0
        detail["detention_minutes"] = detention
        detail["detention_cents"] = cents
        db.execute(
            "UPDATE dock_appointments SET status = 'completed', completed_at = ?,"
            " detention_minutes = ?, detention_cents = ? WHERE id = ?",
            (sc.format_moment(moment), detention, cents, appointment["id"]),
        )
    else:  # no_show / cancel: claims about the other party need a reason
        cleaned = v.require_text(reason, "reason")
        if action == "no_show" and moment < start:
            raise ConflictError(
                f"appointment {code} starts {start}; it cannot be a no-show before then"
            )
        detail["reason"] = cleaned
        db.execute(
            "UPDATE dock_appointments SET status = ?, reason = ? WHERE id = ?",
            (target, cleaned, appointment["id"]),
        )
    db.audit(
        actor,
        f"dock_appointment.{action}",
        "dock_appointment",
        int(appointment["id"]),
        detail,
    )
    return appts.get_appointment(db, code)
