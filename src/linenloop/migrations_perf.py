"""Schema migrations v51-v52: indexes found by query-plan review.

Eleven child tables carried ``*_id`` columns with no index at all, so
every parent lookup (invoice lines for an invoice, payments against
an invoice, deposit applications, event bill lines, ...) was a full
table scan. These are plain B-tree indexes on the foreign-key columns
the domain actually filters by; no table shape changes.
"""

from __future__ import annotations

PERF_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        51,
        """
        CREATE INDEX idx_invoice_lines_invoice ON invoice_lines (invoice_id);
        CREATE INDEX idx_invoice_lines_item ON invoice_lines (item_id);
        CREATE INDEX idx_payments_invoice ON payments (invoice_id);
        CREATE INDEX idx_payments_customer_payment ON payments (customer_payment_id);
        CREATE INDEX idx_contract_escalations_contract
            ON contract_escalations (contract_id);
        CREATE INDEX idx_deposit_applications_deposit
            ON deposit_applications (deposit_id);
        CREATE INDEX idx_deposit_applications_invoice
            ON deposit_applications (invoice_id);
        CREATE INDEX idx_piece_life_rules_item ON piece_life_rules (item_id);
        CREATE INDEX idx_labour_standard_history_operation
            ON labour_standard_history (operation_id);
        CREATE INDEX idx_occupancy_corrections_actual
            ON occupancy_actual_corrections (actual_id);
        CREATE INDEX idx_event_bill_lines_bill ON event_bill_lines (bill_id);
        CREATE INDEX idx_towel_replenishments_programme
            ON towel_replenishments (programme_id);
        CREATE INDEX idx_careedu_collection_items_collection
            ON careedu_collection_items (collection_id);
        CREATE INDEX idx_esg_finding_responses_finding
            ON esg_finding_responses (finding_id);
        """,
    ),
    (
        52,
        """
        CREATE INDEX idx_audit_action ON audit_log (action);
        CREATE INDEX idx_deliveries_day_status ON deliveries (scheduled_on, status);
        CREATE INDEX idx_contracts_status ON contracts (status);
        CREATE INDEX idx_invoices_status ON invoices (status);
        """,
    ),
)
