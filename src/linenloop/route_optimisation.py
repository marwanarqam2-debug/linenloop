"""Route optimisation with time windows, vehicle limits and 2-opt.

The original planner ordered stops by nearest neighbour on distance
alone. This one evaluates a candidate order as a schedule: drive at a
stated average speed, wait if early for a site's window, count minutes
late if past it, spend service time at each stop, and track the load
on board as deliveries come off and collections go on -- a route that
fits at the depot can still overload mid-round. Optimisation seeds
with window-aware nearest neighbour, improves with 2-opt reversals
under an objective of distance plus a lateness penalty, and never
returns an order worse than the one it was handed.
"""

from __future__ import annotations

from dataclasses import dataclass

from linenloop.db import Database, Row
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.route_planning import haversine_km
from linenloop.routes import get_route, list_stops, reorder_stops, require_planned_route

LATE_PENALTY_KM_PER_MINUTE = 2.0


@dataclass(frozen=True)
class Stop:
    code: str
    latitude: float
    longitude: float
    window_start: int | None = None  # minutes from midnight
    window_end: int | None = None
    service_minutes: int = 10
    deliver_grams: int = 0
    collect_grams: int = 0
    deliver_pieces: int = 0
    collect_pieces: int = 0


@dataclass(frozen=True)
class Constraints:
    capacity_grams: int = 0  # 0 means unconstrained
    capacity_pieces: int = 0
    start_minutes: int = 360  # 06:00
    speed_kmh: float = 40.0
    max_route_minutes: int = 0  # driver shift length; 0 unconstrained


@dataclass(frozen=True)
class Leg:
    stop_code: str
    distance_km: float
    arrival_minutes: float
    wait_minutes: float
    late_minutes: float
    load_grams_after: int
    load_pieces_after: int


@dataclass(frozen=True)
class Evaluation:
    order: tuple[str, ...]
    legs: tuple[Leg, ...]
    total_distance_km: float
    late_minutes: float
    finish_minutes: float
    violations: tuple[str, ...]

    @property
    def objective(self) -> float:
        return self.total_distance_km + LATE_PENALTY_KM_PER_MINUTE * self.late_minutes

    @property
    def feasible(self) -> bool:
        return not self.violations


def parse_window(value: str | None) -> int | None:
    if not value:
        return None
    parts = value.split(":")
    if len(parts) != 2:
        raise ValidationError(f"time window must be HH:MM, got {value!r}")
    hours, minutes = int(parts[0]), int(parts[1])
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        raise ValidationError(f"time window out of range: {value!r}")
    return hours * 60 + minutes


def evaluate(
    stops: list[Stop],
    depot: tuple[float, float],
    constraints: Constraints,
) -> Evaluation:
    if constraints.speed_kmh <= 0:
        raise ConflictError("average speed must be positive")
    load_grams = sum(stop.deliver_grams for stop in stops)
    load_pieces = sum(stop.deliver_pieces for stop in stops)
    violations: list[str] = []
    if constraints.capacity_grams and load_grams > constraints.capacity_grams:
        violations.append(
            f"initial load {load_grams}g exceeds vehicle capacity {constraints.capacity_grams}g"
        )
    if constraints.capacity_pieces and load_pieces > constraints.capacity_pieces:
        violations.append(
            f"initial load {load_pieces} pieces exceeds vehicle capacity"
            f" {constraints.capacity_pieces}"
        )
    clock = float(constraints.start_minutes)
    current = depot
    legs: list[Leg] = []
    total_distance = 0.0
    total_late = 0.0
    for stop in stops:
        distance = haversine_km(current[0], current[1], stop.latitude, stop.longitude)
        total_distance += distance
        arrival = clock + distance / constraints.speed_kmh * 60
        wait = 0.0
        late = 0.0
        service_start = arrival
        if stop.window_start is not None and arrival < stop.window_start:
            wait = stop.window_start - arrival
            service_start = float(stop.window_start)
        if stop.window_end is not None and arrival > stop.window_end:
            late = arrival - stop.window_end
            total_late += late
        load_grams += stop.collect_grams - stop.deliver_grams
        load_pieces += stop.collect_pieces - stop.deliver_pieces
        if constraints.capacity_grams and load_grams > constraints.capacity_grams:
            violations.append(
                f"load {load_grams}g after {stop.code} exceeds capacity"
                f" {constraints.capacity_grams}g"
            )
        if constraints.capacity_pieces and load_pieces > constraints.capacity_pieces:
            violations.append(
                f"load {load_pieces} pieces after {stop.code} exceeds capacity"
                f" {constraints.capacity_pieces}"
            )
        legs.append(
            Leg(
                stop.code,
                round(distance, 3),
                round(arrival, 1),
                round(wait, 1),
                round(late, 1),
                load_grams,
                load_pieces,
            )
        )
        clock = service_start + stop.service_minutes
        current = (stop.latitude, stop.longitude)
    if constraints.max_route_minutes:
        duration = clock - constraints.start_minutes
        if duration > constraints.max_route_minutes:
            violations.append(
                f"route duration {duration:.0f} minutes exceeds driver limit"
                f" {constraints.max_route_minutes}"
            )
    return Evaluation(
        order=tuple(stop.code for stop in stops),
        legs=tuple(legs),
        total_distance_km=round(total_distance, 3),
        late_minutes=round(total_late, 1),
        finish_minutes=round(clock, 1),
        violations=tuple(violations),
    )


def _greedy_score(
    stop: Stop, current: tuple[float, float], clock: float, constraints: Constraints
) -> float:
    distance = haversine_km(current[0], current[1], stop.latitude, stop.longitude)
    arrival = clock + distance / constraints.speed_kmh * 60
    late = 0.0
    slack = 0.0
    if stop.window_end is not None:
        late = max(0.0, arrival - stop.window_end)
        slack = max(0.0, stop.window_end - arrival)
    urgency = 30.0 / (slack + 30.0)  # closing windows pull stops forward
    return distance + LATE_PENALTY_KM_PER_MINUTE * late + urgency


def nearest_neighbour(
    stops: list[Stop], depot: tuple[float, float], constraints: Constraints
) -> list[Stop]:
    """Greedy seed scoring distance plus urgency of closing windows."""
    remaining = list(stops)
    ordered: list[Stop] = []
    current = depot
    clock = float(constraints.start_minutes)
    while remaining:
        chosen = min(
            remaining,
            key=lambda stop: (_greedy_score(stop, current, clock, constraints), stop.code),
        )
        distance = haversine_km(current[0], current[1], chosen.latitude, chosen.longitude)
        arrival = clock + distance / constraints.speed_kmh * 60
        if chosen.window_start is not None:
            arrival = max(arrival, float(chosen.window_start))
        clock = arrival + chosen.service_minutes
        current = (chosen.latitude, chosen.longitude)
        ordered.append(chosen)
        remaining.remove(chosen)
    return ordered


def two_opt(stops: list[Stop], depot: tuple[float, float], constraints: Constraints) -> list[Stop]:
    """Reverse segments while the objective improves; bounded passes."""
    best = list(stops)
    best_objective = evaluate(best, depot, constraints).objective
    improved = True
    passes = 0
    while improved and passes < 20:
        improved = False
        passes += 1
        for i in range(len(best) - 1):
            for j in range(i + 1, len(best)):
                candidate = best[:i] + list(reversed(best[i : j + 1])) + best[j + 1 :]
                objective = evaluate(candidate, depot, constraints).objective
                if objective < best_objective - 1e-9:
                    best, best_objective = candidate, objective
                    improved = True
    return best


def optimise(stops: list[Stop], depot: tuple[float, float], constraints: Constraints) -> Evaluation:
    """Best of the given order, the greedy seed, and 2-opt on both."""
    if len(stops) < 2:
        return evaluate(stops, depot, constraints)
    candidates = [
        evaluate(stops, depot, constraints),
        evaluate(two_opt(stops, depot, constraints), depot, constraints),
        evaluate(
            two_opt(nearest_neighbour(stops, depot, constraints), depot, constraints),
            depot,
            constraints,
        ),
    ]
    return min(candidates, key=lambda evaluation: evaluation.objective)


def stops_for_route(db: Database, route_code: str) -> tuple[Row, list[Stop]]:
    route = get_route(db, route_code)
    rows = list_stops(db, route_code)
    missing = [
        str(row["delivery_code"])
        for row in rows
        if row["latitude"] is None or row["longitude"] is None
    ]
    if missing:
        raise ValidationError(
            "cannot optimise: no site coordinates for delivery " + ", ".join(missing)
        )
    stops = [
        Stop(
            code=str(row["delivery_code"]),
            latitude=float(row["latitude"]),
            longitude=float(row["longitude"]),
            window_start=parse_window(row["window_start"]),
            window_end=parse_window(row["window_end"]),
            deliver_grams=int(row["deliver_grams"]),
            collect_grams=int(row["collect_grams"]),
            deliver_pieces=int(row["deliver_pieces"]),
            collect_pieces=int(row["collect_pieces"]),
        )
        for row in rows
    ]
    return route, stops


def optimise_route_windows(
    db: Database,
    actor: str,
    route_code: str,
    apply: bool = True,
    start_minutes: int = 360,
    speed_kmh: float = 40.0,
    max_route_minutes: int = 0,
) -> Row:
    route, stops = stops_for_route(db, route_code)
    if len(stops) < 2:
        raise StateError(f"route {route_code} needs at least two stops to optimise")
    if apply:
        require_planned_route(route)
    if route["depot_latitude"] is not None:
        depot = (float(route["depot_latitude"]), float(route["depot_longitude"]))
    else:
        depot = (stops[0].latitude, stops[0].longitude)
    constraints = Constraints(
        capacity_grams=int(route["capacity_grams"]),
        capacity_pieces=int(route["capacity_pieces"]),
        start_minutes=start_minutes,
        speed_kmh=speed_kmh,
        max_route_minutes=max_route_minutes,
    )
    before = evaluate(stops, depot, constraints)
    after = optimise(stops, depot, constraints)
    if apply:
        reorder_stops(db, actor, route_code, list(after.order))
    return {
        "route_code": route_code,
        "applied": apply,
        "order": list(after.order),
        "total_distance_km": after.total_distance_km,
        "distance_before_km": before.total_distance_km,
        "late_minutes": after.late_minutes,
        "late_before_minutes": before.late_minutes,
        "finish_minutes": after.finish_minutes,
        "feasible": after.feasible,
        "violations": list(after.violations),
        "legs": [
            {
                "stop": leg.stop_code,
                "distance_km": leg.distance_km,
                "arrival_minutes": leg.arrival_minutes,
                "wait_minutes": leg.wait_minutes,
                "late_minutes": leg.late_minutes,
                "load_grams_after": leg.load_grams_after,
            }
            for leg in after.legs
        ],
    }
