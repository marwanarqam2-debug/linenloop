"""Seed shapes for the pharma round: plant, customer, grade, programme.

All codes are synthetic. Actors are role words (``processor``,
``submitter``, ``releaser``) so segregation-of-duties tests read as
the rule they exercise.
"""

from __future__ import annotations

from conftest import ACTOR, make_customer, make_item, make_plant
from linenloop import (
    pharma_batches,
    pharma_dose,
    pharma_gowning,
    pharma_grades,
    pharma_programmes,
    pharma_tests,
)
from linenloop.db import Database

PROCESSOR = "processor"
SUBMITTER = "submitter"
RELEASER = "releaser"
QA = "qa-lead"


def pharma_world(db: Database) -> None:
    """NORTH plant, PHM-01 customer, active grade B, sterile programme."""
    make_plant(db)
    make_customer(db, code="PHM-01", name="Synthetic Pharma", kind="other")
    make_item(db, code="COV-01", name="Coverall", category="gown")
    make_item(db, code="HOD-01", name="Hood", category="gown")
    make_item(db, code="BOT-01", name="Boots", category="gown")
    pharma_grades.add_grade(
        db,
        ACTOR,
        "GR-B",
        "Grade B",
        "eu_gmp",
        "B",
        352000,
        2930,
        10,
        air_changes_per_hour=40,
    )
    pharma_grades.set_grade_status(db, ACTOR, "GR-B", "active")
    pharma_programmes.add_programme(
        db,
        ACTOR,
        "PRG-B",
        "Grade B sterile sets",
        "PHM-01",
        "NORTH",
        "GR-B",
        "per_entry",
        240,
        2,
        4500,
        "2027-01-01",
        sterile_required=True,
    )
    pharma_programmes.add_garment(db, ACTOR, "PRG-B", "COV-01", "coverall", 1)
    pharma_programmes.add_garment(db, ACTOR, "PRG-B", "HOD-01", "hood", 1)
    pharma_programmes.add_garment(db, ACTOR, "PRG-B", "BOT-01", "boots", 2)
    pharma_programmes.set_programme_status(db, ACTOR, "PRG-B", "active")


def qualified_operator(db: Database, code: str = "QUAL-1") -> None:
    """OP-01 qualified for PRG-B after three consecutive passes."""
    pharma_gowning.add_qualification(db, ACTOR, code, "OP-01", "PRG-B")
    for day in ("2027-01-05", "2027-01-06", "2027-01-07"):
        pharma_gowning.record_attempt(db, ACTOR, code, day, "pass", "ASR-01", particle_count=1200)


def processed_batch(db: Database, code: str = "BAT-1", quantity: int = 100) -> None:
    """A batch processed by PROCESSOR with three in-window dosimeters."""
    pharma_batches.plan_batch(db, ACTOR, code, "PRG-B", "gamma", quantity, 250, 400, "2027-02-01")
    pharma_batches.process_batch(db, PROCESSOR, code, "2027-02-02")
    for index, dose in enumerate((260, 300, 340), start=1):
        pharma_dose.record_dose(db, PROCESSOR, code, f"DOS-{index}", f"position-{index}", dose)


def passing_tests(db: Database, code: str = "BAT-1", prefix: str = "T") -> None:
    pharma_tests.record_test(
        db,
        ACTOR,
        f"{prefix}-BIO",
        code,
        "bioburden",
        "SMP-01",
        40,
        100,
        "2027-02-03",
        "LAB-01",
    )
    pharma_tests.record_test(
        db,
        ACTOR,
        f"{prefix}-END",
        code,
        "endotoxin",
        "SMP-02",
        120,
        250,
        "2027-02-03",
        "LAB-01",
    )


def releasable_batch(db: Database, code: str = "BAT-1", quantity: int = 100) -> None:
    """In quarantine, dose and tests passing, submitted by SUBMITTER."""
    processed_batch(db, code, quantity)
    passing_tests(db, code, prefix=f"T{code[-1]}")
    pharma_batches.submit_batch(db, SUBMITTER, code, "2027-02-04")


def released_batch(db: Database, code: str = "BAT-1", quantity: int = 100) -> None:
    releasable_batch(db, code, quantity)
    from linenloop import pharma_release

    pharma_release.release_batch(db, RELEASER, code, "2027-02-05")
