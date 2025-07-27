"""Dynamic pricing: rules, guardrails, demand signals, simulations."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import market_pricing, market_rules
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from market_seed import market_world, peak_rule


def test_quote_applies_peak_multiplier_to_catalogue_base(db: Database) -> None:
    market_world(db)
    peak_rule(db)
    market_rules.record_demand(db, ACTOR, "DEM-1", "NORTH", "2027-06-01", 10000, 9200)
    quote = market_pricing.quote_price(db, "C-1", "SHT-Q", "2027-06-01", 100)
    # 185c base at 1.25x is 231.25c, rounded once to 231c.
    assert quote["base_cents"] == 185
    assert quote["base_source"] == "catalogue"
    assert quote["utilisation_bps"] == 9200
    assert quote["rule_code"] == "PEAK-1"
    assert quote["raw_cents"] == quote["final_cents"] == 231
    assert quote["clamp_kind"] == "none"
    assert quote["total_cents"] == 23100


def test_quote_without_rule_stands_at_base(db: Database) -> None:
    market_world(db)
    quote = market_pricing.quote_price(db, "C-1", "SHT-Q", "2027-06-01", 10, 5000)
    assert quote["rule_code"] == ""
    assert quote["multiplier_bps"] == 10000
    assert quote["final_cents"] == 185
    assert quote["total_cents"] == 1850


def test_quote_below_band_does_not_trigger(db: Database) -> None:
    market_world(db)
    peak_rule(db)
    quote = market_pricing.quote_price(db, "C-1", "SHT-Q", "2027-06-01", 10, 8000)
    assert quote["rule_code"] == ""
    assert quote["final_cents"] == 185


def test_most_specific_scope_wins(db: Database) -> None:
    market_world(db)
    market_rules.add_rule(
        db,
        ACTOR,
        "HOUSE-1",
        "House",
        "peak",
        0,
        30000,
        11000,
        10000,
        14000,
        "2027-06-01",
    )
    market_rules.set_rule_status(db, ACTOR, "HOUSE-1", "active")
    peak_rule(db)
    quote = market_pricing.quote_price(db, "C-1", "SHT-Q", "2027-06-01", 1, 9000)
    assert quote["rule_code"] == "PEAK-1"
    assert quote["final_cents"] == 231


def test_cap_guardrail_clamps_and_strict_refuses(db: Database) -> None:
    market_world(db)
    market_rules.add_rule(
        db,
        ACTOR,
        "CAP-1",
        "Capped",
        "peak",
        0,
        30000,
        14000,
        10000,
        14000,
        "2027-06-01",
        max_cents=240,
    )
    market_rules.set_rule_status(db, ACTOR, "CAP-1", "active")
    quote = market_pricing.quote_price(db, "C-1", "SHT-Q", "2027-06-01", 10, 9000)
    # Raw 185c at 1.40x is 259c; the absolute cap holds it to 240c.
    assert quote["raw_cents"] == 259
    assert quote["final_cents"] == 240
    assert quote["clamp_kind"] == "cap"
    assert quote["total_cents"] == 2400
    with pytest.raises(ConflictError, match="guardrail breach"):
        market_pricing.quote_price(db, "C-1", "SHT-Q", "2027-06-01", 10, 9000, strict=True)


def test_floor_guardrail_clamps_discount(db: Database) -> None:
    market_world(db)
    market_rules.add_rule(
        db,
        ACTOR,
        "OFF-1",
        "Offpeak",
        "offpeak",
        0,
        5000,
        9000,
        8000,
        10000,
        "2027-06-01",
        min_cents=180,
    )
    market_rules.set_rule_status(db, ACTOR, "OFF-1", "active")
    quote = market_pricing.quote_price(db, "C-1", "SHT-Q", "2027-06-01", 10, 4000)
    # Raw 185c at 0.90x is 166.5c, half away from zero to 167c;
    # the absolute floor lifts it to 180c.
    assert quote["raw_cents"] == 167
    assert quote["final_cents"] == 180
    assert quote["clamp_kind"] == "floor"


def test_multiplier_outside_guardrails_refused(db: Database) -> None:
    market_world(db)
    with pytest.raises(ValidationError, match="guardrail breach"):
        market_rules.add_rule(
            db,
            ACTOR,
            "BAD-1",
            "Bad",
            "peak",
            0,
            30000,
            15000,
            10000,
            14000,
            "2027-06-01",
        )
    with pytest.raises(ValidationError, match="guardrail breach"):
        market_rules.add_rule(
            db,
            ACTOR,
            "BAD-2",
            "Bad",
            "peak",
            0,
            30000,
            12000,
            13000,
            11000,
            "2027-06-01",
        )


def test_overlapping_live_rules_refused(db: Database) -> None:
    market_world(db)
    peak_rule(db)
    with pytest.raises(ConflictError, match="may not overlap"):
        market_rules.add_rule(
            db,
            ACTOR,
            "PEAK-2",
            "Again",
            "peak",
            9000,
            30000,
            13000,
            10000,
            14000,
            "2027-07-01",
            plant_code="NORTH",
        )
    # A successor after the first retires is fine.
    market_rules.set_rule_status(db, ACTOR, "PEAK-1", "retired")
    rule = market_rules.add_rule(
        db,
        ACTOR,
        "PEAK-2",
        "Again",
        "peak",
        9000,
        30000,
        13000,
        10000,
        14000,
        "2027-07-01",
        plant_code="NORTH",
    )
    assert rule["status"] == "draft"


def test_rule_scope_must_agree_with_contract(db: Database) -> None:
    market_world(db)
    with pytest.raises(ConflictError, match="belongs to"):
        market_rules.add_rule(
            db,
            ACTOR,
            "X-1",
            "X",
            "peak",
            0,
            30000,
            12000,
            10000,
            14000,
            "2027-06-01",
            customer_code="HTL-02",
            contract_code="C-1",
        )


def test_demand_signal_derives_utilisation_and_refuses_duplicate(db: Database) -> None:
    market_world(db)
    signal = market_rules.record_demand(db, ACTOR, "DEM-1", "NORTH", "2027-06-01", 300, 100)
    # 100/300 in bps is 3333.33, rounded once to 3333.
    assert signal["utilisation_bps"] == 3333
    with pytest.raises(ConflictError, match="already records"):
        market_rules.record_demand(db, ACTOR, "DEM-2", "NORTH", "2027-06-01", 300, 90)
    with pytest.raises(ValidationError):
        market_rules.record_demand(db, ACTOR, "DEM-3", "NORTH", "2027-06-02", 0, 0)


def test_quote_without_utilisation_or_signal_refuses(db: Database) -> None:
    market_world(db)
    with pytest.raises(ValidationError, match="utilisation is unknown"):
        market_pricing.quote_price(db, "C-1", "SHT-Q", "2027-06-01", 10)


def test_simulation_snapshots_the_quote(db: Database) -> None:
    market_world(db)
    peak_rule(db)
    sim = market_pricing.simulate_price(db, ACTOR, "SIM-1", "C-1", "SHT-Q", "2027-06-01", 40, 9200)
    assert sim["final_cents"] == 231
    assert sim["total_cents"] == 9240
    assert sim["rule_code"] == "PEAK-1"
    market_rules.set_rule_status(db, ACTOR, "PEAK-1", "retired")
    stored = market_pricing.get_simulation(db, "SIM-1")
    assert stored["final_cents"] == 231  # retirement does not reprice history
    assert [row["code"] for row in market_pricing.list_simulations(db, "C-1")] == ["SIM-1"]


def test_strict_simulation_refuses_clamp_without_recording(db: Database) -> None:
    market_world(db)
    market_rules.add_rule(
        db,
        ACTOR,
        "CAP-1",
        "Capped",
        "peak",
        0,
        30000,
        14000,
        10000,
        14000,
        "2027-06-01",
        max_cents=240,
    )
    market_rules.set_rule_status(db, ACTOR, "CAP-1", "active")
    with pytest.raises(ConflictError, match="guardrail breach"):
        market_pricing.simulate_price(
            db, ACTOR, "SIM-1", "C-1", "SHT-Q", "2027-06-01", 10, 9000, strict=True
        )
    assert market_pricing.list_simulations(db) == []


def test_float_and_bool_quantities_refused(db: Database) -> None:
    market_world(db)
    with pytest.raises(ValidationError):
        market_pricing.quote_price(db, "C-1", "SHT-Q", "2027-06-01", True, 9000)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        market_rules.record_demand(db, ACTOR, "DEM-1", "NORTH", "2027-06-01", 100, 1.5)  # type: ignore[arg-type]


def test_rule_status_transitions(db: Database) -> None:
    market_world(db)
    market_rules.add_rule(
        db, ACTOR, "R-1", "R", "demand", 0, 30000, 11000, 10000, 14000, "2027-06-01"
    )
    with pytest.raises(StateError, match="already draft"):
        market_rules.set_rule_status(db, ACTOR, "R-1", "draft")
    market_rules.set_rule_status(db, ACTOR, "R-1", "active")
    market_rules.set_rule_status(db, ACTOR, "R-1", "retired")
    with pytest.raises(StateError, match="cannot move"):
        market_rules.set_rule_status(db, ACTOR, "R-1", "active")
