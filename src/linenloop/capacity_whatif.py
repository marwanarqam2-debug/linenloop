"""Capacity what-if: fleet, shift and outsourcing arithmetic.

This is the back-of-envelope counterpart to :mod:`linenloop.plant_sim`:
no queueing, just whole cycles per shift. A machine that could run
10.7 cycles in a shift runs 10 -- fractional cycles are not capacity an
operator can sell, and rounding them up is how plants end up promising
tonnage they cannot wash. Demand by programme is converted to cycles
per programme (loads never mix programmes) before minutes are summed.

Variants -- add machines, extend shifts, overtime, outsource the
overflow -- are ranked by daily cost subject to a service constraint
(unmet demand at or below a bps ceiling). A cheap variant that leaves
linen unwashed is listed, but ranked after every feasible one, so the
recommendation never quietly trades service for cost.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from linenloop import validation as v
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.items import WASH_PROGRAMS
from linenloop.plant_arrivals import load_plant_machines
from linenloop.plant_sim import DEFAULT_CYCLE_MINUTES
from linenloop.sim_core import bps_of, ceil_div

# Sensitivity factors: -30% .. +50% in 10-point steps, in bps of base.
SENSITIVITY_BPS: tuple[int, ...] = (7000, 8000, 9000, 10000, 11000, 12000, 13000, 14000, 15000)


@dataclass(frozen=True)
class FleetSpec:
    """One representative machine type and how many of them run."""

    capacity_grams: int
    cycle_minutes: int
    shift_minutes: int
    machines: int


def _check_demand(demand_grams_per_day: int) -> int:
    return v.require_int(demand_grams_per_day, "demand grams per day", 0, 10**12)


def machine_throughput_grams(capacity_grams: int, cycle_minutes: int, shift_minutes: int) -> int:
    """Whole cycles per shift times load size: sellable grams per day."""
    v.require_int(capacity_grams, "capacity grams", 1, 100000000)
    v.require_int(cycle_minutes, "cycle minutes", 1, 1440)
    v.require_int(shift_minutes, "shift minutes", 1, 1440)
    return (shift_minutes // cycle_minutes) * capacity_grams


def programme_cycles(
    demand_by_program: dict[str, int],
    capacity_grams: int,
    cycle_minutes: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Cycles and machine-minutes needed per programme, summed.

    Each programme rounds up to whole cycles independently: 0.4 of a
    delicate cycle plus 0.4 of a thermal cycle is two cycles, not 0.8.
    """
    v.require_int(capacity_grams, "capacity grams", 1, 100000000)
    table = dict(DEFAULT_CYCLE_MINUTES)
    for program, minutes in (cycle_minutes or {}).items():
        v.require_choice(program, WASH_PROGRAMS, "wash program")
        table[program] = v.require_int(minutes, "cycle minutes", 1, 1440)
    rows: list[dict[str, Any]] = []
    total_demand = 0
    total_cycles = 0
    total_minutes = 0
    for program in sorted(demand_by_program):
        v.require_choice(program, WASH_PROGRAMS, "wash program")
        demand = _check_demand(demand_by_program[program])
        cycles = ceil_div(demand, capacity_grams) if demand else 0
        minutes = cycles * table[program]
        rows.append(
            {
                "program": program,
                "demand_grams_per_day": demand,
                "cycle_minutes": table[program],
                "cycles_per_day": cycles,
                "machine_minutes_per_day": minutes,
            }
        )
        total_demand += demand
        total_cycles += cycles
        total_minutes += minutes
    return {
        "programmes": rows,
        "demand_grams_per_day": total_demand,
        "cycles_per_day": total_cycles,
        "machine_minutes_per_day": total_minutes,
        "weighted_cycle_minutes_milli": (
            total_minutes * 1000 // total_cycles if total_cycles else None
        ),
    }


def capacity_analysis(
    demand_grams_per_day: int,
    fleet: FleetSpec,
    *,
    target_utilisation_bps: int = 8500,
    machine_daily_cost_cents: int = 0,
) -> dict[str, Any]:
    """Required fleet and headroom for one demand level.

    ``required_machines`` sizes the fleet so demand fits at or below
    the target utilisation, not at a theoretical 100%: a plant planned
    at 100% has no room for a breakdown, a late van, or a heavy Monday.
    """
    demand = _check_demand(demand_grams_per_day)
    v.require_int(fleet.machines, "fleet.machines", 0, 100000)
    v.require_int(target_utilisation_bps, "target utilisation bps", 1, 10000)
    v.require_int(machine_daily_cost_cents, "machine daily cost", minimum=0)
    per_machine = machine_throughput_grams(
        fleet.capacity_grams, fleet.cycle_minutes, fleet.shift_minutes
    )
    if per_machine == 0:
        raise ValidationError("shift is shorter than one cycle; a machine completes nothing")
    cycles = ceil_div(demand, fleet.capacity_grams) if demand else 0
    needed_minutes = cycles * fleet.cycle_minutes
    usable_minutes = fleet.shift_minutes * target_utilisation_bps // 10000
    if usable_minutes == 0:
        raise ValidationError("target utilisation leaves no usable shift minutes")
    required = ceil_div(needed_minutes, usable_minutes) if needed_minutes else 0
    throughput = fleet.machines * per_machine
    unmet = max(0, demand - throughput)
    return {
        "demand_grams_per_day": demand,
        "capacity_grams": fleet.capacity_grams,
        "cycle_minutes": fleet.cycle_minutes,
        "shift_minutes": fleet.shift_minutes,
        "machines": fleet.machines,
        "cycles_per_day": cycles,
        "machine_minutes_needed": needed_minutes,
        "throughput_grams_per_day": throughput,
        "throughput_per_machine_grams": per_machine,
        "utilisation_bps": bps_of(demand, throughput) if throughput else None,
        "headroom_grams_per_day": throughput - demand,
        "unmet_grams_per_day": unmet,
        "unmet_bps": bps_of(unmet, demand) if demand else 0,
        "required_machines": required,
        "additional_machines_needed": max(0, required - fleet.machines),
        "target_utilisation_bps": target_utilisation_bps,
        "fleet_daily_cost_cents": fleet.machines * machine_daily_cost_cents,
    }


def break_even_demand_grams(
    throughput_grams_per_day: int,
    machine_daily_cost_cents: int,
    outsource_cents_per_kg: int,
) -> int | None:
    """Demand where outsourcing the overflow costs one more machine.

    Below this demand, paying per kilogram for the overflow is cheaper
    than carrying another machine; above it, the machine wins. Returns
    None when outsourcing is free (the machine never wins on cost).
    """
    v.require_int(throughput_grams_per_day, "throughput grams", minimum=0)
    v.require_int(machine_daily_cost_cents, "machine daily cost", minimum=0)
    v.require_int(outsource_cents_per_kg, "outsource cents per kg", minimum=0)
    if outsource_cents_per_kg == 0:
        return None
    overflow_grams = ceil_div(machine_daily_cost_cents * 1000, outsource_cents_per_kg)
    return throughput_grams_per_day + overflow_grams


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
