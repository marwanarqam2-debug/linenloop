"""Plant load balancing: which plant should wash what, and why.

Multi-plant groups drift into one overloaded plant and one idle one
because work arrives where it was collected. This planner assigns
queued batches to plants by programme capability and remaining daily
capacity, minimising a stated objective: overload first, then
imbalance of utilisation, then distance from the batch's home plant.
It proposes; a dispatcher disposes -- nothing moves stock by itself.
"""

from __future__ import annotations

from dataclasses import dataclass

from linenloop.db import Database, Row
from linenloop.errors import ConflictError
from linenloop.route_planning import haversine_km


@dataclass(frozen=True)
class PlantCapacity:
    code: str
    daily_capacity_grams: int
    programs: tuple[str, ...]
    latitude: float | None = None
    longitude: float | None = None
    committed_grams: int = 0


@dataclass(frozen=True)
class BatchJob:
    code: str
    program: str
    weight_grams: int
    home_plant: str


@dataclass(frozen=True)
class Assignment:
    batch_code: str
    plant_code: str
    moved: bool
    distance_km: float


@dataclass(frozen=True)
class BalancePlan:
    assignments: tuple[Assignment, ...]
    unplaced: tuple[tuple[BatchJob, str], ...]
    utilisation: dict[str, float]
    overload_grams: dict[str, int]


def _distance(a: PlantCapacity, b: PlantCapacity) -> float:
    if a.latitude is None or b.latitude is None or a.longitude is None or b.longitude is None:
        return 0.0
    return haversine_km(a.latitude, a.longitude, b.latitude, b.longitude)


def _score(
    plant: PlantCapacity,
    job: BatchJob,
    home: PlantCapacity | None,
    load: dict[str, int],
) -> tuple[float, float, float, str]:
    after = load[plant.code] + job.weight_grams
    overload = max(0, after - plant.daily_capacity_grams)
    utilisation = after / plant.daily_capacity_grams if plant.daily_capacity_grams else 9.9
    distance = _distance(home, plant) if home and plant.code != job.home_plant else 0.0
    return (overload, utilisation, distance, plant.code)


def balance_loads(jobs: list[BatchJob], plants: list[PlantCapacity]) -> BalancePlan:
    if not plants:
        raise ConflictError("load balancing needs at least one plant")
    by_code = {plant.code: plant for plant in plants}
    load = {plant.code: plant.committed_grams for plant in plants}
    assignments: list[Assignment] = []
    unplaced: list[tuple[BatchJob, str]] = []
    for job in sorted(jobs, key=lambda j: (-j.weight_grams, j.code)):
        capable = [p for p in plants if job.program in p.programs]
        if not capable:
            unplaced.append((job, f"no plant runs programme {job.program}"))
            continue
        home = by_code.get(job.home_plant)

        chosen = min(capable, key=lambda plant: _score(plant, job, home, load))
        load[chosen.code] += job.weight_grams
        assignments.append(
            Assignment(
                batch_code=job.code,
                plant_code=chosen.code,
                moved=chosen.code != job.home_plant,
                distance_km=round(_distance(home, chosen), 2) if home else 0.0,
            )
        )
    utilisation = {
        plant.code: round(100 * load[plant.code] / plant.daily_capacity_grams, 2)
        if plant.daily_capacity_grams
        else 0.0
        for plant in plants
    }
    overload = {
        plant.code: max(0, load[plant.code] - plant.daily_capacity_grams) for plant in plants
    }
    return BalancePlan(tuple(assignments), tuple(unplaced), utilisation, overload)


def plant_capacities(db: Database) -> list[PlantCapacity]:
    plants = db.query(
        "SELECT p.code, p.daily_capacity_grams, p.latitude, p.longitude FROM plants p"
        " WHERE p.status = 'active' ORDER BY p.code"
    )
    capacities: list[PlantCapacity] = []
    for plant in plants:
        programs = db.query(
            "SELECT DISTINCT programs FROM machines m JOIN plants p ON p.id = m.plant_id"
            " WHERE p.code = ? AND m.status = 'active'",
            (plant["code"],),
        )
        programme_set: set[str] = set()
        for row in programs:
            programme_set.update(
                part.strip() for part in str(row["programs"]).split(",") if part.strip()
            )
        committed = db.query_one(
            "SELECT COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS grams"
            " FROM wash_batches b JOIN plants p ON p.id = b.plant_id"
            " LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
            " LEFT JOIN items i ON i.id = wl.item_id"
            " WHERE p.code = ? AND b.status IN ('queued', 'washing', 'drying', 'finishing')",
            (plant["code"],),
        )
        capacities.append(
            PlantCapacity(
                code=str(plant["code"]),
                daily_capacity_grams=int(plant["daily_capacity_grams"]),
                programs=tuple(sorted(programme_set)),
                latitude=plant["latitude"],
                longitude=plant["longitude"],
                committed_grams=int(committed["grams"]) if committed else 0,
            )
        )
    return capacities


def queued_batch_jobs(db: Database) -> list[BatchJob]:
    rows = db.query(
        "SELECT b.code, b.program, COALESCE(p.code, '') AS home_plant,"
        " COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS weight_grams"
        " FROM wash_batches b LEFT JOIN plants p ON p.id = b.plant_id"
        " LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
        " LEFT JOIN items i ON i.id = wl.item_id"
        " WHERE b.status = 'queued' GROUP BY b.id HAVING weight_grams > 0 ORDER BY b.id"
    )
    return [
        BatchJob(str(r["code"]), str(r["program"]), int(r["weight_grams"]), str(r["home_plant"]))
        for r in rows
    ]


def balance_report(db: Database) -> Row:
    plan = balance_loads(queued_batch_jobs(db), plant_capacities(db))
    return {
        "assignments": [
            {
                "batch_code": a.batch_code,
                "plant_code": a.plant_code,
                "moved": a.moved,
                "distance_km": a.distance_km,
            }
            for a in plan.assignments
        ],
        "unplaced": [{"batch_code": job.code, "reason": reason} for job, reason in plan.unplaced],
        "utilisation_percent": plan.utilisation,
        "overload_grams": plan.overload_grams,
        "moves_proposed": sum(1 for a in plan.assignments if a.moved),
    }
