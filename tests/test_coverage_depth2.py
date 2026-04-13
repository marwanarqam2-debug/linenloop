"""Depth tests: rail, factory, retail and gateway status flows.

Plus a listing-contract sweep: every vertical's list function must
answer on a seeded database, filter by a valid status, and refuse a
bogus one -- the contract operators and the CLI rely on.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path
from typing import Any

import pytest

from careedu_seed import (
    bag_and_garment,
    care_home,
    collector,
    ready_collection,
    resident,
    segregation_rules,
)
from conftest import ACTOR
from factory_seed import factory_world
from foodbev_seed import make_programme, seed_restaurant
from linenloop import (
    factory_people,
    gateways,
    maritime_cycles,
    maritime_rail,
    retail_stores,
    settlement_match,
    tender_intel,
    uniforms,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from maritime_seed import seed_rail
from retail_seed import open_till_with_sales, paid_order


def test_rail_listings_detail_and_status_guards(db: Database) -> None:
    seed_rail(db)
    detail = maritime_rail.depot_detail(db, "EUS-DEP")
    assert (detail["active_services"], detail["open_cycles"]) == (1, 0)
    assert [r["code"] for r in maritime_cycles.list_rail(db, "depot")] == ["EUS-DEP"]
    assert maritime_cycles.list_rail(db, "depot", code="EUS-DEP")["code"] == "EUS-DEP"
    assert [r["code"] for r in maritime_cycles.list_rail(db, "service")] == ["CALEDONIAN"]
    assert maritime_cycles.list_rail(db, "service", code="CALEDONIAN")["code"] == ("CALEDONIAN")
    assert [r["code"] for r in maritime_cycles.list_rail(db, "carriage")] == ["CAR-1", "CAR-2"]
    assert maritime_cycles.list_rail(db, "carriage", code="CAR-1")["berths"] == 40
    assert maritime_cycles.list_rail(db, "cycle") == []
    with pytest.raises(ValidationError, match="replacement price"):
        maritime_rail.add_sleeper_service(db, ACTOR, "BAD", "Op", "EUS-DEP", "R", 1, 1, 500, 100)
    maritime_cycles.plan_depot_cycle(db, ACTOR, "CY-1", "CALEDONIAN", "2027-06-03")
    assert maritime_cycles.list_rail(db, "cycle", code="CY-1")["status"] == "planned"
    assert [r["code"] for r in maritime_cycles.list_rail(db, status="planned")] == ["CY-1"]
    with pytest.raises(ConflictError, match="open cycle"):
        maritime_rail.set_rail_status(db, ACTOR, "depot", "EUS-DEP", "closed")
    with pytest.raises(ConflictError, match="open cycle"):
        maritime_rail.set_rail_status(db, ACTOR, "service", "CALEDONIAN", "retired")
    for status, kwargs, message in [
        ("delivered", {}, "sets-delivered"),
        ("collected", {}, "sets-collected"),
        ("cancelled", {"sets_delivered": 3}, "recorded at delivery"),
    ]:
        with pytest.raises(ValidationError, match=message):
            maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", status, **kwargs)
    maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "delivered", sets_delivered=152)
    maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "collected", sets_collected=150)
    with pytest.raises(ValidationError, match="close date"):
        maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "closed")
    with pytest.raises(ValidationError, match="must not precede"):
        maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "closed", on="2027-06-01")
    closed = maritime_cycles.advance_depot_cycle(db, ACTOR, "CY-1", "closed", on="2027-06-04")
    assert closed["status"] == "closed"
    assert (
        maritime_rail.set_rail_status(db, ACTOR, "depot", "EUS-DEP", "closed")["status"] == "closed"
    )
    with pytest.raises(StateError, match="closed"):
        maritime_rail.require_active_depot(db, "EUS-DEP")
    assert (
        maritime_rail.set_rail_status(db, ACTOR, "depot", "EUS-DEP", "active")["status"] == "active"
    )
    assert (
        maritime_rail.set_rail_status(db, ACTOR, "service", "CALEDONIAN", "retired")["status"]
        == "retired"
    )
    with pytest.raises(StateError, match="retired"):
        maritime_rail.add_carriage(db, ACTOR, "CAR-3", "CALEDONIAN", "C3", 10)
    with pytest.raises(StateError, match="retired"):
        maritime_cycles.plan_depot_cycle(db, ACTOR, "CY-2", "CALEDONIAN", "2027-06-05")


def test_factory_worker_and_locker_guards(db: Database) -> None:
    factory_world(db)
    assert [r["code"] for r in factory_people.list_lockers(db, "PL-1")] == ["LK-1"]
    assert factory_people.list_lockers(db, status="assigned")[0]["code"] == "LK-1"
    with pytest.raises(ConflictError, match="still holds locker LK-1"):
        factory_people.set_worker_status(db, ACTOR, "W-1", "left")
    assert factory_people.set_worker_status(db, ACTOR, "W-2", "left")["status"] == "left"
    factory_people.add_locker(db, ACTOR, "LK-2", "PL-1", "paint", capacity=1)
    with pytest.raises(ValidationError, match="exceed locker"):
        factory_people.locker_changeover(db, ACTOR, "LK-2", "W-3", "assign", "2027-03-02", 11)
    with pytest.raises(StateError, match="cannot be assigned"):
        factory_people.locker_changeover(db, ACTOR, "LK-1", "W-3", "assign", "2027-03-02", 1)
    with pytest.raises(StateError, match="no locker is assigned"):
        factory_people.locker_changeover(db, ACTOR, "LK-2", "W-2", "assign", "2027-03-02", 1)
    with pytest.raises(StateError, match="not assigned to worker"):
        factory_people.locker_changeover(db, ACTOR, "LK-2", "W-3", "release", "2027-03-02", 0)
    with pytest.raises(ValidationError, match="at least one garment"):
        factory_people.locker_changeover(db, ACTOR, "LK-1", "W-1", "swap", "2027-03-02", 0)


def test_retail_store_close_guards(db: Database) -> None:
    open_till_with_sales(db)
    assert [r["code"] for r in retail_stores.list_stores(db, status="active")] == ["NORTH"]
    assert [r["code"] for r in retail_stores.list_machines(db, "NORTH")] == ["D1", "W1"]
    assert [r["code"] for r in retail_stores.list_machines(db, "NORTH", status="active")] == [
        "D1",
        "W1",
    ]
    with pytest.raises(StateError, match="open till"):
        retail_stores.set_store_status(db, ACTOR, "NORTH", "closed")
    assert retail_stores.set_store_status(db, ACTOR, "NORTH", "suspended")["status"] == (
        "suspended"
    )
    with pytest.raises(StateError, match="active store"):
        retail_stores.require_active_store(db, "NORTH")
    assert retail_stores.set_store_status(db, ACTOR, "NORTH", "active")["status"] == ("active")


def test_retail_store_close_blocked_by_live_order(db: Database) -> None:
    paid_order(db)
    # Close the till through its own flow is another suite's concern;
    # a second store with only a live order isolates the order guard.
    retail_stores.add_store(db, ACTOR, "SOUTH", "Southgate", tax_bps=800)
    from linenloop import retail_orders

    retail_orders.add_order(
        db, ACTOR, "ORD-2", "MIA", "SOUTH", "wash_fold", "2027-01-05", "2027-01-07"
    )
    with pytest.raises(StateError, match="live consumer order"):
        retail_stores.set_store_status(db, ACTOR, "SOUTH", "closed")
    retail_orders.set_order_status(db, ACTOR, "ORD-2", "cancelled", "member asked")
    assert retail_stores.set_store_status(db, ACTOR, "SOUTH", "closed")["status"] == ("closed")


_HEADER = "settlement_ref,payment_ref,invoice_code,gross,fee,net,currency,settled_on"
_ROW = {
    "settlement_ref": "S-1",
    "payment_ref": "r",
    "invoice_code": "",
    "gross": "1.00",
    "fee": "0.00",
    "net": "1.00",
    "currency": "USD",
    "settled_on": "2027-02-12",
}


def test_gateway_retire_and_settlement_refusals(db: Database, tmp_path: Path) -> None:
    gateways.add_gateway(db, ACTOR, "GW-1", "Example", 290, 5)
    assert [r["code"] for r in gateways.list_gateways(db, status="active")] == ["GW-1"]
    assert gateways.list_settlement_batches(db, "GW-1") == []

    def import_text(name: str, text: str, fmt: str = "csv", code: str = "SET-1") -> Any:
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        return gateways.import_settlement_file(db, ACTOR, code, "GW-1", name, fmt, str(tmp_path))

    with pytest.raises(ValidationError, match="wrong number of fields"):
        import_text("wide.csv", _HEADER + "\nS-1,r,,1.00,0.00,1.00,USD,2027-02-12,x\n")
    with pytest.raises(ValidationError, match="must be a list"):
        import_text("obj.json", "{}", "json")
    with pytest.raises(ValidationError, match="rows must be objects"):
        import_text("rows.json", "[1]", "json")
    with pytest.raises(ValidationError, match="no rows"):
        import_text("empty.csv", _HEADER + "\n")
    many = (
        _HEADER + "\n" + "".join(f"S-{i},r,,1.00,0.00,1.00,USD,2027-02-12\n" for i in range(5001))
    )
    with pytest.raises(ValidationError, match="more than 5000 rows"):
        import_text("many.csv", many)
    # Row-level money problems are recorded as exceptions, not raised.
    bad_rows = [
        {**_ROW, "gross": "0.00", "net": "0.00"},
        {**_ROW, "settlement_ref": "S-2", "fee": "-0.10", "net": "1.10"},
        {k: v for k, v in _ROW.items() if k != "net"},
    ]
    batch = import_text("bad.json", json.dumps(bad_rows), "json")
    assert (batch["rows_ok"], batch["rows_failed"]) == (0, 3)
    details = [r["detail"] for r in settlement_match.list_exceptions(db, "SET-1")]
    assert "gross must be positive" in details[0]
    assert "must not be negative" in details[1] and "missing column" in details[2]
    assert [r["code"] for r in gateways.list_settlement_batches(db, "GW-1")] == ["SET-1"]
    assert gateways.retire_gateway(db, ACTOR, "GW-1")["status"] == "retired"
    with pytest.raises(StateError, match="already retired"):
        gateways.retire_gateway(db, ACTOR, "GW-1")
    with pytest.raises(StateError, match="is retired"):
        import_text("late.csv", _HEADER + "\nS-9,r,,1.00,0.00,1.00,USD,2027-02-12\n", code="SET-2")


# (module, list function, valid status filter or None)
_LISTINGS: list[tuple[str, str, str | None]] = [
    ("careedu_collections", "list_collections", "ready"),
    ("careedu_people", "list_people", "active"),
    ("careedu_institutions", "list_institutions", None),
    ("careedu_garments", "list_garments", None),
    ("careedu_garments", "list_bags", None),
    ("careedu_subscriptions", "list_plans", None),
    ("careedu_billing", "list_charges", None),
    ("fb_loss", "list_losses", "reported"),
    ("fb_hygiene", "list_audits", "scheduled"),
    ("uniforms", "list_wearers", "active"),
    ("tender_intel", "list_competitors", "active"),
    ("leisure_turnaround", "list_jobs", "collected"),
    ("leisure_passes", "list_passes", "active"),
    ("leisure_venues", "list_venues", "active"),
    ("franchise_royalties", "list_statements", "draft"),
    ("franchise_audits", "list_audits", "scheduled"),
    ("receivables", "list_credit_notes", None),
    ("maritime_flights", "list_airline", "planned"),
    ("pharma_validation", "list_protocols", "draft"),
    ("pharma_quality", "list_deviations", "open"),
    ("ppe_issues", "list_issues", "issued"),
    ("locker_assignments", "list_assignments", "active"),
    ("locker_banks", "list_banks", "active"),
    ("audit_findings", "list_findings", "open"),
    ("warehouse_metrics", "list_metrics", "draft"),
    ("warehouse_contracts", "list_contracts", "draft"),
    ("retail_orders", "list_orders", "placed"),
    ("retail_plans", "list_plans", "active"),
    ("pack_recalls", "list_recalls", "open"),
    ("defence_units", "list_units", "active"),
    ("capital_facilities", "list_facilities", "draft"),
    ("spc_ncr", "list_ncrs", "open"),
    ("people2_cohorts", "list_cohorts", "planned"),
    ("factory_plants", "list_plants", "active"),
    ("factory_issues", "list_issues", "issued"),
    ("efleet_tariffs", "list_tariffs", "draft"),
    ("depot_uniforms", "list_programmes", "draft"),
    ("currencies", "list_currencies", "active"),
    ("civic_calloffs", "list_calloffs", "draft"),
    ("billing_runs", "list_runs", None),
    ("agri_audits", "list_audits", "recorded"),
    ("careedu_collections", "list_collections", "ready"),
    ("careedu_safeguarding", "list_collectors", "active"),
    ("careedu_institutions", "list_houses", None),
    ("careedu_lost", "list_lost_property", "held"),
    ("fb_service", "list_service_days", "open"),
    ("fb_groups", "list_groups", "active"),
    ("leisure_peak", "list_peak_plans", "draft"),
    ("leisure_towels", "list_programmes", "active"),
    ("franchise_transfers", "list_transfers", "draft"),
    ("supplier_invoices", "list_supplier_invoices", "received"),
    ("maritime_turnaround_views", "list_turnarounds", "planned"),
    ("towel_programmes", "list_programmes", "active"),
    ("locker_rounds", "list_rounds", "planned"),
    ("warehouse_jobs", "list_jobs", "active"),
    ("warehouse_dimensions", "list_dimensions", "active"),
]
_SEEDED = {
    "careedu_collections.list_collections": ["COL-1"],
    "careedu_people.list_people": ["RES-1"],
    "careedu_safeguarding.list_collectors": ["COLR-1"],
    "careedu_institutions.list_institutions": ["CARE-1"],
    "careedu_garments.list_garments": ["GAR-1"],
    "careedu_garments.list_bags": ["BAG-1"],
    "uniforms.list_wearers": ["W-ANA"],
    "tender_intel.list_competitors": ["RIVAL"],
}
# Listings that filter in Python instead of validating the status.
_UNVALIDATED = {("uniforms", "list_wearers")}


@pytest.mark.parametrize("chunk", range(7))
def test_listing_contracts_across_verticals(db: Database, chunk: int) -> None:
    care_home(db)
    segregation_rules(db)
    resident(db)
    bag_and_garment(db)
    ready_collection(db)
    collector(db)
    seed_restaurant(db)
    make_programme(db)
    uniforms.add_wearer(db, ACTOR, "W-ANA", "RST-01", "Ana", site_code="main")
    tender_intel.add_competitor(db, ACTOR, "RIVAL", "Rival Laundry")
    for module, name, status in _LISTINGS[chunk * 8 : (chunk + 1) * 8]:
        list_fn = getattr(importlib.import_module(f"linenloop.{module}"), name)
        rows = list_fn(db)
        assert [row["code"] for row in rows] == _SEEDED.get(f"{module}.{name}", []), name
        if status is not None:
            filtered = list_fn(db, status=status)
            assert all(row["status"] == status for row in filtered), name
            if (module, name) not in _UNVALIDATED:
                with pytest.raises(ValidationError, match="status must be one of"):
                    list_fn(db, status="bogus")
