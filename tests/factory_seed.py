"""Seed shapes for the factory round: plant, programmes, people.

Workers are coded references, so the seed holds no personal data.
Actors are named per role because several flows are second-person:
sam creates and records, jo validates, approves, finalises and
closes. The numbers are chosen so the exact arithmetic lands on
hand-checkable values: weekly programme rates sum to 18900 cents
across six workers, and a 1000-cent pool apportions over the five
(line, shift) groups as 333/167/167/167/166.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    factory_audits,
    factory_garments,
    factory_people,
    factory_plants,
    factory_programmes,
)
from linenloop.db import Database

SECOND = "jo"


def factory_world(db: Database) -> None:
    """One assembly plant: paint, assembly and electronics lines."""
    factory_plants.add_plant(db, ACTOR, "PL-1", "Northgate Assembly", "auto_assembly")
    factory_plants.add_line(
        db, ACTOR, "LN-PAINT", "PL-1", "Final coat booth", "paint", zone_class="class_1"
    )
    factory_plants.add_line(db, ACTOR, "LN-ASSY", "PL-1", "Trim assembly", "assembly")
    factory_plants.add_line(db, ACTOR, "LN-ELEC", "PL-1", "PCB line", "electronics")
    factory_plants.add_shift(db, ACTOR, "SH-A", "PL-1", "Early", "06:00", "14:00", headcount=120)
    factory_plants.add_shift(db, ACTOR, "SH-B", "PL-1", "Late", "14:00", "22:00", headcount=110)
    factory_plants.add_shift(db, ACTOR, "SH-N", "PL-1", "Night", "22:00", "06:00", headcount=40)

    factory_programmes.add_programme(
        db,
        ACTOR,
        "PR-PAINT",
        "PL-1",
        "Paint-shop lint-free",
        "painter",
        "coverall",
        sets_per_worker=2,
        changes_per_week=5,
        weekly_rate_cents=4200,
        paint_class="class_1",
    )
    factory_programmes.add_programme_item(db, ACTOR, "PR-PAINT", "coverall", 1, 600)
    factory_programmes.add_programme_item(db, ACTOR, "PR-PAINT", "cap", 1, 100)
    factory_programmes.set_programme_status(db, ACTOR, "PR-PAINT", "active")
    factory_programmes.add_programme(
        db,
        ACTOR,
        "PR-ESD",
        "PL-1",
        "ESD smock programme",
        "pcb_tech",
        "smock",
        sets_per_worker=2,
        changes_per_week=3,
        weekly_rate_cents=3000,
        requires_esd=True,
        esd_min_ohms=100000,
        esd_max_ohms=100000000,
        esd_interval_days=90,
    )
    factory_programmes.set_programme_status(db, ACTOR, "PR-ESD", "active")
    factory_programmes.add_programme(
        db,
        ACTOR,
        "PR-ASSY",
        "PL-1",
        "Fitter workwear",
        "fitter",
        "jacket_trouser",
        sets_per_worker=3,
        changes_per_week=5,
        weekly_rate_cents=2500,
    )
    factory_programmes.set_programme_status(db, ACTOR, "PR-ASSY", "active")

    workers = (
        ("W-1", "painter", "M", "LN-PAINT", "SH-A"),
        ("W-2", "painter", "L", "LN-PAINT", "SH-B"),
        ("W-3", "pcb_tech", "M", "LN-ELEC", "SH-A"),
        ("W-4", "fitter", "M", "LN-ASSY", "SH-A"),
        ("W-5", "fitter", "L", "LN-ASSY", "SH-B"),
        ("W-6", "fitter", "M", "LN-ASSY", "SH-A"),
    )
    for code, role, size, line, shift in workers:
        factory_people.add_worker(
            db, ACTOR, code, "PL-1", role, size, line_code=line, shift_code=shift
        )

    factory_garments.add_garment(
        db,
        ACTOR,
        "G-P1",
        "PR-PAINT",
        "M",
        contamination_class="class_1",
        replacement_cents=18000,
    )
    factory_garments.add_garment(
        db,
        ACTOR,
        "G-P2",
        "PR-PAINT",
        "L",
        contamination_class="class_1",
        replacement_cents=18000,
    )
    factory_garments.add_garment(
        db, ACTOR, "G-E1", "PR-ESD", "M", esd_rated=True, replacement_cents=12000
    )
    factory_garments.add_garment(db, ACTOR, "G-A1", "PR-ASSY", "M", replacement_cents=9000)
    factory_garments.add_garment(db, ACTOR, "G-A2", "PR-ASSY", "L", replacement_cents=9000)
    factory_garments.add_garment(db, ACTOR, "G-A3", "PR-ASSY", "M", replacement_cents=9000)

    factory_people.add_locker(db, ACTOR, "LK-1", "PL-1", "paint", capacity=2)
    factory_people.locker_changeover(db, ACTOR, "LK-1", "W-1", "assign", "2027-03-01", 2)


def closed_audit(db: Database, code: str = "AUD-1") -> None:
    """Two sections at 46/50: score 9200 bps, grade A."""
    factory_audits.add_audit(db, ACTOR, code, "PL-1", "paint", "sam", "2027-03-10")
    factory_audits.add_audit_section(db, ACTOR, code, "booth discipline", 46, 50)
    factory_audits.add_audit_section(db, ACTOR, code, "garment control", 46, 50)
    factory_audits.close_audit(db, SECOND, code, "2027-03-12", minor_count=2)
