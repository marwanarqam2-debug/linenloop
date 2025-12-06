"""Capacity variants ranked by cost under a service constraint, plus sensitivity."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from linenloop import validation as v
from linenloop.capacity_whatif import (
    FleetSpec,
    _check_demand,
    break_even_demand_grams,
    capacity_analysis,
    machine_throughput_grams,
)
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.items import WASH_PROGRAMS
from linenloop.plant_arrivals import load_plant_machines
from linenloop.plant_sim import DEFAULT_CYCLE_MINUTES
from linenloop.sim_stats import bps_of, ceil_div

# Sensitivity factors: -30% .. +50% in 10-point steps, in bps of base.
SENSITIVITY_BPS: tuple[int, ...] = (7000, 8000, 9000, 10000, 11000, 12000, 13000, 14000, 15000)


def _variant_row(
    name: str,
    analysis: dict[str, Any],
    daily_cost_cents: int,
    outsourced_grams: int,
    max_unmet_bps: int,
) -> dict[str, Any]:
    unmet_after = int(analysis["unmet_grams_per_day"]) - outsourced_grams
    demand = int(analysis["demand_grams_per_day"])
    unmet_bps = bps_of(unmet_after, demand) if demand else 0
    return {
        "variant": name,
        "machines": analysis["machines"],
        "shift_minutes": analysis["shift_minutes"],
        "throughput_grams_per_day": analysis["throughput_grams_per_day"],
        "utilisation_bps": analysis["utilisation_bps"],
        "unmet_grams_per_day": unmet_after,
        "unmet_bps": unmet_bps,
        "outsourced_grams_per_day": outsourced_grams,
        "daily_cost_cents": daily_cost_cents,
        "feasible": unmet_bps <= max_unmet_bps,
    }


def whatif_variants(
    demand_grams_per_day: int,
    capacity_grams: int,
    cycle_minutes: int,
    shift_minutes: int,
    machines: int,
    *,
    machine_daily_cost_cents: int = 0,
    shift_extension_cost_cents_per_hour: int = 0,
    overtime_premium_bps: int = 5000,
    outsource_cents_per_kg: int = 0,
    max_unmet_bps: int = 0,
    target_utilisation_bps: int = 8500,
) -> dict[str, Any]:
    """Rank the standard levers for closing a capacity gap.

    Costs are daily: fleet carrying cost, plus extension labour, plus
    overtime premium on the extended hours, plus per-kg outsourcing.
    Ranking is feasible-first, then cheapest, then least unmet; the
    base case is always present so "do nothing" is priced too.
    """
    v.require_int(shift_extension_cost_cents_per_hour, "extension cost", minimum=0)
    v.require_int(overtime_premium_bps, "overtime premium bps", 0, 100000)
    v.require_int(outsource_cents_per_kg, "outsource cents per kg", minimum=0)
    v.require_int(max_unmet_bps, "max unmet bps", 0, 10000)
    v.require_int(machine_daily_cost_cents, "machine daily cost", minimum=0)

    base_fleet = FleetSpec(capacity_grams, cycle_minutes, shift_minutes, machines)

    def analyse(fleet_count: int, shift: int) -> dict[str, Any]:
        return capacity_analysis(
            demand_grams_per_day,
            replace(base_fleet, shift_minutes=shift, machines=fleet_count),
            target_utilisation_bps=target_utilisation_bps,
            machine_daily_cost_cents=machine_daily_cost_cents,
        )

    base = analyse(machines, shift_minutes)
    rows: list[dict[str, Any]] = [
        _variant_row("base", base, machines * machine_daily_cost_cents, 0, max_unmet_bps)
    ]
    for extra in (1, 2):
        row = analyse(machines + extra, shift_minutes)
        rows.append(
            _variant_row(
                f"add_{extra}_machine" if extra == 1 else f"add_{extra}_machines",
                row,
                (machines + extra) * machine_daily_cost_cents,
                0,
                max_unmet_bps,
            )
        )
    for extension in (60, 120):
        if shift_minutes + extension > 1440:
            continue
        row = analyse(machines, shift_minutes + extension)
        labour = machines * extension * shift_extension_cost_cents_per_hour // 60
        rows.append(
            _variant_row(
                f"extend_shift_{extension}m",
                row,
                machines * machine_daily_cost_cents + labour,
                0,
                max_unmet_bps,
            )
        )
    # Overtime: 25% more shift minutes at a premium on extension labour.
    overtime_minutes = shift_minutes * 2500 // 10000
    if overtime_minutes and shift_minutes + overtime_minutes <= 1440:
        row = analyse(machines, shift_minutes + overtime_minutes)
        labour = machines * overtime_minutes * shift_extension_cost_cents_per_hour // 60
        premium = labour * overtime_premium_bps // 10000
        rows.append(
            _variant_row(
                "overtime_25pct",
                row,
                machines * machine_daily_cost_cents + labour + premium,
                0,
                max_unmet_bps,
            )
        )
    if outsource_cents_per_kg:
        overflow = int(base["unmet_grams_per_day"])
        outsource_cost = ceil_div(overflow * outsource_cents_per_kg, 1000)
        rows.append(
            _variant_row(
                "outsource_overflow",
                base,
                machines * machine_daily_cost_cents + outsource_cost,
                overflow,
                max_unmet_bps,
            )
        )
        row = analyse(machines + 1, shift_minutes)
        overflow_after = int(row["unmet_grams_per_day"])
        rows.append(
            _variant_row(
                "add_1_machine_and_outsource",
                row,
                (machines + 1) * machine_daily_cost_cents
                + ceil_div(overflow_after * outsource_cents_per_kg, 1000),
                overflow_after,
                max_unmet_bps,
            )
        )
    ranked = sorted(
        rows,
        key=lambda r: (
            not bool(r["feasible"]),
            int(r["daily_cost_cents"]),
            int(r["unmet_grams_per_day"]),
            str(r["variant"]),
        ),
    )
    for rank, row in enumerate(ranked, start=1):
        row["rank"] = rank
    return {
        "demand_grams_per_day": demand_grams_per_day,
        "max_unmet_bps": max_unmet_bps,
        "base": base,
        "variants": ranked,
        "recommendation": ranked[0]["variant"] if ranked and ranked[0]["feasible"] else None,
        "break_even_demand_grams": break_even_demand_grams(
            int(base["throughput_grams_per_day"]),
            machine_daily_cost_cents,
            outsource_cents_per_kg,
        ),
    }


def sensitivity_table(
    demand_grams_per_day: int,
    fleet: FleetSpec,
    *,
    target_utilisation_bps: int = 8500,
    factors_bps: tuple[int, ...] = SENSITIVITY_BPS,
) -> list[dict[str, Any]]:
    """The same fleet judged at demand from -30% to +50% of base."""
    demand = _check_demand(demand_grams_per_day)
    rows: list[dict[str, Any]] = []
    for factor in factors_bps:
        v.require_int(factor, "sensitivity factor bps", 1, 100000)
        scaled = demand * factor // 10000
        analysis = capacity_analysis(scaled, fleet, target_utilisation_bps=target_utilisation_bps)
        rows.append(
            {
                "factor_bps": factor,
                "demand_grams_per_day": scaled,
                "utilisation_bps": analysis["utilisation_bps"],
                "unmet_grams_per_day": analysis["unmet_grams_per_day"],
                "required_machines": analysis["required_machines"],
                "headroom_grams_per_day": analysis["headroom_grams_per_day"],
            }
        )
    return rows


def capacity_for_plant(
    db: Database,
    plant_code: str,
    demand_grams_per_day: int,
    program: str = "standard",
    *,
    shift_minutes: int | None = None,
    machine_monthly_cost_cents: int = 0,
    operating_days_per_month: int = 26,
    outsource_cents_per_kg: int = 0,
    shift_extension_cost_cents_per_hour: int = 0,
    max_unmet_bps: int = 0,
    target_utilisation_bps: int = 8500,
) -> dict[str, Any]:
    """What-if over a plant's registered fleet.

    The fleet is summarised as its machine count at the *median*
    capacity and the mean recorded shift length, because the variant
    arithmetic needs one representative machine; the exact fleet
    throughput (sum over machines) is reported alongside so the
    approximation is visible, not hidden.
    """
    v.require_choice(program, WASH_PROGRAMS, "wash program")
    v.require_int(machine_monthly_cost_cents, "machine monthly cost", minimum=0)
    v.require_int(operating_days_per_month, "operating days per month", 1, 31)
    machines = [m for m in load_plant_machines(db, plant_code) if program in m.programs]
    if not machines:
        raise ValidationError(f"no active machine at {plant_code} runs {program}")
    capacities = sorted(m.capacity_grams for m in machines)
    representative_capacity = capacities[len(capacities) // 2]
    if shift_minutes is None:
        recorded = [s.end_minute - s.start_minute for m in machines for s in m.shifts]
        # No recorded shifts: assume a 16-hour operating day, stated in
        # the result so the assumption can be challenged.
        shift_minutes = sum(recorded) // len(recorded) if recorded else 960
    v.require_int(shift_minutes, "shift minutes", 1, 1440)
    cycle = DEFAULT_CYCLE_MINUTES[program]
    daily_cost = machine_monthly_cost_cents // operating_days_per_month
    result = whatif_variants(
        demand_grams_per_day,
        representative_capacity,
        cycle,
        shift_minutes,
        len(machines),
        machine_daily_cost_cents=daily_cost,
        shift_extension_cost_cents_per_hour=shift_extension_cost_cents_per_hour,
        outsource_cents_per_kg=outsource_cents_per_kg,
        max_unmet_bps=max_unmet_bps,
        target_utilisation_bps=target_utilisation_bps,
    )
    exact_throughput = sum(
        machine_throughput_grams(m.capacity_grams, cycle, shift_minutes) for m in machines
    )
    result.update(
        {
            "plant_code": plant_code,
            "program": program,
            "fleet_machines": len(machines),
            "representative_capacity_grams": representative_capacity,
            "shift_minutes": shift_minutes,
            "cycle_minutes": cycle,
            "exact_fleet_throughput_grams_per_day": exact_throughput,
            "sensitivity": sensitivity_table(
                demand_grams_per_day,
                FleetSpec(representative_capacity, cycle, shift_minutes, len(machines)),
                target_utilisation_bps=target_utilisation_bps,
            ),
        }
    )
    return result
