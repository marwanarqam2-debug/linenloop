"""Doctor checks for the factory round.

Failures are broken invariants the domain enforces on write -- a
paint line without a zone class or a non-paint line claiming one,
an ESD programme without a resistance window (or a paint
programme claiming one), garments whose class or ESD rating
disagrees with their programme or whose wash count passed rated
life, issues whose dates or loss charge do not reconcile, paint
batches whose verdict, limit or reading aggregates disagree with
their readings or that were validated by their washer, ESD tests
whose verdict sits outside the stored ohm window, repair
decisions that do not follow the threshold share of replacement,
charge lines that do not sum to the run, and audits whose score
or capped grade does not reconcile. Warnings are states an
operator should clear: draft programmes and charge runs,
unvalidated paint batches, open repairs and audits.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "factory_lines",
        "factory_line_zone_class",
        "SELECT COUNT(*) AS n FROM factory_lines"
        " WHERE (line_kind = 'paint' AND zone_class NOT IN"
        "   ('class_1', 'class_2', 'class_3'))"
        " OR (line_kind <> 'paint' AND zone_class <> 'none')",
        "only paint lines carry a contamination zone class",
        "{n} line(s) with an impossible zone class",
    ),
    fail(
        "factory_programmes",
        "factory_programme_terms",
        "SELECT COUNT(*) AS n FROM factory_programmes"
        " WHERE sets_per_worker < 1 OR changes_per_week < 1"
        " OR weekly_rate_cents < 0"
        " OR (paint_class <> 'none' AND requires_esd = 1)"
        " OR (requires_esd = 1 AND (esd_min_ohms < 1"
        "     OR esd_max_ohms <= esd_min_ohms OR esd_interval_days < 1))"
        " OR (requires_esd = 0 AND (esd_min_ohms <> 0"
        "     OR esd_max_ohms <> 0 OR esd_interval_days <> 0))",
        "programmes carry possible sets, rates and ESD windows",
        "{n} programme(s) with impossible terms",
    ),
    fail(
        "factory_programmes",
        "factory_programme_role_unique",
        "SELECT COUNT(*) AS n FROM factory_programmes a"
        " WHERE a.status = 'active' AND EXISTS (SELECT 1 FROM factory_programmes b"
        "  WHERE b.plant_id = a.plant_id AND b.role_code = a.role_code"
        "  AND b.status = 'active' AND b.id > a.id)",
        "one active programme covers each role at each plant",
        "{n} role(s) with two active programmes",
    ),
    fail(
        "factory_workers",
        "factory_worker_placement",
        "SELECT COUNT(*) AS n FROM factory_workers w"
        " LEFT JOIN factory_lines l ON l.id = w.line_id"
        " LEFT JOIN factory_shifts s ON s.id = w.shift_id"
        " WHERE (l.id IS NOT NULL AND l.plant_id <> w.plant_id)"
        " OR (s.id IS NOT NULL AND s.plant_id <> w.plant_id)",
        "workers sit on lines and shifts at their own plant",
        "{n} worker(s) placed at another plant's line or shift",
    ),
    fail(
        "factory_lockers",
        "factory_locker_assignment",
        "SELECT COUNT(*) AS n FROM factory_lockers"
        " WHERE capacity < 1"
        " OR (status = 'assigned' AND assigned_worker_id IS NULL)"
        " OR (status <> 'assigned' AND assigned_worker_id IS NOT NULL)",
        "locker status and assignment agree",
        "{n} locker(s) whose assignment does not reconcile",
    ),
    fail(
        "factory_garments",
        "factory_garment_programme_match",
        "SELECT COUNT(*) AS n FROM factory_garments g"
        " JOIN factory_programmes p ON p.id = g.programme_id"
        " WHERE g.contamination_class <> p.paint_class"
        " OR g.esd_rated <> p.requires_esd"
        " OR g.garment_kind <> p.garment_kind"
        " OR g.wash_count < 0 OR g.wash_count > g.max_washes"
        " OR g.max_washes < 1 OR g.replacement_cents < 0",
        "garments match their programme and wash life",
        "{n} garment(s) disagreeing with programme or wash life",
    ),
    fail(
        "factory_issues",
        "factory_issue_bounds",
        "SELECT COUNT(*) AS n FROM factory_issues i"
        " JOIN factory_garments g ON g.id = i.garment_id"
        " WHERE i.due_back_on < i.issued_on OR i.charge_cents < 0"
        " OR (i.status IN ('returned', 'lost')"
        "     AND (i.returned_on = '' OR i.returned_on < i.issued_on))"
        " OR (i.status = 'lost' AND i.charge_cents <> g.replacement_cents)"
        " OR (i.status <> 'lost' AND i.charge_cents <> 0)",
        "issues are in date order and losses charge replacement",
        "{n} issue(s) with impossible bounds or charge",
    ),
    fail(
        "factory_issues",
        "factory_issue_garment_state",
        "SELECT COUNT(*) AS n FROM factory_garments g"
        " WHERE (g.status = 'issued') <> EXISTS (SELECT 1 FROM factory_issues i"
        "  WHERE i.garment_id = g.id AND i.status = 'issued')"
        " AND g.status <> 'quarantined'",
        "issued garments and open issues agree",
        "{n} garment(s) whose issued state does not reconcile",
    ),
    fail(
        "factory_paint_batches",
        "factory_paint_verdict",
        "SELECT COUNT(*) AS n FROM factory_paint_batches b"
        " JOIN factory_lines l ON l.id = b.line_id"
        " WHERE b.contamination_class <> l.zone_class"
        " OR b.particle_limit <> CASE b.contamination_class"
        "     WHEN 'class_1' THEN 100 WHEN 'class_2' THEN 500 ELSE 2000 END"
        " OR b.verdict <> CASE WHEN b.max_particles <= b.particle_limit"
        "     THEN 'pass' ELSE 'fail' END"
        " OR b.reading_count <> (SELECT COUNT(*) FROM factory_paint_readings r"
        "     WHERE r.batch_id = b.id)"
        " OR b.sum_particles <> COALESCE((SELECT SUM(particles)"
        "     FROM factory_paint_readings r WHERE r.batch_id = b.id), 0)"
        " OR b.max_particles <> COALESCE((SELECT MAX(particles)"
        "     FROM factory_paint_readings r WHERE r.batch_id = b.id), 0)"
        " OR (b.status IN ('validated', 'rejected')"
        "     AND (b.validated_by = ''"
        "       OR LOWER(b.validated_by) = LOWER(b.created_by)"
        "       OR b.validated_on < b.washed_on"
        "       OR (b.status = 'validated') <> (b.verdict = 'pass')))",
        "paint verdicts, limits and readings reconcile, second-person",
        "{n} paint batch(es) with inexact verdict or validation",
    ),
    fail(
        "factory_esd_tests",
        "factory_esd_verdict",
        "SELECT COUNT(*) AS n FROM factory_esd_tests t"
        " JOIN factory_garments g ON g.id = t.garment_id"
        " WHERE g.esd_rated <> 1 OR t.resistance_ohms < 1"
        " OR t.min_ohms < 1 OR t.max_ohms <= t.min_ohms"
        " OR t.verdict <> CASE WHEN t.resistance_ohms BETWEEN t.min_ohms AND t.max_ohms"
        "     THEN 'pass' ELSE 'fail' END"
        " OR t.next_due_on <= t.tested_on",
        "ESD verdicts follow the stored ohm window",
        "{n} ESD test(s) with inexact verdict or window",
    ),
    fail(
        "factory_repairs",
        "factory_repair_decision",
        "SELECT COUNT(*) AS n FROM factory_repairs"
        " WHERE repair_cents < 0 OR replacement_cents < 0"
        " OR threshold_bps < 1 OR threshold_bps > 10000"
        " OR decision <> CASE WHEN repair_cents"
        "     <= (2 * replacement_cents * threshold_bps + 10000) / 20000"
        "     THEN 'repair' ELSE 'replace' END"
        " OR (status IN ('approved', 'completed', 'rejected')"
        "     AND (approved_by = '' OR LOWER(approved_by) = LOWER(created_by)"
        "       OR approved_on < opened_on))"
        " OR (status = 'completed' AND completed_on < approved_on)",
        "repair decisions follow the threshold, second-person",
        "{n} repair(s) with inexact decision or approval",
    ),
    fail(
        "factory_charge_runs",
        "factory_charge_arithmetic",
        "SELECT COUNT(*) AS n FROM factory_charge_runs r"
        " WHERE r.weeks < 1 OR r.worker_count < 1"
        " OR r.total_cents <> r.direct_cents + r.pool_cents"
        " OR r.direct_cents <> COALESCE((SELECT SUM(direct_cents)"
        "     FROM factory_charge_lines cl WHERE cl.run_id = r.id), 0)"
        " OR r.pool_cents <> COALESCE((SELECT SUM(shared_cents)"
        "     FROM factory_charge_lines cl WHERE cl.run_id = r.id), 0)"
        " OR r.total_cents <> COALESCE((SELECT SUM(amount_cents)"
        "     FROM factory_charge_lines cl WHERE cl.run_id = r.id), 0)"
        " OR r.worker_count <> COALESCE((SELECT SUM(worker_count)"
        "     FROM factory_charge_lines cl WHERE cl.run_id = r.id), 0)"
        " OR EXISTS (SELECT 1 FROM factory_charge_lines cl WHERE cl.run_id = r.id"
        "     AND cl.amount_cents <> cl.direct_cents + cl.shared_cents)"
        " OR (r.status = 'finalised' AND (r.finalised_by = ''"
        "     OR LOWER(r.finalised_by) = LOWER(r.created_by)"
        "     OR r.finalised_on < r.period_end))",
        "charge lines sum to the run, finalised second-person",
        "{n} charge run(s) with inexact arithmetic",
    ),
    fail(
        "factory_audits",
        "factory_audit_score",
        "SELECT COUNT(*) AS n FROM factory_audits a"
        " WHERE EXISTS (SELECT 1 FROM factory_audit_sections s WHERE s.audit_id = a.id)"
        " AND a.score_bps <> (20000 * (SELECT SUM(earned_points)"
        "     FROM factory_audit_sections s WHERE s.audit_id = a.id)"
        "   + (SELECT SUM(possible_points) FROM factory_audit_sections s"
        "      WHERE s.audit_id = a.id))"
        "  / (2 * (SELECT SUM(possible_points) FROM factory_audit_sections s"
        "      WHERE s.audit_id = a.id))",
        "audit scores reconcile to their sections",
        "{n} audit(s) whose score does not reconcile",
    ),
    fail(
        "factory_audits",
        "factory_audit_closure",
        "SELECT COUNT(*) AS n FROM factory_audits"
        " WHERE status = 'closed' AND (closed_by = ''"
        " OR LOWER(closed_by) = LOWER(created_by) OR grade = ''"
        " OR ((critical_count > 0 OR grade IN ('C', 'D'))"
        "     AND corrective_action = '')"
        " OR (critical_count >= 3 AND grade <> 'D')"
        " OR (critical_count >= 1 AND grade IN ('A', 'B')))",
        "closed audits are second-person, graded and capped",
        "{n} closed audit(s) breaking closure rules",
    ),
    warn(
        "factory_programmes",
        "factory_programmes_draft",
        "SELECT COUNT(*) AS n FROM factory_programmes WHERE status = 'draft'",
        "no programmes left in draft",
        "{n} programme(s) left in draft",
    ),
    warn(
        "factory_paint_batches",
        "factory_paint_unvalidated",
        "SELECT COUNT(*) AS n FROM factory_paint_batches WHERE status = 'recorded'",
        "no paint batches left unvalidated",
        "{n} paint batch(es) left unvalidated",
    ),
    warn(
        "factory_repairs",
        "factory_repairs_open",
        "SELECT COUNT(*) AS n FROM factory_repairs WHERE status IN ('open', 'approved')",
        "no repairs left open",
        "{n} repair(s) left open",
    ),
    warn(
        "factory_charge_runs",
        "factory_charge_runs_draft",
        "SELECT COUNT(*) AS n FROM factory_charge_runs WHERE status = 'draft'",
        "no charge runs left in draft",
        "{n} charge run(s) left in draft",
    ),
    warn(
        "factory_audits",
        "factory_audits_open",
        "SELECT COUNT(*) AS n FROM factory_audits WHERE status IN ('planned', 'conducted')",
        "no audits left open",
        "{n} audit(s) left open",
    ),
)


def factory_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
