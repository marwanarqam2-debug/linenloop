"""Wash-load optimisation: bin packing by programme, weight and due time.

Jobs (soiled lots awaiting a wash) each carry a programme, a weight and
a due time; machines each run some programmes up to a capacity. Loads
never mix programmes, never exceed capacity, and are filled
first-fit-decreasing within programme, earliest-due first -- the two
heuristics a washroom supervisor actually uses, made deterministic and
testable. Jobs no machine can take are named unplaced with the reason,
never silently dropped. A local improvement pass then tries moving a
job from the least-full load to another to empty it entirely.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError
from linenloop.machines import list_machines
from linenloop.plants import get_plant
from linenloop.records import ensure_new_code, fetch_by_code


@dataclass(frozen=True)
class Job:
    code: str
    program: str
    weight_grams: int
    due_minutes: int = 0  # minutes from plan start; smaller is sooner


@dataclass(frozen=True)
class Machine:
    code: str
    capacity_grams: int
    programs: tuple[str, ...]


@dataclass
class Load:
    machine_code: str
    program: str
    capacity_grams: int
    jobs: list[Job] = field(default_factory=list)

    @property
    def weight_grams(self) -> int:
        return sum(job.weight_grams for job in self.jobs)

    @property
    def utilisation_percent(self) -> float:
        return (
            round(100 * self.weight_grams / self.capacity_grams, 2) if self.capacity_grams else 0.0
        )


@dataclass(frozen=True)
class Plan:
    loads: tuple[Load, ...]
    unplaced: tuple[tuple[Job, str], ...]

    @property
    def placed_jobs(self) -> int:
        return sum(len(load.jobs) for load in self.loads)

    @property
    def mean_utilisation_percent(self) -> float:
        if not self.loads:
            return 0.0
        return round(sum(load.utilisation_percent for load in self.loads) / len(self.loads), 2)


def _validate(jobs: list[Job], machines: list[Machine]) -> None:
    seen: set[str] = set()
    for job in jobs:
        if job.code in seen:
            raise ConflictError(f"duplicate job code {job.code}")
        seen.add(job.code)
        if job.weight_grams <= 0:
            raise ConflictError(f"job {job.code} weight must be positive")
    for machine in machines:
        if machine.capacity_grams <= 0:
            raise ConflictError(f"machine {machine.code} capacity must be positive")
        if not machine.programs:
            raise ConflictError(f"machine {machine.code} runs no programmes")


def plan_loads(jobs: list[Job], machines: list[Machine]) -> Plan:
    _validate(jobs, machines)
    loads: list[Load] = []
    unplaced: list[tuple[Job, str]] = []
    # Earliest due first within weight order: urgent heavy lots anchor
    # loads, light urgent lots still jump the queue for space.
    ordered = sorted(jobs, key=lambda job: (job.due_minutes, -job.weight_grams, job.code))
    for job in ordered:
        capable = [m for m in machines if job.program in m.programs]
        if not capable:
            unplaced.append((job, f"no machine runs programme {job.program}"))
            continue
        if job.weight_grams > max(m.capacity_grams for m in capable):
            unplaced.append((job, "heavier than every capable machine"))
            continue
        # Best fit among open loads of the same programme.
        open_loads = [
            load
            for load in loads
            if load.program == job.program
            and load.weight_grams + job.weight_grams <= load.capacity_grams
        ]
        if open_loads:
            best = min(
                open_loads,
                key=lambda load: load.capacity_grams - load.weight_grams - job.weight_grams,
            )
            best.jobs.append(job)
            continue
        # Open a new load on the smallest capable machine that fits,
        # preferring machines with fewer loads already.
        load_counts = {
            m.code: sum(1 for load in loads if load.machine_code == m.code) for m in machines
        }
        fitting = [m for m in capable if m.capacity_grams >= job.weight_grams]
        machine = min(fitting, key=lambda m: (load_counts[m.code], m.capacity_grams, m.code))
        loads.append(Load(machine.code, job.program, machine.capacity_grams, [job]))
    loads = _empty_lightest(loads)
    return Plan(tuple(loads), tuple(unplaced))


def _empty_lightest(loads: list[Load]) -> list[Load]:
    """Try to dissolve the least-utilised load into the others."""
    if len(loads) < 2:
        return loads
    lightest = min(loads, key=lambda load: load.utilisation_percent)
    others = [load for load in loads if load is not lightest]
    trial: list[tuple[Job, Load]] = []
    spare = {id(load): load.capacity_grams - load.weight_grams for load in others}
    for job in sorted(lightest.jobs, key=lambda j: -j.weight_grams):
        target = next(
            (
                load
                for load in others
                if load.program == job.program and spare[id(load)] >= job.weight_grams
            ),
            None,
        )
        if target is None:
            return loads
        spare[id(target)] -= job.weight_grams
        trial.append((job, target))
    for job, target in trial:
        target.jobs.append(job)
    return others


def machines_at_plant(db: Database, plant_code: str) -> list[Machine]:
    rows = list_machines(db, plant_code=plant_code, status="active")
    return [
        Machine(
            code=str(row["code"]),
            capacity_grams=int(row["capacity_grams"]),
            programs=tuple(p.strip() for p in str(row["programs"]).split(",") if p.strip()),
        )
        for row in rows
        if int(row["capacity_grams"]) > 0
    ]


def queued_jobs(db: Database, plant_code: str | None = None) -> list[Job]:
    """Queued wash batches as jobs, due order by creation."""
    rows = db.query(
        "SELECT b.code, b.program,"
        " COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS weight_grams"
        " FROM wash_batches b LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
        " LEFT JOIN items i ON i.id = wl.item_id"
        " LEFT JOIN plants p ON p.id = b.plant_id"
        " WHERE b.status = 'queued' AND (? IS NULL OR p.code = ?)"
        " GROUP BY b.id HAVING weight_grams > 0 ORDER BY b.id",
        (plant_code, plant_code),
    )
    return [
        Job(str(row["code"]), str(row["program"]), int(row["weight_grams"]), index)
        for index, row in enumerate(rows)
    ]


@mutation
def create_load_plan(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    planned_for: str,
    jobs: list[Job] | None = None,
) -> Row:
    code = v.require_code(code, "load plan code")
    ensure_new_code(db, "load_plans", code, "load plan code")
    plant = get_plant(db, plant_code)
    moment = v.parse_moment(planned_for, "planned for")
    machines = machines_at_plant(db, plant_code)
    if not machines:
        raise ConflictError(f"no active machines at {plant_code}")
    plan = plan_loads(jobs if jobs is not None else queued_jobs(db, plant_code), machines)
    cursor = db.execute(
        "INSERT INTO load_plans (code, plant_id, planned_for, created_at) VALUES (?, ?, ?, ?)",
        (code, plant["id"], moment.isoformat(), utc_now()),
    )
    plan_id = int(cursor.lastrowid or 0)
    machine_ids = {
        str(row["code"]): int(row["id"]) for row in list_machines(db, plant_code=plant_code)
    }
    sequences: dict[str, int] = {}
    for load in plan.loads:
        sequences[load.machine_code] = sequences.get(load.machine_code, 0) + 1
        load_cursor = db.execute(
            "INSERT INTO load_plan_loads (plan_id, machine_id, sequence, program,"
            " weight_grams, utilisation_percent) VALUES (?, ?, ?, ?, ?, ?)",
            (
                plan_id,
                machine_ids[load.machine_code],
                sequences[load.machine_code],
                load.program,
                load.weight_grams,
                load.utilisation_percent,
            ),
        )
        for job in load.jobs:
            db.execute(
                "INSERT INTO load_plan_jobs (load_id, job_code, weight_grams) VALUES (?, ?, ?)",
                (load_cursor.lastrowid, job.code, job.weight_grams),
            )
    db.audit(
        actor,
        "load_plan.create",
        "load_plan",
        plan_id,
        {"loads": len(plan.loads), "unplaced": len(plan.unplaced)},
    )
    return {
        **get_load_plan(db, code),
        "unplaced": [{"job_code": job.code, "reason": reason} for job, reason in plan.unplaced],
        "mean_utilisation_percent": plan.mean_utilisation_percent,
    }


def get_load_plan(db: Database, code: str) -> Row:
    plan = fetch_by_code(
        db,
        "SELECT lp.*, p.code AS plant_code FROM load_plans lp"
        " LEFT JOIN plants p ON p.id = lp.plant_id WHERE lp.code = ?",
        code,
        "load plan",
        "load plan code",
    )
    loads = db.query(
        "SELECT l.sequence, l.program, l.weight_grams, l.utilisation_percent,"
        " m.code AS machine_code FROM load_plan_loads l"
        " JOIN machines m ON m.id = l.machine_id WHERE l.plan_id = ?"
        " ORDER BY m.code, l.sequence",
        (plan["id"],),
    )
    for load in loads:
        load["jobs"] = db.query(
            "SELECT j.job_code, j.weight_grams FROM load_plan_jobs j"
            " JOIN load_plan_loads l ON l.id = j.load_id"
            " JOIN machines m ON m.id = l.machine_id"
            " WHERE l.plan_id = ? AND m.code = ? AND l.sequence = ? ORDER BY j.job_code",
            (plan["id"], load["machine_code"], load["sequence"]),
        )
    return {**plan, "loads": loads}
