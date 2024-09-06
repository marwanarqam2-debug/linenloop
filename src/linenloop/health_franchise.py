"""Doctor checks for franchise & network.

Failures are broken invariants the domain enforces on write --
exclusive grants overlapping another grant, two operators assigned to
one plant at once, statements whose due does not split into royalty
plus marketing, allocations that do not sum to their pool, payments
pointing at both targets or neither, a marketing fund below zero.
Warnings are states an operator should clear: arrears, open critical
findings, agreements in their notice window with no renewal drafted,
opening projects past target.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "franchise_territory_grants",
        "franchise_exclusive_grant_overlap",
        "SELECT COUNT(*) AS n FROM franchise_territory_grants a "
        "JOIN franchise_territory_grants b ON b.territory_id = a.territory_id "
        "AND b.id > a.id AND b.agreement_id != a.agreement_id "
        "AND (a.exclusivity = 'exclusive' OR b.exclusivity = 'exclusive') "
        "AND a.starts_on <= COALESCE(b.ended_on, b.ends_on) "
        "AND b.starts_on <= COALESCE(a.ended_on, a.ends_on)",
        "no exclusive territory grant overlaps another franchisee's grant",
        "{n} exclusive grant pair(s) overlap",
    ),
    fail(
        "franchise_plant_assignments",
        "franchise_plant_double_operator",
        "SELECT COUNT(*) AS n FROM franchise_plant_assignments a "
        "JOIN franchise_plant_assignments b ON b.plant_id = a.plant_id "
        "AND b.id > a.id AND b.agreement_id != a.agreement_id "
        "AND a.starts_on <= COALESCE(b.ended_on, b.ends_on) "
        "AND b.starts_on <= COALESCE(a.ended_on, a.ends_on)",
        "no plant has two franchise operators at once",
        "{n} plant assignment pair(s) overlap",
    ),
    fail(
        "royalty_statements",
        "royalty_statement_arithmetic",
        "SELECT COUNT(*) AS n FROM royalty_statements WHERE "
        "royalty_due_cents + marketing_due_cents != total_due_cents "
        "OR royalty_due_cents < computed_royalty_cents "
        "OR royalty_due_cents < minimum_prorated_cents "
        "OR paid_cents < 0 OR paid_cents > total_due_cents "
        "OR base_cents < 0 OR base_cents > gross_cents",
        "statement dues split exactly and payments never exceed them",
        "{n} royalty statement(s) do not add up",
    ),
    fail(
        "royalty_statements",
        "royalty_statement_duplicates",
        "SELECT COUNT(*) AS n FROM (SELECT agreement_id, period_start "
        "FROM royalty_statements WHERE status != 'void' "
        "GROUP BY agreement_id, period_start HAVING COUNT(*) > 1)",
        "one live statement per agreement per month",
        "{n} agreement month(s) have duplicate statements",
    ),
    fail(
        "marketing_fund_entries",
        "marketing_fund_negative",
        "SELECT CASE WHEN COALESCE(SUM(amount_cents), 0) < 0 THEN 1 ELSE 0 END AS n "
        "FROM marketing_fund_entries",
        "the marketing fund balance is never negative",
        "the marketing fund is overdrawn",
    ),
    fail(
        "marketing_fund_entries",
        "marketing_fund_reconciliation",
        "SELECT CASE WHEN COALESCE((SELECT SUM(amount_cents) "
        "FROM marketing_fund_entries WHERE kind = 'contribution'), 0) "
        "+ COALESCE((SELECT SUM(amount_cents) FROM marketing_fund_entries "
        "WHERE kind = 'adjustment' AND statement_id IS NOT NULL), 0) "
        "!= COALESCE((SELECT SUM(marketing_due_cents) FROM royalty_statements "
        "WHERE status IN ('issued', 'paid')), 0) THEN 1 ELSE 0 END AS n",
        "fund contributions reconcile to issued statements' marketing dues",
        "marketing fund contributions do not reconcile to statements",
    ),
    fail(
        "shared_service_allocations",
        "shared_allocation_sums",
        "SELECT COUNT(*) AS n FROM shared_service_pools p "
        "WHERE p.status IN ('allocated', 'issued', 'paid') AND "
        "COALESCE((SELECT SUM(amount_cents) FROM shared_service_allocations a "
        "WHERE a.pool_id = p.id AND a.status != 'void'), 0) != p.total_cents",
        "allocations sum to their pool total to the cent",
        "{n} shared-service pool(s) do not allocate exactly",
    ),
    fail(
        "franchise_payments",
        "franchise_payment_targets",
        "SELECT COUNT(*) AS n FROM franchise_payments WHERE amount_cents <= 0 "
        "OR (target_kind = 'statement' AND (statement_id IS NULL "
        "OR allocation_id IS NOT NULL)) "
        "OR (target_kind = 'allocation' AND (allocation_id IS NULL "
        "OR statement_id IS NOT NULL)) "
        "OR target_kind NOT IN ('statement', 'allocation')",
        "every payment names exactly one target and a positive amount",
        "{n} franchise payment(s) are malformed",
    ),
    fail(
        "franchise_audit_findings",
        "franchise_finding_cure_dates",
        "SELECT COUNT(*) AS n FROM franchise_audit_findings WHERE "
        "due_on < raised_on OR cure_days < 1 "
        "OR (status = 'cured' AND (cured_on IS NULL OR evidence_ref = '')) "
        "OR (status = 'waived' AND (severity = 'critical' OR waive_reason = ''))",
        "findings carry real cure dates; cures cite evidence; criticals are never waived",
        "{n} audit finding(s) break the cure rules",
    ),
    fail(
        "franchise_audits",
        "franchise_audit_outcomes",
        "SELECT COUNT(*) AS n FROM franchise_audits WHERE status = 'completed' AND "
        "(score_bps IS NULL OR completed_on IS NULL OR outcome = '' "
        "OR (outcome = 'pass' AND score_bps < 8000) "
        "OR (outcome = 'conditional' AND (score_bps < 6000 OR score_bps >= 8000)) "
        "OR (outcome = 'fail' AND score_bps >= 6000))",
        "completed audits carry a score matching their outcome band",
        "{n} completed audit(s) have inconsistent score/outcome",
    ),
    fail(
        "franchise_transfers",
        "franchise_transfer_parties",
        "SELECT COUNT(*) AS n FROM franchise_transfers WHERE "
        "from_franchisee_id = to_franchisee_id OR fee_cents < 0 "
        "OR effective_on <= proposed_on",
        "transfers move an agreement between different franchisees",
        "{n} transfer(s) are malformed",
    ),
    fail(
        "franchise_opening_items",
        "franchise_opening_launched_incomplete",
        "SELECT COUNT(*) AS n FROM franchise_opening_projects p "
        "WHERE p.status = 'launched' AND EXISTS (SELECT 1 "
        "FROM franchise_opening_items i WHERE i.project_id = p.id "
        "AND i.required = 1 AND i.status = 'pending')",
        "launched openings completed every required checklist item",
        "{n} launched opening(s) still have pending required items",
    ),
    warn(
        "royalty_statements",
        "franchise_arrears",
        "SELECT COUNT(*) AS n FROM royalty_statements WHERE status = 'issued' "
        "AND paid_cents < total_due_cents AND due_on < date('now')",
        "no royalty statement is past due",
        "{n} royalty statement(s) past due",
    ),
    warn(
        "franchise_audit_findings",
        "franchise_critical_findings_open",
        "SELECT COUNT(*) AS n FROM franchise_audit_findings "
        "WHERE status = 'open' AND severity = 'critical'",
        "no critical audit findings are open",
        "{n} critical finding(s) open",
    ),
    warn(
        "franchise_agreements",
        "franchise_agreements_expiring",
        "SELECT COUNT(*) AS n FROM franchise_agreements a "
        "WHERE a.status = 'active' AND a.ends_on <= date('now', '+180 days') "
        "AND NOT EXISTS (SELECT 1 FROM franchise_agreements r "
        "WHERE r.predecessor_id = a.id AND r.status IN ('draft', 'active'))",
        "active agreements nearing expiry have a renewal drafted",
        "{n} active agreement(s) expire within 180 days with no renewal",
    ),
    warn(
        "franchise_opening_projects",
        "franchise_openings_overdue",
        "SELECT COUNT(*) AS n FROM franchise_opening_projects "
        "WHERE status NOT IN ('launched', 'abandoned') "
        "AND target_open_on < date('now')",
        "no opening project is past its target date",
        "{n} opening project(s) past target",
    ),
)


def franchise_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
