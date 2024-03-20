"""Schema migration v44: finance II (treasury, FX, settlements, revenue).

Money stays USD integer cents in every ``*_cents`` column. Foreign
amounts are integer minor units beside their currency and the exact
rate fraction (numerator/denominator) they were derived at, so a
prepared invoice amount can be re-derived byte for byte and the USD
ledger never moves. Bank accounts store only a four-character account
reference tail -- enough to tell two accounts apart on a statement,
never a credential. Settlement batches store the source basename and
SHA-256, not the path, matching connector runs.
"""

from __future__ import annotations

FINANCE2_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        44,
        """
        CREATE TABLE bank_accounts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            bank_name TEXT NOT NULL,
            account_tail TEXT NOT NULL,
            kind TEXT NOT NULL,
            currency_code TEXT NOT NULL,
            opening_cents INTEGER NOT NULL DEFAULT 0,
            overdraft_limit_cents INTEGER NOT NULL DEFAULT 0,
            minimum_balance_cents INTEGER NOT NULL DEFAULT 0,
            opened_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            closed_on TEXT
        );
        CREATE INDEX idx_bank_accounts_status ON bank_accounts(status, code);
        CREATE TABLE bank_movements (
            id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES bank_accounts(id),
            kind TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            value_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            transfer_id INTEGER,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_bank_movements_account
            ON bank_movements(account_id, value_on, id);
        CREATE TABLE bank_transfers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            from_account_id INTEGER NOT NULL REFERENCES bank_accounts(id),
            to_account_id INTEGER NOT NULL REFERENCES bank_accounts(id),
            amount_cents INTEGER NOT NULL,
            value_on TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            executed_on TEXT,
            reversed_on TEXT,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_bank_transfers_status ON bank_transfers(status, value_on);
        CREATE TABLE currencies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            minor_exponent INTEGER NOT NULL,
            symbol TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE fx_rates (
            id INTEGER PRIMARY KEY,
            currency_code TEXT NOT NULL REFERENCES currencies(code),
            effective_on TEXT NOT NULL,
            rate_numerator INTEGER NOT NULL,
            rate_denominator INTEGER NOT NULL,
            rate_text TEXT NOT NULL,
            source TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (currency_code, effective_on)
        );
        CREATE INDEX idx_fx_rates_lookup ON fx_rates(currency_code, effective_on);
        CREATE TABLE invoice_fx_amounts (
            id INTEGER PRIMARY KEY,
            invoice_id INTEGER NOT NULL UNIQUE REFERENCES invoices(id),
            currency_code TEXT NOT NULL REFERENCES currencies(code),
            minor_exponent INTEGER NOT NULL,
            rate_numerator INTEGER NOT NULL,
            rate_denominator INTEGER NOT NULL,
            rate_text TEXT NOT NULL,
            rate_effective_on TEXT NOT NULL,
            as_of TEXT NOT NULL,
            usd_subtotal_cents INTEGER NOT NULL,
            usd_tax_cents INTEGER NOT NULL,
            usd_total_cents INTEGER NOT NULL,
            usd_balance_cents INTEGER NOT NULL,
            foreign_subtotal_minor INTEGER NOT NULL,
            foreign_tax_minor INTEGER NOT NULL,
            foreign_total_minor INTEGER NOT NULL,
            foreign_balance_minor INTEGER NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE payment_gateways (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            fee_bps INTEGER NOT NULL DEFAULT 0,
            fee_tolerance_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE settlement_batches (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            gateway_id INTEGER NOT NULL REFERENCES payment_gateways(id),
            source_name TEXT NOT NULL DEFAULT '',
            source_sha256 TEXT NOT NULL,
            source_format TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'imported',
            rows_total INTEGER NOT NULL DEFAULT 0,
            rows_ok INTEGER NOT NULL DEFAULT 0,
            rows_failed INTEGER NOT NULL DEFAULT 0,
            gross_cents INTEGER NOT NULL DEFAULT 0,
            fee_cents INTEGER NOT NULL DEFAULT 0,
            net_cents INTEGER NOT NULL DEFAULT 0,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (gateway_id, source_sha256)
        );
        CREATE INDEX idx_settlement_batches_gateway
            ON settlement_batches(gateway_id, id);
        CREATE TABLE settlement_lines (
            id INTEGER PRIMARY KEY,
            batch_id INTEGER NOT NULL REFERENCES settlement_batches(id),
            row_number INTEGER NOT NULL,
            settlement_ref TEXT NOT NULL,
            payment_ref TEXT NOT NULL DEFAULT '',
            invoice_code TEXT NOT NULL DEFAULT '',
            gross_cents INTEGER NOT NULL,
            fee_cents INTEGER NOT NULL,
            net_cents INTEGER NOT NULL,
            currency_code TEXT NOT NULL,
            settled_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'unmatched',
            customer_payment_id INTEGER REFERENCES customer_payments(id),
            matched_by TEXT NOT NULL DEFAULT '',
            matched_at TEXT,
            UNIQUE (batch_id, settlement_ref)
        );
        CREATE INDEX idx_settlement_lines_batch
            ON settlement_lines(batch_id, status, id);
        CREATE INDEX idx_settlement_lines_payment
            ON settlement_lines(customer_payment_id);
        CREATE TABLE settlement_exceptions (
            id INTEGER PRIMARY KEY,
            batch_id INTEGER NOT NULL REFERENCES settlement_batches(id),
            line_id INTEGER REFERENCES settlement_lines(id),
            row_number INTEGER NOT NULL DEFAULT 0,
            kind TEXT NOT NULL,
            detail TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            resolution TEXT NOT NULL DEFAULT '',
            resolved_by TEXT NOT NULL DEFAULT '',
            resolved_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_settlement_exceptions_batch
            ON settlement_exceptions(batch_id, status, id);
        CREATE TABLE dunning_policies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE dunning_policy_steps (
            id INTEGER PRIMARY KEY,
            policy_id INTEGER NOT NULL REFERENCES dunning_policies(id),
            step_no INTEGER NOT NULL,
            min_days_overdue INTEGER NOT NULL,
            action TEXT NOT NULL,
            wait_days INTEGER NOT NULL,
            fee_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (policy_id, step_no)
        );
        CREATE TABLE dunning_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            policy_id INTEGER NOT NULL REFERENCES dunning_policies(id),
            as_of TEXT NOT NULL,
            items_created INTEGER NOT NULL DEFAULT 0,
            items_skipped INTEGER NOT NULL DEFAULT 0,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE dunning_run_items (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES dunning_runs(id),
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            step_no INTEGER NOT NULL,
            action TEXT NOT NULL,
            days_overdue INTEGER NOT NULL,
            balance_cents INTEGER NOT NULL,
            fee_cents INTEGER NOT NULL DEFAULT 0,
            next_action_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            sent_on TEXT,
            UNIQUE (run_id, invoice_id)
        );
        CREATE INDEX idx_dunning_items_invoice
            ON dunning_run_items(invoice_id, step_no);
        CREATE TABLE payment_promises (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            amount_cents INTEGER NOT NULL,
            balance_at_promise_cents INTEGER NOT NULL,
            promised_on TEXT NOT NULL,
            grace_days INTEGER NOT NULL DEFAULT 0,
            channel TEXT NOT NULL,
            contact TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            override_reason TEXT NOT NULL DEFAULT '',
            evaluated_on TEXT,
            broken_on TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_promises_invoice ON payment_promises(invoice_id, status);
        CREATE TABLE revenue_schedules (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER REFERENCES customers(id),
            invoice_id INTEGER REFERENCES invoices(id),
            description TEXT NOT NULL,
            total_cents INTEGER NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            method TEXT NOT NULL DEFAULT 'straight_line_days',
            status TEXT NOT NULL DEFAULT 'draft',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_revenue_schedules_status
            ON revenue_schedules(status, code);
        CREATE TABLE revenue_schedule_lines (
            id INTEGER PRIMARY KEY,
            schedule_id INTEGER NOT NULL REFERENCES revenue_schedules(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            days INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            UNIQUE (schedule_id, period_start)
        );
        CREATE TABLE revenue_recognition_entries (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            schedule_id INTEGER NOT NULL REFERENCES revenue_schedules(id),
            line_id INTEGER NOT NULL REFERENCES revenue_schedule_lines(id),
            amount_cents INTEGER NOT NULL,
            recognized_on TEXT NOT NULL,
            deferred_before_cents INTEGER NOT NULL,
            deferred_after_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'posted',
            reversal_reason TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_revenue_entries_schedule
            ON revenue_recognition_entries(schedule_id, status, id);
        """,
    ),
)
