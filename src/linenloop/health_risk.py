"""Doctor checks for risk, continuity, insurance, audit and compliance.

Broken invariants (scores out of range, residual above inherent,
paid-plus-reserve above cover, malformed evidence hashes, completions
missing required evidence/attestation) fail; operational staleness
(overdue reviews, appetite breaches, stale plans, overdue findings
and occurrences, policies past expiry still marked active) warns, so
the doctor stays usable on a database that is merely behind.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check

_CHECKS: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "risk_scores_invalid",
        "SELECT COUNT(*) AS n FROM risk_entries WHERE inherent_likelihood NOT BETWEEN 1 AND 5"
        " OR inherent_impact NOT BETWEEN 1 AND 5 OR residual_likelihood NOT BETWEEN 1 AND 5"
        " OR residual_impact NOT BETWEEN 1 AND 5"
        " OR residual_likelihood * residual_impact"
        " > inherent_likelihood * inherent_impact",
        "every risk score is in range with residual at or below inherent",
        "{n} risk(s) with invalid or inverted scores",
        "fail",
    ),
    (
        "risk_appetite_breaches",
        "SELECT COUNT(*) AS n FROM risk_entries r"
        " JOIN risk_appetite a ON a.category = r.category"
        " WHERE r.status IN ('open', 'monitoring', 'accepted')"
        " AND r.residual_likelihood * r.residual_impact > a.max_residual_score",
        "no live risk breaches its category appetite",
        "{n} live risk(s) breach category appetite",
        "warn",
    ),
    (
        "risk_reviews_overdue",
        "SELECT COUNT(*) AS n FROM risk_entries"
        " WHERE status IN ('open', 'monitoring', 'accepted')"
        " AND review_due_on < date('now')",
        "no live risk is overdue for review",
        "{n} live risk(s) overdue for review",
        "warn",
    ),
    (
        "risk_controls_failed",
        "SELECT COUNT(*) AS n FROM risk_controls"
        " WHERE status = 'active' AND last_test_result = 'fail'",
        "no active control last tested as failed",
        "{n} active control(s) last tested as failed",
        "warn",
    ),
    (
        "bcp_plans_stale",
        "SELECT COUNT(*) AS n FROM bcp_plans WHERE status = 'active'"
        " AND review_due_on < date('now')",
        "every active continuity plan is in review date",
        "{n} active continuity plan(s) past review date",
        "warn",
    ),
    (
        "bcp_findings_overdue_critical",
        "SELECT COUNT(*) AS n FROM bcp_findings"
        " WHERE status IN ('open', 'in_progress') AND severity = 'critical'"
        " AND due_on < date('now')",
        "no critical exercise finding is overdue",
        "{n} critical exercise finding(s) overdue",
        "warn",
    ),
    (
        "insurance_policies_expired_active",
        "SELECT COUNT(*) AS n FROM insurance_policies"
        " WHERE status = 'active' AND ends_on < date('now')",
        "no expired policy is still marked active",
        "{n} expired policy(ies) still marked active",
        "warn",
    ),
    (
        "insurance_claims_over_cover",
        "SELECT COUNT(*) AS n FROM corporate_insurance_claims cc"
        " JOIN insurance_policies pol ON pol.id = cc.policy_id"
        " WHERE cc.paid_cents + cc.reserve_cents > pol.cover_limit_cents"
        " OR cc.recovered_cents > cc.paid_cents",
        "every corporate claim sits within its policy cover",
        "{n} corporate claim(s) exceed cover or recoveries exceed payments",
        "fail",
    ),
    (
        "audit_findings_overdue_critical",
        "SELECT COUNT(*) AS n FROM audit_findings"
        " WHERE status NOT IN ('verified_closed', 'accepted_risk')"
        " AND severity = 'critical' AND due_on < date('now')",
        "no critical audit finding is overdue",
        "{n} critical audit finding(s) overdue",
        "warn",
    ),
    (
        "compliance_occurrences_overdue",
        "SELECT COUNT(*) AS n FROM compliance_occurrences"
        " WHERE status = 'pending' AND due_on < date('now')",
        "no compliance occurrence is overdue",
        "{n} compliance occurrence(s) overdue",
        "warn",
    ),
    (
        "compliance_completions_unproven",
        "SELECT COUNT(*) AS n FROM compliance_occurrences occ"
        " JOIN compliance_obligations o ON o.id = occ.obligation_id"
        " WHERE occ.status = 'completed' AND ("
        " (o.evidence_required = 1 AND NOT EXISTS"
        "   (SELECT 1 FROM compliance_evidence e WHERE e.occurrence_id = occ.id))"
        " OR (o.attestation_required = 1 AND occ.attestation = ''))",
        "every completed occurrence carries its required evidence/attestation",
        "{n} completed occurrence(s) missing required evidence or attestation",
        "fail",
    ),
    (
        "compliance_evidence_hashes",
        "SELECT COUNT(*) AS n FROM compliance_evidence"
        " WHERE length(sha256) != 64 OR sha256 GLOB '*[^0-9a-f]*' OR size_bytes <= 0",
        "every evidence record carries a valid hash and size",
        "{n} evidence record(s) with malformed hash or size",
        "fail",
    ),
)


def risk_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "risk_entries" not in table_set:
        return checks
    for name, sql, ok, bad, status in _CHECKS:
        count_check(db, checks, name, sql, ok, bad, status=status)
    return checks
