"""Doctor checks for the flow round.

Failures are broken invariants the domain enforces on write: node
and link terms, active profiles asking nothing, plan totals or
allocations past capacity, non-second-person approval/adoption,
bottleneck lines inconsistent with their constraint, TOC steps out
of order, DBR buffers short of their minutes, throughput that does
not net, adopted scenarios without their plan. Warnings are states
to clear: drafts, maintenance nodes, undecided scenarios, open TOC.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "flow_nodes",
        "flow_node_terms",
        "SELECT COUNT(*) AS n FROM flow_nodes"
        " WHERE node_kind NOT IN ('plant', 'wash_line', 'finishing', 'dispatch', 'buffer')"
        " OR capacity_grams_per_hour <= 0 OR capacity_pieces_per_hour <= 0"
        " OR operating_minutes_per_day < 1 OR operating_minutes_per_day > 1440"
        " OR efficiency_bps < 1 OR efficiency_bps > 10000",
        "nodes carry possible kinds, capacities and efficiency",
        "{n} flow node(s) with impossible terms",
    ),
    fail(
        "flow_links",
        "flow_link_terms",
        "SELECT COUNT(*) AS n FROM flow_links l"
        " JOIN flow_nodes f ON f.id = l.from_node_id"
        " JOIN flow_nodes t ON t.id = l.to_node_id"
        " WHERE l.from_node_id = l.to_node_id OR l.max_grams_per_hour <= 0"
        " OR l.transport_cents_per_tonne < 0 OR l.transit_minutes < 0"
        " OR f.network_id <> l.network_id OR t.network_id <> l.network_id",
        "links are directed, priced and inside their network",
        "{n} flow link(s) with impossible terms",
    ),
    fail(
        "flow_demand_profiles",
        "flow_profile_terms",
        "SELECT COUNT(*) AS n FROM flow_demand_profiles p"
        " WHERE p.period_end < p.period_start"
        " OR p.source NOT IN ('manual', 'forecast', 'contract')"
        " OR (p.status = 'active' AND NOT EXISTS"
        "     (SELECT 1 FROM flow_demand_lines d WHERE d.profile_id = p.id"
        "      AND d.demand_grams > 0))",
        "profiles span possible periods and active ones ask for work",
        "{n} demand profile(s) with impossible terms",
    ),
    fail(
        "flow_demand_lines",
        "flow_demand_line_terms",
        "SELECT COUNT(*) AS n FROM flow_demand_lines d"
        " JOIN flow_demand_profiles p ON p.id = d.profile_id"
        " JOIN flow_nodes nd ON nd.id = d.node_id"
        " WHERE d.demand_grams < 0 OR d.demand_pieces < 0"
        " OR (d.demand_grams = 0 AND d.demand_pieces = 0)"
        " OR d.priority_bps < 0 OR d.priority_bps > 10000"
        " OR nd.network_id <> p.network_id",
        "demand lines ask possible amounts of their own network",
        "{n} demand line(s) with impossible terms",
    ),
    fail(
        "flow_plans",
        "flow_plan_totals",
        "SELECT COUNT(*) AS n FROM flow_plans p"
        " WHERE p.total_allocated_grams + p.total_unallocated_grams"
        "     <> p.total_demand_grams"
        " OR p.total_allocated_grams <> (SELECT COALESCE(SUM(a.allocated_grams), 0)"
        "     FROM flow_allocations a WHERE a.plan_id = p.id)"
        " OR p.total_transport_cents <> (SELECT COALESCE(SUM(a.transport_cents), 0)"
        "     FROM flow_allocations a WHERE a.plan_id = p.id)",
        "plan totals reconcile with their allocations",
        "{n} flow plan(s) whose totals do not reconcile",
    ),
    fail(
        "flow_allocations",
        "flow_allocation_capacity",
        "SELECT COUNT(*) AS n FROM ("
        " SELECT a.plan_id, a.serving_node_id FROM flow_allocations a"
        " GROUP BY a.plan_id, a.serving_node_id"
        " HAVING SUM(a.allocated_grams) > MAX(a.capacity_grams)"
        "    OR MIN(a.allocated_grams) <= 0 OR MIN(a.transport_cents) < 0)",
        "allocations never over-capacity a serving node",
        "{n} serving node(s) allocated past capacity",
    ),
    fail(
        "flow_plans",
        "flow_plan_approval",
        "SELECT COUNT(*) AS n FROM flow_plans p"
        " WHERE (p.status IN ('approved', 'adopted', 'superseded')"
        "     AND (p.approved_by = '' OR p.approved_on = ''"
        "          OR (p.scenario_id IS NULL"
        "              AND LOWER(p.approved_by) = LOWER(p.created_by))"
        "          OR p.total_unallocated_grams > 0))"
        " OR (p.status IN ('adopted', 'superseded')"
        "     AND (p.adopted_by = '' OR p.adopted_on = ''"
        "          OR LOWER(p.adopted_by) = LOWER(p.created_by)"
        "          OR p.adopted_on < p.approved_on))"
        " OR (p.status = 'superseded' AND p.superseded_by_code = '')",
        "plans approve and adopt second-person, fully allocated",
        "{n} flow plan(s) with impossible approval or adoption",
    ),
    fail(
        "flow_bottleneck_lines",
        "flow_bottleneck_lines_terms",
        "SELECT COUNT(*) AS n FROM flow_bottleneck_lines l"
        " JOIN flow_bottleneck_runs r ON r.id = l.run_id"
        " WHERE l.demand_grams < 0 OR l.capacity_grams < 0"
        " OR l.queue_grams <> MAX(0, l.demand_grams - l.capacity_grams)"
        " OR l.rank_position < 1 OR l.is_constraint NOT IN (0, 1)"
        " OR (l.is_constraint = 1 AND (l.rank_position <> 1"
        "     OR l.node_id <> r.constraint_node_id"
        "     OR l.utilisation_bps <> r.constraint_utilisation_bps))",
        "bottleneck lines queue and rank consistently with the constraint",
        "{n} bottleneck line(s) inconsistent with their run",
    ),
    fail(
        "flow_toc_steps",
        "flow_toc_step_order",
        "SELECT COUNT(*) AS n FROM flow_toc_steps s"
        " JOIN flow_toc_cycles c ON c.id = s.cycle_id"
        " WHERE s.step NOT IN ('identify', 'exploit', 'subordinate', 'elevate', 'repeat')"
        " OR (s.status = 'done' AND (s.completed_on = '' OR s.outcome = ''"
        "     OR s.completed_on < c.started_on))"
        " OR EXISTS (SELECT 1 FROM flow_toc_steps earlier"
        "     WHERE earlier.cycle_id = s.cycle_id"
        "       AND earlier.position < s.position"
        "       AND earlier.status <> 'done' AND s.status = 'done')",
        "TOC steps complete in focusing-step order, dated, with outcomes",
        "{n} TOC step(s) completed out of order or undated",
    ),
    fail(
        "flow_toc_cycles",
        "flow_toc_cycle_terms",
        "SELECT COUNT(*) AS n FROM flow_toc_cycles c"
        " WHERE (c.status = 'completed' AND (c.completed_on = ''"
        "     OR c.current_step <> 'done'"
        "     OR EXISTS (SELECT 1 FROM flow_toc_steps s"
        "         WHERE s.cycle_id = c.id AND s.status <> 'done')))"
        " OR (c.status = 'open' AND c.current_step NOT IN"
        "     ('identify', 'exploit', 'subordinate', 'elevate', 'repeat'))",
        "TOC cycles complete only with every step done",
        "{n} TOC cycle(s) with impossible state",
    ),
    fail(
        "flow_constraint_history",
        "flow_constraint_history_terms",
        "SELECT COUNT(*) AS n FROM flow_constraint_history h"
        " JOIN flow_nodes nd ON nd.id = h.node_id"
        " WHERE nd.network_id <> h.network_id OR h.utilisation_bps < 0"
        " OR (h.relieved_on <> '' AND h.relieved_on < h.identified_on)",
        "constraint history names its own network and relieves after identifying",
        "{n} constraint history row(s) with impossible terms",
    ),
    fail(
        "flow_dbr_policies",
        "flow_dbr_terms",
        "SELECT COUNT(*) AS n FROM flow_dbr_policies p"
        " JOIN flow_nodes d ON d.id = p.drum_node_id"
        " WHERE p.rope_minutes > p.buffer_minutes"
        " OR p.buffer_minutes < 1 OR p.rope_minutes < 1"
        " OR p.release_interval_minutes < 1"
        " OR p.release_interval_minutes > d.operating_minutes_per_day"
        " OR d.network_id <> p.network_id"
        " OR p.buffer_grams * 60 < (d.capacity_grams_per_hour * d.efficiency_bps / 10000)"
        "     * p.buffer_minutes"
        " OR p.rope_grams * 60 < (d.capacity_grams_per_hour * d.efficiency_bps / 10000)"
        "     * p.rope_minutes",
        "DBR buffers and ropes cover their minutes at the drum rate",
        "{n} DBR policy(ies) with impossible terms",
    ),
    fail(
        "flow_throughput_periods",
        "flow_throughput_arithmetic",
        "SELECT COUNT(*) AS n FROM flow_throughput_periods t"
        " WHERE t.throughput_cents <> t.revenue_cents - t.truly_variable_cents"
        " OR t.net_profit_cents <> t.throughput_cents - t.operating_expense_cents"
        " OR t.investment_cents <= 0 OR t.inventory_cents < 0"
        " OR t.period_end < t.period_start"
        " OR (t.status = 'finalised' AND (t.finalised_by = ''"
        "     OR t.finalised_on = '' OR t.finalised_on < t.period_end"
        "     OR LOWER(t.finalised_by) = LOWER(t.created_by)))",
        "throughput periods net T, I and OE and finalise second-person",
        "{n} throughput period(s) whose arithmetic does not net",
    ),
    fail(
        "flow_scenarios",
        "flow_scenario_terms",
        "SELECT COUNT(*) AS n FROM flow_scenarios s"
        " WHERE s.kind NOT IN ('capacity_uplift', 'node_outage',"
        "     'demand_surge', 'transport_shock')"
        " OR (s.kind IN ('capacity_uplift', 'node_outage')"
        "     AND s.target_node_id IS NULL)"
        " OR (s.kind IN ('demand_surge', 'transport_shock')"
        "     AND s.target_node_id IS NOT NULL)"
        " OR (s.kind = 'node_outage' AND s.delta_bps <> 0)"
        " OR (s.status = 'adopted' AND (s.adopted_plan_code = ''"
        "     OR s.decided_by = '' OR s.evaluated_on = ''"
        "     OR LOWER(s.decided_by) = LOWER(s.created_by)"
        "     OR s.projected_unallocated_grams > 0"
        "     OR NOT EXISTS (SELECT 1 FROM flow_plans p"
        "         WHERE p.code = s.adopted_plan_code AND p.scenario_id = s.id)))",
        "scenarios perturb plausibly and adopt second-person into a plan",
        "{n} flow scenario(s) with impossible terms",
    ),
    fail(
        "flow_scenario_lines",
        "flow_scenario_line_capacity",
        "SELECT COUNT(*) AS n FROM flow_scenario_lines"
        " WHERE allocated_grams < 0 OR capacity_grams < 0"
        " OR allocated_grams > capacity_grams OR transport_cents < 0",
        "scenario projections never allocate past projected capacity",
        "{n} scenario line(s) past projected capacity",
    ),
    warn(
        "flow_plans",
        "flow_plans_draft",
        "SELECT COUNT(*) AS n FROM flow_plans WHERE status = 'draft'",
        "no flow plans left in draft",
        "{n} flow plan(s) left in draft",
    ),
    warn(
        "flow_demand_profiles",
        "flow_profiles_draft",
        "SELECT COUNT(*) AS n FROM flow_demand_profiles WHERE status = 'draft'",
        "no demand profiles left in draft",
        "{n} demand profile(s) left in draft",
    ),
    warn(
        "flow_nodes",
        "flow_nodes_maintenance",
        "SELECT COUNT(*) AS n FROM flow_nodes WHERE status = 'maintenance'",
        "no flow nodes in maintenance",
        "{n} flow node(s) in maintenance",
    ),
    warn(
        "flow_scenarios",
        "flow_scenarios_evaluated",
        "SELECT COUNT(*) AS n FROM flow_scenarios WHERE status = 'evaluated'",
        "no evaluated scenarios awaiting a decision",
        "{n} evaluated scenario(s) awaiting a decision",
    ),
    warn(
        "flow_toc_cycles",
        "flow_toc_cycles_open",
        "SELECT COUNT(*) AS n FROM flow_toc_cycles WHERE status = 'open'",
        "no TOC cycles open",
        "{n} TOC cycle(s) open",
    ),
)


def flow_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
