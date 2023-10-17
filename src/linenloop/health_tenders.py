"""Doctor checks for tenders and commercial depth.

The invariants are the ones the domain enforces on write, restated as
counts so a database edited by hand -- or restored from a partial
export -- reports its own incoherence: submitted tenders with required
documents outstanding, outcomes missing for closed tenders, build-ups
whose price arithmetic does not foot, overlapping margin bands,
exception quotes approved by one person, variations applied without
approval, price-test observations whose breach flag disagrees with the
margin floor, and ABC pools whose allocations do not reconcile to the
cent. Open tenders past deadline and quotes awaiting a second approver
are warnings: they need attention, not repair.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check

# (table, check name, count query, ok detail, bad detail, status)
_CHECKS: tuple[tuple[str, str, str, str, str, str], ...] = (
    (
        "tender_opportunities",
        "tenders_submitted_without_bid_decision",
        "SELECT COUNT(*) AS n FROM tender_opportunities WHERE status IN"
        " ('submitted', 'shortlisted', 'won', 'lost') AND bid_decision != 'bid'",
        "every submitted tender carries a bid decision",
        "{n} submitted tender(s) without a bid decision",
        "fail",
    ),
    (
        "tender_opportunities",
        "tenders_closed_without_outcome",
        "SELECT COUNT(*) AS n FROM tender_opportunities t WHERE t.status IN ('won', 'lost')"
        " AND NOT EXISTS (SELECT 1 FROM tender_outcomes o WHERE o.tender_id = t.id)",
        "every won/lost tender records its outcome",
        "{n} won/lost tender(s) without an outcome",
        "fail",
    ),
    (
        "tender_opportunities",
        "tenders_open_past_deadline",
        "SELECT COUNT(*) AS n FROM tender_opportunities WHERE status IN"
        " ('identified', 'qualifying', 'preparing') AND deadline_on < date('now')",
        "no open tender is past its deadline",
        "{n} open tender(s) past deadline",
        "warn",
    ),
    (
        "tender_scores",
        "tender_score_weights_over",
        "SELECT COUNT(*) AS n FROM (SELECT tender_id FROM tender_scores"
        " GROUP BY tender_id HAVING SUM(weight_bps) > 10000)",
        "bid/no-bid weights never exceed 10000 bps",
        "{n} tender(s) with score weights over 10000 bps",
        "fail",
    ),
    (
        "tender_scores",
        "tender_scores_out_of_range",
        "SELECT COUNT(*) AS n FROM tender_scores WHERE score NOT BETWEEN 0 AND 100"
        " OR weight_bps NOT BETWEEN 1 AND 10000",
        "every tender score is within range",
        "{n} tender score(s) out of range",
        "fail",
    ),
    (
        "tender_documents",
        "tender_required_documents_outstanding",
        "SELECT COUNT(*) AS n FROM tender_documents d"
        " JOIN tender_opportunities t ON t.id = d.tender_id"
        " WHERE t.status IN ('submitted', 'shortlisted') AND d.required = 1"
        " AND d.status NOT IN ('submitted', 'waived')",
        "submitted tenders have their required documents in",
        "{n} required document(s) outstanding on submitted tenders",
        "fail",
    ),
    (
        "tender_documents",
        "tender_documents_done_without_date",
        "SELECT COUNT(*) AS n FROM tender_documents"
        " WHERE status IN ('submitted', 'waived') AND completed_on IS NULL",
        "completed documents carry a completion date",
        "{n} completed document(s) without a date",
        "fail",
    ),
    (
        "tender_outcomes",
        "tender_outcomes_negative_prices",
        "SELECT COUNT(*) AS n FROM tender_outcomes"
        " WHERE our_price_cents < 0 OR winning_price_cents < 0",
        "outcome prices are never negative",
        "{n} outcome(s) with negative prices",
        "fail",
    ),
    (
        "tender_price_buildups",
        "buildups_price_arithmetic",
        "SELECT COUNT(*) AS n FROM tender_price_buildups"
        " WHERE price_before_discount_cents - discount_cents != annual_price_cents",
        "every build-up price foots: before-discount minus discount",
        "{n} build-up(s) whose price arithmetic does not foot",
        "fail",
    ),
    (
        "tender_price_buildups",
        "buildups_final_without_lines",
        "SELECT COUNT(*) AS n FROM tender_price_buildups b WHERE b.status = 'final'"
        " AND NOT EXISTS (SELECT 1 FROM tender_cost_lines l WHERE l.buildup_id = b.id)",
        "every final build-up has cost lines",
        "{n} final build-up(s) without cost lines",
        "fail",
    ),
    (
        "tender_cost_lines",
        "buildup_lines_amount_arithmetic",
        "SELECT COUNT(*) AS n FROM tender_cost_lines"
        " WHERE amount_cents != quantity * unit_cost_cents",
        "every cost line amount is quantity times unit cost",
        "{n} cost line(s) whose amount does not foot",
        "fail",
    ),
    (
        "margin_bands",
        "margin_bands_overlapping",
        "SELECT COUNT(*) AS n FROM margin_bands a JOIN margin_bands b"
        " ON a.id < b.id AND a.status = 'active' AND b.status = 'active'"
        " AND a.min_margin_bps <= b.max_margin_bps AND b.min_margin_bps <= a.max_margin_bps",
        "active margin bands do not overlap",
        "{n} overlapping active margin band pair(s)",
        "fail",
    ),
    (
        "margin_bands",
        "margin_bands_inverted",
        "SELECT COUNT(*) AS n FROM margin_bands WHERE min_margin_bps > max_margin_bps",
        "no margin band is inverted",
        "{n} inverted margin band(s)",
        "fail",
    ),
    (
        "quote_approvals",
        "quotes_exception_single_approval",
        "SELECT COUNT(*) AS n FROM quote_approvals WHERE status = 'approved'"
        " AND exception_required = 1 AND (second_approver = ''"
        " OR second_approver = first_approver)",
        "exception quotes carry two distinct approvers",
        "{n} exception quote(s) approved by one person",
        "fail",
    ),
    (
        "quote_approvals",
        "quotes_self_approved",
        "SELECT COUNT(*) AS n FROM quote_approvals WHERE status = 'approved'"
        " AND (first_approver = requested_by OR second_approver = requested_by)",
        "no quote is approved by its requester",
        "{n} self-approved quote(s)",
        "fail",
    ),
    (
        "quote_approvals",
        "quotes_awaiting_second",
        "SELECT COUNT(*) AS n FROM quote_approvals WHERE status = 'awaiting_second'",
        "no quote awaits a second approver",
        "{n} quote(s) awaiting a second approver",
        "warn",
    ),
    (
        "contract_variations",
        "variations_applied_without_approval",
        "SELECT COUNT(*) AS n FROM contract_variations WHERE status = 'applied'"
        " AND (approved_by = '' OR applied_on IS NULL OR applied_on < effective_from)",
        "applied variations were approved and effective",
        "{n} applied variation(s) without approval or before effect",
        "fail",
    ),
    (
        "contract_variation_lines",
        "variation_lines_no_change",
        "SELECT COUNT(*) AS n FROM contract_variation_lines"
        " WHERE old_par_level = new_par_level"
        " AND COALESCE(old_rental_cents, -1) = COALESCE(new_rental_cents, -1)",
        "every variation line changes par or price",
        "{n} variation line(s) that change nothing",
        "fail",
    ),
    (
        "price_experiments",
        "price_experiments_decided_without_decision",
        "SELECT COUNT(*) AS n FROM price_experiments WHERE status = 'decided' AND decision = ''",
        "every decided price experiment records its decision",
        "{n} decided price experiment(s) without a decision",
        "fail",
    ),
    (
        "price_experiment_observations",
        "price_observations_breach_flag",
        "SELECT COUNT(*) AS n FROM price_experiment_observations o"
        " JOIN price_experiments p ON p.id = o.price_experiment_id"
        " WHERE (o.margin_bps < p.margin_floor_bps) != o.breach",
        "breach flags agree with the margin floor",
        "{n} price observation(s) with a wrong breach flag",
        "fail",
    ),
    (
        "abc_cost_pools",
        "abc_pools_unreconciled",
        "SELECT COUNT(*) AS n FROM abc_cost_pools p WHERE p.status IN ('allocated', 'closed')"
        " AND p.total_cents != COALESCE((SELECT SUM(allocated_cents) FROM abc_allocations a"
        " WHERE a.pool_id = p.id), 0)",
        "allocated ABC pools reconcile to the cent",
        "{n} ABC pool(s) that do not reconcile",
        "fail",
    ),
    (
        "abc_allocations",
        "abc_allocations_subject_shape",
        "SELECT COUNT(*) AS n FROM abc_allocations WHERE"
        " (subject_kind = 'customer' AND (customer_id IS NULL OR contract_id IS NOT NULL))"
        " OR (subject_kind = 'contract' AND (contract_id IS NULL OR customer_id IS NOT NULL))",
        "every allocation names exactly its subject",
        "{n} allocation(s) with a malformed subject",
        "fail",
    ),
    (
        "abc_driver_quantities",
        "abc_driver_quantities_non_positive",
        "SELECT COUNT(*) AS n FROM abc_driver_quantities WHERE quantity <= 0",
        "driver quantities are positive",
        "{n} non-positive driver quantity row(s)",
        "fail",
    ),
    (
        "abc_allocations",
        "abc_allocations_duplicate_subject",
        "SELECT COUNT(*) AS n FROM (SELECT pool_id, subject_kind, customer_id, contract_id"
        " FROM abc_allocations GROUP BY pool_id, subject_kind, customer_id, contract_id"
        " HAVING COUNT(*) > 1)",
        "no subject is allocated twice from one pool",
        "{n} duplicated allocation subject(s)",
        "fail",
    ),
)


def tenders_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for table, name, sql, ok, bad, status in _CHECKS:
        if table in table_set:
            count_check(db, checks, name, sql, ok, bad, status=status)
    return checks
