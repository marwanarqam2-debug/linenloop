"""OEE loss minutes, tree rollup and Pareto reporting."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.errors import ValidationError
from linenloop.oee_losses import category_tree
from linenloop.plants import get_plant
from linenloop.production_common import bps_of


def overlap_minutes(
    started: datetime,
    ended: datetime | None,
    window_start: datetime,
    window_end: datetime,
) -> int:
    """Whole minutes of ``[started, ended)`` inside the window."""
    clip_start = max(started, window_start)
    clip_end = min(ended or window_end, window_end)
    if clip_end <= clip_start:
        return 0
    return int((clip_end - clip_start).total_seconds() // 60)


def period_window(period_start: str, period_end: str) -> tuple[datetime, datetime]:
    start = v.parse_date(period_start, "period start")
    end = v.parse_date(period_end, "period end")
    if end < start:
        raise ValidationError("period end must not be before period start")
    return (
        datetime(start.year, start.month, start.day),
        datetime(end.year, end.month, end.day, 23, 59),
    )


def loss_minutes_by_category(
    db: Database,
    window_start: datetime,
    window_end: datetime,
    machine_code: str | None = None,
    plant_code: str | None = None,
    include_maintenance: bool = False,
) -> list[Row]:
    """Clipped loss minutes per category (and maintenance, if asked)."""
    if plant_code is not None:
        get_plant(db, plant_code)
    rows = db.query(
        "SELECT e.category_code, e.started_at, e.ended_at, c.kind, c.is_planned,"
        " m.code AS machine_code FROM oee_events e"
        " JOIN machines m ON m.id = e.machine_id"
        " JOIN plants p ON p.id = m.plant_id"
        " JOIN oee_loss_categories c ON c.code = e.category_code"
        " WHERE e.started_at <= ? AND (e.ended_at IS NULL OR e.ended_at >= ?)"
        " AND (? IS NULL OR m.code = ?) AND (? IS NULL OR p.code = ?)",
        (
            window_end.isoformat(timespec="minutes"),
            window_start.isoformat(timespec="minutes"),
            machine_code,
            machine_code,
            plant_code,
            plant_code,
        ),
    )
    totals: dict[str, Row] = {}
    for row in rows:
        minutes = overlap_minutes(
            v.parse_moment(str(row["started_at"])),
            v.parse_moment(str(row["ended_at"])) if row["ended_at"] else None,
            window_start,
            window_end,
        )
        if minutes <= 0:
            continue
        entry = totals.setdefault(
            str(row["category_code"]),
            {
                "category_code": row["category_code"],
                "kind": row["kind"],
                "is_planned": int(row["is_planned"]),
                "minutes": 0,
                "milli_minutes": 0,
                "events": 0,
                "source": "oee_event",
                "open_events": 0,
            },
        )
        entry["minutes"] = int(entry["minutes"]) + minutes
        entry["milli_minutes"] = int(entry["minutes"]) * 1000
        entry["events"] = int(entry["events"]) + 1
        if row["ended_at"] is None:
            entry["open_events"] = int(entry["open_events"]) + 1
    if include_maintenance:
        maintenance = db.query(
            "SELECT e.kind, e.started_at, e.ended_at FROM maintenance_events e"
            " JOIN machines m ON m.id = e.machine_id"
            " JOIN plants p ON p.id = m.plant_id"
            " WHERE e.started_at <= ? AND (e.ended_at IS NULL OR e.ended_at >= ?)"
            " AND (? IS NULL OR m.code = ?) AND (? IS NULL OR p.code = ?)",
            (
                window_end.isoformat(timespec="minutes"),
                window_start.isoformat(timespec="minutes"),
                machine_code,
                machine_code,
                plant_code,
                plant_code,
            ),
        )
        for row in maintenance:
            minutes = overlap_minutes(
                v.parse_moment(str(row["started_at"])),
                v.parse_moment(str(row["ended_at"])) if row["ended_at"] else None,
                window_start,
                window_end,
            )
            if minutes <= 0:
                continue
            planned = str(row["kind"]) in ("planned", "inspection")
            code = f"maintenance:{row['kind']}"
            entry = totals.setdefault(
                code,
                {
                    "category_code": code,
                    "kind": "planned" if planned else "availability",
                    "is_planned": 1 if planned else 0,
                    "minutes": 0,
                    "milli_minutes": 0,
                    "events": 0,
                    "source": "maintenance",
                    "open_events": 0,
                },
            )
            entry["minutes"] = int(entry["minutes"]) + minutes
            entry["milli_minutes"] = int(entry["minutes"]) * 1000
            entry["events"] = int(entry["events"]) + 1
            if row["ended_at"] is None:
                entry["open_events"] = int(entry["open_events"]) + 1
    return sorted(totals.values(), key=lambda r: -int(r["milli_minutes"]))


def loss_tree_report(
    db: Database,
    period_start: str,
    period_end: str,
    machine_code: str | None = None,
    plant_code: str | None = None,
    include_maintenance: bool = False,
) -> list[Row]:
    """Loss minutes rolled up the category tree for a period."""
    window_start, window_end = period_window(period_start, period_end)
    leaves = loss_minutes_by_category(
        db, window_start, window_end, machine_code, plant_code, include_maintenance
    )
    own = {str(row["category_code"]): int(row["minutes"]) for row in leaves}
    tree = category_tree(db)
    children: dict[str, list[str]] = {}
    for row in tree:
        if row["parent_code"]:
            children.setdefault(str(row["parent_code"]), []).append(str(row["code"]))

    def subtree(code: str) -> int:
        return own.get(code, 0) + sum(subtree(child) for child in children.get(code, []))

    report: list[Row] = []
    for row in tree:
        code = str(row["code"])
        total = subtree(code)
        if total == 0 and own.get(code, 0) == 0:
            continue
        report.append(
            {
                "category_code": code,
                "name": row["name"],
                "kind": row["kind"],
                "is_planned": int(row["is_planned"]),
                "depth": row["depth"],
                "path": row["path"],
                "own_minutes": own.get(code, 0),
                "total_minutes": total,
            }
        )
    for row in leaves:
        if ":" in str(row["category_code"]):  # maintenance pseudo-categories
            report.append(
                {
                    "category_code": row["category_code"],
                    "name": str(row["category_code"]).replace("maintenance:", "Maintenance "),
                    "kind": row["kind"],
                    "is_planned": int(row["is_planned"]),
                    "depth": 0,
                    "path": row["category_code"],
                    "own_minutes": int(row["minutes"]),
                    "total_minutes": int(row["minutes"]),
                }
            )
    return report


def pareto_rows(entries: Sequence[Row]) -> list[Row]:
    """Rank loss entries with share and cumulative share (bps)."""
    total = sum(int(entry["milli_minutes"]) for entry in entries)
    ranked = sorted(entries, key=lambda r: (-int(r["milli_minutes"]), str(r["category_code"])))
    rows: list[Row] = []
    cumulative = 0
    for rank, entry in enumerate(ranked, start=1):
        milli = int(entry["milli_minutes"])
        cumulative += milli
        rows.append(
            {
                **entry,
                "rank": rank,
                "share_bps": bps_of(milli, total),
                "cumulative_bps": bps_of(cumulative, total),
            }
        )
    return rows


def loss_pareto(
    db: Database,
    period_start: str,
    period_end: str,
    machine_code: str | None = None,
    plant_code: str | None = None,
    include_maintenance: bool = False,
) -> list[Row]:
    """Pareto of leaf loss categories over a period, worst first."""
    window_start, window_end = period_window(period_start, period_end)
    entries = loss_minutes_by_category(
        db, window_start, window_end, machine_code, plant_code, include_maintenance
    )
    return pareto_rows([e for e in entries if not e["is_planned"]])
