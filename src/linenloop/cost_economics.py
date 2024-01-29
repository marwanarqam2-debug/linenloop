"""Exact home-laundry versus rental arithmetic.

All computation is exact rational arithmetic (``Fraction``); cents
are rounded half-up once, when a total is presented. Components are
reported as exact fraction strings beside their rounded cents so a
reader can verify that the parts sum to the whole before rounding.

Definitions, per wearer per week unless stated otherwise:

* home wash cost per set-wash = water + energy + detergent +
  machine + labour (minutes x hourly rate / 60) + garment
  amortisation (purchase price / life in washes);
* home = sets x washes-per-week x per-wash cost + admin;
* rental = sets x rental-per-set-week + delivery / wearers +
  expected loss (sets x replacement x loss-bps / 10000 / 52).
"""

from __future__ import annotations

from fractions import Fraction
from math import ceil

from linenloop import workwear_common as w
from linenloop.cost_models import get_model, model_params, validate_params
from linenloop.db import Database, Row

# Sensitivity may vary any stated input; these are the fields whose
# variation is meaningful in basis points (counts included: a 10%
# larger workforce is a legitimate question).
SENSITIVITY_FIELDS = (
    "wearers",
    "sets_per_wearer",
    "washes_per_week_milli",
    "garment_purchase_cents",
    "garment_life_washes",
    "home_water_cents",
    "home_energy_cents",
    "home_detergent_cents",
    "home_machine_cents",
    "home_labour_minutes",
    "home_labour_rate_cents",
    "home_admin_cents_per_week",
    "rental_cents_per_set_week",
    "delivery_cents_per_week",
    "replacement_cents",
    "loss_bps_per_year",
)


def _frac(params: dict[str, Fraction], field: str) -> Fraction:
    return params[field]


def _core(raw: dict[str, int] | dict[str, Fraction]) -> dict[str, Fraction]:
    """Exact intermediate values; presentation rounds, this never does."""
    params = {field: Fraction(value) for field, value in raw.items()}
    wearers = _frac(params, "wearers")
    sets = _frac(params, "sets_per_wearer")
    washes = _frac(params, "washes_per_week_milli") / 1000
    labour = _frac(params, "home_labour_minutes") * _frac(params, "home_labour_rate_cents") / 60
    garment = _frac(params, "garment_purchase_cents") / _frac(params, "garment_life_washes")
    per_wash = (
        _frac(params, "home_water_cents")
        + _frac(params, "home_energy_cents")
        + _frac(params, "home_detergent_cents")
        + _frac(params, "home_machine_cents")
        + labour
        + garment
    )
    home_washing = sets * washes * per_wash
    home_admin = _frac(params, "home_admin_cents_per_week")
    home_week = home_washing + home_admin
    rental_sets = sets * _frac(params, "rental_cents_per_set_week")
    delivery_share = _frac(params, "delivery_cents_per_week") / wearers
    expected_loss = (
        sets * _frac(params, "replacement_cents") * _frac(params, "loss_bps_per_year") / 10000 / 52
    )
    rental_week = rental_sets + delivery_share + expected_loss
    horizon = _frac(params, "horizon_weeks")
    home_total = home_week * wearers * horizon
    rental_total = rental_week * wearers * horizon
    return {
        "per_wash": per_wash,
        "labour": labour,
        "garment": garment,
        "home_washing": home_washing,
        "home_admin": home_admin,
        "home_week": home_week,
        "rental_sets": rental_sets,
        "delivery_share": delivery_share,
        "expected_loss": expected_loss,
        "rental_week": rental_week,
        "home_total": home_total,
        "rental_total": rental_total,
    }


def evaluate_params(raw: dict[str, int] | dict[str, Fraction]) -> Row:
    """Evaluate one parameter set exactly; the round's core arithmetic."""
    core = _core(raw)
    per_wash = core["per_wash"]
    labour = core["labour"]
    garment = core["garment"]
    home_week = core["home_week"]
    rental_week = core["rental_week"]
    home_total = core["home_total"]
    rental_total = core["rental_total"]
    home_washing = core["home_washing"]
    home_admin = core["home_admin"]
    rental_sets = core["rental_sets"]
    delivery_share = core["delivery_share"]
    expected_loss = core["expected_loss"]
    difference = rental_total - home_total  # positive: home is cheaper
    if difference > 0:
        winner = "home"
    elif difference < 0:
        winner = "rental"
    else:
        winner = "equal"
    return {
        "per_wash_cents": w.round_half_up(per_wash),
        "per_wash_exact": w.fraction_text(per_wash),
        "labour_per_wash_exact": w.fraction_text(labour),
        "garment_per_wash_exact": w.fraction_text(garment),
        "home_per_wearer_week_cents": w.round_half_up(home_week),
        "home_per_wearer_week_exact": w.fraction_text(home_week),
        "rental_per_wearer_week_cents": w.round_half_up(rental_week),
        "rental_per_wearer_week_exact": w.fraction_text(rental_week),
        "home_total_cents": w.round_half_up(home_total),
        "home_total_exact": w.fraction_text(home_total),
        "rental_total_cents": w.round_half_up(rental_total),
        "rental_total_exact": w.fraction_text(rental_total),
        "difference_cents": w.round_half_up(difference),
        "saving_cents": w.round_half_up(abs(difference)),
        "winner": winner,
        "components": {
            "home_washing_exact": w.fraction_text(home_washing),
            "home_admin_exact": w.fraction_text(home_admin),
            "rental_sets_exact": w.fraction_text(rental_sets),
            "delivery_share_exact": w.fraction_text(delivery_share),
            "expected_loss_exact": w.fraction_text(expected_loss),
        },
    }


def evaluate_model(db: Database, code: str) -> Row:
    model = get_model(db, code)
    result = evaluate_params(model_params(model))
    result["model_code"] = code
    result["wearers"] = int(model["wearers"])
    result["horizon_weeks"] = int(model["horizon_weeks"])
    return result


def break_even_washes(raw: dict[str, int]) -> Row:
    """Washes per set per week at which home and rental cost the same.

    Home rises with washes; rental (as modelled) does not. The
    answer is the exact crossover plus the first whole milli-wash
    at which home stops being cheaper -- or a stated always/never
    when the lines do not cross in the feasible range.
    """
    params = validate_params(dict(raw), complete=True)
    core = _core(params)
    per_wash = core["per_wash"]
    sets = Fraction(params["sets_per_wearer"])
    admin = Fraction(params["home_admin_cents_per_week"])
    rental_week = core["rental_week"]
    slope = sets * per_wash
    if slope == 0:
        home_week = admin
        outcome = (
            "home_always"
            if home_week < rental_week
            else "rental_always"
            if home_week > rental_week
            else "equal_always"
        )
        return {"outcome": outcome, "crossover_milli_washes": None, "crossover_exact": None}
    crossover = (rental_week - admin) / slope  # washes per set per week
    if crossover <= 0:
        return {
            "outcome": "rental_always",
            "crossover_milli_washes": None,
            "crossover_exact": w.fraction_text(crossover),
        }
    milli = ceil(crossover * 1000)
    return {
        "outcome": "crossover",
        "crossover_exact": w.fraction_text(crossover),
        "crossover_milli_washes": milli,
        "home_cheaper_below_milli": milli,
    }


def break_even_wearers(raw: dict[str, int]) -> Row:
    """Workforce size at which rental's fixed delivery cost pays off.

    Rental total = wearers x (rental excluding delivery) + delivery.
    Home total = wearers x home-per-wearer. Rental wins from the
    first whole wearer count where its total is no greater, if the
    per-wearer rental cost is below home at all.
    """
    params = validate_params(dict(raw), complete=True)
    core = _core(params)
    home_week = core["home_week"]
    rental_excl = core["rental_sets"] + core["expected_loss"]
    delivery = Fraction(params["delivery_cents_per_week"])
    if home_week <= rental_excl:
        outcome = "home_always" if home_week < rental_excl or delivery > 0 else "equal_always"
        return {"outcome": outcome, "crossover_wearers": None, "crossover_exact": None}
    crossover = delivery / (home_week - rental_excl)
    return {
        "outcome": "crossover",
        "crossover_exact": w.fraction_text(crossover),
        "crossover_wearers": max(1, ceil(crossover)),
    }


def break_even(db: Database, code: str) -> Row:
    model = get_model(db, code)
    params = model_params(model)
    return {
        "model_code": code,
        "washes": break_even_washes(params),
        "wearers": break_even_wearers(params),
        "at_model_inputs": evaluate_params(params)["winner"],
    }
