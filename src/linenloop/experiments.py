"""Experiment / A-B framework for operational changes.

An experiment is registered before it runs -- hypothesis, primary
metric, allocation -- assigned deterministically by hashing
salt+experiment+subject (the same subject always lands in the same
arm, with no assignment table lookup needed to re-derive it, though
assignments are persisted for audit), and decided from a report that
carries effect size, confidence interval, p-value and achieved
power together. Observations derive their variant from the
assignment, never from the caller, so a subject cannot be recorded
against the wrong arm. "Not significant" is a negative answer
(CLI exit 1), not a licence to keep peeking until it flips.
"""

from __future__ import annotations

import hashlib
import math
from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_coded,
    record_status_change,
)

METRIC_KINDS = ("proportion", "continuous")
STATUSES = ("draft", "running", "stopped", "decided")
DECISIONS = ("adopt", "reject", "extend")
VARIANTS = ("control", "treatment")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("running",),
    "running": ("stopped", "decided"),
    "stopped": ("decided",),
    "decided": (),
}


@mutation
def create_experiment(
    db: Database,
    actor: str,
    code: str,
    name: str,
    metric_kind: str,
    primary_metric: str,
    hypothesis: str = "",
    allocation_bps: int = 5000,
    salt: str | None = None,
) -> Row:
    code = v.require_code(code, "experiment code")
    ensure_new_code(db, "experiments", code, "experiment code")
    cursor = db.execute(
        "INSERT INTO experiments (code, name, hypothesis, metric_kind, primary_metric,"
        " allocation_bps, salt, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.optional_text(hypothesis, "hypothesis", 1000),
            v.require_choice(metric_kind, METRIC_KINDS, "metric kind"),
            v.require_text(primary_metric, "primary metric", 100),
            v.require_int(allocation_bps, "allocation basis points", 1, 9999),
            v.require_code(salt, "salt") if salt else code,
            actor,
            utc_now(),
        ),
    )
    db.audit(actor, "experiment.create", "experiment", cursor.lastrowid, {"code": code})
    return get_experiment(db, code)


def get_experiment(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, "SELECT * FROM experiments WHERE code = ?", code, "experiment", "experiment code"
    )


def list_experiments(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, STATUSES, "status")
    return list_coded(db, "experiments", limit, ("status", status))


def variant_for(experiment: Row, subject_code: str) -> str:
    """Deterministic arm: hash of salt, experiment and subject.

    The first eight digest bytes as a fraction of 2^64, compared
    against the treatment allocation. Stable across processes,
    machines and restarts -- no RNG state to lose.
    """
    subject = v.require_code(subject_code, "subject code")
    digest = hashlib.sha256(
        f"{experiment['salt']}:{experiment['code']}:{subject}".encode()
    ).digest()
    fraction = int.from_bytes(digest[:8], "big") / 2**64
    return "treatment" if fraction < int(experiment["allocation_bps"]) / 10000 else "control"


@mutation
def set_experiment_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, STATUSES, "status")
    experiment = get_experiment(db, code)
    check_transition(str(experiment["status"]), status, _TRANSITIONS, "experiment", code)
    if status == "decided":
        raise StateError("use decide_experiment so the decision is recorded with the move")
    record_status_change(db, actor, "experiments", "experiment", code, experiment, status)
    stamp = "started_at" if status == "running" else "ended_at"
    db.execute(
        f"UPDATE experiments SET {stamp} = ? WHERE id = ?",  # noqa: S608 - literal column
        (utc_now(), experiment["id"]),
    )
    return get_experiment(db, code)


@mutation
def assign_subject(db: Database, actor: str, code: str, subject_code: str) -> Row:
    """Assign (idempotently) a subject to its deterministic arm."""
    experiment = get_experiment(db, code)
    if experiment["status"] != "running":
        raise StateError(
            f"experiment {code} is {experiment['status']}; assignments need it running"
        )
    subject = v.require_code(subject_code, "subject code")
    existing = db.query_one(
        "SELECT * FROM experiment_assignments WHERE experiment_id = ? AND subject_code = ?",
        (experiment["id"], subject),
    )
    if existing is not None:
        return {"experiment_code": code, **existing, "already_assigned": True}
    variant = variant_for(experiment, subject)
    cursor = db.execute(
        "INSERT INTO experiment_assignments (experiment_id, subject_code, variant,"
        " actor, assigned_at) VALUES (?, ?, ?, ?, ?)",
        (experiment["id"], subject, variant, actor, utc_now()),
    )
    db.audit(
        actor,
        "experiment.assign",
        "experiment",
        int(experiment["id"]),
        {"code": code, "subject": subject, "variant": variant},
    )
    return {
        "experiment_code": code,
        "id": cursor.lastrowid,
        "subject_code": subject,
        "variant": variant,
        "already_assigned": False,
    }


@mutation
def assign_subjects(db: Database, actor: str, code: str, subject_codes: list[str]) -> list[Row]:
    if not subject_codes:
        raise ValidationError("at least one subject is required")
    return [assign_subject(db, actor, code, subject) for subject in subject_codes]


def list_assignments(
    db: Database, code: str, variant: str | None = None, limit: int = 500
) -> list[Row]:
    experiment = get_experiment(db, code)
    v.require_int(limit, "limit", 1, 10000)
    if variant is not None:
        variant = v.require_choice(variant, VARIANTS, "variant")
    return db.query(
        "SELECT subject_code, variant, actor, assigned_at FROM experiment_assignments"
        " WHERE experiment_id = ? AND (? IS NULL OR variant = ?)"
        " ORDER BY subject_code LIMIT ?",
        (experiment["id"], variant, variant, limit),
    )


@mutation
def record_observation(
    db: Database,
    actor: str,
    code: str,
    subject_code: str,
    value: float,
    observed_on: str | None = None,
) -> Row:
    experiment = get_experiment(db, code)
    if experiment["status"] != "running":
        raise StateError(
            f"experiment {code} is {experiment['status']}; observations need it running"
        )
    subject = v.require_code(subject_code, "subject code")
    assignment = db.query_one(
        "SELECT variant FROM experiment_assignments WHERE experiment_id = ? AND subject_code = ?",
        (experiment["id"], subject),
    )
    if assignment is None:
        raise StateError(f"subject {subject} is not assigned in experiment {code}")
    if not math.isfinite(value):
        raise ValidationError(f"observation value must be finite: {value}")
    if experiment["metric_kind"] == "proportion" and value not in (0.0, 1.0):
        raise ValidationError(f"proportion observations are 0 or 1: {value}")
    day = v.parse_date(observed_on, "observed date") if observed_on else date.today()
    cursor = db.execute(
        "INSERT INTO experiment_observations (experiment_id, subject_code, variant,"
        " value, observed_on, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            experiment["id"],
            subject,
            assignment["variant"],
            value,
            day.isoformat(),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "experiment.observe",
        "experiment",
        int(experiment["id"]),
        {"code": code, "subject": subject, "variant": assignment["variant"]},
    )
    return {
        "experiment_code": code,
        "id": cursor.lastrowid,
        "subject_code": subject,
        "variant": assignment["variant"],
        "value": value,
        "observed_on": day.isoformat(),
    }
