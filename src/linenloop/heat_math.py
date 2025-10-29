"""Heat-recovery arithmetic: effectiveness, payback and NPV.

Pure exact-integer model behind :mod:`linenloop.heat_recovery`:
temperatures are deci-degrees Celsius, flows litres/day, recovered
energy milli-kWh with water's specific heat as 4186 J/kg/K, payback
whole months (ceiling) and NPV discounted with exact rationals,
rounded once at the end.
"""

from __future__ import annotations

import math
from fractions import Fraction

from linenloop import arithmetic
from linenloop import energy_common as ec
from linenloop import validation as v
from linenloop.errors import ValidationError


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
