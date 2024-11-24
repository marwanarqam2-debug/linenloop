"""Ship linen programmes: one stated set composition per vessel class.

A programme says what a made-up berth contains for a class of ship:
pieces per berth, crew pieces per crew member, par sets held aboard,
change interval, and the unit and replacement prices every later
charge snapshots. Item lines itemise the berth set (sheets, towels,
duvets); their pieces must sum to no more than the stated pieces
per berth while building, and exactly to it before a turnaround may
plan against the programme, so a half-itemised set cannot silently
shrink a requirement. One active programme per vessel class: two
competing definitions of a cruise set would make every requirement
figure ambiguous.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.maritime_common import (
    ITEM_KINDS,
    VESSEL_CLASSES,
    audit,
    change_status,
    create_row,
    get_row,
    insert_child,
    list_rows,
    ratio_bps,
    require_cents,
    require_count,
    stamp,
)
from linenloop.maritime_vessels import get_vessel

_SELECT = "SELECT x.* FROM maritime_ship_programmes x"
STATUSES = ("active", "retired")
_TRANSITIONS = {"active": ("retired",), "retired": ()}


@mutation
def add_ship_programme(
    db: Database,
    actor: str,
    code: str,
    name: str,
    vessel_class: str,
    pieces_per_berth: int,
    crew_pieces_per_crew: int,
    par_sets: int,
    change_interval_days: int,
    unit_price_cents: int,
    replacement_cents: int,
) -> Row:
    """Create the active programme for a vessel class."""
    code = v.require_code(code, "ship programme code")
    vessel_class = v.require_choice(vessel_class, VESSEL_CLASSES, "vessel class")
    unit_price = require_cents(unit_price_cents, "unit price", minimum=1)
    replacement = require_cents(replacement_cents, "replacement price", minimum=1)
    if replacement < unit_price:
        raise ValidationError("replacement price must not be below the unit price")
    existing = db.query_one(
        "SELECT code FROM maritime_ship_programmes WHERE vessel_class = ? AND status = 'active'",
        (vessel_class,),
    )
    if existing:
        raise ConflictError(
            f"vessel class {vessel_class} already has active programme "
            f"{existing['code']}; retire it before defining another"
        )
    create_row(
        db,
        actor,
        "maritime_ship_programmes",
        "maritime_ship_programme",
        "ship programme",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "vessel_class": vessel_class,
            "pieces_per_berth": require_count(pieces_per_berth, "pieces per berth", 1, 200),
            "crew_pieces_per_crew": require_count(
                crew_pieces_per_crew, "crew pieces per crew", 0, 200
            ),
            "par_sets": require_count(par_sets, "par sets", 1),
            "change_interval_days": require_count(
                change_interval_days, "change interval days", 1, 90
            ),
            "unit_price_cents": unit_price,
            "replacement_cents": replacement,
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "vessel_class": vessel_class},
    )
    return get_ship_programme(db, code)


def get_ship_programme(db: Database, code: str) -> Row:
    return get_row(db, _SELECT, code, "ship programme")


def programme_lines(db: Database, programme_code: str) -> list[Row]:
    programme = get_ship_programme(db, programme_code)
    return db.query(
        "SELECT * FROM maritime_ship_programme_lines WHERE programme_id = ? ORDER BY item_kind",
        (programme["id"],),
    )


def programme_detail(db: Database, code: str, vessel_code: str | None = None) -> Row:
    """A programme with its item lines and, optionally, a vessel requirement."""
    programme = get_ship_programme(db, code)
    lines = programme_lines(db, code)
    itemised = sum(int(line["pieces_per_set"]) for line in lines)
    programme["lines"] = lines
    programme["itemised_pieces_per_set"] = itemised
    programme["unitemised_pieces_per_set"] = int(programme["pieces_per_berth"]) - itemised
    programme["set_weight_grams"] = sum(
        int(line["pieces_per_set"]) * int(line["weight_grams"]) for line in lines
    )
    if vessel_code:
        programme["requirement"] = programme_requirement(db, code, vessel_code)
    return programme


def list_ship_programmes(
    db: Database,
    code: str | None = None,
    vessel: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> Row | list[Row]:
    if code:
        return programme_detail(db, code, vessel)
    cleaned = v.check_listing(limit, status, STATUSES)
    return list_rows(db, _SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def add_programme_line(
    db: Database,
    actor: str,
    programme_code: str,
    item_kind: str,
    pieces_per_set: int,
    weight_grams: int,
) -> Row:
    """Itemise one component of the berth set."""
    programme = get_ship_programme(db, programme_code)
    if programme["status"] != "active":
        raise StateError(f"ship programme {programme_code} is retired")
    item_kind = v.require_choice(item_kind, ITEM_KINDS, "item kind")
    pieces = require_count(pieces_per_set, "pieces per set", 1, 200)
    lines = programme_lines(db, programme_code)
    if any(line["item_kind"] == item_kind for line in lines):
        raise ConflictError(f"programme {programme_code} already itemises {item_kind}")
    itemised = sum(int(line["pieces_per_set"]) for line in lines) + pieces
    if itemised > int(programme["pieces_per_berth"]):
        raise ValidationError(
            f"itemised pieces ({itemised}) would exceed pieces per berth "
            f"({programme['pieces_per_berth']})"
        )
    insert_child(
        db,
        "maritime_ship_programme_lines",
        {
            "programme_id": programme["id"],
            "item_kind": item_kind,
            "pieces_per_set": pieces,
            "weight_grams": require_count(weight_grams, "weight grams", 1),
        },
    )
    audit(
        db,
        actor,
        "maritime_ship_programme.line_add",
        "maritime_ship_programme",
        int(programme["id"]),
        {"code": programme_code, "item_kind": item_kind, "pieces_per_set": pieces},
    )
    return programme_detail(db, programme_code)


@mutation
def set_ship_programme_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Retire a programme; live turnarounds keep their snapshot."""
    programme = get_ship_programme(db, code)
    target = v.require_choice(status, STATUSES, "status")
    if target == "retired":
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM maritime_turnarounds WHERE programme_id = ?"
            " AND status IN ('planned', 'ready', 'in_progress')",
            (programme["id"],),
        )
        if live and int(live["n"]) > 0:
            raise ConflictError(f"programme {code} still holds {live['n']} live turnaround(s)")
    change_status(
        db,
        actor,
        "maritime_ship_programmes",
        "maritime_ship_programme",
        "ship programme",
        programme,
        code,
        target,
        _TRANSITIONS,
    )
    return get_ship_programme(db, code)


def require_programme_for_vessel(db: Database, programme_code: str, vessel: Row) -> Row:
    """An active programme whose class matches the vessel, fully itemised."""
    programme = get_ship_programme(db, programme_code)
    if programme["status"] != "active":
        raise StateError(f"ship programme {programme_code} is retired")
    if programme["vessel_class"] != vessel["vessel_class"]:
        raise ValidationError(
            f"programme {programme_code} is for {programme['vessel_class']} vessels, "
            f"not {vessel['vessel_class']} vessel {vessel['code']}"
        )
    lines = programme_lines(db, programme_code)
    if lines:
        itemised = sum(int(line["pieces_per_set"]) for line in lines)
        if itemised != int(programme["pieces_per_berth"]):
            raise ConflictError(
                f"programme {programme_code} itemises {itemised} of "
                f"{programme['pieces_per_berth']} pieces per berth; "
                "finish itemising before planning against it"
            )
    return programme


def programme_requirement(db: Database, programme_code: str, vessel_code: str) -> dict[str, object]:
    """Full-change requirement for one vessel under a programme.

    Berth pieces plus crew pieces, the par holding aboard stated in
    pieces, and whether par covers a full berth change. All counts
    are exact; the cover ratio is basis points of berths.
    """
    vessel = get_vessel(db, vessel_code)
    programme = require_programme_for_vessel(db, programme_code, vessel)
    berths, crew = int(vessel["berths"]), int(vessel["crew"])
    berth_pieces = berths * int(programme["pieces_per_berth"])
    crew_pieces = crew * int(programme["crew_pieces_per_crew"])
    par_pieces = int(programme["par_sets"]) * int(programme["pieces_per_berth"])
    return {
        "programme_code": programme_code,
        "vessel_code": vessel_code,
        "vessel_class": vessel["vessel_class"],
        "berths": berths,
        "crew": crew,
        "berth_pieces": berth_pieces,
        "crew_pieces": crew_pieces,
        "total_pieces": berth_pieces + crew_pieces,
        "par_sets": int(programme["par_sets"]),
        "par_pieces": par_pieces,
        "par_covers_berths": int(programme["par_sets"]) >= berths,
        "par_cover_bps": ratio_bps(int(programme["par_sets"]), berths),
        "change_interval_days": int(programme["change_interval_days"]),
        "full_change_charge_cents": (berth_pieces + crew_pieces)
        * int(programme["unit_price_cents"]),
    }


__all__ = [
    "STATUSES",
    "add_programme_line",
    "add_ship_programme",
    "get_ship_programme",
    "list_ship_programmes",
    "programme_detail",
    "programme_lines",
    "programme_requirement",
    "require_programme_for_vessel",
    "set_ship_programme_status",
]
