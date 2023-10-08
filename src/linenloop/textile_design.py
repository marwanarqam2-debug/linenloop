"""Design feedback: field failures aggregated, changes measured.

Inspectors, repair benches and lab gates each see part of how cloth
fails in service. ``failure_modes`` joins those signals into one
Pareto per item so the dominant failure is a number, not an anecdote.
A design proposal then commits to a baseline rate and a target, moves
through review and implementation, and is measured against field data
afterwards -- a change that cannot show its before/after has not
finished, however good it felt in the meeting.
"""

from __future__ import annotations

from datetime import date

from linenloop import textile_common as tc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.defects import DEFECT_CATEGORIES
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.inspections import get_inspection
from linenloop.items import get_item
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, list_coded
from linenloop.repairs import get_repair_order
from linenloop.textile_lab import get_lab_test

FAILURE_MODES = (*DEFECT_CATEGORIES, "shrinkage", "colour_loss", "strength_loss")
PROPOSAL_STATUSES = (
    "proposed",
    "under_review",
    "approved",
    "rejected",
    "implemented",
    "measured",
    "withdrawn",
)
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "proposed": ("under_review", "withdrawn"),
    "under_review": ("approved", "rejected", "withdrawn"),
    "approved": ("implemented", "withdrawn"),
    "rejected": (),
    "implemented": ("measured",),
    "measured": (),
    "withdrawn": (),
}
_SEVERITY_WEIGHT = {"critical": 3, "major": 2, "minor": 1}
_EVIDENCE_SOURCES = ("inspection", "repair_order", "lab_test")


def failure_modes(
    db: Database,
    item_code: str | None = None,
    period_start: str | None = None,
    period_end: str | None = None,
) -> list[Row]:
    """Pareto of defect categories from inspections, severity-weighted.

    Rates are defects per inspected sample piece in basis points, so
    items inspected at different volumes still compare; share and
    cumulative share give the classic Pareto reading.
    """
    item_id = int(get_item(db, item_code)["id"]) if item_code else None
    start = v.parse_date(period_start, "period start").isoformat() if period_start else None
    end = v.parse_date(period_end, "period end").isoformat() if period_end else None
    if start and end and end < start:
        raise ValidationError("period end must not be before period start")
    sampled = db.query_one(
        "SELECT COALESCE(SUM(sample_size), 0) AS n FROM inspections"
        " WHERE (? IS NULL OR item_id = ?)"
        " AND (? IS NULL OR inspected_on >= ?) AND (? IS NULL OR inspected_on <= ?)",
        (item_id, item_id, start, start, end, end),
    )
    sample_total = int(sampled["n"]) if sampled else 0
    rows = db.query(
        "SELECT d.category AS failure_mode, SUM(x.quantity) AS quantity,"
        " COUNT(DISTINCT x.inspection_id) AS inspections,"
        " SUM(x.quantity * CASE d.severity WHEN 'critical' THEN 3"
        " WHEN 'major' THEN 2 ELSE 1 END) AS weighted_score"
        " FROM inspection_defects x"
        " JOIN inspections i ON i.id = x.inspection_id"
        " JOIN defect_codes d ON d.id = x.defect_code_id"
        " WHERE (? IS NULL OR i.item_id = ?)"
        " AND (? IS NULL OR i.inspected_on >= ?) AND (? IS NULL OR i.inspected_on <= ?)"
        " GROUP BY d.category ORDER BY weighted_score DESC, d.category",
        (item_id, item_id, start, start, end, end),
    )
    total = sum(int(r["quantity"]) for r in rows)
    cumulative = 0
    for row in rows:
        cumulative += int(row["quantity"])
        row["share_bps"] = tc.share_bps(int(row["quantity"]), total)
        row["cumulative_bps"] = tc.share_bps(cumulative, total)
        row["rate_bps"] = tc.share_bps(int(row["quantity"]), sample_total)
        row["sampled"] = sample_total
    return rows


def field_signals(db: Database, item_code: str) -> Row:
    """The non-inspection signals for one item: bench and lab outcomes."""
    item = get_item(db, item_code)
    repairs = db.query_one(
        "SELECT COALESCE(SUM(repaired_quantity), 0) AS repaired,"
        " COALESCE(SUM(condemned_quantity), 0) AS condemned FROM repair_lines"
        " WHERE item_id = ?",
        (item["id"],),
    )
    lab = db.query_one(
        "SELECT COUNT(*) AS tests, SUM(t.verdict = 'fail') AS failed"
        " FROM textile_lab_tests t JOIN textile_specs s ON s.id = t.spec_id"
        " WHERE s.item_id = ?",
        (item["id"],),
    )
    repairs = repairs or {"repaired": 0, "condemned": 0}
    lab = lab or {"tests": 0, "failed": 0}
    inspected = int(repairs["repaired"]) + int(repairs["condemned"])
    return {
        "item_code": item_code,
        "repaired": int(repairs["repaired"]),
        "condemned": int(repairs["condemned"]),
        "condemned_bps": tc.share_bps(int(repairs["condemned"]), inspected),
        "lab_tests": int(lab["tests"]),
        "lab_failed": int(lab["failed"] or 0),
        "lab_failure_bps": tc.share_bps(int(lab["failed"] or 0), int(lab["tests"])),
        "top_failure_modes": failure_modes(db, item_code)[:3],
    }


@mutation
def add_proposal(
    db: Database,
    actor: str,
    code: str,
    item_code: str,
    title: str,
    failure_mode: str,
    baseline_rate_bps: int,
    target_rate_bps: int,
    spec_code: str | None = None,
    owner: str = "",
    notes: str = "",
) -> Row:
    code = v.require_code(code, "proposal code")
    ensure_new_code(db, "textile_design_proposals", code, "design proposal")
    item = get_item(db, item_code)
    baseline = v.require_int(baseline_rate_bps, "baseline rate bps", 1, 10000)
    target = v.require_int(target_rate_bps, "target rate bps", 0, 10000)
    if target >= baseline:
        raise ValidationError("target rate must be below the baseline rate")
    spec_id: int | None = None
    if spec_code:
        spec = tc.spec_row(db, spec_code)
        if int(spec["item_id"]) != int(item["id"]):
            raise ConflictError(f"spec {spec_code} is not a spec for item {item_code}")
        spec_id = int(spec["id"])
    cursor = db.execute(
        "INSERT INTO textile_design_proposals (code, item_id, spec_id, title,"
        " failure_mode, baseline_rate_bps, target_rate_bps, owner, notes, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            item["id"],
            spec_id,
            v.require_text(title, "title"),
            v.require_choice(failure_mode, FAILURE_MODES, "failure mode"),
            baseline,
            target,
            v.optional_text(owner, "owner", 100),
            v.optional_text(notes, "notes"),
            actor,
            utc_now(),
        ),
    )
    proposal_id = int(cursor.lastrowid or 0)
    db.audit(actor, "textile.proposal_add", "textile_proposal", proposal_id, {"code": code})
    return get_proposal(db, code)


def get_proposal(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT p.*, i.code AS item_code, s.code AS spec_code"
        " FROM textile_design_proposals p JOIN items i ON i.id = p.item_id"
        " LEFT JOIN textile_specs s ON s.id = p.spec_id WHERE p.code = ?",
        code,
        "design proposal",
        "proposal code",
    )
    row["evidence"] = db.query(
        "SELECT source_kind, source_code, quantity, observed_on"
        " FROM textile_proposal_evidence WHERE proposal_id = ? ORDER BY observed_on, id",
        (row["id"],),
    )
    measured = row["measured_rate_bps"]
    row["improvement_bps"] = (
        tc.share_bps(int(row["baseline_rate_bps"]) - int(measured), int(row["baseline_rate_bps"]))
        if measured is not None
        else None
    )
    row["target_met"] = bool(measured is not None and int(measured) <= int(row["target_rate_bps"]))
    return row


def list_proposals(
    db: Database,
    item_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, PROPOSAL_STATUSES)
    item_id = int(get_item(db, item_code)["id"]) if item_code else None
    return list_coded(
        db, "textile_design_proposals", limit, ("item_id", item_id), ("status", status)
    )


@mutation
def set_proposal_status(
    db: Database,
    actor: str,
    code: str,
    status: str,
    on: str | None = None,
    measured_rate_bps: int | None = None,
) -> Row:
    """Move a proposal through its lifecycle; measuring needs a rate.

    The measured rate may be supplied, or derived from inspections of
    the item in the proposal's failure category since implementation
    -- defects per sampled piece, the same basis as the baseline.
    """
    proposal = get_proposal(db, code)
    status = v.require_choice(status, PROPOSAL_STATUSES, "status")
    check_transition(str(proposal["status"]), status, _TRANSITIONS, "design proposal", code)
    day = v.parse_date(on, "on") if on else date.today()
    if status == "implemented":
        db.execute(
            "UPDATE textile_design_proposals SET status = ?, implemented_on = ? WHERE id = ?",
            (status, day.isoformat(), proposal["id"]),
        )
    elif status == "measured":
        rate = measured_rate_bps
        if rate is None:
            rate = _field_rate(db, proposal, day)
        rate = v.require_int(rate, "measured rate bps", 0, 10000)
        baseline = int(proposal["baseline_rate_bps"])
        outcome = "improved" if rate < baseline else ("worse" if rate > baseline else "no_change")
        db.execute(
            "UPDATE textile_design_proposals SET status = ?, measured_rate_bps = ?,"
            " measured_on = ?, outcome = ? WHERE id = ?",
            (status, rate, day.isoformat(), outcome, proposal["id"]),
        )
    else:
        if measured_rate_bps is not None:
            raise ValidationError("a measured rate only belongs to the measured step")
        db.execute(
            "UPDATE textile_design_proposals SET status = ? WHERE id = ?", (status, proposal["id"])
        )
    db.audit(
        actor,
        "textile.proposal_status",
        "textile_proposal",
        int(proposal["id"]),
        {"code": code, "from": proposal["status"], "to": status},
    )
    return get_proposal(db, code)


def _field_rate(db: Database, proposal: Row, measured_on: date) -> int:
    if proposal["failure_mode"] not in DEFECT_CATEGORIES:
        raise ValidationError(
            f"failure mode {proposal['failure_mode']} has no inspection category;"
            " supply the measured rate"
        )
    since = str(proposal["implemented_on"])
    sampled = db.query_one(
        "SELECT COALESCE(SUM(sample_size), 0) AS n FROM inspections"
        " WHERE item_id = ? AND inspected_on >= ? AND inspected_on <= ?",
        (proposal["item_id"], since, measured_on.isoformat()),
    )
    defects = db.query_one(
        "SELECT COALESCE(SUM(x.quantity), 0) AS n FROM inspection_defects x"
        " JOIN inspections i ON i.id = x.inspection_id"
        " JOIN defect_codes d ON d.id = x.defect_code_id"
        " WHERE i.item_id = ? AND d.category = ?"
        " AND i.inspected_on >= ? AND i.inspected_on <= ?",
        (proposal["item_id"], proposal["failure_mode"], since, measured_on.isoformat()),
    )
    sample_total = int(sampled["n"]) if sampled else 0
    if sample_total == 0:
        raise StateError("no inspections since implementation to measure from")
    return tc.share_bps(int(defects["n"]) if defects else 0, sample_total)


@mutation
def add_evidence(
    db: Database,
    actor: str,
    proposal_code: str,
    source_kind: str,
    source_code: str,
    quantity: int = 1,
    observed_on: str | None = None,
) -> Row:
    """Attach a real inspection, repair order or lab test as evidence."""
    proposal = get_proposal(db, proposal_code)
    if proposal["status"] in ("rejected", "withdrawn", "measured"):
        raise StateError(f"proposal {proposal_code} is {proposal['status']}; evidence closed")
    kind = v.require_choice(source_kind, _EVIDENCE_SOURCES, "source kind")
    if kind == "inspection":
        get_inspection(db, source_code)
    elif kind == "repair_order":
        get_repair_order(db, source_code)
    else:
        get_lab_test(db, source_code)
    day = v.parse_date(observed_on, "observed on") if observed_on else date.today()
    duplicate = db.query_one(
        "SELECT id FROM textile_proposal_evidence WHERE proposal_id = ?"
        " AND source_kind = ? AND source_code = ?",
        (proposal["id"], kind, source_code),
    )
    if duplicate is not None:
        raise ConflictError(f"{kind} {source_code} is already evidence for {proposal_code}")
    db.execute(
        "INSERT INTO textile_proposal_evidence (proposal_id, source_kind, source_code,"
        " quantity, observed_on, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            proposal["id"],
            kind,
            source_code,
            v.require_int(quantity, "quantity", 1, 1000000),
            day.isoformat(),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "textile.proposal_evidence",
        "textile_proposal",
        int(proposal["id"]),
        {"code": proposal_code, "source": f"{kind}:{source_code}"},
    )
    return get_proposal(db, proposal_code)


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
