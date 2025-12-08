"""Doctor checks for the civic round.

Failures are broken invariants the domain enforces on write -- a
framework whose committed total disagrees with its live call-offs
or passes its ceiling, a call-off delivered past its value or
priced lines that do not sum to it, a housing programme whose
charged total disagrees with its voids and packs, a void ready
before it fell void, a pack written off by its issuer, a lot whose
weights do not sum to 10000 or whose award is not its top-ranked
bid second-person, bid scores outside their bounds, a KPI period
whose measured ratio, shortfall or credit disagrees with its
counts, a disclosure pack whose page totals disagree with its
items or which was decided by its logger, a budget year whose
committed/spent disagree with its entries or whose allocations do
not sum to the budget. Warnings are states an operator should
clear: undecided service credits, lots awaiting award, open
voids and disclosures, and drafts never finished.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "civic_frameworks",
        "civic_framework_terms",
        "SELECT COUNT(*) AS n FROM civic_frameworks"
        " WHERE ceiling_cents <= 0 OR committed_cents < 0"
        " OR committed_cents > ceiling_cents OR ends_on < starts_on",
        "frameworks carry possible ceilings inside their terms",
        "{n} framework(s) with impossible ceiling or term",
    ),
    fail(
        "civic_frameworks",
        "civic_framework_committed",
        "SELECT COUNT(*) AS n FROM civic_frameworks f WHERE f.committed_cents <>"
        " COALESCE((SELECT SUM(value_cents) FROM civic_calloffs c"
        "  WHERE c.framework_id = f.id AND c.status IN ('active', 'completed')), 0)",
        "framework committed totals reconcile to live call-offs",
        "{n} framework(s) whose committed total does not reconcile",
    ),
    fail(
        "civic_calloffs",
        "civic_calloff_bounds",
        "SELECT COUNT(*) AS n FROM civic_calloffs c"
        " JOIN civic_frameworks f ON f.id = c.framework_id"
        " WHERE c.value_cents <= 0 OR c.delivered_cents < 0"
        " OR c.delivered_cents > c.value_cents OR c.ends_on < c.starts_on"
        " OR c.starts_on < f.starts_on OR c.ends_on > f.ends_on"
        " OR (c.status = 'cancelled' AND c.delivered_cents > 0)",
        "call-offs deliver inside their value and framework term",
        "{n} call-off(s) outside their value or framework term",
    ),
    fail(
        "civic_calloff_lines",
        "civic_calloff_line_sums",
        "SELECT COUNT(*) AS n FROM civic_calloffs c WHERE"
        " COALESCE((SELECT SUM(line_cents) FROM civic_calloff_lines l"
        "  WHERE l.calloff_id = c.id), 0) > c.value_cents"
        " OR (c.status IN ('active', 'completed')"
        "  AND EXISTS (SELECT 1 FROM civic_calloff_lines l WHERE l.calloff_id = c.id)"
        "  AND COALESCE((SELECT SUM(line_cents) FROM civic_calloff_lines l"
        "   WHERE l.calloff_id = c.id), 0) <> c.value_cents)",
        "priced call-off lines sum to the call-off value once live",
        "{n} call-off(s) whose lines do not sum to their value",
    ),
    fail(
        "civic_calloff_lines",
        "civic_calloff_line_arithmetic",
        "SELECT COUNT(*) AS n FROM civic_calloff_lines"
        " WHERE quantity <= 0 OR unit_price_cents < 0"
        " OR line_cents <> quantity * unit_price_cents",
        "call-off lines price quantity times unit price exactly",
        "{n} call-off line(s) with inexact pricing",
    ),
    fail(
        "civic_housing_programmes",
        "civic_programme_charged",
        "SELECT COUNT(*) AS n FROM civic_housing_programmes p WHERE"
        " p.homes_count <= 0 OR p.pack_unit_cents < 0 OR p.void_unit_cents < 0"
        " OR p.ends_on < p.starts_on"
        " OR p.charged_cents <> COALESCE((SELECT SUM(charge_cents) FROM civic_voids v"
        "   WHERE v.programme_id = p.id AND v.status IN ('ready', 'relet')), 0)"
        "  + COALESCE((SELECT SUM(charge_cents - refund_cents)"
        "   FROM civic_tenancy_packs t WHERE t.programme_id = p.id), 0)"
        " OR p.packs_issued <> (SELECT COUNT(*) FROM civic_tenancy_packs t"
        "   WHERE t.programme_id = p.id)"
        " OR p.voids_completed <> (SELECT COUNT(*) FROM civic_voids v"
        "   WHERE v.programme_id = p.id AND v.status IN ('ready', 'relet'))",
        "housing programmes reconcile charged, packs and voids to records",
        "{n} housing programme(s) that do not reconcile",
    ),
    fail(
        "civic_voids",
        "civic_void_dates",
        "SELECT COUNT(*) AS n FROM civic_voids"
        " WHERE charge_cents < 0 OR turnaround_days < 0"
        " OR (started_on <> '' AND started_on < void_on)"
        " OR (ready_on <> '' AND ready_on < void_on)"
        " OR (relet_on <> '' AND relet_on < ready_on)"
        " OR (status IN ('ready', 'relet') AND ready_on = '')",
        "voids move through their dates in order",
        "{n} void(s) with impossible dates",
    ),
    fail(
        "civic_voids",
        "civic_void_duplicates",
        "SELECT COUNT(*) AS n FROM (SELECT programme_id, property_code FROM civic_voids"
        " WHERE status IN ('notified', 'in_progress', 'ready')"
        " GROUP BY programme_id, property_code HAVING COUNT(*) > 1)",
        "one live void per property per programme",
        "{n} propert(ies) with duplicate live voids",
    ),
    fail(
        "civic_tenancy_packs",
        "civic_pack_bounds",
        "SELECT COUNT(*) AS n FROM civic_tenancy_packs"
        " WHERE items_count <= 0 OR charge_cents < 0 OR refund_cents < 0"
        " OR refund_cents > charge_cents"
        " OR (status = 'issued' AND closed_on <> '')"
        " OR (status IN ('returned', 'written_off') AND closed_on < issued_on)"
        " OR (status = 'written_off' AND (refund_cents <> 0"
        "  OR LOWER(closed_by) = LOWER(created_by) OR closed_by = ''))",
        "tenancy packs refund inside their charge, write-offs second-person",
        "{n} tenancy pack(s) with impossible refunds or write-offs",
    ),
    fail(
        "civic_lots",
        "civic_lot_weights",
        "SELECT COUNT(*) AS n FROM civic_lots"
        " WHERE estimated_cents <= 0 OR price_weight_bps < 1"
        " OR price_weight_bps + quality_weight_bps + social_weight_bps <> 10000"
        " OR quality_weight_bps < 0 OR social_weight_bps < 0",
        "lot evaluation weights sum to 10000 basis points",
        "{n} lot(s) whose weights do not sum to 10000",
    ),
    fail(
        "civic_bids",
        "civic_bid_scores",
        "SELECT COUNT(*) AS n FROM civic_bids"
        " WHERE price_cents <= 0 OR quality_bps < 0 OR quality_bps > 10000"
        " OR social_bps < 0 OR social_bps > 10000"
        " OR price_score_bps < 0 OR price_score_bps > 10000"
        " OR total_score_bps < 0 OR total_score_bps > 10000 OR rank_no < 0"
        " OR (status IN ('non_compliant', 'withdrawn') AND rank_no <> 0)",
        "bid scores sit inside their basis-point bounds",
        "{n} bid(s) with impossible scores",
    ),
    fail(
        "civic_bids",
        "civic_bid_rank_duplicates",
        "SELECT COUNT(*) AS n FROM (SELECT lot_id, rank_no FROM civic_bids"
        " WHERE rank_no > 0 GROUP BY lot_id, rank_no HAVING COUNT(*) > 1)",
        "one bid per rank per lot",
        "{n} lot rank(s) held by more than one bid",
    ),
    fail(
        "civic_lots",
        "civic_lot_award",
        "SELECT COUNT(*) AS n FROM civic_lots l WHERE l.status = 'awarded' AND ("
        " l.awarded_by = '' OR LOWER(l.awarded_by) = LOWER(l.created_by)"
        " OR NOT EXISTS (SELECT 1 FROM civic_bids b WHERE b.lot_id = l.id"
        "  AND b.code = l.awarded_bid_code AND b.status = 'winner'"
        "  AND b.rank_no = 1 AND b.price_cents = l.awarded_cents))",
        "awards go to the top-ranked bid, second-person, at its price",
        "{n} lot(s) whose award is inconsistent",
    ),
    fail(
        "civic_kpis",
        "civic_kpi_terms",
        "SELECT COUNT(*) AS n FROM civic_kpis"
        " WHERE target_bps < 1 OR target_bps > 10000 OR floor_bps < 0"
        " OR floor_bps >= target_bps OR max_credit_bps < 1 OR max_credit_bps > 10000",
        "KPIs carry a floor below target and a possible credit cap",
        "{n} KPI(s) with impossible terms",
    ),
    fail(
        "civic_kpi_periods",
        "civic_kpi_period_arithmetic",
        "SELECT COUNT(*) AS n FROM civic_kpi_periods p"
        " JOIN civic_kpis k ON k.id = p.kpi_id"
        " WHERE p.denominator_count <= 0 OR p.numerator_count < 0"
        " OR p.numerator_count > p.denominator_count"
        " OR p.measured_bps <> (2 * p.numerator_count * 10000 + p.denominator_count)"
        "   / (2 * p.denominator_count)"
        " OR p.shortfall_bps <> MAX(0, k.target_bps - p.measured_bps)"
        " OR p.credit_bps < 0 OR p.credit_bps > k.max_credit_bps"
        " OR (p.measured_bps >= k.target_bps AND p.credit_bps <> 0)"
        " OR (p.measured_bps <= k.floor_bps AND p.credit_bps <> k.max_credit_bps)"
        " OR p.credit_cents <> (p.period_charge_cents * p.credit_bps + 5000) / 10000"
        " OR p.period_end < p.period_start OR p.recorded_on < p.period_end",
        "KPI periods derive measured, shortfall and credit from counts",
        "{n} KPI period(s) with inexact credit arithmetic",
    ),
    fail(
        "civic_kpi_periods",
        "civic_kpi_credit_decisions",
        "SELECT COUNT(*) AS n FROM civic_kpi_periods"
        " WHERE status IN ('credited', 'waived') AND (decided_by = ''"
        "  OR LOWER(decided_by) = LOWER(recorded_by) OR credit_cents = 0)",
        "service credits are decided by a second person",
        "{n} service credit(s) decided by their recorder",
    ),
    fail(
        "civic_disclosures",
        "civic_disclosure_pages",
        "SELECT COUNT(*) AS n FROM civic_disclosures d WHERE"
        " d.due_on < d.received_on"
        " OR d.total_pages <> COALESCE((SELECT SUM(pages) FROM civic_disclosure_items i"
        "   WHERE i.disclosure_id = d.id), 0)"
        " OR d.released_pages <> COALESCE((SELECT SUM(pages)"
        "   FROM civic_disclosure_items i WHERE i.disclosure_id = d.id"
        "   AND i.classification = 'release'), 0)"
        " OR d.redacted_pages <> COALESCE((SELECT SUM(pages)"
        "   FROM civic_disclosure_items i WHERE i.disclosure_id = d.id"
        "   AND i.classification = 'redact'), 0)"
        " OR d.withheld_pages <> COALESCE((SELECT SUM(pages)"
        "   FROM civic_disclosure_items i WHERE i.disclosure_id = d.id"
        "   AND i.classification = 'withhold'), 0)"
        " OR d.total_pages <> d.released_pages + d.redacted_pages + d.withheld_pages",
        "disclosure page totals reconcile to their items",
        "{n} disclosure pack(s) whose pages do not reconcile",
    ),
    fail(
        "civic_disclosure_items",
        "civic_disclosure_exemptions",
        "SELECT COUNT(*) AS n FROM civic_disclosure_items"
        " WHERE pages <= 0 OR (classification = 'release' AND exemption <> '')"
        " OR (classification IN ('redact', 'withhold') AND exemption = '')",
        "redacted and withheld documents state their exemption",
        "{n} disclosure item(s) with impossible exemption metadata",
    ),
    fail(
        "civic_disclosures",
        "civic_disclosure_decisions",
        "SELECT COUNT(*) AS n FROM civic_disclosures"
        " WHERE status IN ('released', 'refused') AND (decided_by = ''"
        "  OR LOWER(decided_by) = LOWER(created_by))"
        " OR (status = 'released' AND released_pages = 0)"
        " OR (status = 'refused' AND refusal_ground = '')",
        "disclosure decisions are second-person and grounded",
        "{n} disclosure(s) decided inconsistently",
    ),
    fail(
        "civic_budget_years",
        "civic_budget_reconciliation",
        "SELECT COUNT(*) AS n FROM civic_budget_years b WHERE"
        " b.budget_cents <= 0 OR b.ends_on < b.starts_on"
        " OR b.committed_cents <> COALESCE((SELECT SUM(amount_cents)"
        "   FROM civic_spend_entries e WHERE e.budget_year_id = b.id"
        "   AND e.entry_kind = 'commitment'), 0)"
        " OR b.spent_cents <> COALESCE((SELECT SUM(amount_cents)"
        "   FROM civic_spend_entries e WHERE e.budget_year_id = b.id"
        "   AND e.entry_kind = 'actual'), 0)"
        "  - COALESCE((SELECT SUM(amount_cents) FROM civic_spend_entries e"
        "   WHERE e.budget_year_id = b.id AND e.entry_kind = 'credit'), 0)"
        " OR b.committed_cents > b.budget_cents OR b.spent_cents > b.budget_cents"
        " OR b.spent_cents < 0",
        "budget years reconcile committed and spent to their entries",
        "{n} budget year(s) that do not reconcile",
    ),
    fail(
        "civic_budget_allocations",
        "civic_budget_allocation_sums",
        "SELECT COUNT(*) AS n FROM civic_budget_years b WHERE"
        " EXISTS (SELECT 1 FROM civic_budget_allocations a WHERE a.budget_year_id = b.id)"
        " AND (10000 <> COALESCE((SELECT SUM(share_bps) FROM civic_budget_allocations a"
        "   WHERE a.budget_year_id = b.id), 0)"
        "  OR b.budget_cents <> COALESCE((SELECT SUM(allocated_cents)"
        "   FROM civic_budget_allocations a WHERE a.budget_year_id = b.id), 0))",
        "budget allocations apportion shares and cents exactly",
        "{n} budget year(s) whose allocations do not sum exactly",
    ),
    fail(
        "civic_spend_entries",
        "civic_spend_entry_bounds",
        "SELECT COUNT(*) AS n FROM civic_spend_entries e"
        " JOIN civic_budget_years b ON b.id = e.budget_year_id"
        " WHERE e.amount_cents <= 0 OR e.entry_on < b.starts_on OR e.entry_on > b.ends_on",
        "spend entries sit inside their budget year",
        "{n} spend entr(ies) outside their budget year",
    ),
    warn(
        "civic_kpi_periods",
        "civic_credits_undecided",
        "SELECT COUNT(*) AS n FROM civic_kpi_periods"
        " WHERE status = 'recorded' AND credit_cents > 0",
        "no service credits awaiting a decision",
        "{n} service credit(s) awaiting a decision",
    ),
    warn(
        "civic_lots",
        "civic_lots_evaluating",
        "SELECT COUNT(*) AS n FROM civic_lots WHERE status = 'evaluating'",
        "no lots evaluated but unawarded",
        "{n} lot(s) evaluated but unawarded",
    ),
    warn(
        "civic_voids",
        "civic_voids_open",
        "SELECT COUNT(*) AS n FROM civic_voids WHERE status IN ('notified', 'in_progress')",
        "no voids awaiting turnaround",
        "{n} void(s) awaiting turnaround",
    ),
    warn(
        "civic_disclosures",
        "civic_disclosures_open",
        "SELECT COUNT(*) AS n FROM civic_disclosures"
        " WHERE status IN ('received', 'gathering', 'review')",
        "no disclosure packs still open",
        "{n} disclosure pack(s) still open",
    ),
    warn(
        "civic_frameworks",
        "civic_frameworks_draft",
        "SELECT COUNT(*) AS n FROM civic_frameworks WHERE status = 'draft'",
        "no frameworks left in draft",
        "{n} framework(s) left in draft",
    ),
    warn(
        "civic_budget_years",
        "civic_budgets_draft",
        "SELECT COUNT(*) AS n FROM civic_budget_years WHERE status = 'draft'",
        "no budget years left in draft",
        "{n} budget year(s) left in draft",
    ),
)


def civic_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
