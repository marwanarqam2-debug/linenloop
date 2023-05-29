"""Time studies: operations, observed readings and published standards.

An operation (sort, feed ironer, fold, pack) carries the current
standard in milli-minutes per unit. A study observes one operator
doing it, reading by reading; finalising a study publishes its
standard onto the operation and appends the superseded value to the
history, so a standard that moved can always be traced to the
readings, rating and allowance that moved it. Draft studies are
editable; finalised studies are evidence and refuse new readings.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.labour_operations import get_operation
from linenloop.labour_standards import (
    MAX_ALLOWANCE_BPS,
    MAX_RATING_BPS,
    OUTLIER_METHODS,
    efficiency_bps,
    labour_cost_cents,
    required_sample_size,
    summarise_observations,
)
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.staff import get_staff

STUDY_STATUSES = ("draft", "finalised", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("finalised", "cancelled"),
    "finalised": (),
    "cancelled": (),
}
_STUDY_SELECT = (
    "SELECT s.*, o.code AS operation_code, o.name AS operation_name,"
    " o.unit AS unit, st.code AS staff_code FROM time_studies s"
    " JOIN labour_operations o ON o.id = s.operation_id"
    " LEFT JOIN staff st ON st.id = s.staff_id"
)


@mutation
def create_study(
    db: Database,
    actor: str,
    code: str,
    operation_code: str,
    staff_code: str | None = None,
    studied_on: str | None = None,
    rating_bps: int = 10000,
    allowance_bps: int = 1200,
    outlier_method: str = "iqr",
) -> Row:
    code = v.require_code(code, "study code")
    v.require_int(rating_bps, "rating basis points", 1, MAX_RATING_BPS)
    v.require_int(allowance_bps, "allowance basis points", 0, MAX_ALLOWANCE_BPS)
    outlier_method = v.require_choice(outlier_method, OUTLIER_METHODS, "outlier method")
    operation = get_operation(db, operation_code)
    if operation["status"] != "active":
        raise StateError(f"operation {operation_code} is retired")
    staff_id: int | None = None
    if staff_code:
        member = get_staff(db, staff_code)
        if member["status"] != "active":
            raise StateError(f"staff {staff_code} is {member['status']}")
        staff_id = int(member["id"])
    studied = v.parse_date(studied_on, "studied date") if studied_on else date.today()
    ensure_new_code(db, "time_studies", code, "time study")
    cursor = db.execute(
        "INSERT INTO time_studies (code, operation_id, staff_id, studied_on, rating_bps,"
        " allowance_bps, outlier_method, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            operation["id"],
            staff_id,
            studied.isoformat(),
            rating_bps,
            allowance_bps,
            outlier_method,
            actor,
            utc_now(),
        ),
    )
    study_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "timestudy.study_create",
        "time_study",
        study_id,
        {"code": code, "operation": operation_code, "staff": staff_code or ""},
    )
    return get_study(db, code)


def get_study(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _STUDY_SELECT + " WHERE s.code = ?", code, "time study", "study code")
    row["observations"] = list_observations(db, code)
    return row


def list_studies(
    db: Database,
    operation_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, STUDY_STATUSES)
    return db.query(
        _STUDY_SELECT + " WHERE (? IS NULL OR o.code = ?) AND (? IS NULL OR s.status = ?)"
        " ORDER BY s.studied_on, s.code LIMIT ?",
        (operation_code, operation_code, status, status, limit),
    )


def _draft_study(db: Database, code: str) -> Row:
    study = get_study(db, code)
    if study["status"] != "draft":
        raise StateError(f"time study {code} is {study['status']}; readings are closed")
    return study


@mutation
def add_observation(
    db: Database,
    actor: str,
    study_code: str,
    observed_milli_minutes: int,
    rating_bps: int | None = None,
    notes: str = "",
) -> Row:
    """Append one stopwatch reading to a draft study."""
    study = _draft_study(db, study_code)
    v.require_int(observed_milli_minutes, "observed milli-minutes", 1, 100000000)
    if rating_bps is not None:
        v.require_int(rating_bps, "rating basis points", 1, MAX_RATING_BPS)
    sequence = (
        int(
            (
                db.query_one(
                    "SELECT COALESCE(MAX(sequence), 0) AS n FROM time_study_observations"
                    " WHERE study_id = ?",
                    (study["id"],),
                )
                or {"n": 0}
            )["n"]
        )
        + 1
    )
    cursor = db.execute(
        "INSERT INTO time_study_observations (study_id, sequence,"
        " observed_milli_minutes, rating_bps, notes) VALUES (?, ?, ?, ?, ?)",
        (
            study["id"],
            sequence,
            observed_milli_minutes,
            rating_bps,
            v.optional_text(notes, "notes"),
        ),
    )
    observation_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "timestudy.observe",
        "time_study",
        int(study["id"]),
        {
            "code": study_code,
            "sequence": sequence,
            "observed_milli_minutes": observed_milli_minutes,
        },
    )
    row = db.query_one("SELECT * FROM time_study_observations WHERE id = ?", (observation_id,))
    if row is None:  # pragma: no cover - just inserted
        raise StateError("observation vanished after insert")
    row["study_code"] = study_code
    return row


@mutation
def add_observations(db: Database, actor: str, study_code: str, values_milli: Sequence[int]) -> Row:
    """Append a batch of readings; returns the study with its readings."""
    if not values_milli:
        raise StateError("no observations supplied")
    for value in values_milli:
        add_observation(db, actor, study_code, int(value))
    return get_study(db, study_code)


def list_observations(db: Database, study_code: str) -> list[Row]:
    study = fetch_by_code(
        db, "SELECT id FROM time_studies WHERE code = ?", study_code, "time study"
    )
    return db.query(
        "SELECT sequence, observed_milli_minutes, rating_bps, excluded,"
        " exclude_reason, notes FROM time_study_observations"
        " WHERE study_id = ? ORDER BY sequence",
        (study["id"],),
    )


@mutation
def set_observation_excluded(
    db: Database,
    actor: str,
    study_code: str,
    sequence: int,
    excluded: bool,
    reason: str = "",
) -> Row:
    """Manually exclude (or reinstate) one reading, with the reason kept."""
    study = _draft_study(db, study_code)
    row = db.query_one(
        "SELECT * FROM time_study_observations WHERE study_id = ? AND sequence = ?",
        (study["id"], sequence),
    )
    if row is None:
        raise NotFoundError(f"time study {study_code} has no observation {sequence}")
    if bool(row["excluded"]) == excluded:
        raise StateError(
            f"observation {sequence} of {study_code} is already"
            f" {'excluded' if excluded else 'included'}"
        )
    if excluded and not reason.strip():
        raise StateError("excluding an observation needs a reason")
    db.execute(
        "UPDATE time_study_observations SET excluded = ?, exclude_reason = ? WHERE id = ?",
        (
            1 if excluded else 0,
            v.optional_text(reason, "reason", 200) if excluded else "",
            row["id"],
        ),
    )
    db.audit(
        actor,
        "timestudy.observation_excluded",
        "time_study",
        int(study["id"]),
        {"code": study_code, "sequence": sequence, "excluded": excluded},
    )
    return get_study(db, study_code)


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
