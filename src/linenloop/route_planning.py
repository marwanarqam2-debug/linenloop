"""Route ordering: nearest-neighbour optimisation over site coordinates.

Optimisation is deliberately simple and explainable: from the depot (or
the first stop when no depot is recorded), repeatedly visit the nearest
remaining stop by great-circle distance. It is not a travelling-salesman
solver and does not claim to be; it reliably beats an arbitrary order and
a dispatcher can see why each stop comes next. Stops without site
coordinates refuse optimisation loudly rather than being silently left
wherever they were.
"""

from __future__ import annotations

import math
from typing import Any

from linenloop.db import Database, require_actor
from linenloop.errors import StateError, ValidationError
from linenloop.routes import get_route, list_stops, reorder_stops, require_planned_route

EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two coordinates, in kilometres."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def optimise_route(db: Database, actor: str, route_code: str, apply: bool = True) -> dict[str, Any]:
    """Order stops by nearest neighbour; optionally save the new order.

    Returns the proposed order with per-leg and total distances. With
    ``apply=False`` nothing is written, so a dispatcher can preview.
    """
    actor = require_actor(actor)
    route = get_route(db, route_code)
    if apply:
        require_planned_route(route)
    stops = list_stops(db, route_code)
    if len(stops) < 2:
        raise StateError(f"route {route_code} needs at least two stops to optimise")
    missing = [
        str(stop["delivery_code"])
        for stop in stops
        if stop["latitude"] is None or stop["longitude"] is None
    ]
    if missing:
        raise ValidationError(
            "cannot optimise: no site coordinates for delivery "
            + ", ".join(missing)
            + " (link the contract to a site with coordinates)"
        )
    remaining = list(stops)
    ordered: list[Any] = []
    legs: list[dict[str, Any]] = []
    total = 0.0
    if route["depot_latitude"] is not None:
        current = (float(route["depot_latitude"]), float(route["depot_longitude"]))
        from_name = "depot"
    else:
        first = remaining.pop(0)
        ordered.append(first)
        current = (float(first["latitude"]), float(first["longitude"]))
        from_name = str(first["delivery_code"])
    while remaining:
        nearest = min(
            remaining,
            key=lambda stop: haversine_km(
                current[0], current[1], float(stop["latitude"]), float(stop["longitude"])
            ),
        )
        distance = haversine_km(
            current[0], current[1], float(nearest["latitude"]), float(nearest["longitude"])
        )
        legs.append(
            {"from": from_name, "to": nearest["delivery_code"], "distance_km": round(distance, 3)}
        )
        total += distance
        ordered.append(nearest)
        remaining.remove(nearest)
        current = (float(nearest["latitude"]), float(nearest["longitude"]))
        from_name = str(nearest["delivery_code"])
    order = [str(stop["delivery_code"]) for stop in ordered]
    if apply:
        reorder_stops(db, actor, route_code, order)
    return {
        "route_code": route_code,
        "applied": apply,
        "order": order,
        "legs": legs,
        "total_distance_km": round(total, 3),
    }
