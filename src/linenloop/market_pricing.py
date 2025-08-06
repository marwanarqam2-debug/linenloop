"""Dynamic price quotes and recorded simulations.

The base price is never re-derived here: contract override, rate
card tier, then catalogue, exactly as :mod:`linenloop.pricing`
resolves it. This module layers the market rule in force over that
base. Among active rules effective on the date whose scope matches
the contract and item and whose utilisation band contains the
day's utilisation, the most specific scope wins (contract over
customer over plant, item narrowing any of them), then the highest
priority, then the lowest code -- deterministic, so a quote replays.

Utilisation is supplied explicitly or read from the demand signal
for the contract's plant on the date; with neither, quoting refuses
rather than assuming a quiet day. A quote is a pure read. A
simulation records the quote -- base, source, multiplier, raw and
clamped final -- so the price that was shown can be audited after
the rule retires. In strict mode a clamp is a guardrail breach and
refuses instead of quietly repricing.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.market_common import (
    apply_multiplier,
    create_row,
    fetch_coded,
    list_rows,
    require_pieces,
    require_utilisation,
    resolve_contract,
    resolve_item,
    stamp,
)
from linenloop.pricing import resolve_rental_price

_SELECT = (
    "SELECT x.*, r.code AS rule_code, c.code AS contract_code,"
    " i.code AS item_code FROM market_price_simulations x"
    " LEFT JOIN market_price_rules r ON r.id = x.rule_id"
    " JOIN contracts c ON c.id = x.contract_id"
    " JOIN items i ON i.id = x.item_id"
)


def _specificity(rule: Row) -> int:
    score = 0
    if rule["contract_id"] is not None:
        score += 8
    if rule["customer_id"] is not None:
        score += 4
    if rule["plant_id"] is not None:
        score += 2
    if rule["item_id"] is not None:
        score += 1
    return score


def _matching_rule(
    db: Database, contract: Row, item_id: int, on_date: str, utilisation: int
) -> Row | None:
    rows = db.query(
        "SELECT * FROM market_price_rules WHERE status = 'active'"
        " AND effective_from <= ? AND (effective_to IS NULL OR effective_to >= ?)"
        " AND min_utilisation_bps <= ? AND max_utilisation_bps >= ?",
        (on_date, on_date, utilisation, utilisation),
    )
    matches = [
        rule
        for rule in rows
        if (rule["plant_id"] is None or rule["plant_id"] == contract["plant_id"])
        and (rule["customer_id"] is None or rule["customer_id"] == contract["customer_id"])
        and (rule["contract_id"] is None or rule["contract_id"] == contract["id"])
        and (rule["item_id"] is None or rule["item_id"] == item_id)
    ]
    if not matches:
        return None
    matches.sort(key=lambda r: (-_specificity(r), -int(r["priority"]), str(r["code"])))
    return matches[0]


def _utilisation(db: Database, contract: Row, on_date: str, supplied: int | None) -> int:
    if supplied is not None:
        return require_utilisation(supplied, "utilisation bps")
    if contract["plant_id"] is not None:
        signal = db.query_one(
            "SELECT utilisation_bps FROM market_demand_signals WHERE plant_id = ? AND on_date = ?",
            (contract["plant_id"], on_date),
        )
        if signal:
            return int(signal["utilisation_bps"])
    raise ValidationError(
        "utilisation is unknown: supply utilisation bps or record a demand"
        f" signal for the contract's plant on {on_date}"
    )


def _quote(
    db: Database,
    contract_code: str,
    item_code: str,
    on_date: str,
    quantity: int,
    utilisation_bps: int | None = None,
    strict: bool = False,
) -> Row:
    """The dynamic price for one contract item on one date."""
    day = v.parse_date(on_date, "price date")
    qty = require_pieces(quantity, "quantity", 1)
    contract = resolve_contract(db, contract_code)
    item = resolve_item(db, item_code)
    utilisation = _utilisation(db, contract, day.isoformat(), utilisation_bps)
    base = resolve_rental_price(db, int(contract["id"]), int(item["id"]), day.isoformat(), qty)
    rule = _matching_rule(db, contract, int(item["id"]), day.isoformat(), utilisation)
    if rule is None:
        multiplier, raw, final, clamp = 10000, base.cents, base.cents, "none"
        rule_code = ""
    else:
        multiplier = int(rule["multiplier_bps"])
        raw, final, clamp = apply_multiplier(
            base.cents,
            multiplier,
            int(rule["floor_bps"]),
            int(rule["cap_bps"]),
            int(rule["min_cents"]) if rule["min_cents"] is not None else None,
            int(rule["max_cents"]) if rule["max_cents"] is not None else None,
        )
        rule_code = str(rule["code"])
    if strict and clamp != "none":
        raise ConflictError(
            f"guardrail breach: rule {rule_code} prices {raw} cents but the"
            f" {clamp} guardrail holds it to {final} cents"
        )
    return {
        "contract_code": contract_code,
        "item_code": item_code,
        "on_date": day.isoformat(),
        "quantity": qty,
        "base_cents": base.cents,
        "base_source": base.source,
        "card_code": base.card_code or "",
        "utilisation_bps": utilisation,
        "rule_code": rule_code,
        "multiplier_bps": multiplier,
        "raw_cents": raw,
        "final_cents": final,
        "clamp_kind": clamp,
        "total_cents": final * qty,
        "_rule_id": int(rule["id"]) if rule is not None else None,
        "_contract_id": int(contract["id"]),
        "_item_id": int(item["id"]),
    }


@mutation
def simulate_price(
    db: Database,
    actor: str,
    code: str,
    contract_code: str,
    item_code: str,
    on_date: str,
    quantity: int,
    utilisation_bps: int | None = None,
    strict: bool = False,
) -> Row:
    """Record a quote as a simulation snapshot; see module docstring."""
    code = v.require_code(code, "simulation code")
    quote = _quote(db, contract_code, item_code, on_date, quantity, utilisation_bps, strict)
    create_row(
        db,
        actor,
        "market_price_simulations",
        "market_price_simulation",
        "price simulation",
        {
            "code": code,
            "rule_id": quote["_rule_id"],
            "contract_id": quote["_contract_id"],
            "item_id": quote["_item_id"],
            "on_date": quote["on_date"],
            "quantity": quote["quantity"],
            "base_cents": quote["base_cents"],
            "base_source": quote["base_source"],
            "utilisation_bps": quote["utilisation_bps"],
            "multiplier_bps": quote["multiplier_bps"],
            "raw_cents": quote["raw_cents"],
            "final_cents": quote["final_cents"],
            "clamp_kind": quote["clamp_kind"],
            "total_cents": quote["total_cents"],
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_simulation(db, code)


def quote_price(
    db: Database,
    contract_code: str,
    item_code: str,
    on_date: str,
    quantity: int,
    utilisation_bps: int | None = None,
    strict: bool = False,
) -> Row:
    quote = _quote(db, contract_code, item_code, on_date, quantity, utilisation_bps, strict)
    return {key: value for key, value in quote.items() if not key.startswith("_")}


def get_simulation(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "price simulation")


def list_simulations(db: Database, contract_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_rows(db, _SELECT, "x.on_date, x.code", limit, ("c.code", contract_code or None))
