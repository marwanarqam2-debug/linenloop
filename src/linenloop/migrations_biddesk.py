"""Schema migration v74: commercial IV -- the bid desk.

Tenders price a bid and civic lots award one, but nothing decided
whether to bid, kept the reusable answers current, or learned
from losing. This round adds that desk. Library blocks carry
versioned answer text: each version is drafted by one person and
approved by a second, with review and expiry dates, and usage
rows prove which version went into which submission. Opportunities
move through a guarded pipeline; bid/no-bid scorecards weight
criteria in basis points summing to exactly 10000, score exactly,
and take a second-person decision against a threshold. Competitor
records accumulate dated intelligence observations. Submission
checklists break a deadline into owned items, library items bound
to approved unexpired versions, and approval and submission are
separate acts. Win/loss reviews code the reason, measure the
price gap in integer cents and basis points, and spawn lessons
whose completion can demand a fresh approved library version, so
losing feeds the library instead of a drawer.

Money stays integer USD cents, ratios are basis points, and no
REAL column exists anywhere in the round. Buyer, owner and
incumbent references are coded strings validated in the domain.
"""

from __future__ import annotations

BIDDESK_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        74,
        """
        CREATE TABLE biddesk_blocks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            sector TEXT NOT NULL DEFAULT 'all',
            owner TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            current_version INTEGER NOT NULL DEFAULT 0,
            review_on TEXT NOT NULL DEFAULT '',
            expires_on TEXT NOT NULL DEFAULT '',
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_biddesk_blocks_status
            ON biddesk_blocks(status, category, sector);
        CREATE TABLE biddesk_opportunities (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            buyer TEXT NOT NULL,
            sector TEXT NOT NULL,
            estimated_value_cents INTEGER NOT NULL,
            contract_months INTEGER NOT NULL,
            deadline_on TEXT NOT NULL,
            discovered_on TEXT NOT NULL,
            owner TEXT NOT NULL,
            incumbent TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'spotted',
            win_probability_bps INTEGER NOT NULL DEFAULT 0,
            submitted_on TEXT NOT NULL DEFAULT '',
            outcome_on TEXT NOT NULL DEFAULT '',
            our_price_cents INTEGER NOT NULL DEFAULT 0,
            winning_price_cents INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_biddesk_opps_stage
            ON biddesk_opportunities(status, sector, deadline_on);
        CREATE TABLE biddesk_block_versions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            block_id INTEGER NOT NULL REFERENCES biddesk_blocks(id),
            version_no INTEGER NOT NULL,
            body TEXT NOT NULL,
            word_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            author TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            review_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (block_id, version_no)
        );
        CREATE INDEX idx_biddesk_versions_block
            ON biddesk_block_versions(block_id, status, version_no);
        CREATE TABLE biddesk_block_usage (
            id INTEGER PRIMARY KEY,
            version_id INTEGER NOT NULL REFERENCES biddesk_block_versions(id),
            opportunity_id INTEGER NOT NULL REFERENCES biddesk_opportunities(id),
            section TEXT NOT NULL,
            used_on TEXT NOT NULL,
            used_by TEXT NOT NULL,
            UNIQUE (version_id, opportunity_id, section)
        );
        CREATE INDEX idx_biddesk_usage_version
            ON biddesk_block_usage(version_id, used_on);
        CREATE INDEX idx_biddesk_usage_opp
            ON biddesk_block_usage(opportunity_id, used_on);
        CREATE TABLE biddesk_scorecards (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            opportunity_id INTEGER NOT NULL REFERENCES biddesk_opportunities(id),
            status TEXT NOT NULL DEFAULT 'draft',
            threshold_bps INTEGER NOT NULL,
            total_score_bps INTEGER NOT NULL DEFAULT 0,
            recommendation TEXT NOT NULL DEFAULT '',
            decision TEXT NOT NULL DEFAULT '',
            conditions TEXT NOT NULL DEFAULT '',
            scorer TEXT NOT NULL,
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT NOT NULL DEFAULT '',
            rationale TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_biddesk_scorecards_opp
            ON biddesk_scorecards(opportunity_id, status);
        CREATE TABLE biddesk_scorecard_criteria (
            id INTEGER PRIMARY KEY,
            scorecard_id INTEGER NOT NULL REFERENCES biddesk_scorecards(id),
            criterion TEXT NOT NULL,
            weight_bps INTEGER NOT NULL,
            score_bps INTEGER NOT NULL,
            evidence TEXT NOT NULL,
            UNIQUE (scorecard_id, criterion)
        );
        CREATE INDEX idx_biddesk_criteria_card
            ON biddesk_scorecard_criteria(scorecard_id, criterion);
        CREATE TABLE biddesk_competitors (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            sector_focus TEXT NOT NULL DEFAULT 'all',
            status TEXT NOT NULL DEFAULT 'active',
            typical_discount_bps INTEGER NOT NULL DEFAULT 0,
            strengths TEXT NOT NULL DEFAULT '',
            weaknesses TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_biddesk_competitors_status
            ON biddesk_competitors(status, sector_focus);
        CREATE TABLE biddesk_competitor_intel (
            id INTEGER PRIMARY KEY,
            competitor_id INTEGER NOT NULL REFERENCES biddesk_competitors(id),
            opportunity_id INTEGER REFERENCES biddesk_opportunities(id),
            observed_on TEXT NOT NULL,
            kind TEXT NOT NULL,
            estimated_price_cents INTEGER NOT NULL DEFAULT 0,
            confidence_bps INTEGER NOT NULL,
            source TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_biddesk_intel_competitor
            ON biddesk_competitor_intel(competitor_id, observed_on);
        CREATE INDEX idx_biddesk_intel_opp
            ON biddesk_competitor_intel(opportunity_id, observed_on);
        CREATE TABLE biddesk_checklists (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            opportunity_id INTEGER NOT NULL REFERENCES biddesk_opportunities(id),
            version_no INTEGER NOT NULL DEFAULT 1,
            deadline_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            prepared_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            submitted_on TEXT NOT NULL DEFAULT '',
            portal_ref TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (opportunity_id, version_no)
        );
        CREATE INDEX idx_biddesk_checklists_opp
            ON biddesk_checklists(opportunity_id, status);
        CREATE TABLE biddesk_checklist_items (
            id INTEGER PRIMARY KEY,
            checklist_id INTEGER NOT NULL REFERENCES biddesk_checklists(id),
            position INTEGER NOT NULL,
            title TEXT NOT NULL,
            kind TEXT NOT NULL,
            required INTEGER NOT NULL DEFAULT 1,
            block_version_id INTEGER REFERENCES biddesk_block_versions(id),
            owner TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            completed_by TEXT NOT NULL DEFAULT '',
            completed_on TEXT NOT NULL DEFAULT '',
            evidence TEXT NOT NULL DEFAULT '',
            UNIQUE (checklist_id, position),
            UNIQUE (checklist_id, title)
        );
        CREATE INDEX idx_biddesk_items_checklist
            ON biddesk_checklist_items(checklist_id, status, position);
        CREATE TABLE biddesk_reviews (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            opportunity_id INTEGER NOT NULL UNIQUE
                REFERENCES biddesk_opportunities(id),
            outcome TEXT NOT NULL,
            reviewed_on TEXT NOT NULL,
            reviewer TEXT NOT NULL,
            primary_reason TEXT NOT NULL,
            our_price_cents INTEGER NOT NULL,
            winning_price_cents INTEGER NOT NULL DEFAULT 0,
            winning_competitor_id INTEGER REFERENCES biddesk_competitors(id),
            price_gap_cents INTEGER NOT NULL DEFAULT 0,
            price_gap_bps INTEGER NOT NULL DEFAULT 0,
            quality_score_bps INTEGER NOT NULL,
            price_score_bps INTEGER NOT NULL,
            feedback TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_biddesk_reviews_outcome
            ON biddesk_reviews(outcome, primary_reason, reviewed_on);
        CREATE TABLE biddesk_lessons (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            review_id INTEGER NOT NULL REFERENCES biddesk_reviews(id),
            title TEXT NOT NULL,
            action_kind TEXT NOT NULL,
            block_id INTEGER REFERENCES biddesk_blocks(id),
            resulting_version_id INTEGER REFERENCES biddesk_block_versions(id),
            owner TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            completed_by TEXT NOT NULL DEFAULT '',
            completed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_biddesk_lessons_review
            ON biddesk_lessons(review_id, status, due_on);
        """,
    ),
)
