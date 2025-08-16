"""Doctor checks for the pharma round.

Failures are broken invariants the domain enforces on write -- a
grade whose 5.0um limit exceeds its 0.5um limit, a batch total that
is not sets times unit price or whose dose window is empty, a
released batch with no releaser, a releaser who also processed or
submitted it (segregation of duties), a released batch with a
failing recorded result or too few dosimeters, a result whose
outcome disagrees with its limit, an invalidated result with no
closed-invalidated investigation behind it, a qualified operator
short of the required consecutive passes, a completed protocol with
a non-passing step, a verified CAPA verified by its completer.
Warnings are states an operator should clear: batches sitting in
quarantine, open investigations and major deviations, overdue CAPA,
qualifications qualified but past expiry.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "pharma_cleanroom_grades",
        "pharma_grade_limits",
        "SELECT COUNT(*) AS n FROM pharma_cleanroom_grades"
        " WHERE particle_5_limit > particle_05_limit"
        " OR particle_05_limit <= 0 OR microbial_limit_cfu < 0",
        "grade particle limits are physically ordered",
        "{n} grade(s) with impossible particle limits",
    ),
    fail(
        "pharma_programmes",
        "pharma_programme_terms",
        "SELECT COUNT(*) AS n FROM pharma_programmes"
        " WHERE price_per_set_cents <= 0 OR max_wear_minutes <= 0"
        " OR changes_per_shift <= 0"
        " OR (effective_to IS NOT NULL AND effective_to < effective_from)",
        "programme prices and change rules are positive and dated sanely",
        "{n} programme(s) with impossible terms",
    ),
    fail(
        "pharma_programmes",
        "pharma_active_programme_garments",
        "SELECT COUNT(*) AS n FROM pharma_programmes p WHERE p.status = 'active'"
        " AND NOT EXISTS (SELECT 1 FROM pharma_programme_garments g"
        "  WHERE g.programme_id = p.id)",
        "every active programme names a garment set",
        "{n} active programme(s) with no garment lines",
    ),
    fail(
        "pharma_gowning_qualifications",
        "pharma_qualification_streaks",
        "SELECT COUNT(*) AS n FROM pharma_gowning_qualifications"
        " WHERE consecutive_passes < 0 OR attempt_count < consecutive_passes"
        " OR (status = 'qualified' AND consecutive_passes < required_passes)"
        " OR (status = 'qualified' AND expires_on = '')",
        "qualified operators earned the required consecutive passes",
        "{n} qualification(s) whose streak does not support their status",
    ),
    fail(
        "pharma_sterilisation_batches",
        "pharma_batch_totals",
        "SELECT COUNT(*) AS n FROM pharma_sterilisation_batches"
        " WHERE total_cents <> quantity_sets * unit_price_cents"
        " OR quantity_sets <= 0 OR min_dose_deci_kgy >= max_dose_deci_kgy",
        "batch totals are sets times unit price inside a real dose window",
        "{n} batch(es) with inexact totals or empty dose windows",
    ),
    fail(
        "pharma_sterilisation_batches",
        "pharma_release_segregation",
        "SELECT COUNT(*) AS n FROM pharma_sterilisation_batches"
        " WHERE status = 'released' AND (released_by = '' OR released_on = ''"
        "  OR sterile_expiry_on = ''"
        "  OR lower(released_by) = lower(processed_by)"
        "  OR lower(released_by) = lower(submitted_by))",
        "released batches were released by a second person with an expiry",
        "{n} released batch(es) breaching segregation of duties",
    ),
    fail(
        "pharma_sterilisation_batches",
        "pharma_released_evidence",
        "SELECT COUNT(*) AS n FROM pharma_sterilisation_batches b"
        " WHERE b.status = 'released' AND ("
        "  (SELECT COUNT(*) FROM pharma_dose_records d WHERE d.batch_id = b.id)"
        "   < b.required_dosimeters"
        "  OR EXISTS (SELECT 1 FROM pharma_dose_records d WHERE d.batch_id = b.id"
        "   AND (d.dose_deci_kgy < b.min_dose_deci_kgy"
        "    OR d.dose_deci_kgy > b.max_dose_deci_kgy))"
        "  OR EXISTS (SELECT 1 FROM pharma_test_results t WHERE t.batch_id = b.id"
        "   AND t.status = 'recorded' AND t.outcome = 'fail'))",
        "released batches carry in-window dose and no failing results",
        "{n} released batch(es) whose evidence does not support release",
    ),
    fail(
        "pharma_sterilisation_batches",
        "pharma_rejected_reasons",
        "SELECT COUNT(*) AS n FROM pharma_sterilisation_batches"
        " WHERE status = 'rejected' AND reject_reason = ''",
        "rejected batches state their reason",
        "{n} rejected batch(es) with no reason",
    ),
    fail(
        "pharma_test_results",
        "pharma_test_outcomes",
        "SELECT COUNT(*) AS n FROM pharma_test_results"
        " WHERE (outcome = 'pass' AND result_value > limit_value)"
        " OR (outcome = 'fail' AND result_value <= limit_value)"
        " OR result_value < 0 OR limit_value < 0",
        "test outcomes agree with their limits",
        "{n} test result(s) whose outcome disagrees with its limit",
    ),
    fail(
        "pharma_test_results",
        "pharma_invalidated_results",
        "SELECT COUNT(*) AS n FROM pharma_test_results t"
        " WHERE t.status = 'invalidated' AND NOT EXISTS"
        "  (SELECT 1 FROM pharma_oos_investigations o"
        "   WHERE o.test_result_id = t.id AND o.status = 'closed_invalidated')",
        "invalidated results have a closed-invalidated investigation",
        "{n} invalidated result(s) with no investigation behind them",
    ),
    fail(
        "pharma_oos_investigations",
        "pharma_oos_closure",
        "SELECT COUNT(*) AS n FROM pharma_oos_investigations"
        " WHERE status IN ('closed_confirmed', 'closed_invalidated')"
        " AND (closed_by = '' OR lower(closed_by) = lower(opened_by)"
        "  OR disposition = '')",
        "investigations close by a second person with a disposition",
        "{n} investigation(s) closed without segregation or disposition",
    ),
    fail(
        "pharma_validation_protocols",
        "pharma_protocol_completion",
        "SELECT COUNT(*) AS n FROM pharma_validation_protocols p"
        " WHERE (p.status = 'completed' AND ("
        "   NOT EXISTS (SELECT 1 FROM pharma_validation_steps s"
        "    WHERE s.protocol_id = p.id)"
        "   OR EXISTS (SELECT 1 FROM pharma_validation_steps s"
        "    WHERE s.protocol_id = p.id AND s.result <> 'pass')))"
        " OR (p.status IN ('approved', 'executing', 'completed')"
        "   AND (p.approved_by = ''"
        "    OR lower(p.approved_by) = lower(p.created_by)))",
        "completed protocols passed every step after second-person approval",
        "{n} protocol(s) completed or approved against the rules",
    ),
    fail(
        "pharma_capa_actions",
        "pharma_capa_verification",
        "SELECT COUNT(*) AS n FROM pharma_capa_actions"
        " WHERE status = 'verified' AND (verified_by = ''"
        "  OR lower(verified_by) = lower(completed_by))",
        "capa actions are verified by a second person",
        "{n} capa action(s) verified by their completer",
    ),
    fail(
        "pharma_deviations",
        "pharma_deviation_closure",
        "SELECT COUNT(*) AS n FROM pharma_deviations"
        " WHERE status = 'closed' AND (closed_by = ''"
        "  OR lower(closed_by) = lower(opened_by)"
        "  OR (severity IN ('major', 'critical') AND capa_id IS NULL))",
        "deviations close by a second person, major ones with a capa",
        "{n} deviation(s) closed against the rules",
    ),
    warn(
        "pharma_sterilisation_batches",
        "pharma_batches_quarantine",
        "SELECT COUNT(*) AS n FROM pharma_sterilisation_batches WHERE status = 'quarantine'",
        "no batches sitting in quarantine",
        "{n} batch(es) awaiting a release decision",
    ),
    warn(
        "pharma_oos_investigations",
        "pharma_oos_open",
        "SELECT COUNT(*) AS n FROM pharma_oos_investigations"
        " WHERE status IN ('open', 'investigating')",
        "no open out-of-spec investigations",
        "{n} open out-of-spec investigation(s)",
    ),
    warn(
        "pharma_deviations",
        "pharma_deviations_open_major",
        "SELECT COUNT(*) AS n FROM pharma_deviations"
        " WHERE status IN ('open', 'investigating')"
        " AND severity IN ('major', 'critical')",
        "no open major or critical deviations",
        "{n} open major/critical deviation(s)",
    ),
    warn(
        "pharma_capa_actions",
        "pharma_capa_overdue",
        "SELECT COUNT(*) AS n FROM pharma_capa_actions"
        " WHERE status IN ('open', 'in_progress') AND due_on < date('now')",
        "no overdue capa actions",
        "{n} overdue capa action(s)",
    ),
    warn(
        "pharma_gowning_qualifications",
        "pharma_qualifications_expired",
        "SELECT COUNT(*) AS n FROM pharma_gowning_qualifications"
        " WHERE status = 'qualified' AND expires_on < date('now')",
        "no qualified operators past expiry",
        "{n} qualification(s) qualified but past expiry",
    ),
)


def pharma_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
