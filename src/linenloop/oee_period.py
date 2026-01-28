"""OEE period aggregation across runs."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.errors import ValidationError
from linenloop.oee_loss_reports import loss_minutes_by_category, pareto_rows, period_window
from linenloop.oee_reports import RUN_SELECT, compute_run, synthetic_entry
from linenloop.plants import get_plant
from linenloop.production_common import bps_of, div_round


def period_report(
    db: Database,
    period_start: str,
    period_end: str,
    plant_code: str | None = None,
    include_maintenance: bool = False,
) -> Row:
    """Per-machine OEE over a period, weighted by planned production."""
    start_day = v.parse_date(period_start, "period start")
    end_day = v.parse_date(period_end, "period end")
    if end_day < start_day:
        raise ValidationError("period end must not be before period start")
    if plant_code is not None:
        get_plant(db, plant_code)
    runs = db.query(
        RUN_SELECT + " WHERE date(r.period_start) BETWEEN ? AND ? AND r.status != 'cancelled'"
        " AND (? IS NULL OR p.code = ?) ORDER BY m.code, r.period_start",
        (start_day.isoformat(), end_day.isoformat(), plant_code, plant_code),
    )
    by_machine: dict[str, dict[str, int]] = {}
    for run in runs:
        computed = compute_run(db, str(run["code"]), include_maintenance)
        bucket = by_machine.setdefault(
            str(run["machine_code"]),
            {
                "runs": 0,
                "planned_production_minutes": 0,
                "operating_minutes": 0,
                "ideal_milli": 0,
                "total_pieces": 0,
                "good_pieces": 0,
                "unplanned_stop_minutes": 0,
            },
        )
        bucket["runs"] += 1
        bucket["planned_production_minutes"] += int(computed["planned_production_minutes"])
        bucket["operating_minutes"] += int(computed["operating_minutes"])
        bucket["ideal_milli"] += int(run["ideal_cycle_milli_minutes"]) * int(run["total_pieces"])
        bucket["total_pieces"] += int(run["total_pieces"])
        bucket["good_pieces"] += int(run["good_pieces"])
        bucket["unplanned_stop_minutes"] += int(computed["unplanned_stop_minutes"])

    def summarise(bucket: dict[str, int]) -> Row:
        availability = bps_of(bucket["operating_minutes"], bucket["planned_production_minutes"])
        performance = bps_of(bucket["ideal_milli"], bucket["operating_minutes"] * 1000)
        quality = bps_of(bucket["good_pieces"], bucket["total_pieces"])
        return {
            **bucket,
            "availability_bps": availability,
            "performance_bps": performance,
            "quality_bps": quality,
            "oee_bps": div_round(availability * min(performance, 10000) * quality, 10000 * 10000),
        }

    machines = [
        {"machine_code": code, **summarise(bucket)} for code, bucket in sorted(by_machine.items())
    ]
    machines.sort(key=lambda row: int(row["oee_bps"]))
    total_bucket: dict[str, int] = {}
    for bucket in by_machine.values():
        for key, value in bucket.items():
            total_bucket[key] = total_bucket.get(key, 0) + value
    return {
        "period_start": start_day.isoformat(),
        "period_end": end_day.isoformat(),
        "plant_code": plant_code or "",
        "include_maintenance": include_maintenance,
        "machines": machines,
        "total": summarise(total_bucket) if total_bucket else None,
        "worst_machine": machines[0]["machine_code"] if machines else None,
    }


def period_pareto(
    db: Database,
    period_start: str,
    period_end: str,
    plant_code: str | None = None,
    machine_code: str | None = None,
    include_maintenance: bool = False,
) -> list[Row]:
    """Loss Pareto including computed performance/quality losses."""
    window_start, window_end = period_window(period_start, period_end)
    entries = [
        e
        for e in loss_minutes_by_category(
            db, window_start, window_end, machine_code, plant_code, include_maintenance
        )
        if not e["is_planned"]
    ]
    runs = db.query(
        RUN_SELECT + " WHERE date(r.period_start) BETWEEN ? AND ? AND r.status != 'cancelled'"
        " AND (? IS NULL OR p.code = ?) AND (? IS NULL OR m.code = ?)",
        (period_start, period_end, plant_code, plant_code, machine_code, machine_code),
    )
    performance_milli = quality_milli = 0
    for run in runs:
        computed = compute_run(db, str(run["code"]), include_maintenance)
        performance_milli += int(computed["performance_loss_milli_minutes"])
        quality_milli += int(computed["quality_loss_milli_minutes"])
    for code, kind, milli in (
        ("performance_loss", "performance", performance_milli),
        ("quality_loss", "quality", quality_milli),
    ):
        if milli > 0:
            entries.append(synthetic_entry(code, kind, milli))
    return pareto_rows(entries)
