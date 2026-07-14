"""Bid-desk tables. Composed into the snapshot spec (export v69).

Parents before children so import satisfies foreign keys: library
blocks and opportunities first, then block versions and their
usage, scorecards with criteria, competitors with intelligence,
checklists with items, reviews, and the lessons they spawned.
Every column travels -- approval stamps, price gaps and portal
references are the governance record. Answer bodies travel too:
the library is the asset, and a snapshot without it is a shell.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "biddesk_blocks": column_tuple(
        "id code title category sector owner status current_version review_on "
        "expires_on approved_by approved_on created_by created_at"
    ),
    "biddesk_opportunities": column_tuple(
        "id code title buyer sector estimated_value_cents contract_months "
        "deadline_on discovered_on owner incumbent status win_probability_bps "
        "submitted_on outcome_on our_price_cents winning_price_cents "
        "created_by created_at"
    ),
    "biddesk_block_versions": column_tuple(
        "id code block_id version_no body word_count status author approved_by "
        "approved_on review_on expires_on created_by created_at"
    ),
    "biddesk_block_usage": column_tuple("id version_id opportunity_id section used_on used_by"),
    "biddesk_scorecards": column_tuple(
        "id code opportunity_id status threshold_bps total_score_bps "
        "recommendation decision conditions scorer decided_by decided_on "
        "rationale created_by created_at"
    ),
    "biddesk_scorecard_criteria": column_tuple(
        "id scorecard_id criterion weight_bps score_bps evidence"
    ),
    "biddesk_competitors": column_tuple(
        "id code name sector_focus status typical_discount_bps strengths "
        "weaknesses created_by created_at"
    ),
    "biddesk_competitor_intel": column_tuple(
        "id competitor_id opportunity_id observed_on kind "
        "estimated_price_cents confidence_bps source note created_by created_at"
    ),
    "biddesk_checklists": column_tuple(
        "id code opportunity_id version_no deadline_on status prepared_by "
        "approved_by approved_on submitted_on portal_ref created_by created_at"
    ),
    "biddesk_checklist_items": column_tuple(
        "id checklist_id position title kind required block_version_id owner "
        "due_on status completed_by completed_on evidence"
    ),
    "biddesk_reviews": column_tuple(
        "id code opportunity_id outcome reviewed_on reviewer primary_reason "
        "our_price_cents winning_price_cents winning_competitor_id "
        "price_gap_cents price_gap_bps quality_score_bps price_score_bps "
        "feedback created_by created_at"
    ),
    "biddesk_lessons": column_tuple(
        "id code review_id title action_kind block_id resulting_version_id "
        "owner due_on status completed_by completed_on created_by created_at"
    ),
}
