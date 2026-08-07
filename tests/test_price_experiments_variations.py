"""Guardrailed price experiments and contract variation orders."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_contract, make_customer, make_item
from linenloop import contract_variation_apply as apply_var
from linenloop import contract_variations as var
from linenloop import price_experiment_results as pxr
from linenloop import price_experiments as px
from linenloop.contracts import get_contract, list_contract_lines
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.rate_cards import create_card, set_card_line, set_card_status


def _card(db: Database, code: str, price: int) -> None:
    create_card(db, ACTOR, code, code)
    set_card_line(db, ACTOR, code, "SHT-Q", 1, price)
    set_card_status(db, ACTOR, code, "active")


def _cards(db: Database) -> None:
    make_customer(db)
    make_item(db)
    _card(db, "CTRL", 200)
    _card(db, "TREAT", 190)


def _experiment(db: Database, code: str = "PX1", **kwargs: object) -> None:
    px.create_price_experiment(db, ACTOR, code, "CTRL", "TREAT", 100, **kwargs)  # type: ignore[arg-type]
    px.set_price_experiment_status(db, ACTOR, code, "running")


def _contracts(db: Database, count: int = 12) -> list[str]:
    codes = []
    for index in range(count):
        code = f"C-{index:02d}"
        make_contract(db, code=code)
        codes.append(code)
    return codes


def _arms(db: Database, code: str, contracts: list[str]) -> dict[str, list[str]]:
    arms: dict[str, list[str]] = {"control": [], "treatment": []}
    for contract in contracts:
        assignment = px.assign_contract(db, ACTOR, code, contract)
        arms[str(assignment["variant"])].append(contract)
    return arms


def test_guardrail_check_exact(db: Database) -> None:
    _cards(db)
    check = px.guardrail_check(db, "CTRL", "TREAT", 100, 1500, 1000)
    assert check["passes"] is True and check["worst_discount_bps"] == 500
    assert check["margin_breaches"] == []
    _card(db, "CHEAP", 110)
    check = px.guardrail_check(db, "CTRL", "CHEAP", 100, 1500, 10000)
    assert check["passes"] is False
    assert check["margin_breaches"][0]["margin_bps"] == 909
    _card(db, "DEEP", 170)
    check = px.guardrail_check(db, "CTRL", "DEEP", 100, 1500, 1000)
    assert check["worst_discount_bps"] == 1500 and check["discount_within_cap"] is False


def test_create_refuses_guardrail_failures(db: Database) -> None:
    _cards(db)
    _card(db, "CHEAP", 110)
    with pytest.raises(StateError, match="below the 1500 bps floor"):
        px.create_price_experiment(db, ACTOR, "PXB", "CTRL", "CHEAP", 100)
    with pytest.raises(ValidationError, match="must differ"):
        px.create_price_experiment(db, ACTOR, "PXC", "CTRL", "CTRL", 100)
    create_card(db, ACTOR, "DRAFT", "Draft")
    with pytest.raises(StateError, match="activate it first"):
        px.create_price_experiment(db, ACTOR, "PXD", "CTRL", "DRAFT", 100)


def test_price_experiment_builds_on_generic_registry(db: Database) -> None:
    _cards(db)
    test = px.create_price_experiment(db, ACTOR, "PX1", "CTRL", "TREAT", 100)
    assert test["experiment_code"] == "PX-PX1" and test["status"] == "draft"
    experiment = db.query_one("SELECT * FROM experiments WHERE code = 'PX-PX1'")
    assert experiment is not None and experiment["primary_metric"] == "margin_bps"
    assert experiment["metric_kind"] == "continuous"


def test_assign_and_observe_both_arms(db: Database) -> None:
    _cards(db)
    _experiment(db, min_observations_per_arm=2)
    arms = _arms(db, "PX1", _contracts(db))
    assert arms["control"] and arms["treatment"]
    again = px.assign_contract(db, ACTOR, "PX1", arms["control"][0])
    assert again["already_assigned"] is True and again["rate_card_code"] == "CTRL"
    observed = px.record_price_observation(
        db, ACTOR, "PX1", arms["treatment"][0], 20000, 10000, 100, observed_on="2027-03-01"
    )
    assert observed["variant"] == "treatment" and observed["margin_bps"] == 5000
    assert observed["breach"] is False and observed["revenue_per_piece_cents"] == 200.0
    with pytest.raises(StateError, match="not assigned"):
        make_contract(db, code="C-99")
        px.record_price_observation(db, ACTOR, "PX1", "C-99", 20000, 10000, 100)


def test_results_and_adopt_decision(db: Database) -> None:
    _cards(db)
    _experiment(db, min_observations_per_arm=3)
    arms = _arms(db, "PX1", _contracts(db, 16))
    assert len(arms["control"]) >= 3 and len(arms["treatment"]) >= 3
    for contract, cost in zip(arms["control"], (10400, 10000, 9600), strict=False):
        px.record_price_observation(db, ACTOR, "PX1", contract, 20000, cost, 100)
    for contract, cost in zip(arms["treatment"], (8400, 8000, 7600), strict=False):
        px.record_price_observation(db, ACTOR, "PX1", contract, 20000, cost, 100)
    results = pxr.price_experiment_results(db, "PX1")
    assert results["arms"]["control"]["margin_bps"] == 5000
    assert results["arms"]["treatment"]["margin_bps"] == 6000
    assert results["revenue_drop_bps"] == 0
    assert results["analysis"] is not None and results["analysis"]["difference"] == 1000.0
    assert results["verdict"] == "adopt_supported"
    decided = pxr.decide_price_experiment(db, ACTOR, "PX1", "adopt")
    assert decided["status"] == "decided" and decided["decision"] == "adopt"


def test_breach_auto_stops_and_blocks_adoption(db: Database) -> None:
    _cards(db)
    _experiment(db, min_observations_per_arm=1, max_guardrail_breaches=1)
    arms = _arms(db, "PX1", _contracts(db))
    contract = (arms["control"] + arms["treatment"])[0]
    observed = px.record_price_observation(db, ACTOR, "PX1", contract, 10000, 9000, 50)
    assert observed["margin_bps"] == 1000 and observed["breach"] is True
    assert observed["auto_stopped"] is True
    assert px.get_price_experiment(db, "PX1")["status"] == "stopped"
    assert pxr.price_experiment_results(db, "PX1")["verdict"] == "guardrail_stop"
    with pytest.raises(StateError, match="adoption refused"):
        pxr.decide_price_experiment(db, ACTOR, "PX1", "adopt")
    decided = pxr.decide_price_experiment(db, ACTOR, "PX1", "reject")
    assert decided["decision"] == "reject"


def test_insufficient_data_blocks_adoption(db: Database) -> None:
    _cards(db)
    _experiment(db, min_observations_per_arm=5)
    results = pxr.price_experiment_results(db, "PX1")
    assert results["verdict"] == "insufficient_data"
    assert results["enough_observations"] is False
    with pytest.raises(StateError, match="observations per arm"):
        pxr.decide_price_experiment(db, ACTOR, "PX1", "adopt")


def _variation(db: Database) -> None:
    make_customer(db)
    make_item(db)
    make_contract(db)  # C-1, par 100, catalogue rental 185
    var.create_variation(
        db,
        "sam",
        "V-1",
        "C-1",
        "More par, keener price",
        "2027-04-01",
        monthly_delta_cents=19000,
        one_off_cents=5000,
        new_minimum_charge_cents=60000,
    )
    var.add_variation_line(db, "sam", "V-1", "SHT-Q", 120, new_rental_cents=170)


def test_variation_preview_knock_on_exact(db: Database) -> None:
    _variation(db)
    preview = var.variation_preview(db, "V-1")
    assert preview["par_delta"] == 20
    assert preview["current_par_total"] == 100 and preview["new_par_total"] == 120
    # 120*170 - 100*185 = 20400 - 18500.
    assert preview["cycle_value_delta_cents"] == 1900
    assert preview["minimum_charge_delta_cents"] == 60000
    assert preview["first_year_delta_cents"] == 19000 * 12 + 5000
    line = preview["lines"][0]
    assert line["old_par_level"] == 100 and line["old_effective_cents"] == 185


def test_variation_approval_second_person_and_apply(db: Database) -> None:
    _variation(db)
    with pytest.raises(StateError, match="use apply_variation"):
        var.set_variation_status(db, "pat", "V-1", "applied")
    var.set_variation_status(db, "sam", "V-1", "pending")
    with pytest.raises(ConflictError, match="second person"):
        var.set_variation_status(db, "sam", "V-1", "approved")
    var.set_variation_status(db, "pat", "V-1", "approved")
    with pytest.raises(StateError, match="cannot apply on 2027-03-31"):
        apply_var.apply_variation(db, "pat", "V-1", as_of="2027-03-31")
    assert [row["code"] for row in apply_var.due_variations(db, as_of="2027-04-01")] == ["V-1"]
    applied = apply_var.apply_variation(db, "pat", "V-1", as_of="2027-04-01")
    assert applied["status"] == "applied" and applied["applied_on"] == "2027-04-01"
    lines = list_contract_lines(db, "C-1")
    assert lines[0]["par_level"] == 120 and lines[0]["rental_cents"] == 170
    assert get_contract(db, "C-1")["minimum_charge_cents"] == 60000
    with pytest.raises(StateError, match="only approved apply"):
        apply_var.apply_variation(db, "pat", "V-1", as_of="2027-04-02")
    history = apply_var.variation_history(db, "C-1")
    assert history["applied"] == 1 and history["applied_monthly_delta_cents"] == 19000


def test_variation_par_zero_removes_line(db: Database) -> None:
    make_customer(db)
    make_item(db)
    make_contract(db)
    var.create_variation(db, "sam", "V-1", "C-1", "Drop sheets", "2027-04-01", kind="par")
    var.add_variation_line(db, "sam", "V-1", "SHT-Q", 0)
    var.set_variation_status(db, "sam", "V-1", "pending")
    var.set_variation_status(db, "pat", "V-1", "approved")
    apply_var.apply_variation(db, "pat", "V-1", as_of="2027-04-01")
    assert list_contract_lines(db, "C-1") == []


def test_variation_refuses_no_change_and_empty_submit(db: Database) -> None:
    make_customer(db)
    make_item(db)
    make_contract(db)
    var.create_variation(db, "sam", "V-1", "C-1", "Nothing", "2027-04-01")
    with pytest.raises(StateError, match="changes nothing"):
        var.add_variation_line(db, "sam", "V-1", "SHT-Q", 100)
    with pytest.raises(StateError, match="changes nothing"):
        var.set_variation_status(db, "sam", "V-1", "pending")
    rejected_path = var.set_variation_status(db, "sam", "V-1", "cancelled")
    assert rejected_path["status"] == "cancelled"


def test_variation_term_change_applies(db: Database) -> None:
    make_customer(db)
    make_item(db)
    make_contract(db)
    var.create_variation(
        db, "sam", "V-9", "C-1", "Extend term", "2027-04-01", kind="term", new_ends_on="2029-12-31"
    )
    var.set_variation_status(db, "sam", "V-9", "pending")
    var.set_variation_status(db, "pat", "V-9", "approved")
    apply_var.apply_variation(db, "pat", "V-9", as_of="2027-04-01")
    assert get_contract(db, "C-1")["ends_on"] == "2029-12-31"


def test_price_experiment_stop_and_list(db: Database) -> None:
    _cards(db)
    _experiment(db)
    stopped = px.set_price_experiment_status(db, ACTOR, "PX1", "stopped")
    assert stopped["status"] == "stopped" and stopped["ended_at"]
    assert [r["code"] for r in px.list_price_experiments(db, status="stopped")] == ["PX1"]
    with pytest.raises(StateError, match="cannot move from stopped to running"):
        px.set_price_experiment_status(db, ACTOR, "PX1", "running")


def test_variation_summary_and_observation_listing(db: Database) -> None:
    _variation(db)
    summary = apply_var.variation_summary(db)
    assert summary["open_monthly_delta_cents"] == 19000
    assert summary["applied_monthly_delta_cents"] == 0
    _card(db, "CTRL", 200)
    _card(db, "TREAT", 190)
    _experiment(db, code="PX9")
    arms = _arms(db, "PX9", ["C-1"])
    contract = (arms["control"] + arms["treatment"])[0]
    px.record_price_observation(
        db, ACTOR, "PX9", contract, 20000, 10000, 100, observed_on="2027-03-01"
    )
    observations = pxr.list_price_observations(db, "PX9")
    assert len(observations) == 1 and observations[0]["margin_bps"] == 5000
    assert pxr.list_price_observations(db, "PX9", variant="control") == (
        observations if observations[0]["variant"] == "control" else []
    )
