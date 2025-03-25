"""Schema migration v55: defence and emergency services.

Uniformed services are not ordinary rental customers: a battalion
deploying, a fire crew whose kit came back smoke-contaminated, and a
flood-relief operation drawing on a regional stockpile all need
accounting an ordinary par-level contract cannot state. This round
adds the units themselves (military, fire, police, ambulance, civil
defence) under their billing customer, laundry/uniform/decon/standby
contracts priced per piece, deployment kits scaled per person with
a spare allowance, deployments that snapshot kit lines and grade
every returned piece, uniform programmes with per-wearer issue and
return, decontamination batches whose cleared/failed/disposed split
must account for every contaminated piece, relief stockpiles with a
movement ledger, disaster-relief operations with item demands, and
allocation runs that split a short stockpile across competing
operations by exact weighted largest-remainder arithmetic.
Readiness snapshots score coverage, kit fill, uniform currency,
decon clearance and stockpile fill in basis points.

Honest limit, as in the portal round: wearer references, unit
contacts and actors are attribution recorded by the operator, not
identity proof, and nothing here tracks classified movements -- a
deployment row states linen quantities and dates the operator
chose to record, nothing more.
"""

from __future__ import annotations

DEFENCE_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        55,
        """
        CREATE TABLE defence_units (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            name TEXT NOT NULL, kind TEXT NOT NULL,
            personnel INTEGER NOT NULL DEFAULT 0,
            location TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_defence_units_customer
            ON defence_units(customer_id, status);
        CREATE TABLE defence_contracts (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            unit_id INTEGER NOT NULL REFERENCES defence_units(id),
            kind TEXT NOT NULL, starts_on TEXT NOT NULL, ends_on TEXT,
            turnaround_hours INTEGER NOT NULL,
            urgency_bps INTEGER NOT NULL DEFAULT 0,
            min_charge_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_defence_contracts_unit
            ON defence_contracts(unit_id, status);
        CREATE TABLE defence_contract_lines (
            id INTEGER PRIMARY KEY,
            contract_id INTEGER NOT NULL REFERENCES defence_contracts(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            unit_price_cents INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            par_pieces INTEGER NOT NULL DEFAULT 0,
            UNIQUE (contract_id, item_id)
        );
        CREATE TABLE defence_kits (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            contract_id INTEGER NOT NULL REFERENCES defence_contracts(id),
            unit_id INTEGER NOT NULL REFERENCES defence_units(id),
            name TEXT NOT NULL, spare_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE defence_kit_lines (
            id INTEGER PRIMARY KEY,
            kit_id INTEGER NOT NULL REFERENCES defence_kits(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            qty_per_person INTEGER NOT NULL,
            UNIQUE (kit_id, item_id)
        );
        CREATE TABLE defence_deployments (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            kit_id INTEGER NOT NULL REFERENCES defence_kits(id),
            unit_id INTEGER NOT NULL REFERENCES defence_units(id),
            contract_id INTEGER NOT NULL REFERENCES defence_contracts(id),
            personnel INTEGER NOT NULL, starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL, damage_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'planned',
            required_pieces INTEGER NOT NULL DEFAULT 0,
            issued_pieces INTEGER NOT NULL DEFAULT 0,
            wash_cents INTEGER NOT NULL DEFAULT 0,
            replacement_cents INTEGER NOT NULL DEFAULT 0,
            damage_cents INTEGER NOT NULL DEFAULT 0,
            loss_cents INTEGER NOT NULL DEFAULT 0,
            late_cents INTEGER NOT NULL DEFAULT 0,
            charges_cents INTEGER NOT NULL DEFAULT 0,
            issued_on TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_defence_deployments_unit
            ON defence_deployments(unit_id, status);
        CREATE TABLE defence_deployment_lines (
            id INTEGER PRIMARY KEY,
            deployment_id INTEGER NOT NULL REFERENCES defence_deployments(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            required_qty INTEGER NOT NULL, issued_qty INTEGER NOT NULL DEFAULT 0,
            returned_good INTEGER NOT NULL DEFAULT 0,
            damaged INTEGER NOT NULL DEFAULT 0, lost INTEGER NOT NULL DEFAULT 0,
            unit_price_cents INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            UNIQUE (deployment_id, item_id)
        );
        CREATE TABLE defence_uniform_programmes (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            unit_id INTEGER NOT NULL REFERENCES defence_units(id),
            contract_id INTEGER NOT NULL REFERENCES defence_contracts(id),
            name TEXT NOT NULL, wearers INTEGER NOT NULL,
            sets_per_wearer INTEGER NOT NULL, turnaround_days INTEGER NOT NULL,
            decon_protocol TEXT NOT NULL, damage_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE defence_programme_lines (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL
                REFERENCES defence_uniform_programmes(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            qty_per_set INTEGER NOT NULL,
            UNIQUE (programme_id, item_id)
        );
        CREATE TABLE defence_issues (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL
                REFERENCES defence_uniform_programmes(id),
            unit_id INTEGER NOT NULL REFERENCES defence_units(id),
            wearer_ref TEXT NOT NULL, sets INTEGER NOT NULL DEFAULT 1,
            issued_on TEXT NOT NULL, due_on TEXT NOT NULL,
            returned_on TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'issued',
            pieces INTEGER NOT NULL DEFAULT 0,
            accounted_pieces INTEGER NOT NULL DEFAULT 0,
            contaminated_pieces INTEGER NOT NULL DEFAULT 0,
            value_cents INTEGER NOT NULL DEFAULT 0,
            charges_cents INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_defence_issues_programme
            ON defence_issues(programme_id, status, due_on);
        CREATE TABLE defence_issue_lines (
            id INTEGER PRIMARY KEY,
            issue_id INTEGER NOT NULL REFERENCES defence_issues(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            issued_qty INTEGER NOT NULL, returned_good INTEGER NOT NULL DEFAULT 0,
            contaminated INTEGER NOT NULL DEFAULT 0,
            damaged INTEGER NOT NULL DEFAULT 0, lost INTEGER NOT NULL DEFAULT 0,
            unit_price_cents INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            UNIQUE (issue_id, item_id)
        );
        CREATE TABLE defence_decon_batches (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            issue_id INTEGER NOT NULL REFERENCES defence_issues(id),
            unit_id INTEGER NOT NULL REFERENCES defence_units(id),
            contaminant TEXT NOT NULL, protocol TEXT NOT NULL,
            pieces INTEGER NOT NULL, cleared INTEGER NOT NULL DEFAULT 0,
            failed INTEGER NOT NULL DEFAULT 0,
            disposed INTEGER NOT NULL DEFAULT 0,
            cost_cents_per_piece INTEGER NOT NULL DEFAULT 0,
            total_cost_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'queued',
            completed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL,
            completed_by TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_defence_decon_issue
            ON defence_decon_batches(issue_id, status);
        CREATE TABLE defence_stockpiles (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL, kind TEXT NOT NULL, location TEXT NOT NULL,
            capacity_pieces INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE defence_stockpile_lines (
            id INTEGER PRIMARY KEY,
            stockpile_id INTEGER NOT NULL REFERENCES defence_stockpiles(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            target_pieces INTEGER NOT NULL, on_hand INTEGER NOT NULL DEFAULT 0,
            reserved INTEGER NOT NULL DEFAULT 0,
            unit_cost_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (stockpile_id, item_id)
        );
        CREATE TABLE defence_stockpile_movements (
            id INTEGER PRIMARY KEY,
            stockpile_id INTEGER NOT NULL REFERENCES defence_stockpiles(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            kind TEXT NOT NULL, quantity INTEGER NOT NULL,
            on_date TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_defence_movements_stockpile
            ON defence_stockpile_movements(stockpile_id, on_date);
        CREATE TABLE defence_relief_ops (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL, kind TEXT NOT NULL, location TEXT NOT NULL,
            beneficiaries INTEGER NOT NULL DEFAULT 0,
            priority INTEGER NOT NULL DEFAULT 3,
            starts_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'declared',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE INDEX idx_defence_relief_status
            ON defence_relief_ops(status, priority);
        CREATE TABLE defence_relief_demands (
            id INTEGER PRIMARY KEY,
            op_id INTEGER NOT NULL REFERENCES defence_relief_ops(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            needed INTEGER NOT NULL, allocated INTEGER NOT NULL DEFAULT 0,
            delivered INTEGER NOT NULL DEFAULT 0,
            UNIQUE (op_id, item_id)
        );
        CREATE TABLE defence_allocations (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            stockpile_id INTEGER NOT NULL REFERENCES defence_stockpiles(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            on_date TEXT NOT NULL, available INTEGER NOT NULL,
            total_allocated INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'reserved',
            dispatched_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE defence_allocation_lines (
            id INTEGER PRIMARY KEY,
            allocation_id INTEGER NOT NULL REFERENCES defence_allocations(id),
            op_id INTEGER NOT NULL REFERENCES defence_relief_ops(id),
            requested INTEGER NOT NULL, weight INTEGER NOT NULL,
            allocated INTEGER NOT NULL DEFAULT 0,
            UNIQUE (allocation_id, op_id)
        );
        CREATE TABLE defence_readiness (
            id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE,
            as_of TEXT NOT NULL, overall_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            generated_by TEXT NOT NULL, created_at TEXT NOT NULL,
            published_by TEXT NOT NULL DEFAULT '',
            published_on TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE defence_readiness_lines (
            id INTEGER PRIMARY KEY,
            readiness_id INTEGER NOT NULL REFERENCES defence_readiness(id),
            dimension TEXT NOT NULL, numerator INTEGER NOT NULL,
            denominator INTEGER NOT NULL, score_bps INTEGER NOT NULL,
            weight INTEGER NOT NULL,
            UNIQUE (readiness_id, dimension)
        );
        """,
    ),
)
