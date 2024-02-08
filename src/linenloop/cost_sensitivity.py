"""Sensitivity analysis and persisted cost scenarios.

Sensitivity varies one stated input by stated basis-point deltas
and re-evaluates exactly: the varied value may be fractional
internally (a 7% rise on 333 cents is not a whole cent), and that
fraction is carried through the arithmetic rather than rounded at
the input. A scenario is the persisted counterpart -- named integer
overrides against an active model, with the resulting totals and
winner stored so the comparison that was shown to a customer can
be reproduced.
"""

from __future__ import annotations

import json
from fractions import Fraction

from linenloop import validation as v
from linenloop import workwear_common as w
from linenloop.cost_economics import SENSITIVITY_FIELDS, evaluate_params
from linenloop.cost_models import get_model, model_params, validate_params
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, list_select

_SELECT = (
    "SELECT s.*, m.code AS model_code FROM cost_scenarios s JOIN cost_models m ON m.id = s.model_id"
)


def sensitivity(db: Database, code: str, field: str, deltas_bps: list[int]) -> Row:
    """Re-evaluate a model with one input moved by each delta.

    Deltas are explicit and must include no duplicates; a delta of
    -10000 bps or below would zero or negate the input and is
    refused. The base row (delta 0) is always computed from the
    stored inputs, whether or not 0 was requested, so movement is
    measured against the model as stated.
    """
    field = v.require_choice(field, SENSITIVITY_FIELDS, "sensitivity field")
    if not deltas_bps:
        raise ValidationError("sensitivity needs at least one delta")
    if len(deltas_bps) > 21:
        raise ValidationError("sensitivity takes at most 21 deltas")
    checked: list[int] = []
    for delta in deltas_bps:
        checked.append(w.require_count(delta, "delta bps", -9999, 100000))
    if len(set(checked)) != len(checked):
        raise ValidationError("sensitivity deltas must not repeat")
    model = get_model(db, code)
    params = model_params(model)
    base = evaluate_params(params)
    rows: list[Row] = []
    for delta in sorted(checked):
        varied: dict[str, Fraction] = {name: Fraction(value) for name, value in params.items()}
        varied[field] = Fraction(params[field]) * Fraction(10000 + delta, 10000)
        result = evaluate_params(varied)
        rows.append(
            {
                "delta_bps": delta,
                "field_value_exact": w.fraction_text(varied[field]),
                "home_total_cents": result["home_total_cents"],
                "rental_total_cents": result["rental_total_cents"],
                "difference_cents": result["difference_cents"],
                "winner": result["winner"],
                "difference_change_cents": int(result["difference_cents"])
                - int(base["difference_cents"]),
            }
        )
    return {
        "model_code": code,
        "field": field,
        "base_difference_cents": base["difference_cents"],
        "base_winner": base["winner"],
        "rows": rows,
    }


@mutation
def create_scenario(
    db: Database,
    actor: str,
    code: str,
    model_code: str,
    label: str,
    overrides: dict[str, object],
) -> Row:
    """Persist a named what-if against an active model.

    Overrides are integer inputs validated exactly like model
    inputs; the stored totals are the exact evaluation rounded
    once, with the winner and saving beside them.
    """
    code = v.require_code(code)
    ensure_new_code(db, "cost_scenarios", code, "cost scenario")
    model = get_model(db, model_code)
    if model["status"] != "active":
        raise StateError(f"model {model_code} is {model['status']}; scenarios need an active model")
    if not overrides:
        raise ValidationError("a scenario must override at least one parameter")
    cleaned = validate_params(overrides, complete=False)
    params = model_params(model)
    params.update(cleaned)
    result = evaluate_params(params)
    cursor = db.execute(
        "INSERT INTO cost_scenarios (code, model_id, label, overrides,"
        " home_total_cents, rental_total_cents, winner, saving_cents,"
        " actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            model["id"],
            v.require_text(label, "label"),
            json.dumps(cleaned, sort_keys=True),
            result["home_total_cents"],
            result["rental_total_cents"],
            result["winner"],
            result["saving_cents"],
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "cost_scenario.create",
        "cost_scenario",
        int(cursor.lastrowid or 0),
        {"code": code, "model": model_code, "winner": result["winner"]},
    )
    return get_scenario(db, code)


def get_scenario(db: Database, code: str) -> Row:
    scenario = fetch_by_code(
        db, _SELECT + " WHERE s.code = ?", code, "cost scenario", "scenario code"
    )
    scenario["overrides"] = json.loads(str(scenario["overrides"]))
    return scenario


def list_scenarios(db: Database, model_code: str | None = None, limit: int = 500) -> list[Row]:
    v.check_listing(limit)
    if model_code is not None:
        get_model(db, model_code)
    rows = list_select(db, _SELECT, "s.code", limit, ("m.code", model_code))
    for row in rows:
        row["overrides"] = json.loads(str(row["overrides"]))
    return rows
