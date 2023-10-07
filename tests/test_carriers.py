"""Carriers: rates, quotes, assignments and settlement."""

from __future__ import annotations

import pytest

from linenloop import carrier_assignments, carriers, territories, zones
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.deliveries import plan_delivery
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.items import add_item
from linenloop.plants import add_plant
from linenloop.routes import create_route
from linenloop.sites import add_site
from linenloop.vehicles import add_vehicle

ACTOR = "sam"


@pytest.fixture()
def seeded(db: Database) -> None:
    add_plant(db, ACTOR, "NORTH", "North plant", latitude=51.5, longitude=-0.12)
    add_customer(db, ACTOR, "HTL-01", "Harbour Hotel", "hotel")
    add_site(db, ACTOR, "HTL-01", "near", "Near", latitude=51.51, longitude=-0.12)
    add_item(db, ACTOR, "SHT-Q", "Queen sheet", "sheet", 185, 2400, weight_grams=650)
    zones.add_zone(db, ACTOR, "Z-INNER", "Inner", "NORTH", 0, 5000, 450)
    territories.add_territory(db, ACTOR, "T-1", "North round", "NORTH")
    add_vehicle(db, ACTOR, "VAN-1", "Sprinter", capacity_grams=800000, capacity_pieces=2000)
    carriers.add_carrier(
        db, ACTOR, "FASTCO", "Fast Co", contact_email="ops@fast.example", payment_terms_days=14
    )


def make_delivery(db: Database, code: str = "D-1") -> None:
    add_contract(
        db, ACTOR, f"C-{code}", "HTL-01", "2027-01-01", site_code="near", plant_code="NORTH"
    )
    set_contract_line(db, ACTOR, f"C-{code}", "SHT-Q", 100)
    set_contract_status(db, ACTOR, f"C-{code}", "active")
    plan_delivery(db, ACTOR, code, f"C-{code}", "2027-02-01")


def test_carrier_crud_and_status(db: Database, seeded: None) -> None:
    row = carriers.get_carrier(db, "FASTCO")
    assert row["payment_terms_days"] == 14
    assert row["status"] == "active"
    with pytest.raises(ConflictError):
        carriers.add_carrier(db, ACTOR, "FASTCO", "Again")
    with pytest.raises(ValidationError):
        carriers.add_carrier(db, ACTOR, "BADCO", "Bad", contact_email="not-an-email")
    assert [c["code"] for c in carriers.list_carriers(db)] == ["FASTCO"]
    carriers.set_carrier_status(db, ACTOR, "FASTCO", "paused")
    make_delivery(db)
    with pytest.raises(StateError):  # paused carriers take no work
        carrier_assignments.assign_carrier(
            db, ACTOR, "A-1", "FASTCO", "2027-02-01", 1000, delivery_code="D-1"
        )
    carriers.set_carrier_status(db, ACTOR, "FASTCO", "active")


def test_rates_overlap_and_effective_resolution(db: Database, seeded: None) -> None:
    carriers.add_rate(
        db, ACTOR, "FASTCO", "zone", "Z-INNER", "per_drop", 1200, "2027-01-01", "2027-03-31"
    )
    with pytest.raises(ConflictError):  # overlaps the first quarter rate
        carriers.add_rate(db, ACTOR, "FASTCO", "zone", "Z-INNER", "per_drop", 1300, "2027-03-01")
    carriers.add_rate(db, ACTOR, "FASTCO", "zone", "Z-INNER", "per_drop", 1400, "2027-04-01")
    # A different kind or scope may overlap freely.
    carriers.add_rate(db, ACTOR, "FASTCO", "zone", "Z-INNER", "per_kg", 90, "2027-01-01")
    carriers.add_rate(db, ACTOR, "FASTCO", "territory", "T-1", "per_drop", 1500, "2027-01-01")
    with pytest.raises(NotFoundError):
        carriers.add_rate(db, ACTOR, "FASTCO", "zone", "Z-NOPE", "per_drop", 100, "2027-01-01")
    assert len(carriers.list_rates(db, "FASTCO")) == 4
    march = carriers.quote(db, "FASTCO", "zone", "Z-INNER", "per_drop", 3, "2027-03-15")
    assert march["rate_cents"] == 1200
    assert march["amount_cents"] == 3600
    april = carriers.quote(db, "FASTCO", "zone", "Z-INNER", "per_drop", 3, "2027-04-15")
    assert april["rate_cents"] == 1400
    assert april["amount_cents"] == 4200
    with pytest.raises(NotFoundError):  # before any rate
        carriers.quote(db, "FASTCO", "zone", "Z-INNER", "per_drop", 1, "2026-12-31")


def test_quote_units_and_rounding(db: Database, seeded: None) -> None:
    carriers.add_rate(db, ACTOR, "FASTCO", "territory", "T-1", "per_kg", 90, "2027-01-01")
    carriers.add_rate(db, ACTOR, "FASTCO", "territory", "T-1", "per_km", 110, "2027-01-01")
    # 65 kg at 90c/kg.
    by_kg = carriers.quote(db, "FASTCO", "territory", "T-1", "per_kg", 65000, "2027-02-01")
    assert by_kg["amount_cents"] == 5850
    # 1 gram still rounds up to a whole cent.
    assert (
        carriers.quote(db, "FASTCO", "territory", "T-1", "per_kg", 1, "2027-02-01")["amount_cents"]
        == 1
    )
    # 12.5 km at 110c/km.
    by_km = carriers.quote(db, "FASTCO", "territory", "T-1", "per_km", 12500, "2027-02-01")
    assert by_km["amount_cents"] == 1375


def test_assignment_lifecycle(db: Database, seeded: None) -> None:
    make_delivery(db)
    create_route(db, ACTOR, "R-1", "Monday", "2027-02-01", "VAN-1", driver="Jo")
    with pytest.raises(ValidationError):  # exactly one of route/delivery
        carrier_assignments.assign_carrier(db, ACTOR, "A-1", "FASTCO", "2027-02-01", 3600)
    with pytest.raises(ValidationError):
        carrier_assignments.assign_carrier(
            db, ACTOR, "A-1", "FASTCO", "2027-02-01", 3600, route_code="R-1", delivery_code="D-1"
        )
    row = carrier_assignments.assign_carrier(
        db, ACTOR, "A-1", "FASTCO", "2027-02-01", 3600, route_code="R-1"
    )
    assert row["status"] == "assigned"
    assert row["route_code"] == "R-1"
    with pytest.raises(ConflictError):  # same work already assigned
        carrier_assignments.assign_carrier(
            db, ACTOR, "A-2", "FASTCO", "2027-02-01", 3600, route_code="R-1"
        )
    with pytest.raises(StateError):  # cannot pay before invoicing
        carrier_assignments.pay_assignment(db, ACTOR, "A-1", "2027-02-10")
    done = carrier_assignments.complete_assignment(db, ACTOR, "A-1", 3960, "2027-02-01")
    assert done["actual_cents"] == 3960
    invoiced = carrier_assignments.invoice_assignment(db, ACTOR, "A-1", "FC-100")
    assert invoiced["invoice_reference"] == "FC-100"
    paid = carrier_assignments.pay_assignment(db, ACTOR, "A-1", "2027-02-15")
    assert paid["status"] == "paid"
    assert paid["paid_on"] == "2027-02-15"
    assert [a["code"] for a in carrier_assignments.list_assignments(db, "FASTCO", "paid")] == [
        "A-1"
    ]


def test_cancel_and_retire_guard(db: Database, seeded: None) -> None:
    make_delivery(db)
    carrier_assignments.assign_carrier(
        db, ACTOR, "A-1", "FASTCO", "2027-02-01", 1200, delivery_code="D-1"
    )
    with pytest.raises(ConflictError):
        carriers.set_carrier_status(db, ACTOR, "FASTCO", "retired")
    cancelled = carrier_assignments.cancel_assignment(db, ACTOR, "A-1")
    assert cancelled["status"] == "cancelled"
    # Cancelled work can be assigned again.
    carrier_assignments.assign_carrier(
        db, ACTOR, "A-2", "FASTCO", "2027-02-01", 1200, delivery_code="D-1"
    )
    carrier_assignments.complete_assignment(db, ACTOR, "A-2", 1200, "2027-02-01")
    carrier_assignments.invoice_assignment(db, ACTOR, "A-2", "FC-1")
    carrier_assignments.pay_assignment(db, ACTOR, "A-2", "2027-02-15")
    assert carriers.set_carrier_status(db, ACTOR, "FASTCO", "retired")["status"] == "retired"


def test_settlement_report_variance_and_unpaid(db: Database, seeded: None) -> None:
    make_delivery(db, "D-1")
    make_delivery(db, "D-2")
    make_delivery(db, "D-3")
    carrier_assignments.assign_carrier(
        db, ACTOR, "A-1", "FASTCO", "2027-02-01", 3600, delivery_code="D-1"
    )
    carrier_assignments.complete_assignment(db, ACTOR, "A-1", 3960, "2027-02-01")
    carrier_assignments.invoice_assignment(db, ACTOR, "A-1", "FC-100")
    carrier_assignments.assign_carrier(
        db, ACTOR, "A-2", "FASTCO", "2027-02-03", 2400, delivery_code="D-2"
    )
    carrier_assignments.complete_assignment(db, ACTOR, "A-2", 2400, "2027-02-03")
    carrier_assignments.invoice_assignment(db, ACTOR, "A-2", "FC-101")
    carrier_assignments.pay_assignment(db, ACTOR, "A-2", "2027-02-17")
    carrier_assignments.assign_carrier(
        db, ACTOR, "A-3", "FASTCO", "2027-02-05", 1200, delivery_code="D-3"
    )
    report = carrier_assignments.settlement_report(db, "2027-02-01", "2027-02-28")
    assert report["quoted_cents"] == 7200
    assert report["actual_cents"] == 6360
    assert report["unpaid_cents"] == 3960
    assert report["paid_cents"] == 2400
    row = report["carriers"][0]
    assert row["assignments"] == 3
    assert row["open_quoted_cents"] == 1200
    # Actual 6360 against 6000 quoted for completed work: +360, +600 bps.
    assert row["variance_cents"] == 360
    assert row["variance_bps"] == 600
    assert carrier_assignments.settlement_report(db, "2027-03-01", "2027-03-31")["carriers"] == []
