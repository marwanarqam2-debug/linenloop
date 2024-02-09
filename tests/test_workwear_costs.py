"""Cost models, exact economics, break-even, sensitivity, scenarios.

Expected values are hand-computed from the seed model: per-wash
home cost 10+20+5+15 water/energy/detergent/machine + 12min at
1200c/h labour (240) + 6000/100 garment (60) = 350c. Home per
wearer-week 5 sets x 2 washes x 350 + 100 admin = 3600c. Rental
5x300 + 20000/50 delivery + 5x6000x500/10000/52 loss = 25075/13.
Over 50 wearers x 52 weeks: home 9,360,000c, rental 5,015,000c.
"""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import cost_economics, cost_models, cost_sensitivity
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from workwear_seed import CUSTOMER, MODEL_PARAMS, seed_workwear


def _model(db: Database, code: str = "MODEL-1", **overrides: object) -> None:
    params = dict(MODEL_PARAMS)
    params.update(overrides)
    cost_models.create_model(db, ACTOR, code, "Forge comparison", params, customer_code=CUSTOMER)


def test_model_creation_validation(db: Database) -> None:
    seed_workwear(db)
    _model(db)
    model = cost_models.get_model(db, "MODEL-1")
    assert model["status"] == "draft"
    assert model["wearers"] == 50
    with pytest.raises(ValidationError):  # missing parameter named
        cost_models.create_model(db, ACTOR, "M-2", "X", {"wearers": 10})
    bad = dict(MODEL_PARAMS, surprise=1)
    with pytest.raises(ValidationError):
        cost_models.create_model(db, ACTOR, "M-3", "X", bad)
    bad = dict(MODEL_PARAMS, wearers=50.0)
    with pytest.raises(ValidationError):  # float refused, not rounded
        cost_models.create_model(db, ACTOR, "M-4", "X", bad)
    bad = dict(MODEL_PARAMS, loss_bps_per_year=10001)
    with pytest.raises(ValidationError):
        cost_models.create_model(db, ACTOR, "M-5", "X", bad)
    bad = dict(MODEL_PARAMS, garment_life_washes=0)
    with pytest.raises(ValidationError):
        cost_models.create_model(db, ACTOR, "M-6", "X", bad)


def test_model_update_clone_activate(db: Database) -> None:
    seed_workwear(db)
    _model(db)
    updated = cost_models.update_model_params(db, ACTOR, "MODEL-1", {"wearers": 60})
    assert updated["wearers"] == 60
    clone = cost_models.clone_model(db, ACTOR, "MODEL-1", "MODEL-2", "Copy")
    assert clone["status"] == "draft"
    assert clone["wearers"] == 60
    cost_models.set_model_status(db, ACTOR, "MODEL-1", "active")
    with pytest.raises(StateError):  # active model frozen
        cost_models.update_model_params(db, ACTOR, "MODEL-1", {"wearers": 70})
    with pytest.raises(StateError):
        cost_models.set_model_status(db, ACTOR, "MODEL-1", "draft")
    cost_models.set_model_status(db, ACTOR, "MODEL-1", "archived")
    assert [row["code"] for row in cost_models.list_models(db, status="draft")] == ["MODEL-2"]


def test_evaluate_exact(db: Database) -> None:
    seed_workwear(db)
    _model(db)
    result = cost_economics.evaluate_model(db, "MODEL-1")
    assert result["per_wash_cents"] == 350
    assert result["per_wash_exact"] == "350"
    assert result["labour_per_wash_exact"] == "240"
    assert result["garment_per_wash_exact"] == "60"
    assert result["home_per_wearer_week_cents"] == 3600
    assert result["rental_per_wearer_week_exact"] == "25075/13"
    assert result["rental_per_wearer_week_cents"] == 1929
    assert result["home_total_cents"] == 9360000
    assert result["rental_total_cents"] == 5015000
    assert result["difference_cents"] == -4345000
    assert result["saving_cents"] == 4345000
    assert result["winner"] == "rental"
    assert result["components"]["expected_loss_exact"] == "375/13"
    assert result["components"]["delivery_share_exact"] == "400"


def test_evaluate_home_wins_and_equal(db: Database) -> None:
    seed_workwear(db)
    _model(db, "MODEL-H", rental_cents_per_set_week=900)
    result = cost_economics.evaluate_model(db, "MODEL-H")
    assert result["winner"] == "home"
    assert result["difference_cents"] == 3455000
    equal_params = dict(
        MODEL_PARAMS,
        sets_per_wearer=1,
        washes_per_week_milli=0,
        home_admin_cents_per_week=100,
        rental_cents_per_set_week=100,
        delivery_cents_per_week=0,
        loss_bps_per_year=0,
    )
    cost_models.create_model(db, ACTOR, "MODEL-E", "Equal", equal_params)
    result = cost_economics.evaluate_model(db, "MODEL-E")
    assert result["winner"] == "equal"
    assert result["difference_cents"] == 0
    assert result["home_total_cents"] == result["rental_total_cents"] == 260000


def test_break_even_washes(db: Database) -> None:
    seed_workwear(db)
    _model(db)
    result = cost_economics.break_even(db, "MODEL-1")
    washes = result["washes"]
    assert washes["outcome"] == "crossover"
    assert washes["crossover_exact"] == "951/910"
    assert washes["crossover_milli_washes"] == 1046
    # At 1.046 washes home >= rental; at 1.045 home < rental.
    params = dict(MODEL_PARAMS, washes_per_week_milli=1046)
    assert cost_economics.evaluate_params(params)["winner"] in ("rental", "equal")
    params = dict(MODEL_PARAMS, washes_per_week_milli=1045)
    assert cost_economics.evaluate_params(params)["winner"] == "home"


def test_break_even_wearers(db: Database) -> None:
    seed_workwear(db)
    _model(db)
    result = cost_economics.break_even(db, "MODEL-1")
    wearers = result["wearers"]
    assert wearers["outcome"] == "crossover"
    assert wearers["crossover_exact"] == "10400/1077"
    assert wearers["crossover_wearers"] == 10
    params = dict(MODEL_PARAMS, wearers=10)
    assert cost_economics.evaluate_params(params)["winner"] == "rental"
    params = dict(MODEL_PARAMS, wearers=9)
    assert cost_economics.evaluate_params(params)["winner"] == "home"


def test_break_even_always_outcomes(db: Database) -> None:
    seed_workwear(db)
    # Admin alone exceeds rental: rental always wins on washes.
    _model(db, "MODEL-A", home_admin_cents_per_week=5000)
    result = cost_economics.break_even(db, "MODEL-A")
    assert result["washes"]["outcome"] == "rental_always"
    # Rental per wearer above home even before delivery: home always.
    _model(db, "MODEL-B", rental_cents_per_set_week=900)
    result = cost_economics.break_even(db, "MODEL-B")
    assert result["wearers"]["outcome"] == "home_always"
    # Zero per-wash cost: home is flat.
    zero = dict(
        MODEL_PARAMS,
        home_water_cents=0,
        home_energy_cents=0,
        home_detergent_cents=0,
        home_machine_cents=0,
        home_labour_minutes=0,
        garment_purchase_cents=0,
    )
    result = cost_economics.break_even_washes(zero)
    assert result["outcome"] == "home_always"  # admin 100 < rental


def test_sensitivity_exact(db: Database) -> None:
    seed_workwear(db)
    _model(db)
    result = cost_sensitivity.sensitivity(
        db, "MODEL-1", "rental_cents_per_set_week", [-1000, 0, 1000]
    )
    assert result["base_difference_cents"] == -4345000
    rows = {row["delta_bps"]: row for row in result["rows"]}
    assert rows[0]["difference_cents"] == -4345000
    assert rows[0]["difference_change_cents"] == 0
    # +10% rental: 330/set/week, rental total 5,405,000.
    assert rows[1000]["field_value_exact"] == "330"
    assert rows[1000]["rental_total_cents"] == 5405000
    assert rows[1000]["difference_cents"] == -3955000
    assert rows[1000]["difference_change_cents"] == 390000
    assert rows[-1000]["rental_total_cents"] == 4625000
    assert all(row["winner"] == "rental" for row in rows.values())


def test_sensitivity_validation(db: Database) -> None:
    seed_workwear(db)
    _model(db)
    with pytest.raises(ValidationError):
        cost_sensitivity.sensitivity(db, "MODEL-1", "horizon_weeks", [1000])
    with pytest.raises(ValidationError):
        cost_sensitivity.sensitivity(db, "MODEL-1", "wearers", [])
    with pytest.raises(ValidationError):
        cost_sensitivity.sensitivity(db, "MODEL-1", "wearers", [1000, 1000])
    with pytest.raises(ValidationError):
        cost_sensitivity.sensitivity(db, "MODEL-1", "wearers", [-10000])


def test_scenario_persisted(db: Database) -> None:
    seed_workwear(db)
    _model(db)
    with pytest.raises(StateError):  # draft model takes no scenarios
        cost_sensitivity.create_scenario(
            db, ACTOR, "SCN-1", "MODEL-1", "Double workforce", {"wearers": 100}
        )
    cost_models.set_model_status(db, ACTOR, "MODEL-1", "active")
    scenario = cost_sensitivity.create_scenario(
        db, ACTOR, "SCN-1", "MODEL-1", "Double workforce", {"wearers": 100}
    )
    assert scenario["overrides"] == {"wearers": 100}
    assert scenario["home_total_cents"] == 18720000
    assert scenario["rental_total_cents"] == 8990000
    assert scenario["winner"] == "rental"
    assert scenario["saving_cents"] == 9730000
    with pytest.raises(ValidationError):
        cost_sensitivity.create_scenario(db, ACTOR, "SCN-2", "MODEL-1", "X", {})
    with pytest.raises(ValidationError):
        cost_sensitivity.create_scenario(db, ACTOR, "SCN-3", "MODEL-1", "X", {"wearers": 1.5})
    rows = cost_sensitivity.list_scenarios(db, model_code="MODEL-1")
    assert [row["code"] for row in rows] == ["SCN-1"]
