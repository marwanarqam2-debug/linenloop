"""Towel exchanges, replenishment, and loss tracking.

An exchange is the guest-facing swap recorded at a point: clean
out, soiled/damaged/lost back, bounded by the clean shelf, the
pieces actually in use, and the point's handling capacity.
Replenishment is the plant-facing leg -- soiled collected into
the laundry, washed pieces delivered back, or new pieces joining
the pool (which grows the allocation, on the record). Loss is
reported as a rate against issues with its replacement charge,
against the programme's own ceiling.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.hospitality_common import derived_code, require_count
from linenloop.records import fetch_by_code, list_select
from linenloop.towel_points import get_exchange_point
from linenloop.towel_programmes import get_programme, pool_row

REPLENISH_KINDS = ("collect_soiled", "deliver_washed", "deliver_new")

_SELECT = (
    "SELECT x.*, ep.code AS point_code, tp.code AS programme_code,"
    " i.code AS item_code FROM towel_exchanges x"
    " JOIN towel_exchange_points ep ON ep.id = x.point_id"
    " JOIN towel_programmes tp ON tp.id = x.programme_id"
    " JOIN items i ON i.id = x.item_id"
)


def _require_running(db: Database, point_code: str) -> tuple[Row, Row]:
    point = get_exchange_point(db, point_code)
    if point["status"] != "active":
        raise StateError(f"exchange point {point_code} is {point['status']}")
    programme = get_programme(db, str(point["programme_code"]))
    if programme["status"] != "active":
        raise StateError(
            f"programme {point['programme_code']} is {programme['status']};"
            " exchanges run only while active"
        )
    return point, programme


@mutation
def record_exchange(
    db: Database,
    actor: str,
    point_code: str,
    item_code: str,
    exchanged_on: str,
    clean_issued: int,
    soiled_returned: int,
    damaged_returned: int,
    lost_reported: int,
    guests_served: int,
) -> Row:
    point, programme = _require_running(db, point_code)
    pool = pool_row(db, int(programme["id"]), item_code)
    on = v.parse_date(exchanged_on, "exchanged on")
    if on.isoformat() < str(programme["starts_on"]):
        raise ValidationError(f"exchange predates programme start {programme['starts_on']}")
    if programme["ends_on"] and on.isoformat() > str(programme["ends_on"]):
        raise ValidationError(f"exchange postdates programme end {programme['ends_on']}")
    for value, field in (
        (clean_issued, "clean issued"),
        (soiled_returned, "soiled returned"),
        (damaged_returned, "damaged returned"),
        (lost_reported, "lost reported"),
        (guests_served, "guests served"),
    ):
        require_count(value, field, 0, 1000000)
    moved = clean_issued + soiled_returned + damaged_returned + lost_reported
    if moved == 0:
        raise ValidationError("an exchange must move at least one piece")
    if moved > int(point["capacity_pieces"]):
        raise ValidationError(
            f"exchange moves {moved} pieces; point {point_code} handles"
            f" at most {point['capacity_pieces']}"
        )
    if clean_issued > int(pool["clean_on_hand"]):
        raise ValidationError(
            f"issuing {clean_issued} exceeds the {pool['clean_on_hand']} clean {item_code} on hand"
        )
    returning = soiled_returned + damaged_returned + lost_reported
    if returning > int(pool["in_use"]) + clean_issued:
        raise ValidationError(
            f"returning {returning} exceeds the {pool['in_use']} in use"
            f" plus {clean_issued} just issued"
        )
    code = derived_code(db, "towel_exchanges", "EXC")
    cursor = db.execute(
        "INSERT INTO towel_exchanges (code, point_id, programme_id, item_id,"
        " exchanged_on, clean_issued, soiled_returned, damaged_returned,"
        " lost_reported, guests_served, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            point["id"],
            programme["id"],
            pool["item_id"],
            on.isoformat(),
            clean_issued,
            soiled_returned,
            damaged_returned,
            lost_reported,
            guests_served,
            actor,
            utc_now(),
        ),
    )
    db.execute(
        "UPDATE towel_pool_items SET clean_on_hand = clean_on_hand - ?,"
        " in_use = in_use + ? - ?, soiled_awaiting = soiled_awaiting + ?,"
        " lost_total = lost_total + ?, damaged_total = damaged_total + ?,"
        " issued_total = issued_total + ?, returned_total = returned_total + ?"
        " WHERE id = ?",
        (
            clean_issued,
            clean_issued,
            returning,
            soiled_returned,
            lost_reported,
            damaged_returned,
            clean_issued,
            soiled_returned + damaged_returned,
            pool["id"],
        ),
    )
    db.audit(
        actor,
        "towel_exchange.record",
        "towel_exchange",
        int(cursor.lastrowid or 0),
        {
            "code": code,
            "point": point_code,
            "item": item_code,
            "issued": clean_issued,
            "lost": lost_reported,
        },
    )
    return get_exchange(db, code)


def get_exchange(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE x.code = ?", code, "towel exchange")


def list_exchanges(
    db: Database, programme_code: str | None = None, point_code: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_select(
        db,
        _SELECT,
        "x.exchanged_on, x.code",
        limit,
        ("tp.code", programme_code),
        ("ep.code", point_code),
    )


@mutation
def replenish(
    db: Database,
    actor: str,
    programme_code: str,
    item_code: str,
    kind: str,
    quantity: int,
    moved_on: str,
) -> Row:
    programme = get_programme(db, programme_code)
    if programme["status"] not in ("active", "paused"):
        raise StateError(f"programme {programme_code} is {programme['status']}")
    kind = v.require_choice(kind, REPLENISH_KINDS, "kind")
    require_count(quantity, "quantity", 1, 1000000)
    pool = pool_row(db, int(programme["id"]), item_code)
    on = v.parse_date(moved_on, "moved on")
    if kind == "collect_soiled":
        if quantity > int(pool["soiled_awaiting"]):
            raise ValidationError(
                f"collecting {quantity} exceeds the {pool['soiled_awaiting']} soiled awaiting"
            )
        statement = (
            "UPDATE towel_pool_items SET soiled_awaiting = soiled_awaiting - ?,"
            " in_laundry = in_laundry + ? WHERE id = ?"
        )
    elif kind == "deliver_washed":
        if quantity > int(pool["in_laundry"]):
            raise ValidationError(
                f"delivering {quantity} washed exceeds the {pool['in_laundry']} in laundry"
            )
        statement = (
            "UPDATE towel_pool_items SET in_laundry = in_laundry - ?,"
            " clean_on_hand = clean_on_hand + ? WHERE id = ?"
        )
    else:
        # New pieces grow the allocation; the growth is the record.
        statement = (
            "UPDATE towel_pool_items SET allocated_qty = allocated_qty + ?,"
            " clean_on_hand = clean_on_hand + ? WHERE id = ?"
        )
    db.execute(statement, (quantity, quantity, pool["id"]))
    cursor = db.execute(
        "INSERT INTO towel_replenishments (programme_id, item_id, kind, quantity,"
        " moved_on, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (programme["id"], pool["item_id"], kind, quantity, on.isoformat(), actor, utc_now()),
    )
    db.audit(
        actor,
        "towel_programme.replenish",
        "towel_programme",
        int(programme["id"]),
        {"code": programme_code, "item": item_code, "kind": kind, "quantity": quantity},
    )
    row = db.query_one("SELECT * FROM towel_replenishments WHERE id = ?", (cursor.lastrowid,))
    return row if row is not None else {}
