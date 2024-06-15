"""Soil grading driving wash programme; loss charges and rates."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from foodbev_seed import make_programme, seed_restaurant
from linenloop import fb_loss, fb_programmes, fb_service, fb_soil
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_soil_grade_bands_and_surcharge(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    assert fb_soil.grade_for_score(0) == "light"
    assert fb_soil.grade_for_score(24) == "light"
    assert fb_soil.grade_for_score(25) == "medium"
    assert fb_soil.grade_for_score(75) == "grease_caked"
    # Kitchen cloth rental 40c, heavy surcharge 1200 bps -> 5c/piece
    # (40 x 0.12 = 4.8, half-up 5); 200 pieces -> 1000c, 12ml each.
    row = fb_soil.assess_soil(
        db, ACTOR, "SOIL-1", "PROG-1", "KIT-1", "2027-02-01", 200, 60, "heavy"
    )
    assert row["wash_program"] == "whites_hot"
    assert row["surcharge_cents"] == 1000
    assert row["chemical_ml_total"] == 2400
    with pytest.raises(ValidationError, match="is grade heavy"):
        fb_soil.assess_soil(db, ACTOR, "SOIL-2", "PROG-1", "KIT-1", "2027-02-01", 10, 60, "light")


def test_soil_apply_sets_wash_override_newest_only(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    fb_soil.assess_soil(db, ACTOR, "SOIL-1", "PROG-1", "KIT-1", "2027-02-01", 100, 30, "medium")
    fb_soil.assess_soil(
        db, ACTOR, "SOIL-2", "PROG-1", "KIT-1", "2027-02-03", 100, 90, "grease_caked"
    )
    with pytest.raises(ConflictError, match="newer"):
        fb_soil.apply_assessment(db, ACTOR, "SOIL-1")
    applied = fb_soil.apply_assessment(db, ACTOR, "SOIL-2")
    assert applied["status"] == "applied"
    programme = fb_programmes.get_programme(db, "PROG-1")
    kitchen = next(ln for ln in programme["lines"] if ln["item_code"] == "KIT-1")
    assert kitchen["effective_wash_program"] == "thermal_disinfect"
    fb_soil.reject_assessment(db, ACTOR, "SOIL-1", "superseded")
    with pytest.raises(StateError):
        fb_soil.apply_assessment(db, ACTOR, "SOIL-1")


def test_soil_summary(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    fb_soil.assess_soil(db, ACTOR, "SOIL-1", "PROG-1", "NAP-1", "2027-02-01", 300, 10, "light")
    fb_soil.assess_soil(
        db, ACTOR, "SOIL-2", "PROG-1", "KIT-1", "2027-02-01", 100, 80, "grease_caked"
    )
    summary = fb_soil.soil_summary(db, "PROG-1", "2027-02-01", "2027-02-28")
    assert summary["total_pieces"] == 400
    assert summary["heavy_bps"] == 2500
    # Grease-caked kitchen cloth: 40c x 2500 bps = 10c/piece x 100.
    assert summary["surcharge_cents"] == 1000


def test_loss_charge_snapshot_and_state_machine(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    # 10 napkins x 600c replacement x 5000 bps share = 3000c.
    loss = fb_loss.report_loss(
        db,
        ACTOR,
        "LOSS-1",
        "PROG-1",
        "NAP-1",
        "lost",
        10,
        "2027-02-01",
        "2027-02-03",
        5000,
    )
    assert loss["charge_cents"] == 3000
    assert loss["unit_replacement_cents"] == 600
    with pytest.raises(StateError):  # reported -> charged skips confirmed
        fb_loss.set_loss_status(db, ACTOR, "LOSS-1", "charged")
    with pytest.raises(ValidationError, match="reason is required"):
        fb_loss.set_loss_status(db, ACTOR, "LOSS-1", "waived")
    fb_loss.set_loss_status(db, ACTOR, "LOSS-1", "confirmed")
    charged = fb_loss.set_loss_status(db, ACTOR, "LOSS-1", "charged")
    assert charged["status"] == "charged"
    with pytest.raises(StateError):
        fb_loss.set_loss_status(db, ACTOR, "LOSS-1", "waived", "too late")


def test_loss_guards(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    with pytest.raises(ValidationError, match="discovered"):
        fb_loss.report_loss(
            db,
            ACTOR,
            "LOSS-1",
            "PROG-1",
            "NAP-1",
            "lost",
            1,
            "2027-02-03",
            "2027-02-01",
            10000,
        )
    with pytest.raises(ConflictError, match="never issued"):
        fb_loss.report_loss(
            db,
            ACTOR,
            "LOSS-2",
            "PROG-1",
            "JKT-1",
            "lost",
            1,
            "2027-02-01",
            "2027-02-01",
            10000,
        )
    zero = fb_loss.report_loss(
        db,
        ACTOR,
        "LOSS-3",
        "PROG-1",
        "NAP-1",
        "stained_writeoff",
        2,
        "2027-02-01",
        "2027-02-01",
        0,
    )
    assert zero["charge_cents"] == 0
    fb_loss.set_loss_status(db, ACTOR, "LOSS-3", "confirmed")
    with pytest.raises(ConflictError, match="waive it instead"):
        fb_loss.set_loss_status(db, ACTOR, "LOSS-3", "charged")


def test_loss_summary_rate_against_issued(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    fb_service.record_service_day(db, ACTOR, "SD-1", "PROG-1", "2027-02-01", 100, 200)
    fb_service.close_service_day(db, ACTOR, "SD-1", 196, 0, 4)
    fb_loss.report_loss(
        db,
        ACTOR,
        "LOSS-1",
        "PROG-1",
        "NAP-1",
        "lost",
        4,
        "2027-02-01",
        "2027-02-02",
        10000,
    )
    fb_loss.set_loss_status(db, ACTOR, "LOSS-1", "confirmed")
    fb_loss.set_loss_status(db, ACTOR, "LOSS-1", "charged")
    fb_loss.report_loss(
        db,
        ACTOR,
        "LOSS-2",
        "PROG-1",
        "TBL-1",
        "broken",
        1,
        "2027-02-01",
        "2027-02-02",
        10000,
    )
    fb_loss.set_loss_status(db, ACTOR, "LOSS-2", "disputed", "count contested")
    summary = fb_loss.loss_summary(db, "RST-01", "main", "2027-02-01", "2027-02-28")
    assert summary["pieces_lost"] == 5
    assert summary["pieces_issued"] == 200
    assert summary["loss_bps"] == 250
    assert summary["charged_cents"] == 2400  # 4 x 600
    assert summary["disputed_cents"] == 3000  # 1 x 3000 tablecloth
    assert summary["pending_cents"] == 0


def test_soil_on_paused_programme_and_unknown_line(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    fb_programmes.set_programme_status(db, ACTOR, "PROG-1", "paused")
    row = fb_soil.assess_soil(
        db, ACTOR, "SOIL-1", "PROG-1", "NAP-1", "2027-02-01", 100, 40, "medium"
    )
    # Napkin rental 25c, medium surcharge 500 bps -> 1c/piece (1.25 half-up 1).
    assert row["surcharge_cents"] == 100
    with pytest.raises(ConflictError, match="no line"):
        fb_soil.assess_soil(db, ACTOR, "SOIL-2", "PROG-1", "JKT-1", "2027-02-01", 10, 40, "medium")
    listed = fb_soil.list_assessments(db, status="recorded", programme_code="PROG-1")
    assert [r["code"] for r in listed] == ["SOIL-1"]


def test_loss_dispute_then_confirm_and_waive(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    fb_loss.report_loss(
        db,
        ACTOR,
        "LOSS-1",
        "PROG-1",
        "TBL-1",
        "theft",
        2,
        "2027-02-01",
        "2027-02-05",
        10000,
    )
    disputed = fb_loss.set_loss_status(db, ACTOR, "LOSS-1", "disputed", "count contested")
    assert disputed["resolution_note"] == "count contested"
    fb_loss.set_loss_status(db, ACTOR, "LOSS-1", "confirmed")
    charged = fb_loss.set_loss_status(db, ACTOR, "LOSS-1", "charged")
    assert charged["charge_cents"] == 6000
    fb_loss.report_loss(
        db,
        ACTOR,
        "LOSS-2",
        "PROG-1",
        "NAP-1",
        "lost",
        3,
        "2027-02-01",
        "2027-02-02",
        10000,
    )
    waived = fb_loss.set_loss_status(db, ACTOR, "LOSS-2", "waived", "found in store room")
    assert waived["status"] == "waived"
    summary = fb_loss.loss_summary(db, "RST-01", "main", "2027-02-01", "2027-02-28")
    assert summary["charged_cents"] == 6000
    assert summary["pieces_lost"] == 5  # waived pieces still vanished on paper
    assert {r["kind"] for r in summary["by_kind"]} == {"theft", "lost"}


def test_loss_charge_rounding_half_up(db: Database) -> None:
    seed_restaurant(db)
    make_programme(db)
    # 1 napkin x 600c x 3333 bps = 199.98c -> 200c.
    loss = fb_loss.report_loss(
        db,
        ACTOR,
        "LOSS-R",
        "PROG-1",
        "NAP-1",
        "lost",
        1,
        "2027-02-01",
        "2027-02-01",
        3333,
    )
    assert loss["charge_cents"] == 200
    with pytest.raises(ValidationError):
        fb_loss.report_loss(
            db,
            ACTOR,
            "LOSS-F",
            "PROG-1",
            "NAP-1",
            "lost",
            1,
            "2027-02-01",
            "2027-02-01",
            50.0,  # type: ignore[arg-type]
        )
