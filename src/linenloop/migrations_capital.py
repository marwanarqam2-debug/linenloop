"""Schema migration v62: finance III -- capital, cover and covenants.

Finance I kept the books and finance II moved money across borders
and gateways; neither answers the questions a lender or investor
asks. This round adds the four records behind those answers:
trade-credit insurance (policies, per-customer insured limits, and
claims whose excess, indemnity share and recovery split are exact),
factoring preparation (receivable batches priced by advance and
fee basis points, settled recourse or non-recourse to the cent),
covenant tracking on borrowing facilities (ratio thresholds in
basis points, periodic tests with signed headroom, second-person
breach waivers), and an investor reporting pack whose revenue,
receivables ageing and customer concentration reconcile to its
lines and to the covenant, cover and factoring tables.

Money is integer USD cents and ratios are basis points throughout.
Customer and invoice references are coded strings validated in the
domain, not foreign keys: these tables stay self-contained so a
pack or a claim survives independently of the operational records
it summarises, exactly as an external report would.
"""

from __future__ import annotations

CAPITAL_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        62,
        """
        CREATE TABLE capital_policies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            insurer TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            indemnity_bps INTEGER NOT NULL,
            excess_cents INTEGER NOT NULL DEFAULT 0,
            aggregate_limit_cents INTEGER NOT NULL,
            premium_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_capital_policies_status
            ON capital_policies(status, starts_on, ends_on);
        CREATE TABLE capital_insured_limits (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            policy_id INTEGER NOT NULL REFERENCES capital_policies(id),
            customer_code TEXT NOT NULL,
            limit_cents INTEGER NOT NULL,
            approved_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_capital_limits_customer
            ON capital_insured_limits(customer_code, status, expires_on);
        CREATE TABLE capital_claims (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            policy_id INTEGER NOT NULL REFERENCES capital_policies(id),
            limit_id INTEGER NOT NULL REFERENCES capital_insured_limits(id),
            customer_code TEXT NOT NULL,
            invoice_code TEXT NOT NULL,
            loss_cents INTEGER NOT NULL,
            excess_cents INTEGER NOT NULL DEFAULT 0,
            eligible_cents INTEGER NOT NULL DEFAULT 0,
            covered_cents INTEGER NOT NULL DEFAULT 0,
            paid_cents INTEGER NOT NULL DEFAULT 0,
            recovered_cents INTEGER NOT NULL DEFAULT 0,
            insurer_recovery_cents INTEGER NOT NULL DEFAULT 0,
            retained_recovery_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'notified',
            filed_on TEXT NOT NULL,
            filed_by TEXT NOT NULL,
            assessed_on TEXT NOT NULL DEFAULT '',
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT NOT NULL DEFAULT '',
            paid_on TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_capital_claims_policy
            ON capital_claims(policy_id, status, filed_on);
        CREATE INDEX idx_capital_claims_customer
            ON capital_claims(customer_code, status);
        CREATE TABLE capital_factor_batches (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            factor_name TEXT NOT NULL,
            recourse_kind TEXT NOT NULL,
            advance_bps INTEGER NOT NULL,
            fee_bps INTEGER NOT NULL DEFAULT 0,
            gross_cents INTEGER NOT NULL DEFAULT 0,
            advance_cents INTEGER NOT NULL DEFAULT 0,
            fee_cents INTEGER NOT NULL DEFAULT 0,
            reserve_cents INTEGER NOT NULL DEFAULT 0,
            collected_cents INTEGER NOT NULL DEFAULT 0,
            shortfall_cents INTEGER NOT NULL DEFAULT 0,
            release_cents INTEGER NOT NULL DEFAULT 0,
            repayment_cents INTEGER NOT NULL DEFAULT 0,
            factor_loss_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            funded_on TEXT NOT NULL DEFAULT '',
            funded_by TEXT NOT NULL DEFAULT '',
            settled_on TEXT NOT NULL DEFAULT '',
            settled_by TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_capital_batches_status
            ON capital_factor_batches(status, funded_on);
        CREATE TABLE capital_factor_lines (
            id INTEGER PRIMARY KEY,
            batch_id INTEGER NOT NULL REFERENCES capital_factor_batches(id),
            invoice_code TEXT NOT NULL,
            customer_code TEXT NOT NULL,
            face_cents INTEGER NOT NULL,
            due_on TEXT NOT NULL,
            advance_cents INTEGER NOT NULL DEFAULT 0,
            fee_cents INTEGER NOT NULL DEFAULT 0,
            reserve_cents INTEGER NOT NULL DEFAULT 0,
            collected_cents INTEGER NOT NULL DEFAULT 0,
            shortfall_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'open',
            UNIQUE (batch_id, invoice_code)
        );
        CREATE INDEX idx_capital_factor_lines_batch
            ON capital_factor_lines(batch_id, status);
        CREATE INDEX idx_capital_factor_lines_invoice
            ON capital_factor_lines(invoice_code);
        CREATE TABLE capital_facilities (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            lender TEXT NOT NULL,
            facility_kind TEXT NOT NULL,
            limit_cents INTEGER NOT NULL,
            drawn_cents INTEGER NOT NULL DEFAULT 0,
            margin_bps INTEGER NOT NULL DEFAULT 0,
            starts_on TEXT NOT NULL,
            matures_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_capital_facilities_status
            ON capital_facilities(status, matures_on);
        CREATE TABLE capital_covenants (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            facility_id INTEGER NOT NULL REFERENCES capital_facilities(id),
            name TEXT NOT NULL,
            metric_kind TEXT NOT NULL,
            comparator TEXT NOT NULL,
            threshold_bps INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_capital_covenants_facility
            ON capital_covenants(facility_id, status);
        CREATE TABLE capital_covenant_tests (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            covenant_id INTEGER NOT NULL REFERENCES capital_covenants(id),
            period_end TEXT NOT NULL,
            numerator_cents INTEGER NOT NULL,
            denominator_cents INTEGER NOT NULL,
            ratio_bps INTEGER NOT NULL,
            threshold_bps INTEGER NOT NULL,
            comparator TEXT NOT NULL,
            result TEXT NOT NULL,
            headroom_bps INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'recorded',
            tested_by TEXT NOT NULL,
            tested_on TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (covenant_id, period_end)
        );
        CREATE INDEX idx_capital_tests_period
            ON capital_covenant_tests(period_end, result, status);
        CREATE TABLE capital_waivers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            test_id INTEGER NOT NULL REFERENCES capital_covenant_tests(id),
            reason TEXT NOT NULL,
            requested_by TEXT NOT NULL,
            requested_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'requested',
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_capital_waivers_test
            ON capital_waivers(test_id, status);
        CREATE TABLE capital_packs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            as_of TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            revenue_cents INTEGER NOT NULL DEFAULT 0,
            receivables_cents INTEGER NOT NULL DEFAULT 0,
            ageing_current_cents INTEGER NOT NULL DEFAULT 0,
            ageing_1_30_cents INTEGER NOT NULL DEFAULT 0,
            ageing_31_60_cents INTEGER NOT NULL DEFAULT 0,
            ageing_61_90_cents INTEGER NOT NULL DEFAULT 0,
            ageing_90_plus_cents INTEGER NOT NULL DEFAULT 0,
            top_customer_code TEXT NOT NULL DEFAULT '',
            concentration_bps INTEGER NOT NULL DEFAULT 0,
            customer_count INTEGER NOT NULL DEFAULT 0,
            covenant_pass INTEGER NOT NULL DEFAULT 0,
            covenant_fail INTEGER NOT NULL DEFAULT 0,
            covenant_waived INTEGER NOT NULL DEFAULT 0,
            insured_limit_cents INTEGER NOT NULL DEFAULT 0,
            claims_paid_cents INTEGER NOT NULL DEFAULT 0,
            factored_gross_cents INTEGER NOT NULL DEFAULT 0,
            finalised_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_capital_packs_period
            ON capital_packs(period_end, status);
        CREATE TABLE capital_pack_lines (
            id INTEGER PRIMARY KEY,
            pack_id INTEGER NOT NULL REFERENCES capital_packs(id),
            line_kind TEXT NOT NULL,
            customer_code TEXT NOT NULL,
            invoice_code TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            due_on TEXT NOT NULL,
            UNIQUE (pack_id, line_kind, invoice_code)
        );
        CREATE INDEX idx_capital_pack_lines_pack
            ON capital_pack_lines(pack_id, line_kind, customer_code);
        CREATE TABLE capital_pack_customers (
            id INTEGER PRIMARY KEY,
            pack_id INTEGER NOT NULL REFERENCES capital_packs(id),
            customer_code TEXT NOT NULL,
            receivable_cents INTEGER NOT NULL,
            share_bps INTEGER NOT NULL DEFAULT 0,
            UNIQUE (pack_id, customer_code)
        );
        CREATE INDEX idx_capital_pack_customers_pack
            ON capital_pack_customers(pack_id, share_bps);
        """,
    ),
)
