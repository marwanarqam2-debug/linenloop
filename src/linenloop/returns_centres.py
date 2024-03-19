"""Returns processing centres: where returned linen is graded.

A centre sits at a plant, declares how many pieces it can grade a
day (intakes beyond that are refused at the door, not queued
silently), and publishes its handling rate per piece for each
disposition -- wash, repair, downgrade, disposal -- in integer
cents. Rates are copied onto each disposition when it is routed,
so re-pricing a centre never rewrites history. Pausing a centre
stops new intakes; closing is terminal and refused while intakes
are still open inside it.
"""

from __future__ import annotations

from linenloop import supply_common as sc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
    record_status_change,
)

CENTRE_STATUSES = ("active", "paused", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "closed"),
    "paused": ("active", "closed"),
    "closed": (),
}
DISPOSITIONS = ("wash", "repair", "downgrade", "disposal")
RATE_COLUMNS = {
    "wash": "wash_cents_per_piece",
    "repair": "repair_cents_per_piece",
    "downgrade": "downgrade_cents_per_piece",
    "disposal": "disposal_cents_per_piece",
}

_SELECT = (
    "SELECT c.*, p.code AS plant_code FROM returns_centres c JOIN plants p ON p.id = c.plant_id"
)


@mutation
def add_centre(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    name: str,
    daily_capacity_pieces: int,
    wash_cents_per_piece: int,
    repair_cents_per_piece: int,
    downgrade_cents_per_piece: int,
    disposal_cents_per_piece: int,
) -> Row:
    code = v.require_code(code, "returns centre code")
    plant = sc.plant_ref(db, plant_code)
    ensure_new_code(db, "returns_centres", code, "returns centre")
    cursor = db.execute(
        "INSERT INTO returns_centres (code, plant_id, name, daily_capacity_pieces,"
        " wash_cents_per_piece, repair_cents_per_piece, downgrade_cents_per_piece,"
        " disposal_cents_per_piece, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            plant["id"],
            v.require_text(name, "name"),
            sc.require_quantity(daily_capacity_pieces, "daily capacity pieces", 1, 1_000_000),
            sc.require_cents(wash_cents_per_piece, "wash cents per piece"),
            sc.require_cents(repair_cents_per_piece, "repair cents per piece"),
            sc.require_cents(downgrade_cents_per_piece, "downgrade cents per piece"),
            sc.require_cents(disposal_cents_per_piece, "disposal cents per piece"),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "returns_centre.add",
        "returns_centre",
        int(cursor.lastrowid or 0),
        {"code": code},
    )
    return get_centre(db, code)


def get_centre(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{_SELECT} WHERE c.code = ?", code, "returns centre", "returns centre code"
    )


def list_centres(
    db: Database,
    plant_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, CENTRE_STATUSES)
    if plant_code is not None:
        sc.plant_ref(db, plant_code, active=False)
    return list_select(db, _SELECT, "c.code", limit, ("p.code", plant_code), ("c.status", status))


@mutation
def set_centre_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, CENTRE_STATUSES, "status")
    centre = get_centre(db, code)
    check_transition(str(centre["status"]), status, _TRANSITIONS, "returns centre", code)
    if status == "closed":
        open_rows = db.query_one(
            "SELECT COUNT(*) AS n FROM returns_intakes WHERE centre_id = ?"
            " AND status NOT IN ('closed', 'cancelled')",
            (centre["id"],),
        )
        if open_rows and int(open_rows["n"]) > 0:
            raise ConflictError(f"returns centre {code} still has {open_rows['n']} open intake(s)")
    record_status_change(db, actor, "returns_centres", "returns_centre", code, centre, status)
    return get_centre(db, code)
