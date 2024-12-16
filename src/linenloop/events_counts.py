"""On-site counts and loss/damage grading.

Three counts tell the truth about an event: what arrived
(delivery), what is still on site mid-event, and what came back
(collection). Each count names every booking line exactly once --
a line silently omitted is a line nobody counted. The collection
count grades what returned: good, minor damage (a quarter of
replacement value), major damage (three quarters), and the
shortfall against delivery is lost at full replacement. Grades
price in exact cents, rounded once per line, and the booking's
damage and loss totals are the sum of its lines, so the deposit
forfeit cap and the settlement read the same numbers.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.events_bookings import booking_lines, get_booking
from linenloop.events_common import (
    COUNT_PHASES,
    audit,
    bps_of,
    create_row,
    get_row,
    insert_child_row,
    moment_text,
    parse_moment,
    require_count,
    stamp,
)

_SELECT = (
    "SELECT x.*, b.code AS booking_code FROM events_counts x"
    " JOIN events_bookings b ON b.id = x.booking_id"
)
MINOR_DAMAGE_BPS = 2500
MAJOR_DAMAGE_BPS = 7500
_PHASE_STATUSES = {
    "delivery": ("confirmed", "delivered"),
    "mid_event": ("in_progress",),
    "collection": ("in_progress", "collected"),
}
# One count line as the operator states it: counted, minor, major.
CountSpec = dict[str, tuple[int, int, int]]


def get_count(db: Database, code: str) -> Row:
    row = get_row(db, _SELECT, code, "event count")
    row["lines"] = db.query(
        "SELECT l.*, i.code AS item_code FROM events_count_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.count_id = ? ORDER BY i.code",
        (row["id"],),
    )
    return row


def list_counts(db: Database, booking_code: str) -> list[Row]:
    booking = get_booking(db, booking_code)
    rows = db.query(
        "SELECT x.*, b.code AS booking_code FROM events_counts x"
        " JOIN events_bookings b ON b.id = x.booking_id"
        " WHERE x.booking_id = ? ORDER BY x.counted_at, x.code",
        (booking["id"],),
    )
    for row in rows:
        row["lines"] = db.query(
            "SELECT l.*, i.code AS item_code FROM events_count_lines l"
            " JOIN items i ON i.id = l.item_id WHERE l.count_id = ? ORDER BY i.code",
            (row["id"],),
        )
    return rows


def _validate_spec(booking: Row, phase: str, spec: CountSpec) -> list[Row]:
    lines: list[Row] = booking["lines"]
    expected = {str(line["item_code"]) for line in lines}
    named = set(spec)
    if named != expected:
        missing = sorted(expected - named)
        extra = sorted(named - expected)
        raise ValidationError(
            f"count must name every booking line exactly once;"
            f" missing {missing or 'none'}, unknown {extra or 'none'}"
        )
    for line in lines:
        counted, minor, major = spec[str(line["item_code"])]
        counted = require_count(counted, f"counted {line['item_code']}")
        minor = require_count(minor, f"minor damage {line['item_code']}")
        major = require_count(major, f"major damage {line['item_code']}")
        if minor + major > counted:
            raise ValidationError(
                f"damaged pieces exceed counted pieces for {line['item_code']}:"
                f" {minor}+{major} > {counted}"
            )
        ceiling = int(line["planned_qty"]) if phase == "delivery" else int(line["delivered_qty"])
        if phase != "delivery" and ceiling == 0:
            ceiling = int(line["planned_qty"])
        if counted > ceiling:
            raise ValidationError(
                f"counted {counted} of {line['item_code']} exceeds the"
                f" {ceiling} pieces that could be on site"
            )
    return lines


def _apply_delivery(db: Database, booking: Row, spec: CountSpec) -> None:
    for line in booking["lines"]:
        counted, _minor, _major = spec[str(line["item_code"])]
        db.execute(
            "UPDATE events_booking_lines SET delivered_qty = ? WHERE id = ?",
            (counted, line["id"]),
        )


def _apply_collection(db: Database, booking: Row, spec: CountSpec) -> tuple[int, int]:
    """Grade the return; returns (damage_cents, loss_cents)."""
    damage_total = 0
    loss_total = 0
    for line in booking["lines"]:
        counted, minor, major = spec[str(line["item_code"])]
        delivered = int(line["delivered_qty"]) or int(line["planned_qty"])
        lost = delivered - counted
        good = counted - minor - major
        replacement = int(line["unit_replacement_cents"])
        damage = bps_of(minor * replacement, MINOR_DAMAGE_BPS) + bps_of(
            major * replacement, MAJOR_DAMAGE_BPS
        )
        loss = lost * replacement
        damage_total += damage
        loss_total += loss
        db.execute(
            "UPDATE events_booking_lines SET delivered_qty = ?, returned_good_qty = ?,"
            " damaged_minor_qty = ?, damaged_major_qty = ?, lost_qty = ?,"
            " charges_cents = ? WHERE id = ?",
            (delivered, good, minor, major, lost, damage + loss, line["id"]),
        )
    db.execute(
        "UPDATE events_bookings SET damage_charges_cents = ?,"
        " loss_charges_cents = ?, collection_counted = 1 WHERE id = ?",
        (damage_total, loss_total, booking["id"]),
    )
    return damage_total, loss_total


@mutation
def record_count(
    db: Database,
    actor: str,
    code: str,
    booking_code: str,
    phase: str,
    counted_at: str,
    spec: CountSpec,
    notes: str = "",
) -> Row:
    """Record one on-site count; collection grades and prices harm."""
    code = v.require_code(code, "count code")
    phase = v.require_choice(phase, COUNT_PHASES, "count phase")
    booking = get_booking(db, booking_code)
    if booking["status"] not in _PHASE_STATUSES[phase]:
        raise StateError(
            f"a {phase} count needs booking {booking_code} in"
            f" {'/'.join(_PHASE_STATUSES[phase])}, not {booking['status']}"
        )
    existing = db.query_one(
        "SELECT code FROM events_counts WHERE booking_id = ? AND phase = ?",
        (booking["id"], phase),
    )
    if existing:
        raise ConflictError(
            f"booking {booking_code} already has a {phase} count: {existing['code']}"
        )
    moment = parse_moment(counted_at, "counted at")
    _validate_spec(booking, phase, spec)
    count_id = create_row(
        db,
        actor,
        "events_counts",
        "events_count",
        "event count",
        {
            "code": code,
            "booking_id": booking["id"],
            "phase": phase,
            "counted_at": moment_text(moment),
            "counted_by": actor,
            "notes": v.optional_text(notes, "notes", 500),
            "created_at": stamp(),
        },
        {"code": code, "booking": booking_code, "phase": phase},
    )
    item_ids = {str(line["item_code"]): int(line["item_id"]) for line in booking["lines"]}
    for item_code, (counted, minor, major) in sorted(spec.items()):
        insert_child_row(
            db,
            "events_count_lines",
            {
                "count_id": count_id,
                "item_id": item_ids[item_code],
                "counted_qty": counted,
                "damaged_minor_qty": minor,
                "damaged_major_qty": major,
            },
        )
    if phase == "delivery":
        _apply_delivery(db, booking, spec)
    elif phase == "collection":
        damage, loss = _apply_collection(db, booking, spec)
        audit(
            db,
            actor,
            "events_count.graded",
            "events_booking",
            int(booking["id"]),
            {"code": booking_code, "damage_cents": damage, "loss_cents": loss},
        )
    result = get_count(db, code)
    refreshed = get_booking(db, booking_code)
    result["damage_charges_cents"] = refreshed["damage_charges_cents"]
    result["loss_charges_cents"] = refreshed["loss_charges_cents"]
    result["booking_status"] = refreshed["status"]
    return result


def count_variance(db: Database, booking_code: str) -> dict[str, object]:
    """Planned vs delivered vs returned, per line, with harm priced."""
    booking = get_booking(db, booking_code)
    lines: list[dict[str, object]] = []
    for line in booking_lines(db, int(booking["id"])):
        lines.append(
            {
                "item_code": line["item_code"],
                "planned_qty": line["planned_qty"],
                "delivered_qty": line["delivered_qty"],
                "returned_good_qty": line["returned_good_qty"],
                "damaged_minor_qty": line["damaged_minor_qty"],
                "damaged_major_qty": line["damaged_major_qty"],
                "lost_qty": line["lost_qty"],
                "short_delivered_qty": int(line["planned_qty"]) - int(line["delivered_qty"]),
                "charges_cents": line["charges_cents"],
            }
        )
    harm = int(booking["damage_charges_cents"]) + int(booking["loss_charges_cents"])
    return {
        "booking_code": booking_code,
        "booking_status": booking["status"],
        "collection_counted": bool(int(booking["collection_counted"])),
        "lines": lines,
        "damage_charges_cents": booking["damage_charges_cents"],
        "loss_charges_cents": booking["loss_charges_cents"],
        "has_harm": harm > 0,
    }
