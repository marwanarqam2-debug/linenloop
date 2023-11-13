"""Heat recovery from hot effluent: effectiveness, payback, NPV.

Wash effluent leaves hot; incoming cold water wants heating. The
model is the effectiveness method: maximum transferable heat is set
by the smaller heat-capacity rate (here, the smaller daily flow,
water on both sides), and the exchanger recovers an effectiveness
fraction of it, derated for fouling. Temperatures are deci-degrees
Celsius and flows litres/day, so recovered milli-kWh is exact
integer arithmetic with water's specific heat as 4186 J/kg/K.
Recovered heat displaces boiler fuel through boiler efficiency;
payback is whole months (ceiling) and NPV discounts with exact
rationals, rounded once at the end.
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Any

from linenloop import arithmetic
from linenloop import energy_common as ec
from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError

KINDS = ("plate", "shell_tube", "run_around", "heat_pump")
STATUSES = ("proposed", "approved", "installed", "retired")
TRANSITIONS = {
    "proposed": ("approved", "retired"),
    "approved": ("installed", "retired"),
    "installed": ("retired",),
    "retired": (),
}
_SELECT = (
    "SELECT h.*, p.code AS plant_code FROM heat_exchangers h"
    " LEFT JOIN plants p ON p.id = h.plant_id"
)


def heat_milli_kwh(litres: int, delta_deci_c: int) -> int:
    """Heat in litres of water across a deci-degree drop, milli-kWh.

    kg * 4.186 kJ/kg/K * (deci/10) K / 3600 = kWh; in milli-kWh the
    constants collapse to litres * deci * 4186 / 36000.
    """
    return arithmetic.round_div(litres * delta_deci_c * 4186, 36000)


def effectiveness_from_ntu(ntu_milli: int, capacity_ratio_bps: int) -> int:
    """Counterflow effectiveness (bps) from NTU and Cmin/Cmax ratio.

    The one float in the round: the closed form has an exponential.
    It returns basis points immediately so downstream stays integer.
    """
    v.require_int(ntu_milli, "NTU (milli)", 0, 100_000)
    arithmetic.require_bps(capacity_ratio_bps, "capacity ratio (bps)")
    ntu, ratio = ntu_milli / 1000, capacity_ratio_bps / 10000
    if ntu == 0:
        return 0
    if ratio >= 1.0:
        effectiveness = ntu / (1 + ntu)
    else:
        exp_term = math.exp(-ntu * (1 - ratio))
        effectiveness = (1 - exp_term) / (1 - ratio * exp_term)
    return round(effectiveness * 10000)


def heat_balance(
    hot_litres: int,
    cold_litres: int,
    hot_in_deci: int,
    cold_in_deci: int,
    effectiveness_bps: int,
    fouling_derate_bps: int = 0,
) -> dict[str, int]:
    """Recovered heat and outlet temperatures for one day of flows."""
    for value, field in (
        (hot_litres, "hot flow (litres/day)"),
        (cold_litres, "cold flow (litres/day)"),
    ):
        v.require_int(value, field, 1, 10**9)
    for value, field in ((hot_in_deci, "hot inlet (deci-C)"), (cold_in_deci, "cold inlet")):
        v.require_int(value, field, -500, 2000)
    arithmetic.require_bps(effectiveness_bps, "effectiveness (bps)")
    arithmetic.require_bps(fouling_derate_bps, "fouling derate (bps)")
    if hot_in_deci <= cold_in_deci:
        raise ValidationError("hot inlet must be warmer than cold inlet")
    delta = hot_in_deci - cold_in_deci
    limiting = min(hot_litres, cold_litres)
    max_milli = heat_milli_kwh(limiting, delta)
    effective_bps = effectiveness_bps * (10000 - fouling_derate_bps) // 10000
    recovered = ec.bps_of(max_milli, effective_bps)
    # Outlet drops/rises scale with each side's own flow; the limiting
    # side moves effectiveness*delta, the other proportionally less.
    hot_drop = arithmetic.round_div(effective_bps * delta * limiting, 10000 * hot_litres)
    cold_rise = arithmetic.round_div(effective_bps * delta * limiting, 10000 * cold_litres)
    return {
        "max_milli_kwh": max_milli,
        "recovered_milli_kwh": recovered,
        "effective_bps": effective_bps,
        "hot_out_deci_c": hot_in_deci - hot_drop,
        "cold_out_deci_c": cold_in_deci + cold_rise,
        # Counterflow approach: tightest end, hot-in vs cold-out or
        # hot-out vs cold-in (cold-out may exceed hot-out legitimately).
        "approach_deci_c": min(
            hot_in_deci - (cold_in_deci + cold_rise), (hot_in_deci - hot_drop) - cold_in_deci
        ),
    }


def payback_months(capex_cents: int, annual_net_cents: int) -> int | None:
    """Whole months to repay capex; None when it never pays back."""
    if annual_net_cents <= 0:
        return None
    if capex_cents <= 0:
        return 0
    return arithmetic.ceil_div(capex_cents * 12, annual_net_cents)


def npv_cents(capex_cents: int, annual_net_cents: int, years: int, discount_bps: int) -> int:
    """Exact-rational NPV of a level annual saving, rounded once."""
    v.require_int(years, "lifetime years", 1, 100)
    arithmetic.require_bps(discount_bps, "discount rate (bps)", 50000)
    rate = Fraction(discount_bps, 10000)
    total = Fraction(-capex_cents)
    for year in range(1, years + 1):
        total += Fraction(annual_net_cents) / (1 + rate) ** year
    return arithmetic.round_div(total.numerator, total.denominator)


@mutation
def add_exchanger(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str = "plate",
    effectiveness_bps: int = 7000,
    fouling_derate_bps: int = 0,
    capex_cents: int = 0,
    annual_opex_cents: int = 0,
    plant_code: str | None = None,
) -> Row:
    kind = v.require_choice(kind, KINDS, "exchanger kind")
    arithmetic.require_bps(effectiveness_bps, "effectiveness (bps)")
    arithmetic.require_bps(fouling_derate_bps, "fouling derate (bps)")
    v.require_int(capex_cents, "capex (cents)", 0, 10**12)
    v.require_int(annual_opex_cents, "annual opex (cents)", 0, 10**12)
    row_id = ec.insert_coded(
        db,
        "heat_exchangers",
        "heat exchanger",
        {
            "code": code,
            "plant_id": ec.plant_id_for(db, plant_code),
            "name": v.require_text(name, "exchanger name"),
            "kind": kind,
            "effectiveness_bps": effectiveness_bps,
            "fouling_derate_bps": fouling_derate_bps,
            "capex_cents": capex_cents,
            "annual_opex_cents": annual_opex_cents,
            "status": "proposed",
            "actor": actor,
            "created_at": ec.stamp(),
        },
    )
    ec.audit(db, actor, "heat.exchanger_add", "heat_exchanger", row_id, {"code": code})
    return get_exchanger(db, code)


def get_exchanger(db: Database, code: str) -> Row:
    return ec.get_coded(db, _SELECT + " WHERE h.code = ?", code, "heat exchanger")


def list_exchangers(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, STATUSES)
    where, params = (" WHERE h.status = ?", (cleaned,)) if cleaned else ("", ())
    return db.query(f"{_SELECT}{where} ORDER BY h.code LIMIT ?", (*params, limit))


@mutation
def set_exchanger_status(db: Database, actor: str, code: str, status: str) -> Row:
    exchanger = get_exchanger(db, code)
    ec.move_status(
        db,
        actor,
        "heat_exchangers",
        "heat_exchanger",
        "heat exchanger",
        exchanger,
        status,
        TRANSITIONS,
    )
    return get_exchanger(db, code)


@mutation
def assess_recovery(
    db: Database,
    actor: str,
    code: str,
    exchanger_code: str,
    hot_litres_per_day: int,
    cold_litres_per_day: int,
    hot_in_deci_c: int,
    cold_in_deci_c: int,
    operating_days: int = 300,
    fuel_millicents_per_kwh: int = 6000,
    boiler_efficiency_bps: int = 8500,
    lifetime_years: int = 15,
    discount_bps: int = 800,
) -> Row:
    """Persist one recovery assessment: heat, fuel saved, payback, NPV."""
    exchanger = get_exchanger(db, exchanger_code)
    if exchanger["status"] == "retired":
        raise ConflictError(f"heat exchanger {exchanger_code} is retired")
    v.require_int(operating_days, "operating days", 1, 366)
    v.require_int(fuel_millicents_per_kwh, "fuel price (millicents/kWh)", 0, 10**9)
    v.require_int(boiler_efficiency_bps, "boiler efficiency (bps)", 1, 10000)
    balance = heat_balance(
        hot_litres_per_day,
        cold_litres_per_day,
        hot_in_deci_c,
        cold_in_deci_c,
        int(exchanger["effectiveness_bps"]),
        int(exchanger["fouling_derate_bps"]),
    )
    annual_recovered = balance["recovered_milli_kwh"] * operating_days
    # Fuel displaced is recovered heat grossed up by boiler losses.
    fuel_saved = arithmetic.round_div(annual_recovered * 10000, boiler_efficiency_bps)
    gross_saving = ec.energy_cost_cents(fuel_saved, fuel_millicents_per_kwh)
    annual_net = gross_saving - int(exchanger["annual_opex_cents"])
    payback = payback_months(int(exchanger["capex_cents"]), annual_net)
    npv = npv_cents(int(exchanger["capex_cents"]), annual_net, lifetime_years, discount_bps)
    row_id = ec.insert_coded(
        db,
        "heat_recovery_runs",
        "heat recovery run",
        {
            "code": code,
            "exchanger_id": exchanger["id"],
            "hot_litres_per_day": hot_litres_per_day,
            "cold_litres_per_day": cold_litres_per_day,
            "hot_in_deci_c": hot_in_deci_c,
            "cold_in_deci_c": cold_in_deci_c,
            "operating_days": operating_days,
            "max_milli_kwh": balance["max_milli_kwh"] * operating_days,
            "recovered_milli_kwh": annual_recovered,
            "hot_out_deci_c": balance["hot_out_deci_c"],
            "cold_out_deci_c": balance["cold_out_deci_c"],
            "fuel_saved_milli_kwh": fuel_saved,
            "annual_saving_cents": annual_net,
            "payback_months": payback,
            "npv_cents": npv,
            "actor": actor,
            "created_at": ec.stamp(),
            "params": ec.params_json(
                {
                    "fuel_millicents_per_kwh": fuel_millicents_per_kwh,
                    "boiler_efficiency_bps": boiler_efficiency_bps,
                    "lifetime_years": lifetime_years,
                    "discount_bps": discount_bps,
                    "effective_bps": balance["effective_bps"],
                }
            ),
        },
    )
    ec.audit(
        db,
        actor,
        "heat.assess",
        "heat_recovery_run",
        row_id,
        {"exchanger": exchanger_code, "payback_months": payback},
    )
    return get_recovery_run(db, code)


def get_recovery_run(db: Database, code: str) -> Row:
    return ec.get_coded(
        db,
        "SELECT r.*, h.code AS exchanger_code FROM heat_recovery_runs r"
        " JOIN heat_exchangers h ON h.id = r.exchanger_id WHERE r.code = ?",
        code,
        "heat recovery run",
    )


def list_recovery_runs(db: Database, limit: int = 500) -> list[Row]:
    return ec.list_rows(db, "heat_recovery_runs", limit, None, ())


def recovery_sensitivity(
    hot_litres: int,
    cold_litres: int,
    hot_in_deci: int,
    cold_in_deci: int,
    effectiveness_steps: tuple[int, ...],
    operating_days: int = 300,
    fuel_millicents_per_kwh: int = 6000,
    boiler_efficiency_bps: int = 8500,
) -> list[dict[str, int]]:
    """Annual recovered heat and gross saving across effectiveness steps.

    The diminishing-returns table behind a sizing decision: each step
    is the same balance the assessment persists, re-run at a different
    effectiveness so the marginal value of a bigger exchanger is
    visible before buying it.
    """
    v.require_int(operating_days, "operating days", 1, 366)
    v.require_int(boiler_efficiency_bps, "boiler efficiency (bps)", 1, 10000)
    rows: list[dict[str, int]] = []
    previous_saving = 0
    for bps in effectiveness_steps:
        balance = heat_balance(hot_litres, cold_litres, hot_in_deci, cold_in_deci, bps)
        annual = balance["recovered_milli_kwh"] * operating_days
        fuel = arithmetic.round_div(annual * 10000, boiler_efficiency_bps)
        saving = ec.energy_cost_cents(fuel, fuel_millicents_per_kwh)
        rows.append(
            {
                "effectiveness_bps": bps,
                "recovered_milli_kwh": annual,
                "gross_saving_cents": saving,
                "marginal_saving_cents": saving - previous_saving,
            }
        )
        previous_saving = saving
    return rows


def required_effectiveness(
    capex_cents: int,
    annual_opex_cents: int,
    target_payback_months: int,
    max_annual_milli_kwh: int,
    fuel_millicents_per_kwh: int = 6000,
    boiler_efficiency_bps: int = 8500,
) -> int | None:
    """Effectiveness (bps) needed to hit a payback target, or None.

    Inverts the assessment: required gross saving from capex and
    target, required fuel from price, required recovered heat from
    boiler efficiency, as a fraction of the thermodynamic maximum.
    Above 10000 bps the target is physically unreachable at any size.
    """
    v.require_int(target_payback_months, "target payback months", 1, 1200)
    v.require_int(max_annual_milli_kwh, "maximum annual heat (milli-kWh)", 1, 10**15)
    v.require_int(fuel_millicents_per_kwh, "fuel price (millicents/kWh)", 1, 10**9)
    required_net = arithmetic.ceil_div(capex_cents * 12, target_payback_months)
    required_gross = required_net + annual_opex_cents
    required_fuel = arithmetic.ceil_div(required_gross * 1_000_000, fuel_millicents_per_kwh)
    required_recovered = arithmetic.ceil_div(required_fuel * boiler_efficiency_bps, 10000)
    bps = arithmetic.ceil_div(required_recovered * 10000, max_annual_milli_kwh)
    return bps if bps <= 10000 else None


def carbon_saved_kg(fuel_saved_milli_kwh: int, grams_co2e_per_kwh: int) -> int:
    """CO2e avoided by displaced fuel, kg (milli-kWh x g/kWh = mg)."""
    v.require_int(grams_co2e_per_kwh, "emission factor (g CO2e/kWh)", 0, 10**6)
    return arithmetic.round_div(fuel_saved_milli_kwh * grams_co2e_per_kwh, 1_000_000)


def rank_exchangers(db: Database) -> list[dict[str, Any]]:
    """Exchangers ranked by their best assessed annual saving."""
    rows = db.query(
        "SELECT h.code, h.status, COUNT(r.id) AS runs,"
        " MAX(r.annual_saving_cents) AS best_annual_saving_cents,"
        " MIN(r.payback_months) AS best_payback_months"
        " FROM heat_exchangers h LEFT JOIN heat_recovery_runs r ON r.exchanger_id = h.id"
        " GROUP BY h.id ORDER BY best_annual_saving_cents DESC, h.code"
    )
    return rows


def heat_pump_upgrade(
    recovered_milli_kwh: int, cop_milli: int, electricity_millicents_per_kwh: int
) -> dict[str, int]:
    """Boost recovered heat with a heat pump: output, input, net cost.

    COP is milli-units (3200 = 3.2). Delivered heat is recovered
    heat plus compressor work; the electricity bill is the price of
    lifting low-grade effluent heat to a useful temperature.
    """
    v.require_int(cop_milli, "COP (milli)", 1001, 20000)
    v.require_int(recovered_milli_kwh, "recovered heat (milli-kWh)", 0, 10**15)
    # Q_hot = Q_cold * COP/(COP-1); work = Q_hot - Q_cold.
    delivered = arithmetic.round_div(recovered_milli_kwh * cop_milli, cop_milli - 1000)
    work = delivered - recovered_milli_kwh
    return {
        "delivered_milli_kwh": delivered,
        "electricity_milli_kwh": work,
        "electricity_cost_cents": ec.energy_cost_cents(work, electricity_millicents_per_kwh),
    }
