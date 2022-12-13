"""Contract profitability simulation: a monthly P&L projection.

Revenue follows the rental model the rest of the system bills: pieces
delivered times the line rental price. Each drop exchanges a stated
share of par (``exchange_bps``; half of par is the usual hotel rhythm),
so pieces, wash kilograms and loss exposure all derive from par rather
than from an invented volume. Costs are the attributable ones --
washing per kg, transport per drop, labour minutes per drop, and loss
at a monthly bps of the replacement value of par stock -- stated as
inputs, never buried constants.

Escalation and volume growth step annually (contracts reprice yearly,
not monthly), discounting is monthly, and all money stays integer
cents: each line is rounded once, half up, from exact rational
arithmetic so a 60-month projection does not drift on float error.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from linenloop import validation as v
from linenloop.contracts import get_contract
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.sim_core import bps_of

MAX_HORIZON_MONTHS = 120


@dataclass(frozen=True)
class ContractLineSim:
    """One contract line as the projection sees it."""

    item_code: str
    par_level: int
    rental_cents: int
    weight_grams: int
    replacement_cents: int


def _round_fraction(value: Fraction) -> int:
    """Round half away from zero, exactly, for money lines."""
    if value >= 0:
        return (value.numerator * 2 + value.denominator) // (2 * value.denominator)
    return -_round_fraction(-value)


def _validate_lines(lines: list[ContractLineSim]) -> None:
    if not lines:
        raise ValidationError("contract simulation needs at least one line")
    seen: set[str] = set()
    for line in lines:
        v.require_code(line.item_code, "item code")
        if line.item_code in seen:
            raise ValidationError(f"item {line.item_code} is listed twice")
        seen.add(line.item_code)
        v.require_int(line.par_level, "par level", 0, 1000000)
        v.require_int(line.rental_cents, "rental cents", minimum=0)
        v.require_int(line.weight_grams, "weight grams", 0, 100000)
        v.require_int(line.replacement_cents, "replacement cents", minimum=0)
    if sum(line.par_level for line in lines) == 0:
        raise ValidationError("contract simulation needs a positive total par level")


def project_contract(
    lines: list[ContractLineSim],
    deliveries_per_week: int,
    *,
    horizon_months: int = 12,
    exchange_bps: int = 5000,
    wash_cents_per_kg: int = 0,
    transport_cents_per_drop: int = 0,
    loss_bps_monthly: int = 0,
    labour_minutes_per_drop: int = 0,
    labour_cents_per_hour: int = 0,
    price_escalation_bps_year: int = 0,
    volume_growth_bps_year: int = 0,
    discount_bps_monthly: int = 0,
    upfront_cents: int = 0,
) -> dict[str, Any]:
    """Project monthly profit, NPV, payback and margin for a contract.

    Drops per month are ``deliveries_per_week * 52 / 12`` exactly, kept
    rational until each money line rounds. Loss is charged on the
    replacement value of the full par (stock at the customer is what
    can be lost), growing with volume but not with price escalation:
    replacement cost is the operator's purchase price, not the rental.
    NPV discounts month ``m`` by ``(1 + discount) ** m`` and subtracts
    any upfront investment (initial stock purchase, say) undiscounted.
    Payback is the first month cumulative profit covers the upfront.
    """
    _validate_lines(lines)
    v.require_int(deliveries_per_week, "deliveries per week", 1, 7)
    v.require_int(horizon_months, "horizon months", 1, MAX_HORIZON_MONTHS)
    v.require_int(exchange_bps, "exchange bps", 1, 10000)
    v.require_int(wash_cents_per_kg, "wash cents per kg", minimum=0)
    v.require_int(transport_cents_per_drop, "transport cents per drop", minimum=0)
    v.require_int(loss_bps_monthly, "loss bps monthly", 0, 10000)
    v.require_int(labour_minutes_per_drop, "labour minutes per drop", minimum=0)
    v.require_int(labour_cents_per_hour, "labour cents per hour", minimum=0)
    v.require_int(price_escalation_bps_year, "price escalation bps", -9000, 100000)
    v.require_int(volume_growth_bps_year, "volume growth bps", -9000, 100000)
    v.require_int(discount_bps_monthly, "discount bps monthly", 0, 10000)
    v.require_int(upfront_cents, "upfront cents", minimum=0)

    drops_per_month = Fraction(deliveries_per_week * 52, 12)
    par_pieces = sum(line.par_level for line in lines)
    par_weight_grams = sum(line.par_level * line.weight_grams for line in lines)
    par_replacement_cents = sum(line.par_level * line.replacement_cents for line in lines)
    # Revenue per drop at base prices/volume: exchanged pieces x rental.
    revenue_per_drop = sum(
        Fraction(line.par_level * exchange_bps, 10000) * line.rental_cents for line in lines
    )
    wash_grams_per_drop = Fraction(par_weight_grams * exchange_bps, 10000)
    pieces_per_drop = Fraction(par_pieces * exchange_bps, 10000)

    months: list[dict[str, Any]] = []
    cumulative = 0
    npv = Fraction(-upfront_cents)
    payback_month: int | None = 0 if upfront_cents == 0 else None
    for month in range(1, horizon_months + 1):
        year = (month - 1) // 12
        price_factor = Fraction(10000 + price_escalation_bps_year, 10000) ** year
        volume_factor = Fraction(10000 + volume_growth_bps_year, 10000) ** year
        revenue = _round_fraction(revenue_per_drop * drops_per_month * price_factor * volume_factor)
        wash = _round_fraction(
            wash_grams_per_drop * drops_per_month * volume_factor * wash_cents_per_kg / 1000
        )
        transport = _round_fraction(drops_per_month * volume_factor * transport_cents_per_drop)
        loss = _round_fraction(
            Fraction(par_replacement_cents * loss_bps_monthly, 10000) * volume_factor
        )
        labour = _round_fraction(
            drops_per_month * volume_factor * labour_minutes_per_drop * labour_cents_per_hour / 60
        )
        total_cost = wash + transport + loss + labour
        profit = revenue - total_cost
        cumulative += profit
        discount_factor = Fraction(10000, 10000 + discount_bps_monthly) ** month
        discounted = Fraction(profit) * discount_factor
        npv += discounted
        if payback_month is None and cumulative >= upfront_cents:
            payback_month = month
        months.append(
            {
                "month": month,
                "drops_milli": _round_fraction(drops_per_month * volume_factor * 1000),
                "pieces_milli": _round_fraction(
                    pieces_per_drop * drops_per_month * volume_factor * 1000
                ),
                "wash_grams": _round_fraction(
                    wash_grams_per_drop * drops_per_month * volume_factor
                ),
                "revenue_cents": revenue,
                "wash_cents": wash,
                "transport_cents": transport,
                "loss_cents": loss,
                "labour_cents": labour,
                "total_cost_cents": total_cost,
                "profit_cents": profit,
                "cumulative_profit_cents": cumulative,
                "discounted_profit_cents": _round_fraction(discounted),
                "margin_bps": bps_of(profit, revenue) if revenue else None,
            }
        )
    total_revenue = sum(int(m["revenue_cents"]) for m in months)
    total_cost = sum(int(m["total_cost_cents"]) for m in months)
    total_profit = total_revenue - total_cost
    return {
        "horizon_months": horizon_months,
        "deliveries_per_week": deliveries_per_week,
        "exchange_bps": exchange_bps,
        "par_pieces": par_pieces,
        "par_weight_grams": par_weight_grams,
        "par_replacement_cents": par_replacement_cents,
        "upfront_cents": upfront_cents,
        "months": months,
        "total_revenue_cents": total_revenue,
        "total_cost_cents": total_cost,
        "total_profit_cents": total_profit,
        "average_monthly_profit_cents": total_profit // horizon_months,
        "margin_bps": bps_of(total_profit, total_revenue) if total_revenue else None,
        "npv_cents": _round_fraction(npv),
        "payback_month": payback_month,
        "first_month_profit_cents": int(months[0]["profit_cents"]),
        "last_month_profit_cents": int(months[-1]["profit_cents"]),
    }


def contract_scenario_deltas(
    lines: list[ContractLineSim],
    deliveries_per_week: int,
    *,
    price_change_bps: int = 0,
    loss_change_bps: int = 0,
    volume_change_bps: int = 0,
    horizon_months: int = 12,
    exchange_bps: int = 5000,
    wash_cents_per_kg: int = 0,
    transport_cents_per_drop: int = 0,
    loss_bps_monthly: int = 0,
    labour_minutes_per_drop: int = 0,
    labour_cents_per_hour: int = 0,
    price_escalation_bps_year: int = 0,
    volume_growth_bps_year: int = 0,
    discount_bps_monthly: int = 0,
    upfront_cents: int = 0,
) -> dict[str, Any]:
    """Base projection against one changed lever set, with deltas.

    ``price_change_bps`` scales every rental price, ``loss_change_bps``
    is an additive change to the monthly loss rate (bps points, may be
    negative but not below zero), and ``volume_change_bps`` scales par
    (a bigger site, a second wing). Other projection inputs pass
    through unchanged so the comparison is apples to apples.
    """
    v.require_int(price_change_bps, "price change bps", -9000, 100000)
    v.require_int(loss_change_bps, "loss change bps", -10000, 10000)
    v.require_int(volume_change_bps, "volume change bps", -9000, 100000)
    base = project_contract(
        lines,
        deliveries_per_week,
        horizon_months=horizon_months,
        exchange_bps=exchange_bps,
        wash_cents_per_kg=wash_cents_per_kg,
        transport_cents_per_drop=transport_cents_per_drop,
        loss_bps_monthly=loss_bps_monthly,
        labour_minutes_per_drop=labour_minutes_per_drop,
        labour_cents_per_hour=labour_cents_per_hour,
        price_escalation_bps_year=price_escalation_bps_year,
        volume_growth_bps_year=volume_growth_bps_year,
        discount_bps_monthly=discount_bps_monthly,
        upfront_cents=upfront_cents,
    )
    changed_lines = [
        ContractLineSim(
            item_code=line.item_code,
            par_level=_round_fraction(
                Fraction(line.par_level * (10000 + volume_change_bps), 10000)
            ),
            rental_cents=_round_fraction(
                Fraction(line.rental_cents * (10000 + price_change_bps), 10000)
            ),
            weight_grams=line.weight_grams,
            replacement_cents=line.replacement_cents,
        )
        for line in lines
    ]
    new_loss = loss_bps_monthly + loss_change_bps
    if new_loss < 0:
        raise ValidationError("loss change would take the loss rate below zero")
    variant = project_contract(
        changed_lines,
        deliveries_per_week,
        horizon_months=horizon_months,
        exchange_bps=exchange_bps,
        wash_cents_per_kg=wash_cents_per_kg,
        transport_cents_per_drop=transport_cents_per_drop,
        loss_bps_monthly=new_loss,
        labour_minutes_per_drop=labour_minutes_per_drop,
        labour_cents_per_hour=labour_cents_per_hour,
        price_escalation_bps_year=price_escalation_bps_year,
        volume_growth_bps_year=volume_growth_bps_year,
        discount_bps_monthly=discount_bps_monthly,
        upfront_cents=upfront_cents,
    )
    keys = (
        "total_revenue_cents",
        "total_cost_cents",
        "total_profit_cents",
        "npv_cents",
        "margin_bps",
        "average_monthly_profit_cents",
    )
    deltas = {
        key: (
            int(variant[key]) - int(base[key])
            if base[key] is not None and variant[key] is not None
            else None
        )
        for key in keys
    }
    return {
        "price_change_bps": price_change_bps,
        "loss_change_bps": loss_change_bps,
        "volume_change_bps": volume_change_bps,
        "base": {key: base[key] for key in (*keys, "payback_month")},
        "variant": {key: variant[key] for key in (*keys, "payback_month")},
        "deltas": deltas,
    }


def load_contract_lines(db: Database, contract_code: str) -> list[ContractLineSim]:
    """Contract lines with catalogue weights and replacement prices."""
    contract = get_contract(db, contract_code)
    rows = db.query(
        "SELECT i.code AS item_code, cl.par_level,"
        " COALESCE(cl.rental_cents, i.rental_cents) AS rental_cents,"
        " i.weight_grams, i.replacement_cents"
        " FROM contract_lines cl JOIN items i ON i.id = cl.item_id"
        " WHERE cl.contract_id = ? ORDER BY i.code",
        (contract["id"],),
    )
    if not rows:
        raise ValidationError(f"contract {contract_code} has no lines to simulate")
    return [
        ContractLineSim(
            item_code=str(row["item_code"]),
            par_level=int(row["par_level"]),
            rental_cents=int(row["rental_cents"]),
            weight_grams=int(row["weight_grams"]),
            replacement_cents=int(row["replacement_cents"]),
        )
        for row in rows
    ]


def simulate_contract_db(
    db: Database,
    contract_code: str,
    horizon_months: int = 12,
    exchange_bps: int = 5000,
    wash_cents_per_kg: int = 0,
    transport_cents_per_drop: int = 0,
    loss_bps_monthly: int = 0,
    labour_minutes_per_drop: int = 0,
    labour_cents_per_hour: int = 0,
    price_escalation_bps_year: int = 0,
    volume_growth_bps_year: int = 0,
    discount_bps_monthly: int = 0,
    upfront_cents: int = 0,
) -> dict[str, Any]:
    """Project a registered contract; frequency comes from its weekdays."""
    contract = get_contract(db, contract_code)
    weekdays = v.parse_weekdays(str(contract["delivery_weekdays"]))
    lines = load_contract_lines(db, contract_code)
    result = project_contract(
        lines,
        len(weekdays),
        horizon_months=horizon_months,
        exchange_bps=exchange_bps,
        wash_cents_per_kg=wash_cents_per_kg,
        transport_cents_per_drop=transport_cents_per_drop,
        loss_bps_monthly=loss_bps_monthly,
        labour_minutes_per_drop=labour_minutes_per_drop,
        labour_cents_per_hour=labour_cents_per_hour,
        price_escalation_bps_year=price_escalation_bps_year,
        volume_growth_bps_year=volume_growth_bps_year,
        discount_bps_monthly=discount_bps_monthly,
        upfront_cents=upfront_cents,
    )
    result.update(
        {
            "contract_code": contract_code,
            "customer_code": contract["customer_code"],
            "delivery_weekdays": contract["delivery_weekdays"],
            "lines": [
                {
                    "item_code": line.item_code,
                    "par_level": line.par_level,
                    "rental_cents": line.rental_cents,
                    "weight_grams": line.weight_grams,
                    "replacement_cents": line.replacement_cents,
                }
                for line in lines
            ],
        }
    )
    return result
