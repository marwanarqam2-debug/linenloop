"""Doctor checks for ESG reporting.

Failures are broken invariants the domain enforces on write --
report totals that do not match their included lines, statement
runs whose statements do not sum to the report total, signed
disclosure items assessed and signed by the same person, targets
whose arithmetic does not hold. Warnings are states an operator
should clear: reports carrying unfactored or uncategorised
emissions, open major findings, evidence packs sealed over a
waiver, targets with no progress recorded.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "esg_reports",
        "esg_report_line_totals",
        "SELECT COUNT(*) AS n FROM esg_reports r WHERE r.total_grams_milli <> "
        "COALESCE((SELECT SUM(grams_milli) FROM esg_report_lines l "
        "WHERE l.report_id = r.id AND l.included = 1), 0)",
        "report totals match their included lines",
        "{n} ESG report(s) whose total does not match their included lines",
    ),
    fail(
        "esg_reports",
        "esg_report_scope_totals",
        "SELECT COUNT(*) AS n FROM esg_reports r "
        "JOIN esg_report_definitions d ON d.id = r.definition_id "
        "WHERE r.total_grams_milli <> "
        "(CASE WHEN d.included_scopes LIKE '%1%' THEN r.scope1_grams_milli ELSE 0 END) "
        "+ (CASE WHEN d.included_scopes LIKE '%2%' THEN r.scope2_grams_milli ELSE 0 END) "
        "+ (CASE WHEN d.included_scopes LIKE '%3%' THEN r.scope3_grams_milli ELSE 0 END)",
        "report totals match their included scope totals",
        "{n} ESG report(s) whose scope totals do not make the total",
    ),
    fail(
        "esg_report_lines",
        "esg_line_factor_provenance",
        "SELECT COUNT(*) AS n FROM esg_report_lines WHERE grams_milli <> 0 "
        "AND (factor_grams_per_unit IS NULL OR factor_source = '' "
        "OR factor_effective_from = '')",
        "every factored line snapshots its factor provenance",
        "{n} report line(s) with grams but no factor provenance",
    ),
    fail(
        "esg_statement_runs",
        "esg_statement_reconciliation",
        "SELECT COUNT(*) AS n FROM esg_statement_runs run "
        "JOIN esg_reports r ON r.id = run.report_id "
        "WHERE run.allocated_grams_milli <> run.total_grams_milli "
        "OR run.total_grams_milli <> r.total_grams_milli "
        "OR COALESCE((SELECT SUM(allocated_grams_milli) FROM esg_customer_statements s "
        "WHERE s.run_id = run.id), 0) <> run.total_grams_milli",
        "customer statements reconcile to report totals exactly",
        "{n} statement run(s) that do not reconcile to their report",
    ),
    fail(
        "esg_disclosure_assessments",
        "esg_signoff_segregation",
        "SELECT COUNT(*) AS n FROM esg_disclosure_assessments "
        "WHERE signoff_status = 'signed' AND signed_by = assessed_by",
        "disclosure sign-off is segregated from assessment",
        "{n} disclosure item(s) signed by their own assessor",
    ),
    fail(
        "esg_targets",
        "esg_target_arithmetic",
        "SELECT COUNT(*) AS n FROM esg_targets WHERE base_grams_milli <= 0 "
        "OR target_year <= base_year OR reduction_bps NOT BETWEEN 1 AND 10000 "
        "OR target_grams_milli < 0 OR target_grams_milli > base_grams_milli",
        "target bases, years and reductions are in range",
        "{n} ESG target(s) with out-of-range arithmetic",
    ),
    fail(
        "esg_evidence_packs",
        "esg_pack_item_counts",
        "SELECT COUNT(*) AS n FROM esg_evidence_packs p WHERE p.items_count <> "
        "(SELECT COUNT(*) FROM esg_evidence_items i WHERE i.pack_id = p.id)",
        "evidence pack item counts match their manifests",
        "{n} evidence pack(s) whose item count does not match",
    ),
    fail(
        "esg_assurance_findings",
        "esg_finding_closure",
        "SELECT COUNT(*) AS n FROM esg_assurance_findings WHERE status = 'closed' "
        "AND NOT EXISTS (SELECT 1 FROM esg_finding_responses fr "
        "WHERE fr.finding_id = esg_assurance_findings.id)",
        "closed findings carry a management response",
        "{n} closed finding(s) without a management response",
    ),
    warn(
        "esg_reports",
        "esg_reports_incomplete",
        "SELECT COUNT(*) AS n FROM esg_reports WHERE status <> 'superseded' "
        "AND (unfactored_kinds <> '' OR uncategorised_grams_milli > 0)",
        "no live report carries unfactored or uncategorised emissions",
        "{n} ESG report(s) with unfactored or uncategorised emissions",
    ),
    warn(
        "esg_assurance_findings",
        "esg_major_findings_open",
        "SELECT COUNT(*) AS n FROM esg_assurance_findings WHERE severity = 'major' "
        "AND status IN ('open', 'responded')",
        "no open major assurance findings",
        "{n} open major assurance finding(s)",
    ),
    warn(
        "esg_evidence_packs",
        "esg_packs_sealed_with_waiver",
        "SELECT COUNT(*) AS n FROM esg_evidence_packs WHERE status = 'sealed' "
        "AND waiver_reason <> ''",
        "no evidence pack sealed over a completeness waiver",
        "{n} evidence pack(s) sealed over a waiver",
    ),
    warn(
        "esg_targets",
        "esg_targets_without_progress",
        "SELECT COUNT(*) AS n FROM esg_targets t WHERE t.status = 'active' "
        "AND NOT EXISTS (SELECT 1 FROM esg_target_progress p WHERE p.target_id = t.id)",
        "every active target has progress recorded",
        "{n} active ESG target(s) with no progress recorded",
    ),
    warn(
        "esg_reports",
        "esg_reports_draft",
        "SELECT COUNT(*) AS n FROM esg_reports WHERE status = 'draft'",
        "no ESG reports awaiting finalisation",
        "{n} draft ESG report(s) awaiting finalisation",
    ),
)


def esg_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
