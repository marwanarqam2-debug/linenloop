"""Trolley and cage fleet: the packaging linen actually travels in.

Each trolley, cage, pallet box or roll container is a tracked
asset with a home plant, capacities, purchase cost and useful
life. Its location is exactly one of plant / customer / vehicle /
supplier (or unknown, only when lost), and every move is a
movement row, so "where are our cages" is a query, not a hunt.
Loss is declared with a reason, recovery puts the asset back at a
named plant in a stated condition, and write-off (or retirement)
charges the straight-line book value in integer cents.
"""

from __future__ import annotations

from datetime import date

from linenloop import supply_common as sc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import ensure_new_code, fetch_by_code, list_select

KINDS = ("trolley", "cage", "pallet_box", "roll_container")
STATUSES = (
    "available",
    "at_customer",
    "in_transit",
    "at_supplier",
    "maintenance",
    "lost",
    "retired",
)
CONDITIONS = ("good", "worn", "damaged")
LOCATION_KINDS = ("plant", "customer", "vehicle", "supplier")

_SELECT = (
    "SELECT t.*, hp.code AS home_plant_code, lp.code AS location_plant_code,"
    " lc.code AS location_customer_code, lv.code AS location_vehicle_code,"
    " ls.code AS location_supplier_code FROM trolleys t"
    " JOIN plants hp ON hp.id = t.home_plant_id"
    " LEFT JOIN plants lp ON lp.id = t.location_plant_id"
    " LEFT JOIN customers lc ON lc.id = t.location_customer_id"
    " LEFT JOIN vehicles lv ON lv.id = t.location_vehicle_id"
    " LEFT JOIN suppliers ls ON ls.id = t.location_supplier_id"
)


def book_value_cents(trolley: Row, as_of: date) -> int:
    """Straight-line book value: cost less elapsed whole months of life."""
    acquired = date.fromisoformat(str(trolley["acquired_on"]))
    months = (as_of.year - acquired.year) * 12 + (as_of.month - acquired.month)
    if as_of.day < acquired.day:
        months -= 1
    months = max(0, months)
    life = int(trolley["useful_life_months"])
    remaining = max(0, life - months)
    return int(trolley["purchase_cost_cents"]) * remaining // life


def get_trolley(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_SELECT} WHERE t.code = ?", code, "trolley", "trolley code")


def list_trolleys(
    db: Database,
    status: str | None = None,
    kind: str | None = None,
    customer_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, STATUSES)
    if kind is not None:
        kind = v.require_choice(kind, KINDS, "kind")
    if customer_code is not None:
        sc.customer_ref(db, customer_code, active=False)
    return list_select(
        db,
        _SELECT,
        "t.code",
        limit,
        ("t.status", status),
        ("t.kind", kind),
        ("lc.code", customer_code),
    )


@mutation
def add_trolley(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    home_plant_code: str,
    name: str,
    capacity_pieces: int,
    capacity_grams: int,
    purchase_cost_cents: int,
    acquired_on: str,
    useful_life_months: int,
    service_interval_days: int,
) -> Row:
    code = v.require_code(code, "trolley code")
    kind = v.require_choice(kind, KINDS, "kind")
    plant = sc.plant_ref(db, home_plant_code)
    acquired = v.parse_date(acquired_on, "acquired on")
    ensure_new_code(db, "trolleys", code, "trolley")
    cursor = db.execute(
        "INSERT INTO trolleys (code, kind, home_plant_id, name, capacity_pieces,"
        " capacity_grams, purchase_cost_cents, acquired_on, useful_life_months,"
        " service_interval_days, last_service_on, location_plant_id, last_seen_at,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            kind,
            plant["id"],
            v.require_text(name, "name"),
            sc.require_quantity(capacity_pieces, "capacity pieces", 1, 100000),
            sc.require_quantity(capacity_grams, "capacity grams", 1, 100_000_000),
            sc.require_cents(purchase_cost_cents, "purchase cost cents"),
            acquired.isoformat(),
            sc.require_quantity(useful_life_months, "useful life months", 1, 600),
            sc.require_quantity(service_interval_days, "service interval days", 1, 3650),
            acquired.isoformat(),
            plant["id"],
            f"{acquired.isoformat()}T00:00:00",
            utc_now(),
        ),
    )
    trolley_id = int(cursor.lastrowid or 0)
    db.execute(
        "INSERT INTO trolley_movements (trolley_id, from_kind, to_kind, to_ref,"
        " moved_at, actor, note) VALUES (?, 'acquired', 'plant', ?, ?, ?, '')",
        (trolley_id, home_plant_code, f"{acquired.isoformat()}T00:00:00", actor),
    )
    db.audit(actor, "trolley.add", "trolley", trolley_id, {"code": code, "kind": kind})
    return get_trolley(db, code)


def _location_ref(
    db: Database,
    kind: str,
    plant_code: str | None,
    customer_code: str | None,
    vehicle_code: str | None,
    supplier_code: str | None,
) -> tuple[str, dict[str, int | None]]:
    kind = sc.exactly_one_ref(
        kind,
        {
            "plant": plant_code,
            "customer": customer_code,
            "vehicle": vehicle_code,
            "supplier": supplier_code,
        },
        LOCATION_KINDS,
        "location kind",
    )
    refs: dict[str, int | None] = {
        "plant": None,
        "customer": None,
        "vehicle": None,
        "supplier": None,
    }
    if plant_code:
        refs["plant"] = int(sc.plant_ref(db, plant_code)["id"])
    if customer_code:
        refs["customer"] = int(sc.customer_ref(db, customer_code)["id"])
    if vehicle_code:
        refs["vehicle"] = int(sc.vehicle_ref(db, vehicle_code)["id"])
    if supplier_code:
        refs["supplier"] = int(sc.supplier_ref(db, supplier_code, active=False)["id"])
    return kind, refs


_STATUS_FOR = {
    "plant": "available",
    "customer": "at_customer",
    "vehicle": "in_transit",
    "supplier": "at_supplier",
}


@mutation
def move_trolley(
    db: Database,
    actor: str,
    code: str,
    to_kind: str,
    at: str,
    load_pieces: int,
    load_grams: int,
    plant_code: str | None = None,
    customer_code: str | None = None,
    vehicle_code: str | None = None,
    supplier_code: str | None = None,
    note: str = "",
) -> Row:
    trolley = get_trolley(db, code)
    if trolley["status"] in ("maintenance", "lost", "retired"):
        raise StateError(f"trolley {code} is {trolley['status']}; it cannot move")
    kind, refs = _location_ref(db, to_kind, plant_code, customer_code, vehicle_code, supplier_code)
    if trolley["condition"] == "damaged" and kind != "plant":
        raise ConflictError(
            f"trolley {code} is damaged; it moves to a plant for repair, nowhere else"
        )
    load_pieces = sc.require_quantity(load_pieces, "load pieces", 0, 100000)
    load_grams = sc.require_quantity(load_grams, "load grams", 0, 100_000_000)
    if load_pieces > int(trolley["capacity_pieces"]):
        raise ConflictError(
            f"{load_pieces} pieces exceed trolley {code} capacity {trolley['capacity_pieces']}"
        )
    if load_grams > int(trolley["capacity_grams"]):
        raise ConflictError(
            f"{load_grams} grams exceed trolley {code} capacity {trolley['capacity_grams']}"
        )
    moment = sc.parse_moment(at, "at")
    last_seen = sc.parse_moment(str(trolley["last_seen_at"]), "last seen at")
    if moment < last_seen:
        raise ConflictError("a move cannot precede the trolley's last sighting")
    to_ref = plant_code or customer_code or vehicle_code or supplier_code or ""
    from_ref = (
        trolley["location_plant_code"]
        or trolley["location_customer_code"]
        or trolley["location_vehicle_code"]
        or trolley["location_supplier_code"]
        or ""
    )
    db.execute(
        "INSERT INTO trolley_movements (trolley_id, from_kind, from_ref, to_kind,"
        " to_ref, load_pieces, load_grams, moved_at, actor, note)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            trolley["id"],
            trolley["location_kind"],
            from_ref,
            kind,
            to_ref,
            load_pieces,
            load_grams,
            sc.format_moment(moment),
            actor,
            v.optional_text(note, "note"),
        ),
    )
    db.execute(
        "UPDATE trolleys SET status = ?, location_kind = ?, location_plant_id = ?,"
        " location_customer_id = ?, location_vehicle_id = ?,"
        " location_supplier_id = ?, last_seen_at = ? WHERE id = ?",
        (
            _STATUS_FOR[kind],
            kind,
            refs["plant"],
            refs["customer"],
            refs["vehicle"],
            refs["supplier"],
            sc.format_moment(moment),
            trolley["id"],
        ),
    )
    db.audit(
        actor,
        "trolley.move",
        "trolley",
        int(trolley["id"]),
        {"code": code, "to_kind": kind, "to_ref": to_ref},
    )
    return get_trolley(db, code)


def list_movements(db: Database, code: str, limit: int = 500) -> list[Row]:
    trolley = get_trolley(db, code)
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT * FROM trolley_movements WHERE trolley_id = ? ORDER BY id LIMIT ?",
        (trolley["id"], limit),
    )
