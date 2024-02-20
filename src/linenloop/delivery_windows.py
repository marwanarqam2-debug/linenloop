"""Supplier delivery windows: when a supplier may book the dock.

A window is a standing agreement -- these weekdays, between these
times, in slots of this many minutes, at most this many pallets a
day -- over an effective date range. Once any active window exists
for a supplier at a plant, that supplier's appointments there must
fit one of them exactly: the weekday, the containment, and the
slot alignment (a 45-minute slot grid refuses a booking starting
20 minutes into a slot, because the next supplier's slot would
start mid-vehicle). Windows pause and retire; retiring is terminal
and never rewrites appointments already booked under it.
"""

from __future__ import annotations

from datetime import datetime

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

WINDOW_STATUSES = ("active", "paused", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "retired"),
    "paused": ("active", "retired"),
    "retired": (),
}

_SELECT = (
    "SELECT w.*, s.code AS supplier_code, p.code AS plant_code"
    " FROM supplier_delivery_windows w"
    " JOIN suppliers s ON s.id = w.supplier_id"
    " JOIN plants p ON p.id = w.plant_id"
)


@mutation
def add_window(
    db: Database,
    actor: str,
    code: str,
    supplier_code: str,
    plant_code: str,
    weekdays: str,
    starts_on: str,
    ends_on: str,
    window_start: str,
    window_end: str,
    slot_minutes: int,
    max_pallets: int,
) -> Row:
    code = v.require_code(code, "delivery window code")
    supplier = sc.supplier_ref(db, supplier_code)
    plant = sc.plant_ref(db, plant_code)
    days = v.parse_weekdays(weekdays)
    start_date, end_date = v.parse_period(starts_on, ends_on)
    opens = sc.time_minutes(window_start, "window start")
    closes = sc.time_minutes(window_end, "window end")
    slot = sc.require_quantity(slot_minutes, "slot minutes", 5, 480)
    if closes <= opens:
        raise ConflictError(f"delivery window {code} ends before it starts")
    if (closes - opens) % slot != 0:
        raise ConflictError(
            f"delivery window {code} is {closes - opens} minutes, which does not"
            f" divide into {slot}-minute slots"
        )
    overlap = db.query_one(
        "SELECT code FROM supplier_delivery_windows WHERE supplier_id = ?"
        " AND plant_id = ? AND status = 'active' AND starts_on <= ? AND ends_on >= ?"
        " AND window_start < ? AND window_end > ?",
        (
            supplier["id"],
            plant["id"],
            end_date.isoformat(),
            start_date.isoformat(),
            v.require_time(window_end, "window end"),
            v.require_time(window_start, "window start"),
        ),
    )
    if overlap is not None:
        # Weekday sets could still be disjoint; only a shared weekday
        # makes the overlap a real double-agreement.
        existing = get_window(db, str(overlap["code"]))
        shared = set(v.parse_weekdays(str(existing["weekdays"]))) & set(days)
        if shared:
            raise ConflictError(
                f"delivery window {overlap['code']} already covers supplier"
                f" {supplier_code} at {plant_code} then"
            )
    ensure_new_code(db, "supplier_delivery_windows", code, "delivery window")
    cursor = db.execute(
        "INSERT INTO supplier_delivery_windows (code, supplier_id, plant_id, weekdays,"
        " starts_on, ends_on, window_start, window_end, slot_minutes, max_pallets,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            supplier["id"],
            plant["id"],
            v.format_weekdays(days),
            start_date.isoformat(),
            end_date.isoformat(),
            v.require_time(window_start, "window start"),
            v.require_time(window_end, "window end"),
            slot,
            sc.require_quantity(max_pallets, "max pallets", 1, 10000),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "delivery_window.add",
        "delivery_window",
        int(cursor.lastrowid or 0),
        {"code": code},
    )
    return get_window(db, code)


def get_window(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        f"{_SELECT} WHERE w.code = ?",
        code,
        "delivery window",
        "delivery window code",
    )


def list_windows(
    db: Database,
    supplier_code: str | None = None,
    plant_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, WINDOW_STATUSES)
    if supplier_code is not None:
        sc.supplier_ref(db, supplier_code, active=False)
    if plant_code is not None:
        sc.plant_ref(db, plant_code, active=False)
    return list_select(
        db,
        _SELECT,
        "w.code",
        limit,
        ("s.code", supplier_code),
        ("p.code", plant_code),
        ("w.status", status),
    )


@mutation
def set_window_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, WINDOW_STATUSES, "status")
    window = get_window(db, code)
    check_transition(str(window["status"]), status, _TRANSITIONS, "delivery window", code)
    record_status_change(
        db, actor, "supplier_delivery_windows", "delivery_window", code, window, status
    )
    return get_window(db, code)


def matching_window(
    db: Database, supplier_id: int, plant_id: int, start: datetime, end: datetime
) -> Row | None:
    """The active window an appointment fits, or ``None`` if none governs.

    ``None`` means no active window covers that supplier/plant/date
    at all, so booking is unconstrained by agreement. When a window
    does govern the date but the appointment misses it -- wrong
    weekday, outside the hours, off the slot grid, longer than a
    slot multiple -- that is a conflict naming the window, never a
    silent squeeze-in.
    """
    day = start.date().isoformat()
    rows = db.query(
        "SELECT * FROM supplier_delivery_windows WHERE supplier_id = ? AND plant_id = ?"
        " AND status = 'active' AND starts_on <= ? AND ends_on >= ? ORDER BY code",
        (supplier_id, plant_id, day, day),
    )
    if not rows:
        return None
    start_min = start.hour * 60 + start.minute
    end_min = end.hour * 60 + end.minute
    for row in rows:
        if start.weekday() not in v.parse_weekdays(str(row["weekdays"])):
            continue
        opens = sc.time_minutes(str(row["window_start"]), "window start")
        closes = sc.time_minutes(str(row["window_end"]), "window end")
        slot = int(row["slot_minutes"])
        if opens <= start_min and end_min <= closes and (start_min - opens) % slot == 0:
            if (end_min - start_min) % slot != 0:
                raise ConflictError(
                    f"appointment lasts {end_min - start_min} minutes; window"
                    f" {row['code']} books in {slot}-minute slots"
                )
            return row
    governing = ", ".join(str(row["code"]) for row in rows)
    raise ConflictError(
        f"appointment {start.isoformat(timespec='minutes')} to"
        f" {end.isoformat(timespec='minutes')} fits no active delivery window"
        f" ({governing}) for this supplier at this plant"
    )
