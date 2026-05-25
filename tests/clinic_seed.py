"""Seed shapes for the clinic round: practice, station, agency.

Three sites with hand-checkable money. The dental practice cycles
chair linen at 85 cents a piece with a 500-cent exchange fee and a
300-cent decon fee: two February exchanges delivering 60 pieces
with 2 flagged base at exactly 6700 cents. The ambulance station
bases vehicle stock at 1000 and blanket exchange at 2800, so a
333 bps surcharge apportions 33/94 by largest remainder. The care
agency completes one visit-linked home-pack exchange. Actors are
named per role because reconciliation, quarantine release and
charge approval are second-person: sam records, jo reconciles and
approves, kim settles.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    clinic_exchanges,
    clinic_packs,
    clinic_programmes,
    clinic_sites,
    clinic_visits,
    clinic_wearers,
)
from linenloop.db import Database

SECOND = "jo"
THIRD = "kim"


def _programme(
    db: Database,
    code: str,
    site: str,
    kind: str,
    name: str,
    per_piece: int,
    pars: list[tuple[str, str, int, int]],
    exchange_fee: int = 0,
    decon_fee: int = 0,
    minimum: int = 0,
) -> None:
    clinic_programmes.add_programme(
        db,
        ACTOR,
        code,
        site,
        kind,
        name,
        "2027-02-01",
        per_piece,
        exchange_fee_cents=exchange_fee,
        decon_fee_cents=decon_fee,
        minimum_cents=minimum,
    )
    for unit, item, par, floor in pars:
        clinic_programmes.set_par(db, ACTOR, code, unit, item, par, floor)
    clinic_programmes.set_programme_status(db, ACTOR, code, "active")


def dental_world(db: Database) -> None:
    """Dental practice: chair linen, sterile packs, uniforms, flagged return."""
    clinic_sites.add_site(db, ACTOR, "DENT-1", "North Dental", "dental", "CUST-DENT", chairs=3)
    clinic_sites.add_unit(db, ACTOR, "CHAIR-1", "DENT-1", "chair", "SYN-101", 100)
    clinic_sites.add_unit(db, ACTOR, "SURG-1", "DENT-1", "surgery", "SYN-102", 60)
    _programme(
        db,
        "PROG-CHAIR",
        "DENT-1",
        "chair_linen",
        "Chair linen",
        85,
        [("CHAIR-1", "towel", 30, 10), ("CHAIR-1", "drape", 15, 5)],
        exchange_fee=500,
        decon_fee=300,
        minimum=1000,
    )
    _programme(
        db,
        "PROG-STER",
        "DENT-1",
        "sterile_packs",
        "Minor ops packs",
        450,
        [("SURG-1", "sterile_pack", 10, 0)],
    )
    _programme(
        db,
        "PROG-UNI",
        "DENT-1",
        "uniforms",
        "Practice uniforms",
        120,
        [("CHAIR-1", "uniform_set", 10, 0)],
    )
    clinic_exchanges.record_exchange(
        db,
        ACTOR,
        "EX-1",
        "PROG-CHAIR",
        "CHAIR-1",
        "delivery",
        "2027-02-01T08:00",
        "towel=20:0:0,drape=10:0:0",
    )
    clinic_exchanges.record_exchange(
        db,
        ACTOR,
        "EX-2",
        "PROG-CHAIR",
        "CHAIR-1",
        "exchange",
        "2027-02-08T08:00",
        "towel=20:18:2,drape=10:10:0",
    )
    clinic_exchanges.reconcile_exchange(db, SECOND, "EX-1", "2027-02-02")
    clinic_exchanges.reconcile_exchange(db, SECOND, "EX-2", "2027-02-09")
    clinic_packs.add_pack(db, ACTOR, "PACK-1", "PROG-STER", "minor_ops", "2027-02-01", "SURG-1")
    clinic_wearers.add_wearer(
        db, ACTOR, "WEAR-1", "PROG-UNI", "SYN-201", "nurse", "M", 5, 7, "2027-02-01"
    )


def ambulance_world(db: Database) -> None:
    """Ambulance station: vehicle stock and hospital blanket exchange."""
    clinic_sites.add_site(
        db, ACTOR, "AMB-1", "Central Ambulance", "ambulance", "CUST-AMB", vehicles=2
    )
    clinic_sites.add_unit(db, ACTOR, "VEH-1", "AMB-1", "vehicle", "SYN-301", 80)
    _programme(
        db,
        "PROG-VEH",
        "AMB-1",
        "vehicle_stock",
        "Vehicle stock",
        60,
        [("VEH-1", "blanket", 12, 4), ("VEH-1", "sheet", 12, 4)],
        exchange_fee=400,
        decon_fee=500,
    )
    _programme(
        db,
        "PROG-BLANK",
        "AMB-1",
        "blanket_exchange",
        "Hospital blanket exchange",
        70,
        [("VEH-1", "blanket", 10, 0)],
        exchange_fee=600,
        decon_fee=500,
    )
    clinic_exchanges.record_exchange(
        db,
        ACTOR,
        "EX-A1",
        "PROG-VEH",
        "VEH-1",
        "delivery",
        "2027-02-03T07:00",
        "blanket=10:0:0",
    )
    clinic_exchanges.record_exchange(
        db,
        ACTOR,
        "EX-A2",
        "PROG-BLANK",
        "VEH-1",
        "hospital_exchange",
        "2027-02-04T22:00",
        "blanket=10:10:3",
        reference_code="SYN-401",
    )
    clinic_exchanges.reconcile_exchange(db, SECOND, "EX-A1", "2027-02-04")
    clinic_exchanges.reconcile_exchange(db, SECOND, "EX-A2", "2027-02-05")


def care_world(db: Database) -> None:
    """Care agency: one completed visit with its home-pack exchange."""
    clinic_sites.add_site(
        db, ACTOR, "CARE-1", "Home Care Agency", "care_home", "CUST-CARE", carers=5
    )
    clinic_sites.add_unit(db, ACTOR, "HOME-1", "CARE-1", "client_home", "SYN-501", 60)
    _programme(
        db,
        "PROG-HOME",
        "CARE-1",
        "home_packs",
        "Client home packs",
        95,
        [("HOME-1", "sheet", 8, 2), ("HOME-1", "towel", 8, 2)],
        exchange_fee=700,
        decon_fee=250,
    )
    clinic_visits.add_visit(db, ACTOR, "VIS-1", "PROG-HOME", "HOME-1", "2027-02-05", "SYN-601")
    clinic_exchanges.record_exchange(
        db,
        ACTOR,
        "EX-C1",
        "PROG-HOME",
        "HOME-1",
        "visit_exchange",
        "2027-02-05T09:00",
        "sheet=6:0:0,towel=6:0:0",
        reference_code="SYN-701",
    )
    clinic_visits.move_visit(db, ACTOR, "VIS-1", "completed", exchange_code="EX-C1")
    clinic_exchanges.reconcile_exchange(db, SECOND, "EX-C1", "2027-02-06")


def clinic_world(db: Database) -> None:
    """All three site kinds, seeded through the domain creators."""
    dental_world(db)
    ambulance_world(db)
    care_world(db)
