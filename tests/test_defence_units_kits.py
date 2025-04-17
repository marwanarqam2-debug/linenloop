"""Units, contracts, kits and deployments: exact figures and guards."""

from __future__ import annotations

import pytest

from defence_seed import (
    ACTOR,
    DEPLOYMENT_CHARGES_CENTS,
    KIT_PIECES,
    KIT_REPLACEMENT_CENTS,
    KIT_WASH_CENTS,
    army,
    closed_deployment,
    issued_deployment,
    planned_deployment,
)
from linenloop import defence_contracts, defence_deployments, defence_kits, defence_units
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError


def test_kit_quote_exact_with_spares_rounded_up(db: Database) -> None:
    army(db)
    quote = defence_kits.quote_kit(db, "FIELD-KIT", 100)
    assert quote["total_pieces"] == KIT_PIECES
    assert quote["wash_cents"] == KIT_WASH_CENTS
    assert quote["replacement_cents"] == KIT_REPLACEMENT_CENTS
    lines = {line["item_code"]: line for line in quote["lines"]}  # type: ignore[union-attr]
    assert lines["BLANKET"]["required_qty"] == 220
    assert lines["SHEET-D"]["required_qty"] == 110
    # 7 personnel: blankets ceil(14 * 1.1) = 16, sheets ceil(7 * 1.1) = 8.
    small = defence_kits.quote_kit(db, "FIELD-KIT", 7)
    assert small["total_pieces"] == 24
    assert small["wash_cents"] == 16 * 80 + 8 * 60


def test_deployment_snapshot_and_graded_return_charges(db: Database) -> None:
    closed_deployment(db)
    deployment = defence_deployments.get_deployment(db, "DEP-1")
    assert deployment["status"] == "closed"
    assert deployment["required_pieces"] == KIT_PIECES
    assert deployment["issued_pieces"] == KIT_PIECES
    assert deployment["accounted_pieces"] == KIT_PIECES
    assert deployment["outstanding_pieces"] == 0
    assert deployment["damage_cents"] == 5250
    assert deployment["loss_cents"] == 15_000
    assert deployment["late_cents"] == 2420
    assert deployment["charges_cents"] == DEPLOYMENT_CHARGES_CENTS


def test_contract_statement_and_minimum(db: Database) -> None:
    closed_deployment(db)
    statement = defence_contracts.contract_statement(db, "LAUN-1", "2027-03-01", "2027-03-31")
    assert statement["deployment_cents"] == DEPLOYMENT_CHARGES_CENTS
    assert statement["subtotal_cents"] == DEPLOYMENT_CHARGES_CENTS
    assert statement["minimum_shortfall_cents"] == 0
    assert statement["total_cents"] == DEPLOYMENT_CHARGES_CENTS
    # A silent period bills nothing, minimum notwithstanding.
    quiet = defence_contracts.contract_statement(db, "LAUN-1", "2027-06-01", "2027-06-30")
    assert quiet["total_cents"] == 0


def test_split_return_costs_the_same_as_one_return(db: Database) -> None:
    issued_deployment(db)
    defence_deployments.return_deployment(
        db, ACTOR, "DEP-1", "2027-03-20", {"BLANKET": (100, 5, 5)}
    )
    midway = defence_deployments.get_deployment(db, "DEP-1")
    assert midway["status"] == "returning"
    assert midway["outstanding_pieces"] == 220
    defence_deployments.return_deployment(
        db,
        ACTOR,
        "DEP-1",
        "2027-03-22",
        {"BLANKET": (100, 5, 5), "SHEET-D": (105, 5, 0)},
    )
    final = defence_deployments.get_deployment(db, "DEP-1")
    assert final["charges_cents"] == DEPLOYMENT_CHARGES_CENTS


def test_short_issue_records_shortfall(db: Database) -> None:
    planned_deployment(db)
    deployment = defence_deployments.issue_deployment(
        db, ACTOR, "DEP-1", "2027-03-01", {"BLANKET": 200}
    )
    assert deployment["issued_pieces"] == 200
    assert deployment["shortfall_pieces"] == 130
    defence_deployments.return_deployment(
        db, ACTOR, "DEP-1", "2027-03-10", {"BLANKET": (200, 0, 0)}
    )
    closed = defence_deployments.set_deployment_status(
        db, ACTOR, "DEP-1", "closed", on="2027-03-10"
    )
    assert closed["charges_cents"] == 0


def test_issue_and_return_guards(db: Database) -> None:
    planned_deployment(db)
    with pytest.raises(ValidationError, match="exceeds the required"):
        defence_deployments.issue_deployment(db, ACTOR, "DEP-1", "2027-03-01", {"BLANKET": 221})
    with pytest.raises(ValidationError, match="carries no TUNIC"):
        defence_deployments.issue_deployment(db, ACTOR, "DEP-1", "2027-03-01", {"TUNIC": 1})
    with pytest.raises(ValidationError, match="whole pieces"):
        defence_deployments.issue_deployment(
            db,
            ACTOR,
            "DEP-1",
            "2027-03-01",
            {"BLANKET": True},  # type: ignore[dict-item]
        )
    defence_deployments.issue_deployment(db, ACTOR, "DEP-1", "2027-03-01", {"BLANKET": 220})
    with pytest.raises(StateError, match="only planned"):
        defence_deployments.issue_deployment(db, ACTOR, "DEP-1", "2027-03-02", {"SHEET-D": 1})
    with pytest.raises(ValidationError, match="exceeds the 220 issued"):
        defence_deployments.return_deployment(
            db, ACTOR, "DEP-1", "2027-03-05", {"BLANKET": (221, 0, 0)}
        )
    defence_deployments.return_deployment(db, ACTOR, "DEP-1", "2027-03-06", {"BLANKET": (1, 0, 0)})
    with pytest.raises(StateError, match="unaccounted"):
        defence_deployments.set_deployment_status(db, ACTOR, "DEP-1", "closed")


def test_kit_line_must_be_priced_on_contract(db: Database) -> None:
    army(db)
    with pytest.raises(StateError, match="not priced on contract"):
        defence_kits.add_kit_line(db, ACTOR, "FIELD-KIT", "TUNIC", 1)
    with pytest.raises(ValidationError, match="already has a line"):
        defence_kits.add_kit_line(db, ACTOR, "FIELD-KIT", "BLANKET", 1)


def test_contract_activation_needs_lines_and_active_unit(db: Database) -> None:
    army(db)
    defence_contracts.add_contract(db, ACTOR, "LAUN-2", "BN-1", "laundry", "2027-01-01")
    with pytest.raises(StateError, match="prices no items"):
        defence_contracts.set_contract_status(db, ACTOR, "LAUN-2", "active")
    with pytest.raises(StateError, match="cannot move"):
        defence_contracts.set_contract_status(db, ACTOR, "LAUN-1", "draft")
    with pytest.raises(ConflictError, match="already exists"):
        defence_units.add_unit(db, ACTOR, "BN-1", "MOD-01", "Again", "army")
    with pytest.raises(NotFoundError, match="no such unit"):
        defence_units.get_unit(db, "BN-99")


def test_unit_cannot_disband_under_live_commitments(db: Database) -> None:
    issued_deployment(db)
    with pytest.raises(StateError, match="live commitment"):
        defence_units.set_unit_status(db, ACTOR, "BN-1", "disbanded")
    suspended = defence_units.set_unit_status(db, ACTOR, "BN-1", "suspended")
    assert suspended["status"] == "suspended"
    with pytest.raises(StateError, match="needs an active unit"):
        defence_contracts.add_contract(db, ACTOR, "LAUN-9", "BN-1", "laundry", "2027-01-01")


def test_deployment_must_fit_contract_term(db: Database) -> None:
    army(db)
    with pytest.raises(StateError, match="ends after contract"):
        defence_deployments.add_deployment(
            db, ACTOR, "DEP-LATE", "FIELD-KIT", 10, "2027-12-01", "2028-01-15"
        )
    with pytest.raises(ValidationError, match="whole pieces"):
        defence_kits.quote_kit(db, "FIELD-KIT", 10.5)  # type: ignore[arg-type]


def test_audit_trail_names_actor(db: Database) -> None:
    closed_deployment(db)
    rows = db.query("SELECT action, actor FROM audit_log WHERE entity LIKE 'defence%' ORDER BY id")
    actions = [row["action"] for row in rows]
    assert "defence_deployment.issue" in actions
    assert "defence_deployment.return" in actions
    assert all(row["actor"] == ACTOR for row in rows)
