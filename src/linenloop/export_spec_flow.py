"""Flow tables. Composed into the snapshot spec (export v68).

Parents before children: networks, nodes, links, profiles, lines,
scenarios, plans, allocations, bottleneck runs and lines, TOC
cycles, steps, constraint history, DBR policies, throughput
periods, scenario lines. Every column travels.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "flow_networks": column_tuple("id code name owner description status created_by created_at"),
    "flow_nodes": column_tuple(
        "id code network_id plant_code name node_kind capacity_grams_per_hour "
        "capacity_pieces_per_hour operating_minutes_per_day efficiency_bps "
        "status created_by created_at"
    ),
    "flow_links": column_tuple(
        "id network_id from_node_id to_node_id transport_cents_per_tonne "
        "transit_minutes max_grams_per_hour created_by created_at"
    ),
    "flow_demand_profiles": column_tuple(
        "id code network_id name period_start period_end source status created_by created_at"
    ),
    "flow_demand_lines": column_tuple(
        "id profile_id node_id demand_grams demand_pieces priority_bps"
    ),
    "flow_scenarios": column_tuple(
        "id code network_id profile_id target_node_id name kind delta_bps status "
        "projected_allocated_grams projected_unallocated_grams "
        "projected_transport_cents projected_peak_utilisation_bps evaluated_on "
        "adopted_plan_code decided_by decided_on created_by created_at"
    ),
    "flow_plans": column_tuple(
        "id code network_id profile_id scenario_id name strategy status "
        "total_demand_grams total_allocated_grams total_unallocated_grams "
        "total_transport_cents peak_utilisation_bps approved_by approved_on "
        "adopted_by adopted_on superseded_by_code created_by created_at"
    ),
    "flow_allocations": column_tuple(
        "id plan_id source_node_id serving_node_id allocated_grams "
        "allocated_pieces capacity_grams utilisation_bps transport_cents"
    ),
    "flow_bottleneck_runs": column_tuple(
        "id code network_id profile_id plan_id analysed_on constraint_node_id "
        "constraint_utilisation_bps system_capacity_grams_per_hour "
        "constraint_capacity_grams_per_hour status created_by created_at"
    ),
    "flow_bottleneck_lines": column_tuple(
        "id run_id node_id demand_grams capacity_grams utilisation_bps "
        "queue_grams wait_milli_minutes_per_tonne rank_position is_constraint"
    ),
    "flow_toc_cycles": column_tuple(
        "id code network_id name constraint_node_id current_step status "
        "started_on completed_on created_by created_at"
    ),
    "flow_toc_steps": column_tuple(
        "id cycle_id step position owner due_on status completed_on outcome"
    ),
    "flow_constraint_history": column_tuple(
        "id network_id node_id cycle_id identified_on relieved_on "
        "utilisation_bps note created_by created_at"
    ),
    "flow_dbr_policies": column_tuple(
        "id code network_id drum_node_id buffer_minutes rope_minutes "
        "release_interval_minutes buffer_grams rope_grams status "
        "created_by created_at"
    ),
    "flow_throughput_periods": column_tuple(
        "id code network_id constraint_node_id period_start period_end "
        "revenue_cents truly_variable_cents throughput_cents inventory_cents "
        "operating_expense_cents investment_cents net_profit_cents roi_bps "
        "inventory_turns_milli throughput_per_constraint_hour_milli_cents "
        "status finalised_by finalised_on created_by created_at"
    ),
    "flow_scenario_lines": column_tuple(
        "id scenario_id node_id capacity_grams allocated_grams utilisation_bps transport_cents"
    ),
}
