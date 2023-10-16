"""Workforce reports: fairness of awards and one-screen readiness.

The domain modules each answer their own question; these reports
join them the way a plant manager asks: is peak work being shared
fairly, who keeps winning or losing bids, and where does the
workforce stand today across skills, open shifts, overtime, payroll
and absence. Fairness is measured, not asserted: award shares, bid
success rates and a Gini coefficient over award counts.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.absence_analytics import absence_overview, trigger_reviews
from linenloop.db import Database, Row
from linenloop.overtime_optimisation import overtime_overview
from linenloop.payroll_prep import payroll_summary
from linenloop.shift_awards import bidding_summary, preview_award
from linenloop.shift_bidding import list_open_shifts
from linenloop.skills_matrix import gap_report, matrix_summary, person_gaps
from linenloop.workforce_common import bps_of, gini_bps


def fairness_report(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Bid and award outcomes per person over a period.

    Awards and bids are both dated by the shift they targeted, so
    a period report is reproducible whenever it is re-run.
    Everyone who bid appears, including zero-award bidders: a fairness
    report that only lists winners cannot show who keeps losing.
    """
    start, end = v.parse_period(period_start, period_end)
    bids = db.query(
        "SELECT s.code AS staff_code, s.name, s.role, b.status, COUNT(*) AS n"
        " FROM shift_bids b JOIN staff s ON s.id = b.staff_id"
        " JOIN open_shifts o ON o.id = b.open_shift_id"
        " WHERE substr(o.starts_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY s.code, b.status ORDER BY s.code",
        (start.isoformat(), end.isoformat()),
    )
    awards = db.query(
        "SELECT s.code AS staff_code, COUNT(*) AS n, COALESCE(SUM(a.cost_cents), 0) AS cost"
        " FROM shift_awards a JOIN staff s ON s.id = a.staff_id"
        " JOIN open_shifts o ON o.id = a.open_shift_id"
        " WHERE substr(o.starts_at, 1, 10) BETWEEN ? AND ? GROUP BY s.code",
        (start.isoformat(), end.isoformat()),
    )
    award_by_code = {str(row["staff_code"]): row for row in awards}
    buckets: dict[str, Row] = {}
    for row in bids:
        bucket = buckets.setdefault(
            str(row["staff_code"]),
            {
                "staff_code": row["staff_code"],
                "name": row["name"],
                "role": row["role"],
                "bids": 0,
                "awarded": 0,
                "rejected": 0,
                "ineligible": 0,
                "withdrawn": 0,
                "pending": 0,
            },
        )
        bucket["bids"] = int(bucket["bids"]) + int(row["n"])
        bucket[str(row["status"])] = int(bucket[str(row["status"])]) + int(row["n"])
    total_awards = sum(int(row["n"]) for row in awards)
    rows: list[Row] = []
    for code in sorted(set(buckets) | set(award_by_code)):
        bucket = buckets.get(
            code,
            {
                "staff_code": code,
                "name": "",
                "role": "",
                "bids": 0,
                "awarded": 0,
                "rejected": 0,
                "ineligible": 0,
                "withdrawn": 0,
                "pending": 0,
            },
        )
        won = int(award_by_code[code]["n"]) if code in award_by_code else 0
        decided = int(bucket["awarded"]) + int(bucket["rejected"]) + int(bucket["ineligible"])
        rows.append(
            {
                **bucket,
                "awards": won,
                "award_share_bps": bps_of(won, total_awards),
                "success_bps": bps_of(int(bucket["awarded"]), decided),
                "award_cost_cents": int(award_by_code[code]["cost"])
                if code in award_by_code
                else 0,
            }
        )
    return sorted(rows, key=lambda r: (-int(r["awards"]), str(r["staff_code"])))


def fairness_summary(db: Database, period_start: str, period_end: str) -> Row:
    """Spread of awards: Gini, extremes, and the busiest winner."""
    rows = fairness_report(db, period_start, period_end)
    counts = [int(row["awards"]) for row in rows]
    return {
        "period_start": period_start,
        "period_end": period_end,
        "bidders": len(rows),
        "awards": sum(counts),
        "gini_bps": gini_bps(counts),
        "max_awards": max(counts) if counts else 0,
        "min_awards": min(counts) if counts else 0,
        "spread": (max(counts) - min(counts)) if counts else 0,
        "zero_award_bidders": sum(1 for count in counts if count == 0),
        "ineligible_bids": sum(int(row["ineligible"]) for row in rows),
    }


def readiness_report(db: Database, as_of: str, plant_code: str | None = None) -> list[Row]:
    """Skill readiness by role: requirements, gaps, worst shortfall."""
    gaps = gap_report(db, as_of, plant_code=plant_code)
    buckets: dict[str, Row] = {}
    for row in gaps:
        bucket = buckets.setdefault(
            str(row["role"]),
            {
                "role": row["role"],
                "requirements": 0,
                "met": 0,
                "gaps": 0,
                "holder_shortfall": 0,
                "worst_skill": "",
                "worst_shortfall": 0,
            },
        )
        bucket["requirements"] = int(bucket["requirements"]) + 1
        bucket["met" if row["state"] == "met" else "gaps"] = (
            int(bucket["met" if row["state"] == "met" else "gaps"]) + 1
        )
        bucket["holder_shortfall"] = int(bucket["holder_shortfall"]) + int(row["shortfall"])
        if int(row["shortfall"]) > int(bucket["worst_shortfall"]):
            bucket["worst_shortfall"] = int(row["shortfall"])
            bucket["worst_skill"] = row["skill_code"]
    rows = [
        {**bucket, "readiness_bps": bps_of(int(bucket["met"]), int(bucket["requirements"]))}
        for bucket in buckets.values()
    ]
    return sorted(rows, key=lambda r: (int(r["readiness_bps"]), str(r["role"])))


def workforce_dashboard(db: Database, as_of: str, period_start: str, period_end: str) -> Row:
    """The manager's one screen, with a warning count for exit codes.

    Warnings are skill gaps, unfilled open shifts, unfilled overtime
    minutes and high Bradford factors -- the four things that need a
    decision this week. Payroll gross is context, not a warning.
    """
    v.parse_date(as_of, "as-of date")
    v.parse_period(period_start, period_end)
    matrix = matrix_summary(db, as_of)
    bidding = bidding_summary(db)
    overtime = overtime_overview(db, period_start, period_end)
    payroll = payroll_summary(db, period_start, period_end)
    absence = absence_overview(db, period_start, period_end)
    fairness = fairness_summary(db, period_start, period_end)
    headcount = db.query_one("SELECT COUNT(*) AS n FROM staff WHERE status = 'active'")
    warnings = (
        int(matrix["gaps"])
        + int(bidding["closed_unfilled"])
        + (1 if int(overtime["unfilled_minutes"]) else 0)
        + int(absence["high_bradford"])
    )
    return {
        "as_of": as_of,
        "period_start": period_start,
        "period_end": period_end,
        "active_staff": int(headcount["n"]) if headcount else 0,
        "skill_requirements": matrix["requirements"],
        "skill_gaps": matrix["gaps"],
        "holder_shortfall": matrix["holder_shortfall"],
        "open_shifts": bidding["open_shifts"],
        "pending_bids": bidding["pending_bids"],
        "closed_unfilled_shifts": bidding["closed_unfilled"],
        "overtime_unfilled_minutes": overtime["unfilled_minutes"],
        "overtime_premium_cents": overtime["premium_cost_cents"],
        "payroll_gross_cents": payroll["gross_cents"],
        "absence_cases": absence["cases"],
        "absence_cost_cents": absence["total_cost_cents"],
        "high_bradford": absence["high_bradford"],
        "cover_case_success_bps": absence["case_success_bps"],
        "award_gini_bps": fairness["gini_bps"],
        "warnings": warnings,
    }


def succession_risks(db: Database, as_of: str) -> list[Row]:
    """Requirements one resignation away from a gap.

    A requirement is ``critical`` with at most one holder and
    ``fragile`` when holders exactly meet the minimum: the matrix
    reads met today and breaks tomorrow. Met requirements with slack
    are omitted, because this report exists to start succession
    conversations before the gap report has to.
    """
    rows: list[Row] = []
    for row in gap_report(db, as_of):
        holders, minimum = int(row["holders"]), int(row["min_holders"])
        if holders > minimum:
            continue
        rows.append(
            {**row, "slack": holders - minimum, "risk": "critical" if holders <= 1 else "fragile"}
        )
    return sorted(rows, key=lambda r: (int(r["holders"]), str(r["skill_code"])))


def coverage_by_plant(db: Database, as_of: str) -> list[Row]:
    """Holder coverage rolled up by plant (unscoped reads ``-``)."""
    buckets: dict[str, Row] = {}
    for row in gap_report(db, as_of):
        bucket = buckets.setdefault(
            str(row["plant_code"]),
            {
                "plant_code": row["plant_code"],
                "requirements": 0,
                "met": 0,
                "gaps": 0,
                "eligible": 0,
                "holders": 0,
                "shortfall": 0,
            },
        )
        bucket["requirements"] = int(bucket["requirements"]) + 1
        bucket["met" if row["state"] == "met" else "gaps"] = (
            int(bucket["met" if row["state"] == "met" else "gaps"]) + 1
        )
        for field in ("eligible", "holders", "shortfall"):
            bucket[field] = int(bucket[field]) + int(row[field])
    return [
        {**bucket, "coverage_bps": bps_of(int(bucket["holders"]), int(bucket["eligible"]))}
        for _, bucket in sorted(buckets.items())
    ]


def bid_demand(db: Database, status: str = "open") -> list[Row]:
    """Pending demand per shift: bids, eligible bidders, fill outlook.

    Eligibility is re-evaluated live, so a shift with five bids and
    nobody eligible reads as the problem it is, not as covered.
    """
    rows: list[Row] = []
    for shift in list_open_shifts(db, status=status, limit=10000):
        preview = preview_award(db, str(shift["code"])) if status == "open" else []
        eligible = sum(1 for entry in preview if entry["eligible"])
        rows.append(
            {
                "shift_code": shift["code"],
                "role": shift["role"],
                "plant_code": shift["plant_code"] or "-",
                "starts_at": shift["starts_at"],
                "headcount": int(shift["headcount"]),
                "pending_bids": len(preview),
                "eligible_bidders": eligible,
                "outlook": "fillable" if eligible >= int(shift["headcount"]) else "at_risk",
            }
        )
    return rows


def demand_by_role(db: Database) -> list[Row]:
    """Open headcount and pending bids by role, for workforce planning."""
    rows = db.query(
        "SELECT o.role, COUNT(DISTINCT o.id) AS shifts, COALESCE(SUM(o.headcount), 0) AS headcount,"
        " (SELECT COUNT(*) FROM shift_bids b JOIN open_shifts o2 ON o2.id = b.open_shift_id"
        " WHERE o2.role = o.role AND o2.status = 'open' AND b.status = 'pending') AS pending_bids"
        " FROM open_shifts o WHERE o.status = 'open' GROUP BY o.role ORDER BY o.role"
    )
    return [
        {**row, "bids_per_headcount_bps": bps_of(int(row["pending_bids"]), int(row["headcount"]))}
        for row in rows
    ]


def workforce_risks(db: Database, as_of: str, period_start: str, period_end: str) -> Row:
    """The short list a manager acts on: succession, absence, cover.

    Each list is the domain report filtered to its action threshold,
    gathered so one command answers "what needs a decision" without
    re-deriving any rule here.
    """
    succession = succession_risks(db, as_of)
    triggers = trigger_reviews(db, period_start, period_end)
    demand = [row for row in bid_demand(db) if row["outlook"] == "at_risk"]
    return {
        "as_of": as_of,
        "period_start": period_start,
        "period_end": period_end,
        "succession_risks": succession,
        "absence_triggers": triggers,
        "at_risk_shifts": demand,
        "risk_count": len(succession) + len(triggers) + len(demand),
    }


def gap_closure_plan(db: Database, as_of: str) -> list[Row]:
    """Who to assess or train first to close each holder shortfall.

    Candidates are the people below the requirement, ordered by
    closeness: expired holders first (a refresher, not a course),
    then smallest level deficit, then staff code. Exactly
    ``shortfall`` names are proposed per gap -- a plan that names
    everyone prioritises nobody. ``action`` spells the next step.
    """
    people = person_gaps(db, as_of)
    rows: list[Row] = []
    for gap in gap_report(db, as_of):
        if gap["state"] != "gap":
            continue
        candidates = [
            person for person in people if person["requirement_code"] == gap["requirement_code"]
        ]
        candidates.sort(
            key=lambda p: (
                0 if p["state"] == "expired" else 1,
                int(p["deficit"]),
                str(p["staff_code"]),
            )
        )
        for rank, person in enumerate(candidates[: int(gap["shortfall"])], start=1):
            action = (
                "refresher assessment"
                if person["state"] == "expired"
                else "training and assessment"
                if person["state"] == "missing"
                else "coached practice and reassessment"
            )
            rows.append(
                {
                    "requirement_code": gap["requirement_code"],
                    "skill_code": gap["skill_code"],
                    "role": gap["role"],
                    "plant_code": gap["plant_code"],
                    "rank": rank,
                    "staff_code": person["staff_code"],
                    "held_level": person["held_level"],
                    "required_level": person["required_level"],
                    "deficit": person["deficit"],
                    "state": person["state"],
                    "action": action,
                }
            )
    return rows
