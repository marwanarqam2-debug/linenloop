"""Pipeline and win-rate reporting by sector and value band.

The desk's two questions are "what is coming?" and "what do we
win?". Pipeline reporting groups open opportunities by sector or
by value band -- small, medium, large, major on fixed cent
ceilings -- with counts, estimated totals and probability-weighted
totals, every figure exact integer cents. Win-rate reporting
reads only decided outcomes, won against lost, with the rate in
basis points and the denominator beside it, because a rate
without its base is a rumour. Deadline risk lists open bids due
inside a window whose checklist is missing, unfinished or
unapproved, which is the list that prevents the missed-portal
post-mortem. Grouping keys come from closed vocabularies; the
sector and band of every row are recomputed from stored facts,
never trusted from a label somebody typed.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.arithmetic import bps_amount, ratio_bps
from linenloop.biddesk_common import OPEN_STAGES, SECTORS, VALUE_BANDS, value_band
from linenloop.db import Database, Row
from linenloop.errors import ValidationError

GROUPINGS = ("sector", "band")


def _group_key(row: Row, group_by: str) -> str:
    return (
        str(row["sector"])
        if group_by == "sector"
        else value_band(int(row["estimated_value_cents"]))
    )


def _empty_bucket(key: str) -> Row:
    return {
        "group": key,
        "opportunities": 0,
        "estimated_value_cents": 0,
        "weighted_value_cents": 0,
        "won": 0,
        "lost": 0,
        "decided": 0,
        "win_rate_bps": 0,
        "won_value_cents": 0,
    }


def pipeline_report(db: Database, group_by: str = "sector") -> list[Row]:
    """Open pipeline by sector or value band, weighted exactly."""
    grouping = v.require_choice(group_by, GROUPINGS, "group by")
    keys = SECTORS if grouping == "sector" else tuple(band for band, _ in VALUE_BANDS)
    buckets = {key: _empty_bucket(key) for key in keys}
    marks = ", ".join("?" for _ in OPEN_STAGES)
    rows = db.query(
        f"SELECT sector, estimated_value_cents, win_probability_bps"  # noqa: S608
        f" FROM biddesk_opportunities WHERE status IN ({marks})",
        OPEN_STAGES,
    )
    for row in rows:
        bucket = buckets[_group_key(row, grouping)]
        bucket["opportunities"] = int(bucket["opportunities"]) + 1
        bucket["estimated_value_cents"] = int(bucket["estimated_value_cents"]) + int(
            row["estimated_value_cents"]
        )
        bucket["weighted_value_cents"] = int(bucket["weighted_value_cents"]) + bps_amount(
            int(row["estimated_value_cents"]), int(row["win_probability_bps"])
        )
    return [buckets[key] for key in keys]


def win_rate_report(db: Database, group_by: str = "sector") -> list[Row]:
    """Decided win rate by sector or band, denominator included."""
    grouping = v.require_choice(group_by, GROUPINGS, "group by")
    keys = SECTORS if grouping == "sector" else tuple(band for band, _ in VALUE_BANDS)
    buckets = {key: _empty_bucket(key) for key in keys}
    rows = db.query(
        "SELECT sector, estimated_value_cents, status, our_price_cents"
        " FROM biddesk_opportunities WHERE status IN ('won', 'lost')"
    )
    for row in rows:
        bucket = buckets[_group_key(row, grouping)]
        outcome = str(row["status"])
        bucket[outcome] = int(bucket[outcome]) + 1
        bucket["decided"] = int(bucket["decided"]) + 1
        if outcome == "won":
            bucket["won_value_cents"] = int(bucket["won_value_cents"]) + int(row["our_price_cents"])
    for bucket in buckets.values():
        bucket["win_rate_bps"] = ratio_bps(int(bucket["won"]), int(bucket["decided"]))
    return [buckets[key] for key in keys]


def stage_funnel(db: Database) -> list[Row]:
    """Counts and weighted value at every pipeline stage."""
    from linenloop.biddesk_common import STAGES

    rows = db.query(
        "SELECT status, estimated_value_cents, win_probability_bps FROM biddesk_opportunities"
    )
    result: list[Row] = []
    for stage in STAGES:
        mine = [row for row in rows if row["status"] == stage]
        result.append(
            {
                "stage": stage,
                "opportunities": len(mine),
                "estimated_value_cents": sum(int(row["estimated_value_cents"]) for row in mine),
                "weighted_value_cents": sum(
                    bps_amount(
                        int(row["estimated_value_cents"]),
                        int(row["win_probability_bps"]),
                    )
                    for row in mine
                ),
            }
        )
    return result


def deadline_risk(db: Database, as_of: str, within_days: int = 14) -> list[Row]:
    """Open bids due in the window without a ready checklist."""
    day = v.parse_date(as_of, "as of date")
    v.require_int(within_days, "within days", 0, 3650)
    horizon = (day + timedelta(days=within_days)).isoformat()
    marks = ", ".join("?" for _ in OPEN_STAGES)
    rows = db.query(
        "SELECT o.code, o.title, o.sector, o.status AS stage, o.deadline_on,"  # noqa: S608
        " o.owner, o.estimated_value_cents,"
        " (SELECT c.status FROM biddesk_checklists c"
        "   WHERE c.opportunity_id = o.id ORDER BY c.version_no DESC LIMIT 1)"
        "  AS checklist_status,"
        " (SELECT COUNT(*) FROM biddesk_checklist_items i"
        "   JOIN biddesk_checklists c ON c.id = i.checklist_id"
        "   WHERE c.opportunity_id = o.id AND i.required = 1"
        "     AND i.status <> 'done') AS required_undone"
        f" FROM biddesk_opportunities o WHERE o.status IN ({marks})"
        " AND o.deadline_on <= ? ORDER BY o.deadline_on, o.code",
        (*OPEN_STAGES, horizon),
    )
    result: list[Row] = []
    for row in rows:
        if row["checklist_status"] == "ready" and int(row["required_undone"]) == 0:
            continue
        row["days_to_deadline"] = (date.fromisoformat(str(row["deadline_on"])) - day).days
        row["checklist_status"] = row["checklist_status"] or "none"
        row["risk"] = (
            "overdue"
            if int(row["days_to_deadline"]) < 0
            else "no_checklist"
            if row["checklist_status"] == "none"
            else "unfinished"
        )
        result.append(row)
    return result


def forecast(db: Database, as_of: str) -> Row:
    """Weighted open pipeline and the next deadlines, one digest."""
    day = v.parse_date(as_of, "as of date")
    pipeline = pipeline_report(db, "sector")
    decided = win_rate_report(db, "sector")
    total_won = sum(int(row["won"]) for row in decided)
    total_decided = sum(int(row["decided"]) for row in decided)
    if total_decided < 0:  # pragma: no cover - counts cannot be negative
        raise ValidationError("decided count is negative")
    return {
        "as_of": day.isoformat(),
        "open_opportunities": sum(int(row["opportunities"]) for row in pipeline),
        "estimated_pipeline_cents": sum(int(row["estimated_value_cents"]) for row in pipeline),
        "weighted_pipeline_cents": sum(int(row["weighted_value_cents"]) for row in pipeline),
        "won": total_won,
        "decided": total_decided,
        "win_rate_bps": ratio_bps(total_won, total_decided),
        "deadline_risks": len(deadline_risk(db, as_of)),
    }
