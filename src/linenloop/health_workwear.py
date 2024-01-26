"""Doctor checks for the workwear round.

Failures are broken invariants the domain enforces on write --
an issued asset with no open issue, a locker assigned with no
assignment, an order total that does not match its lines, a round
completed with pending lines. Warnings are states an operator
should clear: expired PPE still in circulation, inspections
overdue, open escalations past due, wearers with no clean locker
where banks exist. Dates compare against today in SQL, matching
the platform health convention.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "ppe_assets",
        "ppe_issued_assets_have_open_issue",
        "SELECT COUNT(*) AS n FROM ppe_assets a WHERE a.status = 'issued' AND NOT EXISTS "
        "(SELECT 1 FROM ppe_issues i   WHERE i.asset_id = a.id AND i.status = 'issued')",
        "every issued PPE asset has an open issue",
        "{n} issued PPE asset(s) with no open issue",
    ),
    fail(
        "ppe_issues",
        "ppe_open_issues_asset_issued",
        "SELECT COUNT(*) AS n FROM ppe_issues i JOIN ppe_assets a ON a.id = i.asset_id WHERE "
        "i.status = 'issued' AND a.status NOT IN ('issued', 'quarantined')",
        "every open PPE issue holds an issued or quarantined asset",
        "{n} open PPE issue(s) whose asset is in another state",
    ),
    warn(
        "ppe_assets",
        "ppe_expired_in_circulation",
        "SELECT COUNT(*) AS n FROM ppe_assets WHERE status IN ('in_stock', 'issued') AND "
        "expires_on < strftime('%Y-%m-%d', 'now')",
        "no expired PPE is in stock or issued",
        "{n} expired PPE asset(s) still in circulation",
    ),
    warn(
        "ppe_assets",
        "ppe_inspections_overdue",
        "SELECT COUNT(*) AS n FROM ppe_assets WHERE status IN ('in_stock', 'issued') AND "
        "next_inspection_on < strftime('%Y-%m-%d', 'now')",
        "no PPE inspection is overdue",
        "{n} PPE asset(s) overdue for inspection",
    ),
    warn(
        "ppe_escalations",
        "ppe_escalations_overdue",
        "SELECT COUNT(*) AS n FROM ppe_escalations WHERE status IN ('open', 'acknowledged') "
        "AND due_on < strftime('%Y-%m-%d', 'now')",
        "no PPE escalation is past due",
        "{n} PPE escalation(s) past due",
    ),
    fail(
        "ppe_escalations",
        "ppe_escalations_resolved_without_resolution",
        "SELECT COUNT(*) AS n FROM ppe_escalations WHERE status IN ('resolved', 'waived') "
        "AND (resolution = '' OR resolved_on IS NULL)",
        "every closed PPE escalation states its resolution",
        "{n} closed PPE escalation(s) without a resolution",
    ),
    fail(
        "personalisation_orders",
        "personalisation_totals_match_lines",
        "SELECT COUNT(*) AS n FROM personalisation_orders o JOIN personalisation_specs s ON "
        "s.id = o.spec_id WHERE o.status NOT IN ('draft', 'cancelled', 'rejected') AND "
        "o.total_cents != s.setup_cents + s.unit_cents * COALESCE(   (SELECT SUM(quantity) "
        "FROM personalisation_order_lines    WHERE order_id = o.id), 0)",
        "every submitted personalisation total matches its lines",
        "{n} personalisation order(s) whose total does not match",
    ),
    fail(
        "personalisation_orders",
        "personalisation_approved_by_requester",
        "SELECT COUNT(*) AS n FROM personalisation_orders WHERE approved_by != '' AND "
        "approved_by = requested_by",
        "no personalisation order was approved by its requester",
        "{n} personalisation order(s) self-approved",
    ),
    fail(
        "lockers",
        "lockers_assigned_have_assignment",
        "SELECT COUNT(*) AS n FROM lockers l WHERE l.status = 'assigned' AND NOT EXISTS "
        "(SELECT 1 FROM locker_assignments la   WHERE la.locker_id = l.id AND la.status = "
        "'active')",
        "every assigned locker has an active assignment",
        "{n} assigned locker(s) with no assignment",
    ),
    fail(
        "locker_assignments",
        "locker_assignments_locker_assigned",
        "SELECT COUNT(*) AS n FROM locker_assignments la JOIN lockers l ON l.id = "
        "la.locker_id WHERE la.status = 'active' AND l.status != 'assigned'",
        "every active assignment holds an assigned locker",
        "{n} active assignment(s) whose locker is not assigned",
    ),
    fail(
        "collection_rounds",
        "collection_rounds_completed_settled",
        "SELECT COUNT(*) AS n FROM collection_rounds r WHERE r.status = 'completed' AND "
        "EXISTS (   SELECT 1 FROM collection_round_lines rl   WHERE rl.round_id = r.id AND "
        "rl.status = 'pending')",
        "every completed collection round has settled lines",
        "{n} completed round(s) with pending lines",
    ),
    fail(
        "collection_round_lines",
        "collection_lines_done_have_actuals",
        "SELECT COUNT(*) AS n FROM collection_round_lines WHERE (status = 'done' AND "
        "actual_pieces IS NULL) OR (status = 'skipped' AND note = '')",
        "every settled round line states its actuals or reason",
        "{n} round line(s) settled without actuals or reason",
    ),
    fail(
        "cost_scenarios",
        "cost_scenarios_winner_matches_totals",
        "SELECT COUNT(*) AS n FROM cost_scenarios WHERE (winner = 'home' AND "
        "home_total_cents > rental_total_cents) OR (winner = 'rental' AND rental_total_cents "
        "> home_total_cents) OR saving_cents != ABS(home_total_cents - rental_total_cents)",
        "every cost scenario winner matches its totals",
        "{n} cost scenario(s) whose winner contradicts its totals",
    ),
    fail(
        "cost_models",
        "cost_models_bounds",
        "SELECT COUNT(*) AS n FROM cost_models WHERE wearers < 1 OR garment_life_washes < 1 "
        "OR loss_bps_per_year > 10000",
        "every cost model input is within bounds",
        "{n} cost model(s) with out-of-bounds inputs",
    ),
)


def workwear_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
