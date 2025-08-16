"""Exact money splits: garment charges, deposits, batches, site charges.

Every split must reconcile to the cent: components sum to the
charge, deposit applied plus balance is the total and plus refund
is the deposit, deduction plus retention plus net is the gross,
and crew allocation lines and shares sum to the charge and 10000.
"""

from __future__ import annotations

from fractions import Fraction

import pytest

from conftest import ACTOR
from construction_seed import (
    CHECKER,
    INSPECTOR,
    SETTLER,
    construction_world,
    hire_contract,
    subcontractor,
)
from linenloop import (
    construction_garments,
    construction_hire,
    construction_offhire,
    construction_reports,
    construction_sub_settle,
    construction_subs,
)
from linenloop.db import Database
from linenloop.errors import ConflictError


def test_garment_charge_components_reconcile(db: Database) -> None:
    construction_world(db)
    construction_garments.issue_garments(
        db, ACTOR, "ISS-1", "W-001", "OVR-1", 5, "2027-02-01", soil_class="heavy"
    )
    done = construction_garments.return_garments(
        db, ACTOR, "ISS-1", "2027-02-10", 4, lost_quantity=1
    )
    assert done["late_days"] == 2
    assert done["base_cents"] == 1200
    assert done["surcharge_cents"] == 180
    assert done["late_cents"] == 240  # 2 days x 4 pieces x 30c, under the cap
    assert done["lost_cents"] == 4500
    assert done["charge_cents"] == 6120
    assert done["charge_cents"] == (
        done["base_cents"] + done["surcharge_cents"] + done["late_cents"] + done["lost_cents"]
    )


def test_late_charge_capped_at_base(db: Database) -> None:
    construction_world(db)
    construction_garments.issue_garments(
        db, ACTOR, "ISS-1", "W-002", "OVR-1", 1, "2027-02-01", soil_class="light"
    )
    done = construction_garments.return_garments(db, ACTOR, "ISS-1", "2027-06-01", 1)
    assert done["base_cents"] == 300
    assert done["late_cents"] == 300  # capped, never more than the base
    assert done["charge_cents"] == 600


def _returned_hire(db: Database, damage: int = 3000) -> None:
    construction_world(db)
    hire_contract(db)
    construction_offhire.inspect_hire(
        db, ACTOR, "INS-1", "HIRE-1", "checkout", "good", "2027-02-01", INSPECTOR
    )
    construction_offhire.inspect_hire(
        db,
        ACTOR,
        "INS-2",
        "HIRE-1",
        "offhire",
        "damaged" if damage else "good",
        "2027-02-04",
        INSPECTOR,
        damage_cents=damage,
    )


def test_hire_deposit_split_and_segregation(db: Database) -> None:
    _returned_hire(db)
    with pytest.raises(ConflictError):
        construction_offhire.settle_hire(db, ACTOR, "HIRE-1", "2027-02-05")
    with pytest.raises(ConflictError):
        construction_offhire.settle_hire(db, INSPECTOR, "HIRE-1", "2027-02-05")
    settled = construction_offhire.settle_hire(db, SETTLER, "HIRE-1", "2027-02-05")
    assert settled["total_cents"] == 13000
    assert settled["deposit_applied_cents"] == 10000
    assert settled["balance_due_cents"] == 3000
    assert settled["deposit_refund_cents"] == 0
    assert settled["deposit_applied_cents"] + settled["balance_due_cents"] == settled["total_cents"]
    assert (
        settled["deposit_applied_cents"] + settled["deposit_refund_cents"]
        == settled["deposit_cents"]
    )


def test_hire_deposit_refund_when_total_below_deposit(db: Database) -> None:
    construction_world(db)
    construction_hire.add_hire_item(db, ACTOR, "DRILL-1", "Drill", "tool", 500, deposit_cents=5000)
    construction_hire.add_hire_contract(
        db, ACTOR, "HIRE-9", "SITE-1", "DRILL-1", "2027-02-01", "2027-02-02"
    )
    construction_offhire.inspect_hire(
        db, ACTOR, "INS-1", "HIRE-9", "checkout", "good", "2027-02-01", INSPECTOR
    )
    construction_offhire.inspect_hire(
        db, ACTOR, "INS-2", "HIRE-9", "offhire", "good", "2027-02-01", INSPECTOR
    )
    settled = construction_offhire.settle_hire(db, SETTLER, "HIRE-9", "2027-02-02")
    assert settled["hire_days"] == 1
    assert settled["total_cents"] == 500
    assert settled["deposit_applied_cents"] == 500
    assert settled["balance_due_cents"] == 0
    assert settled["deposit_refund_cents"] == 4500
    assert construction_hire.get_hire_item(db, "DRILL-1")["status"] == "available"


def _checked_batch(db: Database, defects: int = 16) -> None:
    construction_world(db)
    subcontractor(db)
    construction_subs.send_batch(
        db, ACTOR, "BAT-1", "SUB-1", "SITE-1", 1000, "2027-02-01", "2027-02-03"
    )
    construction_subs.return_batch(db, ACTOR, "BAT-1", "2027-02-03", 980, rejected_pieces=30)
    construction_sub_settle.check_batch(
        db, ACTOR, "CHK-1", "BAT-1", 200, defects, "2027-02-04", CHECKER
    )


def test_batch_settlement_split_and_segregation(db: Database) -> None:
    _checked_batch(db)
    with pytest.raises(ConflictError):
        construction_sub_settle.settle_batch(db, ACTOR, "BAT-1", "2027-02-05")
    with pytest.raises(ConflictError):
        construction_sub_settle.settle_batch(db, CHECKER, "BAT-1", "2027-02-05")
    settled = construction_sub_settle.settle_batch(db, SETTLER, "BAT-1", "2027-02-05")
    assert settled["gross_cents"] == 950 * 120
    assert settled["deduction_cents"] == 3420  # 300 excess bps of gross
    assert settled["retention_cents"] == 5529  # 5% of gross less deduction
    assert settled["net_cents"] == 105051
    assert (
        settled["deduction_cents"] + settled["retention_cents"] + settled["net_cents"]
        == settled["gross_cents"]
    )


def test_batch_deduction_capped_at_half_gross(db: Database) -> None:
    _checked_batch(db, defects=200)  # every sampled piece defective
    settled = construction_sub_settle.settle_batch(db, SETTLER, "BAT-1", "2027-02-05")
    assert settled["deduction_cents"] == settled["gross_cents"] // 2
    assert (
        settled["deduction_cents"] + settled["retention_cents"] + settled["net_cents"]
        == settled["gross_cents"]
    )


def test_site_charge_allocation_exact(db: Database) -> None:
    construction_world(db)
    construction_reports.add_site_charge(
        db,
        ACTOR,
        "CHG-1",
        "SITE-1",
        "2027-02-01",
        "2027-02-28",
        100,
        description="February laundry and welfare",
    )
    with pytest.raises(ConflictError):
        construction_reports.allocate_site_charge(db, ACTOR, "CHG-1", "2027-03-01")
    allocated = construction_reports.allocate_site_charge(db, SETTLER, "CHG-1", "2027-03-01")
    lines = {row["crew_code"]: row for row in allocated["allocations"]}
    # Headcounts 7/3/5 of 15: largest remainder gives the odd cent
    # to electrical, and shares sum to exactly 10000 bps.
    assert lines["CRW-EL"]["amount_cents"] == 47
    assert lines["CRW-CA"]["amount_cents"] == 20
    assert lines["CRW-GW"]["amount_cents"] == 33
    assert sum(row["amount_cents"] for row in lines.values()) == 100
    assert sum(row["share_bps"] for row in lines.values()) == 10000
    assert allocated["allocated_cents"] == allocated["total_cents"]


def test_site_charge_allocation_large_total_within_a_cent(db: Database) -> None:
    construction_world(db)
    total = 100001
    construction_reports.add_site_charge(
        db, ACTOR, "CHG-1", "SITE-1", "2027-02-01", "2027-02-28", total
    )
    allocated = construction_reports.allocate_site_charge(db, SETTLER, "CHG-1", "2027-03-01")
    assert sum(row["amount_cents"] for row in allocated["allocations"]) == total
    for row in allocated["allocations"]:
        exact = Fraction(total * row["headcount"], 15)
        assert abs(Fraction(row["amount_cents"]) - exact) < 1
