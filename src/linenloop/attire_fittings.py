"""Wearers, size profiles and fitting appointments.

Workwear retail fitting starts with the wearer: a coded person
with a size profile in exact centimetres (shoe size in tenths, so
no float ever touches a measurement) and an employer reference.
A fitting books one fitter for one slot on one day -- morning,
midday, afternoon, evening -- which makes fitter capacity a fact
of the slot vocabulary rather than a number somebody can exceed:
four slots, four wearers, and the same slot twice is a conflict,
not a queue. A wearer cannot be double-booked on a day either.
Completion records the outcome and may refresh the size profile
from fresh measurements, because the fitting is where the profile
earns its accuracy; no-shows and cancellations are explicit
states, so a fitter's day can be audited after the fact.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.attire_common import FITTING_KINDS, FITTING_SLOTS, party_code, require_count
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    stamp,
)

FITTING_STATUSES = ("booked", "completed", "no_show", "cancelled")
_FITTING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "booked": ("completed", "no_show", "cancelled"),
    "completed": (),
    "no_show": (),
    "cancelled": (),
}
FITS = ("slim", "regular", "relaxed")
_WEARER_SELECT = "SELECT x.* FROM attire_wearers x"
_FITTING_SELECT = (
    "SELECT x.*, w.code AS wearer_code, w.name AS wearer_name"
    " FROM attire_fittings x JOIN attire_wearers w ON w.id = x.wearer_id"
)


def _measurements(
    chest_cm: int, waist_cm: int, inseam_cm: int, shoe_size_x10: int
) -> dict[str, int]:
    """Size profile in exact units; zero means not yet measured."""
    return {
        "chest_cm": require_count(chest_cm, "chest cm", 0, 300),
        "waist_cm": require_count(waist_cm, "waist cm", 0, 300),
        "inseam_cm": require_count(inseam_cm, "inseam cm", 0, 200),
        "shoe_size_x10": require_count(shoe_size_x10, "shoe size x10", 0, 600),
    }


@mutation
def add_wearer(
    db: Database,
    actor: str,
    code: str,
    name: str,
    *,
    employer: str = "",
    chest_cm: int = 0,
    waist_cm: int = 0,
    inseam_cm: int = 0,
    shoe_size_x10: int = 0,
    preferred_fit: str = "regular",
) -> Row:
    """Register a wearer with whatever measurements are known."""
    code = v.require_code(code, "wearer code")
    create_coded(
        db,
        actor,
        "attire_wearers",
        "attire_wearer",
        "wearer",
        {
            "code": code,
            "name": v.require_text(name, "wearer name"),
            "employer": party_code(employer, "employer code") if employer else "",
            **_measurements(chest_cm, waist_cm, inseam_cm, shoe_size_x10),
            "preferred_fit": v.require_choice(preferred_fit, FITS, "preferred fit"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_wearer(db, code)


def get_wearer(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _WEARER_SELECT, code, "wearer")


def wearer_detail(db: Database, code: str) -> Row:
    wearer = get_wearer(db, code)
    wearer["fittings"] = db.query(
        "SELECT code, fitter, kind, on_date, slot, status FROM attire_fittings"
        " WHERE wearer_id = ? ORDER BY on_date, slot",
        (wearer["id"],),
    )
    wearer["alterations"] = db.query(
        "SELECT code, kind, status, charge_cents, due_on FROM attire_alterations"
        " WHERE wearer_id = ? ORDER BY due_on, code",
        (wearer["id"],),
    )
    measured = [wearer[key] for key in ("chest_cm", "waist_cm", "inseam_cm", "shoe_size_x10")]
    wearer["profile_complete"] = all(int(value) > 0 for value in measured)
    return wearer


@mutation
def add_fitting(
    db: Database,
    actor: str,
    code: str,
    wearer_code: str,
    fitter: str,
    kind: str,
    on_date: str,
    slot: str,
) -> Row:
    """Book one fitter slot; capacity and double-booking refuse."""
    code = v.require_code(code, "fitting code")
    wearer = get_wearer(db, wearer_code)
    fitter_code = party_code(fitter, "fitter code")
    checked_kind = v.require_choice(kind, FITTING_KINDS, "fitting kind")
    day = v.parse_date(on_date, "fitting date")
    checked_slot = v.require_choice(slot, FITTING_SLOTS, "fitting slot")
    clash = db.query_one(
        "SELECT code FROM attire_fittings WHERE fitter = ? AND on_date = ? AND slot = ?"
        " AND status = 'booked'",
        (fitter_code, day.isoformat(), checked_slot),
    )
    if clash:
        raise ConflictError(
            f"fitter {fitter_code} already has fitting {clash['code']} on {day} ({checked_slot})"
        )
    wearer_clash = db.query_one(
        "SELECT code FROM attire_fittings WHERE wearer_id = ? AND on_date = ?"
        " AND status = 'booked'",
        (wearer["id"], day.isoformat()),
    )
    if wearer_clash:
        raise ConflictError(
            f"wearer {wearer_code} already has fitting {wearer_clash['code']} on {day}"
        )
    create_coded(
        db,
        actor,
        "attire_fittings",
        "attire_fitting",
        "fitting",
        {
            "code": code,
            "wearer_id": wearer["id"],
            "fitter": fitter_code,
            "kind": checked_kind,
            "on_date": day.isoformat(),
            "slot": checked_slot,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_fitting(db, code)


def get_fitting(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _FITTING_SELECT, code, "fitting")


def list_fittings(
    db: Database,
    status: str | None = None,
    fitter: str | None = None,
    on_date: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, FITTING_STATUSES)
    fitter_code = party_code(fitter, "fitter code") if fitter else None
    day = v.parse_date(on_date, "fitting date").isoformat() if on_date else None
    return list_select(
        db,
        _FITTING_SELECT,
        "x.on_date, x.slot, x.code",
        limit,
        ("x.status", cleaned),
        ("x.fitter", fitter_code),
        ("x.on_date", day),
    )


def fitter_day(db: Database, fitter: str, on_date: str) -> Row:
    """One fitter's day: slots taken, slots free, capacity stated."""
    fitter_code = party_code(fitter, "fitter code")
    day = v.parse_date(on_date, "fitting date")
    rows = list_fittings(db, fitter=fitter_code, on_date=day.isoformat())
    booked = [row for row in rows if row["status"] == "booked"]
    taken = {str(row["slot"]) for row in booked}
    return {
        "fitter": fitter_code,
        "on_date": day.isoformat(),
        "capacity": len(FITTING_SLOTS),
        "booked": len(booked),
        "free_slots": [slot for slot in FITTING_SLOTS if slot not in taken],
        "fittings": rows,
    }


@mutation
def move_fitting(
    db: Database,
    actor: str,
    code: str,
    status: str,
    *,
    on: str = "",
    outcome: str = "",
    chest_cm: int = 0,
    waist_cm: int = 0,
    inseam_cm: int = 0,
    shoe_size_x10: int = 0,
) -> Row:
    """Complete, no-show or cancel a fitting, dated explicitly.

    Completion may carry fresh measurements; any supplied measure
    replaces the profile value, unsupplied ones keep theirs, so a
    trouser fitting does not erase a known chest size. Completing
    before the appointment day refuses: the fitting has not
    happened yet, whatever the paperwork says.
    """
    fitting = get_fitting(db, code)
    target = v.require_choice(status, FITTING_STATUSES, "status")
    if target == "booked":
        raise StateError(f"fitting {code} cannot move back to booked; book a new fitting")
    extra: dict[str, object] = {}
    if target == "completed":
        if not on:
            raise StateError("completing a fitting needs an explicit date")
        completed = v.parse_date(on, "completed on")
        if completed < date.fromisoformat(str(fitting["on_date"])):
            raise StateError("a fitting cannot complete before its appointment day")
        extra["completed_on"] = completed.isoformat()
        extra["outcome"] = v.require_text(outcome, "fitting outcome")
    elif outcome:
        extra["outcome"] = v.optional_text(outcome, "fitting outcome")
    move_status(
        db,
        actor,
        "attire_fittings",
        "attire_fitting",
        "fitting",
        fitting,
        target,
        _FITTING_TRANSITIONS,
        extra=extra,
    )
    if target == "completed":
        fresh = {
            key: value
            for key, value in _measurements(chest_cm, waist_cm, inseam_cm, shoe_size_x10).items()
            if value > 0
        }
        if fresh:
            assignments = ", ".join(f"{key} = ?" for key in fresh)
            db.execute(
                f"UPDATE attire_wearers SET {assignments} WHERE id = ?",  # noqa: S608
                (*fresh.values(), fitting["wearer_id"]),
            )
            audit_row(
                db,
                actor,
                "attire_wearer.measure",
                "attire_wearer",
                int(fitting["wearer_id"]),
                {"code": fitting["wearer_code"], **fresh},
            )
    return get_fitting(db, code)
