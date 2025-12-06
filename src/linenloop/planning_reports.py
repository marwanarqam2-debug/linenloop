"""Planning reports over simulation runs and recent actuals.

Simulations answer "what if"; these reports anchor them to "what is":
delivered kilograms against stated plant capacity, washed kilograms
by week against the same capacity, and the machines that keep showing
up as bottlenecks across stored runs. Capacity denominators come from
``plants.daily_capacity_grams`` as recorded -- a plant that never
stated a capacity reports ``utilisation_bps: None`` rather than a
fabricated denominator.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from linenloop import validation as v
from linenloop.capacity_variants import capacity_for_plant
from linenloop.db import Database
from linenloop.sim_stats import bps_of

# Utilisation at or above this is "tight": no room for a breakdown day.
TIGHT_BPS = 9000


def _headroom_status(utilisation_bps: int | None) -> str:
    if utilisation_bps is None:
        return "unknown"
    if utilisation_bps > 10000:
        return "over"
    if utilisation_bps >= TIGHT_BPS:
        return "tight"
    return "ok"


def capacity_headroom(db: Database, period_start: str, period_end: str) -> list[dict[str, Any]]:
    """Recent delivered kg per plant against stated daily capacity.

    Delivered (clean, out the door) weight is the demand the plant
    actually served; the plant is the delivery's plant, falling back
    to the contract's. Averages divide by calendar days in the period,
    weekends included, because capacity is stated per day.
    """
    start, end = v.parse_period(period_start, period_end)
    days = (end - start).days + 1
    plants = db.query(
        "SELECT id, code, name, daily_capacity_grams, status FROM plants"
        " WHERE status != 'closed' ORDER BY code"
    )
    delivered = db.query(
        "SELECT COALESCE(d.plant_id, c.plant_id) AS plant_id,"
        " COALESCE(SUM(dl.quantity_actual * i.weight_grams), 0) AS grams,"
        " COUNT(DISTINCT d.id) AS deliveries"
        " FROM deliveries d"
        " JOIN contracts c ON c.id = d.contract_id"
        " JOIN delivery_lines dl ON dl.delivery_id = d.id AND dl.kind = 'deliver'"
        " JOIN items i ON i.id = dl.item_id"
        " WHERE d.status = 'delivered' AND d.scheduled_on BETWEEN ? AND ?"
        " GROUP BY COALESCE(d.plant_id, c.plant_id)",
        (start.isoformat(), end.isoformat()),
    )
    by_plant = {int(row["plant_id"]): row for row in delivered if row["plant_id"] is not None}
    machine_counts = {
        int(row["plant_id"]): int(row["n"])
        for row in db.query(
            "SELECT plant_id, COUNT(*) AS n FROM machines WHERE status = 'active' GROUP BY plant_id"
        )
    }
    rows: list[dict[str, Any]] = []
    for plant in plants:
        plant_id = int(plant["id"])
        actual = by_plant.get(plant_id)
        grams = int(actual["grams"]) if actual else 0
        capacity = int(plant["daily_capacity_grams"])
        daily_average = grams // days
        utilisation = bps_of(daily_average, capacity) if capacity else None
        rows.append(
            {
                "plant_code": plant["code"],
                "plant_name": plant["name"],
                "status": plant["status"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "days": days,
                "delivered_grams": grams,
                "deliveries": int(actual["deliveries"]) if actual else 0,
                "daily_average_grams": daily_average,
                "daily_capacity_grams": capacity,
                "headroom_grams_per_day": capacity - daily_average if capacity else None,
                "utilisation_bps": utilisation,
                "headroom_status": _headroom_status(utilisation),
                "active_machines": machine_counts.get(plant_id, 0),
            }
        )
    unassigned = next((row for row in delivered if row["plant_id"] is None), None)
    if unassigned and int(unassigned["grams"]):
        rows.append(
            {
                "plant_code": "-",
                "plant_name": "unassigned",
                "status": "",
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "days": days,
                "delivered_grams": int(unassigned["grams"]),
                "deliveries": int(unassigned["deliveries"]),
                "daily_average_grams": int(unassigned["grams"]) // days,
                "daily_capacity_grams": 0,
                "headroom_grams_per_day": None,
                "utilisation_bps": None,
                "headroom_status": "unknown",
                "active_machines": 0,
            }
        )
    return rows


def utilisation_trend(
    db: Database,
    period_start: str,
    period_end: str,
    plant_code: str | None = None,
) -> list[dict[str, Any]]:
    """Washed kg by ISO week against seven days of stated capacity.

    Only finished batches count, at their finish date; a batch still
    washing at period end belongs to the week it completes, which is
    when its kilograms become sellable output.
    """
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT COALESCE(p.code, '-') AS plant_code,"
        " substr(b.finished_at, 1, 10) AS finished_on,"
        " COALESCE(p.daily_capacity_grams, 0) AS daily_capacity_grams,"
        " COUNT(DISTINCT b.id) AS batches,"
        " COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS load_grams"
        " FROM wash_batches b"
        " LEFT JOIN plants p ON p.id = b.plant_id"
        " LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
        " LEFT JOIN items i ON i.id = wl.item_id"
        " WHERE b.status = 'done' AND substr(b.finished_at, 1, 10) BETWEEN ? AND ?"
        "   AND (? IS NULL OR p.code = ?)"
        " GROUP BY p.code, substr(b.finished_at, 1, 10)"
        " ORDER BY plant_code, finished_on",
        (start.isoformat(), end.isoformat(), plant_code, plant_code),
    )
    weeks: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        finished = v.parse_date(str(row["finished_on"]))
        week_start = finished - timedelta(days=finished.weekday())
        key = (str(row["plant_code"]), week_start.isoformat())
        entry = weeks.setdefault(
            key,
            {
                "plant_code": key[0],
                "week_start": key[1],
                "batches": 0,
                "load_grams": 0,
                "daily_capacity_grams": int(row["daily_capacity_grams"]),
            },
        )
        entry["batches"] += int(row["batches"])
        entry["load_grams"] += int(row["load_grams"])
    result: list[dict[str, Any]] = []
    for key in sorted(weeks):
        entry = weeks[key]
        weekly_capacity = int(entry["daily_capacity_grams"]) * 7
        entry["weekly_capacity_grams"] = weekly_capacity
        entry["utilisation_bps"] = (
            bps_of(int(entry["load_grams"]), weekly_capacity) if weekly_capacity else None
        )
        entry["average_load_grams"] = (
            int(entry["load_grams"]) // int(entry["batches"]) if entry["batches"] else 0
        )
        result.append(entry)
    return result


def bottleneck_ranking(db: Database, limit: int = 20) -> list[dict[str, Any]]:
    """Machines ranked by utilisation across stored plant-sim runs.

    A machine that is the bottleneck once may be noise; one that tops
    every run is the capital case. Both the mean utilisation and the
    count of runs where it was *the* bottleneck are reported.
    """
    v.require_int(limit, "limit", 1, 1000)
    runs = db.query("SELECT summary_json FROM sim_runs WHERE status = 'done' ORDER BY id")
    aggregate: dict[str, dict[str, int]] = {}
    for run in runs:
        summary = json.loads(str(run["summary_json"]))
        if not isinstance(summary, dict) or "machines" not in summary:
            continue
        bottleneck = summary.get("bottleneck_machine")
        for machine in summary["machines"]:
            if not isinstance(machine, dict) or machine.get("utilisation_bps") is None:
                continue
            code = str(machine["machine"])
            entry = aggregate.setdefault(
                code,
                {
                    "runs": 0,
                    "utilisation_total": 0,
                    "max_utilisation": 0,
                    "bottleneck_runs": 0,
                    "overrun_minutes": 0,
                },
            )
            utilisation = int(machine["utilisation_bps"])
            entry["runs"] += 1
            entry["utilisation_total"] += utilisation
            entry["max_utilisation"] = max(entry["max_utilisation"], utilisation)
            entry["overrun_minutes"] += int(machine.get("overrun_minutes", 0))
            if bottleneck == code:
                entry["bottleneck_runs"] += 1
    rows: list[dict[str, Any]] = [
        {
            "machine": code,
            "runs": entry["runs"],
            "mean_utilisation_bps": entry["utilisation_total"] // entry["runs"],
            "max_utilisation_bps": entry["max_utilisation"],
            "bottleneck_runs": entry["bottleneck_runs"],
            "overrun_minutes": entry["overrun_minutes"],
        }
        for code, entry in aggregate.items()
    ]
    rows.sort(
        key=lambda r: (
            -int(r["bottleneck_runs"]),
            -int(r["mean_utilisation_bps"]),
            str(r["machine"]),
        )
    )
    return rows[:limit]


def scenario_comparison(db: Database, limit: int = 50) -> list[dict[str, Any]]:
    """Latest run per scenario, with its headline metrics side by side.

    Headline keys are picked per kind (throughput/late for plant,
    recommendation/unmet for capacity, NPV/margin for profitability,
    p90 for Monte Carlo) so unlike quantities are never forced into
    one column pretending to be comparable.
    """
    v.require_int(limit, "limit", 1, 1000)
    scenarios = db.query(
        "SELECT id, code, name, kind, seed, status FROM sim_scenarios ORDER BY code LIMIT ?",
        (limit,),
    )
    headline_keys = {
        "plant": (
            "throughput_milli_kg_per_day",
            "late_jobs",
            "jobs_unfinished",
            "bottleneck_machine",
        ),
        "capacity": ("recommendation", "break_even_demand_grams"),
        "profitability": ("npv_cents", "margin_bps", "payback_month", "total_profit_cents"),
        "montecarlo": ("mean_milli", "p90", "p95", "value_at_risk_95"),
    }
    rows: list[dict[str, Any]] = []
    for scenario in scenarios:
        run = db.query_one(
            "SELECT code, seed, status, summary_json, finished_at FROM sim_runs"
            " WHERE scenario_id = ? ORDER BY id DESC LIMIT 1",
            (scenario["id"],),
        )
        entry: dict[str, Any] = {
            "scenario_code": scenario["code"],
            "name": scenario["name"],
            "kind": scenario["kind"],
            "status": scenario["status"],
            "seed": scenario["seed"],
            "latest_run": run["code"] if run else None,
            "latest_run_status": run["status"] if run else None,
            "latest_run_seed": run["seed"] if run else None,
            "headline": {},
        }
        if run and run["status"] == "done":
            summary = json.loads(str(run["summary_json"]))
            if isinstance(summary, dict):
                entry["headline"] = {
                    key: summary.get(key) for key in headline_keys.get(str(scenario["kind"]), ())
                }
                if scenario["kind"] == "capacity":
                    base = summary.get("base")
                    if isinstance(base, dict):
                        entry["headline"]["unmet_grams_per_day"] = base.get("unmet_grams_per_day")
                        entry["headline"]["utilisation_bps"] = base.get("utilisation_bps")
        rows.append(entry)
    return rows


def whatif_summary(
    db: Database,
    plant_code: str,
    demand_grams_per_day: int,
    program: str = "standard",
    *,
    machine_monthly_cost_cents: int = 0,
    outsource_cents_per_kg: int = 0,
    max_unmet_bps: int = 0,
) -> dict[str, Any]:
    """The recommended variant plus the sensitivity extremes, condensed."""
    result = capacity_for_plant(
        db,
        plant_code,
        demand_grams_per_day,
        program,
        machine_monthly_cost_cents=machine_monthly_cost_cents,
        outsource_cents_per_kg=outsource_cents_per_kg,
        max_unmet_bps=max_unmet_bps,
    )
    variants = list(result["variants"])
    sensitivity = list(result["sensitivity"])
    return {
        "plant_code": plant_code,
        "program": program,
        "demand_grams_per_day": demand_grams_per_day,
        "fleet_machines": result["fleet_machines"],
        "exact_fleet_throughput_grams_per_day": result["exact_fleet_throughput_grams_per_day"],
        "base_utilisation_bps": result["base"]["utilisation_bps"],
        "base_unmet_grams_per_day": result["base"]["unmet_grams_per_day"],
        "recommendation": result["recommendation"],
        "recommended_variant": variants[0] if variants else None,
        "break_even_demand_grams": result["break_even_demand_grams"],
        "sensitivity_low": sensitivity[0] if sensitivity else None,
        "sensitivity_high": sensitivity[-1] if sensitivity else None,
    }


def planning_overview(db: Database, period_start: str, period_end: str) -> dict[str, Any]:
    """Headroom, bottlenecks and scenario state in one planning view."""
    headroom = capacity_headroom(db, period_start, period_end)
    return {
        "period_start": period_start,
        "period_end": period_end,
        "headroom": headroom,
        "plants_over_capacity": [
            row["plant_code"] for row in headroom if row["headroom_status"] == "over"
        ],
        "plants_tight": [
            row["plant_code"] for row in headroom if row["headroom_status"] == "tight"
        ],
        "bottlenecks": bottleneck_ranking(db, limit=5),
        "scenarios": scenario_comparison(db),
    }
