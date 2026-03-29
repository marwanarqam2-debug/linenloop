"""Wellbeing programmes, initiatives and participation.

A wellbeing programme is a budgeted, dated commitment (sleep,
musculoskeletal health, mental health, financial wellbeing); an
initiative is one scheduled session of it with a capacity and a
cost; participation records who actually attended and for how
long. Spend is checked against the programme budget as
initiatives are planned, attendance against capacity as workers
are recorded, and the programme summary reports unique
participants against target -- the denominator every later claim
about absence or survey movement is judged against. Whether it
worked is :mod:`people2_surveys` and :mod:`people2_absence`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.people2_common import (
    insert_child_row,
    ratio_bps,
    require_active_row,
    require_cents,
    require_count,
    round_div,
    stamp,
    worker_code,
)
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
)

PROGRAMME_KINDS = ("sleep", "musculoskeletal", "mental_health", "financial", "general")
PROGRAMME_STATUSES = ("draft", "active", "completed", "cancelled")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
INITIATIVE_KINDS = ("workshop", "screening", "coaching", "class", "campaign", "clinic")

_SELECT = "SELECT x.* FROM people2_wellbeing_programmes x"
_INITIATIVE_SELECT = (
    "SELECT x.*, p.code AS programme_code FROM people2_initiatives x"
    " JOIN people2_wellbeing_programmes p ON p.id = x.programme_id"
)


@mutation
def add_wellbeing_programme(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    budget_cents: int = 0,
    target_participants: int = 0,
) -> Row:
    start = v.parse_date(starts_on, "starts on")
    end = v.parse_date(ends_on, "ends on")
    if end < start:
        raise ConflictError(f"programme ends {end} before it starts {start}")
    create_coded(
        db,
        actor,
        "people2_wellbeing_programmes",
        "people2_wellbeing_programme",
        "wellbeing programme",
        {
            "code": v.require_code(code, "wellbeing programme code"),
            "name": v.require_text(name, "programme name"),
            "kind": v.require_choice(kind, PROGRAMME_KINDS, "programme kind"),
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "budget_cents": require_cents(budget_cents, "budget cents"),
            "target_participants": require_count(
                target_participants, "target participants", 0, 100000
            ),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_wellbeing_programme(db, code)


def get_wellbeing_programme(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "wellbeing programme")


def list_wellbeing_programmes(
    db: Database, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PROGRAMME_STATUSES)
    return list_select(db, _SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def set_wellbeing_status(db: Database, actor: str, code: str, status: str) -> Row:
    programme = get_wellbeing_programme(db, code)
    move_status(
        db,
        actor,
        "people2_wellbeing_programmes",
        "people2_wellbeing_programme",
        "wellbeing programme",
        programme,
        status,
        TRANSITIONS,
    )
    return get_wellbeing_programme(db, code)


def programme_spend_cents(db: Database, programme_id: int) -> int:
    row = db.query_one(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM people2_initiatives"
        " WHERE programme_id = ? AND status <> 'cancelled'",
        (programme_id,),
    )
    return int(row["total"]) if row else 0


@mutation
def add_initiative(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    name: str,
    kind: str,
    scheduled_on: str,
    capacity: int,
    cost_cents: int = 0,
) -> Row:
    programme = get_wellbeing_programme(db, programme_code)
    require_active_row(programme, "wellbeing programme", programme_code)
    day = v.parse_date(scheduled_on, "scheduled on")
    if not str(programme["starts_on"]) <= day.isoformat() <= str(programme["ends_on"]):
        raise ConflictError(
            f"initiative on {day} is outside programme {programme_code}"
            f" ({programme['starts_on']} to {programme['ends_on']})"
        )
    cost = require_cents(cost_cents, "cost cents")
    budget = int(programme["budget_cents"])
    if budget > 0 and programme_spend_cents(db, int(programme["id"])) + cost > budget:
        raise ConflictError(
            f"initiative would take programme {programme_code} over its budget of {budget} cents"
        )
    create_coded(
        db,
        actor,
        "people2_initiatives",
        "people2_initiative",
        "initiative",
        {
            "code": v.require_code(code, "initiative code"),
            "programme_id": int(programme["id"]),
            "name": v.require_text(name, "initiative name"),
            "kind": v.require_choice(kind, INITIATIVE_KINDS, "initiative kind"),
            "scheduled_on": day.isoformat(),
            "capacity": require_count(capacity, "capacity", 1, 100000),
            "cost_cents": cost,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_initiative(db, code)


def get_initiative(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _INITIATIVE_SELECT, code, "initiative")


def list_initiatives(
    db: Database, programme_code: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_select(
        db,
        _INITIATIVE_SELECT,
        "x.scheduled_on, x.code",
        limit,
        ("p.code", programme_code or None),
    )


@mutation
def record_participation(
    db: Database,
    actor: str,
    initiative_code: str,
    worker: str,
    attended: bool = True,
    minutes: int = 0,
) -> Row:
    initiative = get_initiative(db, initiative_code)
    if initiative["status"] == "cancelled":
        raise ConflictError(f"initiative {initiative_code} is cancelled")
    worker = worker_code(worker)
    if type(attended) is not bool:
        raise ConflictError("attended must be true or false")
    mins = require_count(minutes, "minutes", 0, 1440)
    if not attended and mins:
        raise ConflictError("a worker who did not attend has no minutes")
    existing = db.query_one(
        "SELECT id FROM people2_participation WHERE initiative_id = ? AND worker_code = ?",
        (initiative["id"], worker),
    )
    if existing:
        raise ConflictError(f"worker {worker} already recorded for initiative {initiative_code}")
    if attended:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM people2_participation"
            " WHERE initiative_id = ? AND attended = 1",
            (initiative["id"],),
        )
        if row and int(row["n"]) >= int(initiative["capacity"]):
            raise ConflictError(
                f"initiative {initiative_code} is at capacity {initiative['capacity']}"
            )
    row_id = insert_child_row(
        db,
        "people2_participation",
        {
            "initiative_id": int(initiative["id"]),
            "worker_code": worker,
            "attended": 1 if attended else 0,
            "minutes": mins,
        },
    )
    if initiative["status"] == "planned":
        db.execute(
            "UPDATE people2_initiatives SET status = 'held' WHERE id = ?",
            (initiative["id"],),
        )
    audit_row(
        db,
        actor,
        "people2_initiative.participation",
        "people2_initiative",
        int(initiative["id"]),
        {"code": initiative_code, "worker": worker, "attended": attended},
    )
    return {
        "id": row_id,
        "initiative_code": initiative_code,
        "worker_code": worker,
        "attended": 1 if attended else 0,
        "minutes": mins,
    }


def wellbeing_summary(db: Database, code: str) -> Row:
    programme = get_wellbeing_programme(db, code)
    row = db.query_one(
        "SELECT COUNT(DISTINCT i.id) AS initiatives,"
        " COUNT(DISTINCT CASE WHEN pa.attended = 1 THEN pa.worker_code END)"
        "   AS participants,"
        " COALESCE(SUM(CASE WHEN pa.attended = 1 THEN 1 ELSE 0 END), 0)"
        "   AS attendances,"
        " COALESCE(SUM(pa.minutes), 0) AS minutes"
        " FROM people2_initiatives i"
        " LEFT JOIN people2_participation pa ON pa.initiative_id = i.id"
        " WHERE i.programme_id = ?",
        (programme["id"],),
    )
    participants = int(row["participants"]) if row else 0
    spend = programme_spend_cents(db, int(programme["id"]))
    target = int(programme["target_participants"])
    return {
        **programme,
        "initiatives": int(row["initiatives"]) if row else 0,
        "participants": participants,
        "attendances": int(row["attendances"]) if row else 0,
        "participation_minutes": int(row["minutes"]) if row else 0,
        "spend_cents": spend,
        "budget_used_bps": ratio_bps(spend, int(programme["budget_cents"])),
        "target_reached_bps": ratio_bps(participants, target),
        "cost_per_participant_cents": round_div(spend, participants) if participants else 0,
    }
