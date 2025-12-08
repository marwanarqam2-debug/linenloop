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

from dataclasses import dataclass
from typing import Any

from linenloop import validation as v
from linenloop.errors import ValidationError
from linenloop.items import WASH_PROGRAMS
from linenloop.plant_sim import DEFAULT_CYCLE_MINUTES
from linenloop.sim_stats import bps_of, ceil_div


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
