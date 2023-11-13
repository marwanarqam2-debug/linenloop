"""Skill gap analysis: requirements coverage, person gaps, expiry."""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.plants import get_plant
from linenloop.skills_matrix import _REQ_SELECT, held_level, list_skills
from linenloop.staff import STAFF_ROLES, get_staff
from linenloop.workforce_common import bps_of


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
