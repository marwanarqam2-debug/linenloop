"""Doctor checks for the biddesk round.

Failures are broken invariants the domain enforces on write --
approved blocks whose current version does not reconcile, versions
approved by their author or after expiry, usage of unapproved or
expired text, opportunities whose stage disagrees with their
outcome stamps, decided scorecards whose weights do not sum to
10000 or whose decider scored them, pricing intel without a price,
ready checklists with undone required items or a preparer
approval, submitted checklists past deadline, reviews whose price
gap does not reconcile or whose win names a competitor, and
library lessons completed without a fresh approved version.
Warnings are states an operator should clear: draft blocks,
scored cards awaiting a decision, checklists in progress, open
lessons and competitors on watch.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "biddesk_blocks",
        "biddesk_block_terms",
        "SELECT COUNT(*) AS n FROM biddesk_blocks"
        " WHERE category NOT IN ('capability', 'quality', 'compliance',"
        "  'sustainability', 'pricing', 'service', 'staffing', 'transition')"
        " OR sector NOT IN ('healthcare', 'hospitality', 'education',"
        "  'industrial', 'public', 'leisure', 'all')"
        " OR current_version < 0"
        " OR (status = 'approved' AND (current_version < 1 OR approved_by = ''"
        "     OR approved_on = '' OR review_on = '' OR expires_on = ''"
        "     OR review_on >= expires_on OR NOT EXISTS"
        "     (SELECT 1 FROM biddesk_block_versions ver"
        "      WHERE ver.block_id = biddesk_blocks.id"
        "        AND ver.version_no = biddesk_blocks.current_version"
        "        AND ver.status = 'approved')))",
        "approved blocks reconcile with an approved current version",
        "{n} library block(s) with impossible terms or approval",
    ),
    fail(
        "biddesk_block_versions",
        "biddesk_version_approval",
        "SELECT COUNT(*) AS n FROM biddesk_block_versions"
        " WHERE version_no < 1 OR word_count < 0 OR review_on >= expires_on"
        " OR (status IN ('approved', 'superseded') AND (approved_by = ''"
        "     OR approved_on = '' OR approved_on >= expires_on"
        "     OR LOWER(approved_by) = LOWER(author)))"
        " OR (status = 'draft' AND approved_by <> '')",
        "versions are approved second-person before expiry",
        "{n} block version(s) with impossible approval",
    ),
    fail(
        "biddesk_block_usage",
        "biddesk_usage_provenance",
        "SELECT COUNT(*) AS n FROM biddesk_block_usage u"
        " JOIN biddesk_block_versions ver ON ver.id = u.version_id"
        " WHERE ver.status NOT IN ('approved', 'superseded')"
        " OR u.used_on >= ver.expires_on",
        "usage only ever records approved, unexpired text",
        "{n} usage row(s) of unapproved or expired text",
    ),
    fail(
        "biddesk_opportunities",
        "biddesk_opportunity_terms",
        "SELECT COUNT(*) AS n FROM biddesk_opportunities"
        " WHERE estimated_value_cents <= 0 OR contract_months < 1"
        " OR contract_months > 240 OR discovered_on > deadline_on"
        " OR win_probability_bps < 0 OR win_probability_bps > 10000"
        " OR sector NOT IN ('healthcare', 'hospitality', 'education',"
        "  'industrial', 'public', 'leisure')"
        " OR (status IN ('submitted', 'won', 'lost') AND submitted_on = '')"
        " OR (status IN ('won', 'lost') AND outcome_on = '')"
        " OR (status = 'won' AND win_probability_bps <> 10000)"
        " OR (status IN ('lost', 'no_bid', 'withdrawn')"
        "     AND win_probability_bps <> 0)",
        "opportunities carry possible terms and outcome stamps",
        "{n} opportunit(ies) with impossible terms or stamps",
    ),
    fail(
        "biddesk_scorecards",
        "biddesk_scorecard_decision",
        "SELECT COUNT(*) AS n FROM biddesk_scorecards s"
        " WHERE s.threshold_bps < 1 OR s.threshold_bps > 10000"
        " OR (s.status IN ('scored', 'decided') AND ("
        "     s.recommendation NOT IN ('bid', 'conditional', 'no_bid')"
        "     OR (SELECT COALESCE(SUM(weight_bps), 0)"
        "         FROM biddesk_scorecard_criteria c"
        "         WHERE c.scorecard_id = s.id) <> 10000))"
        " OR (s.status = 'decided' AND (s.decision NOT IN"
        "     ('bid', 'conditional', 'no_bid') OR s.decided_by = ''"
        "     OR s.decided_on = '' OR LOWER(s.decided_by) = LOWER(s.scorer)"
        "     OR (s.decision = 'conditional' AND s.conditions = '')"
        "     OR (s.decision = 'bid' AND s.recommendation = 'no_bid')))",
        "scored cards weigh 10000 and decisions are second-person",
        "{n} scorecard(s) whose scoring or decision does not reconcile",
    ),
    fail(
        "biddesk_scorecard_criteria",
        "biddesk_criterion_terms",
        "SELECT COUNT(*) AS n FROM biddesk_scorecard_criteria"
        " WHERE weight_bps < 1 OR weight_bps > 10000"
        " OR score_bps < 0 OR score_bps > 10000"
        " OR criterion NOT IN ('strategic_fit', 'capability', 'capacity',"
        "  'margin', 'competition', 'relationship', 'delivery_risk',"
        "  'compliance')",
        "criteria carry possible weights, scores and names",
        "{n} scorecard criterion row(s) with impossible terms",
    ),
    fail(
        "biddesk_competitors",
        "biddesk_competitor_terms",
        "SELECT COUNT(*) AS n FROM biddesk_competitors"
        " WHERE typical_discount_bps < 0 OR typical_discount_bps > 10000"
        " OR sector_focus NOT IN ('healthcare', 'hospitality', 'education',"
        "  'industrial', 'public', 'leisure', 'all')",
        "competitors carry possible focus and discount",
        "{n} competitor(s) with impossible terms",
    ),
    fail(
        "biddesk_competitor_intel",
        "biddesk_intel_terms",
        "SELECT COUNT(*) AS n FROM biddesk_competitor_intel"
        " WHERE confidence_bps < 0 OR confidence_bps > 10000"
        " OR estimated_price_cents < 0"
        " OR (kind = 'pricing' AND estimated_price_cents <= 0)"
        " OR (kind <> 'pricing' AND estimated_price_cents <> 0)"
        " OR kind NOT IN ('pricing', 'capability', 'relationship',"
        "  'capacity', 'incumbency')",
        "intel carries a price exactly when it is pricing",
        "{n} intel row(s) with impossible terms",
    ),
    fail(
        "biddesk_checklists",
        "biddesk_checklist_approval",
        "SELECT COUNT(*) AS n FROM biddesk_checklists c"
        " WHERE c.version_no < 1"
        " OR (c.status IN ('ready', 'submitted') AND (c.approved_by = ''"
        "     OR c.approved_on = '' OR c.approved_on > c.deadline_on"
        "     OR LOWER(c.approved_by) = LOWER(c.prepared_by)"
        "     OR EXISTS (SELECT 1 FROM biddesk_checklist_items i"
        "         WHERE i.checklist_id = c.id AND i.required = 1"
        "           AND i.status <> 'done')"
        "     OR EXISTS (SELECT 1 FROM biddesk_checklist_items i"
        "         WHERE i.checklist_id = c.id AND i.status = 'blocked')))"
        " OR (c.status = 'submitted' AND (c.submitted_on = ''"
        "     OR c.submitted_on > c.deadline_on OR c.portal_ref = ''))",
        "ready checklists are second-person approved and complete",
        "{n} checklist(s) whose approval or submission does not reconcile",
    ),
    fail(
        "biddesk_checklist_items",
        "biddesk_item_terms",
        "SELECT COUNT(*) AS n FROM biddesk_checklist_items i"
        " JOIN biddesk_checklists c ON c.id = i.checklist_id"
        " WHERE i.position < 1 OR i.required NOT IN (0, 1)"
        " OR i.due_on > c.deadline_on"
        " OR (i.kind = 'library' AND i.block_version_id IS NULL)"
        " OR (i.kind <> 'library' AND i.block_version_id IS NOT NULL)"
        " OR (i.status = 'done' AND (i.completed_by = ''"
        "     OR i.completed_on = '' OR i.evidence = ''"
        "     OR i.completed_on > c.deadline_on))"
        " OR (i.status = 'waived' AND i.required = 1)",
        "items are possible, library-bound and honestly completed",
        "{n} checklist item(s) with impossible terms",
    ),
    fail(
        "biddesk_reviews",
        "biddesk_review_gap",
        "SELECT COUNT(*) AS n FROM biddesk_reviews"
        " WHERE our_price_cents <= 0 OR winning_price_cents < 0"
        " OR quality_score_bps < 0 OR quality_score_bps > 10000"
        " OR price_score_bps < 0 OR price_score_bps > 10000"
        " OR price_gap_cents <> our_price_cents - winning_price_cents"
        " OR primary_reason NOT IN ('price', 'quality', 'incumbency',"
        "  'capacity', 'compliance', 'relationship', 'timing', 'scope', 'other')"
        " OR (outcome = 'won' AND (winning_competitor_id IS NOT NULL"
        "     OR winning_price_cents <> our_price_cents OR price_gap_cents <> 0))"
        " OR (outcome = 'lost' AND winning_price_cents > 0"
        "     AND winning_competitor_id IS NULL)",
        "reviews reconcile outcome, competitor and price gap",
        "{n} win/loss review(s) whose gap or outcome does not reconcile",
    ),
    fail(
        "biddesk_lessons",
        "biddesk_lesson_completion",
        "SELECT COUNT(*) AS n FROM biddesk_lessons l"
        " JOIN biddesk_reviews r ON r.id = l.review_id"
        " LEFT JOIN biddesk_block_versions ver"
        "   ON ver.id = l.resulting_version_id"
        " WHERE l.due_on < r.reviewed_on"
        " OR (l.action_kind = 'update_block' AND l.block_id IS NULL)"
        " OR (l.status = 'done' AND (l.completed_by = ''"
        "     OR l.completed_on = '' OR l.completed_on < r.reviewed_on"
        "     OR (l.action_kind IN ('update_block', 'new_block') AND ("
        "         ver.id IS NULL OR ver.status <> 'approved'"
        "         OR ver.approved_on < r.reviewed_on"
        "         OR (l.action_kind = 'update_block'"
        "             AND ver.block_id <> l.block_id)))))",
        "lessons complete honestly, library lessons with fresh text",
        "{n} lesson(s) whose completion does not reconcile",
    ),
    warn(
        "biddesk_blocks",
        "biddesk_blocks_draft",
        "SELECT COUNT(*) AS n FROM biddesk_blocks WHERE status = 'draft'",
        "no library blocks left in draft",
        "{n} library block(s) left in draft",
    ),
    warn(
        "biddesk_scorecards",
        "biddesk_scorecards_scored",
        "SELECT COUNT(*) AS n FROM biddesk_scorecards WHERE status = 'scored'",
        "no scored cards awaiting a decision",
        "{n} scorecard(s) awaiting a decision",
    ),
    warn(
        "biddesk_checklists",
        "biddesk_checklists_open",
        "SELECT COUNT(*) AS n FROM biddesk_checklists WHERE status IN ('draft', 'in_progress')",
        "no submission checklists in progress",
        "{n} checklist(s) in progress",
    ),
    warn(
        "biddesk_lessons",
        "biddesk_lessons_open",
        "SELECT COUNT(*) AS n FROM biddesk_lessons WHERE status IN ('open', 'in_progress')",
        "no lessons still open",
        "{n} lesson(s) still open",
    ),
    warn(
        "biddesk_competitors",
        "biddesk_competitors_watch",
        "SELECT COUNT(*) AS n FROM biddesk_competitors WHERE status = 'watch'",
        "no competitors on watch",
        "{n} competitor(s) on watch",
    ),
)


def biddesk_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
