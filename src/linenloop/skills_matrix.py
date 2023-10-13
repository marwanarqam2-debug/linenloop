"""Skills matrix: assessed levels against role/plant requirements.

Training says a course was passed; a skill says how well a person can
do the work today, on a five-point assessed scale, and when that
assessment stops counting. Requirements state the minimum level and
how many holders a role (optionally at one plant) needs, effective
from a date, so a gap report can be re-run as of any day and answer
the same way. The latest assessment on or before the as-of date
governs; an expired assessment holds nothing, however senior it was.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.plants import get_plant
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_coded,
)
from linenloop.staff import STAFF_ROLES, get_staff
from linenloop.workforce_common import SKILL_CATEGORIES, bps_of, require_level

SKILL_STATUSES = ("active", "retired")
REQUIREMENT_STATUSES = ("active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {"active": ("retired",), "retired": ()}
_SKILL_SELECT = "SELECT * FROM workforce_skills WHERE code = ?"
_REQ_SELECT = (
    "SELECT r.*, s.code AS skill_code, s.name AS skill_name, p.code AS plant_code"
    " FROM skill_requirements r JOIN workforce_skills s ON s.id = r.skill_id"
    " LEFT JOIN plants p ON p.id = r.plant_id"
)


@mutation
def add_skill(
    db: Database, actor: str, code: str, name: str, category: str = "other", description: str = ""
) -> Row:
    code = v.require_code(code, "skill code")
    category = v.require_choice(category, SKILL_CATEGORIES, "skill category")
    ensure_new_code(db, "workforce_skills", code, "skill")
    cursor = db.execute(
        "INSERT INTO workforce_skills (code, name, category, description, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            category,
            v.optional_text(description, "description"),
            utc_now(),
        ),
    )
    db.audit(
        actor, "workforce.skill_add", "workforce_skill", int(cursor.lastrowid or 0), {"code": code}
    )
    return get_skill(db, code)


def get_skill(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SKILL_SELECT, code, "skill", "skill code")


def list_skills(
    db: Database, status: str | None = None, category: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, SKILL_STATUSES)
    if category is not None:
        category = v.require_choice(category, SKILL_CATEGORIES, "skill category")
    return list_coded(db, "workforce_skills", limit, ("status", status), ("category", category))


@mutation
def retire_skill(db: Database, actor: str, code: str) -> Row:
    skill = get_skill(db, code)
    check_transition(str(skill["status"]), "retired", _TRANSITIONS, "skill", code)
    # Retiring a skill with live requirements would silently erase a
    # staffing standard; the requirements must be retired first.
    live = db.query_one(
        "SELECT COUNT(*) AS n FROM skill_requirements WHERE skill_id = ? AND status = 'active'",
        (skill["id"],),
    )
    if live and int(live["n"]):
        raise ConflictError(f"skill {code} still has {live['n']} active requirement(s)")
    db.execute("UPDATE workforce_skills SET status = 'retired' WHERE id = ?", (skill["id"],))
    db.audit(actor, "workforce.skill_retire", "workforce_skill", int(skill["id"]), {"code": code})
    return get_skill(db, code)


@mutation
def assess_skill(
    db: Database,
    actor: str,
    staff_code: str,
    skill_code: str,
    level: int,
    assessed_on: str,
    expires_on: str | None = None,
    assessor: str = "",
    evidence: str = "",
) -> Row:
    member, skill = get_staff(db, staff_code), get_skill(db, skill_code)
    if member["status"] == "left":
        raise StateError(f"{staff_code} has left; skills cannot be assessed for them")
    if skill["status"] != "active":
        raise StateError(f"skill {skill_code} is retired; assessments are closed")
    level = require_level(level)
    assessed = v.parse_date(assessed_on, "assessment date")
    if member["started_on"] and assessed.isoformat() < str(member["started_on"]):
        raise ValidationError("assessment date is before the staff member started")
    expires = v.parse_date(expires_on, "expiry date") if expires_on else None
    if expires is not None and expires <= assessed:
        raise ValidationError("skill expiry must be after the assessment date")
    clash = db.query_one(
        "SELECT id FROM staff_skills WHERE staff_id = ? AND skill_id = ? AND assessed_on = ?",
        (member["id"], skill["id"], assessed.isoformat()),
    )
    if clash:
        raise ConflictError(f"{staff_code} already has a {skill_code} assessment on {assessed_on}")
    cursor = db.execute(
        "INSERT INTO staff_skills (staff_id, skill_id, level, assessed_on, expires_on,"
        " assessor, evidence, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            member["id"],
            skill["id"],
            level,
            assessed.isoformat(),
            expires.isoformat() if expires else None,
            v.optional_text(assessor, "assessor", 100),
            v.optional_text(evidence, "evidence"),
            utc_now(),
        ),
    )
    record_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "workforce.skill_assess",
        "staff_skill",
        record_id,
        {"staff": staff_code, "skill": skill_code, "level": level},
    )
    return get_assessment(db, record_id)


def get_assessment(db: Database, record_id: int) -> Row:
    row = db.query_one(
        "SELECT a.*, s.code AS staff_code, k.code AS skill_code FROM staff_skills a"
        " JOIN staff s ON s.id = a.staff_id JOIN workforce_skills k ON k.id = a.skill_id"
        " WHERE a.id = ?",
        (record_id,),
    )
    if row is None:
        raise NotFoundError(f"no such skill assessment: {record_id}")
    return row


def list_assessments(
    db: Database, staff_code: str | None = None, skill_code: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT a.*, s.code AS staff_code, k.code AS skill_code FROM staff_skills a"
        " JOIN staff s ON s.id = a.staff_id JOIN workforce_skills k ON k.id = a.skill_id"
        " WHERE (? IS NULL OR s.code = ?) AND (? IS NULL OR k.code = ?)"
        " ORDER BY a.assessed_on DESC, a.id DESC LIMIT ?",
        (staff_code, staff_code, skill_code, skill_code, limit),
    )


def held_level(db: Database, staff_id: int, skill_id: int, on: date) -> Row:
    """Effective level on ``on``: latest assessment, expiry applied.

    Returns level 0 with a state naming why -- ``missing`` (never or
    not yet assessed), ``expired`` (assessed but lapsed) or
    ``current`` -- because a gap report that cannot tell a lapsed
    expert from a novice sends training money to the wrong place.
    """
    row = db.query_one(
        "SELECT * FROM staff_skills WHERE staff_id = ? AND skill_id = ?"
        " AND assessed_on <= ? ORDER BY assessed_on DESC, id DESC LIMIT 1",
        (staff_id, skill_id, on.isoformat()),
    )
    if row is None:
        return {
            "level": 0,
            "assessed_level": 0,
            "state": "missing",
            "expires_on": None,
            "assessed_on": None,
        }
    expired = bool(row["expires_on"]) and str(row["expires_on"]) < on.isoformat()
    return {
        "level": 0 if expired else int(row["level"]),
        "assessed_level": int(row["level"]),
        "state": "expired" if expired else "current",
        "expires_on": row["expires_on"],
        "assessed_on": row["assessed_on"],
    }


def skill_problems(
    db: Database, member: Row, skill_id: int | None, min_level: int, on: date, skill_code: str = ""
) -> list[str]:
    """Why ``member`` fails a skill gate on ``on``; empty means passes."""
    if skill_id is None:
        return []
    held = held_level(db, int(member["id"]), skill_id, on)
    if int(held["level"]) >= min_level:
        return []
    label = skill_code or f"skill {skill_id}"
    if held["state"] == "expired":
        return [f"skill {label} expired on {held['expires_on']} (level {min_level} required)"]
    if held["state"] == "missing":
        return [f"missing skill {label} (level {min_level} required)"]
    return [f"skill {label} level {held['level']} below required {min_level}"]


@mutation
def add_requirement(
    db: Database,
    actor: str,
    code: str,
    skill_code: str,
    role: str,
    min_level: int,
    effective_from: str,
    plant_code: str | None = None,
    min_holders: int = 1,
    effective_to: str | None = None,
) -> Row:
    code = v.require_code(code, "requirement code")
    skill = get_skill(db, skill_code)
    if skill["status"] != "active":
        raise StateError(f"skill {skill_code} is retired; requirements are closed")
    role = v.require_choice(role, STAFF_ROLES, "role")
    starts = v.parse_date(effective_from, "effective from")
    ends = v.parse_date(effective_to, "effective to") if effective_to else None
    if ends is not None and ends < starts:
        raise ValidationError("effective to must not be before effective from")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    ensure_new_code(db, "skill_requirements", code, "skill requirement")
    cursor = db.execute(
        "INSERT INTO skill_requirements (code, skill_id, role, plant_id, min_level,"
        " min_holders, effective_from, effective_to, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            skill["id"],
            role,
            plant_id,
            require_level(min_level, "minimum level"),
            v.require_int(min_holders, "minimum holders", 1, 10000),
            starts.isoformat(),
            ends.isoformat() if ends else None,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "workforce.requirement_add",
        "skill_requirement",
        int(cursor.lastrowid or 0),
        {"code": code, "skill": skill_code, "role": role},
    )
    return get_requirement(db, code)


def get_requirement(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{_REQ_SELECT} WHERE r.code = ?", code, "skill requirement", "requirement code"
    )


def list_requirements(
    db: Database,
    role: str | None = None,
    plant_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, REQUIREMENT_STATUSES)
    if role is not None:
        role = v.require_choice(role, STAFF_ROLES, "role")
    return db.query(
        f"{_REQ_SELECT} WHERE (? IS NULL OR r.role = ?) AND (? IS NULL OR p.code = ?)"
        " AND (? IS NULL OR r.status = ?) ORDER BY r.code LIMIT ?",
        (role, role, plant_code, plant_code, status, status, limit),
    )


@mutation
def retire_requirement(db: Database, actor: str, code: str) -> Row:
    requirement = get_requirement(db, code)
    check_transition(str(requirement["status"]), "retired", _TRANSITIONS, "requirement", code)
    db.execute(
        "UPDATE skill_requirements SET status = 'retired' WHERE id = ?", (requirement["id"],)
    )
    db.audit(
        actor,
        "workforce.requirement_retire",
        "skill_requirement",
        int(requirement["id"]),
        {"code": code},
    )
    return get_requirement(db, code)


def _effective_requirements(
    db: Database, on: date, role: str | None, plant_code: str | None
) -> list[Row]:
    return db.query(
        f"{_REQ_SELECT} WHERE r.status = 'active' AND r.effective_from <= ?"
        " AND (r.effective_to IS NULL OR r.effective_to >= ?)"
        " AND (? IS NULL OR r.role = ?) AND (? IS NULL OR p.code = ? OR r.plant_id IS NULL)"
        " ORDER BY r.code",
        (on.isoformat(), on.isoformat(), role, role, plant_code, plant_code),
    )


def _eligible_staff(db: Database, requirement: Row) -> list[Row]:
    # A plant-scoped requirement counts only that plant's people; an
    # unscoped one counts the whole role wherever they are based.
    return db.query(
        "SELECT s.*, p.code AS plant_code FROM staff s LEFT JOIN plants p ON p.id = s.plant_id"
        " WHERE s.status = 'active' AND s.role = ?"
        " AND (? IS NULL OR s.plant_id = ?) ORDER BY s.code",
        (requirement["role"], requirement["plant_id"], requirement["plant_id"]),
    )


def gap_report(
    db: Database, as_of: str, role: str | None = None, plant_code: str | None = None
) -> list[Row]:
    """Required-vs-held per effective requirement, expiry-aware.

    One row per requirement: eligible people, holders at or above the
    minimum level, the holder shortfall against ``min_holders``, and
    coverage of the eligible pool. A requirement is a gap when the
    shortfall is positive, however many people nearly hold it.
    """
    on = v.parse_date(as_of, "as-of date")
    if role is not None:
        role = v.require_choice(role, STAFF_ROLES, "role")
    if plant_code:
        get_plant(db, plant_code)
    rows: list[Row] = []
    for requirement in _effective_requirements(db, on, role, plant_code):
        people = _eligible_staff(db, requirement)
        holders = expired = below = missing = 0
        for person in people:
            held = held_level(db, int(person["id"]), int(requirement["skill_id"]), on)
            if int(held["level"]) >= int(requirement["min_level"]):
                holders += 1
            elif held["state"] == "expired":
                expired += 1
            elif held["state"] == "missing":
                missing += 1
            else:
                below += 1
        shortfall = max(0, int(requirement["min_holders"]) - holders)
        rows.append(
            {
                "requirement_code": requirement["code"],
                "skill_code": requirement["skill_code"],
                "role": requirement["role"],
                "plant_code": requirement["plant_code"] or "-",
                "min_level": int(requirement["min_level"]),
                "min_holders": int(requirement["min_holders"]),
                "eligible": len(people),
                "holders": holders,
                "expired": expired,
                "below_level": below,
                "missing": missing,
                "shortfall": shortfall,
                "coverage_bps": bps_of(holders, len(people)),
                "state": "gap" if shortfall else "met",
            }
        )
    return rows


def person_gaps(
    db: Database, as_of: str, role: str | None = None, plant_code: str | None = None
) -> list[Row]:
    """Every eligible person below a requirement, with their deficit."""
    on = v.parse_date(as_of, "as-of date")
    if role is not None:
        role = v.require_choice(role, STAFF_ROLES, "role")
    rows: list[Row] = []
    for requirement in _effective_requirements(db, on, role, plant_code):
        for person in _eligible_staff(db, requirement):
            held = held_level(db, int(person["id"]), int(requirement["skill_id"]), on)
            if int(held["level"]) < int(requirement["min_level"]):
                rows.append(
                    {
                        "staff_code": person["code"],
                        "name": person["name"],
                        "role": person["role"],
                        "plant_code": person["plant_code"] or "-",
                        "skill_code": requirement["skill_code"],
                        "requirement_code": requirement["code"],
                        "required_level": int(requirement["min_level"]),
                        "held_level": int(held["level"]),
                        "assessed_level": int(held["assessed_level"]),
                        "deficit": int(requirement["min_level"]) - int(held["level"]),
                        "state": held["state"],
                        "expires_on": held["expires_on"],
                    }
                )
    return sorted(rows, key=lambda r: (str(r["skill_code"]), str(r["staff_code"])))


def staff_matrix(db: Database, staff_code: str, as_of: str) -> list[Row]:
    """One person's held level per active skill against their standard.

    The required level is the strictest effective requirement for the
    person's role at their plant (or unscoped); skills with no
    requirement for them still show, because cross-training depth is
    exactly what a supervisor scans this matrix for.
    """
    member = get_staff(db, staff_code)
    on = v.parse_date(as_of, "as-of date")
    requirements = _effective_requirements(db, on, str(member["role"]), None)
    required: dict[int, int] = {}
    for requirement in requirements:
        if requirement["plant_id"] is None or requirement["plant_id"] == member["plant_id"]:
            skill_id = int(requirement["skill_id"])
            required[skill_id] = max(required.get(skill_id, 0), int(requirement["min_level"]))
    rows: list[Row] = []
    for skill in list_skills(db, status="active", limit=10000):
        held = held_level(db, int(member["id"]), int(skill["id"]), on)
        need = required.get(int(skill["id"]), 0)
        rows.append(
            {
                "staff_code": staff_code,
                "skill_code": skill["code"],
                "category": skill["category"],
                "held_level": int(held["level"]),
                "assessed_level": int(held["assessed_level"]),
                "required_level": need,
                "deficit": max(0, need - int(held["level"])),
                "state": held["state"],
                "expires_on": held["expires_on"],
            }
        )
    return rows


def expiring_skills(db: Database, as_of: str, within_days: int = 60) -> list[Row]:
    """Current assessments expiring in the window, soonest first.

    Only each person's latest assessment per skill counts; a superseded
    assessment expiring is not news. Already-expired latest
    assessments stay in, like credential expiry reports elsewhere.
    """
    on = v.parse_date(as_of, "as-of date")
    rows = db.query(
        "SELECT s.code AS staff_code, k.code AS skill_code, a.level, a.expires_on"
        " FROM staff_skills a JOIN staff s ON s.id = a.staff_id"
        " JOIN workforce_skills k ON k.id = a.skill_id"
        " WHERE s.status = 'active' AND a.expires_on IS NOT NULL AND a.assessed_on <= ?"
        " AND NOT EXISTS (SELECT 1 FROM staff_skills newer WHERE newer.staff_id = a.staff_id"
        " AND newer.skill_id = a.skill_id AND newer.assessed_on > a.assessed_on"
        " AND newer.assessed_on <= ?) ORDER BY a.expires_on, s.code, k.code",
        (on.isoformat(), on.isoformat()),
    )
    return v.within_expiry_window(rows, on, within_days)


def matrix_summary(db: Database, as_of: str) -> Row:
    """Headline matrix health: requirements met, gaps, expiring soon."""
    gaps = gap_report(db, as_of)
    return {
        "as_of": as_of,
        "requirements": len(gaps),
        "met": sum(1 for row in gaps if row["state"] == "met"),
        "gaps": sum(1 for row in gaps if row["state"] == "gap"),
        "holder_shortfall": sum(int(row["shortfall"]) for row in gaps),
        "people_below": len(person_gaps(db, as_of)),
        "expiring_60d": len(expiring_skills(db, as_of, 60)),
    }
