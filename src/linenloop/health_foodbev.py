"""Doctor checks for food & beverage: programmes, hygiene, billing.

Failures are broken invariants the domain enforces on write --
shares over-allocated, a site in two groups, closed service days
that do not account for their pieces, billing lines that do not
sum to the run, overlapping active seasons, scored items above
their maximum. Warnings are operator states: open service days,
open corrective actions, recorded soil assessments awaiting a
decision, disputed losses, incomplete group shares.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "restaurant_group_sites",
        "fb_group_shares_over",
        "SELECT COUNT(*) AS n FROM (SELECT group_id FROM restaurant_group_sites"
        " WHERE status = 'active' GROUP BY group_id HAVING SUM(share_bps) > 10000)",
        "group shares never exceed 10000 bps",
        "{n} group(s) over-allocated beyond 10000 bps",
    ),
    fail(
        "restaurant_group_sites",
        "fb_site_two_groups",
        "SELECT COUNT(*) AS n FROM (SELECT site_id FROM restaurant_group_sites"
        " WHERE status = 'active' GROUP BY site_id HAVING COUNT(*) > 1)",
        "a site belongs to at most one active group",
        "{n} site(s) in more than one active group",
    ),
    warn(
        "restaurant_groups",
        "fb_group_shares_incomplete",
        "SELECT COUNT(*) AS n FROM restaurant_groups g WHERE g.status = 'active'"
        " AND EXISTS (SELECT 1 FROM restaurant_group_sites m WHERE m.group_id = g.id"
        " AND m.status = 'active')"
        " AND COALESCE((SELECT SUM(share_bps) FROM restaurant_group_sites m"
        " WHERE m.group_id = g.id AND m.status = 'active'), 0) <> 10000",
        "active groups with members have complete shares",
        "{n} group(s) with incomplete member shares",
    ),
    fail(
        "fb_programmes",
        "fb_programme_shape",
        "SELECT COUNT(*) AS n FROM fb_programmes WHERE covers_per_day <= 0"
        " OR par_days <= 0 OR (ends_on IS NOT NULL AND ends_on < starts_on)",
        "programmes state positive covers, par days and sane dates",
        "{n} programme(s) malformed",
    ),
    fail(
        "fb_programme_lines",
        "fb_programme_line_shape",
        "SELECT COUNT(*) AS n FROM fb_programme_lines"
        " WHERE pieces_per_cover_milli <= 0 OR buffer_bps < 0 OR buffer_bps > 10000",
        "programme lines state positive pieces per cover and bounded buffers",
        "{n} programme line(s) malformed",
    ),
    fail(
        "fb_service_days",
        "fb_service_day_accounting",
        "SELECT COUNT(*) AS n FROM fb_service_days WHERE status = 'closed'"
        " AND returned_soiled + returned_clean + missing_pieces <> sets_issued",
        "closed service days account for every issued piece",
        "{n} closed service day(s) do not account for their pieces",
    ),
    warn(
        "fb_service_days",
        "fb_service_days_open",
        "SELECT COUNT(*) AS n FROM fb_service_days WHERE status = 'open'",
        "no service days left open",
        "{n} service day(s) still open",
    ),
    fail(
        "chef_assignments",
        "chef_assignment_duplicates",
        "SELECT COUNT(*) AS n FROM (SELECT wearer_id, item_id FROM chef_assignments"
        " WHERE status IN ('active', 'paused') GROUP BY wearer_id, item_id"
        " HAVING COUNT(*) > 1)",
        "one live chef assignment per wearer and item",
        "{n} wearer/item pair(s) with duplicate assignments",
    ),
    fail(
        "chef_exchanges",
        "chef_exchange_shape",
        "SELECT COUNT(*) AS n FROM chef_exchanges WHERE missing_sets < 0"
        " OR missing_charge_cents < 0 OR sets_returned_soiled < 0"
        " OR sets_issued_clean < 0",
        "chef exchanges record non-negative sets and charges",
        "{n} chef exchange(s) malformed",
    ),
    fail(
        "hygiene_audit_items",
        "hygiene_item_scores",
        "SELECT COUNT(*) AS n FROM hygiene_audit_items"
        " WHERE max_points <= 0 OR (score_points IS NOT NULL"
        " AND (score_points < 0 OR score_points > max_points))",
        "checklist scores stay within their item maximum",
        "{n} checklist item(s) scored out of range",
    ),
    fail(
        "hygiene_audits",
        "hygiene_completed_shape",
        "SELECT COUNT(*) AS n FROM hygiene_audits WHERE status = 'completed'"
        " AND (outcome IS NULL OR score_bps IS NULL OR completed_on IS NULL"
        " OR EXISTS (SELECT 1 FROM hygiene_audit_items i WHERE i.audit_id ="
        " hygiene_audits.id AND i.score_points IS NULL))",
        "completed audits carry an outcome, a score and full scoring",
        "{n} completed audit(s) incomplete",
    ),
    warn(
        "hygiene_actions",
        "hygiene_actions_open",
        "SELECT COUNT(*) AS n FROM hygiene_actions WHERE status = 'open'",
        "no open corrective actions",
        "{n} corrective action(s) still open",
    ),
    warn(
        "soil_assessments",
        "soil_assessments_pending",
        "SELECT COUNT(*) AS n FROM soil_assessments WHERE status = 'recorded'",
        "no soil assessments awaiting a decision",
        "{n} soil assessment(s) recorded but not applied or rejected",
    ),
    fail(
        "fb_loss_events",
        "fb_loss_arithmetic",
        "SELECT COUNT(*) AS n FROM fb_loss_events WHERE quantity <= 0"
        " OR discovered_on < occurred_on OR charge_cents < 0"
        " OR charge_bps < 0 OR charge_bps > 10000",
        "loss events state sane quantities, dates and shares",
        "{n} loss event(s) malformed",
    ),
    warn(
        "fb_loss_events",
        "fb_losses_disputed",
        "SELECT COUNT(*) AS n FROM fb_loss_events WHERE status = 'disputed'",
        "no disputed losses",
        "{n} disputed loss event(s) awaiting resolution",
    ),
    fail(
        "fb_menu_seasons",
        "fb_season_overlap",
        "SELECT COUNT(*) AS n FROM fb_menu_seasons a JOIN fb_menu_seasons b"
        " ON b.programme_id = a.programme_id AND b.id > a.id"
        " WHERE a.status = 'active' AND b.status = 'active'"
        " AND a.starts_on <= b.ends_on AND b.starts_on <= a.ends_on",
        "active menu seasons never overlap for a programme",
        "{n} overlapping active season pair(s)",
    ),
    fail(
        "fb_billing_runs",
        "fb_billing_reconciliation",
        "SELECT COUNT(*) AS n FROM fb_billing_runs r WHERE"
        " r.usage_cents - r.discount_cents + r.fixed_fee_cents <> r.total_cents"
        " OR COALESCE((SELECT SUM(total_cents) FROM fb_billing_lines l"
        " WHERE l.run_id = r.id), 0) <> r.total_cents",
        "billing runs and their site lines reconcile to the cent",
        "{n} billing run(s) do not reconcile",
    ),
    fail(
        "fb_billing_lines",
        "fb_billing_line_arithmetic",
        "SELECT COUNT(*) AS n FROM fb_billing_lines"
        " WHERE usage_cents - discount_cents + fixed_fee_cents <> total_cents",
        "billing lines add up",
        "{n} billing line(s) do not add up",
    ),
)


def foodbev_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
