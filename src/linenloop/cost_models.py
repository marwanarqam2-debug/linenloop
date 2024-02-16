"""Laundry-at-home versus rental cost models: the stated inputs.

A model is every number the comparison needs, stated by the
operator -- wearers, sets, washes, garment price and life, the
home-wash cost split (water, energy, detergent, machine, labour),
admin, rental and delivery prices, replacement cost and loss rate.
Nothing is defaulted: a comparison built on invented inputs is a
sales leaflet, not arithmetic. Models are draft until activated;
only active models take persisted scenarios, and an archived model
is read-only history.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop import workwear_common as w
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
)

MODEL_STATUSES = ("draft", "active", "archived")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "archived"),
    "active": ("archived",),
    "archived": (),
}

# Every numeric input, with its bounds: (minimum, maximum). Cents
# fields are integer USD cents; washes are milli-washes per set per
# week; the loss rate is basis points of replacement value per year.
PARAM_BOUNDS: dict[str, tuple[int, int]] = {
    "wearers": (1, 1000000),
    "sets_per_wearer": (1, 100),
    "washes_per_week_milli": (0, 100000),
    "horizon_weeks": (1, 520),
    "garment_purchase_cents": (0, 10**9),
    "garment_life_washes": (1, 100000),
    "home_water_cents": (0, 10**7),
    "home_energy_cents": (0, 10**7),
    "home_detergent_cents": (0, 10**7),
    "home_machine_cents": (0, 10**7),
    "home_labour_minutes": (0, 10000),
    "home_labour_rate_cents": (0, 10**7),
    "home_admin_cents_per_week": (0, 10**9),
    "rental_cents_per_set_week": (0, 10**9),
    "delivery_cents_per_week": (0, 10**12),
    "replacement_cents": (0, 10**9),
    "loss_bps_per_year": (0, 10000),
}
PARAM_FIELDS = tuple(PARAM_BOUNDS)

_SELECT = (
    "SELECT m.*, cu.code AS customer_code, ct.code AS contract_code"
    " FROM cost_models m"
    " LEFT JOIN customers cu ON cu.id = m.customer_id"
    " LEFT JOIN contracts ct ON ct.id = m.contract_id"
)


def validate_params(params: dict[str, object], *, complete: bool) -> dict[str, int]:
    """Validate a parameter mapping against the closed field list.

    Unknown fields are refused by name -- a misspelled override
    that silently does nothing would produce a confident, wrong
    comparison. With ``complete``, every field must be present.
    """
    unknown = sorted(set(params) - set(PARAM_BOUNDS))
    if unknown:
        raise ValidationError(f"unknown cost parameter(s): {', '.join(unknown)}")
    if complete:
        missing = [field for field in PARAM_FIELDS if field not in params]
        if missing:
            raise ValidationError(f"missing cost parameter(s): {', '.join(missing)}")
    cleaned: dict[str, int] = {}
    for field, value in params.items():
        minimum, maximum = PARAM_BOUNDS[field]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValidationError(f"{field} must be an integer: {value!r}")
        cleaned[field] = v.require_int(value, field, minimum, maximum)
    return cleaned


def model_params(model: Row) -> dict[str, int]:
    """The parameter mapping of a stored model row."""
    return {field: int(model[field]) for field in PARAM_FIELDS}


@mutation
def create_model(
    db: Database,
    actor: str,
    code: str,
    name: str,
    params: dict[str, object],
    customer_code: str | None = None,
    contract_code: str | None = None,
) -> Row:
    """Create a draft model from a complete, explicit parameter set."""
    code = v.require_code(code)
    ensure_new_code(db, "cost_models", code, "cost model")
    cleaned = validate_params(params, complete=True)
    customer_id: int | None = None
    contract_id: int | None = None
    if customer_code is not None:
        customer_id = int(w.active_customer(db, customer_code)["id"])
    if contract_code is not None:
        if customer_code is None:
            raise ValidationError("a contract-scoped model must name its customer")
        contract_id = int(w.contract_of_customer(db, contract_code, customer_code)["id"])
    columns = ", ".join(PARAM_FIELDS)
    placeholders = ", ".join("?" for _ in PARAM_FIELDS)
    # Column names come from the closed PARAM_FIELDS tuple, never input.
    insert_sql = (
        "INSERT INTO cost_models (code, customer_id, contract_id, name, "  # noqa: S608
        + columns
        + ", created_by, created_at) VALUES (?, ?, ?, ?, "
        + placeholders
        + ", ?, ?)"
    )
    cursor = db.execute(
        insert_sql,
        (
            code,
            customer_id,
            contract_id,
            v.require_text(name, "name"),
            *(cleaned[field] for field in PARAM_FIELDS),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "cost_model.create",
        "cost_model",
        int(cursor.lastrowid or 0),
        {"code": code, "customer": customer_code},
    )
    return get_model(db, code)


def get_model(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE m.code = ?", code, "cost model", "model code")


def list_models(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, MODEL_STATUSES)
    return list_select(db, _SELECT, "m.code", limit, ("m.status", status))


@mutation
def update_model_params(db: Database, actor: str, code: str, overrides: dict[str, object]) -> Row:
    """Change stated inputs on a draft model; active models are frozen.

    Freezing on activation is what makes a scenario comparable to
    the model it was run against months later.
    """
    if not overrides:
        raise StateError("nothing to change: pass at least one parameter")
    cleaned = validate_params(overrides, complete=False)
    model = get_model(db, code)
    if model["status"] != "draft":
        raise StateError(f"model {code} is {model['status']}; only drafts can change")
    assignments = ", ".join(f"{field} = ?" for field in cleaned)
    # Field names were validated against PARAM_BOUNDS above.
    update_sql = "UPDATE cost_models SET " + assignments + " WHERE id = ?"  # noqa: S608
    db.execute(
        update_sql,
        (*cleaned.values(), model["id"]),
    )
    db.audit(
        actor,
        "cost_model.update",
        "cost_model",
        int(model["id"]),
        {"code": code, "fields": sorted(cleaned)},
    )
    return get_model(db, code)


@mutation
def clone_model(db: Database, actor: str, code: str, new_code: str, name: str) -> Row:
    """Copy a model as a new draft -- the honest way to vary inputs."""
    source = get_model(db, code)
    params: dict[str, object] = dict(model_params(source))
    return create_model(
        db,
        actor,
        new_code,
        name,
        params,
        customer_code=source["customer_code"],
        contract_code=source["contract_code"],
    )


@mutation
def set_model_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, MODEL_STATUSES, "status")
    model = get_model(db, code)
    check_transition(str(model["status"]), status, _TRANSITIONS, "cost model", code)
    db.execute("UPDATE cost_models SET status = ? WHERE id = ?", (status, model["id"]))
    db.audit(
        actor,
        "cost_model.status",
        "cost_model",
        int(model["id"]),
        {"code": code, "from": model["status"], "to": status},
    )
    return get_model(db, code)
