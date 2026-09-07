"""Diversion, circularity and EPR reporting over explicit periods.

Three questions, three exact answers. The diversion report reads
completed sorting runs in a period and states each stream's grams
and share, with the diversion rate -- everything not landfilled
-- judged against an explicit target so the negative answer is a
decision somebody made, not a vibe. The circularity report sets
verified fibre-to-fibre output and published claims against
placed-on-market grams in the same period, because recycled
output only means something next to what was sold. The EPR report
groups obligations by market and category with placed grams, fees
accrued, fees settled and the outstanding balance, and names
overdue duties against an explicit as-of date.

Every figure is integer grams or cents recomputed from stored
rows; rates are basis points with their denominators beside them,
because a rate without its base is a rumour. Periods are explicit
flags and nothing reads the clock.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import ratio_bps
from linenloop.circular_common import category, party_code, require_bps, require_period
from linenloop.db import Database, Row

STREAM_KEYS = ("reuse", "recycle", "downcycle", "landfill")


def diversion_report(
    db: Database,
    period_start_on: str,
    period_end_on: str,
    target_bps: int = 9000,
) -> Row:
    """Stream grams and diversion rate for runs completed in period."""
    start, end = require_period(period_start_on, period_end_on)
    target = require_bps(target_bps, "target bps")
    rows = db.query(
        "SELECT o.outcome_kind AS kind, COALESCE(SUM(o.grams), 0) AS grams"
        " FROM circular_sorting_outcomes o"
        " JOIN circular_sorting_runs r ON r.id = o.run_id"
        " WHERE r.status = 'completed' AND r.completed_on BETWEEN ? AND ?"
        " GROUP BY o.outcome_kind",
        (start.isoformat(), end.isoformat()),
    )
    streams = {key: 0 for key in STREAM_KEYS}
    for row in rows:
        streams[str(row["kind"])] = int(row["grams"])
    total = sum(streams.values())
    runs = db.query_one(
        "SELECT COUNT(*) AS n FROM circular_sorting_runs"
        " WHERE status = 'completed' AND completed_on BETWEEN ? AND ?",
        (start.isoformat(), end.isoformat()),
    )
    diversion = ratio_bps(total - streams["landfill"], total)
    report: Row = {
        "period_start_on": start.isoformat(),
        "period_end_on": end.isoformat(),
        "sorting_runs": int(runs["n"]) if runs else 0,
        "total_grams": total,
        "diversion_bps": diversion,
        "target_bps": target,
        "below_target": total > 0 and diversion < target,
    }
    for key in STREAM_KEYS:
        report[f"{key}_grams"] = streams[key]
        report[f"{key}_bps"] = ratio_bps(streams[key], total)
    return report


def circularity_report(db: Database, period_start_on: str, period_end_on: str) -> Row:
    """Verified output and claims against placed-on-market grams."""
    start, end = require_period(period_start_on, period_end_on)
    bounds = (start.isoformat(), end.isoformat())
    placed = db.query_one(
        "SELECT COALESCE(SUM(grams), 0) AS total FROM circular_epr_placements"
        " WHERE placed_on BETWEEN ? AND ?",
        bounds,
    )
    output = db.query_one(
        "SELECT COALESCE(SUM(input_grams), 0) AS input_grams,"
        " COALESCE(SUM(net_grams), 0) AS net_grams,"
        " COALESCE(SUM(contamination_grams), 0) AS contamination_grams,"
        " COUNT(*) AS batches FROM circular_output_batches"
        " WHERE status = 'verified' AND produced_on BETWEEN ? AND ?",
        bounds,
    )
    claims = db.query_one(
        "SELECT COALESCE(SUM(claimed_grams), 0) AS claimed,"
        " COALESCE(SUM(product_grams), 0) AS product, COUNT(*) AS n"
        " FROM circular_claims"
        " WHERE status IN ('verified', 'published')"
        " AND period_start_on >= ? AND period_end_on <= ?",
        bounds,
    )
    placed_grams = int(placed["total"]) if placed else 0
    net_grams = int(output["net_grams"]) if output else 0
    input_grams = int(output["input_grams"]) if output else 0
    claimed = int(claims["claimed"]) if claims else 0
    return {
        "period_start_on": start.isoformat(),
        "period_end_on": end.isoformat(),
        "placed_grams": placed_grams,
        "verified_batches": int(output["batches"]) if output else 0,
        "input_grams": input_grams,
        "net_output_grams": net_grams,
        "contamination_grams": int(output["contamination_grams"]) if output else 0,
        "yield_bps": ratio_bps(net_grams, input_grams),
        "circularity_bps": ratio_bps(net_grams, placed_grams),
        "claims": int(claims["n"]) if claims else 0,
        "claimed_grams": claimed,
        "claim_product_grams": int(claims["product"]) if claims else 0,
        "claimed_share_bps": ratio_bps(claimed, net_grams),
    }


def epr_report(
    db: Database,
    as_of: str,
    market_code: str | None = None,
    category_name: str | None = None,
) -> Row:
    """Obligations grouped by market and category, overdue named.

    An obligation is overdue when its period has ended by the
    as-of date and it is not settled; the count rides on the
    report so the CLI negative answer has a named cause.
    """
    day = v.parse_date(as_of, "as of date")
    market = party_code(market_code, "market code") if market_code else None
    kind = category(category_name) if category_name else None
    rows = db.query(
        "SELECT market_code, category, status, placed_grams, fee_cents,"
        " paid_cents, period_end_on FROM circular_epr_obligations"
        " WHERE (? IS NULL OR market_code = ?)"
        " AND (? IS NULL OR category = ?)"
        " ORDER BY market_code, category, period_end_on",
        (market, market, kind, kind),
    )
    groups: dict[tuple[str, str], Row] = {}
    overdue = 0
    for row in rows:
        key = (str(row["market_code"]), str(row["category"]))
        group = groups.setdefault(
            key,
            {
                "market_code": key[0],
                "category": key[1],
                "obligations": 0,
                "placed_grams": 0,
                "fee_cents": 0,
                "settled_cents": 0,
                "outstanding_cents": 0,
                "overdue": 0,
            },
        )
        group["obligations"] = int(group["obligations"]) + 1
        group["placed_grams"] = int(group["placed_grams"]) + int(row["placed_grams"])
        group["fee_cents"] = int(group["fee_cents"]) + int(row["fee_cents"])
        group["settled_cents"] = int(group["settled_cents"]) + int(row["paid_cents"])
        group["outstanding_cents"] = int(group["fee_cents"]) - int(group["settled_cents"])
        if row["status"] != "settled" and str(row["period_end_on"]) < day.isoformat():
            group["overdue"] = int(group["overdue"]) + 1
            overdue += 1
    grouped = [groups[key] for key in sorted(groups)]
    return {
        "as_of": day.isoformat(),
        "groups": grouped,
        "obligations": sum(int(group["obligations"]) for group in grouped),
        "placed_grams": sum(int(group["placed_grams"]) for group in grouped),
        "fee_cents": sum(int(group["fee_cents"]) for group in grouped),
        "settled_cents": sum(int(group["settled_cents"]) for group in grouped),
        "outstanding_cents": sum(int(group["outstanding_cents"]) for group in grouped),
        "overdue_obligations": overdue,
        "has_overdue": overdue > 0,
    }


def fibre_flow_report(db: Database, period_start_on: str, period_end_on: str) -> list[Row]:
    """Verified net output by fibre kind for a period.

    Fibre-to-fibre means the fibre survives; this report proves
    which fibres did, with yield beside each so a high-output,
    low-yield fibre cannot hide inside the total.
    """
    start, end = require_period(period_start_on, period_end_on)
    rows = db.query(
        "SELECT fibre_kind, COUNT(*) AS batches,"
        " COALESCE(SUM(input_grams), 0) AS input_grams,"
        " COALESCE(SUM(net_grams), 0) AS net_grams,"
        " COALESCE(SUM(contamination_grams), 0) AS contamination_grams"
        " FROM circular_output_batches"
        " WHERE status = 'verified' AND produced_on BETWEEN ? AND ?"
        " GROUP BY fibre_kind ORDER BY fibre_kind",
        (start.isoformat(), end.isoformat()),
    )
    result: list[Row] = []
    for row in rows:
        row["yield_bps"] = ratio_bps(int(row["net_grams"]), int(row["input_grams"]))
        result.append(row)
    return result
