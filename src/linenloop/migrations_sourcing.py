"""Schema migration v30: procurement and inventory optimisation.

Purchasing so far reacts: a reorder report, a suggestion, an order.
This round plans. ``purchase_plans``/``purchase_plan_lines`` snapshot a
demand-driven plan (usage, lead time, safety stock, need-by date) that
a second person approves before lines convert to draft purchase
orders. ``supplier_contracts`` with ``rebate_tiers`` turns volume into
money back: ``rebate_accruals`` pin the spend and rate for a period,
``rebate_claims`` track claiming and settlement. Consignment stock is
held but not owned, so it gets its own ledger
(``consignment_agreements``/``consignment_movements``) and consumption
-- not receipt -- creates a ``consignment_payables`` row.
``vmi_agreements`` set min/max bands a supplier replenishes against,
with ``vmi_proposals`` as the auditable proposal trail.
``spare_profiles`` carry VED criticality and the cost inputs the
min/max optimisation needs. Quantities are integer base units and
money integer cents (millicents only where a per-base-unit price
would otherwise round to zero, matching consumable movements).
"""

from __future__ import annotations

SOURCING_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        30,
        """
        CREATE TABLE purchase_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            status TEXT NOT NULL DEFAULT 'draft',
            as_of TEXT NOT NULL,
            horizon_days INTEGER NOT NULL DEFAULT 30,
            window_days INTEGER NOT NULL DEFAULT 90,
            service_level_percent INTEGER NOT NULL DEFAULT 95,
            created_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE purchase_plan_lines (
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES purchase_plans(id),
            consumable_id INTEGER NOT NULL REFERENCES consumables(id),
            supplier_id INTEGER REFERENCES suppliers(id),
            sku TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'proposed',
            on_hand INTEGER NOT NULL DEFAULT 0,
            on_order INTEGER NOT NULL DEFAULT 0,
            daily_mean_milli INTEGER NOT NULL DEFAULT 0,
            daily_stddev_milli INTEGER NOT NULL DEFAULT 0,
            lead_time_days INTEGER NOT NULL DEFAULT 0,
            safety_stock INTEGER NOT NULL DEFAULT 0,
            reorder_point INTEGER NOT NULL DEFAULT 0,
            need_quantity INTEGER NOT NULL DEFAULT 0,
            packs INTEGER NOT NULL DEFAULT 0,
            pack_quantity INTEGER NOT NULL DEFAULT 1,
            unit_price_cents INTEGER NOT NULL DEFAULT 0,
            estimated_cost_cents INTEGER NOT NULL DEFAULT 0,
            need_by_on TEXT NOT NULL,
            order_by_on TEXT NOT NULL,
            purchase_order_id INTEGER REFERENCES purchase_orders(id),
            reason TEXT NOT NULL DEFAULT '',
            UNIQUE (plan_id, consumable_id)
        );
        CREATE TABLE supplier_contracts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
            title TEXT NOT NULL,
            basis TEXT NOT NULL DEFAULT 'invoices',
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE rebate_tiers (
            id INTEGER PRIMARY KEY,
            contract_id INTEGER NOT NULL REFERENCES supplier_contracts(id),
            threshold_cents INTEGER NOT NULL,
            rate_bps INTEGER NOT NULL,
            UNIQUE (contract_id, threshold_cents)
        );
        CREATE TABLE rebate_accruals (
            id INTEGER PRIMARY KEY,
            contract_id INTEGER NOT NULL REFERENCES supplier_contracts(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            spend_cents INTEGER NOT NULL DEFAULT 0,
            rate_bps INTEGER NOT NULL DEFAULT 0,
            accrued_cents INTEGER NOT NULL DEFAULT 0,
            computed_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (contract_id, period_start, period_end)
        );
        CREATE TABLE rebate_claims (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            contract_id INTEGER NOT NULL REFERENCES supplier_contracts(id),
            accrual_id INTEGER NOT NULL REFERENCES rebate_accruals(id),
            amount_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            submitted_on TEXT,
            settled_on TEXT,
            settlement_ref TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE consignment_agreements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
            plant_id INTEGER REFERENCES plants(id),
            consumable_id INTEGER NOT NULL REFERENCES consumables(id),
            sku TEXT NOT NULL DEFAULT '',
            unit_price_millicents INTEGER NOT NULL DEFAULT 0,
            max_quantity INTEGER NOT NULL DEFAULT 0,
            held_quantity INTEGER NOT NULL DEFAULT 0,
            starts_on TEXT NOT NULL,
            ends_on TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE consignment_movements (
            id INTEGER PRIMARY KEY,
            agreement_id INTEGER NOT NULL REFERENCES consignment_agreements(id),
            kind TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            payable_cents INTEGER NOT NULL DEFAULT 0,
            occurred_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE consignment_payables (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            agreement_id INTEGER NOT NULL REFERENCES consignment_agreements(id),
            movement_id INTEGER NOT NULL UNIQUE REFERENCES consignment_movements(id),
            quantity INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            due_on TEXT NOT NULL,
            settled_on TEXT,
            settlement_ref TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE vmi_agreements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
            plant_id INTEGER REFERENCES plants(id),
            consumable_id INTEGER NOT NULL REFERENCES consumables(id),
            sku TEXT NOT NULL,
            min_quantity INTEGER NOT NULL,
            max_quantity INTEGER NOT NULL,
            review_days INTEGER NOT NULL DEFAULT 7,
            status TEXT NOT NULL DEFAULT 'draft',
            starts_on TEXT NOT NULL,
            created_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE vmi_proposals (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            agreement_id INTEGER NOT NULL REFERENCES vmi_agreements(id),
            proposed_on TEXT NOT NULL,
            on_hand INTEGER NOT NULL DEFAULT 0,
            packs INTEGER NOT NULL,
            pack_quantity INTEGER NOT NULL DEFAULT 1,
            unit_price_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'proposed',
            decided_by TEXT NOT NULL DEFAULT '',
            purchase_order_id INTEGER REFERENCES purchase_orders(id),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE spare_profiles (
            id INTEGER PRIMARY KEY,
            consumable_id INTEGER NOT NULL UNIQUE REFERENCES consumables(id),
            criticality TEXT NOT NULL DEFAULT 'D',
            lead_time_days INTEGER NOT NULL DEFAULT 7,
            unit_cost_cents INTEGER NOT NULL DEFAULT 0,
            holding_rate_bps INTEGER NOT NULL DEFAULT 2000,
            stockout_cost_cents INTEGER NOT NULL DEFAULT 0,
            service_level_percent INTEGER NOT NULL DEFAULT 95,
            min_quantity INTEGER NOT NULL DEFAULT 0,
            max_quantity INTEGER NOT NULL DEFAULT 0,
            review_days INTEGER NOT NULL DEFAULT 30,
            notes TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX idx_purchase_plans_status ON purchase_plans(status, as_of);
        CREATE INDEX idx_plan_lines_plan ON purchase_plan_lines(plan_id, status);
        CREATE INDEX idx_supplier_contracts_supplier
            ON supplier_contracts(supplier_id, status);
        CREATE INDEX idx_rebate_claims_contract ON rebate_claims(contract_id, status);
        CREATE INDEX idx_consignment_agreements_supplier
            ON consignment_agreements(supplier_id, status);
        CREATE INDEX idx_consignment_movements
            ON consignment_movements(agreement_id, occurred_on);
        CREATE INDEX idx_consignment_payables_due
            ON consignment_payables(status, due_on);
        CREATE INDEX idx_vmi_agreements_supplier ON vmi_agreements(supplier_id, status);
        CREATE INDEX idx_vmi_proposals_agreement ON vmi_proposals(agreement_id, status);
        """,
    ),
)
