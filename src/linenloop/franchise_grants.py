"""Territory grants and plant assignments: who operates what, when.

Grants reference existing ``territories``, assignments existing
``plants``. An exclusive grant conflicts with any overlapping grant
of the same territory to another agreement; shared grants coexist; a
plant has at most one franchise operator at a time. Overlap uses
effective ends, so ending frees the future without rewriting the
past. Dates must sit inside the agreement term.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.franchise_agreements import get_agreement
from linenloop.franchise_common import parse_on
from linenloop.plants import get_plant
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.territories import get_territory

EXCLUSIVITIES = ("exclusive", "shared")
GRANT_STATUSES = ("active", "ended")
_GRANT_SELECT = (
    "SELECT g.*, a.code AS agreement_code, f.code AS franchisee_code, "
    "t.code AS territory_code FROM franchise_territory_grants g "
    "JOIN franchise_agreements a ON a.id = g.agreement_id "
    "JOIN franchisees f ON f.id = a.franchisee_id "
    "JOIN territories t ON t.id = g.territory_id"
)
_ASSIGN_SELECT = (
    "SELECT g.*, a.code AS agreement_code, f.code AS franchisee_code, "
    "p.code AS plant_code FROM franchise_plant_assignments g "
    "JOIN franchise_agreements a ON a.id = g.agreement_id "
    "JOIN franchisees f ON f.id = a.franchisee_id "
    "JOIN plants p ON p.id = g.plant_id"
)


def _term_window(agreement: Row, starts: date, ends: date, label: str) -> None:
    if agreement["status"] not in ("draft", "active", "suspended"):
        raise StateError(
            f"agreement {agreement['code']} is {agreement['status']}; it cannot take a {label}"
        )
    term_start = date.fromisoformat(str(agreement["starts_on"]))
    term_end = date.fromisoformat(str(agreement["ends_on"]))
    if ends < starts:
        raise ValidationError(f"{label} end must not be before its start")
    if starts < term_start or ends > term_end:
        raise ValidationError(
            f"{label} {starts}..{ends} is outside the agreement term {term_start}..{term_end}"
        )


def grant_conflicts(
    db: Database,
    territory_code: str,
    agreement_code: str,
    exclusivity: str,
    starts_on: str,
    ends_on: str,
) -> list[Row]:
    exclusivity = v.require_choice(exclusivity, EXCLUSIVITIES, "exclusivity")
    starts, ends = parse_on(starts_on, "grant start"), parse_on(ends_on, "grant end")
    territory = get_territory(db, territory_code)
    agreement = get_agreement(db, agreement_code)
    rows = db.query(
        _GRANT_SELECT + " WHERE g.territory_id = ? AND g.starts_on <= ? "
        "AND COALESCE(g.ended_on, g.ends_on) >= ? ORDER BY g.code",
        (territory["id"], ends.isoformat(), starts.isoformat()),
    )
    conflicts = []
    for row in rows:
        same_agreement = int(row["agreement_id"]) == int(agreement["id"])
        if same_agreement or exclusivity == "exclusive" or row["exclusivity"] == "exclusive":
            conflicts.append(row)
    return conflicts


@mutation
def add_grant(
    db: Database,
    actor: str,
    code: str,
    agreement_code: str,
    territory_code: str,
    exclusivity: str,
    starts_on: str,
    ends_on: str,
) -> Row:
    code = v.require_code(code, "grant code")
    exclusivity = v.require_choice(exclusivity, EXCLUSIVITIES, "exclusivity")
    starts, ends = parse_on(starts_on, "grant start"), parse_on(ends_on, "grant end")
    agreement = get_agreement(db, agreement_code)
    _term_window(agreement, starts, ends, "grant")
    territory = get_territory(db, territory_code)
    if territory["status"] == "retired":
        raise StateError(f"territory {territory_code} is retired; it cannot be granted")
    conflicts = grant_conflicts(db, territory_code, agreement_code, exclusivity, starts_on, ends_on)
    if conflicts:
        first = conflicts[0]
        raise ConflictError(
            f"territory {territory_code} grant conflicts with {first['code']} "
            f"({first['exclusivity']}, agreement {first['agreement_code']}, "
            f"{first['starts_on']}..{first['ended_on'] or first['ends_on']})"
        )
    ensure_new_code(db, "franchise_territory_grants", code, "territory grant")
    cursor = db.execute(
        "INSERT INTO franchise_territory_grants (code, agreement_id, territory_id,"
        " exclusivity, starts_on, ends_on, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            agreement["id"],
            territory["id"],
            exclusivity,
            starts.isoformat(),
            ends.isoformat(),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "franchise_grant.add",
        "franchise_territory_grant",
        int(cursor.lastrowid or 0),
        {
            "code": code,
            "agreement": agreement_code,
            "territory": territory_code,
            "exclusivity": exclusivity,
        },
    )
    return get_grant(db, code)


def get_grant(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, _GRANT_SELECT + " WHERE g.code = ?", code, "territory grant", "grant code"
    )


def list_grants(
    db: Database,
    status: str | None = None,
    territory_code: str | None = None,
    agreement_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    checked = v.check_listing(limit, status, GRANT_STATUSES)
    return list_select(
        db,
        _GRANT_SELECT,
        "g.code",
        limit,
        ("g.status", checked),
        ("t.code", territory_code),
        ("a.code", agreement_code),
    )


def _end(
    db: Database, actor: str, table: str, entity: str, row: Row, ended_on: str, reason: str
) -> None:
    ended = parse_on(ended_on, "ended date")
    reason = v.require_text(reason, "end reason")
    if row["status"] != "active":
        raise StateError(f"{entity} {row['code']} is {row['status']}; only active ones end")
    starts = date.fromisoformat(str(row["starts_on"]))
    ends = date.fromisoformat(str(row["ends_on"]))
    if not starts <= ended <= ends:
        raise ValidationError(f"ended date {ended_on} is outside {starts}..{ends}")
    db.execute(
        f"UPDATE {table} SET status = 'ended', ended_on = ?, end_reason = ? "  # noqa: S608
        "WHERE id = ?",
        (ended.isoformat(), reason, row["id"]),
    )
    db.audit(
        actor,
        f"{entity}.end",
        entity,
        int(row["id"]),
        {"code": row["code"], "ended_on": ended.isoformat(), "reason": reason},
    )


@mutation
def end_grant(db: Database, actor: str, code: str, ended_on: str, reason: str) -> Row:
    row = get_grant(db, code)
    _end(
        db, actor, "franchise_territory_grants", "franchise_territory_grant", row, ended_on, reason
    )
    return get_grant(db, code)


@mutation
def assign_plant(
    db: Database,
    actor: str,
    code: str,
    agreement_code: str,
    plant_code: str,
    starts_on: str,
    ends_on: str,
) -> Row:
    """Assign a plant to one franchise operator for a stated window."""
    code = v.require_code(code, "assignment code")
    starts, ends = parse_on(starts_on, "assignment start"), parse_on(ends_on, "assignment end")
    agreement = get_agreement(db, agreement_code)
    _term_window(agreement, starts, ends, "plant assignment")
    plant = get_plant(db, plant_code)
    if plant["status"] != "active":
        raise StateError(f"plant {plant_code} is {plant['status']}; assignment needs active")
    clash = db.query_one(
        _ASSIGN_SELECT + " WHERE g.plant_id = ? AND g.starts_on <= ? "
        "AND COALESCE(g.ended_on, g.ends_on) >= ? ORDER BY g.code",
        (plant["id"], ends.isoformat(), starts.isoformat()),
    )
    if clash:
        raise ConflictError(
            f"plant {plant_code} is already operated under {clash['code']} "
            f"(agreement {clash['agreement_code']}, "
            f"{clash['starts_on']}..{clash['ended_on'] or clash['ends_on']})"
        )
    ensure_new_code(db, "franchise_plant_assignments", code, "plant assignment")
    cursor = db.execute(
        "INSERT INTO franchise_plant_assignments (code, agreement_id, plant_id,"
        " starts_on, ends_on, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            agreement["id"],
            plant["id"],
            starts.isoformat(),
            ends.isoformat(),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "franchise_plant_assignment.add",
        "franchise_plant_assignment",
        int(cursor.lastrowid or 0),
        {"code": code, "agreement": agreement_code, "plant": plant_code},
    )
    return get_assignment(db, code)


def get_assignment(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, _ASSIGN_SELECT + " WHERE g.code = ?", code, "plant assignment", "assignment code"
    )


def list_assignments(
    db: Database,
    status: str | None = None,
    plant_code: str | None = None,
    agreement_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    checked = v.check_listing(limit, status, GRANT_STATUSES)
    return list_select(
        db,
        _ASSIGN_SELECT,
        "g.code",
        limit,
        ("g.status", checked),
        ("p.code", plant_code),
        ("a.code", agreement_code),
    )


@mutation
def end_assignment(db: Database, actor: str, code: str, ended_on: str, reason: str) -> Row:
    row = get_assignment(db, code)
    _end(
        db,
        actor,
        "franchise_plant_assignments",
        "franchise_plant_assignment",
        row,
        ended_on,
        reason,
    )
    return get_assignment(db, code)


def operator_on(db: Database, plant_code: str, on: str) -> Row | None:
    day = parse_on(on, "date")
    plant = get_plant(db, plant_code)
    return db.query_one(
        _ASSIGN_SELECT + " WHERE g.plant_id = ? AND g.starts_on <= ? "
        "AND COALESCE(g.ended_on, g.ends_on) >= ?",
        (plant["id"], day.isoformat(), day.isoformat()),
    )
