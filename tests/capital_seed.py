"""Seed shapes for the capital round: policy, limits, facility.

Customer and invoice references are coded strings, so the seed
needs no operational records -- that self-containment is the
point of the round. Actors are named per role because several
flows are second-person: sam files/funds/requests, jo decides,
settles and waives.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    capital_claims,
    capital_covenants,
    capital_facilities,
    capital_factoring,
    capital_packs,
    capital_policies,
)
from linenloop.db import Database

SECOND = "jo"


def capital_world(db: Database) -> None:
    """Active 90% policy, three insured limits, drawn facility."""
    capital_policies.add_policy(
        db,
        ACTOR,
        "POL-1",
        "Trade credit 2027",
        "Northgate Insurance",
        "2027-01-01",
        "2027-12-31",
        9000,
        5_000_000,
        excess_cents=10_000,
        premium_cents=240_000,
    )
    capital_policies.set_policy_status(db, ACTOR, "POL-1", "active")
    for code, customer, limit in (
        ("LIM-1", "HTL-01", 1_000_000),
        ("LIM-2", "HTL-02", 500_000),
        ("LIM-3", "HTL-03", 250_000),
    ):
        capital_policies.add_limit(
            db, ACTOR, code, "POL-1", customer, limit, "2027-01-01", "2027-12-31"
        )
    capital_facilities.add_facility(
        db,
        ACTOR,
        "FAC-1",
        "Revolving credit",
        "Meridian Bank",
        "revolving",
        20_000_000,
        "2027-01-01",
        "2029-12-31",
        margin_bps=275,
    )
    capital_facilities.move_facility(db, ACTOR, "FAC-1", "activate", on="2027-01-02")
    capital_facilities.move_facility(db, ACTOR, "FAC-1", "draw", 7_000_000, on="2027-01-15")
    capital_facilities.add_covenant(
        db, ACTOR, "COV-LEV", "FAC-1", "Leverage", "leverage", "max", 35_000
    )
    capital_facilities.add_covenant(
        db, ACTOR, "COV-IC", "FAC-1", "Interest cover", "interest_cover", "min", 30_000
    )


def paid_claim(db: Database, code: str = "CLM-1") -> None:
    """Loss 400000, excess 10000, 90% indemnity: covered 351000."""
    capital_claims.file_claim(db, ACTOR, code, "HTL-01", "INV-900", 400_000, "2027-02-01")
    capital_claims.assess_claim(db, ACTOR, code, "2027-02-05")
    capital_claims.decide_claim(db, SECOND, code, "approved", "2027-02-06")
    capital_claims.pay_claim(db, ACTOR, code, 351_000, "2027-02-10")


def funded_batch(db: Database, code: str = "FB-1", recourse: str = "recourse") -> None:
    """Three odd-cent lines: gross 600006 at 80% advance, 1.5% fee."""
    capital_factoring.add_batch(db, ACTOR, code, "Meridian Factors", recourse, 8000, fee_bps=150)
    capital_factoring.add_line(db, ACTOR, code, "INV-A", "HTL-01", 100_001, "2027-04-01")
    capital_factoring.add_line(db, ACTOR, code, "INV-B", "HTL-02", 200_002, "2027-04-01")
    capital_factoring.add_line(db, ACTOR, code, "INV-C", "HTL-03", 300_003, "2027-04-01")
    capital_factoring.fund_batch(db, ACTOR, code, "2027-03-01")


def breached_test(db: Database, code: str = "TST-2") -> None:
    """Leverage 3.80x against a 3.50x max: headroom -3000 bps."""
    capital_covenants.record_test(
        db, ACTOR, "TST-1", "COV-LEV", "2027-03-31", 7_000_000, 2_000_000, "2027-04-10"
    )
    capital_covenants.record_test(
        db, ACTOR, code, "COV-LEV", "2027-06-30", 7_600_000, 2_000_000, "2027-07-10"
    )


def finalised_pack(db: Database, code: str = "PACK-Q1") -> None:
    """Q1 pack: revenue 1500000, receivables 700000 across buckets."""
    capital_packs.create_pack(
        db, ACTOR, code, "Q1 investor pack", "2027-01-01", "2027-03-31", "2027-03-31"
    )
    capital_packs.add_pack_line(db, ACTOR, code, "revenue", "HTL-01", "REV-1", 900_000)
    capital_packs.add_pack_line(db, ACTOR, code, "revenue", "HTL-02", "REV-2", 600_000)
    for customer, invoice, amount, due in (
        ("HTL-01", "INV-A", 300_000, "2027-04-15"),
        ("HTL-01", "INV-B", 100_000, "2027-03-15"),
        ("HTL-02", "INV-C", 200_000, "2027-02-15"),
        ("HTL-03", "INV-D", 50_000, "2027-01-15"),
        ("HTL-03", "INV-E", 50_000, "2026-12-01"),
    ):
        capital_packs.add_pack_line(
            db, ACTOR, code, "receivable", customer, invoice, amount, due_on=due
        )
    capital_packs.finalise_pack(db, ACTOR, code, "2027-04-05")
