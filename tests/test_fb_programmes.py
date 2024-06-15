"""Programmes and daily service: par arithmetic, guards, variance."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from foodbev_seed import make_programme, seed_restaurant
from linenloop import fb_programmes, fb_service
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.foodbev_common import par_pieces, split_cumulative


def test_par_arithmetic_exact() -> None:
    # 100 covers x 0.5 = 50/day, x3 days = 150, +10% = 165.
    assert par_pieces(100, 500, 3, 1000) == 165
    # Ceiling at each stage: 33 x 0.333 = 10.989 -> 11/day.
    assert par_pieces(33, 333, 1, 0) == 11
    assert par_pieces(33, 333, 2, 500) == 24  # 22 x 1.05 = 23.1 -> 24


def test_split_cumulative_sums_exactly() -> None:
    assert split_cumulative(10001, [6000, 4000]) == [6001, 4000]
    assert split_cumulative(100, [1, 1, 1]) == [33, 34, 33]
    with pytest.raises(ValidationError):
        split_cumulative(100, [0, 0])


def test_programme_par_and_daily_cost(db: Database) -> None:
    seed_restaurant(db)
    programme = make_programme(db)
    assert programme["status"] == "active"
    assert programme["par_total_pieces"] == 165 + 450 + 252
    assert programme["daily_cost_cents"] == 41130
    report = fb_programmes.par_report(db, "PROG-1")
    assert report["par_by_role"] == {"kitchen": 252, "table": 615}


def test_activation_needs_table_line(db: Database) -> None:
    seed_restaurant(db)
    fb_programmes.add_programme(
        db,
        ACTOR,
        "P-X",
        "RST-01",
        "main",
        "Kitchen only",
        "canteen",
        40,
        2,
        "mon,wed",
        "2027-01-04",
    )
    with pytest.raises(ConflictError, match="no lines"):
        fb_programmes.set_programme_status(db, ACTOR, "P-X", "active")
    fb_programmes.set_programme_line(db, ACTOR, "P-X", "KIT-1", "kitchen", 800, 0)
    with pytest.raises(ConflictError, match="no table line"):
        fb_programmes.set_programme_status(db, ACTOR, "P-X", "active")


def test_line_role_category_guard(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db, activate=False)
    with pytest.raises(ValidationError, match="uniform"):
        fb_programmes.set_programme_line(db, ACTOR, "PROG-1", "JKT-1", "table", 100, 0)


def test_lines_frozen_while_active_and_covers_restate(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    with pytest.raises(StateError, match="pause it"):
        fb_programmes.set_programme_line(db, ACTOR, "PROG-1", "NAP-1", "table", 2000, 0)
    updated = fb_programmes.set_covers(db, ACTOR, "PROG-1", 120, "terrace opened")
    # 120 covers: tablecloth 60x3x1.1=198, napkin 540, kitchen 96x3x1.05=303 (302.4 ceil)
    assert updated["par_total_pieces"] == 198 + 540 + 303
    with pytest.raises(ConflictError, match="already expects"):
        fb_programmes.set_covers(db, ACTOR, "PROG-1", 120, "again")


def test_programme_validation(db: Database) -> None:
    seed_restaurant(db)
    with pytest.raises(ValidationError):
        fb_programmes.add_programme(
            db,
            ACTOR,
            "P-0",
            "RST-01",
            "main",
            "Zero",
            "cafe",
            0,
            2,
            "mon",
            "2027-01-04",
        )
    with pytest.raises(ValidationError):  # float covers refused
        fb_programmes.add_programme(
            db,
            ACTOR,
            "P-F",
            "RST-01",
            "main",
            "Float",
            "cafe",
            10.5,  # type: ignore[arg-type]
            2,
            "mon",
            "2027-01-04",
        )
    with pytest.raises(NotFoundError):
        fb_programmes.get_programme(db, "NOPE")
    make_programme(db)
    with pytest.raises(ConflictError, match="already exists"):
        fb_programmes.add_programme(
            db,
            ACTOR,
            "PROG-1",
            "RST-01",
            "main",
            "Dup",
            "cafe",
            10,
            2,
            "mon",
            "2027-01-04",
        )


def test_service_day_variance_and_close(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    # 2027-01-04 is a Monday. 90 covers: table expected 45 + 135 = 180.
    day = fb_service.record_service_day(db, ACTOR, "SD-1", "PROG-1", "2027-01-04", 90, 175)
    assert day["expected_table_pieces"] == 180
    assert day["issue_variance_pieces"] == -5
    assert day["covers_variance"] == -10
    with pytest.raises(ConflictError, match="accounted for"):
        fb_service.close_service_day(db, ACTOR, "SD-1", 170, 0, 0)
    closed = fb_service.close_service_day(db, ACTOR, "SD-1", 168, 4, 3)
    assert closed["status"] == "closed"
    assert closed["unaccounted_pieces"] == 0
    with pytest.raises(StateError):
        fb_service.close_service_day(db, ACTOR, "SD-1", 175, 0, 0)


def test_service_day_guards(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    # 2027-01-03 is a Sunday: not a service weekday for PROG-1.
    with pytest.raises(ValidationError, match="not a service weekday"):
        fb_service.record_service_day(db, ACTOR, "SD-SUN", "PROG-1", "2027-01-03", 10, 10)
    fb_service.record_service_day(db, ACTOR, "SD-1", "PROG-1", "2027-01-04", 90, 180)
    with pytest.raises(ConflictError, match="already has service day"):
        fb_service.record_service_day(db, ACTOR, "SD-2", "PROG-1", "2027-01-04", 90, 180)
    with pytest.raises(ConflictError, match="open service day"):
        fb_programmes.set_programme_status(db, ACTOR, "PROG-1", "ended")


def test_service_summary(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    fb_service.record_service_day(db, ACTOR, "SD-1", "PROG-1", "2027-01-04", 100, 200)
    fb_service.close_service_day(db, ACTOR, "SD-1", 196, 0, 4)
    fb_service.record_service_day(db, ACTOR, "SD-2", "PROG-1", "2027-01-05", 100, 200)
    fb_service.close_service_day(db, ACTOR, "SD-2", 200, 0, 0)
    summary = fb_service.service_summary(db, "PROG-1", "2027-01-01", "2027-01-31")
    assert summary["days"] == 2
    assert summary["issued"] == 400
    assert summary["missing"] == 4
    assert summary["missing_bps"] == 100
    assert summary["expected_pieces"] == 400  # 100 covers: 50 + 150 a day


def test_contract_link_must_match_customer_and_site(db: Database) -> None:
    from linenloop.contracts import add_contract

    seed_restaurant(db)
    add_contract(db, ACTOR, "C-OTHER", "RST-02", "2027-01-01", site_code="north")
    with pytest.raises(StateError, match="belongs to"):
        fb_programmes.add_programme(
            db,
            ACTOR,
            "P-C",
            "RST-01",
            "main",
            "Wrong contract",
            "cafe",
            50,
            2,
            "mon",
            "2027-01-04",
            contract_code="C-OTHER",
        )
    add_contract(db, ACTOR, "C-1", "RST-01", "2027-01-01", site_code="main")
    programme = fb_programmes.add_programme(
        db,
        ACTOR,
        "P-C",
        "RST-01",
        "main",
        "Linked",
        "cafe",
        50,
        2,
        "mon",
        "2027-01-04",
        contract_code="C-1",
    )
    assert programme["contract_code"] == "C-1"


def test_pause_resume_and_line_removal(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    fb_programmes.set_programme_status(db, ACTOR, "PROG-1", "paused")
    trimmed = fb_programmes.remove_programme_line(db, ACTOR, "PROG-1", "KIT-1", "kitchen")
    assert trimmed["par_total_pieces"] == 615
    with pytest.raises(ConflictError, match="no kitchen line"):
        fb_programmes.remove_programme_line(db, ACTOR, "PROG-1", "KIT-1", "kitchen")
    resumed = fb_programmes.set_programme_status(db, ACTOR, "PROG-1", "active")
    assert resumed["status"] == "active"
    with pytest.raises(StateError, match="already active"):
        fb_programmes.set_programme_status(db, ACTOR, "PROG-1", "active")


def test_programme_list_filters_and_audit_trail(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    make_programme(db, code="PROG-9", customer="RST-02", site="north", activate=False)
    assert [p["code"] for p in fb_programmes.list_programmes(db, status="active")] == ["PROG-1"]
    assert [p["code"] for p in fb_programmes.list_programmes(db, customer_code="RST-02")] == [
        "PROG-9"
    ]
    actions = [
        str(r["action"])
        for r in db.query("SELECT action FROM audit_log WHERE entity = 'fb_programme' ORDER BY id")
    ]
    assert actions[:2] == ["fb_programme.add", "fb_programme.line"]
    assert "fb_programme.status" in actions
    actors = {str(r["actor"]) for r in db.query("SELECT actor FROM audit_log")}
    assert actors == {ACTOR}


def test_blank_actor_refused(db: Database) -> None:
    seed_restaurant(db)
    with pytest.raises(ValidationError, match="actor is required"):
        fb_programmes.add_programme(
            db,
            "  ",
            "P-A",
            "RST-01",
            "main",
            "No actor",
            "cafe",
            50,
            2,
            "mon",
            "2027-01-04",
        )


def test_service_day_before_programme_start(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    # 2026-12-31 is a Thursday (a service weekday) but before starts_on.
    with pytest.raises(ValidationError, match="before the programme starts"):
        fb_service.record_service_day(db, ACTOR, "SD-EARLY", "PROG-1", "2026-12-31", 10, 10)
    summary = fb_service.service_summary(db, "PROG-1", "2027-02-01", "2027-02-28")
    assert summary["days"] == 0
    assert summary["missing_bps"] is None
