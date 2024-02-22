"""Trolley loss, recovery, write-off and maintenance.

Loss is a declaration, not a disappearance: it needs a reason and
clears the location to unknown. Recovery names the plant and the
condition found. Write-off and retirement charge book value.
Maintenance is scheduled, started only with the trolley physically
at a plant, and completed with an explicit cost and resulting
condition; a service (not a repair or inspection) resets the
service clock, an inspection stamps its own date.
"""

from __future__ import annotations

from linenloop import supply_common as sc
from linenloop import trolleys
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.records import check_transition, ensure_new_code, list_select

ACTIONS = ("lost", "found", "write_off", "retire")
MAINTENANCE_KINDS = ("service", "repair", "inspection")
MAINTENANCE_STATUSES = ("scheduled", "in_progress", "completed", "cancelled")
_MAINTENANCE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("in_progress", "cancelled"),
    "in_progress": ("completed",),
    "completed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT m.*, t.code AS trolley_code FROM trolley_maintenance m"
    " JOIN trolleys t ON t.id = m.trolley_id"
)


@mutation
def advance_trolley(
    db: Database,
    actor: str,
    code: str,
    action: str,
    at: str,
    reason: str = "",
    plant_code: str | None = None,
    condition: str | None = None,
) -> Row:
    action = v.require_choice(action, ACTIONS, "action")
    trolley = trolleys.get_trolley(db, code)
    moment = sc.parse_moment(at, "at")
    detail: dict[str, object] = {"code": code, "action": action}
    if action == "lost":
        if trolley["status"] in ("lost", "retired", "maintenance"):
            raise StateError(f"trolley {code} is {trolley['status']}; it cannot be lost")
        cleaned = v.require_text(reason, "reason")
        last_seen = sc.parse_moment(str(trolley["last_seen_at"]), "last seen at")
        if moment < last_seen:
            raise ConflictError("loss cannot be declared before the last sighting")
        detail["reason"] = cleaned
        db.execute(
            "UPDATE trolleys SET status = 'lost', location_kind = 'unknown',"
            " location_plant_id = NULL, location_customer_id = NULL,"
            " location_vehicle_id = NULL, location_supplier_id = NULL,"
            " lost_at = ?, loss_reason = ? WHERE id = ?",
            (sc.format_moment(moment), cleaned, trolley["id"]),
        )
    elif action == "found":
        if trolley["status"] != "lost":
            raise StateError(f"trolley {code} is {trolley['status']}, not lost")
        if not plant_code:
            raise ConflictError("a found trolley is recovered to a named plant")
        if condition is None:
            raise ConflictError("a found trolley states its condition")
        plant = sc.plant_ref(db, plant_code)
        found_condition = v.require_choice(condition, trolleys.CONDITIONS, "condition")
        lost_at = sc.parse_moment(str(trolley["lost_at"]), "lost at")
        if moment < lost_at:
            raise ConflictError("recovery cannot precede the loss declaration")
        detail["plant"] = plant_code
        detail["condition"] = found_condition
        db.execute(
            "INSERT INTO trolley_movements (trolley_id, from_kind, to_kind, to_ref,"
            " moved_at, actor, note) VALUES (?, 'unknown', 'plant', ?, ?, ?, 'found')",
            (trolley["id"], plant_code, sc.format_moment(moment), actor),
        )
        db.execute(
            "UPDATE trolleys SET status = 'available', condition = ?,"
            " location_kind = 'plant', location_plant_id = ?, lost_at = NULL,"
            " loss_reason = '', last_seen_at = ? WHERE id = ?",
            (found_condition, plant["id"], sc.format_moment(moment), trolley["id"]),
        )
    else:  # write_off / retire: both charge book value, terminally
        if action == "write_off" and trolley["status"] != "lost":
            raise StateError(f"trolley {code} is {trolley['status']}; write-off needs lost")
        if action == "retire" and trolley["status"] not in ("available", "maintenance"):
            raise StateError(
                f"trolley {code} is {trolley['status']}; retirement needs it at a plant"
            )
        cleaned = v.require_text(reason, "reason")
        value = trolleys.book_value_cents(trolley, moment.date())
        detail["reason"] = cleaned
        detail["writeoff_cents"] = value
        db.execute(
            "UPDATE trolleys SET status = 'retired', writeoff_cents = ?,"
            " loss_reason = ? WHERE id = ?",
            (value, cleaned, trolley["id"]),
        )
    db.audit(actor, f"trolley.{action}", "trolley", int(trolley["id"]), detail)
    return trolleys.get_trolley(db, code)


@mutation
def schedule_maintenance(
    db: Database,
    actor: str,
    code: str,
    trolley_code: str,
    kind: str,
    scheduled_on: str,
    notes: str = "",
) -> Row:
    code = v.require_code(code, "maintenance code")
    trolley = trolleys.get_trolley(db, trolley_code)
    if trolley["status"] in ("lost", "retired"):
        raise StateError(f"trolley {trolley_code} is {trolley['status']}")
    kind = v.require_choice(kind, MAINTENANCE_KINDS, "kind")
    scheduled = v.parse_date(scheduled_on, "scheduled on")
    open_rows = db.query_one(
        "SELECT code FROM trolley_maintenance WHERE trolley_id = ?"
        " AND status IN ('scheduled', 'in_progress')",
        (trolley["id"],),
    )
    if open_rows is not None:
        raise ConflictError(
            f"trolley {trolley_code} already has open maintenance {open_rows['code']}"
        )
    ensure_new_code(db, "trolley_maintenance", code, "trolley maintenance")
    cursor = db.execute(
        "INSERT INTO trolley_maintenance (code, trolley_id, kind, scheduled_on,"
        " notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            trolley["id"],
            kind,
            scheduled.isoformat(),
            v.optional_text(notes, "notes"),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "trolley_maintenance.schedule",
        "trolley_maintenance",
        int(cursor.lastrowid or 0),
        {"code": code, "trolley": trolley_code},
    )
    return get_maintenance(db, code)


def get_maintenance(db: Database, code: str) -> Row:
    row = db.query_one(f"{_SELECT} WHERE m.code = ?", (v.require_code(code, "code"),))
    if row is None:
        raise NotFoundError(f"no such trolley maintenance: {code}")
    return row


def list_maintenance(
    db: Database,
    trolley_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, MAINTENANCE_STATUSES)
    if trolley_code is not None:
        trolleys.get_trolley(db, trolley_code)
    return list_select(
        db,
        _SELECT,
        "m.scheduled_on, m.code",
        limit,
        ("t.code", trolley_code),
        ("m.status", status),
    )


@mutation
def advance_maintenance(
    db: Database,
    actor: str,
    code: str,
    action: str,
    on: str,
    cost_cents: int | None = None,
    condition_after: str | None = None,
) -> Row:
    action = v.require_choice(action, ("start", "complete", "cancel"), "action")
    job = get_maintenance(db, code)
    target = {"start": "in_progress", "complete": "completed", "cancel": "cancelled"}[action]
    check_transition(
        str(job["status"]),
        target,
        _MAINTENANCE_TRANSITIONS,
        "trolley maintenance",
        code,
    )
    day = v.parse_date(on, "on")
    trolley = trolleys.get_trolley(db, str(job["trolley_code"]))
    detail: dict[str, object] = {"code": code, "action": action, "on": day.isoformat()}
    if action == "start":
        if trolley["location_kind"] != "plant" or trolley["status"] != "available":
            raise ConflictError(
                f"trolley {job['trolley_code']} is {trolley['status']} at"
                f" {trolley['location_kind']}; maintenance starts at a plant"
            )
        if day < v.parse_date(str(job["scheduled_on"]), "scheduled on"):
            raise ConflictError("maintenance cannot start before its scheduled date")
        db.execute(
            "UPDATE trolley_maintenance SET status = 'in_progress' WHERE id = ?",
            (job["id"],),
        )
        db.execute("UPDATE trolleys SET status = 'maintenance' WHERE id = ?", (trolley["id"],))
    elif action == "complete":
        if cost_cents is None:
            raise ConflictError("completion states its cost in cents, even when zero")
        if condition_after is None:
            raise ConflictError("completion states the resulting condition")
        cost = sc.require_cents(cost_cents, "cost cents")
        condition = v.require_choice(condition_after, ("good", "worn"), "condition after")
        if day < v.parse_date(str(job["scheduled_on"]), "scheduled on"):
            raise ConflictError("completion cannot precede the scheduled date")
        detail["cost_cents"] = cost
        db.execute(
            "UPDATE trolley_maintenance SET status = 'completed', cost_cents = ?,"
            " completed_on = ?, condition_after = ? WHERE id = ?",
            (cost, day.isoformat(), condition, job["id"]),
        )
        if job["kind"] == "service":
            db.execute(
                "UPDATE trolleys SET status = 'available', condition = ?,"
                " last_service_on = ? WHERE id = ?",
                (condition, day.isoformat(), trolley["id"]),
            )
        elif job["kind"] == "inspection":
            db.execute(
                "UPDATE trolleys SET status = 'available', condition = ?,"
                " last_inspection_on = ? WHERE id = ?",
                (condition, day.isoformat(), trolley["id"]),
            )
        else:
            db.execute(
                "UPDATE trolleys SET status = 'available', condition = ? WHERE id = ?",
                (condition, trolley["id"]),
            )
    else:
        db.execute(
            "UPDATE trolley_maintenance SET status = 'cancelled' WHERE id = ?",
            (job["id"],),
        )
    db.audit(
        actor,
        f"trolley_maintenance.{action}",
        "trolley_maintenance",
        int(job["id"]),
        detail,
    )
    return get_maintenance(db, code)
