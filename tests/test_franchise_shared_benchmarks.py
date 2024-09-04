"""Shared-service allocation exactness and anonymised benchmarking."""

from __future__ import annotations

import pytest

from franchise_seed import ACTOR, agreement, assignment, franchisee, network, plant, statement
from linenloop import franchise_network as network_mod
from linenloop import franchise_payments as payments
from linenloop import franchise_shared as shared
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def _pool(db: Database, total: int = 100001, key: str = "declared_units") -> None:
    shared.add_pool(db, ACTOR, "POOL-1", "Central IT", "it", "2027-01-01", "2027-01-31", total, key)


def test_declared_units_allocation_sums_exactly(db: Database) -> None:
    for index in (1, 2, 3):
        franchisee(db, f"FR-{index}")
        agreement(db, f"AGR-{index}", f"FR-{index}")
    _pool(db)
    row = shared.allocate_pool(db, ACTOR, "POOL-1", [("AGR-1", 1), ("AGR-2", 2), ("AGR-3", 3)])
    shares = {a["agreement_code"]: a["amount_cents"] for a in row["allocations"]}
    # Cumulative rounding of 100001 over weights 1:2:3.
    assert shares == {"AGR-1": 16667, "AGR-2": 33334, "AGR-3": 50000}
    assert sum(shares.values()) == 100001
    assert row["allocated_cents"] == 100001 and row["status"] == "allocated"


def test_allocation_guards(db: Database) -> None:
    franchisee(db)
    agreement(db)
    _pool(db)
    with pytest.raises(ValidationError, match="needs units"):
        shared.allocate_pool(db, ACTOR, "POOL-1", [("AGR-1", None)])
    with pytest.raises(ValidationError, match="twice"):
        shared.allocate_pool(db, ACTOR, "POOL-1", [("AGR-1", 1), ("AGR-1", 2)])
    with pytest.raises(ValidationError, match="at least one participant"):
        shared.allocate_pool(db, ACTOR, "POOL-1", [])
    shared.allocate_pool(db, ACTOR, "POOL-1", [("AGR-1", 5)])
    shared.issue_pool(db, ACTOR, "POOL-1", "2027-02-10", "2027-02-25")
    with pytest.raises(StateError, match="only draft pools allocate"):
        shared.allocate_pool(db, ACTOR, "POOL-1", [("AGR-1", 5)])


def test_revenue_base_weights_from_statements(db: Database) -> None:
    codes = network(db)  # bases 900k/700k/500k/300k
    shared.add_pool(
        db,
        ACTOR,
        "POOL-1",
        "Insurance",
        "insurance",
        "2027-01-01",
        "2027-01-31",
        237000,
        "revenue_base",
    )
    row = shared.allocate_pool(db, ACTOR, "POOL-1", [(code, None) for code in codes])
    shares = {a["agreement_code"]: a["amount_cents"] for a in row["allocations"]}
    assert shares == {"AGR-1": 88875, "AGR-2": 69125, "AGR-3": 49375, "AGR-4": 29625}
    weights = {a["agreement_code"]: a["weight_units"] for a in row["allocations"]}
    assert weights == {"AGR-1": 900000, "AGR-2": 700000, "AGR-3": 500000, "AGR-4": 300000}
    # Declared units alongside a derived key would double-count.
    shared.add_pool(
        db, ACTOR, "POOL-2", "IT", "it", "2027-01-01", "2027-01-31", 1000, "revenue_base"
    )
    with pytest.raises(ValidationError, match="double-count"):
        shared.allocate_pool(db, ACTOR, "POOL-2", [("AGR-1", 3)])


def test_zero_weight_participant_refused_by_name(db: Database) -> None:
    franchisee(db)
    agreement(db)  # no statement, no plant
    shared.add_pool(
        db,
        ACTOR,
        "POOL-1",
        "Insurance",
        "insurance",
        "2027-01-01",
        "2027-01-31",
        1000,
        "revenue_base",
    )
    with pytest.raises(ConflictError, match="AGR-1 has zero revenue_base weight"):
        shared.allocate_pool(db, ACTOR, "POOL-1", [("AGR-1", None)])
    shared.add_pool(
        db,
        ACTOR,
        "POOL-2",
        "Laundry",
        "central_laundry",
        "2027-01-01",
        "2027-01-31",
        1000,
        "plant_count",
    )
    with pytest.raises(ConflictError, match="zero plant_count weight"):
        shared.allocate_pool(db, ACTOR, "POOL-2", [("AGR-1", None)])
    plant(db)
    assignment(db)
    row = shared.allocate_pool(db, ACTOR, "POOL-2", [("AGR-1", None)])
    assert row["allocations"][0]["weight_units"] == 1
    assert row["allocations"][0]["amount_cents"] == 1000


def test_pool_issue_payment_and_void_rules(db: Database) -> None:
    franchisee(db)
    agreement(db)
    statement(db)
    _pool(db, total=30000, key="equal")
    shared.allocate_pool(db, ACTOR, "POOL-1", [("AGR-1", None)])
    shared.issue_pool(db, ACTOR, "POOL-1", "2027-02-10", "2027-02-25")
    result = payments.arrears(db, "2027-03-01")
    assert result["arrears_count"] == 2  # statement + allocation
    assert result["arrears_cents"] == 72000 + 30000
    payments.record_payment(
        db,
        ACTOR,
        "PAY-1",
        "allocation",
        "POOL-1-AGR-1",
        30000,
        "2027-02-20",
        "bank_transfer",
        "REF-1",
    )
    pool = shared.get_pool(db, "POOL-1")
    assert pool["status"] == "paid" and pool["paid_cents"] == 30000
    with pytest.raises(StateError, match="cannot be voided"):
        shared.void_pool(db, ACTOR, "POOL-1", "x")


def test_benchmark_network_anonymised_quartiles(db: Database) -> None:
    network(db)  # revenue bases 900k/700k/500k/300k
    result = network_mod.benchmark_network(db, "revenue_base", "2027-01-01", "2027-01-31")
    assert result["participants"] == 4
    assert (result["q1"], result["median"], result["q3"]) == (300000, 500000, 700000)
    assert (result["min"], result["max"]) == (300000, 900000)
    rows = result["rows"]
    assert isinstance(rows, list)
    assert [r["rank"] for r in rows] == [1, 2, 3, 4]
    assert [r["value"] for r in rows] == [900000, 700000, 500000, 300000]
    assert all("agreement_code" not in r and "franchisee" not in r for r in rows)


def test_benchmark_for_one_agreement(db: Database) -> None:
    network(db)
    own = network_mod.benchmark_for(db, "AGR-1", "revenue_base", "2027-01-01", "2027-01-31")
    assert own["value"] == 900000 and own["rank"] == 1
    assert own["percentile_bps"] == 8750  # mid-tie: (2*3+1)/8
    assert own["quartile_band"] == "top_quartile"
    last = network_mod.benchmark_for(db, "AGR-4", "revenue_base", "2027-01-01", "2027-01-31")
    assert last["rank"] == 4 and last["percentile_bps"] == 1250
    # Minimum royalty bites harder on small bases: effective rate rises.
    rate = network_mod.benchmark_for(db, "AGR-4", "effective_rate_bps", "2027-01-01", "2027-01-31")
    assert rate["value"] == 1667  # 50000 due on 300000 base
    assert rate["rank"] == 1
    with pytest.raises(ValidationError, match="missing is not zero"):
        network_mod.benchmark_for(db, "AGR-1", "revenue_base", "2027-02-01", "2027-02-28")


def test_benchmark_needs_four_participants(db: Database) -> None:
    network(db, grosses=(1000000, 800000, 600000))
    with pytest.raises(StateError, match="at least 4"):
        network_mod.benchmark_network(db, "revenue_base", "2027-01-01", "2027-01-31")


def test_network_summary(db: Database) -> None:
    network(db)
    summary = network_mod.network_summary(db, "2027-03-01")
    assert summary["franchisees"] == {"active": 4}
    assert summary["agreements"] == {"active": 4}
    assert summary["arrears_count"] == 4  # all January statements past due
    assert summary["marketing_fund_balance_cents"] == 18000 + 14000 + 10000 + 6000
    assert summary["expiring_within_180_days"] == []


def test_territory_count_and_equal_keys(db: Database) -> None:
    from franchise_seed import grant, territory

    network(db)
    territory(db, "TER-1")
    territory(db, "TER-2")
    grant(db, "GR-1", "AGR-1", "TER-1", "shared")
    grant(db, "GR-2", "AGR-1", "TER-2", "shared")
    grant(db, "GR-3", "AGR-2", "TER-1", "shared")
    shared.add_pool(
        db,
        ACTOR,
        "POOL-T",
        "Central laundry",
        "central_laundry",
        "2027-01-01",
        "2027-01-31",
        9000,
        "territory_count",
    )
    row = shared.allocate_pool(db, ACTOR, "POOL-T", [("AGR-1", None), ("AGR-2", None)])
    shares = {a["agreement_code"]: a["amount_cents"] for a in row["allocations"]}
    assert shares == {"AGR-1": 6000, "AGR-2": 3000}  # two territories vs one
    shared.add_pool(db, ACTOR, "POOL-E", "IT", "it", "2027-01-01", "2027-01-31", 10001, "equal")
    row = shared.allocate_pool(
        db, ACTOR, "POOL-E", [("AGR-1", None), ("AGR-2", None), ("AGR-3", None)]
    )
    shares = [a["amount_cents"] for a in row["allocations"]]
    assert shares == [3334, 3333, 3334] and sum(shares) == 10001
    with pytest.raises(ValidationError, match="no declared units"):
        shared.allocate_pool(db, ACTOR, "POOL-E", [("AGR-1", 2)])


def test_audit_score_benchmark(db: Database) -> None:
    from linenloop import franchise_audits as audits

    network(db)
    for index, score in ((1, 9000), (2, 8000), (3, 7000), (4, 6000)):
        audits.add_audit(db, ACTOR, f"AUD-{index}", f"AGR-{index}", "brand", "2027-03-01", "insp")
        outcome = audits.outcome_for_score(score)
        audits.set_audit_status(
            db, ACTOR, f"AUD-{index}", "completed", "2027-03-05", score, outcome
        )
    result = network_mod.benchmark_network(db, "audit_score_bps", "2027-03-01", "2027-03-31")
    assert (result["q1"], result["median"], result["q3"]) == (6000, 7000, 8000)
    own = network_mod.benchmark_for(db, "AGR-2", "audit_score_bps", "2027-03-01", "2027-03-31")
    assert own["value"] == 8000 and own["rank"] == 2
