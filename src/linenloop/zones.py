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

from typing import Any

from linenloop import geo
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.plants import get_plant
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, list_coded
from linenloop.sites import get_site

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
    db.execute("UPDATE zones SET status = ? WHERE id = ?", (status, zone["id"]))
    db.audit(
        actor,
        "zone.status",
        "zone",
        int(zone["id"]),
        {"code": code, "from": zone["status"], "to": status},
    )
    return get_zone(db, code)


def zone_for_distance(db: Database, plant_code: str, distance_km_milli: int) -> Row | None:
    """The active band of a plant containing a distance, or None."""
    v.require_int(distance_km_milli, "distance km milli", 0, 40_000_000)
    plant = get_plant(db, plant_code)
    return db.query_one(
        "SELECT z.*, p.code AS plant_code FROM zones z"
        " JOIN plants p ON p.id = z.plant_id"
        " WHERE z.plant_id = ? AND z.status = 'active'"
        " AND z.min_km_milli <= ? AND ? < z.max_km_milli",
        (plant["id"], distance_km_milli, distance_km_milli),
    )


def quote_delivery(
    db: Database, plant_code: str, distance_km_milli: int, order_cents: int = 0
) -> dict[str, Any]:
    """Fee and minimum-order check for one drop at a distance."""
    v.require_int(order_cents, "order value", 0, 1_000_000_000)
    zone = zone_for_distance(db, plant_code, distance_km_milli)
    if zone is None:
        return {
            "plant_code": plant_code,
            "distance_km_milli": distance_km_milli,
            "zone_code": None,
            "delivery_fee_cents": None,
            "min_order_cents": None,
            "meets_minimum": False,
            "shortfall_cents": None,
        }
    min_order = int(zone["min_order_cents"])
    return {
        "plant_code": plant_code,
        "distance_km_milli": distance_km_milli,
        "zone_code": zone["code"],
        "delivery_fee_cents": int(zone["delivery_fee_cents"]),
        "min_order_cents": min_order,
        "meets_minimum": order_cents >= min_order,
        "shortfall_cents": max(0, min_order - order_cents),
    }


def _site_plant(db: Database, site: Row, plant_code: str | None) -> Row | None:
    """Resolve which plant serves a site for classification.

    An explicit plant wins. Otherwise the plant of the site's active
    contract (the operational truth), else the nearest plant that has
    coordinates. ``None`` means no plant can be named at all.
    """
    if plant_code is not None:
        return get_plant(db, plant_code)
    contracted = db.query_one(
        "SELECT p.* FROM contracts c JOIN plants p ON p.id = c.plant_id"
        " WHERE c.site_id = ? AND c.status = 'active'"
        " ORDER BY c.starts_on DESC, c.id DESC LIMIT 1",
        (site["id"],),
    )
    if contracted is not None:
        return contracted
    if site["latitude"] is None:
        return None
    plants = db.query(
        "SELECT * FROM plants WHERE latitude IS NOT NULL AND status = 'active' ORDER BY code"
    )
    if not plants:
        return None
    return min(
        plants,
        key=lambda plant: geo.haversine_km_milli(
            float(plant["latitude"]),
            float(plant["longitude"]),
            float(site["latitude"]),
            float(site["longitude"]),
        ),
    )


def classify_site(
    db: Database, customer_code: str, site_code: str, plant_code: str | None = None
) -> dict[str, Any]:
    """Classify one site into its plant's distance band.

    Unclassifiable sites return ``classified: False`` with a named
    reason instead of raising: a coverage sweep over every site must
    report the gaps, not die on the first site without coordinates.
    """
    site = get_site(db, customer_code, site_code)
    base: dict[str, Any] = {
        "customer_code": customer_code,
        "site_code": site_code,
        "classified": False,
        "reason": "",
        "plant_code": None,
        "distance_km_milli": None,
        "zone_code": None,
        "delivery_fee_cents": None,
        "min_order_cents": None,
    }
    if site["latitude"] is None or site["longitude"] is None:
        return {**base, "reason": "site_no_coordinates"}
    plant = _site_plant(db, site, plant_code)
    if plant is None:
        return {**base, "reason": "no_plant"}
    base["plant_code"] = plant["code"]
    if plant["latitude"] is None or plant["longitude"] is None:
        return {**base, "reason": "plant_no_coordinates"}
    distance = geo.haversine_km_milli(
        float(plant["latitude"]),
        float(plant["longitude"]),
        float(site["latitude"]),
        float(site["longitude"]),
    )
    base["distance_km_milli"] = distance
    zone = zone_for_distance(db, str(plant["code"]), distance)
    if zone is None:
        return {**base, "reason": "outside_bands"}
    return {
        **base,
        "classified": True,
        "zone_code": zone["code"],
        "delivery_fee_cents": int(zone["delivery_fee_cents"]),
        "min_order_cents": int(zone["min_order_cents"]),
    }


def sites_without_coordinates(db: Database, limit: int = 500) -> list[Row]:
    """Active sites that cannot be zoned or routed by distance."""
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT cu.code AS customer_code, s.code AS site_code, s.name AS site_name"
        " FROM customer_sites s JOIN customers cu ON cu.id = s.customer_id"
        " WHERE s.latitude IS NULL AND s.status = 'active'"
        " ORDER BY cu.code, s.code LIMIT ?",
        (limit,),
    )


def classify_all_sites(db: Database, plant_code: str | None = None) -> dict[str, Any]:
    """Classify every active site, counting the unclassifiable by reason."""
    sites = db.query(
        "SELECT cu.code AS customer_code, s.code AS site_code FROM customer_sites s"
        " JOIN customers cu ON cu.id = s.customer_id WHERE s.status = 'active'"
        " ORDER BY cu.code, s.code"
    )
    rows = [
        classify_site(db, str(site["customer_code"]), str(site["site_code"]), plant_code)
        for site in sites
    ]
    reasons: dict[str, int] = {}
    for row in rows:
        if not row["classified"]:
            reasons[str(row["reason"])] = reasons.get(str(row["reason"]), 0) + 1
    return {
        "sites": rows,
        "classified": sum(1 for row in rows if row["classified"]),
        "unclassified": sum(1 for row in rows if not row["classified"]),
        "unclassified_reasons": reasons,
    }


def zone_revenue_report(db: Database, period_start: str, period_end: str) -> dict[str, Any]:
    """Notional delivery-fee revenue by zone for a period.

    Each non-cancelled delivery is priced at its site's band fee as
    classified today; this is the fee the zone model implies, not a
    sum of invoiced charges, and it is labelled that way so nobody
    reconciles it against the ledger. Deliveries that cannot be
    classified are counted by reason, never dropped silently.
    """
    start, end = v.parse_period(period_start, period_end)
    deliveries = db.query(
        "SELECT d.code AS delivery_code, cu.code AS customer_code,"
        " s.code AS site_code, COALESCE(dp.code, cp.code) AS plant_code"
        " FROM deliveries d JOIN contracts c ON c.id = d.contract_id"
        " JOIN customers cu ON cu.id = c.customer_id"
        " LEFT JOIN customer_sites s ON s.id = c.site_id"
        " LEFT JOIN plants dp ON dp.id = d.plant_id"
        " LEFT JOIN plants cp ON cp.id = c.plant_id"
        " WHERE d.scheduled_on BETWEEN ? AND ? AND d.status <> 'cancelled'"
        " ORDER BY d.scheduled_on, d.code",
        (start.isoformat(), end.isoformat()),
    )
    by_zone: dict[str, dict[str, Any]] = {}
    reasons: dict[str, int] = {}
    for delivery in deliveries:
        if delivery["site_code"] is None:
            reasons["no_site"] = reasons.get("no_site", 0) + 1
            continue
        plant_code = delivery["plant_code"]
        result = classify_site(
            db,
            str(delivery["customer_code"]),
            str(delivery["site_code"]),
            str(plant_code) if plant_code else None,
        )
        if not result["classified"]:
            reason = str(result["reason"])
            reasons[reason] = reasons.get(reason, 0) + 1
            continue
        zone_code = str(result["zone_code"])
        entry = by_zone.setdefault(
            zone_code,
            {
                "zone_code": zone_code,
                "plant_code": result["plant_code"],
                "deliveries": 0,
                "fee_cents_each": int(result["delivery_fee_cents"]),
                "revenue_cents": 0,
            },
        )
        entry["deliveries"] += 1
        entry["revenue_cents"] += int(result["delivery_fee_cents"])
    rows = [by_zone[code] for code in sorted(by_zone)]
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "zones": rows,
        "deliveries": len(deliveries),
        "classified_deliveries": sum(int(row["deliveries"]) for row in rows),
        "unclassified_deliveries": sum(reasons.values()),
        "unclassified_reasons": reasons,
        "revenue_cents": sum(int(row["revenue_cents"]) for row in rows),
    }


def require_zone(db: Database, code: str) -> Row:
    """A zone that exists, for carrier rates scoped to it."""
    zone = get_zone(db, code)
    if zone["status"] == "retired":
        raise StateError(f"zone {code} is retired")
    return zone
