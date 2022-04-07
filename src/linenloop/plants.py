"""Plants: the laundry sites stock physically sits in.

Before multi-plant support every ``plant``/``wash``/``repair`` pool was one
global bucket. Balances now carry a ``plant_id`` dimension; ``0`` is the
unassigned legacy pool so single-plant databases keep working untouched,
and naming a plant moves stock into that plant's own pools. A plant can be
paused (no new work, stock stays) or closed (terminal, only once empty).
Exactly one plant may be the default that new contracts and wash batches
fall back to when none is named.
"""

from __future__ import annotations

from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.validation import (
    optional_text,
    require_choice,
    require_code,
    require_coordinate,
    require_int,
    require_text,
)

PLANT_STATUSES = ("active", "paused", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "closed"),
    "paused": ("active", "closed"),
    "closed": (),
}
# Pools that live inside a plant building, as opposed to customer sites
# or the retired write-off pool which belong to no plant.
PLANT_LOCATIONS = ("plant", "wash", "repair", "transit")


def add_plant(
    db: Database,
    actor: str,
    code: str,
    name: str,
    address: str = "",
    latitude: float | None = None,
    longitude: float | None = None,
    daily_capacity_grams: int = 0,
    make_default: bool = False,
) -> Row:
    actor = require_actor(actor)
    code = require_code(code, "plant code")
    if (latitude is None) != (longitude is None):
        raise StateError("latitude and longitude must be given together")
    if latitude is not None and longitude is not None:
        require_coordinate(latitude, "latitude", -90.0, 90.0)
        require_coordinate(longitude, "longitude", -180.0, 180.0)
    require_int(daily_capacity_grams, "daily capacity grams", 0, 1000000000)
    with db.write():
        if db.query_one("SELECT id FROM plants WHERE code = ?", (code,)):
            raise ConflictError(f"plant code already exists: {code}")
        first = db.query_one("SELECT COUNT(*) AS n FROM plants")
        # The first plant is the default by construction: a one-plant
        # operator should never have to name it. Later plants opt in.
        is_default = 1 if make_default or (first and int(first["n"]) == 0) else 0
        if is_default:
            db.execute("UPDATE plants SET is_default = 0 WHERE is_default = 1")
        cursor = db.execute(
            "INSERT INTO plants (code, name, address, latitude, longitude,"
            " daily_capacity_grams, is_default, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                require_text(name, "name"),
                optional_text(address, "address"),
                latitude,
                longitude,
                daily_capacity_grams,
                is_default,
                utc_now(),
            ),
        )
        plant_id = int(cursor.lastrowid or 0)
        db.audit(actor, "plant.add", "plant", plant_id, {"code": code, "default": bool(is_default)})
    return get_plant(db, code)


def get_plant(db: Database, code: str) -> Row:
    row = db.query_one("SELECT * FROM plants WHERE code = ?", (require_code(code, "plant code"),))
    if row is None:
        raise NotFoundError(f"no such plant: {code}")
    return row


def plant_by_id(db: Database, plant_id: int) -> Row | None:
    if plant_id == 0:
        return None
    return db.query_one("SELECT * FROM plants WHERE id = ?", (plant_id,))


def default_plant(db: Database) -> Row | None:
    return db.query_one("SELECT * FROM plants WHERE is_default = 1 AND status != 'closed'")


def require_active_plant(db: Database, code: str) -> Row:
    plant = get_plant(db, code)
    if plant["status"] != "active":
        raise StateError(f"plant {code} is {plant['status']}; new work needs an active plant")
    return plant


def resolve_plant_id(db: Database, code: str | None, *, required_active: bool = True) -> int:
    """Plant id for ``code``; ``None`` is the unassigned legacy pool (0)."""
    if code is None:
        return 0
    plant = require_active_plant(db, code) if required_active else get_plant(db, code)
    return int(plant["id"])


def list_plants(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = require_choice(status, PLANT_STATUSES, "status")
    return db.query(
        "SELECT p.*, COALESCE(SUM(b.quantity), 0) AS stock_pieces FROM plants p"
        " LEFT JOIN stock_balances b ON b.plant_id = p.id"
        " WHERE (? IS NULL OR p.status = ?) GROUP BY p.id ORDER BY p.code LIMIT ?",
        (status, status, limit),
    )


def set_plant_status(db: Database, actor: str, code: str, status: str) -> Row:
    actor = require_actor(actor)
    status = require_choice(status, PLANT_STATUSES, "status")
    with db.write():
        plant = get_plant(db, code)
        current = str(plant["status"])
        if status == current:
            raise StateError(f"plant {code} is already {status}")
        if status not in _TRANSITIONS[current]:
            raise StateError(f"plant {code} cannot move from {current} to {status}")
        if status == "closed":
            held = db.query_one(
                "SELECT COALESCE(SUM(quantity), 0) AS n FROM stock_balances WHERE plant_id = ?",
                (plant["id"],),
            )
            if held and int(held["n"]) > 0:
                raise ConflictError(
                    f"plant {code} still holds {held['n']} piece(s);"
                    " transfer or retire them before closing"
                )
            open_work = _open_work(db, int(plant["id"]))
            if open_work:
                raise ConflictError(f"plant {code} has open work: {', '.join(open_work)}")
            db.execute("UPDATE plants SET is_default = 0 WHERE id = ?", (plant["id"],))
        db.execute("UPDATE plants SET status = ? WHERE id = ?", (status, plant["id"]))
        db.audit(actor, "plant.status", "plant", int(plant["id"]), {"from": current, "to": status})
    return get_plant(db, code)


def _open_work(db: Database, plant_id: int) -> list[str]:
    """Unfinished batches/contracts pinned to a plant, for close checks."""
    found: list[str] = []
    for label, sql in (
        (
            "wash batches",
            "SELECT COUNT(*) AS n FROM wash_batches WHERE plant_id = ?"
            " AND status NOT IN ('done', 'failed')",
        ),
        (
            "open transfers",
            "SELECT COUNT(*) AS n FROM transfers"
            " WHERE (from_plant_id = ? OR to_plant_id = ?)"
            " AND status IN ('planned', 'in_transit', 'partially_received')",
        ),
        (
            "open repair orders",
            "SELECT COUNT(*) AS n FROM repair_orders WHERE plant_id = ?"
            " AND status IN ('open', 'inspecting', 'in_repair')",
        ),
        (
            "active contracts",
            "SELECT COUNT(*) AS n FROM contracts WHERE plant_id = ? AND status = 'active'",
        ),
    ):
        row = db.query_one(sql, (plant_id,) * sql.count("?"))
        if row and int(row["n"]) > 0:
            found.append(f"{row['n']} {label}")
    return found


def set_default_plant(db: Database, actor: str, code: str) -> Row:
    actor = require_actor(actor)
    with db.write():
        plant = require_active_plant(db, code)
        db.execute("UPDATE plants SET is_default = 0 WHERE is_default = 1")
        db.execute("UPDATE plants SET is_default = 1 WHERE id = ?", (plant["id"],))
        db.audit(actor, "plant.default", "plant", int(plant["id"]), {"code": code})
    return get_plant(db, code)


def plant_stock(db: Database, plant_code: str | None = None) -> list[Row]:
    """Per-plant pool totals; the unassigned legacy pool shows as ``-``."""
    return db.query(
        "SELECT COALESCE(p.code, '-') AS plant_code, b.location,"
        " COALESCE(SUM(b.quantity), 0) AS pieces,"
        " COALESCE(SUM(b.quantity * i.weight_grams), 0) AS weight_grams,"
        " COUNT(DISTINCT b.item_id) AS items"
        " FROM stock_balances b JOIN items i ON i.id = b.item_id"
        " LEFT JOIN plants p ON p.id = b.plant_id"
        " WHERE (? IS NULL OR p.code = ?) AND b.quantity != 0"
        " GROUP BY b.plant_id, b.location ORDER BY plant_code, b.location",
        (plant_code, plant_code),
    )


def plant_item_stock(db: Database, plant_code: str) -> list[Row]:
    """Item-level pools inside one plant, for transfer planning."""
    plant = get_plant(db, plant_code)
    return db.query(
        "SELECT i.code AS item_code, b.location, b.quantity FROM stock_balances b"
        " JOIN items i ON i.id = b.item_id"
        " WHERE b.plant_id = ? AND b.quantity != 0 ORDER BY i.code, b.location",
        (plant["id"],),
    )
