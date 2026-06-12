"""Schema migration v73: operations II -- flow networks, load
balancing, bottleneck analysis and theory of constraints.

A flow network holds nodes (plants, wash lines, finishing,
dispatch, buffers) with capacities in integer grams/hour and
pieces/hour, and directed links priced in cents per tonne. Demand
profiles state what each node is asked for over a period;
load-balancing plans allocate that demand to serving nodes --
respecting gram, piece and link capacities, with exact integer
allocation -- through draft/approved/adopted/superseded, approval
and adoption second-person. Bottleneck runs rank nodes and name
the constraint; TOC cycles walk the five focusing steps in order
with a constraint history; drum-buffer-rope policies size buffer
and rope from the drum rate; throughput accounting ledgers T, I
and OE in integer cents; what-if scenarios project shocks before
a second person adopts one as a plan. No REAL column anywhere:
grams, pieces, minutes, basis points and cents are integers.
"""

from __future__ import annotations

FLOW_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        73,
        """
        CREATE TABLE flow_networks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            owner TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_flow_networks_status ON flow_networks(status);
        CREATE TABLE flow_nodes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            network_id INTEGER NOT NULL REFERENCES flow_networks(id),
            plant_code TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL,
            node_kind TEXT NOT NULL,
            capacity_grams_per_hour INTEGER NOT NULL,
            capacity_pieces_per_hour INTEGER NOT NULL,
            operating_minutes_per_day INTEGER NOT NULL DEFAULT 960,
            efficiency_bps INTEGER NOT NULL DEFAULT 10000,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_flow_nodes_network ON flow_nodes(network_id, status, code);
        CREATE TABLE flow_links (
            id INTEGER PRIMARY KEY,
            network_id INTEGER NOT NULL REFERENCES flow_networks(id),
            from_node_id INTEGER NOT NULL REFERENCES flow_nodes(id),
            to_node_id INTEGER NOT NULL REFERENCES flow_nodes(id),
            transport_cents_per_tonne INTEGER NOT NULL DEFAULT 0,
            transit_minutes INTEGER NOT NULL DEFAULT 0,
            max_grams_per_hour INTEGER NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (from_node_id, to_node_id)
        );
        CREATE INDEX idx_flow_links_network ON flow_links(network_id, from_node_id);
        CREATE TABLE flow_demand_profiles (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            network_id INTEGER NOT NULL REFERENCES flow_networks(id),
            name TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_flow_profiles_network
            ON flow_demand_profiles(network_id, status);
        CREATE TABLE flow_demand_lines (
            id INTEGER PRIMARY KEY,
            profile_id INTEGER NOT NULL REFERENCES flow_demand_profiles(id),
            node_id INTEGER NOT NULL REFERENCES flow_nodes(id),
            demand_grams INTEGER NOT NULL DEFAULT 0,
            demand_pieces INTEGER NOT NULL DEFAULT 0,
            priority_bps INTEGER NOT NULL DEFAULT 5000,
            UNIQUE (profile_id, node_id)
        );
        CREATE INDEX idx_flow_demand_lines_profile ON flow_demand_lines(profile_id);
        CREATE TABLE flow_scenarios (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            network_id INTEGER NOT NULL REFERENCES flow_networks(id),
            profile_id INTEGER NOT NULL REFERENCES flow_demand_profiles(id),
            target_node_id INTEGER REFERENCES flow_nodes(id),
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            delta_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            projected_allocated_grams INTEGER NOT NULL DEFAULT 0,
            projected_unallocated_grams INTEGER NOT NULL DEFAULT 0,
            projected_transport_cents INTEGER NOT NULL DEFAULT 0,
            projected_peak_utilisation_bps INTEGER NOT NULL DEFAULT 0,
            evaluated_on TEXT NOT NULL DEFAULT '',
            adopted_plan_code TEXT NOT NULL DEFAULT '',
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_flow_scenarios_network ON flow_scenarios(network_id, status);
        CREATE TABLE flow_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            network_id INTEGER NOT NULL REFERENCES flow_networks(id),
            profile_id INTEGER NOT NULL REFERENCES flow_demand_profiles(id),
            scenario_id INTEGER REFERENCES flow_scenarios(id),
            name TEXT NOT NULL,
            strategy TEXT NOT NULL DEFAULT 'balanced',
            status TEXT NOT NULL DEFAULT 'draft',
            total_demand_grams INTEGER NOT NULL DEFAULT 0,
            total_allocated_grams INTEGER NOT NULL DEFAULT 0,
            total_unallocated_grams INTEGER NOT NULL DEFAULT 0,
            total_transport_cents INTEGER NOT NULL DEFAULT 0,
            peak_utilisation_bps INTEGER NOT NULL DEFAULT 0,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            adopted_by TEXT NOT NULL DEFAULT '',
            adopted_on TEXT NOT NULL DEFAULT '',
            superseded_by_code TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_flow_plans_network ON flow_plans(network_id, status);
        CREATE INDEX idx_flow_plans_profile ON flow_plans(profile_id, status);
        CREATE TABLE flow_allocations (
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES flow_plans(id),
            source_node_id INTEGER NOT NULL REFERENCES flow_nodes(id),
            serving_node_id INTEGER NOT NULL REFERENCES flow_nodes(id),
            allocated_grams INTEGER NOT NULL,
            allocated_pieces INTEGER NOT NULL DEFAULT 0,
            capacity_grams INTEGER NOT NULL,
            utilisation_bps INTEGER NOT NULL DEFAULT 0,
            transport_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (plan_id, source_node_id, serving_node_id)
        );
        CREATE INDEX idx_flow_allocations_plan ON flow_allocations(plan_id, serving_node_id);
        CREATE TABLE flow_bottleneck_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            network_id INTEGER NOT NULL REFERENCES flow_networks(id),
            profile_id INTEGER NOT NULL REFERENCES flow_demand_profiles(id),
            plan_id INTEGER REFERENCES flow_plans(id),
            analysed_on TEXT NOT NULL,
            constraint_node_id INTEGER REFERENCES flow_nodes(id),
            constraint_utilisation_bps INTEGER NOT NULL DEFAULT 0,
            system_capacity_grams_per_hour INTEGER NOT NULL DEFAULT 0,
            constraint_capacity_grams_per_hour INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'completed',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_flow_bottleneck_network
            ON flow_bottleneck_runs(network_id, analysed_on);
        CREATE TABLE flow_bottleneck_lines (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES flow_bottleneck_runs(id),
            node_id INTEGER NOT NULL REFERENCES flow_nodes(id),
            demand_grams INTEGER NOT NULL DEFAULT 0,
            capacity_grams INTEGER NOT NULL DEFAULT 0,
            utilisation_bps INTEGER NOT NULL DEFAULT 0,
            queue_grams INTEGER NOT NULL DEFAULT 0,
            wait_milli_minutes_per_tonne INTEGER NOT NULL DEFAULT 0,
            rank_position INTEGER NOT NULL,
            is_constraint INTEGER NOT NULL DEFAULT 0,
            UNIQUE (run_id, node_id)
        );
        CREATE INDEX idx_flow_bottleneck_lines_run
            ON flow_bottleneck_lines(run_id, rank_position);
        CREATE TABLE flow_toc_cycles (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            network_id INTEGER NOT NULL REFERENCES flow_networks(id),
            name TEXT NOT NULL,
            constraint_node_id INTEGER NOT NULL REFERENCES flow_nodes(id),
            current_step TEXT NOT NULL DEFAULT 'identify',
            status TEXT NOT NULL DEFAULT 'open',
            started_on TEXT NOT NULL,
            completed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_flow_toc_network ON flow_toc_cycles(network_id, status);
        CREATE TABLE flow_toc_steps (
            id INTEGER PRIMARY KEY,
            cycle_id INTEGER NOT NULL REFERENCES flow_toc_cycles(id),
            step TEXT NOT NULL,
            position INTEGER NOT NULL,
            owner TEXT NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            completed_on TEXT NOT NULL DEFAULT '',
            outcome TEXT NOT NULL DEFAULT '',
            UNIQUE (cycle_id, step)
        );
        CREATE INDEX idx_flow_toc_steps_cycle ON flow_toc_steps(cycle_id, position);
        CREATE TABLE flow_constraint_history (
            id INTEGER PRIMARY KEY,
            network_id INTEGER NOT NULL REFERENCES flow_networks(id),
            node_id INTEGER NOT NULL REFERENCES flow_nodes(id),
            cycle_id INTEGER REFERENCES flow_toc_cycles(id),
            identified_on TEXT NOT NULL,
            relieved_on TEXT NOT NULL DEFAULT '',
            utilisation_bps INTEGER NOT NULL DEFAULT 0,
            note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_flow_constraint_history_network
            ON flow_constraint_history(network_id, identified_on);
        CREATE TABLE flow_dbr_policies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            network_id INTEGER NOT NULL REFERENCES flow_networks(id),
            drum_node_id INTEGER NOT NULL REFERENCES flow_nodes(id),
            buffer_minutes INTEGER NOT NULL,
            rope_minutes INTEGER NOT NULL,
            release_interval_minutes INTEGER NOT NULL,
            buffer_grams INTEGER NOT NULL,
            rope_grams INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_flow_dbr_network ON flow_dbr_policies(network_id, status);
        CREATE TABLE flow_throughput_periods (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            network_id INTEGER NOT NULL REFERENCES flow_networks(id),
            constraint_node_id INTEGER REFERENCES flow_nodes(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            revenue_cents INTEGER NOT NULL,
            truly_variable_cents INTEGER NOT NULL,
            throughput_cents INTEGER NOT NULL,
            inventory_cents INTEGER NOT NULL,
            operating_expense_cents INTEGER NOT NULL,
            investment_cents INTEGER NOT NULL,
            net_profit_cents INTEGER NOT NULL,
            roi_bps INTEGER NOT NULL DEFAULT 0,
            inventory_turns_milli INTEGER NOT NULL DEFAULT 0,
            throughput_per_constraint_hour_milli_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            finalised_by TEXT NOT NULL DEFAULT '',
            finalised_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_flow_throughput_network
            ON flow_throughput_periods(network_id, period_start);
        CREATE TABLE flow_scenario_lines (
            id INTEGER PRIMARY KEY,
            scenario_id INTEGER NOT NULL REFERENCES flow_scenarios(id),
            node_id INTEGER NOT NULL REFERENCES flow_nodes(id),
            capacity_grams INTEGER NOT NULL DEFAULT 0,
            allocated_grams INTEGER NOT NULL DEFAULT 0,
            utilisation_bps INTEGER NOT NULL DEFAULT 0,
            transport_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (scenario_id, node_id)
        );
        CREATE INDEX idx_flow_scenario_lines_scenario ON flow_scenario_lines(scenario_id);
        """,
    ),
)
