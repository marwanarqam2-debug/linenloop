"""Doctor checks for textile science: the engineering record coheres.

The invariants are the ones the domain enforces on write -- blends
summing to the whole cloth, one approved spec per item, check verdicts
agreeing with their violations, assessments whose remaining life is
the arithmetic they claim. States an operator should clear but that
corrupt nothing (a draft spec ageing unapproved, a proposal implemented
but never measured) are warnings.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check

# (table guard, check name, count query, ok detail, bad detail, status)
_CHECKS: tuple[tuple[str, str, str, str, str, str], ...] = (
    (
        "textile_spec_fibres",
        "textile_blends_sum_to_whole",
        "SELECT COUNT(*) AS n FROM (SELECT spec_id FROM textile_spec_fibres"
        " GROUP BY spec_id HAVING SUM(percent_bps) != 10000)",
        "every fibre blend sums to 100 percent",
        "{n} spec(s) whose fibre blend does not sum to 100 percent",
        "fail",
    ),
    (
        "textile_spec_fibres",
        "textile_fibre_percent_range",
        "SELECT COUNT(*) AS n FROM textile_spec_fibres WHERE percent_bps NOT BETWEEN 1 AND 10000",
        "every fibre share is within (0, 100] percent",
        "{n} fibre row(s) with a share outside (0, 100] percent",
        "fail",
    ),
    (
        "textile_specs",
        "textile_specs_one_approved_per_item",
        "SELECT COUNT(*) AS n FROM (SELECT item_id FROM textile_specs"
        " WHERE status = 'approved' GROUP BY item_id HAVING COUNT(*) > 1)",
        "at most one approved spec per item",
        "{n} item(s) with more than one approved spec",
        "fail",
    ),
    (
        "textile_specs",
        "textile_specs_effective_window",
        "SELECT COUNT(*) AS n FROM textile_specs"
        " WHERE effective_to IS NOT NULL AND effective_to < effective_from",
        "every spec effective window runs forwards",
        "{n} spec(s) whose effective window ends before it starts",
        "fail",
    ),
    (
        "textile_specs",
        "textile_specs_approved_without_approver",
        "SELECT COUNT(*) AS n FROM textile_specs"
        " WHERE status IN ('approved', 'superseded') AND approved_by = ''",
        "every approved or superseded spec names its approver",
        "{n} approved spec(s) without a recorded approver",
        "fail",
    ),
    (
        "textile_specs",
        "textile_specs_ph_window",
        "SELECT COUNT(*) AS n FROM textile_specs WHERE ph_min_tenths >= ph_max_tenths"
        " OR ph_min_tenths < 40 OR ph_max_tenths > 140",
        "every spec pH window is a valid sub-range of 4.0-14.0",
        "{n} spec(s) with an invalid pH window",
        "fail",
    ),
    (
        "textile_programmes",
        "textile_programmes_ranges",
        "SELECT COUNT(*) AS n FROM textile_programmes"
        " WHERE temp_c NOT BETWEEN 20 AND 95 OR ph_tenths NOT BETWEEN 40 AND 140",
        "every programme temperature and pH is in physical range",
        "{n} programme(s) outside physical temperature/pH range",
        "fail",
    ),
    (
        "textile_programme_chemicals",
        "textile_chemical_doses_positive",
        "SELECT COUNT(*) AS n FROM textile_programme_chemicals WHERE dose_ml_per_kg <= 0",
        "every recorded chemical dose is positive",
        "{n} chemical dose(s) at or below zero",
        "fail",
    ),
    (
        "textile_compatibility_checks",
        "textile_checks_violation_count",
        "SELECT COUNT(*) AS n FROM textile_compatibility_checks c"
        " WHERE c.violation_count != (SELECT COUNT(*) FROM"
        " textile_compatibility_violations v WHERE v.check_id = c.id)",
        "every check's violation count matches its violation rows",
        "{n} check(s) whose violation count disagrees with its rows",
        "fail",
    ),
    (
        "textile_compatibility_checks",
        "textile_checks_verdict_coherence",
        "SELECT COUNT(*) AS n FROM textile_compatibility_checks"
        " WHERE (verdict = 'pass' AND violation_count > 0)"
        " OR (verdict != 'pass' AND violation_count = 0)",
        "every check verdict agrees with whether violations exist",
        "{n} check(s) whose verdict disagrees with its violations",
        "fail",
    ),
    (
        "textile_lab_tests",
        "textile_lab_tests_against_live_spec",
        "SELECT COUNT(*) AS n FROM textile_lab_tests t"
        " JOIN textile_specs s ON s.id = t.spec_id"
        " WHERE s.status IN ('draft', 'withdrawn')",
        "every lab test gates against an approved or superseded spec",
        "{n} lab test(s) recorded against a draft or withdrawn spec",
        "fail",
    ),
    (
        "textile_lab_tests",
        "textile_lab_headroom_sign",
        "SELECT COUNT(*) AS n FROM textile_lab_tests"
        " WHERE (verdict = 'pass' AND headroom < 0)"
        " OR (verdict = 'fail' AND headroom >= 0)",
        "every lab headroom sign agrees with its verdict",
        "{n} lab test(s) whose headroom sign disagrees with the verdict",
        "fail",
    ),
    (
        "textile_repair_assessments",
        "textile_assessments_remaining_arithmetic",
        "SELECT COUNT(*) AS n FROM textile_repair_assessments"
        " WHERE remaining_washes != MAX(expected_life_washes - age_washes, 0)",
        "every assessment's remaining life is life minus age, floored at zero",
        "{n} assessment(s) whose remaining life is not life minus age",
        "fail",
    ),
    (
        "textile_repair_assessments",
        "textile_assessments_saving_arithmetic",
        "SELECT COUNT(*) AS n FROM textile_repair_assessments"
        " WHERE saving_cents != npv_replace_cents - npv_repair_cents",
        "every assessment saving is replace NPV minus repair NPV",
        "{n} assessment(s) whose saving is not the NPV difference",
        "fail",
    ),
    (
        "textile_design_proposals",
        "textile_proposals_measured_coherence",
        "SELECT COUNT(*) AS n FROM textile_design_proposals"
        " WHERE (status = 'measured' AND (measured_rate_bps IS NULL OR outcome = ''))"
        " OR (measured_rate_bps IS NOT NULL AND implemented_on IS NULL)",
        "measured proposals carry a rate and outcome; rates follow implementation",
        "{n} proposal(s) with incoherent measurement state",
        "fail",
    ),
    (
        "textile_design_proposals",
        "textile_proposals_target_below_baseline",
        "SELECT COUNT(*) AS n FROM textile_design_proposals"
        " WHERE target_rate_bps >= baseline_rate_bps",
        "every proposal targets a failure rate below its baseline",
        "{n} proposal(s) whose target is not below the baseline",
        "fail",
    ),
    (
        "textile_specs",
        "textile_specs_draft_ageing",
        "SELECT COUNT(*) AS n FROM textile_specs WHERE status = 'draft'"
        " AND effective_from < date('now', '-90 days')",
        "no draft spec has waited over 90 days past its effective date",
        "{n} draft spec(s) unapproved 90+ days past their effective date",
        "warn",
    ),
    (
        "textile_design_proposals",
        "textile_proposals_unmeasured",
        "SELECT COUNT(*) AS n FROM textile_design_proposals"
        " WHERE status = 'implemented'"
        " AND implemented_on < date('now', '-90 days')",
        "implemented proposals are measured within 90 days",
        "{n} implemented proposal(s) unmeasured after 90 days",
        "warn",
    ),
)


def textile_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for table, name, sql, ok, bad, status in _CHECKS:
        if table in table_set:
            count_check(db, checks, name, sql, ok, bad, status=status)
    return checks
