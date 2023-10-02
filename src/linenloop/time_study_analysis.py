"""Time-study analysis, finalisation and efficiency reporting."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.labour_operations import get_operation
from linenloop.labour_standards import (
    efficiency_bps,
    labour_cost_cents,
    required_sample_size,
    summarise_observations,
)
from linenloop.records import check_transition
from linenloop.time_studies import _draft_study, get_study

_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("finalised", "cancelled"),
    "finalised": (),
    "cancelled": (),
}


def analyse_study(
    db: Database, study_code: str, confidence: int = 95, precision_bps: int = 500
) -> Row:
    """Summary, outlier screen and sample-size verdict for one study."""
    study = get_study(db, study_code)
    observations = study["observations"]
    if not observations:
        raise StateError(f"time study {study_code} has no observations yet")
    values = [int(o["observed_milli_minutes"]) for o in observations]
    manual = [i for i, o in enumerate(observations) if o["excluded"]]
    # Per-reading ratings, when recorded, scale that reading to the
    # study rating before summarising so one fast cycle does not
    # drag the mean.
    adjusted = list(values)
    for i, observation in enumerate(observations):
        if observation["rating_bps"]:
            adjusted[i] = (
                values[i] * int(observation["rating_bps"]) // int(study["rating_bps"])
            ) or 1
    summary = summarise_observations(
        adjusted,
        rating_bps=int(study["rating_bps"]),
        allowance_bps=int(study["allowance_bps"]),
        outlier_method=str(study["outlier_method"]),
        manually_excluded=manual,
    )
    needed = required_sample_size(
        int(summary["observed_mean_milli_minutes"]),
        int(summary["stdev_milli_minutes"]),
        confidence,
        precision_bps,
    )
    summary.update(
        {
            "code": study_code,
            "operation_code": study["operation_code"],
            "status": study["status"],
            "confidence": confidence,
            "precision_bps": precision_bps,
            "required_sample_size": needed,
            "sample_sufficient": int(summary["included_count"]) >= needed,
        }
    )
    return summary


@mutation
def finalise_study(
    db: Database,
    actor: str,
    study_code: str,
    min_observations: int = 5,
    force: bool = False,
) -> Row:
    """Publish the study's standard onto its operation."""
    v.require_int(min_observations, "minimum observations", 1, 10000)
    study = _draft_study(db, study_code)
    summary = analyse_study(db, study_code)
    if int(summary["included_count"]) < min_observations and not force:
        raise ConflictError(
            f"time study {study_code} has {summary['included_count']} included"
            f" observation(s), fewer than the minimum {min_observations};"
            " take more readings or force"
        )
    operation = get_operation(db, str(study["operation_code"]))
    old_standard = int(operation["standard_milli_minutes"])
    new_standard = int(summary["standard_milli_minutes"])
    db.execute(
        "UPDATE time_studies SET status = 'finalised',"
        " observed_mean_milli_minutes = ?, normal_milli_minutes = ?,"
        " standard_milli_minutes = ?, included_count = ?, excluded_count = ?,"
        " finalised_at = ? WHERE id = ?",
        (
            summary["observed_mean_milli_minutes"],
            summary["normal_milli_minutes"],
            new_standard,
            summary["included_count"],
            summary["excluded_count"],
            utc_now(),
            study["id"],
        ),
    )
    db.execute(
        "UPDATE labour_operations SET standard_milli_minutes = ? WHERE id = ?",
        (new_standard, operation["id"]),
    )
    db.execute(
        "INSERT INTO labour_standard_history (operation_id, study_id,"
        " old_milli_minutes, new_milli_minutes, actor, changed_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (operation["id"], study["id"], old_standard, new_standard, actor, utc_now()),
    )
    db.audit(
        actor,
        "timestudy.finalise",
        "time_study",
        int(study["id"]),
        {
            "code": study_code,
            "operation": study["operation_code"],
            "old_milli_minutes": old_standard,
            "new_milli_minutes": new_standard,
        },
    )
    result = get_study(db, study_code)
    result["previous_standard_milli_minutes"] = old_standard
    return result


@mutation
def cancel_study(db: Database, actor: str, study_code: str) -> Row:
    study = get_study(db, study_code)
    check_transition(str(study["status"]), "cancelled", _TRANSITIONS, "time study", study_code)
    db.execute("UPDATE time_studies SET status = 'cancelled' WHERE id = ?", (study["id"],))
    db.audit(actor, "timestudy.cancel", "time_study", int(study["id"]), {"code": study_code})
    return get_study(db, study_code)


def standard_history(db: Database, operation_code: str, limit: int = 500) -> list[Row]:
    operation = get_operation(db, operation_code)
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT h.old_milli_minutes, h.new_milli_minutes, h.actor, h.changed_at,"
        " s.code AS study_code FROM labour_standard_history h"
        " LEFT JOIN time_studies s ON s.id = h.study_id"
        " WHERE h.operation_id = ? ORDER BY h.id LIMIT ?",
        (operation["id"], limit),
    )


def efficiency_report(
    db: Database,
    operation_code: str,
    units: int,
    actual_minutes: int,
    hourly_rate_cents: int = 0,
) -> Row:
    """Earned minutes, efficiency and standard cost for a shift's output."""
    operation = get_operation(db, operation_code)
    standard = int(operation["standard_milli_minutes"])
    if standard <= 0:
        raise StateError(f"operation {operation_code} has no published standard yet")
    v.require_int(units, "units", 0, 100000000)
    return {
        "operation_code": operation_code,
        "unit": operation["unit"],
        "standard_milli_minutes": standard,
        "units": units,
        "earned_milli_minutes": standard * units,
        "actual_minutes": actual_minutes,
        "efficiency_bps": efficiency_bps(standard, units, actual_minutes),
        "labour_cost_cents": labour_cost_cents(standard, hourly_rate_cents, units),
        "cost_per_unit_cents": labour_cost_cents(standard, hourly_rate_cents, 1),
    }
