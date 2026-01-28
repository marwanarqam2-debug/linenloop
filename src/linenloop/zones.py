"""Delivery zones: distance bands from a plant, with a fee per band.

Bands are half-open, ``[min_km_milli, max_km_milli)``, so adjacent
bands share an edge without overlapping or leaving a gap: 0-10km and
10-25km classify a site at exactly 10.000km into the outer band.
Overlap between active bands of one plant is refused at write time,
because a site in two bands has two fees and the invoice would pick
whichever query ran first. Distances are straight-line (see
:mod:`linenloop.geo`); the fee is a pricing construct, not a claim
about road miles driven.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.plants import get_plant
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_coded,
    record_status_change,
)
from linenloop.zone_classification import (
    classify_all_sites,
    classify_site,
    quote_delivery,
    sites_without_coordinates,
    zone_for_distance,
    zone_revenue_report,
)

__all__ = [
    "ZONE_STATUSES",
    "add_zone",
    "classify_all_sites",
    "classify_site",
    "get_zone",
    "list_zones",
    "quote_delivery",
    "require_zone",
    "set_zone_status",
    "sites_without_coordinates",
    "zone_for_distance",
    "zone_revenue_report",
]

ZONE_STATUSES = ("active", "paused", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "retired"),
    "paused": ("active", "retired"),
    "retired": (),
}


def _check_overlap(
    db: Database, plant_id: int, min_km_milli: int, max_km_milli: int, exclude_id: int = 0
) -> None:
    clash = db.query_one(
        "SELECT code, min_km_milli, max_km_milli FROM zones"
        " WHERE plant_id = ? AND status = 'active' AND id <> ?"
        " AND min_km_milli < ? AND ? < max_km_milli ORDER BY min_km_milli LIMIT 1",
        (plant_id, exclude_id, max_km_milli, min_km_milli),
    )
    if clash is not None:
        raise ConflictError(
            f"band {min_km_milli}-{max_km_milli} milli-km overlaps active zone"
            f" {clash['code']} ({clash['min_km_milli']}-{clash['max_km_milli']})"
            " for this plant"
        )


@mutation
def add_zone(
    db: Database,
    actor: str,
    code: str,
    name: str,
    plant_code: str,
    min_km_milli: int,
    max_km_milli: int,
    delivery_fee_cents: int,
    min_order_cents: int = 0,
) -> Row:
    code = v.require_code(code, "zone code")
    v.require_int(min_km_milli, "min km milli", 0, 10_000_000)
    v.require_int(max_km_milli, "max km milli", 1, 10_000_000)
    if max_km_milli <= min_km_milli:
        raise ValidationError("zone max km must be greater than min km")
    v.require_int(delivery_fee_cents, "delivery fee", 0, 10_000_000)
    v.require_int(min_order_cents, "minimum order", 0, 100_000_000)
    ensure_new_code(db, "zones", code, "zone")
    plant = get_plant(db, plant_code)
    _check_overlap(db, int(plant["id"]), min_km_milli, max_km_milli)
    cursor = db.execute(
        "INSERT INTO zones (code, name, plant_id, min_km_milli, max_km_milli,"
        " delivery_fee_cents, min_order_cents, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            plant["id"],
            min_km_milli,
            max_km_milli,
            delivery_fee_cents,
            min_order_cents,
            utc_now(),
        ),
    )
    zone_id = int(cursor.lastrowid or 0)
    db.audit(actor, "zone.add", "zone", zone_id, {"code": code, "plant": plant_code})
    return get_zone(db, code)


def get_zone(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT z.*, p.code AS plant_code FROM zones z"
        " JOIN plants p ON p.id = z.plant_id WHERE z.code = ?",
        code,
        "zone",
        "zone code",
    )


def list_zones(
    db: Database, plant_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, ZONE_STATUSES)
    rows = list_coded(db, "zones", limit, ("status", status))
    result = [get_zone(db, str(row["code"])) for row in rows]
    if plant_code is not None:
        get_plant(db, plant_code)
        result = [row for row in result if row["plant_code"] == plant_code]
    result.sort(key=lambda row: (str(row["plant_code"]), int(row["min_km_milli"])))
    return result


@mutation
def set_zone_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, ZONE_STATUSES, "status")
    zone = get_zone(db, code)
    check_transition(str(zone["status"]), status, _TRANSITIONS, "zone", code)
    if status == "active":
        # A band paused while a neighbour was redrawn may no longer
        # fit; reactivating re-checks rather than trusting history.
        _check_overlap(
            db,
            int(zone["plant_id"]),
            int(zone["min_km_milli"]),
            int(zone["max_km_milli"]),
            exclude_id=int(zone["id"]),
        )
    record_status_change(db, actor, "zones", "zone", code, zone, status)
    return get_zone(db, code)


def require_zone(db: Database, code: str) -> Row:
    """A zone that exists, for carrier rates scoped to it."""
    zone = get_zone(db, code)
    if zone["status"] == "retired":
        raise StateError(f"zone {code} is retired")
    return zone
