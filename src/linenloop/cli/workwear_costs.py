"""Workwear leaves: laundry-at-home versus rental cost models.

Model inputs arrive as one JSON object of integer parameters
(cents, counts, milli-washes, basis points). Floats in that object
are refused by the domain validator: a fractional cent input is a
mistake to surface, not a number to round.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import cost_economics, cost_models, cost_sensitivity
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req = c.required


def _model_create(db: Database, a: Args) -> Result:
    return cost_models.create_model(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        c.json_object(a.params, "params"),
        customer_code=a.customer,
        contract_code=a.contract,
    ), 0


def _sensitivity(db: Database, a: Args) -> Result:
    deltas: list[int] = []
    for part in a.deltas.split(","):
        token = part.strip()
        try:
            deltas.append(int(token))
        except ValueError:
            raise ValidationError(
                f"deltas must be comma-separated basis points: {a.deltas!r}"
            ) from None
    return cost_sensitivity.sensitivity(db, a.code, a.field, deltas), 0


def _scenario_create(db: Database, a: Args) -> Result:
    return cost_sensitivity.create_scenario(
        db,
        c.actor_from(a),
        a.code,
        a.model,
        a.label,
        c.json_object(a.overrides, "overrides"),
    ), 0


def register(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "model-create": (
                "create a draft cost model from JSON parameters",
                _model_create,
                (
                    req("--code"),
                    req("--name"),
                    req("--params"),
                    "--customer",
                    "--contract",
                ),
            ),
            "model-activate": (
                "activate a draft cost model",
                c.status_handler(cost_models.set_model_status, "active"),
                ("code",),
            ),
            "evaluate": (
                "evaluate home laundry versus rental for a model",
                lambda db, a: (cost_economics.evaluate_model(db, a.code), 0),
                ("code",),
            ),
            "break-even": (
                "break-even washes and wearers for a model",
                lambda db, a: (cost_economics.break_even(db, a.code), 0),
                ("code",),
            ),
            "sensitivity": (
                "vary one model input by basis-point deltas",
                _sensitivity,
                ("code", req("--field"), req("--deltas")),
            ),
            "scenario-create": (
                "persist a named what-if against an active model",
                _scenario_create,
                (
                    req("--code"),
                    req("--model"),
                    req("--label"),
                    req("--overrides"),
                ),
            ),
        },
    )
