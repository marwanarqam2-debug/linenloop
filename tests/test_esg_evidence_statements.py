"""Evidence packs (manifest, completeness, seal, verify) and statements."""

from __future__ import annotations

import pytest

from esg_seed import (
    ACTOR,
    TOTAL_GRAMS_MILLI,
    customers_with_deliveries,
    january_plant,
    january_report,
)
from linenloop import esg_evidence, esg_statements
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def test_pack_manifest_completeness_and_seal(db: Database) -> None:
    january_plant(db)
    january_report(db)
    pack = esg_evidence.create_pack(db, ACTOR, "PACK-1", "RPT-2027-01")
    assert pack["is_complete"] is True and pack["gap_list"] == []
    assert len(pack["manifest_hash"]) == 64
    completeness = esg_evidence.pack_completeness(db, "PACK-1")
    assert completeness["items_by_kind"]["batch_metering"] == 3
    assert completeness["items_by_kind"]["esg_report_line"] == 3
    assert completeness["items_by_kind"]["emission_factor"] == 3
    assert completeness["items_by_kind"]["esg_scope_mapping"] == 3
    assert completeness["items_count"] == 12
    sealed = esg_evidence.seal_pack(db, ACTOR, "PACK-1", "2027-02-10")
    assert sealed["status"] == "sealed" and sealed["sealed_by"] == ACTOR
    with pytest.raises(StateError, match="already sealed"):
        esg_evidence.seal_pack(db, ACTOR, "PACK-1", "2027-02-11")
    verified = esg_evidence.verify_pack(db, "PACK-1")
    assert verified["verified"] is True and verified["manifest_intact"] is True


def test_pack_detects_drift_and_missing_records(db: Database) -> None:
    january_plant(db)
    january_report(db)
    esg_evidence.create_pack(db, ACTOR, "PACK-1", "RPT-2027-01")
    esg_evidence.seal_pack(db, ACTOR, "PACK-1", "2027-02-10")
    # Raw write: metering correction after sealing is exactly the
    # drift verify exists to catch; the domain path would re-record
    # through record_batch_metering with the same effect.
    with db.write():
        db.execute("UPDATE batch_metering SET quantity_milli = 999 WHERE kind = 'gas'")
    verified = esg_evidence.verify_pack(db, "PACK-1")
    assert verified["verified"] is False
    assert verified["changed"] == ["batch_metering:B-1"]
    with db.write():
        db.execute("DELETE FROM batch_metering WHERE kind = 'gas'")
    verified = esg_evidence.verify_pack(db, "PACK-1")
    assert verified["missing"] == ["batch_metering:B-1"]


def test_pack_gaps_need_waiver_to_seal(db: Database) -> None:
    january_plant(db, water_factor=False)
    january_report(db)
    pack = esg_evidence.create_pack(db, ACTOR, "PACK-1", "RPT-2027-01")
    assert pack["is_complete"] is False
    assert pack["gap_list"] == ["unfactored kinds: water"]
    with pytest.raises(ConflictError, match="waiver"):
        esg_evidence.seal_pack(db, ACTOR, "PACK-1", "2027-02-10")
    sealed = esg_evidence.seal_pack(
        db, ACTOR, "PACK-1", "2027-02-10", waiver_reason="water factor pending supplier"
    )
    assert sealed["waiver_reason"] == "water factor pending supplier"
    assert sealed["is_complete"] is False


def test_statement_allocation_reconciles_exactly(db: Database) -> None:
    january_plant(db)
    january_report(db)
    customers_with_deliveries(db)
    run = esg_statements.run_statements(
        db, ACTOR, "STMT-2027-01", "RPT-2027-01", "delivered_weight"
    )
    assert run["total_grams_milli"] == TOTAL_GRAMS_MILLI
    assert run["allocated_grams_milli"] == TOTAL_GRAMS_MILLI
    assert run["unallocated_grams_milli"] == 0
    assert run["customers"] == 2 and run["excluded_customers"] == []
    statements = esg_statements.list_statements(db, run_code="STMT-2027-01")
    by_customer = {s["customer_code"]: s for s in statements}
    assert by_customer["HTL-01"]["allocated_grams_milli"] == 21_300_000
    assert by_customer["HTL-01"]["share_bps"] == 7500
    assert by_customer["HTL-02"]["allocated_grams_milli"] == 7_100_000
    assert "largest-remainder" in run["methodology"]
    reconciliation = esg_statements.reconcile_run(db, "STMT-2027-01")
    assert reconciliation["reconciled"] is True
    assert reconciliation["share_bps_total"] == 10000
    statement = esg_statements.get_statement(db, "STMT-2027-01-HTL-01")
    assert statement["report_code"] == "RPT-2027-01"
    assert statement["period_start"] == "2027-01-01"


def test_statement_run_refuses_double_counting_and_empty_basis(db: Database) -> None:
    january_plant(db)
    january_report(db)
    with pytest.raises(ConflictError, match="cannot be allocated"):
        esg_statements.run_statements(db, ACTOR, "STMT-X", "RPT-2027-01", "delivered_weight")
    customers_with_deliveries(db)
    esg_statements.run_statements(db, ACTOR, "STMT-1", "RPT-2027-01", "delivered_weight")
    with pytest.raises(ConflictError, match="double-count"):
        esg_statements.run_statements(db, ACTOR, "STMT-2", "RPT-2027-01", "collected_weight")


def test_statement_largest_remainder_odd_split(db: Database) -> None:
    # Three equal-weight customers and a total that does not divide
    # by three: shares must still sum to the milli-gram.
    january_plant(db)
    january_report(db)
    customers_with_deliveries(db)
    from conftest import make_contract, make_customer
    from linenloop.deliveries import (
        add_delivery_line,
        complete_delivery,
        dispatch_delivery,
        pick_delivery,
        plan_delivery,
    )

    make_customer(db, code="HTL-03", name="Third Hotel")
    make_contract(db, code="C-3", customer_code="HTL-03")
    plan_delivery(db, ACTOR, "D-3", "C-3", "2027-01-20")
    add_delivery_line(db, ACTOR, "D-3", "SHT-Q", "deliver", 10)
    pick_delivery(db, ACTOR, "D-3")
    dispatch_delivery(db, ACTOR, "D-3")
    complete_delivery(db, ACTOR, "D-3", delivered={"SHT-Q": 10})
    # Weights 30/10/10 kg: shares 3/5, 1/5, 1/5 of 28,400,000.
    esg_statements.run_statements(db, ACTOR, "STMT-1", "RPT-2027-01", "delivered_weight")
    statements = esg_statements.list_statements(db, run_code="STMT-1")
    allocated = {s["customer_code"]: int(s["allocated_grams_milli"]) for s in statements}
    assert allocated == {"HTL-01": 17_040_000, "HTL-02": 5_680_000, "HTL-03": 5_680_000}
    assert sum(allocated.values()) == TOTAL_GRAMS_MILLI


def test_weights_preview_and_customer_history(db: Database) -> None:
    january_plant(db)
    january_report(db)
    customers_with_deliveries(db)
    preview = esg_statements.weights_preview(db, "2027-01-01", "2027-01-31", "delivered_weight")
    assert preview["total_weight_grams"] == 40_000
    shares = {c["customer_code"]: c["share_bps"] for c in preview["customers"]}
    assert shares == {"HTL-01": 7500, "HTL-02": 2500}
    assert preview["excluded_customers"] == []
    esg_statements.run_statements(db, ACTOR, "STMT-1", "RPT-2027-01", "delivered_weight")
    history = esg_statements.customer_history(db, "HTL-01")
    assert [row["code"] for row in history] == ["STMT-1-HTL-01"]
    assert history[0]["allocated_grams_milli"] == 21_300_000
    with pytest.raises(Exception, match="no such customer"):
        esg_statements.customer_history(db, "GHOST")


def test_pack_diff_names_changes(db: Database) -> None:
    from linenloop import esg_overview

    january_plant(db)
    january_report(db)
    esg_evidence.create_pack(db, ACTOR, "PACK-1", "RPT-2027-01")
    # Correct the gas metering, restate, and pack the successor.
    from linenloop import telemetry

    telemetry.record_batch_metering(db, ACTOR, "B-1", "gas", 11_000, "2027-01-15")
    from linenloop import esg_reports

    esg_reports.restate_report(db, ACTOR, "RPT-2027-01", "RPT-V2", "gas metering corrected")
    esg_evidence.create_pack(db, ACTOR, "PACK-2", "RPT-V2")
    diff = esg_overview.pack_diff(db, "PACK-1", "PACK-2")
    assert diff["identical"] is False
    assert "batch_metering:B-1" in diff["hash_changed"]
    same = esg_overview.pack_diff(db, "PACK-1", "PACK-1")
    assert same["identical"] is True and same["hash_changed"] == []


def test_statement_on_restated_report(db: Database) -> None:
    january_plant(db)
    january_report(db)
    customers_with_deliveries(db)
    esg_statements.run_statements(db, ACTOR, "STMT-1", "RPT-2027-01", "delivered_weight")
    from linenloop import esg_reports

    esg_reports.restate_report(db, ACTOR, "RPT-2027-01", "RPT-V2", "no figure change")
    with pytest.raises(StateError, match="superseded"):
        esg_statements.run_statements(db, ACTOR, "STMT-X", "RPT-2027-01", "delivered_weight")
    run = esg_statements.run_statements(db, ACTOR, "STMT-2", "RPT-V2", "delivered_weight")
    assert run["allocated_grams_milli"] == TOTAL_GRAMS_MILLI


def test_allocation_conserves_total_for_random_weights() -> None:
    # Largest-remainder allocation must conserve the total and stay
    # within one milli-gram of the exact rational share, for any
    # weights -- the property customer statements reconcile on.
    import random
    from fractions import Fraction

    from linenloop.esg_common import largest_remainder

    rng = random.Random(20270131)
    for _ in range(200):
        weights = [rng.randint(1, 100_000) for _ in range(rng.randint(1, 12))]
        total = rng.randint(0, 10**12)
        shares = largest_remainder(total, weights)
        assert sum(shares) == total
        weight_total = sum(weights)
        for weight, share in zip(weights, shares, strict=True):
            exact = Fraction(total * weight, weight_total)
            assert abs(Fraction(share) - exact) < 1


def test_finalised_report_seed_path(db: Database) -> None:
    from esg_seed import finalised_january_report

    january_plant(db)
    final = finalised_january_report(db)
    assert final["status"] == "final"
    assert final["total_grams_milli"] == TOTAL_GRAMS_MILLI
    pack = esg_evidence.get_pack(db, "PACK-2027-01")
    assert pack["status"] == "sealed" and pack["is_complete"] is True
    assert esg_evidence.verify_pack(db, "PACK-2027-01")["verified"] is True
