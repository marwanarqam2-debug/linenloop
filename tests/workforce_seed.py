"""Shared seeding for the workforce round tests.

Factories seed through domain functions, like conftest, so a
signature change touches this file instead of every workforce test.
"""

from __future__ import annotations

from typing import Any

from conftest import ACTOR
from linenloop import plants, roster, staff
from linenloop import skills_matrix as skills
from linenloop.db import Database, Row


def make_plant(db: Database, code: str = "NORTH") -> Row:
    return plants.add_plant(db, ACTOR, code, f"{code.title()} plant")


def make_staff(db: Database, code: str, role: str = "washer_operator", **kwargs: Any) -> Row:
    kwargs.setdefault("plant_code", "NORTH")
    kwargs.setdefault("hourly_rate_cents", 2000)
    kwargs.setdefault("weekly_contract_minutes", 2400)
    kwargs.setdefault("started_on", "2020-01-01")
    return staff.add_staff(db, ACTOR, code, code.title(), role, **kwargs)


def make_skill(db: Database, code: str = "WASH", category: str = "machine") -> Row:
    return skills.add_skill(db, ACTOR, code, code.title(), category)


def assess(
    db: Database,
    staff_code: str,
    level: int,
    on: str = "2027-01-04",
    expires: str | None = None,
    skill_code: str = "WASH",
) -> Row:
    return skills.assess_skill(db, ACTOR, staff_code, skill_code, level, on, expires)


def roster_shift(
    db: Database,
    code: str,
    staff_code: str,
    starts: str,
    ends: str,
    role: str = "washer_operator",
    status: str = "confirmed",
    break_minutes: int = 30,
) -> Row:
    """A roster shift moved to ``status`` through the real transitions."""
    shift = roster.assign_shift(
        db, ACTOR, code, staff_code, role, starts, ends, break_minutes, plant_code="NORTH"
    )
    if status in ("confirmed", "completed", "no_show"):
        shift = roster.set_shift_status(db, ACTOR, code, "confirmed")
    if status in ("completed", "no_show"):
        shift = roster.set_shift_status(db, ACTOR, code, status)
    return shift


def seed_plant_staff(db: Database, *codes: str, **kwargs: Any) -> None:
    make_plant(db)
    for code in codes:
        make_staff(db, code, **kwargs)
