"""Doctor checks for the hospitality round.

The invariants are the ones the domain enforces on write --
published forecasts that do not double-claim a room-night, event
lines whose settled pieces never exceed delivered, bills whose
lines sum to the subtotal, towel pools that conserve, season
shares that total the whole. Operator-clearable states (pieces
outstanding, bills overdue, pools below minimum clean, undecided
counts, staffing gaps) are warnings, per health_common.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

# (table guard, check name, count query, ok detail, bad detail, status)
_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "occupancy_forecast_lines",
        "occupancy_published_overlap",
        "SELECT COUNT(*) AS n FROM occupancy_forecast_lines a JOIN occupancy_forecast_lines "
        "b ON b.room_type_id = a.room_type_id AND b.stay_date = a.stay_date AND "
        "b.forecast_id > a.forecast_id JOIN occupancy_forecasts fa ON fa.id = a.forecast_id "
        "AND fa.status = 'published' JOIN occupancy_forecasts fb ON fb.id = b.forecast_id "
        "AND fb.status = 'published'",
        "no room-night is claimed by two published forecasts",
        "{n} room-night(s) claimed by two published forecasts",
    ),
    fail(
        "occupancy_forecast_lines",
        "occupancy_forecast_over_rooms",
        "SELECT COUNT(*) AS n FROM occupancy_forecast_lines l JOIN room_types rt ON rt.id = "
        "l.room_type_id WHERE l.occupied_rooms > rt.rooms OR l.changeover_bps > 10000",
        "every forecast night fits the rooms that exist",
        "{n} forecast night(s) exceed room stock or changeover bounds",
    ),
    fail(
        "occupancy_actuals",
        "occupancy_actual_over_rooms",
        "SELECT COUNT(*) AS n FROM occupancy_actuals a JOIN room_types rt ON rt.id = "
        "a.room_type_id WHERE a.occupied_rooms > rt.rooms",
        "every actual night fits the rooms that exist",
        "{n} actual night(s) exceed room stock",
    ),
    fail(
        "occupancy_demand_runs",
        "occupancy_demand_totals",
        "SELECT COUNT(*) AS n FROM occupancy_demand_runs r WHERE r.total_pieces != (SELECT "
        "COALESCE(SUM(pieces), 0) FROM occupancy_demand_lines  WHERE run_id = r.id)",
        "every demand run total matches its lines",
        "{n} demand run(s) whose totals do not match their lines",
    ),
    fail(
        "event_order_lines",
        "event_lines_settled_bounds",
        "SELECT COUNT(*) AS n FROM event_order_lines WHERE delivered_qty > quantity OR "
        "returned_qty + damaged_qty + lost_qty > delivered_qty",
        "every event line settles within what was delivered",
        "{n} event line(s) settled beyond delivery",
    ),
    fail(
        "event_orders",
        "event_venue_double_held",
        "SELECT COUNT(*) AS n FROM event_orders a JOIN event_orders b ON b.site_id = "
        "a.site_id AND b.venue = a.venue AND b.id > a.id AND a.status IN ('confirmed', "
        "'setup', 'in_service', 'teardown') AND b.status IN ('confirmed', 'setup', "
        "'in_service', 'teardown') AND a.setup_at < b.teardown_at AND b.setup_at < "
        "a.teardown_at",
        "no venue is held by two open events at once",
        "{n} venue window(s) double-held by open events",
    ),
    warn(
        "event_orders",
        "event_pieces_outstanding",
        "SELECT COUNT(*) AS n FROM event_order_lines l JOIN event_orders o ON o.id = "
        "l.order_id WHERE o.status = 'teardown' AND l.delivered_qty > l.returned_qty + "
        "l.damaged_qty + l.lost_qty",
        "no teardown event still has pieces outstanding",
        "{n} teardown event line(s) with pieces outstanding",
    ),
    fail(
        "event_bills",
        "event_bill_arithmetic",
        "SELECT COUNT(*) AS n FROM event_bills b WHERE b.total_cents != b.subtotal_cents + "
        "b.tax_cents OR b.subtotal_cents != (SELECT COALESCE(SUM(amount_cents), 0)   FROM "
        "event_bill_lines WHERE bill_id = b.id)",
        "every event bill adds up from its lines",
        "{n} event bill(s) whose arithmetic does not add up",
    ),
    warn(
        "event_bills",
        "event_bills_overdue",
        "SELECT COUNT(*) AS n FROM event_bills WHERE status = 'issued' AND due_on < date('now')",
        "no issued event bill is overdue",
        "{n} issued event bill(s) overdue",
    ),
    fail(
        "towel_pool_items",
        "towel_pool_conservation",
        "SELECT COUNT(*) AS n FROM towel_pool_items WHERE allocated_qty != clean_on_hand + "
        "in_use + soiled_awaiting + in_laundry + lost_total + damaged_total",
        "every towel pool conserves its allocation",
        "{n} towel pool(s) that do not conserve",
    ),
    warn(
        "towel_pool_items",
        "towel_pool_below_min_clean",
        "SELECT COUNT(*) AS n FROM towel_pool_items pi JOIN towel_programmes tp ON tp.id = "
        "pi.programme_id WHERE tp.status = 'active' AND pi.clean_on_hand < pi.min_clean",
        "every active towel pool holds its minimum clean",
        "{n} active towel pool(s) below minimum clean",
    ),
    warn(
        "towel_counts",
        "towel_counts_undecided",
        "SELECT COUNT(*) AS n FROM towel_counts WHERE status = 'recorded'",
        "no towel count is waiting for a decision",
        "{n} towel count(s) undecided",
    ),
    fail(
        "season_role_standards",
        "season_shares_total",
        "SELECT COUNT(*) AS n FROM season_profiles sp WHERE sp.status = 'active' AND (SELECT "
        "COALESCE(SUM(share_bps), 0) FROM season_role_standards      WHERE profile_id = "
        "sp.id) != 10000",
        "every active season profile shares sum to the whole",
        "{n} active season profile(s) whose shares do not total 10000 bps",
    ),
    fail(
        "season_profiles",
        "season_active_overlap",
        "SELECT COUNT(*) AS n FROM season_profiles a JOIN season_profiles b ON b.plant_id = "
        "a.plant_id AND b.id > a.id AND a.status = 'active' AND b.status = 'active' AND "
        "a.starts_on <= b.ends_on AND b.starts_on <= a.ends_on",
        "no plant day has two active season regimes",
        "{n} overlapping active season profile pair(s)",
    ),
    fail(
        "staffing_plan_lines",
        "staffing_plan_line_bounds",
        "SELECT COUNT(*) AS n FROM staffing_plan_lines WHERE planned_staff < 0 OR gap_staff "
        "< 0 OR unmet_staff < 0 OR demand_pieces != occupancy_pieces + event_pieces + "
        "towel_pieces + base_pieces",
        "every staffing line demand splits into its named streams",
        "{n} staffing line(s) whose demand streams do not add up",
    ),
    warn(
        "staffing_plans",
        "staffing_published_gaps",
        "SELECT COUNT(*) AS n FROM staffing_plan_lines l JOIN staffing_plans p ON p.id = "
        "l.plan_id WHERE p.status = 'published' AND (l.gap_staff > 0 OR l.unmet_staff > 0)",
        "no published staffing plan is short of crew",
        "{n} published staffing line(s) short of crew",
    ),
)


def hospitality_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
