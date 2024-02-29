"""Cross-dock dwell reporting.

Open shipments are aged against an explicit ``as_of`` moment --
never the wall clock, so yesterday's report can be re-run and
agree with itself. A shipment breaches when its age (or, once
departed, its stamped dwell) exceeds its lane's target. The
summary aggregates departed dwell over the same lanes so a lane
that breaches rarely but badly is distinguishable from one that
breaches often and slightly. Any open breach is a negative answer.
"""

from __future__ import annotations

from typing import Any

from linenloop import crossdock
from linenloop import supply_common as sc
from linenloop.db import Database, Row


def dwell_report(db: Database, as_of: str, lane_code: str | None = None) -> dict[str, Any]:
    moment = sc.parse_moment(as_of, "as of")
    if lane_code is not None:
        crossdock.get_lane(db, lane_code)
    rows = db.query(
        "SELECT sh.code, sh.status, sh.received_at, sh.departed_at,"
        " sh.dwell_minutes, sh.dwell_breach, sh.pallets,"
        " l.code AS lane_code, l.target_dwell_minutes"
        " FROM crossdock_shipments sh JOIN crossdock_lanes l ON l.id = sh.lane_id"
        " WHERE (? IS NULL OR l.code = ?)"
        " AND sh.status IN ('received', 'sorting', 'staged', 'loading', 'held', 'departed')"
        " ORDER BY l.code, sh.code",
        (lane_code, lane_code),
    )
    open_rows: list[Row] = []
    departed: list[Row] = []
    for row in rows:
        if row["status"] == "departed":
            departed.append(row)
            continue
        received = sc.parse_moment(str(row["received_at"]), "received at")
        age = sc.minutes_between(received, moment)
        if age < 0:
            continue  # received after as_of: not on the lane yet at that moment
        open_rows.append(
            {
                "code": row["code"],
                "lane_code": row["lane_code"],
                "status": row["status"],
                "received_at": row["received_at"],
                "age_minutes": age,
                "target_dwell_minutes": row["target_dwell_minutes"],
                "breach": age > int(row["target_dwell_minutes"]),
                "pallets": row["pallets"],
            }
        )
    dwells = [int(row["dwell_minutes"]) for row in departed if row["dwell_minutes"] is not None]
    breaches = [row for row in open_rows if row["breach"]]
    return {
        "as_of": sc.format_moment(moment),
        "open": open_rows,
        "open_breaches": len(breaches),
        "departed": len(departed),
        "departed_breaches": sum(1 for row in departed if row["dwell_breach"]),
        "average_dwell_minutes": sum(dwells) // len(dwells) if dwells else 0,
        "max_dwell_minutes": max(dwells) if dwells else 0,
        "breach_bps": sc.bps(sum(1 for row in departed if row["dwell_breach"]), len(departed)),
    }
