"""Schema migration v77: sustainability II -- the circular desk.

ESG states carbon and the textile round balances end-of-life mass
in aggregate, but neither follows a physical lot to a recycler.
This round does. Recycling partners declare a process kind, a
certification with an expiry date, a capacity in grams for one
explicit period, and the fibres they accept with a maximum share
cap each, so an elastane-heavy lot cannot be promised to a partner
whose line chokes on elastane. End-of-life lots carry their fibre
composition as child rows in basis points; sealing refuses unless
the shares sum to exactly 10000. Sorting runs split a sealed lot
into reuse, recycle, downcycle and landfill outcomes that must
reconcile to the lot total to the gram before the run completes.
Shipments move one sorted stream to one partner inside its
capacity and certification window, chain-of-custody handovers
record every holder in sequence, and receipt records the grams
that actually arrived. Fibre-to-fibre output batches measure
gross output, contamination and net yield against the received
grams, and recycled-content claims draw against verified net
output only. EPR obligations accrue an exact fee from placed-on-
market placements at a per-kilogram rate, eco-modulated by
recycled share, and settle to the cent.

Mass is integer grams, money integer USD cents, ratios basis
points, and no REAL column exists anywhere in the round. Origin,
operator and custodian references are coded strings validated in
the domain, and every date a decision depends on is explicit.
"""

from __future__ import annotations

CIRCULAR_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        77,
        """
        CREATE TABLE circular_partners (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            process_kind TEXT NOT NULL,
            country_code TEXT NOT NULL,
            capacity_grams INTEGER NOT NULL,
            capacity_start_on TEXT NOT NULL,
            capacity_end_on TEXT NOT NULL,
            certification_ref TEXT NOT NULL,
            certified_until_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_circular_partners_status
            ON circular_partners(status, process_kind);
        CREATE TABLE circular_lots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            source_kind TEXT NOT NULL,
            origin_code TEXT NOT NULL,
            received_on TEXT NOT NULL,
            total_grams INTEGER NOT NULL,
            item_count INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'received',
            sealed_by TEXT NOT NULL DEFAULT '',
            sealed_on TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_circular_lots_status
            ON circular_lots(status, source_kind, received_on);
        CREATE TABLE circular_partner_fibres (
            id INTEGER PRIMARY KEY,
            partner_id INTEGER NOT NULL REFERENCES circular_partners(id),
            fibre_kind TEXT NOT NULL,
            max_share_bps INTEGER NOT NULL DEFAULT 10000,
            UNIQUE (partner_id, fibre_kind)
        );
        CREATE INDEX idx_circular_partner_fibres
            ON circular_partner_fibres(partner_id, fibre_kind);
        CREATE TABLE circular_lot_fibres (
            id INTEGER PRIMARY KEY,
            lot_id INTEGER NOT NULL REFERENCES circular_lots(id),
            fibre_kind TEXT NOT NULL,
            share_bps INTEGER NOT NULL,
            UNIQUE (lot_id, fibre_kind)
        );
        CREATE INDEX idx_circular_lot_fibres
            ON circular_lot_fibres(lot_id, fibre_kind);
        CREATE TABLE circular_sorting_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            lot_id INTEGER NOT NULL REFERENCES circular_lots(id),
            sorted_on TEXT NOT NULL,
            operator_code TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            outcome_grams INTEGER NOT NULL DEFAULT 0,
            landfill_grams INTEGER NOT NULL DEFAULT 0,
            diversion_bps INTEGER NOT NULL DEFAULT 0,
            completed_by TEXT NOT NULL DEFAULT '',
            completed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_circular_sorting_lot
            ON circular_sorting_runs(lot_id, status);
        CREATE TABLE circular_sorting_outcomes (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES circular_sorting_runs(id),
            outcome_kind TEXT NOT NULL,
            grams INTEGER NOT NULL,
            destination_code TEXT NOT NULL DEFAULT '',
            UNIQUE (run_id, outcome_kind)
        );
        CREATE INDEX idx_circular_outcomes_run
            ON circular_sorting_outcomes(run_id, outcome_kind);
        CREATE TABLE circular_shipments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            lot_id INTEGER NOT NULL REFERENCES circular_lots(id),
            partner_id INTEGER NOT NULL REFERENCES circular_partners(id),
            stream_kind TEXT NOT NULL,
            grams INTEGER NOT NULL,
            transport_cost_cents INTEGER NOT NULL DEFAULT 0,
            planned_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned',
            dispatched_by TEXT NOT NULL DEFAULT '',
            dispatched_on TEXT NOT NULL DEFAULT '',
            vehicle_ref TEXT NOT NULL DEFAULT '',
            received_by TEXT NOT NULL DEFAULT '',
            received_on TEXT NOT NULL DEFAULT '',
            received_grams INTEGER NOT NULL DEFAULT 0,
            discrepancy_grams INTEGER NOT NULL DEFAULT 0,
            discrepancy_note TEXT NOT NULL DEFAULT '',
            abandon_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_circular_shipments_partner
            ON circular_shipments(partner_id, status, planned_on);
        CREATE INDEX idx_circular_shipments_lot
            ON circular_shipments(lot_id, stream_kind, status);
        CREATE TABLE circular_custody (
            id INTEGER PRIMARY KEY,
            shipment_id INTEGER NOT NULL REFERENCES circular_shipments(id),
            seq INTEGER NOT NULL,
            from_party TEXT NOT NULL,
            to_party TEXT NOT NULL,
            handed_on TEXT NOT NULL,
            grams INTEGER NOT NULL,
            seal_ref TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (shipment_id, seq)
        );
        CREATE INDEX idx_circular_custody_shipment
            ON circular_custody(shipment_id, seq);
        CREATE TABLE circular_output_batches (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            shipment_id INTEGER NOT NULL REFERENCES circular_shipments(id),
            fibre_kind TEXT NOT NULL,
            produced_on TEXT NOT NULL,
            input_grams INTEGER NOT NULL,
            gross_grams INTEGER NOT NULL,
            contamination_grams INTEGER NOT NULL,
            net_grams INTEGER NOT NULL,
            yield_bps INTEGER NOT NULL,
            evidence_ref TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            verified_by TEXT NOT NULL DEFAULT '',
            verified_on TEXT NOT NULL DEFAULT '',
            rejection_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_circular_outputs_shipment
            ON circular_output_batches(shipment_id, status);
        CREATE TABLE circular_epr_obligations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            market_code TEXT NOT NULL,
            category TEXT NOT NULL,
            period_start_on TEXT NOT NULL,
            period_end_on TEXT NOT NULL,
            rate_cents_per_kg INTEGER NOT NULL,
            recycled_share_bps INTEGER NOT NULL DEFAULT 0,
            discount_bps INTEGER NOT NULL DEFAULT 0,
            placed_grams INTEGER NOT NULL DEFAULT 0,
            fee_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'open',
            accrued_by TEXT NOT NULL DEFAULT '',
            accrued_on TEXT NOT NULL DEFAULT '',
            settled_by TEXT NOT NULL DEFAULT '',
            settled_on TEXT NOT NULL DEFAULT '',
            settlement_ref TEXT NOT NULL DEFAULT '',
            paid_cents INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (market_code, category, period_start_on, period_end_on)
        );
        CREATE INDEX idx_circular_epr_status
            ON circular_epr_obligations(status, market_code, category);
        CREATE TABLE circular_epr_placements (
            id INTEGER PRIMARY KEY,
            obligation_id INTEGER NOT NULL
                REFERENCES circular_epr_obligations(id),
            placed_on TEXT NOT NULL,
            grams INTEGER NOT NULL,
            reference TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (obligation_id, reference)
        );
        CREATE INDEX idx_circular_placements_obligation
            ON circular_epr_placements(obligation_id, placed_on);
        CREATE TABLE circular_claims (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            output_batch_id INTEGER NOT NULL
                REFERENCES circular_output_batches(id),
            claim_kind TEXT NOT NULL,
            product_ref TEXT NOT NULL,
            period_start_on TEXT NOT NULL,
            period_end_on TEXT NOT NULL,
            product_grams INTEGER NOT NULL,
            claimed_grams INTEGER NOT NULL,
            content_bps INTEGER NOT NULL,
            evidence_ref TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            verified_by TEXT NOT NULL DEFAULT '',
            verified_on TEXT NOT NULL DEFAULT '',
            published_on TEXT NOT NULL DEFAULT '',
            rejection_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_circular_claims_batch
            ON circular_claims(output_batch_id, status);
        """,
    ),
)
