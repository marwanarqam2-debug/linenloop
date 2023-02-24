"""Geography helpers shared by zones, rerouting and proof of delivery.

Distances are integer milli-kilometres throughout the logistics area so
zone bands, fees and reroute estimates never accumulate float error in
stored or reported figures; floats appear only as validated coordinates
and inside the trigonometry itself. The haversine formula is used
rather than a flat-earth approximation because delivery areas span
tens of kilometres, where the approximation's error would move sites
across zone boundaries. Road distance is not modelled: every figure
here is straight-line, and callers that price or promise on it say so.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from typing import Any

from linenloop import validation as v
from linenloop.errors import ValidationError

EARTH_RADIUS_KM_MILLI = 6_371_000
# Kilometres per degree of latitude, for padding bounding boxes only;
# the exact figure varies by latitude and nothing priced uses it.
_KM_PER_DEGREE_LAT = 111.32

Point = tuple[float, float]


def require_point(latitude: float, longitude: float, label: str = "point") -> Point:
    """Validate one coordinate pair, returning it unchanged."""
    return (
        v.require_coordinate(latitude, f"{label} latitude", -90.0, 90.0),
        v.require_coordinate(longitude, f"{label} longitude", -180.0, 180.0),
    )


def _radians(point: Point) -> tuple[float, float]:
    return math.radians(point[0]), math.radians(point[1])


def haversine_km_milli(
    latitude1: float, longitude1: float, latitude2: float, longitude2: float
) -> int:
    """Straight-line distance between two points, in milli-kilometres."""
    lat1, lon1 = _radians(require_point(latitude1, longitude1, "start"))
    lat2, lon2 = _radians(require_point(latitude2, longitude2, "end"))
    delta_lat = lat2 - lat1
    delta_lon = lon2 - lon1
    hav = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    )
    # Clamp: floating error can push hav a hair past 1 for antipodal
    # points, and asin would then fail on a legitimate input.
    central = 2 * math.asin(min(1.0, math.sqrt(hav)))
    return round(central * EARTH_RADIUS_KM_MILLI)


def bearing_milli_degrees(
    latitude1: float, longitude1: float, latitude2: float, longitude2: float
) -> int:
    """Initial bearing from start to end, milli-degrees clockwise of north.

    Identical points have no bearing; 0 (north) is returned rather than
    raising, because a stop at the depot is a normal route shape and
    callers display the bearing, they do not navigate by it.
    """
    start = require_point(latitude1, longitude1, "start")
    end = require_point(latitude2, longitude2, "end")
    if start == end:
        return 0
    lat1, lon1 = _radians(start)
    lat2, lon2 = _radians(end)
    delta_lon = lon2 - lon1
    x = math.sin(delta_lon) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(delta_lon)
    degrees = (math.degrees(math.atan2(x, y)) + 360.0) % 360.0
    return round(degrees * 1000)


def centroid(points: Sequence[Point]) -> dict[str, Any]:
    """Mean latitude/longitude of ``points``.

    A plain mean, not a spherical centroid: delivery areas are small
    enough that the difference is metres, and the mean is what an
    operator checking the figure on a map expects. Points straddling
    the antimeridian would average wrongly; no linen route does.
    """
    if not points:
        raise ValidationError("centroid needs at least one point")
    checked = [require_point(lat, lon) for lat, lon in points]
    return {
        "latitude": sum(point[0] for point in checked) / len(checked),
        "longitude": sum(point[1] for point in checked) / len(checked),
        "points": len(checked),
    }


def bounding_box(points: Sequence[Point], padding_km_milli: int = 0) -> dict[str, Any]:
    """Smallest lat/lon box around ``points``, optionally padded.

    Padding widens latitude by a fixed degrees-per-km and longitude by
    the same figure scaled for latitude, clamped at the poles and the
    antimeridian so the box stays inside valid coordinate ranges.
    """
    if not points:
        raise ValidationError("bounding box needs at least one point")
    v.require_int(padding_km_milli, "padding km milli", 0, 1_000_000)
    checked = [require_point(lat, lon) for lat, lon in points]
    min_lat = min(point[0] for point in checked)
    max_lat = max(point[0] for point in checked)
    min_lon = min(point[1] for point in checked)
    max_lon = max(point[1] for point in checked)
    if padding_km_milli:
        pad_lat = padding_km_milli / 1000 / _KM_PER_DEGREE_LAT
        mid_lat = math.radians((min_lat + max_lat) / 2)
        # Near the poles a degree of longitude shrinks to nothing; the
        # floor keeps the padding finite instead of wrapping the box.
        pad_lon = pad_lat / max(0.01, math.cos(mid_lat))
        min_lat = max(-90.0, min_lat - pad_lat)
        max_lat = min(90.0, max_lat + pad_lat)
        min_lon = max(-180.0, min_lon - pad_lon)
        max_lon = min(180.0, max_lon + pad_lon)
    return {
        "min_latitude": min_lat,
        "max_latitude": max_lat,
        "min_longitude": min_lon,
        "max_longitude": max_lon,
        "points": len(checked),
        "padding_km_milli": padding_km_milli,
    }


def within_radius(
    centre_latitude: float,
    centre_longitude: float,
    latitude: float,
    longitude: float,
    radius_km_milli: int,
) -> bool:
    """Whether a point lies within ``radius_km_milli`` of the centre."""
    v.require_int(radius_km_milli, "radius km milli", 0, 40_000_000)
    distance = haversine_km_milli(centre_latitude, centre_longitude, latitude, longitude)
    return distance <= radius_km_milli


def route_distance_km_milli(points: Sequence[Point], return_to_start: bool = False) -> int:
    """Total straight-line distance along an ordered sequence of points."""
    checked = [require_point(lat, lon) for lat, lon in points]
    if len(checked) < 2:
        return 0
    legs = list(itertools.pairwise(checked))
    if return_to_start:
        legs.append((checked[-1], checked[0]))
    return sum(haversine_km_milli(start[0], start[1], end[0], end[1]) for start, end in legs)


def nearest_neighbour_order(
    start: Point, stops: Sequence[tuple[str, float, float]]
) -> list[dict[str, Any]]:
    """Order ``(code, latitude, longitude)`` stops greedily from ``start``.

    Nearest-neighbour is deliberately simple: rerouting happens under
    time pressure, the result must be explainable to a driver, and a
    greedy order that a dispatcher can sanity-check beats an optimal
    order nobody can. Ties break on code so the plan is deterministic.
    """
    current = require_point(start[0], start[1], "start")
    remaining = [(code, require_point(lat, lon, code)) for code, lat, lon in stops]
    if len({code for code, _ in remaining}) != len(remaining):
        raise ValidationError("stop order names a stop twice")
    ordered: list[dict[str, Any]] = []
    cumulative = 0
    while remaining:
        scored = [
            (haversine_km_milli(current[0], current[1], point[0], point[1]), code, point)
            for code, point in remaining
        ]
        distance, code, point = min(scored, key=lambda entry: (entry[0], entry[1]))
        cumulative += distance
        ordered.append(
            {
                "code": code,
                "latitude": point[0],
                "longitude": point[1],
                "leg_km_milli": distance,
                "cumulative_km_milli": cumulative,
                "bearing_milli_degrees": bearing_milli_degrees(
                    current[0], current[1], point[0], point[1]
                ),
            }
        )
        remaining.remove((code, point))
        current = point
    return ordered
