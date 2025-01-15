"""Design-proposal reporting: pipeline, impact, evidence summary.

Split from :mod:`linenloop.textile_design` at the read seam.
"""

from __future__ import annotations

from datetime import date

from linenloop import textile_common as tc
from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.textile_design import PROPOSAL_STATUSES, get_proposal, list_proposals


def proposal_pipeline(db: Database, as_of: str | None = None) -> list[Row]:
    """Open proposals by status with the oldest waiting in each stage."""
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    rows: list[Row] = []
    for status in PROPOSAL_STATUSES:
        proposals = list_proposals(db, status=status)
        if not proposals:
            continue
        oldest = min(str(p["created_at"])[:10] for p in proposals)
        rows.append(
            {
                "status": status,
                "count": len(proposals),
                "oldest_created_on": oldest,
                "oldest_age_days": (day - date.fromisoformat(oldest)).days,
                "codes": [str(p["code"]) for p in proposals],
            }
        )
    return rows


def top_failure_by_item(db: Database) -> list[Row]:
    """The dominant failure mode per item -- where design effort pays."""
    rows = db.query(
        "SELECT i.code AS item_code, d.category AS failure_mode,"
        " SUM(x.quantity) AS quantity,"
        " SUM(x.quantity * CASE d.severity WHEN 'critical' THEN 3"
        " WHEN 'major' THEN 2 ELSE 1 END) AS weighted_score"
        " FROM inspection_defects x JOIN inspections n ON n.id = x.inspection_id"
        " JOIN items i ON i.id = n.item_id"
        " JOIN defect_codes d ON d.id = x.defect_code_id"
        " GROUP BY i.id, d.category ORDER BY i.code, weighted_score DESC, d.category"
    )
    best: dict[str, Row] = {}
    totals: dict[str, int] = {}
    for row in rows:
        totals[str(row["item_code"])] = totals.get(str(row["item_code"]), 0) + int(row["quantity"])
        best.setdefault(str(row["item_code"]), row)
    result: list[Row] = []
    for item_code in sorted(best):
        row = best[item_code]
        result.append({**row, "share_bps": tc.share_bps(int(row["quantity"]), totals[item_code])})
    return result


def proposal_impact(db: Database, code: str, annual_sampled: int) -> Row:
    """Defects a proposal avoids per year at a given inspection volume."""
    v.require_int(annual_sampled, "annual sampled", 1, 100000000)
    proposal = get_proposal(db, code)
    baseline = int(proposal["baseline_rate_bps"])
    target = int(proposal["target_rate_bps"])
    measured = proposal["measured_rate_bps"]
    return {
        "proposal_code": code,
        "annual_sampled": annual_sampled,
        "baseline_defects_per_year": round(annual_sampled * baseline / 10000, 1),
        "target_defects_per_year": round(annual_sampled * target / 10000, 1),
        "avoided_at_target_per_year": round(annual_sampled * (baseline - target) / 10000, 1),
        "avoided_measured_per_year": (
            round(annual_sampled * (baseline - int(measured)) / 10000, 1)
            if measured is not None
            else None
        ),
    }


def evidence_summary(db: Database) -> list[Row]:
    """Evidence attached per proposal, by source kind."""
    return db.query(
        "SELECT p.code AS proposal_code, e.source_kind, COUNT(*) AS records,"
        " SUM(e.quantity) AS quantity"
        " FROM textile_proposal_evidence e"
        " JOIN textile_design_proposals p ON p.id = e.proposal_id"
        " GROUP BY p.id, e.source_kind ORDER BY p.code, e.source_kind"
    )
