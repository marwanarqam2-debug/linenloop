"""Skills matrix: levels, requirements, expiry-aware gaps."""

from __future__ import annotations

from datetime import date

import pytest

from conftest import ACTOR
from linenloop import skills_gaps as gaps
from linenloop import skills_matrix as skills
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from workforce_seed import assess, make_plant, make_skill, make_staff, seed_plant_staff


@pytest.fixture()
def seeded(db: Database) -> None:
    seed_plant_staff(db, "WSH-1", "WSH-2", "WSH-3")
    make_skill(db)


def test_skill_add_list_retire(db: Database) -> None:
    row = make_skill(db)
    assert row["status"] == "active" and row["category"] == "machine"
    assert [r["code"] for r in skills.list_skills(db)] == ["WASH"]
    assert skills.retire_skill(db, ACTOR, "WASH")["status"] == "retired"
    with pytest.raises(StateError, match="already retired"):
        skills.retire_skill(db, ACTOR, "WASH")
    with pytest.raises(NotFoundError) as caught:
        skills.get_skill(db, "NOPE")
    assert caught.value.code == "not_found" and caught.value.exit_status == 2


@pytest.mark.parametrize("category", ["alchemy", "", "MACHINE "])
def test_skill_category_validation(db: Database, category: str) -> None:
    if category == "MACHINE ":
        assert skills.add_skill(db, ACTOR, "WASH", "Wash", category)["category"] == "machine"
    else:
        with pytest.raises(ValidationError, match="category"):
            skills.add_skill(db, ACTOR, "WASH", "Wash", category)


def test_duplicate_skill_code_conflicts(db: Database) -> None:
    make_skill(db)
    with pytest.raises(ConflictError, match="already exists"):
        make_skill(db)


def test_assessment_latest_governs_and_expiry_zeroes(db: Database, seeded: None) -> None:
    assess(db, "WSH-1", 2, "2027-01-04", "2027-06-30")
    assess(db, "WSH-1", 4, "2027-02-01", "2027-03-31")
    row = db.query_one("SELECT id FROM staff WHERE code = 'WSH-1'")
    member_id = int(row["id"]) if row else 0
    skill_id = int(skills.get_skill(db, "WASH")["id"])
    assert skills.held_level(db, member_id, skill_id, date(2027, 1, 15))["level"] == 2
    assert skills.held_level(db, member_id, skill_id, date(2027, 3, 1)) == {
        "level": 4,
        "assessed_level": 4,
        "state": "current",
        "expires_on": "2027-03-31",
        "assessed_on": "2027-02-01",
    }
    expired = skills.held_level(db, member_id, skill_id, date(2027, 4, 1))
    assert expired["level"] == 0 and expired["state"] == "expired"
    assert expired["assessed_level"] == 4
    missing = skills.held_level(db, member_id, skill_id, date(2026, 12, 31))
    assert missing["state"] == "missing" and missing["level"] == 0


@pytest.mark.parametrize("level", [0, 6, -1])
def test_assessment_level_bounds(db: Database, seeded: None, level: int) -> None:
    with pytest.raises(ValidationError, match="skill level"):
        assess(db, "WSH-1", level)


def test_assessment_guards(db: Database, seeded: None) -> None:
    assess(db, "WSH-1", 3)
    with pytest.raises(ConflictError, match="already has"):
        assess(db, "WSH-1", 4)
    with pytest.raises(ValidationError, match="expiry must be after"):
        assess(db, "WSH-2", 3, "2027-01-04", "2027-01-04")
    with pytest.raises(ValidationError, match="before the staff member started"):
        assess(db, "WSH-2", 3, "2019-12-31")


def _requirement(db: Database, min_holders: int = 2, plant: str | None = "NORTH") -> None:
    skills.add_requirement(
        db,
        ACTOR,
        "REQ-WASH",
        "WASH",
        "washer_operator",
        3,
        "2027-01-01",
        plant_code=plant,
        min_holders=min_holders,
    )


def test_gap_report_counts_holders_expired_below_missing(db: Database, seeded: None) -> None:
    _requirement(db, min_holders=2)
    assess(db, "WSH-1", 4)
    assess(db, "WSH-2", 5, "2027-01-04", "2027-02-28")  # expired by as-of
    assess(db, "WSH-3", 2)  # below level 3
    rows = gaps.gap_report(db, "2027-03-01")
    assert rows == [
        {
            "requirement_code": "REQ-WASH",
            "skill_code": "WASH",
            "role": "washer_operator",
            "plant_code": "NORTH",
            "min_level": 3,
            "min_holders": 2,
            "eligible": 3,
            "holders": 1,
            "expired": 1,
            "below_level": 1,
            "missing": 0,
            "shortfall": 1,
            "coverage_bps": 3333,
            "state": "gap",
        }
    ]
    # Before the expiry the same matrix was met.
    assert gaps.gap_report(db, "2027-02-01")[0]["state"] == "met"


def test_gap_report_plant_scope_and_effective_window(db: Database) -> None:
    make_plant(db)
    make_plant(db, "SOUTH")
    make_staff(db, "WSH-1")
    make_staff(db, "WSH-9", plant_code="SOUTH")
    make_skill(db)
    _requirement(db, min_holders=1)
    assess(db, "WSH-9", 5)  # right level, wrong plant: does not count
    row = gaps.gap_report(db, "2027-03-01")[0]
    assert (row["eligible"], row["holders"], row["shortfall"]) == (1, 0, 1)
    # Not yet effective, and filtered out by plant, both read empty.
    assert gaps.gap_report(db, "2026-12-31") == []
    assert gaps.gap_report(db, "2027-03-01", plant_code="SOUTH") == []


def test_person_gaps_name_deficits(db: Database, seeded: None) -> None:
    _requirement(db)
    assess(db, "WSH-1", 4)
    assess(db, "WSH-2", 1)
    rows = gaps.person_gaps(db, "2027-03-01")
    assert [(r["staff_code"], r["held_level"], r["deficit"], r["state"]) for r in rows] == [
        ("WSH-2", 1, 2, "current"),
        ("WSH-3", 0, 3, "missing"),
    ]


def test_staff_matrix_strictest_requirement_wins(db: Database, seeded: None) -> None:
    _requirement(db, min_holders=1)
    skills.add_requirement(
        db, ACTOR, "REQ-WASH-ALL", "WASH", "washer_operator", 2, "2027-01-01", min_holders=1
    )
    skills.add_skill(db, ACTOR, "FOLD", "Folding", "quality")
    assess(db, "WSH-1", 3)
    rows = {row["skill_code"]: row for row in gaps.staff_matrix(db, "WSH-1", "2027-03-01")}
    assert rows["WASH"]["required_level"] == 3 and rows["WASH"]["deficit"] == 0
    assert rows["FOLD"]["required_level"] == 0 and rows["FOLD"]["state"] == "missing"


def test_expiring_skills_latest_only(db: Database, seeded: None) -> None:
    assess(db, "WSH-1", 3, "2027-01-04", "2027-03-20")
    assess(db, "WSH-1", 4, "2027-02-01", "2027-12-31")  # supersedes
    assess(db, "WSH-2", 3, "2027-01-04", "2027-03-10")
    assess(db, "WSH-3", 3, "2027-01-04", "2027-02-01")  # already expired, stays in
    rows = gaps.expiring_skills(db, "2027-03-01", 30)
    assert [(r["staff_code"], r["days_left"]) for r in rows] == [("WSH-3", -28), ("WSH-2", 9)]


def test_retire_skill_blocked_by_live_requirement(db: Database, seeded: None) -> None:
    _requirement(db)
    with pytest.raises(ConflictError, match="active requirement"):
        skills.retire_skill(db, ACTOR, "WASH")
    skills.retire_requirement(db, ACTOR, "REQ-WASH")
    assert skills.retire_skill(db, ACTOR, "WASH")["status"] == "retired"
    with pytest.raises(StateError, match="retired"):
        assess(db, "WSH-1", 3)


def test_requirement_validation(db: Database, seeded: None) -> None:
    with pytest.raises(ValidationError, match="role"):
        skills.add_requirement(db, ACTOR, "R1", "WASH", "wizard", 3, "2027-01-01")
    with pytest.raises(ValidationError, match="minimum holders"):
        skills.add_requirement(
            db, ACTOR, "R1", "WASH", "washer_operator", 3, "2027-01-01", min_holders=0
        )
    with pytest.raises(ValidationError, match="effective to"):
        skills.add_requirement(
            db, ACTOR, "R1", "WASH", "washer_operator", 3, "2027-02-01", effective_to="2027-01-01"
        )


def test_matrix_summary(db: Database, seeded: None) -> None:
    _requirement(db, min_holders=2)
    assess(db, "WSH-1", 4, "2027-01-04", "2027-03-15")
    summary = gaps.matrix_summary(db, "2027-03-01")
    assert summary == {
        "as_of": "2027-03-01",
        "requirements": 1,
        "met": 0,
        "gaps": 1,
        "holder_shortfall": 1,
        "people_below": 2,
        "expiring_60d": 1,
    }


def test_skill_problems_wording(db: Database, seeded: None) -> None:
    from linenloop.staff import get_staff

    assess(db, "WSH-1", 2)
    assess(db, "WSH-2", 5, "2027-01-04", "2027-02-01")
    skill_id = int(skills.get_skill(db, "WASH")["id"])
    on = date(2027, 3, 1)
    assert skills.skill_problems(db, get_staff(db, "WSH-1"), skill_id, 3, on, "WASH") == [
        "skill WASH level 2 below required 3"
    ]
    assert skills.skill_problems(db, get_staff(db, "WSH-2"), skill_id, 3, on, "WASH") == [
        "skill WASH expired on 2027-02-01 (level 3 required)"
    ]
    assert skills.skill_problems(db, get_staff(db, "WSH-3"), skill_id, 3, on, "WASH") == [
        "missing skill WASH (level 3 required)"
    ]
    assert skills.skill_problems(db, get_staff(db, "WSH-3"), None, 3, on) == []


def test_succession_and_coverage(db: Database, seeded: None) -> None:
    from linenloop.workforce_reports import coverage_by_plant, succession_risks

    _requirement(db, min_holders=2)
    assess(db, "WSH-1", 4)
    risks = succession_risks(db, "2027-03-01")
    assert [(r["skill_code"], r["holders"], r["slack"], r["risk"]) for r in risks] == [
        ("WASH", 1, -1, "critical")
    ]
    assess(db, "WSH-2", 3)
    risks = succession_risks(db, "2027-03-01")
    assert risks[0]["risk"] == "fragile" and risks[0]["slack"] == 0
    assess(db, "WSH-3", 5)
    assert succession_risks(db, "2027-03-01") == []
    coverage = coverage_by_plant(db, "2027-03-01")
    assert coverage == [
        {
            "plant_code": "NORTH",
            "requirements": 1,
            "met": 1,
            "gaps": 0,
            "eligible": 3,
            "holders": 3,
            "shortfall": 0,
            "coverage_bps": 10000,
        }
    ]
