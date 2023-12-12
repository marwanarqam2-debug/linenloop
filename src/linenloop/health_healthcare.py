"""Doctor checks for the healthcare round.

Invariants fail (sterile pack without expiry, closed recall with
undecided lines, consumption that does not add up); states an
operator should clear warn (recalled packs, open outbreaks,
overdue actions, sterile packs past expiry)."""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "sterile_packs",
        "healthcare_sterile_without_expiry",
        "SELECT COUNT(*) AS n FROM sterile_packs WHERE status = 'sterile' AND (sterilised_at "
        "IS NULL OR expires_on IS NULL)",
        "every sterile pack carries its sterilisation and expiry",
        "{n} sterile pack(s) without sterilisation/expiry stamps",
    ),
    warn(
        "sterile_packs",
        "healthcare_sterile_past_expiry",
        "SELECT COUNT(*) AS n FROM sterile_packs WHERE status = 'sterile' AND expires_on < "
        "date('now')",
        "no sterile pack is past its expiry date",
        "{n} sterile pack(s) past expiry; run the expiry sweep",
    ),
    warn(
        "sterile_packs",
        "healthcare_recalled_packs",
        "SELECT COUNT(*) AS n FROM sterile_packs WHERE status = 'recalled'",
        "no pack is under recall",
        "{n} recalled pack(s) awaiting disposition",
    ),
    fail(
        "sterilisation_cycles",
        "healthcare_passed_cycle_unsterile_packs",
        "SELECT COUNT(*) AS n FROM cycle_packs cp JOIN sterilisation_cycles c ON c.id = "
        "cp.cycle_id WHERE c.status = 'passed' AND cp.result != 'passed'",
        "every pack in a passed cycle passed",
        "{n} pack(s) in passed cycles without a pass result",
    ),
    fail(
        "sterilisation_cycles",
        "healthcare_cycle_cost_split",
        "SELECT COUNT(*) AS n FROM sterilisation_cycles c WHERE c.status IN ('passed', "
        "'failed') AND c.cost_cents != (   SELECT COALESCE(SUM(cp.allocated_cents), 0) FROM "
        "cycle_packs cp   WHERE cp.cycle_id = c.id)",
        "cycle costs split exactly across their packs",
        "{n} cycle(s) whose pack costs do not sum to the cycle cost",
    ),
    fail(
        "pack_recalls",
        "healthcare_closed_recall_undecided",
        "SELECT COUNT(*) AS n FROM pack_recalls r JOIN recall_lines l ON l.recall_id = r.id "
        "WHERE r.status = 'closed' AND l.disposition IN ('pending', 'not_found')",
        "closed recalls have every line decided",
        "{n} undecided line(s) inside closed recalls",
    ),
    fail(
        "ward_protocols",
        "healthcare_duplicate_active_protocols",
        "SELECT COUNT(*) AS n FROM (SELECT 1 FROM ward_protocols WHERE status = 'active' "
        "GROUP BY customer_id, COALESCE(site_id, 0), ward_type, enhanced HAVING COUNT(*) > 1)",
        "one active protocol governs each ward scope",
        "{n} ward scope(s) with duplicate active protocols",
    ),
    fail(
        "compliance_checks",
        "healthcare_check_score_bounds",
        "SELECT COUNT(*) AS n FROM compliance_checks WHERE score_bps NOT BETWEEN 0 AND 10000 "
        "OR (result = 'pass' AND score_bps < 5500)",
        "compliance scores are in bounds and passes score like passes",
        "{n} compliance check(s) with impossible scores",
    ),
    fail(
        "theatre_cases",
        "healthcare_case_consumption_matches",
        "SELECT COUNT(*) AS n FROM theatre_cases tc WHERE tc.status = 'completed' AND "
        "tc.consumed_cents != (   SELECT COALESCE(SUM(a.pack_value_cents), 0)   FROM "
        "case_pack_allocations a WHERE a.case_id = tc.id   AND a.status IN ('opened', "
        "'wasted'))",
        "case consumption matches its opened packs",
        "{n} completed case(s) whose consumption does not add up",
    ),
    warn(
        "outbreaks",
        "healthcare_open_outbreaks",
        "SELECT COUNT(*) AS n FROM outbreaks WHERE status IN ('declared', 'contained')",
        "no outbreak is open",
        "{n} open outbreak(s) under response",
    ),
    fail(
        "outbreaks",
        "healthcare_cleared_without_stamp",
        "SELECT COUNT(*) AS n FROM outbreaks WHERE status IN ('cleared', 'closed') AND "
        "(cleared_at IS NULL OR enhanced_deactivated_at IS NULL)",
        "cleared outbreaks carry clearance and deactivation stamps",
        "{n} cleared outbreak(s) without their stamps",
    ),
    warn(
        "outbreak_actions",
        "healthcare_overdue_outbreak_actions",
        "SELECT COUNT(*) AS n FROM outbreak_actions a JOIN outbreaks o ON o.id = "
        "a.outbreak_id WHERE a.status = 'pending' AND o.status IN ('declared', 'contained') "
        "AND a.due_at < strftime('%Y-%m-%dT%H:%M', 'now')",
        "no outbreak response action is overdue",
        "{n} overdue outbreak action(s)",
    ),
    fail(
        "stock_quarantines",
        "healthcare_quarantine_value_arithmetic",
        "SELECT COUNT(*) AS n FROM stock_quarantines WHERE total_value_cents != "
        "unit_value_cents * quantity OR quantity <= 0",
        "quarantine values are quantity times unit value",
        "{n} quarantine record(s) whose value does not add up",
    ),
    fail(
        "case_pack_allocations",
        "healthcare_pack_double_allocated",
        "SELECT COUNT(*) AS n FROM (SELECT 1 FROM case_pack_allocations WHERE status IN "
        "('reserved', 'issued') GROUP BY pack_id HAVING COUNT(*) > 1)",
        "no pack is allocated to two live cases",
        "{n} pack(s) allocated to more than one case",
    ),
)


def healthcare_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
