"""Schema migration v56: retail and consumer laundry.

The consumer face of the business is not the industrial contract
book: a laundrette sells coin-op cycles over a till that must
reconcile to the cent, wash-and-fold subscriptions grant credits
that roll over only up to a cap and expire beyond it, loyalty
points earn and burn on an exact signed ledger with tiers, and
consumer orders are prepaid, taxed at the store rate, and answered
for by refunds and chargebacks that can never exceed what was paid.

Every ledger here is the truth and its balance column the mirror:
till sessions against cycle sales, cash payments, cash refunds and
till movements; subscription credits against the credit ledger;
member points against the loyalty ledger; order totals against
lines, payments and refunds. Doctor checks each mirror. All money
is integer USD cents; credits and points are whole units.
"""

from __future__ import annotations

RETAIL_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        56,
        """
        CREATE TABLE retail_stores (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            address TEXT NOT NULL DEFAULT '',
            tax_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE retail_machines (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            store_id INTEGER NOT NULL REFERENCES retail_stores(id),
            kind TEXT NOT NULL,
            capacity_grams INTEGER NOT NULL,
            cycle_price_cents INTEGER NOT NULL,
            cycle_minutes INTEGER NOT NULL,
            coin_value_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_retail_machines_store
            ON retail_machines(store_id, status);
        CREATE TABLE retail_till_sessions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            store_id INTEGER NOT NULL REFERENCES retail_stores(id),
            opened_on TEXT NOT NULL,
            opening_float_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            counted_cash_cents INTEGER,
            expected_cash_cents INTEGER,
            variance_cents INTEGER,
            variance_reason TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT '',
            closed_by TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_retail_tills_store
            ON retail_till_sessions(store_id, status);
        CREATE TABLE retail_till_movements (
            id INTEGER PRIMARY KEY,
            till_session_id INTEGER NOT NULL REFERENCES retail_till_sessions(id),
            kind TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            on_date TEXT NOT NULL,
            reference TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_retail_till_movements
            ON retail_till_movements(till_session_id, kind);
        CREATE TABLE retail_members (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            points_balance INTEGER NOT NULL DEFAULT 0,
            lifetime_points INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE retail_loyalty_ledger (
            id INTEGER PRIMARY KEY,
            member_id INTEGER NOT NULL REFERENCES retail_members(id),
            kind TEXT NOT NULL,
            points INTEGER NOT NULL,
            balance_after INTEGER NOT NULL,
            on_date TEXT NOT NULL,
            reference TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_retail_loyalty_member
            ON retail_loyalty_ledger(member_id, kind, on_date);
        CREATE TABLE retail_cycle_sales (
            id INTEGER PRIMARY KEY,
            machine_id INTEGER NOT NULL REFERENCES retail_machines(id),
            till_session_id INTEGER NOT NULL REFERENCES retail_till_sessions(id),
            member_id INTEGER REFERENCES retail_members(id),
            cycles INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            coins INTEGER NOT NULL DEFAULT 0,
            tender TEXT NOT NULL,
            on_date TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_retail_cycle_sales
            ON retail_cycle_sales(machine_id, on_date);
        CREATE INDEX idx_retail_cycle_till
            ON retail_cycle_sales(till_session_id, tender);
        CREATE TABLE retail_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            price_cents INTEGER NOT NULL,
            period_days INTEGER NOT NULL,
            credits_per_period INTEGER NOT NULL,
            rollover_cap_credits INTEGER NOT NULL DEFAULT 0,
            credit_value_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE retail_subscriptions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            member_id INTEGER NOT NULL REFERENCES retail_members(id),
            plan_id INTEGER NOT NULL REFERENCES retail_plans(id),
            store_id INTEGER NOT NULL REFERENCES retail_stores(id),
            status TEXT NOT NULL DEFAULT 'active',
            started_on TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            price_cents INTEGER NOT NULL,
            credits_balance INTEGER NOT NULL DEFAULT 0,
            renewals INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            cancelled_reason TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_retail_subs_member
            ON retail_subscriptions(member_id, status);
        CREATE TABLE retail_credit_ledger (
            id INTEGER PRIMARY KEY,
            subscription_id INTEGER NOT NULL REFERENCES retail_subscriptions(id),
            kind TEXT NOT NULL,
            credits INTEGER NOT NULL,
            balance_after INTEGER NOT NULL,
            on_date TEXT NOT NULL,
            reference TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_retail_credits_sub
            ON retail_credit_ledger(subscription_id, kind);
        CREATE TABLE retail_orders (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            member_id INTEGER NOT NULL REFERENCES retail_members(id),
            store_id INTEGER NOT NULL REFERENCES retail_stores(id),
            kind TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'placed',
            placed_on TEXT NOT NULL,
            promised_on TEXT NOT NULL,
            subtotal_cents INTEGER NOT NULL DEFAULT 0,
            discount_cents INTEGER NOT NULL DEFAULT 0,
            tax_bps INTEGER NOT NULL DEFAULT 0,
            tax_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0,
            paid_cents INTEGER NOT NULL DEFAULT 0,
            refunded_cents INTEGER NOT NULL DEFAULT 0,
            points_burned INTEGER NOT NULL DEFAULT 0,
            points_earned INTEGER NOT NULL DEFAULT 0,
            credits_used INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            cancelled_reason TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_retail_orders_member
            ON retail_orders(member_id, status);
        CREATE INDEX idx_retail_orders_store
            ON retail_orders(store_id, placed_on, status);
        CREATE TABLE retail_order_lines (
            id INTEGER PRIMARY KEY,
            order_id INTEGER NOT NULL REFERENCES retail_orders(id),
            service TEXT NOT NULL,
            description TEXT NOT NULL,
            qty INTEGER NOT NULL,
            weight_grams INTEGER NOT NULL DEFAULT 0,
            unit_cents INTEGER NOT NULL,
            line_total_cents INTEGER NOT NULL
        );
        CREATE INDEX idx_retail_order_lines ON retail_order_lines(order_id);
        CREATE TABLE retail_order_payments (
            id INTEGER PRIMARY KEY,
            order_id INTEGER NOT NULL REFERENCES retail_orders(id),
            till_session_id INTEGER REFERENCES retail_till_sessions(id),
            subscription_id INTEGER REFERENCES retail_subscriptions(id),
            tender TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            credits_used INTEGER NOT NULL DEFAULT 0,
            on_date TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_retail_payments_order
            ON retail_order_payments(order_id, tender);
        CREATE INDEX idx_retail_payments_till
            ON retail_order_payments(till_session_id, tender);
        CREATE TABLE retail_refunds (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            order_id INTEGER NOT NULL REFERENCES retail_orders(id),
            kind TEXT NOT NULL,
            status TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            fee_cents INTEGER NOT NULL DEFAULT 0,
            points_clawed_back INTEGER NOT NULL DEFAULT 0,
            reason TEXT NOT NULL,
            requested_by TEXT NOT NULL,
            requested_on TEXT NOT NULL,
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT NOT NULL DEFAULT '',
            pay_tender TEXT NOT NULL DEFAULT '',
            pay_till_session_id INTEGER REFERENCES retail_till_sessions(id),
            paid_on TEXT NOT NULL DEFAULT '',
            reference TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_retail_refunds_order
            ON retail_refunds(order_id, status);
        """,
    ),
)
