"""Doctor checks for the circular round.

Failures are broken invariants the domain enforces on write:
partners with impossible windows, sealed lots whose composition
does not sum to 10000, sorting that does not reconcile to the
gram, shipments breaking process, fibre, capacity or stream
ceilings, custody chains with gaps or growing grams, receipts
and output batches that do not recompute, claims exceeding
verified net output, and EPR fees or settlements that are not
exact and second-person. Warnings are operator-attention
states: drafts, open runs, loads in transit, unverified
output, draft claims and accrued EPR duties.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "circular_partners",
        "circular_partner_terms",
        "SELECT COUNT(*) AS n FROM circular_partners p WHERE p.capacity_grams <= 0 OR "
        "p.capacity_start_on > p.capacity_end_on OR p.process_kind NOT IN ('reuse', "
        "'mechanical_recycling', 'chemical_recycling', 'downcycling', 'disposal') OR p.status NOT "
        "IN ('draft', 'active', 'suspended', 'retired') OR (p.status = 'active' AND NOT EXISTS "
        "(SELECT 1 FROM circular_partner_fibres f WHERE f.partner_id = p.id))",
        "partners carry possible windows and active ones accept a fibre",
        "{n} recycling partner(s) with impossible terms",
    ),
    fail(
        "circular_lots",
        "circular_lot_composition",
        "SELECT COUNT(*) AS n FROM circular_lots l WHERE l.total_grams <= 0 OR l.item_count < 1 "
        "OR l.source_kind NOT IN ('customer_return', 'end_of_contract', 'plant_reject', 'damage', "
        "'surplus') OR (l.status IN ('sealed', 'sorting', 'sorted', 'closed') AND ( l.sealed_by = "
        "'' OR l.sealed_on = '' OR LOWER(l.sealed_by) = LOWER(l.created_by) OR (SELECT "
        "COALESCE(SUM(share_bps), 0) FROM circular_lot_fibres f WHERE f.lot_id = l.id) <> 10000)) "
        "OR (l.status = 'closed' AND l.closed_on = '')",
        "sealed lots sum to 10000 bps and were sealed second-person",
        "{n} textile lot(s) whose composition or sealing does not reconcile",
    ),
    fail(
        "circular_sorting_runs",
        "circular_sorting_reconciliation",
        "SELECT COUNT(*) AS n FROM circular_sorting_runs r JOIN circular_lots l ON l.id = "
        "r.lot_id WHERE r.status NOT IN ('open', 'completed', 'cancelled') OR (r.status = "
        "'completed' AND ( r.completed_by = '' OR r.completed_on = '' OR r.outcome_grams <> "
        "l.total_grams OR (SELECT COALESCE(SUM(grams), 0) FROM circular_sorting_outcomes o WHERE "
        "o.run_id = r.id) <> l.total_grams OR r.landfill_grams <> COALESCE((SELECT grams FROM "
        "circular_sorting_outcomes o WHERE o.run_id = r.id AND o.outcome_kind = 'landfill'), 0)))",
        "completed sorting reconciles to the lot total to the gram",
        "{n} sorting run(s) whose outcomes do not reconcile",
    ),
    fail(
        "circular_shipments",
        "circular_shipment_fit",
        "SELECT COUNT(*) AS n FROM circular_shipments s JOIN circular_partners p ON p.id = "
        "s.partner_id JOIN circular_lots l ON l.id = s.lot_id WHERE s.grams <= 0 OR "
        "s.transport_cost_cents < 0 OR s.planned_on > s.due_on OR s.stream_kind NOT IN ('reuse', "
        "'recycle', 'downcycle', 'landfill') OR (s.status IN ('planned', 'dispatched', "
        "'received') AND ( (p.process_kind = 'reuse' AND s.stream_kind <> 'reuse') OR "
        "(p.process_kind = 'mechanical_recycling' AND s.stream_kind NOT IN ('recycle', "
        "'downcycle')) OR (p.process_kind = 'chemical_recycling' AND s.stream_kind <> 'recycle') "
        "OR (p.process_kind = 'downcycling' AND s.stream_kind <> 'downcycle') OR (p.process_kind "
        "= 'disposal' AND s.stream_kind <> 'landfill') OR s.planned_on < p.capacity_start_on OR "
        "s.planned_on > p.capacity_end_on OR s.due_on > p.certified_until_on OR EXISTS (SELECT 1 "
        "FROM circular_lot_fibres f WHERE f.lot_id = l.id AND NOT EXISTS (SELECT 1 FROM "
        "circular_partner_fibres pf WHERE pf.partner_id = p.id AND pf.fibre_kind = f.fibre_kind "
        "AND pf.max_share_bps >= f.share_bps))))",
        "live shipments fit process, fibres, capacity window and certification",
        "{n} shipment(s) that do not fit their partner",
    ),
    fail(
        "circular_shipments",
        "circular_shipment_ceilings",
        "SELECT COUNT(*) AS n FROM circular_partners p WHERE (SELECT COALESCE(SUM(grams), 0) FROM "
        "circular_shipments s WHERE s.partner_id = p.id AND s.status IN ('planned', 'dispatched', "
        "'received') AND s.planned_on BETWEEN p.capacity_start_on AND p.capacity_end_on) > "
        "p.capacity_grams",
        "committed grams never pass a partner capacity ceiling",
        "{n} partner(s) committed beyond capacity",
    ),
    fail(
        "circular_shipments",
        "circular_stream_availability",
        "SELECT COUNT(*) AS n FROM circular_sorting_outcomes o JOIN circular_sorting_runs r ON "
        "r.id = o.run_id WHERE r.status = 'completed' AND (SELECT COALESCE(SUM(grams), 0) FROM "
        "circular_shipments s WHERE s.lot_id = r.lot_id AND s.stream_kind = o.outcome_kind AND "
        "s.status IN ('planned', 'dispatched', 'received')) > o.grams",
        "promised stream grams never pass sorted grams",
        "{n} sorted stream(s) promised beyond what sorting produced",
    ),
    fail(
        "circular_shipments",
        "circular_shipment_receipt",
        "SELECT COUNT(*) AS n FROM circular_shipments s WHERE (s.status IN ('dispatched', "
        "'received') AND ( s.dispatched_by = '' OR s.dispatched_on = '' OR s.vehicle_ref = '' OR "
        "NOT EXISTS (SELECT 1 FROM circular_custody c WHERE c.shipment_id = s.id))) OR (s.status "
        "= 'received' AND ( s.received_by = '' OR s.received_on = '' OR s.received_grams < 1 OR "
        "s.received_grams > s.grams OR s.discrepancy_grams <> s.grams - s.received_grams OR "
        "LOWER(s.received_by) = LOWER(s.dispatched_by) OR NOT EXISTS (SELECT 1 FROM "
        "circular_custody c JOIN circular_partners p ON p.id = s.partner_id WHERE c.shipment_id = "
        "s.id AND c.to_party = p.code AND c.seq = (SELECT MAX(seq) FROM circular_custody WHERE "
        "shipment_id = s.id)))) OR (s.status IN ('cancelled', 'rejected') AND s.abandon_reason = "
        "'')",
        "dispatch and receipt reconcile with custody and grams",
        "{n} shipment(s) whose dispatch or receipt does not reconcile",
    ),
    fail(
        "circular_custody",
        "circular_custody_chain",
        "SELECT COUNT(*) AS n FROM circular_custody c JOIN circular_shipments s ON s.id = "
        "c.shipment_id WHERE c.seq < 1 OR c.grams < 1 OR c.grams > s.grams OR c.from_party = "
        "c.to_party OR c.seal_ref = '' OR (c.seq = 1 AND c.from_party <> (SELECT origin_code FROM "
        "circular_lots WHERE id = s.lot_id)) OR (c.seq > 1 AND NOT EXISTS (SELECT 1 FROM "
        "circular_custody prev WHERE prev.shipment_id = c.shipment_id AND prev.seq = c.seq - 1 "
        "AND prev.to_party = c.from_party AND prev.handed_on <= c.handed_on AND prev.grams >= "
        "c.grams))",
        "custody chains are sequential, continuous and never grow",
        "{n} custody handover(s) breaking the chain",
    ),
    fail(
        "circular_output_batches",
        "circular_output_reconciliation",
        "SELECT COUNT(*) AS n FROM circular_output_batches b JOIN circular_shipments s ON s.id = "
        "b.shipment_id WHERE b.input_grams < 1 OR b.gross_grams < 1 OR b.gross_grams > "
        "b.input_grams OR b.contamination_grams < 0 OR b.contamination_grams >= b.gross_grams OR "
        "b.net_grams <> b.gross_grams - b.contamination_grams OR b.evidence_ref = '' OR (b.status "
        "IN ('verified', 'rejected') AND ( b.verified_by = '' OR b.verified_on = '' OR "
        "LOWER(b.verified_by) = LOWER(b.created_by))) OR (b.status = 'rejected' AND "
        "b.rejection_reason = '') OR (b.status IN ('draft', 'verified') AND ( s.status <> "
        "'received' OR s.stream_kind <> 'recycle'))",
        "output batches reconcile net, yield inputs and verification",
        "{n} output batch(es) whose figures do not reconcile",
    ),
    fail(
        "circular_output_batches",
        "circular_output_input_ceiling",
        "SELECT COUNT(*) AS n FROM circular_shipments s WHERE s.status = 'received' AND (SELECT "
        "COALESCE(SUM(input_grams), 0) FROM circular_output_batches b WHERE b.shipment_id = s.id "
        "AND b.status IN ('draft', 'verified')) > s.received_grams",
        "batch input never overdraws landed grams",
        "{n} shipment(s) whose output input exceeds what landed",
    ),
    fail(
        "circular_claims",
        "circular_claim_conservation",
        "SELECT COUNT(*) AS n FROM circular_claims c JOIN circular_output_batches b ON b.id = "
        "c.output_batch_id WHERE c.claimed_grams < 1 OR c.product_grams < 1 OR c.claimed_grams > "
        "c.product_grams OR c.claimed_grams > b.net_grams OR c.period_start_on > c.period_end_on "
        "OR c.evidence_ref = '' OR c.claim_kind NOT IN ('recycled_content', 'fibre_to_fibre', "
        "'diversion') OR (c.status IN ('verified', 'published') AND b.status <> 'verified') OR "
        "(c.status IN ('verified', 'published', 'rejected') AND ( c.verified_by = '' OR "
        "c.verified_on = '' OR LOWER(c.verified_by) = LOWER(c.created_by))) OR (c.status = "
        "'published' AND c.published_on = '') OR (c.status = 'rejected' AND c.rejection_reason = "
        "'')",
        "claims sit inside verified output and second-person decisions",
        "{n} claim(s) breaking conservation or verification",
    ),
    fail(
        "circular_claims",
        "circular_claim_ceiling",
        "SELECT COUNT(*) AS n FROM circular_output_batches b WHERE (SELECT "
        "COALESCE(SUM(claimed_grams), 0) FROM circular_claims c WHERE c.output_batch_id = b.id "
        "AND c.status IN ('verified', 'published')) > b.net_grams",
        "verified claims never exceed verified net output",
        "{n} output batch(es) claimed beyond net output",
    ),
    fail(
        "circular_epr_obligations",
        "circular_epr_fee",
        "SELECT COUNT(*) AS n FROM circular_epr_obligations o WHERE o.rate_cents_per_kg < 1 OR "
        "o.rate_cents_per_kg > 10000 OR o.recycled_share_bps < 0 OR o.recycled_share_bps > 10000 "
        "OR o.period_start_on > o.period_end_on OR o.category NOT IN ('bed_linen', 'towels', "
        "'table_linen', 'workwear', 'uniforms', 'healthcare_textiles') OR o.placed_grams <> "
        "(SELECT COALESCE(SUM(grams), 0) FROM circular_epr_placements p WHERE p.obligation_id = "
        "o.id) OR o.fee_cents <> (o.placed_grams * o.rate_cents_per_kg * (10000 - o.discount_bps) "
        "+ 5000000) / 10000000",
        "EPR placed grams and fees recompute exactly from placements",
        "{n} EPR obligation(s) whose fee does not recompute",
    ),
    fail(
        "circular_epr_obligations",
        "circular_epr_settlement",
        "SELECT COUNT(*) AS n FROM circular_epr_obligations o WHERE o.status NOT IN ('open', "
        "'accrued', 'settled') OR (o.status IN ('accrued', 'settled') AND ( o.accrued_by = '' OR "
        "o.accrued_on = '' OR o.placed_grams < 1)) OR (o.status = 'settled' AND ( o.settled_by = "
        "'' OR o.settled_on = '' OR o.settlement_ref = '' OR o.paid_cents <> o.fee_cents OR "
        "LOWER(o.settled_by) = LOWER(o.accrued_by))) OR (o.status <> 'settled' AND o.paid_cents "
        "<> 0)",
        "EPR accrual and settlement are exact and second-person",
        "{n} EPR obligation(s) whose settlement does not reconcile",
    ),
    warn(
        "circular_partners",
        "circular_partners_draft",
        "SELECT COUNT(*) AS n FROM circular_partners WHERE status = 'draft'",
        "no recycling partners left in draft",
        "{n} recycling partner(s) left in draft",
    ),
    warn(
        "circular_lots",
        "circular_lots_received",
        "SELECT COUNT(*) AS n FROM circular_lots WHERE status = 'received'",
        "no lots waiting to seal",
        "{n} lot(s) waiting to seal",
    ),
    warn(
        "circular_sorting_runs",
        "circular_sorting_open",
        "SELECT COUNT(*) AS n FROM circular_sorting_runs WHERE status = 'open'",
        "no sorting runs open",
        "{n} sorting run(s) open",
    ),
    warn(
        "circular_shipments",
        "circular_shipments_dispatched",
        "SELECT COUNT(*) AS n FROM circular_shipments WHERE status = 'dispatched'",
        "no shipments in transit",
        "{n} shipment(s) in transit",
    ),
    warn(
        "circular_output_batches",
        "circular_outputs_draft",
        "SELECT COUNT(*) AS n FROM circular_output_batches WHERE status = 'draft'",
        "no output batches awaiting verification",
        "{n} output batch(es) awaiting verification",
    ),
    warn(
        "circular_claims",
        "circular_claims_draft",
        "SELECT COUNT(*) AS n FROM circular_claims WHERE status = 'draft'",
        "no claims awaiting verification",
        "{n} claim(s) awaiting verification",
    ),
    warn(
        "circular_epr_obligations",
        "circular_epr_accrued",
        "SELECT COUNT(*) AS n FROM circular_epr_obligations WHERE status = 'accrued'",
        "no accrued EPR duties awaiting settlement",
        "{n} accrued EPR obligation(s) awaiting settlement",
    ),
)


def circular_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
