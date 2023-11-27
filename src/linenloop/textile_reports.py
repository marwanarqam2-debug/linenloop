"""Textile digests joining specs, programmes, lab, bench and field.

Each report answers a question no single table can: which items wash
uncharacterised, which programme pairings are refused, which cloth is
drifting towards a lab tolerance, and whether design changes moved
the failure rate they promised to move. Counts are computed from the
records, never cached, so a digest cannot disagree with its evidence.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import textile_common as tc
from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.errors import NotFoundError
from linenloop.items import get_item
from linenloop.textile_compatibility import compatibility_matrix
from linenloop.textile_design import failure_modes, field_signals, list_proposals
from linenloop.textile_economics import fleet_economics, list_assessments
from linenloop.textile_lab import lab_summary
from linenloop.textile_spec_reports import spec_coverage, uncovered_items
from linenloop.textile_specs import current_spec


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row and row["n"] is not None else 0


def textile_digest(db: Database, as_of: str | None = None) -> Row:
    """Headline state of the textile record on a date."""
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    coverage = spec_coverage(db, day.isoformat())
    covered = sum(1 for row in coverage if row["spec_code"] is not None)
    checks = db.query(
        "SELECT verdict, COUNT(*) AS n FROM textile_compatibility_checks GROUP BY verdict"
    )
    lab = db.query_one(
        "SELECT COUNT(*) AS tests, SUM(verdict = 'pass') AS passed"
        " FROM textile_lab_tests WHERE tested_on <= ?",
        (day.isoformat(),),
    )
    proposals = db.query(
        "SELECT status, COUNT(*) AS n FROM textile_design_proposals GROUP BY status"
    )
    assessments = db.query(
        "SELECT recommendation, COUNT(*) AS n FROM textile_repair_assessments"
        " GROUP BY recommendation"
    )
    lab = lab or {"tests": 0, "passed": 0}
    tests = int(lab["tests"])
    return {
        "as_of": day.isoformat(),
        "active_items": len(coverage),
        "covered_items": covered,
        "uncovered_items": len(coverage) - covered,
        "coverage_bps": tc.share_bps(covered, len(coverage)),
        "approved_specs": _count(
            db, "SELECT COUNT(*) AS n FROM textile_specs WHERE status = 'approved'"
        ),
        "draft_specs": _count(db, "SELECT COUNT(*) AS n FROM textile_specs WHERE status = 'draft'"),
        "active_programmes": _count(
            db, "SELECT COUNT(*) AS n FROM textile_programmes WHERE status = 'active'"
        ),
        "checks_by_verdict": {str(r["verdict"]): int(r["n"]) for r in checks},
        "lab_tests": tests,
        "lab_passed": int(lab["passed"] or 0),
        "lab_pass_rate_bps": tc.share_bps(int(lab["passed"] or 0), tests),
        "proposals_by_status": {str(r["status"]): int(r["n"]) for r in proposals},
        "assessments_by_recommendation": {
            str(r["recommendation"]): int(r["n"]) for r in assessments
        },
        "top_failure_modes": failure_modes(db)[:3],
    }


def programme_risks(db: Database) -> list[Row]:
    """Refused or warned spec/programme pairings from the live matrix."""
    return [row for row in compatibility_matrix(db) if row["verdict"] != "pass"]


def stale_specs(db: Database, as_of: str | None = None, older_than_days: int = 365) -> list[Row]:
    """Approved specs whose effective date is older than the horizon.

    Cloth suppliers drift; a spec nobody has re-approved in a year is
    a claim about fabric the plant may no longer be receiving.
    """
    v.require_int(older_than_days, "older than days", 1, 3650)
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    cutoff = (day - timedelta(days=older_than_days)).isoformat()
    rows = db.query(
        "SELECT s.code AS spec_code, i.code AS item_code, s.version, s.effective_from"
        " FROM textile_specs s JOIN items i ON i.id = s.item_id"
        " WHERE s.status = 'approved' AND s.effective_from <= ?"
        " ORDER BY s.effective_from, s.code",
        (cutoff,),
    )
    for row in rows:
        row["age_days"] = (day - date.fromisoformat(str(row["effective_from"]))).days
    return rows


def item_textile_card(db: Database, item_code: str, as_of: str | None = None) -> Row:
    """One item's whole textile story: spec, lab, failures, economics."""
    item = get_item(db, item_code)
    day = (v.parse_date(as_of, "as of") if as_of else date.today()).isoformat()
    try:
        spec: Row | None = current_spec(db, item_code, day)
    except NotFoundError:
        spec = None
    return {
        "item_code": item_code,
        "category": item["category"],
        "wash_program": item["wash_program"],
        "fabric_label": item["fabric"],
        "replacement_cents": item["replacement_cents"],
        "spec": spec,
        "lab": lab_summary(db, item_code),
        "signals": field_signals(db, item_code),
        "fleet": fleet_economics(db, item_code, day),
        "open_proposals": [
            row
            for row in list_proposals(db, item_code=item_code)
            if row["status"] in ("proposed", "under_review", "approved", "implemented")
        ],
        "recent_assessments": list_assessments(db, item_code=item_code, limit=5),
    }


def design_outcomes(db: Database) -> list[Row]:
    """Measured proposals with promised versus delivered improvement."""
    rows = []
    for proposal in list_proposals(db, status="measured"):
        baseline = int(proposal["baseline_rate_bps"])
        measured = int(proposal["measured_rate_bps"])
        rows.append(
            {
                "proposal_code": proposal["code"],
                "item_id": proposal["item_id"],
                "failure_mode": proposal["failure_mode"],
                "baseline_rate_bps": baseline,
                "target_rate_bps": proposal["target_rate_bps"],
                "measured_rate_bps": measured,
                "outcome": proposal["outcome"],
                "improvement_bps": tc.share_bps(baseline - measured, baseline),
                "target_met": measured <= int(proposal["target_rate_bps"]),
            }
        )
    return rows


def coverage_gaps(db: Database, as_of: str | None = None) -> list[Row]:
    """Uncovered items enriched with how much stock is washing blind."""
    rows = uncovered_items(db, as_of)
    for row in rows:
        stock = db.query_one(
            "SELECT COALESCE(SUM(quantity), 0) AS n FROM stock_balances sb"
            " JOIN items i ON i.id = sb.item_id WHERE i.code = ?",
            (row["item_code"],),
        )
        row["stock_pieces"] = int(stock["n"]) if stock else 0
        row["pieces_tagged"] = _count(
            db,
            "SELECT COUNT(*) AS n FROM pieces p JOIN items i ON i.id = p.item_id"
            " WHERE i.code = ? AND p.status NOT IN ('lost', 'retired')",
            (row["item_code"],),
        )
    return rows


def monthly_review(db: Database, period_start: str, period_end: str) -> Row:
    """One period's textile activity across every record type."""
    start, end = v.parse_period(period_start, period_end)
    window = (start.isoformat(), end.isoformat())
    return {
        "period_start": window[0],
        "period_end": window[1],
        "specs_approved": _count(
            db, "SELECT COUNT(*) AS n FROM textile_specs WHERE approved_on BETWEEN ? AND ?", window
        ),
        "checks": _count(
            db,
            "SELECT COUNT(*) AS n FROM textile_compatibility_checks"
            " WHERE checked_on BETWEEN ? AND ?",
            window,
        ),
        "checks_failed": _count(
            db,
            "SELECT COUNT(*) AS n FROM"
            " textile_compatibility_checks"
            " WHERE verdict = 'fail' AND checked_on BETWEEN ? AND ?",
            window,
        ),
        "lab_tests": _count(
            db,
            "SELECT COUNT(*) AS n FROM textile_lab_tests WHERE tested_on BETWEEN ? AND ?",
            window,
        ),
        "lab_failed": _count(
            db,
            "SELECT COUNT(*) AS n FROM textile_lab_tests"
            " WHERE verdict = 'fail' AND tested_on BETWEEN ? AND ?",
            window,
        ),
        "assessments": _count(
            db,
            "SELECT COUNT(*) AS n FROM textile_repair_assessments"
            " WHERE assessed_on BETWEEN ? AND ?",
            window,
        ),
        "proposals_measured": _count(
            db,
            "SELECT COUNT(*) AS n FROM textile_design_proposals WHERE measured_on BETWEEN ? AND ?",
            window,
        ),
        "failure_modes": failure_modes(db, None, window[0], window[1])[:3],
    }


def risk_register(db: Database, as_of: str | None = None) -> list[Row]:
    """Every open textile risk as one severity-ranked list.

    Uncovered items, refused programme pairings, stale specs and
    unmeasured proposals are different tables but one management
    question: what could damage cloth or customers this month?
    """
    day = (v.parse_date(as_of, "as of") if as_of else date.today()).isoformat()
    risks: list[Row] = []
    for gap in coverage_gaps(db, day):
        risks.append(
            {
                "kind": "uncovered_item",
                "severity": "major",
                "subject": gap["item_code"],
                "detail": f"{gap['stock_pieces']} piece(s) washing uncharacterised",
            }
        )
    for risk in programme_risks(db):
        risks.append(
            {
                "kind": "programme_pairing",
                "severity": risk["worst_severity"],
                "subject": f"{risk['spec_code']} x {risk['programme_code']}",
                "detail": f"verdict {risk['verdict']}, {risk['violation_count']} violation(s)",
            }
        )
    for stale in stale_specs(db, day):
        risks.append(
            {
                "kind": "stale_spec",
                "severity": "minor",
                "subject": stale["spec_code"],
                "detail": f"approved spec is {stale['age_days']} days old",
            }
        )
    for proposal in list_proposals(db, status="implemented"):
        risks.append(
            {
                "kind": "unmeasured_proposal",
                "severity": "minor",
                "subject": proposal["code"],
                "detail": f"implemented {proposal['implemented_on']}, not measured",
            }
        )
    return sorted(
        risks,
        key=lambda r: (-tc.severity_rank(str(r["severity"])), str(r["kind"]), str(r["subject"])),
    )


def contract_exposure(db: Database, as_of: str | None = None) -> list[Row]:
    """Active contracts whose lines include uncovered items.

    An uncovered item on a shelf is a gap; the same item promised to a
    customer under contract is a service risk with a name attached.
    """
    day = (v.parse_date(as_of, "as of") if as_of else date.today()).isoformat()
    return db.query(
        "SELECT c.code AS contract_code, cu.code AS customer_code,"
        " i.code AS item_code, cl.par_level"
        " FROM contracts c JOIN customers cu ON cu.id = c.customer_id"
        " JOIN contract_lines cl ON cl.contract_id = c.id"
        " JOIN items i ON i.id = cl.item_id"
        " WHERE c.status = 'active' AND NOT EXISTS ("
        "  SELECT 1 FROM textile_specs s WHERE s.item_id = i.id"
        "  AND s.status IN ('approved', 'superseded')"
        "  AND s.effective_from <= ?"
        "  AND (s.effective_to IS NULL OR s.effective_to >= ?))"
        " ORDER BY c.code, i.code",
        (day, day),
    )
