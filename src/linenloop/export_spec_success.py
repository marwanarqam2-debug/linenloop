"""Customer-success tables. Composed into the snapshot spec.

Parents before children: templates before their tasks and plans,
plans before plan tasks, reference customers before their visits.
Health and churn history travel with an export on purpose -- a
restored database that forgot why a customer was flagged at risk
would silently reset the success team's memory. QBR pack content
travels too, hash included, so the pack shown to a customer stays
reproducible after a restore.
"""

from __future__ import annotations

_CODED = ("id", "code")
_ACTOR_CREATED = ("actor", "created_at")
_STATUS_CREATED = ("status", "created_at")

TABLES: dict[str, tuple[str, ...]] = {
    "onboarding_templates": (*_CODED, "name", "customer_kind", "status", *_ACTOR_CREATED),
    "onboarding_template_tasks": (
        "id",
        "template_id",
        "seq",
        "title",
        "owner_role",
        "due_offset_days",
        "required",
        "gate",
    ),
    "onboarding_plans": (
        *_CODED,
        "template_id",
        "customer_id",
        "contract_id",
        "starts_on",
        "target_go_live_on",
        "status",
        "actor",
        "created_at",
        "completed_on",
    ),
    "onboarding_tasks": (
        "id",
        "plan_id",
        "seq",
        "title",
        "owner_role",
        "owner",
        "due_on",
        "required",
        "gate",
        "status",
        "completed_on",
        "completed_by",
        "note",
    ),
    "health_score_configs": (
        *_CODED,
        "name",
        "otif_weight_bps",
        "complaints_weight_bps",
        "payment_weight_bps",
        "usage_weight_bps",
        "engagement_weight_bps",
        "status",
        *_ACTOR_CREATED,
    ),
    "health_snapshots": (
        *_CODED,
        "customer_id",
        "contract_id",
        "config_code",
        "period_start",
        "period_end",
        "score",
        "band",
        "components",
        "facts",
        *_ACTOR_CREATED,
    ),
    "churn_assessments": (
        *_CODED,
        "customer_id",
        "assessed_on",
        "points",
        "band",
        "factors",
        *_ACTOR_CREATED,
    ),
    "qbr_packs": (
        *_CODED,
        "customer_id",
        "quarter",
        "period_start",
        "period_end",
        "format",
        "title",
        "content",
        "content_hash",
        "summary",
        *_ACTOR_CREATED,
    ),
    "reference_customers": (
        *_CODED,
        "customer_id",
        "consent_status",
        "consent_on",
        "consent_expires_on",
        "max_visits_per_quarter",
        "cooldown_days",
        "contact_name",
        "notes",
        "status",
        *_ACTOR_CREATED,
    ),
    "reference_visits": (
        *_CODED,
        "reference_id",
        "prospect_customer_id",
        "prospect_name",
        "requested_on",
        "scheduled_on",
        "status",
        "visitors",
        "feedback_score",
        "feedback",
        "outcome",
        "actor",
        "created_at",
        "completed_on",
    ),
}
