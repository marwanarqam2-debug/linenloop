"""Shared plumbing for the flow round (operations II).

Capacities are exact integers: grams/hour and pieces/hour scaled
by operating minutes and efficiency basis points, floored once at
the final division. Ratios are basis points, money integer cents,
transport priced per tonne rounded once per row, queue waits exact
rationals in milli-minutes per tonne. Integer splits are
largest-remainder with deterministic tie-breaks (remainder, weight,
position; callers pass code order), so identical inputs ledger
identical allocations.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from fractions import Fraction
from typing import Any

from linenloop.arithmetic import BPS_WHOLE, ceil_div, ratio_bps, round_div, round_fraction
from linenloop.db import Database, Row
from linenloop.errors import ValidationError
from linenloop.records import (
    audit_row,
    child_inserter,
    create_coded,
    fetch_coded_row,
    list_select,
    require_second_person,
    stamp,
)
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CHILD_TABLES",
    "audit",
    "capacity_over_period",
    "create_row",
    "fetch_coded",
    "insert_child_row",
    "largest_remainder",
    "list_rows",
    "queue_wait_milli_minutes",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "require_second_person",
    "round_div",
    "stamp",
    "transport_cents",
    "utilisation_bps",
]

CHILD_TABLES = frozenset(
    {
        "flow_links",
        "flow_demand_lines",
        "flow_allocations",
        "flow_bottleneck_lines",
        "flow_toc_steps",
        "flow_constraint_history",
        "flow_scenario_lines",
    }
)
MAX_CENTS = 10**12
# A node with demand but no capacity is not 100% utilised, it is
# unbounded; the sentinel keeps ranking and health checks total.
UNBOUNDED_UTILISATION_BPS = 1_000_000

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker(0, 10**12)
require_bps = bps_checker(BPS_WHOLE)


def capacity_over_period(
    per_hour: int, operating_minutes_per_day: int, days: int, efficiency_bps: int
) -> int:
    """Exact period capacity, floored once at the final division."""
    numerator = per_hour * operating_minutes_per_day * days * efficiency_bps
    return numerator // (60 * BPS_WHOLE)


def utilisation_bps(load: int, capacity: int) -> int:
    """Load over capacity in bps; demand on no capacity is unbounded."""
    if capacity <= 0:
        return UNBOUNDED_UTILISATION_BPS if load > 0 else 0
    return ratio_bps(load, capacity)


def transport_cents(grams: int, cents_per_tonne: int) -> int:
    """Transport price for ``grams`` at a per-tonne rate, rounded once."""
    return round_div(grams * cents_per_tonne, 1_000_000)


def largest_remainder(total: int, weights: Sequence[int]) -> list[int]:
    """Split ``total`` proportionally to ``weights``, exactly.

    Floors first, then the leftover units go one each to the
    largest fractional remainders; ties break to the larger weight,
    then to the earlier position. Callers order candidates by code,
    so ties are deterministic across runs and machines. The result
    always sums to ``total``; a positive total over all-zero weights
    is refused rather than silently dropped.
    """
    if total < 0 or any(weight < 0 for weight in weights):
        raise ValidationError("largest-remainder split needs non-negative inputs")
    weight_sum = sum(weights)
    if total == 0:
        return [0] * len(weights)
    if weight_sum <= 0:
        raise ValidationError("cannot split a positive total over zero weights")
    shares = [total * weight // weight_sum for weight in weights]
    remainders = [
        Fraction(total * weight, weight_sum) - share
        for weight, share in zip(weights, shares, strict=True)
    ]
    leftover = total - sum(shares)
    order = sorted(range(len(weights)), key=lambda i: (-remainders[i], -weights[i], i))
    for index in order[:leftover]:
        shares[index] += 1
    return shares


def queue_wait_milli_minutes(
    demand_grams: int, capacity_grams: int, capacity_grams_per_hour: int
) -> int:
    """Mean queue wait in milli-minutes per tonne, exact rational.

    Below saturation this is the M/M/1 factor ``rho / (1 - rho)``
    times the minutes one tonne spends in service; at or above
    saturation the queue is the period backlog and the wait is its
    clearance time at the node's hourly rate. No float ever enters:
    ``rho`` is a :class:`Fraction` and rounding happens once.
    """
    if demand_grams <= 0:
        return 0
    if capacity_grams <= 0 or capacity_grams_per_hour <= 0:
        raise ValidationError("queue wait needs a positive capacity")
    service_milli = Fraction(60_000 * 1_000_000, capacity_grams_per_hour)
    if demand_grams >= capacity_grams:
        backlog = demand_grams - capacity_grams
        clearance = Fraction(backlog * 60_000, capacity_grams_per_hour)
        return round_fraction(clearance + service_milli)
    rho = Fraction(demand_grams, capacity_grams)
    return round_fraction(rho / (1 - rho) * service_milli)


def buffer_grams(capacity_grams_per_hour: int, minutes: int) -> int:
    """Stock a time buffer holds at a drum rate, rounded up.

    A buffer that floors would protect less time than its minutes
    promise, so this is the one capacity figure that ceils.
    """
    return ceil_div(capacity_grams_per_hour * minutes, 60)


def fetch_coded(db: Database, select: str, code: str, label: str) -> Row:
    return fetch_coded_row(db, select, code, label)


def create_row(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
) -> int:
    return create_coded(db, actor, table, entity, label, values, detail)


def list_rows(
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    return list_select(db, select, order_by, limit, *filters)


insert_child_row = child_inserter(CHILD_TABLES)


def audit(
    db: Database,
    actor: str,
    action: str,
    entity: str,
    row_id: int | None,
    detail: Mapping[str, Any],
) -> None:
    audit_row(db, actor, action, entity, row_id, detail)
