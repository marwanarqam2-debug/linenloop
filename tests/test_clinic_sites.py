"""Clinic sites, units, programmes and pars: compatibility is enforced."""

from __future__ import annotations

import pytest

from clinic_seed import dental_world
from conftest import ACTOR
from linenloop import clinic_programmes, clinic_sites
from linenloop.db import Database
from linenloop.errors import ConflictError, LinenloopError, StateError, ValidationError


def test_site_capacity_must_match_kind(db: Database) -> None:
    with pytest.raises(ConflictError, match="at least one of chairs"):
        clinic_sites.add_site(db, ACTOR, "DENT-X", "No Chairs", "dental", "CUST-1", vehicles=2)
    with pytest.raises(ConflictError, match="at least one of vehicles"):
        clinic_sites.add_site(db, ACTOR, "AMB-X", "No Vans", "ambulance", "CUST-2", chairs=2)
    with pytest.raises(ValidationError, match="site kind"):
        clinic_sites.add_site(db, ACTOR, "HOSP-X", "Hospital", "hospital", "CUST-3", chairs=2)
    site = clinic_sites.add_site(
        db, ACTOR, "VET-1", "Paws Vet", "vet", "CUST-4", chairs=2, decon_sla_hours=12
    )
    assert site["site_kind"] == "vet" and site["decon_sla_hours"] == 12
    assert [row["code"] for row in clinic_sites.list_sites(db, site_kind="vet")] == ["VET-1"]


def test_unit_kind_and_synthetic_reference(db: Database) -> None:
    clinic_sites.add_site(db, ACTOR, "DENT-1", "Dental", "dental", "CUST-1", chairs=2)
    with pytest.raises(ValidationError, match="unit kind"):
        clinic_sites.add_unit(db, ACTOR, "VEH-9", "DENT-1", "vehicle", "SYN-900", 50)
    with pytest.raises(ValidationError, match="synthetic code"):
        clinic_sites.add_unit(db, ACTOR, "CHAIR-9", "DENT-1", "chair", "Mrs Smith", 50)
    unit = clinic_sites.add_unit(db, ACTOR, "CHAIR-9", "DENT-1", "chair", "SYN-109", 50)
    assert unit["site_code"] == "DENT-1" and unit["capacity_pieces"] == 50
    with pytest.raises(LinenloopError):
        clinic_sites.add_unit(db, ACTOR, "CHAIR-10", "DENT-1", "chair", "SYN-109", 50)


def test_programme_kind_must_fit_site(db: Database) -> None:
    clinic_sites.add_site(db, ACTOR, "AMB-1", "Ambulance", "ambulance", "CUST-1", vehicles=1)
    with pytest.raises(ValidationError, match="programme kind"):
        clinic_programmes.add_programme(
            db, ACTOR, "P-1", "AMB-1", "chair_linen", "Chairs", "2027-02-01", 85
        )
    with pytest.raises(ValidationError, match="per-piece price must be integer cents"):
        clinic_programmes.add_programme(
            db,
            ACTOR,
            "P-2",
            "AMB-1",
            "vehicle_stock",
            "Stock",
            "2027-02-01",
            0.85,  # type: ignore[arg-type]
        )


def test_programme_activation_needs_pars(db: Database) -> None:
    clinic_sites.add_site(db, ACTOR, "DENT-1", "Dental", "dental", "CUST-1", chairs=1)
    clinic_sites.add_unit(db, ACTOR, "CHAIR-1", "DENT-1", "chair", "SYN-101", 40)
    clinic_programmes.add_programme(
        db, ACTOR, "P-1", "DENT-1", "chair_linen", "Chairs", "2027-02-01", 85
    )
    with pytest.raises(StateError, match="no par lines"):
        clinic_programmes.set_programme_status(db, ACTOR, "P-1", "active")
    clinic_programmes.set_par(db, ACTOR, "P-1", "CHAIR-1", "towel", 20, 5)
    active = clinic_programmes.set_programme_status(db, ACTOR, "P-1", "active")
    assert active["status"] == "active"
    detail = clinic_programmes.programme_detail(db, "P-1")
    assert detail["par_lines"][0]["par_qty"] == 20
    assert detail["exchange_totals"]["exchanges"] == 0


def test_par_capacity_and_floor_rules(db: Database) -> None:
    dental_world(db)
    # CHAIR-1 already promises 55 of 100 pieces; 46 more over-promises it.
    with pytest.raises(ConflictError, match="over its capacity"):
        clinic_programmes.set_par(db, ACTOR, "PROG-CHAIR", "CHAIR-1", "gown", 46, 0)
    with pytest.raises(ConflictError, match="cannot exceed par"):
        clinic_programmes.set_par(db, ACTOR, "PROG-CHAIR", "CHAIR-1", "gown", 5, 6)
    with pytest.raises(ValidationError, match="item kind"):
        clinic_programmes.set_par(db, ACTOR, "PROG-CHAIR", "CHAIR-1", "blanket", 5, 0)
    par = clinic_programmes.set_par(db, ACTOR, "PROG-CHAIR", "CHAIR-1", "towel", 32, 12)
    assert par["par_qty"] == 32 and par["min_qty"] == 12


def test_par_shortfall_reads_the_ledger(db: Database) -> None:
    dental_world(db)
    assert clinic_programmes.par_shortfalls(db, "DENT-1") == []
    # Raise the towel floor above the 22 outstanding: short by 8.
    clinic_programmes.set_par(db, ACTOR, "PROG-CHAIR", "CHAIR-1", "towel", 40, 30)
    rows = clinic_programmes.par_shortfalls(db, "DENT-1")
    assert [(row["item_kind"], row["outstanding_qty"], row["deficit_qty"]) for row in rows] == [
        ("towel", 22, 8)
    ]


def test_site_close_and_unit_retire_guards(db: Database) -> None:
    dental_world(db)
    with pytest.raises(StateError, match="live programme"):
        clinic_sites.set_site_status(db, ACTOR, "DENT-1", "closed")
    with pytest.raises(StateError, match="outstanding"):
        clinic_sites.set_unit_status(db, ACTOR, "CHAIR-1", "retired")
    paused = clinic_sites.set_site_status(db, ACTOR, "DENT-1", "paused")
    assert paused["status"] == "paused"
    with pytest.raises(StateError, match="already paused"):
        clinic_sites.set_site_status(db, ACTOR, "DENT-1", "paused")
    clinic_sites.set_site_status(db, ACTOR, "DENT-1", "active")
    maintained = clinic_sites.set_unit_status(db, ACTOR, "SURG-1", "maintenance")
    assert maintained["status"] == "maintenance"


def test_programme_end_refuses_open_quarantine(db: Database) -> None:
    dental_world(db)
    with pytest.raises(StateError, match="open quarantine"):
        clinic_programmes.set_programme_status(db, ACTOR, "PROG-CHAIR", "ended")
    ended = clinic_programmes.set_programme_status(db, ACTOR, "PROG-STER", "ended")
    assert ended["status"] == "ended"
    with pytest.raises(StateError, match="pars are frozen"):
        clinic_programmes.set_par(db, ACTOR, "PROG-STER", "SURG-1", "drape", 5, 0)


def test_site_detail_counts(db: Database) -> None:
    dental_world(db)
    detail = clinic_sites.site_detail(db, "DENT-1")
    assert detail["active_units"] == 2
    assert detail["active_programmes"] == 3
    assert detail["open_quarantines"] == 1
    assert detail["active_wearers"] == 1
