"""Schema migration v54: customer portal depth.

The portal is the customer-facing layer over records the plant
already keeps -- customers, sites, contracts with par levels,
deliveries and service credits are read, never re-recorded. What
this round adds is who may act for a customer (portal accounts with
roles and site grants), the self-service ordering rules they order
under (placement windows, cut-offs, lead days, min/max quantities,
pack multiples), the orders themselves valued exactly at contract
rental prices, approval chains with thresholds, delegation and
escalation, usage snapshots that reconcile to deliveries, SLA
reporting packs (OTIF, shortages, credits), and notification preferences.

Honest limit, as in the care-education safeguarding round: portal
accounts, approvers, delegations and actors are attribution recorded
by the operator, not authentication of the people named. There are
no passwords, sessions or tokens in this schema, and nothing here
proves who clicked. The value is the trail -- every order, decision
and preference is named, dated and audited -- not proof of identity.
A deployment that exposes this to customers must put real
authentication in front of it and feed the authenticated identity
in as the actor. No credential columns exist to leak.
"""

from __future__ import annotations

PORTAL_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        54,
        """
        CREATE TABLE portal_accounts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            display_name TEXT NOT NULL,
            email TEXT NOT NULL,
            role TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'invited',
            invited_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            status_changed_on TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_portal_accounts_customer
            ON portal_accounts(customer_id, status);
        CREATE TABLE portal_site_grants (
            id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES portal_accounts(id),
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            access TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            granted_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            revoked_by TEXT NOT NULL DEFAULT '',
            revoked_on TEXT NOT NULL DEFAULT '',
            UNIQUE (account_id, site_id)
        );
        CREATE INDEX idx_portal_grants_account
            ON portal_site_grants(account_id, status);
        CREATE TABLE portal_order_rules (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            contract_id INTEGER REFERENCES contracts(id),
            order_weekdays TEXT NOT NULL,
            window_start TEXT NOT NULL,
            window_end TEXT NOT NULL,
            cutoff_time TEXT NOT NULL,
            lead_days INTEGER NOT NULL,
            min_total_pieces INTEGER NOT NULL,
            max_total_pieces INTEGER NOT NULL,
            min_line_qty INTEGER NOT NULL,
            max_line_qty INTEGER NOT NULL,
            pack_multiple INTEGER NOT NULL DEFAULT 1,
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_portal_rules_scope
            ON portal_order_rules(customer_id, site_id, status);
        CREATE TABLE portal_rule_lines (
            id INTEGER PRIMARY KEY,
            rule_id INTEGER NOT NULL REFERENCES portal_order_rules(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            min_qty INTEGER NOT NULL,
            max_qty INTEGER NOT NULL,
            pack_multiple INTEGER NOT NULL,
            par_override INTEGER,
            UNIQUE (rule_id, item_id)
        );
        CREATE TABLE portal_stock_counts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            account_id INTEGER NOT NULL REFERENCES portal_accounts(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            on_hand INTEGER NOT NULL,
            counted_on TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_portal_counts_scope
            ON portal_stock_counts(customer_id, site_id, item_id, counted_on);
        CREATE TABLE portal_orders (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            account_id INTEGER NOT NULL REFERENCES portal_accounts(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            contract_id INTEGER NOT NULL REFERENCES contracts(id),
            rule_id INTEGER NOT NULL REFERENCES portal_order_rules(id),
            placed_at TEXT NOT NULL,
            delivery_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            total_pieces INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0,
            auto_approved INTEGER NOT NULL DEFAULT 0,
            submitted_on TEXT NOT NULL DEFAULT '',
            decided_on TEXT NOT NULL DEFAULT '',
            cancel_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_portal_orders_customer
            ON portal_orders(customer_id, status, delivery_on);
        CREATE TABLE portal_order_lines (
            id INTEGER PRIMARY KEY,
            order_id INTEGER NOT NULL REFERENCES portal_orders(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            quantity INTEGER NOT NULL,
            unit_cents INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            par_level INTEGER NOT NULL,
            on_hand INTEGER,
            suggested_qty INTEGER,
            UNIQUE (order_id, item_id)
        );
        CREATE TABLE portal_approval_policies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            threshold_cents INTEGER NOT NULL,
            threshold_pieces INTEGER NOT NULL,
            required_role TEXT NOT NULL,
            levels INTEGER NOT NULL DEFAULT 1,
            escalation_hours INTEGER NOT NULL DEFAULT 48,
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_portal_policies_scope
            ON portal_approval_policies(customer_id, site_id, status);
        CREATE TABLE portal_approval_steps (
            id INTEGER PRIMARY KEY,
            order_id INTEGER NOT NULL REFERENCES portal_orders(id),
            level INTEGER NOT NULL,
            required_role TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            due_on TEXT NOT NULL,
            decided_by_account_id INTEGER REFERENCES portal_accounts(id),
            delegated_from_account_id INTEGER REFERENCES portal_accounts(id),
            decided_on TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            escalated_on TEXT NOT NULL DEFAULT '',
            UNIQUE (order_id, level)
        );
        CREATE INDEX idx_portal_steps_status
            ON portal_approval_steps(status, due_on);
        CREATE TABLE portal_delegations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            from_account_id INTEGER NOT NULL REFERENCES portal_accounts(id),
            to_account_id INTEGER NOT NULL REFERENCES portal_accounts(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            valid_from TEXT NOT NULL,
            valid_to TEXT NOT NULL,
            max_cents INTEGER NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            revoked_by TEXT NOT NULL DEFAULT '',
            revoked_on TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_portal_delegations_to
            ON portal_delegations(to_account_id, status, valid_from);
        CREATE TABLE portal_usage_snapshots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            deliveries INTEGER NOT NULL DEFAULT 0,
            planned_pieces INTEGER NOT NULL DEFAULT 0,
            delivered_pieces INTEGER NOT NULL DEFAULT 0,
            collected_pieces INTEGER NOT NULL DEFAULT 0,
            shortage_pieces INTEGER NOT NULL DEFAULT 0,
            value_cents INTEGER NOT NULL DEFAULT 0,
            reconciled INTEGER NOT NULL DEFAULT 0,
            generated_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_portal_usage_customer
            ON portal_usage_snapshots(customer_id, period_start);
        CREATE TABLE portal_usage_lines (
            id INTEGER PRIMARY KEY,
            snapshot_id INTEGER NOT NULL REFERENCES portal_usage_snapshots(id),
            dimension TEXT NOT NULL,
            dimension_key TEXT NOT NULL,
            deliveries INTEGER NOT NULL DEFAULT 0,
            planned_pieces INTEGER NOT NULL DEFAULT 0,
            delivered_pieces INTEGER NOT NULL DEFAULT 0,
            collected_pieces INTEGER NOT NULL DEFAULT 0,
            shortage_pieces INTEGER NOT NULL DEFAULT 0,
            value_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (snapshot_id, dimension, dimension_key)
        );
        CREATE TABLE portal_sla_packs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            deliveries INTEGER NOT NULL DEFAULT 0,
            on_time INTEGER NOT NULL DEFAULT 0,
            in_full INTEGER NOT NULL DEFAULT 0,
            otif INTEGER NOT NULL DEFAULT 0,
            otif_bps INTEGER,
            target_bps INTEGER,
            meets_target INTEGER,
            planned_pieces INTEGER NOT NULL DEFAULT 0,
            delivered_pieces INTEGER NOT NULL DEFAULT 0,
            shortage_pieces INTEGER NOT NULL DEFAULT 0,
            short_lines INTEGER NOT NULL DEFAULT 0,
            credits_count INTEGER NOT NULL DEFAULT 0,
            credits_cents INTEGER NOT NULL DEFAULT 0,
            credits_applied_cents INTEGER NOT NULL DEFAULT 0,
            generated_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            published_by TEXT NOT NULL DEFAULT '',
            published_on TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_portal_sla_customer
            ON portal_sla_packs(customer_id, period_start, status);
        CREATE TABLE portal_sla_lines (
            id INTEGER PRIMARY KEY,
            pack_id INTEGER NOT NULL REFERENCES portal_sla_packs(id),
            delivery_id INTEGER NOT NULL REFERENCES deliveries(id),
            delivery_code TEXT NOT NULL,
            site_code TEXT NOT NULL DEFAULT '',
            scheduled_on TEXT NOT NULL,
            completed_on TEXT NOT NULL DEFAULT '',
            on_time INTEGER NOT NULL,
            in_full INTEGER NOT NULL,
            planned_pieces INTEGER NOT NULL,
            delivered_pieces INTEGER NOT NULL,
            shortage_pieces INTEGER NOT NULL,
            UNIQUE (pack_id, delivery_id)
        );
        CREATE TABLE portal_notification_prefs (
            id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL REFERENCES portal_accounts(id),
            event_kind TEXT NOT NULL,
            channel TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            digest TEXT NOT NULL DEFAULT 'immediate',
            quiet_start TEXT NOT NULL DEFAULT '',
            quiet_end TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (account_id, event_kind, channel)
        );
        CREATE TABLE portal_notifications (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            account_id INTEGER NOT NULL REFERENCES portal_accounts(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            event_kind TEXT NOT NULL,
            channel TEXT NOT NULL,
            subject TEXT NOT NULL,
            reference_code TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'queued',
            suppress_reason TEXT NOT NULL DEFAULT '',
            queued_on TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_portal_notifications_account
            ON portal_notifications(account_id, status, queued_on);
        """,
    ),
)
