"""Dynamic pricing rules and the demand signals that trigger them.

A rule scopes to any combination of plant, customer, contract and
item (an empty scope is the house rule) and states, for one trigger
kind and one utilisation band, the multiplier to apply to the base
rental price resolved by :mod:`linenloop.pricing`. Guardrails bound
the result: a floor and cap in basis points of the base, optionally
tightened by absolute cents. The multiplier itself must sit inside
its own guardrails -- a rule that would always clamp is a drafting
error, refused at creation, not discovered on an invoice.

Rules are effective-dated. Two live rules with the identical scope
and trigger may not overlap, so the rule in force is unambiguous;
different scopes layer, and resolution prefers the most specific
(see :mod:`linenloop.market_pricing`). Demand signals record one
plant-day's capacity and demanded pieces; utilisation is derived,
never entered, so it cannot disagree with its inputs.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.market_common import (
    TRIGGER_KINDS,
    create_row,
    customer_row,
    effective_range,
    fetch_coded,
    list_rows,
    ranges_overlap,
    require_cents,
    require_multiplier,
    require_pieces,
    require_utilisation,
    resolve_contract,
    resolve_item,
    resolve_plant,
    round_div,
    stamp,
)
from linenloop.records import check_transition, record_status_change

RULE_STATUSES = ("draft", "active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}

_SELECT = (
    "SELECT x.*, p.code AS plant_code, cu.code AS customer_code,"
    " c.code AS contract_code, i.code AS item_code"
    " FROM market_price_rules x"
    " LEFT JOIN plants p ON p.id = x.plant_id"
    " LEFT JOIN customers cu ON cu.id = x.customer_id"
    " LEFT JOIN contracts c ON c.id = x.contract_id"
    " LEFT JOIN items i ON i.id = x.item_id"
)
_DEMAND_SELECT = (
    "SELECT x.*, p.code AS plant_code FROM market_demand_signals x"
    " JOIN plants p ON p.id = x.plant_id"
)


def _scope_ids(
    db: Database, plant_code: str, customer_code: str, contract_code: str, item_code: str
) -> tuple[int | None, int | None, int | None, int | None]:
    plant_id = int(resolve_plant(db, plant_code)["id"]) if plant_code else None
    customer_id = int(customer_row(db, customer_code)["id"]) if customer_code else None
    contract_id = None
    if contract_code:
        contract = resolve_contract(db, contract_code)
        contract_id = int(contract["id"])
        if customer_id is not None and int(contract["customer_id"]) != customer_id:
            raise ConflictError(
                f"contract {contract_code} belongs to {contract['customer_code']},"
                f" not {customer_code}"
            )
        if customer_id is None:
            customer_id = int(contract["customer_id"])
        contract_plant = contract["plant_id"]
        if plant_id is not None and contract_plant is not None and int(contract_plant) != plant_id:
            raise ConflictError(
                f"contract {contract_code} is served by plant {contract['plant_code']},"
                f" not {plant_code}"
            )
        if plant_id is None and contract_plant is not None:
            plant_id = int(contract_plant)
    item_id = int(resolve_item(db, item_code)["id"]) if item_code else None
    return plant_id, customer_id, contract_id, item_id


def _refuse_overlap(
    db: Database,
    scope: tuple[int | None, int | None, int | None, int | None],
    trigger_kind: str,
    eff_from: date,
    eff_to: date | None,
    exclude_id: int = 0,
) -> None:
    rows = db.query(
        "SELECT code, effective_from, effective_to FROM market_price_rules"
        " WHERE status <> 'retired' AND trigger_kind = ? AND id <> ?"
        " AND plant_id IS ? AND customer_id IS ? AND contract_id IS ? AND item_id IS ?",
        (trigger_kind, exclude_id, *scope),
    )
    for row in rows:
        if ranges_overlap(eff_from, eff_to, str(row["effective_from"]), row["effective_to"]):
            raise ConflictError(
                f"price rule {row['code']} already covers this scope and trigger"
                f" from {row['effective_from']} to {row['effective_to'] or 'open-ended'};"
                " live rules for one scope may not overlap"
            )


@mutation
def add_rule(
    db: Database,
    actor: str,
    code: str,
    name: str,
    trigger_kind: str,
    min_utilisation_bps: int,
    max_utilisation_bps: int,
    multiplier_bps: int,
    floor_bps: int,
    cap_bps: int,
    effective_from: str,
    plant_code: str = "",
    customer_code: str = "",
    contract_code: str = "",
    item_code: str = "",
    min_cents: int | None = None,
    max_cents: int | None = None,
    priority: int = 0,
    effective_to: str = "",
) -> Row:
    code = v.require_code(code, "price rule code")
    trigger = v.require_choice(trigger_kind, TRIGGER_KINDS, "trigger kind")
    low = require_utilisation(min_utilisation_bps, "minimum utilisation bps")
    high = require_utilisation(max_utilisation_bps, "maximum utilisation bps")
    if low > high:
        raise ValidationError("minimum utilisation exceeds maximum utilisation")
    multiplier = require_multiplier(multiplier_bps, "multiplier bps")
    floor = require_multiplier(floor_bps, "floor bps")
    cap = require_multiplier(cap_bps, "cap bps")
    if floor > cap:
        raise ValidationError(f"guardrail breach: floor {floor} bps exceeds cap {cap} bps")
    if not floor <= multiplier <= cap:
        raise ValidationError(
            f"guardrail breach: multiplier {multiplier} bps sits outside"
            f" its guardrails {floor}..{cap} bps"
        )
    low_cents = require_cents(min_cents, "minimum cents") if min_cents is not None else None
    high_cents = require_cents(max_cents, "maximum cents") if max_cents is not None else None
    if low_cents is not None and high_cents is not None and low_cents > high_cents:
        raise ValidationError("guardrail breach: minimum cents exceeds maximum cents")
    priority = v.require_strict_int(priority, "priority", 0, 1000)
    eff_from, eff_to = effective_range(effective_from, effective_to or None)
    scope = _scope_ids(db, plant_code, customer_code, contract_code, item_code)
    _refuse_overlap(db, scope, trigger, eff_from, eff_to)
    create_row(
        db,
        actor,
        "market_price_rules",
        "market_price_rule",
        "price rule",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "plant_id": scope[0],
            "customer_id": scope[1],
            "contract_id": scope[2],
            "item_id": scope[3],
            "trigger_kind": trigger,
            "min_utilisation_bps": low,
            "max_utilisation_bps": high,
            "multiplier_bps": multiplier,
            "floor_bps": floor,
            "cap_bps": cap,
            "min_cents": low_cents,
            "max_cents": high_cents,
            "priority": priority,
            "effective_from": eff_from.isoformat(),
            "effective_to": eff_to.isoformat() if eff_to else None,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_rule(db, code)


def get_rule(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "price rule")


def list_rules(
    db: Database, status: str | None = None, trigger_kind: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, RULE_STATUSES)
    trigger = (
        v.require_choice(trigger_kind, TRIGGER_KINDS, "trigger kind") if trigger_kind else None
    )
    return list_rows(
        db, _SELECT, "x.code", limit, ("x.status", cleaned), ("x.trigger_kind", trigger)
    )


@mutation
def set_rule_status(db: Database, actor: str, code: str, status: str) -> Row:
    target = v.require_choice(status, RULE_STATUSES, "status")
    rule = get_rule(db, code)
    check_transition(str(rule["status"]), target, _TRANSITIONS, "price rule", code)
    if target == "active":
        scope = (rule["plant_id"], rule["customer_id"], rule["contract_id"], rule["item_id"])
        eff_from, eff_to = effective_range(
            str(rule["effective_from"]), str(rule["effective_to"]) if rule["effective_to"] else None
        )
        _refuse_overlap(
            db,
            tuple(int(x) if x is not None else None for x in scope),  # type: ignore[arg-type]
            str(rule["trigger_kind"]),
            eff_from,
            eff_to,
            exclude_id=int(rule["id"]),
        )
    record_status_change(db, actor, "market_price_rules", "market_price_rule", code, rule, target)
    return get_rule(db, code)


@mutation
def record_demand(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    on_date: str,
    capacity_pieces: int,
    demanded_pieces: int,
    source: str = "manual",
) -> Row:
    code = v.require_code(code, "demand signal code")
    day = v.parse_date(on_date, "demand date")
    capacity = require_pieces(capacity_pieces, "capacity pieces", 1)
    demanded = require_pieces(demanded_pieces, "demanded pieces", 0)
    plant = resolve_plant(db, plant_code)
    existing = db.query_one(
        "SELECT code FROM market_demand_signals WHERE plant_id = ? AND on_date = ?",
        (plant["id"], day.isoformat()),
    )
    if existing:
        raise ConflictError(
            f"demand signal {existing['code']} already records plant {plant_code}"
            f" on {day.isoformat()}"
        )
    create_row(
        db,
        actor,
        "market_demand_signals",
        "market_demand_signal",
        "demand signal",
        {
            "code": code,
            "plant_id": int(plant["id"]),
            "on_date": day.isoformat(),
            "capacity_pieces": capacity,
            "demanded_pieces": demanded,
            "utilisation_bps": round_div(demanded * 10000, capacity),
            "source": v.require_text(source or "manual", "source", 100),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_demand(db, code)


def get_demand(db: Database, code: str) -> Row:
    return fetch_coded(db, _DEMAND_SELECT, code, "demand signal")


def list_demand(db: Database, plant_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_rows(db, _DEMAND_SELECT, "x.on_date, x.code", limit, ("p.code", plant_code or None))
