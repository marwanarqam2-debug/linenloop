"""Coded workers, lockers and changeovers.

A worker is a code, a role, a size, a line and a shift -- enough
to issue the right garment and charge the right cost centre, and
nothing personal. Enrolment requires an active programme for the
role at the plant, so nobody is dressed on terms that do not
exist, and line and shift must belong to that plant. A locker is
assigned to one worker at a time; every assignment, release and
garment swap is a changeover row, so the locker room's history is
reconstructible. A worker who leaves must first hand back issued
garments and release the locker: the records refuse to strand
stock on someone who is gone.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.factory_common import (
    insert_child_row,
    require_count,
    role_code,
    stamp,
    worker_code,
)
from linenloop.factory_plants import (
    require_active_plant,
    require_line_at_plant,
    require_shift_at_plant,
)
from linenloop.factory_programmes import active_programme_for_role
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select, move_status

WORKER_STATUSES = ("active", "suspended", "left")
_WORKER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "left"),
    "suspended": ("active", "left"),
    "left": (),
}
LOCKER_STATUSES = ("available", "assigned", "maintenance", "retired")
CHANGEOVER_KINDS = ("assign", "release", "swap")

_WORKER_SELECT = (
    "SELECT x.*, p.code AS plant_code, l.code AS line_code, s.code AS shift_code"
    " FROM factory_workers x JOIN factory_plants p ON p.id = x.plant_id"
    " LEFT JOIN factory_lines l ON l.id = x.line_id"
    " LEFT JOIN factory_shifts s ON s.id = x.shift_id"
)
_LOCKER_SELECT = (
    "SELECT x.*, p.code AS plant_code, w.code AS worker_code FROM factory_lockers x"
    " JOIN factory_plants p ON p.id = x.plant_id"
    " LEFT JOIN factory_workers w ON w.id = x.assigned_worker_id"
)


@mutation
def add_worker(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    role: str,
    size_code: str,
    line_code: str = "",
    shift_code: str = "",
) -> Row:
    code = worker_code(code)
    plant = require_active_plant(db, plant_code)
    plant_id = int(plant["id"])
    active_programme_for_role(db, plant_id, role)
    line_id = (
        int(require_line_at_plant(db, line_code, plant_id)["id"]) if line_code.strip() else None
    )
    shift_id = (
        int(require_shift_at_plant(db, shift_code, plant_id)["id"]) if shift_code.strip() else None
    )
    create_coded(
        db,
        actor,
        "factory_workers",
        "factory_worker",
        "worker",
        {
            "code": code,
            "plant_id": plant_id,
            "line_id": line_id,
            "shift_id": shift_id,
            "role_code": role_code(role),
            "size_code": v.require_code(size_code, "size code"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_worker(db, code)


def get_worker(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _WORKER_SELECT, code, "worker")


def list_workers(
    db: Database, plant_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, WORKER_STATUSES)
    return list_select(
        db, _WORKER_SELECT, "x.code", limit, ("p.code", plant_code or None), ("x.status", cleaned)
    )


@mutation
def set_worker_status(db: Database, actor: str, code: str, status: str) -> Row:
    worker = get_worker(db, code)
    if status == "left":
        open_issues = db.query_one(
            "SELECT COUNT(*) AS n FROM factory_issues WHERE worker_id = ? AND status = 'issued'",
            (worker["id"],),
        )
        if open_issues is not None and int(open_issues["n"]):
            raise ConflictError(f"worker {code} still holds {open_issues['n']} issued garment(s)")
        locker = db.query_one(
            "SELECT code FROM factory_lockers WHERE assigned_worker_id = ?", (worker["id"],)
        )
        if locker is not None:
            raise ConflictError(f"worker {code} still holds locker {locker['code']}")
    move_status(
        db,
        actor,
        "factory_workers",
        "factory_worker",
        "worker",
        worker,
        status,
        _WORKER_TRANSITIONS,
    )
    return get_worker(db, code)


@mutation
def add_locker(
    db: Database, actor: str, code: str, plant_code: str, zone: str, capacity: int = 1
) -> Row:
    code = v.require_code(code, "locker code")
    plant = require_active_plant(db, plant_code)
    create_coded(
        db,
        actor,
        "factory_lockers",
        "factory_locker",
        "locker",
        {
            "code": code,
            "plant_id": int(plant["id"]),
            "zone": v.require_text(zone, "locker zone", 60),
            "capacity": require_count(capacity, "locker capacity", 1, 20),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_locker(db, code)


def get_locker(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _LOCKER_SELECT, code, "locker")


def list_lockers(
    db: Database, plant_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, LOCKER_STATUSES)
    return list_select(
        db, _LOCKER_SELECT, "x.code", limit, ("p.code", plant_code or None), ("x.status", cleaned)
    )


@mutation
def locker_changeover(
    db: Database,
    actor: str,
    locker_code: str,
    worker: str,
    kind: str,
    changed_on: str,
    garment_count: int = 0,
) -> Row:
    """Assign, release or swap a locker's garments, history kept."""
    locker = get_locker(db, locker_code)
    person = get_worker(db, worker)
    move = v.require_choice(kind, CHANGEOVER_KINDS, "changeover kind")
    day = v.parse_date(changed_on, "changed on")
    count = require_count(garment_count, "garment count", 0, 100)
    if count > int(locker["capacity"]) * 10:
        raise ValidationError(
            f"{count} garments exceed locker {locker_code} capacity {locker['capacity']}"
        )
    if int(person["plant_id"]) != int(locker["plant_id"]):
        raise ValidationError(f"worker {worker} and locker {locker_code} are at different plants")
    if move == "assign":
        if locker["status"] != "available":
            raise StateError(f"locker {locker_code} is {locker['status']}; it cannot be assigned")
        if person["status"] != "active":
            raise StateError(f"worker {worker} is {person['status']}; no locker is assigned")
        held = db.query_one(
            "SELECT code FROM factory_lockers WHERE assigned_worker_id = ?", (person["id"],)
        )
        if held is not None:
            raise ConflictError(f"worker {worker} already holds locker {held['code']}")
        db.execute(
            "UPDATE factory_lockers SET status = 'assigned', assigned_worker_id = ? WHERE id = ?",
            (person["id"], locker["id"]),
        )
    elif move == "release":
        if locker["assigned_worker_id"] != person["id"]:
            raise StateError(f"locker {locker_code} is not assigned to worker {worker}")
        db.execute(
            "UPDATE factory_lockers SET status = 'available', assigned_worker_id = NULL"
            " WHERE id = ?",
            (locker["id"],),
        )
    else:  # swap: clean sets in, soiled sets out, assignment stands
        if locker["assigned_worker_id"] != person["id"]:
            raise StateError(f"locker {locker_code} is not assigned to worker {worker}")
        if count == 0:
            raise ValidationError("a swap must move at least one garment")
    insert_child_row(
        db,
        "factory_changeovers",
        {
            "locker_id": int(locker["id"]),
            "worker_id": int(person["id"]),
            "kind": move,
            "changed_on": day.isoformat(),
            "garment_count": count,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    audit_row(
        db,
        actor,
        "factory_locker.changeover",
        "factory_locker",
        int(locker["id"]),
        {"code": locker_code, "worker": worker, "kind": move, "garment_count": count},
    )
    result = get_locker(db, locker_code)
    result["changeovers"] = db.query(
        "SELECT c.*, w.code AS worker_code FROM factory_changeovers c"
        " JOIN factory_workers w ON w.id = c.worker_id WHERE c.locker_id = ? ORDER BY c.id",
        (locker["id"],),
    )
    return result
