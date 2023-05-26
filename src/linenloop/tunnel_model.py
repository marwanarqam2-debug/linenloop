"""Tunnel (continuous batch) washer model: pure throughput arithmetic.

A tunnel washer is not a big washer-extractor. Batches sit one per
compartment and every compartment advances together on a fixed
transfer interval, so throughput is set by the interval and the batch
weight -- ``batch_grams * 3600 / transfer_seconds`` -- while the time
any one batch spends inside is ``compartments * transfer_seconds``.
"""

from __future__ import annotations

from dataclasses import dataclass

from linenloop.db import Row
from linenloop.errors import ValidationError
from linenloop.production_common import bps_of, ceil_div, div_round
from linenloop.validation import require_choice, require_int, require_text

COMPARTMENT_KINDS = (
    "load",
    "prewash",
    "mainwash",
    "rinse",
    "neutralise",
    "extract",
    "unload",
    "other",
)
COMPARTMENT_STATUSES = ("active", "bypassed", "blocked")
MAX_COMPARTMENTS = 40
MAX_PROGRESSION_BATCHES = 1000


@dataclass(frozen=True)
class CompartmentSpec:
    position: int
    name: str
    kind: str
    min_dwell_seconds: int
    capacity_grams: int
    status: str = "active"


@dataclass(frozen=True)
class TunnelSpec:
    code: str
    transfer_seconds: int
    batch_capacity_grams: int
    compartments: tuple[CompartmentSpec, ...]

    @property
    def active(self) -> tuple[CompartmentSpec, ...]:
        return tuple(c for c in self.compartments if c.status == "active")

    @property
    def blocked(self) -> tuple[CompartmentSpec, ...]:
        return tuple(c for c in self.compartments if c.status == "blocked")


def validate_tunnel(spec: TunnelSpec) -> TunnelSpec:
    """Structural checks every tunnel calculation relies on."""
    require_int(spec.transfer_seconds, "transfer seconds", 5, 3600)
    require_int(spec.batch_capacity_grams, "batch capacity grams", 1, 100000000)
    if not spec.compartments:
        raise ValidationError(f"tunnel {spec.code} has no compartments")
    if len(spec.compartments) > MAX_COMPARTMENTS:
        raise ValidationError(f"tunnel {spec.code} has more than {MAX_COMPARTMENTS} compartments")
    positions = [c.position for c in spec.compartments]
    if positions != list(range(1, len(positions) + 1)):
        raise ValidationError(
            f"tunnel {spec.code} compartment positions must run 1..{len(positions)}"
            f" without gaps: {positions}"
        )
    for compartment in spec.compartments:
        require_text(compartment.name, "compartment name", 100)
        require_choice(compartment.kind, COMPARTMENT_KINDS, "compartment kind")
        require_choice(compartment.status, COMPARTMENT_STATUSES, "compartment status")
        require_int(compartment.min_dwell_seconds, "minimum dwell seconds", 0, 7200)
        require_int(compartment.capacity_grams, "compartment capacity grams", 1, 100000000)
    if not spec.active:
        raise ValidationError(f"tunnel {spec.code} has no active compartment")
    return spec


def _bottleneck(spec: TunnelSpec) -> CompartmentSpec:
    """Active compartment with the longest dwell (lowest position wins ties)."""
    return max(spec.active, key=lambda c: (c.min_dwell_seconds, -c.position))


def _limiting(spec: TunnelSpec) -> CompartmentSpec:
    """Active compartment with the smallest gram capacity."""
    return min(spec.active, key=lambda c: (c.capacity_grams, c.position))


def capacity_report(
    spec: TunnelSpec, batch_grams: int | None = None, shift_minutes: int = 480
) -> Row:
    """Throughput, bottleneck and feasibility at the configured interval."""
    validate_tunnel(spec)
    require_int(shift_minutes, "shift minutes", 1, 10080)
    if batch_grams is not None:
        require_int(batch_grams, "batch grams", 1, 100000000)
    bottleneck = _bottleneck(spec)
    limiting = _limiting(spec)
    effective_capacity = min(spec.batch_capacity_grams, limiting.capacity_grams)
    effective_transfer = max(spec.transfer_seconds, bottleneck.min_dwell_seconds)
    load = batch_grams if batch_grams is not None else effective_capacity
    reasons: list[str] = []
    if spec.blocked:
        reasons.append(
            "blocked compartment(s): " + ", ".join(str(c.position) for c in spec.blocked)
        )
    if spec.transfer_seconds < bottleneck.min_dwell_seconds:
        reasons.append(
            f"transfer {spec.transfer_seconds}s is faster than compartment"
            f" {bottleneck.position} ({bottleneck.name}) dwell"
            f" {bottleneck.min_dwell_seconds}s"
        )
    if load > effective_capacity:
        reasons.append(f"batch {load}g exceeds effective capacity {effective_capacity}g")
    active = spec.active
    return {
        "code": spec.code,
        "compartments": len(spec.compartments),
        "active_compartments": len(active),
        "bypassed_compartments": len(spec.compartments) - len(active) - len(spec.blocked),
        "blocked_compartments": len(spec.blocked),
        "configured_transfer_seconds": spec.transfer_seconds,
        "effective_transfer_seconds": effective_transfer,
        "bottleneck_position": bottleneck.position,
        "bottleneck_name": bottleneck.name,
        "bottleneck_kind": bottleneck.kind,
        "bottleneck_dwell_seconds": bottleneck.min_dwell_seconds,
        "dwell_headroom_seconds": spec.transfer_seconds - bottleneck.min_dwell_seconds,
        "batch_capacity_grams": spec.batch_capacity_grams,
        "effective_capacity_grams": effective_capacity,
        "limiting_position": limiting.position,
        "limiting_name": limiting.name,
        "batch_grams": load,
        "load_utilisation_bps": bps_of(load, effective_capacity),
        "batches_per_hour_milli": div_round(3600 * 1000, effective_transfer),
        "throughput_grams_per_hour": load * 3600 // effective_transfer,
        "shift_minutes": shift_minutes,
        "shift_throughput_grams": load * shift_minutes * 60 // effective_transfer,
        "cycle_seconds": len(active) * effective_transfer,
        "wip_batches": len(active),
        "wip_grams": len(active) * load,
        "feasible": not reasons,
        "infeasible_reasons": reasons,
    }


def progression(spec: TunnelSpec, batch_count: int, batch_grams: int | None = None) -> list[Row]:
    """Per-batch journey: entry, exit and the compartment path taken."""
    report = capacity_report(spec, batch_grams)
    require_int(batch_count, "batch count", 1, MAX_PROGRESSION_BATCHES)
    transfer = int(report["effective_transfer_seconds"])
    active = spec.active
    rows: list[Row] = []
    for index in range(1, batch_count + 1):
        entry = (index - 1) * transfer
        path = ",".join(
            f"{c.position}@{entry + step * transfer}-{entry + (step + 1) * transfer}"
            for step, c in enumerate(active)
        )
        rows.append(
            {
                "batch_index": index,
                "entry_offset_seconds": entry,
                "exit_offset_seconds": entry + len(active) * transfer,
                "compartments_visited": len(active),
                "path": path,
            }
        )
    return rows


def occupancy(spec: TunnelSpec, ticks: int) -> list[Row]:
    """Which batch sits in which compartment at each transfer tick."""
    validate_tunnel(spec)
    require_int(ticks, "ticks", 1, MAX_PROGRESSION_BATCHES)
    transfer = max(spec.transfer_seconds, _bottleneck(spec).min_dwell_seconds)
    active = spec.active
    rows: list[Row] = []
    for tick in range(ticks):
        occupants = []
        for step, compartment in enumerate(active):
            batch = tick - step + 1
            occupants.append(f"{compartment.position}:{'B' + str(batch) if batch >= 1 else '-'}")
        rows.append(
            {
                "tick": tick,
                "offset_seconds": tick * transfer,
                "occupants": ",".join(occupants),
                "batches_in_tunnel": min(tick + 1, len(active)),
                "batches_exited": max(0, tick - len(active) + 1),
            }
        )
    return rows


def what_if(
    spec: TunnelSpec,
    transfer_seconds: tuple[int, ...],
    batch_grams: tuple[int, ...],
    shift_minutes: int = 480,
) -> list[Row]:
    """Throughput grid over transfer interval x load size."""
    validate_tunnel(spec)
    require_int(shift_minutes, "shift minutes", 1, 10080)
    if not transfer_seconds or not batch_grams:
        raise ValidationError("what-if needs at least one transfer time and one load size")
    bottleneck = _bottleneck(spec)
    effective_capacity = min(spec.batch_capacity_grams, _limiting(spec).capacity_grams)
    rows: list[Row] = []
    for transfer in transfer_seconds:
        require_int(transfer, "transfer seconds", 5, 3600)
        for load in batch_grams:
            require_int(load, "batch grams", 1, 100000000)
            reasons = []
            if spec.blocked:
                reasons.append("blocked compartment")
            if transfer < bottleneck.min_dwell_seconds:
                reasons.append(f"below bottleneck dwell {bottleneck.min_dwell_seconds}s")
            if load > effective_capacity:
                reasons.append(f"above effective capacity {effective_capacity}g")
            rows.append(
                {
                    "transfer_seconds": transfer,
                    "batch_grams": load,
                    "batches_per_hour_milli": div_round(3600 * 1000, transfer),
                    "throughput_grams_per_hour": load * 3600 // transfer,
                    "shift_throughput_grams": load * shift_minutes * 60 // transfer,
                    "load_utilisation_bps": bps_of(load, effective_capacity),
                    "feasible": not reasons,
                    "infeasible_reasons": reasons,
                    "is_best": False,
                }
            )
    feasible = [row for row in rows if row["feasible"]]
    if feasible:
        best = max(
            feasible,
            key=lambda r: (
                int(r["throughput_grams_per_hour"]),
                int(r["transfer_seconds"]),
            ),
        )
        best["is_best"] = True
    rows.sort(
        key=lambda r: (
            not bool(r["feasible"]),
            -int(r["throughput_grams_per_hour"]),
            int(r["transfer_seconds"]),
        )
    )
    return rows


def required_transfer(
    spec: TunnelSpec, target_grams_per_hour: int, batch_grams: int | None = None
) -> Row:
    """Slowest interval that still hits a throughput target, and its cost."""
    validate_tunnel(spec)
    require_int(target_grams_per_hour, "target grams per hour", 1, 1000000000)
    report = capacity_report(spec, batch_grams)
    load = int(report["batch_grams"])
    bottleneck_dwell = int(report["bottleneck_dwell_seconds"])
    slowest = load * 3600 // target_grams_per_hour
    return {
        "code": spec.code,
        "target_grams_per_hour": target_grams_per_hour,
        "batch_grams": load,
        "max_transfer_seconds": slowest,
        "bottleneck_dwell_seconds": bottleneck_dwell,
        "feasible": slowest >= max(bottleneck_dwell, 5) and not spec.blocked,
        "batches_per_hour_needed_milli": ceil_div(target_grams_per_hour * 1000, load),
        "max_throughput_grams_per_hour": int(report["throughput_grams_per_hour"])
        if batch_grams is not None
        else load * 3600 // max(spec.transfer_seconds, bottleneck_dwell),
    }
