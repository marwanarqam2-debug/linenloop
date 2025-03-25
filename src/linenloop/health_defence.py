"""Doctor checks for defence and emergency services.

Failures are broken invariants the domain enforces on write --
deployment and issue totals that do not mirror their lines, graded
returns exceeding what was issued, decon splits that do not account
for the batch, stockpile reservations exceeding on-hand or capacity,
allocation lines that do not sum to the run, demands allocated
beyond need or delivered beyond allocation, readiness scores that
do not recompute from their dimension lines. Warnings are states an
operator should clear: contaminated pieces never batched, reserved
allocations never dispatched, relief demands still short.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "defence_deployments",
        "defence_deployment_line_totals",
        "SELECT COUNT(*) AS n FROM defence_deployments d WHERE"
        " d.required_pieces <> COALESCE((SELECT SUM(required_qty)"
        " FROM defence_deployment_lines l WHERE l.deployment_id = d.id), 0)"
        " OR d.issued_pieces <> COALESCE((SELECT SUM(issued_qty)"
        " FROM defence_deployment_lines l WHERE l.deployment_id = d.id), 0)"
        " OR d.charges_cents <> d.damage_cents + d.loss_cents + d.late_cents",
        "deployment totals mirror their lines and charge split",
        "{n} deployment(s) whose totals do not mirror their lines",
    ),
    fail(
        "defence_deployment_lines",
        "defence_deployment_grading_bounds",
        "SELECT COUNT(*) AS n FROM defence_deployment_lines"
        " WHERE issued_qty > required_qty"
        " OR returned_good + damaged + lost > issued_qty"
        " OR returned_good < 0 OR damaged < 0 OR lost < 0",
        "graded deployment pieces never exceed issued or required",
        "{n} deployment line(s) graded beyond what was issued",
    ),
    fail(
        "defence_deployments",
        "defence_deployment_closed_accounted",
        "SELECT COUNT(*) AS n FROM defence_deployments d"
        " WHERE d.status = 'closed' AND EXISTS (SELECT 1"
        " FROM defence_deployment_lines l WHERE l.deployment_id = d.id"
        " AND l.returned_good + l.damaged + l.lost <> l.issued_qty)",
        "closed deployments account for every issued piece",
        "{n} closed deployment(s) with unaccounted pieces",
    ),
    fail(
        "defence_issues",
        "defence_issue_line_totals",
        "SELECT COUNT(*) AS n FROM defence_issues i WHERE"
        " i.pieces <> COALESCE((SELECT SUM(issued_qty)"
        " FROM defence_issue_lines l WHERE l.issue_id = i.id), 0)"
        " OR i.accounted_pieces <> COALESCE((SELECT SUM(returned_good"
        " + contaminated + damaged + lost) FROM defence_issue_lines l"
        " WHERE l.issue_id = i.id), 0)"
        " OR i.contaminated_pieces <> COALESCE((SELECT SUM(contaminated)"
        " FROM defence_issue_lines l WHERE l.issue_id = i.id), 0)",
        "issue totals mirror their graded lines",
        "{n} uniform issue(s) whose totals do not mirror their lines",
    ),
    fail(
        "defence_issues",
        "defence_issue_wearer_allowance",
        "SELECT COUNT(*) AS n FROM (SELECT i.programme_id, i.wearer_ref"
        " FROM defence_issues i"
        " JOIN defence_uniform_programmes p ON p.id = i.programme_id"
        " WHERE i.status = 'issued' GROUP BY i.programme_id, i.wearer_ref"
        " HAVING SUM(i.sets) > MAX(p.sets_per_wearer))",
        "no wearer holds more sets than the programme allows",
        "{n} wearer(s) holding sets beyond the programme allowance",
    ),
    fail(
        "defence_decon_batches",
        "defence_decon_split_accounting",
        "SELECT COUNT(*) AS n FROM defence_decon_batches WHERE"
        " (status IN ('cleared','failed')"
        " AND cleared + failed + disposed <> pieces)"
        " OR (status = 'cleared' AND (failed > 0 OR disposed > 0))"
        " OR total_cost_cents <> CASE WHEN status IN ('cleared','failed')"
        " THEN pieces * cost_cents_per_piece ELSE 0 END"
        " OR (status IN ('cleared','failed') AND completed_by = created_by)",
        "decon splits account exactly, costed, segregated",
        "{n} decon batch(es) whose split, cost or segregation is broken",
    ),
    fail(
        "defence_decon_batches",
        "defence_decon_contamination_bounds",
        "SELECT COUNT(*) AS n FROM defence_issues i WHERE"
        " COALESCE((SELECT SUM(pieces) FROM defence_decon_batches b"
        " WHERE b.issue_id = i.id AND b.status <> 'cancelled'), 0)"
        " > i.contaminated_pieces",
        "decon batches never exceed an issue's contaminated pieces",
        "{n} issue(s) with more pieces batched than contaminated",
    ),
    fail(
        "defence_stockpile_lines",
        "defence_stockpile_bounds",
        "SELECT COUNT(*) AS n FROM defence_stockpile_lines"
        " WHERE on_hand < 0 OR reserved < 0 OR reserved > on_hand",
        "stockpile reserved never exceeds on-hand",
        "{n} stockpile line(s) with impossible on-hand/reserved figures",
    ),
    fail(
        "defence_stockpiles",
        "defence_stockpile_capacity",
        "SELECT COUNT(*) AS n FROM defence_stockpiles s WHERE"
        " COALESCE((SELECT SUM(on_hand) FROM defence_stockpile_lines l"
        " WHERE l.stockpile_id = s.id), 0) > s.capacity_pieces",
        "stockpile on-hand never exceeds building capacity",
        "{n} stockpile(s) holding more than their capacity",
    ),
    fail(
        "defence_allocations",
        "defence_allocation_line_totals",
        "SELECT COUNT(*) AS n FROM defence_allocations a WHERE"
        " a.total_allocated <> COALESCE((SELECT SUM(allocated)"
        " FROM defence_allocation_lines l WHERE l.allocation_id = a.id), 0)"
        " OR a.total_allocated > a.available"
        " OR EXISTS (SELECT 1 FROM defence_allocation_lines l"
        " WHERE l.allocation_id = a.id AND l.allocated > l.requested)",
        "allocation totals mirror lines and never over-allocate",
        "{n} allocation(s) whose lines do not sum to the run",
    ),
    fail(
        "defence_relief_demands",
        "defence_relief_demand_bounds",
        "SELECT COUNT(*) AS n FROM defence_relief_demands"
        " WHERE allocated > needed OR delivered > allocated"
        " OR needed < 0 OR allocated < 0 OR delivered < 0",
        "relief demands deliver at most allocated, allocate at most needed",
        "{n} relief demand(s) beyond their needed/allocated bounds",
    ),
    fail(
        "defence_readiness",
        "defence_readiness_recompute",
        "SELECT COUNT(*) AS n FROM defence_readiness r WHERE"
        " r.overall_bps <> COALESCE((SELECT (SUM(score_bps * weight) * 2 + 100)"
        " / 200 FROM defence_readiness_lines l WHERE l.readiness_id = r.id), 0)"
        " OR (r.status = 'published' AND r.published_by = r.generated_by)",
        "readiness overall recomputes from dimension lines, segregated",
        "{n} readiness snapshot(s) that do not recompute or segregate",
    ),
    warn(
        "defence_issues",
        "defence_contaminated_unbatched",
        "SELECT COUNT(*) AS n FROM defence_issues i WHERE"
        " i.contaminated_pieces > COALESCE((SELECT SUM(pieces)"
        " FROM defence_decon_batches b WHERE b.issue_id = i.id"
        " AND b.status <> 'cancelled'), 0)",
        "every contaminated piece is queued for decontamination",
        "{n} issue(s) with contaminated pieces never batched",
    ),
    warn(
        "defence_allocations",
        "defence_allocations_reserved",
        "SELECT COUNT(*) AS n FROM defence_allocations WHERE status = 'reserved'",
        "no allocation sits reserved undispatched",
        "{n} allocation(s) reserved but not dispatched",
    ),
    warn(
        "defence_relief_demands",
        "defence_relief_shortfall",
        "SELECT COUNT(*) AS n FROM defence_relief_demands d"
        " JOIN defence_relief_ops o ON o.id = d.op_id"
        " WHERE o.status IN ('mobilising','active') AND d.allocated < d.needed",
        "live relief demands are fully allocated",
        "{n} live relief demand(s) still short of allocation",
    ),
)


def defence_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
