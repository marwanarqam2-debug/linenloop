"""Doctor checks for customer success.

Broken invariants fail: a completed plan whose gate tasks were never
done, health weights that do not sum to 10000, scores outside their
range, QBR packs whose stored hash cannot be a SHA-256. Operational
states warn: overdue gate tasks, critical churn on the latest
assessment, consent expired on an active reference, visits still
marked scheduled after their date.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, run_count_checks

_CHECKS: tuple[CountCheckSpec, ...] = (
    (
        "onboarding_plans",
        "onboarding_completed_gate_open",
        "SELECT COUNT(*) AS n FROM onboarding_plans p WHERE p.status = 'completed' "
        "AND EXISTS (SELECT 1 FROM onboarding_tasks t WHERE t.plan_id = p.id "
        "AND t.gate = 1 AND t.status != 'done')",
        "every completed onboarding plan passed its go-live gate",
        "{n} completed onboarding plan(s) with gate tasks not done",
        "fail",
    ),
    (
        "onboarding_plans",
        "onboarding_gate_overdue",
        "SELECT COUNT(*) AS n FROM onboarding_tasks t JOIN onboarding_plans p ON p.id "
        "= t.plan_id WHERE p.status = 'active' AND t.gate = 1 AND t.status IN "
        "('pending', 'blocked') AND t.due_on < date('now')",
        "no onboarding gate task is overdue",
        "{n} onboarding gate task(s) overdue",
        "warn",
    ),
    (
        "onboarding_plans",
        "onboarding_template_empty_active",
        "SELECT COUNT(*) AS n FROM onboarding_templates t WHERE t.status = 'active' "
        "AND NOT EXISTS (SELECT 1 FROM onboarding_template_tasks "
        "WHERE template_id = t.id)",
        "every active onboarding template has tasks",
        "{n} active onboarding template(s) with no tasks",
        "warn",
    ),
    (
        "health_score_configs",
        "health_config_weights",
        "SELECT COUNT(*) AS n FROM health_score_configs WHERE otif_weight_bps + "
        "complaints_weight_bps + payment_weight_bps + usage_weight_bps + "
        "engagement_weight_bps != 10000",
        "every health score config weights sum to 10000 bps",
        "{n} health score config(s) whose weights do not sum to 10000 bps",
        "fail",
    ),
    (
        "health_snapshots",
        "health_snapshot_range",
        "SELECT COUNT(*) AS n FROM health_snapshots WHERE score < 0 OR score > 100",
        "every health snapshot score is within 0-100",
        "{n} health snapshot(s) with a score outside 0-100",
        "fail",
    ),
    (
        "churn_assessments",
        "churn_latest_critical",
        "SELECT COUNT(*) AS n FROM churn_assessments a WHERE a.band = 'critical' AND "
        "a.id = (SELECT id FROM churn_assessments             WHERE customer_id = "
        "a.customer_id             ORDER BY assessed_on DESC, id DESC LIMIT 1)",
        "no customer's latest churn assessment is critical",
        "{n} customer(s) whose latest churn assessment is critical",
        "warn",
    ),
    (
        "churn_assessments",
        "churn_points_range",
        "SELECT COUNT(*) AS n FROM churn_assessments WHERE points < 0 OR points > 100",
        "every churn assessment is within 0-100 points",
        "{n} churn assessment(s) outside 0-100 points",
        "fail",
    ),
    (
        "qbr_packs",
        "qbr_pack_hash_shape",
        "SELECT COUNT(*) AS n FROM qbr_packs WHERE length(content_hash) != 64 OR content = ''",
        "every QBR pack carries content and a SHA-256 hash",
        "{n} QBR pack(s) without content or a SHA-256-shaped hash",
        "fail",
    ),
    (
        "reference_customers",
        "reference_consent_expired_active",
        "SELECT COUNT(*) AS n FROM reference_customers WHERE status = 'active' AND "
        "consent_status = 'granted' AND consent_expires_on IS NOT NULL AND "
        "consent_expires_on < date('now')",
        "no active reference has expired consent",
        "{n} active reference(s) with expired consent",
        "warn",
    ),
    (
        "reference_visits",
        "reference_visit_scheduled_past",
        "SELECT COUNT(*) AS n FROM reference_visits WHERE status = 'scheduled' AND "
        "scheduled_on < date('now')",
        "no reference visit is still scheduled in the past",
        "{n} reference visit(s) scheduled in the past and never completed",
        "warn",
    ),
    (
        "reference_visits",
        "reference_visit_without_consent",
        "SELECT COUNT(*) AS n FROM reference_visits rv JOIN reference_customers rc ON "
        "rc.id = rv.reference_id WHERE rv.status = 'scheduled' AND rc.consent_status "
        "!= 'granted'",
        "every scheduled reference visit has granted consent",
        "{n} scheduled reference visit(s) without granted consent",
        "warn",
    ),
)


def success_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    if "onboarding_plans" not in table_set:
        return []
    return run_count_checks(db, table_set, _CHECKS)
