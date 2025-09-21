"""Doctor checks for the capital round.

Failures are broken invariants the domain enforces on write -- a
policy whose indemnity or term is impossible, two live insured
limits for one customer under one policy, a claim whose eligible
or covered amount disagrees with its cap/excess/indemnity or whose
recovery split does not sum, approved claims breaching a policy
aggregate, a funded batch whose lines do not apportion its
advance and fee exactly, a settled batch breaking its settlement
identity, a facility drawn past its limit, a covenant test whose
ratio, headroom or result disagrees with its inputs, a waived
test with no approved waiver (or the reverse), a finalised pack
whose ageing, revenue or concentration shares do not reconcile
to its lines. Warnings are states an operator should clear:
unwaived breaches, funded batches awaiting settlement, draft
policies, facilities and packs never finished.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "capital_policies",
        "capital_policy_terms",
        "SELECT COUNT(*) AS n FROM capital_policies"
        " WHERE indemnity_bps < 1 OR indemnity_bps > 10000 OR excess_cents < 0"
        " OR aggregate_limit_cents <= 0 OR premium_cents < 0 OR ends_on < starts_on",
        "credit policies carry possible indemnity, excess and term",
        "{n} credit policy(ies) with impossible terms",
    ),
    fail(
        "capital_insured_limits",
        "capital_limit_duplicates",
        "SELECT COUNT(*) AS n FROM (SELECT policy_id, customer_code FROM capital_insured_limits"
        " WHERE status IN ('active', 'suspended')"
        " GROUP BY policy_id, customer_code HAVING COUNT(*) > 1)",
        "one live insured limit per customer per policy",
        "{n} customer(s) with duplicate live insured limits",
    ),
    fail(
        "capital_insured_limits",
        "capital_limit_bounds",
        "SELECT COUNT(*) AS n FROM capital_insured_limits l"
        " JOIN capital_policies p ON p.id = l.policy_id"
        " WHERE l.limit_cents <= 0 OR l.expires_on < l.approved_on"
        " OR l.approved_on < p.starts_on OR l.expires_on > p.ends_on",
        "insured limits sit inside their policy term",
        "{n} insured limit(s) outside their policy term",
    ),
    fail(
        "capital_claims",
        "capital_claim_amounts",
        "SELECT COUNT(*) AS n FROM capital_claims c"
        " JOIN capital_policies p ON p.id = c.policy_id"
        " JOIN capital_insured_limits l ON l.id = c.limit_id"
        " WHERE c.loss_cents <= 0"
        " OR c.eligible_cents <> MAX(0, MIN(c.loss_cents, l.limit_cents) - c.excess_cents)"
        " OR c.covered_cents < 0 OR c.covered_cents > c.eligible_cents"
        " OR c.paid_cents > c.covered_cents OR c.paid_cents < 0",
        "claim eligible and covered amounts follow cap, excess, indemnity",
        "{n} credit claim(s) with inexact amounts",
    ),
    fail(
        "capital_claims",
        "capital_claim_recovery_split",
        "SELECT COUNT(*) AS n FROM capital_claims"
        " WHERE insurer_recovery_cents + retained_recovery_cents <> recovered_cents"
        " OR recovered_cents > loss_cents OR insurer_recovery_cents > paid_cents"
        " OR recovered_cents < 0",
        "claim recovery splits sum to the recovery, capped at paid",
        "{n} credit claim(s) whose recovery split does not reconcile",
    ),
    fail(
        "capital_claims",
        "capital_claim_aggregate",
        "SELECT COUNT(*) AS n FROM capital_policies p WHERE"
        " COALESCE((SELECT SUM(covered_cents) FROM capital_claims c"
        "  WHERE c.policy_id = p.id AND c.status IN ('approved', 'paid', 'closed')), 0)"
        " > p.aggregate_limit_cents",
        "approved claims stay inside the policy aggregate limit",
        "{n} policy(ies) whose approved claims breach the aggregate",
    ),
    fail(
        "capital_factor_batches",
        "capital_batch_terms",
        "SELECT COUNT(*) AS n FROM capital_factor_batches"
        " WHERE advance_bps < 1 OR advance_bps > 10000 OR fee_bps < 0 OR fee_bps > 5000"
        " OR advance_bps + fee_bps > 10000 OR gross_cents < 0",
        "factor batches carry possible advance and fee rates",
        "{n} factor batch(es) with impossible rates",
    ),
    fail(
        "capital_factor_batches",
        "capital_batch_apportionment",
        "SELECT COUNT(*) AS n FROM capital_factor_batches b"
        " WHERE b.status IN ('funded', 'settled') AND ("
        " b.gross_cents <> COALESCE((SELECT SUM(face_cents) FROM capital_factor_lines l"
        "  WHERE l.batch_id = b.id), 0)"
        " OR b.advance_cents <> COALESCE((SELECT SUM(advance_cents)"
        "  FROM capital_factor_lines l WHERE l.batch_id = b.id), 0)"
        " OR b.fee_cents <> COALESCE((SELECT SUM(fee_cents) FROM capital_factor_lines l"
        "  WHERE l.batch_id = b.id), 0)"
        " OR b.reserve_cents <> b.gross_cents - b.advance_cents"
        " OR b.collected_cents <> COALESCE((SELECT SUM(collected_cents)"
        "  FROM capital_factor_lines l WHERE l.batch_id = b.id), 0))",
        "funded batch lines apportion gross, advance, fee and collections exactly",
        "{n} factor batch(es) whose lines do not apportion exactly",
    ),
    fail(
        "capital_factor_lines",
        "capital_factor_line_bounds",
        "SELECT COUNT(*) AS n FROM capital_factor_lines"
        " WHERE face_cents <= 0 OR collected_cents < 0 OR collected_cents > face_cents"
        " OR advance_cents < 0 OR fee_cents < 0"
        " OR reserve_cents <> face_cents - advance_cents AND advance_cents > 0",
        "factor lines collect at most face and reserve the rest",
        "{n} factor line(s) with impossible bounds",
    ),
    fail(
        "capital_factor_batches",
        "capital_settlement_identity",
        "SELECT COUNT(*) AS n FROM capital_factor_batches"
        " WHERE status = 'settled' AND ("
        " shortfall_cents <> gross_cents - collected_cents"
        " OR (recourse_kind = 'recourse' AND (factor_loss_cents <> 0"
        "   OR collected_cents <> advance_cents + fee_cents + release_cents - repayment_cents))"
        " OR (recourse_kind = 'non_recourse' AND (repayment_cents <> 0"
        "   OR collected_cents + factor_loss_cents"
        "     <> advance_cents + fee_cents + release_cents))"
        " OR (release_cents > 0 AND repayment_cents > 0)"
        " OR settled_by = funded_by OR settled_by = '')",
        "settled batches satisfy the settlement identity, second-person",
        "{n} settled batch(es) breaking the settlement identity",
    ),
    fail(
        "capital_facilities",
        "capital_facility_drawn",
        "SELECT COUNT(*) AS n FROM capital_facilities"
        " WHERE limit_cents <= 0 OR drawn_cents < 0 OR drawn_cents > limit_cents"
        " OR matures_on < starts_on OR (status = 'cancelled' AND drawn_cents > 0)",
        "facilities are drawn inside their limits",
        "{n} facility(ies) drawn outside their limits",
    ),
    fail(
        "capital_covenant_tests",
        "capital_test_arithmetic",
        "SELECT COUNT(*) AS n FROM capital_covenant_tests"
        " WHERE denominator_cents <= 0 OR numerator_cents < 0"
        " OR headroom_bps <> CASE WHEN comparator = 'max'"
        "   THEN threshold_bps - ratio_bps ELSE ratio_bps - threshold_bps END"
        " OR result <> CASE WHEN headroom_bps >= 0 THEN 'pass' ELSE 'fail' END",
        "covenant test headroom and result follow the ratio",
        "{n} covenant test(s) with inexact headroom or result",
    ),
    fail(
        "capital_waivers",
        "capital_waiver_consistency",
        "SELECT COUNT(*) AS n FROM capital_covenant_tests t"
        " WHERE (t.status = 'waived' AND NOT EXISTS (SELECT 1 FROM capital_waivers w"
        "   WHERE w.test_id = t.id AND w.status = 'approved'))"
        " OR (t.status = 'recorded' AND EXISTS (SELECT 1 FROM capital_waivers w"
        "   WHERE w.test_id = t.id AND w.status = 'approved'))"
        " OR (t.status = 'waived' AND t.result <> 'fail')",
        "waived tests carry exactly an approved waiver",
        "{n} covenant test(s) whose waiver state is inconsistent",
    ),
    fail(
        "capital_waivers",
        "capital_waiver_second_person",
        "SELECT COUNT(*) AS n FROM capital_waivers"
        " WHERE status IN ('approved', 'rejected')"
        " AND (decided_by = '' OR LOWER(decided_by) = LOWER(requested_by))",
        "waivers are decided by a second person",
        "{n} waiver(s) decided by their requester",
    ),
    fail(
        "capital_packs",
        "capital_pack_reconciliation",
        "SELECT COUNT(*) AS n FROM capital_packs p WHERE p.status = 'finalised' AND ("
        " p.revenue_cents <> COALESCE((SELECT SUM(amount_cents) FROM capital_pack_lines l"
        "  WHERE l.pack_id = p.id AND l.line_kind = 'revenue'), 0)"
        " OR p.receivables_cents <> COALESCE((SELECT SUM(amount_cents)"
        "  FROM capital_pack_lines l WHERE l.pack_id = p.id AND l.line_kind = 'receivable'), 0)"
        " OR p.receivables_cents <> p.ageing_current_cents + p.ageing_1_30_cents"
        "   + p.ageing_31_60_cents + p.ageing_61_90_cents + p.ageing_90_plus_cents"
        " OR p.customer_count <> (SELECT COUNT(*) FROM capital_pack_customers c"
        "  WHERE c.pack_id = p.id)"
        " OR p.receivables_cents <> COALESCE((SELECT SUM(receivable_cents)"
        "  FROM capital_pack_customers c WHERE c.pack_id = p.id), 0))",
        "finalised packs reconcile to their lines and customers",
        "{n} investor pack(s) that do not reconcile",
    ),
    fail(
        "capital_pack_customers",
        "capital_pack_shares",
        "SELECT COUNT(*) AS n FROM capital_packs p"
        " WHERE p.status = 'finalised' AND p.receivables_cents > 0 AND 10000 <>"
        " COALESCE((SELECT SUM(share_bps) FROM capital_pack_customers c"
        "  WHERE c.pack_id = p.id), 0)",
        "concentration shares sum to 10000 basis points",
        "{n} investor pack(s) whose shares do not sum to 10000",
    ),
    warn(
        "capital_covenant_tests",
        "capital_unwaived_breaches",
        "SELECT COUNT(*) AS n FROM capital_covenant_tests"
        " WHERE result = 'fail' AND status = 'recorded'",
        "no covenant breaches awaiting a waiver decision",
        "{n} covenant breach(es) without a waiver",
    ),
    warn(
        "capital_factor_batches",
        "capital_batches_funded_unsettled",
        "SELECT COUNT(*) AS n FROM capital_factor_batches WHERE status = 'funded'",
        "no funded factor batches awaiting settlement",
        "{n} funded factor batch(es) awaiting settlement",
    ),
    warn(
        "capital_policies",
        "capital_policies_draft",
        "SELECT COUNT(*) AS n FROM capital_policies WHERE status = 'draft'",
        "no credit policies left in draft",
        "{n} credit policy(ies) left in draft",
    ),
    warn(
        "capital_packs",
        "capital_packs_draft",
        "SELECT COUNT(*) AS n FROM capital_packs WHERE status = 'draft'",
        "no investor packs left in draft",
        "{n} investor pack(s) left in draft",
    ),
)


def capital_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
