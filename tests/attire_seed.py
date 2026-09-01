"""Seed shapes for the attire round: rail, member, hire, fitting.

The catalogue holds a dress (8,000 cents a day, 40,000 replacement,
two cleaning-buffer days), a suit, three costume pieces making the
PIRATE ensemble (7,500 a day, 41,000 replacement across pieces,
20,500 deposit at 5000 bps) and a workwear jacket. MEM-1 is gold:
1000 bps discount and 7,500 opening credits. PROM uplifts dresses
2500 bps through May 2027. BK-1 hires the dress to MEM-1 for
2027-05-10 to 2027-05-12 spending 5,000 credits: base 24,000,
uplift 6,000, gross 30,000, discount 3,000, net 22,000, deposit
20,000. Returned two days late the fee is 8,000 (a tenth of
replacement per day); minor damage adds 2,000; settlement applies
10,000 of the deposit and refunds 10,000.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    attire_alterations,
    attire_bookings,
    attire_damage,
    attire_deposits,
    attire_ensembles,
    attire_fittings,
    attire_garments,
    attire_lifecycle,
    attire_members,
    attire_seasons,
)
from linenloop.db import Database

SECOND = "jo"
BK_NET_CENTS = 22_000
BK_DEPOSIT_CENTS = 20_000
BK_LATE_FEE_CENTS = 8_000
BK_DAMAGE_CENTS = 2_000


def catalogue(db: Database) -> None:
    attire_garments.add_garment(
        db,
        ACTOR,
        "DRESS-1",
        "Scarlet evening dress",
        "dress",
        "10",
        8_000,
        40_000,
        "2026-11-01",
        colour="scarlet",
        cleaning_buffer_days=2,
    )
    attire_garments.add_garment(
        db,
        ACTOR,
        "SUIT-1",
        "Navy suit",
        "suit",
        "40R",
        6_000,
        30_000,
        "2026-11-01",
        colour="navy",
    )
    attire_garments.add_garment(
        db,
        ACTOR,
        "COAT-1",
        "Pirate coat",
        "costume",
        "L",
        5_000,
        25_000,
        "2026-11-01",
        cleaning_buffer_days=2,
    )
    attire_garments.add_garment(
        db,
        ACTOR,
        "HAT-1",
        "Pirate hat",
        "costume",
        "M",
        1_500,
        6_000,
        "2026-11-01",
    )
    attire_garments.add_garment(
        db,
        ACTOR,
        "BOOT-1",
        "Pirate boots",
        "costume",
        "43",
        2_000,
        10_000,
        "2026-11-01",
    )
    attire_garments.add_garment(
        db,
        ACTOR,
        "WORK-1",
        "Hi-vis jacket",
        "workwear",
        "L",
        2_500,
        12_000,
        "2026-11-01",
        colour="hi-vis",
    )
    attire_ensembles.add_ensemble(db, ACTOR, "PIRATE", "Pirate captain", "costume", 7_500)
    attire_ensembles.add_piece(db, ACTOR, "PIRATE", "COAT-1", "coat")
    attire_ensembles.add_piece(db, ACTOR, "PIRATE", "HAT-1", "hat")
    attire_ensembles.add_piece(db, ACTOR, "PIRATE", "BOOT-1", "boots", required=False)
    attire_ensembles.set_ensemble_status(db, ACTOR, "PIRATE", "active")


def member_and_season(db: Database) -> None:
    attire_members.add_member(db, ACTOR, "MEM-1", "Mina Member", "gold", "2027-01-01", "2028-01-01")
    attire_seasons.add_season(
        db,
        ACTOR,
        "PROM",
        "Prom season",
        "2027-05-01",
        "2027-05-31",
        2500,
        category_name="dress",
    )


def attire_world(db: Database) -> None:
    catalogue(db)
    member_and_season(db)


def reserved_booking(db: Database, code: str = "BK-1") -> None:
    attire_world(db)
    attire_bookings.add_booking(
        db,
        ACTOR,
        code,
        "CUST-1",
        "2027-05-10",
        "2027-05-12",
        garment_code="DRESS-1",
        member_code="MEM-1",
        credits_requested_cents=5_000,
    )


def confirmed_booking(db: Database, code: str = "BK-1") -> None:
    reserved_booking(db, code)
    attire_deposits.hold_deposit(db, ACTOR, code, BK_DEPOSIT_CENTS, "2027-05-01")
    attire_lifecycle.confirm_booking(db, ACTOR, code, "2027-05-01")


def dispatched_booking(db: Database, code: str = "BK-1") -> None:
    confirmed_booking(db, code)
    attire_lifecycle.dispatch_booking(db, ACTOR, code, "2027-05-10")


def returned_booking(db: Database, code: str = "BK-1") -> None:
    """BK-1 back two days late, minor damage assessed and approved."""
    dispatched_booking(db, code)
    attire_lifecycle.return_booking(db, ACTOR, code, "2027-05-14")
    attire_damage.add_damage(
        db,
        ACTOR,
        "DMG-1",
        code,
        "DRESS-1",
        "minor",
        "2027-05-14",
        note="hem tear",
    )
    attire_damage.approve_damage(db, ACTOR, "DMG-1", "2027-05-14")


def settled_world(db: Database) -> None:
    returned_booking(db)
    attire_deposits.settle_booking(db, ACTOR, "BK-1", "2027-05-15")
    fitting_world(db)


def fitting_world(db: Database) -> None:
    if db.query_one("SELECT id FROM attire_garments WHERE code = 'WORK-1'") is None:
        attire_garments.add_garment(
            db,
            ACTOR,
            "WORK-1",
            "Hi-vis jacket",
            "workwear",
            "L",
            2_500,
            12_000,
            "2026-11-01",
            colour="hi-vis",
        )
    attire_fittings.add_wearer(
        db,
        ACTOR,
        "W-1",
        "Wren Worker",
        employer="EMP-1",
        chest_cm=100,
        waist_cm=86,
        inseam_cm=79,
    )
    attire_fittings.add_fitting(
        db,
        ACTOR,
        "FIT-1",
        "W-1",
        "FITTER-1",
        "workwear",
        "2027-02-01",
        "morning",
    )
    attire_fittings.move_fitting(
        db,
        ACTOR,
        "FIT-1",
        "completed",
        on="2027-02-01",
        outcome="jacket L, trousers 86",
        waist_cm=84,
        shoe_size_x10=435,
    )
    attire_alterations.add_alteration(
        db,
        ACTOR,
        "ALT-1",
        "W-1",
        "hem",
        1_800,
        "TAILOR-1",
        "2027-02-01",
        "2027-02-05",
        garment_code="WORK-1",
    )
    attire_alterations.move_alteration(db, ACTOR, "ALT-1", "in_progress")
    attire_alterations.move_alteration(db, ACTOR, "ALT-1", "ready", on="2027-02-04")
