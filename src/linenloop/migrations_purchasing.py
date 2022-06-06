"""Schema migration v16: purchasing, consumables and cycle counting."""

from __future__ import annotations

PURCHASING_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        16,
        """
        CREATE TABLE suppliers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            address TEXT NOT NULL DEFAULT '',
            payment_terms_days INTEGER NOT NULL DEFAULT 30,
            lead_time_days INTEGER NOT NULL DEFAULT 7,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE consumables (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            unit TEXT NOT NULL DEFAULT 'ml',
            reorder_level INTEGER NOT NULL DEFAULT 0,
            safety_stock INTEGER NOT NULL DEFAULT 0,
            storage_location TEXT NOT NULL DEFAULT '',
            hazard_class TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE consumable_balances (
            consumable_id INTEGER NOT NULL REFERENCES consumables(id),
            plant_id INTEGER NOT NULL DEFAULT 0,
            quantity INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (consumable_id, plant_id)
        );
        CREATE TABLE consumable_movements (
            id INTEGER PRIMARY KEY,
            consumable_id INTEGER NOT NULL REFERENCES consumables(id),
            plant_id INTEGER NOT NULL DEFAULT 0,
            delta INTEGER NOT NULL,
            unit_cost_millicents INTEGER NOT NULL DEFAULT 0,
            reason TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE stock_layers (
            id INTEGER PRIMARY KEY,
            consumable_id INTEGER NOT NULL REFERENCES consumables(id),
            plant_id INTEGER NOT NULL DEFAULT 0,
            quantity_remaining INTEGER NOT NULL,
            quantity_received INTEGER NOT NULL,
            total_cost_cents INTEGER NOT NULL,
            received_on TEXT NOT NULL,
            source_ref TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE supplier_products (
            id INTEGER PRIMARY KEY,
            supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
            sku TEXT NOT NULL,
            name TEXT NOT NULL,
            unit TEXT NOT NULL DEFAULT 'each',
            unit_price_cents INTEGER NOT NULL,
            consumable_id INTEGER REFERENCES consumables(id),
            item_id INTEGER REFERENCES items(id),
            pack_quantity INTEGER NOT NULL DEFAULT 1,
            min_order_quantity INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            UNIQUE (supplier_id, sku)
        );
        CREATE TABLE purchase_orders (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
            plant_id INTEGER REFERENCES plants(id),
            status TEXT NOT NULL DEFAULT 'draft',
            ordered_on TEXT,
            expected_on TEXT,
            created_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE purchase_order_lines (
            id INTEGER PRIMARY KEY,
            purchase_order_id INTEGER NOT NULL REFERENCES purchase_orders(id),
            sku TEXT NOT NULL,
            name TEXT NOT NULL,
            consumable_id INTEGER REFERENCES consumables(id),
            item_id INTEGER REFERENCES items(id),
            quantity INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL,
            received_quantity INTEGER NOT NULL DEFAULT 0,
            UNIQUE (purchase_order_id, sku)
        );
        CREATE TABLE goods_receipts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            purchase_order_id INTEGER NOT NULL REFERENCES purchase_orders(id),
            received_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'recorded',
            received_by TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE goods_receipt_lines (
            receipt_id INTEGER NOT NULL REFERENCES goods_receipts(id),
            purchase_order_line_id INTEGER NOT NULL REFERENCES purchase_order_lines(id),
            quantity_accepted INTEGER NOT NULL,
            quantity_rejected INTEGER NOT NULL DEFAULT 0,
            rejection_reason TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (receipt_id, purchase_order_line_id)
        );
        CREATE TABLE supplier_invoices (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
            purchase_order_id INTEGER REFERENCES purchase_orders(id),
            invoice_number TEXT NOT NULL,
            issued_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            tax_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'received',
            match_detail TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (supplier_id, invoice_number)
        );
        CREATE TABLE supplier_invoice_lines (
            invoice_id INTEGER NOT NULL REFERENCES supplier_invoices(id),
            purchase_order_line_id INTEGER NOT NULL REFERENCES purchase_order_lines(id),
            quantity INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL,
            PRIMARY KEY (invoice_id, purchase_order_line_id)
        );
        CREATE TABLE supplier_payments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            supplier_invoice_id INTEGER NOT NULL REFERENCES supplier_invoices(id),
            amount_cents INTEGER NOT NULL,
            paid_on TEXT NOT NULL,
            method TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE dosing_rules (
            id INTEGER PRIMARY KEY,
            program TEXT NOT NULL,
            consumable_id INTEGER NOT NULL REFERENCES consumables(id),
            quantity_per_kg INTEGER NOT NULL,
            minimum_quantity INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE (program, consumable_id)
        );
        CREATE TABLE cycle_counts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            status TEXT NOT NULL DEFAULT 'planned',
            planned_on TEXT NOT NULL,
            counted_by TEXT NOT NULL DEFAULT '',
            approved_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE cycle_count_lines (
            count_id INTEGER NOT NULL REFERENCES cycle_counts(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            location TEXT NOT NULL DEFAULT 'plant',
            system_quantity INTEGER NOT NULL,
            counted_quantity INTEGER,
            abc_class TEXT NOT NULL DEFAULT 'C',
            PRIMARY KEY (count_id, item_id, location)
        );
        CREATE INDEX idx_supplier_products_supplier ON supplier_products(supplier_id, status);
        CREATE INDEX idx_po_supplier_status ON purchase_orders(supplier_id, status);
        CREATE INDEX idx_receipts_po ON goods_receipts(purchase_order_id, received_on);
        CREATE INDEX idx_supplier_invoices_due ON supplier_invoices(status, due_on);
        CREATE INDEX idx_consumable_movements ON consumable_movements(consumable_id, created_at);
        CREATE INDEX idx_stock_layers_fifo
            ON stock_layers(consumable_id, plant_id, received_on, id);
        CREATE INDEX idx_cycle_counts_status ON cycle_counts(status, planned_on);
        """,
    ),
)
