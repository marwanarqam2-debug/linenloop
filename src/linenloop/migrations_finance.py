"""Schema migration v21: finance depth.

A chart of accounts with role mappings lets operational events
(invoices, payments, supplier bills, deposits, depreciation) become
balanced journal entries without hard-coding account numbers in the
domain. Cost centres and budgets give plant-level budget-versus-actual
reporting from those journals. Fixed assets carry their depreciation
schedule inputs; accounting periods carry the month-end checklist and
the lock that stops back-dated posting once a month is closed.
Cash-flow forecasts are stored runs so a forecast can be compared
with what actually arrived.
"""

from __future__ import annotations

FINANCE_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        21,
        """
        CREATE TABLE gl_accounts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            normal_balance TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE gl_mappings (
            id INTEGER PRIMARY KEY,
            role TEXT NOT NULL UNIQUE,
            account_code TEXT NOT NULL REFERENCES gl_accounts(code),
            created_at TEXT NOT NULL
        );
        CREATE TABLE cost_centres (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            plant_id INTEGER REFERENCES plants(id),
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE accounting_periods (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            closed_by TEXT NOT NULL DEFAULT '',
            closed_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE close_checklist_items (
            id INTEGER PRIMARY KEY,
            period_id INTEGER NOT NULL REFERENCES accounting_periods(id),
            item_key TEXT NOT NULL,
            label TEXT NOT NULL,
            required INTEGER NOT NULL DEFAULT 1,
            done_by TEXT NOT NULL DEFAULT '',
            done_at TEXT,
            note TEXT NOT NULL DEFAULT '',
            UNIQUE (period_id, item_key)
        );
        CREATE TABLE journal_entries (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            entry_date TEXT NOT NULL,
            source_kind TEXT NOT NULL DEFAULT 'manual',
            source_code TEXT NOT NULL DEFAULT '',
            memo TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft',
            reversal_of TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            posted_by TEXT NOT NULL DEFAULT '',
            posted_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX idx_journal_source
            ON journal_entries(source_kind, source_code)
            WHERE source_code <> '' AND status <> 'reversed';
        CREATE TABLE journal_lines (
            id INTEGER PRIMARY KEY,
            entry_id INTEGER NOT NULL REFERENCES journal_entries(id),
            account_code TEXT NOT NULL REFERENCES gl_accounts(code),
            debit_cents INTEGER NOT NULL DEFAULT 0,
            credit_cents INTEGER NOT NULL DEFAULT 0,
            cost_centre_code TEXT NOT NULL DEFAULT '',
            plant_id INTEGER REFERENCES plants(id),
            memo TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_journal_lines_entry ON journal_lines(entry_id);
        CREATE INDEX idx_journal_lines_account ON journal_lines(account_code);
        CREATE TABLE budgets (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_at TEXT NOT NULL
        );
        CREATE TABLE budget_lines (
            id INTEGER PRIMARY KEY,
            budget_id INTEGER NOT NULL REFERENCES budgets(id),
            cost_centre_code TEXT NOT NULL REFERENCES cost_centres(code),
            category TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            UNIQUE (budget_id, cost_centre_code, category)
        );
        CREATE TABLE fixed_assets (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            machine_id INTEGER REFERENCES machines(id),
            vehicle_id INTEGER REFERENCES vehicles(id),
            plant_id INTEGER REFERENCES plants(id),
            cost_centre_code TEXT NOT NULL DEFAULT '',
            acquired_on TEXT NOT NULL,
            cost_cents INTEGER NOT NULL,
            residual_cents INTEGER NOT NULL DEFAULT 0,
            life_months INTEGER NOT NULL,
            method TEXT NOT NULL DEFAULT 'straight_line',
            status TEXT NOT NULL DEFAULT 'active',
            disposed_on TEXT,
            disposal_cents INTEGER,
            created_at TEXT NOT NULL
        );
        CREATE TABLE depreciation_lines (
            id INTEGER PRIMARY KEY,
            asset_id INTEGER NOT NULL REFERENCES fixed_assets(id),
            period_code TEXT NOT NULL,
            period_end TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            accumulated_cents INTEGER NOT NULL,
            book_value_cents INTEGER NOT NULL,
            journal_code TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (asset_id, period_code)
        );
        CREATE TABLE cashflow_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            as_of TEXT NOT NULL,
            horizon_weeks INTEGER NOT NULL,
            opening_cents INTEGER NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE cashflow_lines (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES cashflow_runs(id),
            week_start TEXT NOT NULL,
            inflow_cents INTEGER NOT NULL,
            outflow_cents INTEGER NOT NULL,
            net_cents INTEGER NOT NULL,
            closing_cents INTEGER NOT NULL,
            UNIQUE (run_id, week_start)
        );
        """,
    ),
)
