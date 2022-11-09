"""SLA clocks and the escalation ladder for approvals and instances.

Every pending request carries the SLA hours its policy set; every
active instance may carry a due time. The ladder is the same for
both: ``warn`` at 75% of the clock, ``breach`` at 100%, ``escalate``
at 200% -- the point where waiting stops being patience and becomes
someone else's problem. ``run_escalations`` records one event per
reference and level (the table's unique key makes re-runs idempotent)
and routes escalations to a role: the policy's required role, or
supervisor, and office at the top rung.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError
from linenloop.staff import STAFF_ROLES

LEVELS = ("warn", "breach", "escalate")
# Fraction of the SLA clock at which each rung is reached, in bps.
_LEVEL_BPS = {"warn": 7500, "breach": 10000, "escalate": 20000}
REF_KINDS = ("request", "instance")


def _naive(moment: datetime) -> datetime:
    """UTC-naive form: utc_now() is aware, parse_moment is naive."""
    if moment.tzinfo is not None:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def _level_for(elapsed_hours: float, sla_hours: float) -> str | None:
    if sla_hours <= 0:
        return None
    ratio_bps = elapsed_hours * 10000 / sla_hours
    level: str | None = None
    for name in LEVELS:
        if ratio_bps >= _LEVEL_BPS[name]:
            level = name
    return level


def _request_clocks(db: Database, as_of: datetime) -> list[dict[str, Any]]:
    rows = db.query(
        "SELECT code, kind, entity_code, requested_by, requested_at, sla_hours,"
        " required_role FROM approval_requests WHERE status = 'pending'"
        " ORDER BY requested_at, code"
    )
    clocks: list[dict[str, Any]] = []
    for row in rows:
        started = _naive(datetime.fromisoformat(str(row["requested_at"])))
        sla_hours = float(row["sla_hours"])
        elapsed = (as_of - started).total_seconds() / 3600
        clocks.append(
            {
                "ref_kind": "request",
                "ref_code": row["code"],
                "kind": row["kind"],
                "entity_code": row["entity_code"],
                "waiting_on": row["required_role"] or "any approver",
                "started_at": row["requested_at"],
                "due_at": (started + timedelta(hours=sla_hours)).isoformat(timespec="seconds"),
                "sla_hours": int(sla_hours),
                "elapsed_hours": round(elapsed, 2),
                "hours_overdue": round(elapsed - sla_hours, 2),
                "level": _level_for(elapsed, sla_hours),
            }
        )
    return clocks


def _instance_clocks(db: Database, as_of: datetime) -> list[dict[str, Any]]:
    rows = db.query(
        "SELECT code, entity_kind, entity_code, current_state, started_at, due_at"
        " FROM workflow_instances WHERE status = 'active' AND due_at IS NOT NULL"
        " ORDER BY due_at, code"
    )
    clocks: list[dict[str, Any]] = []
    for row in rows:
        started = _naive(datetime.fromisoformat(str(row["started_at"])))
        due = _naive(datetime.fromisoformat(str(row["due_at"])))
        sla_hours = (due - started).total_seconds() / 3600
        elapsed = (as_of - started).total_seconds() / 3600
        clocks.append(
            {
                "ref_kind": "instance",
                "ref_code": row["code"],
                "kind": row["entity_kind"],
                "entity_code": row["entity_code"],
                "waiting_on": row["current_state"],
                "started_at": row["started_at"],
                "due_at": row["due_at"],
                "sla_hours": round(sla_hours, 2),
                "elapsed_hours": round(elapsed, 2),
                "hours_overdue": round(elapsed - sla_hours, 2),
                "level": _level_for(elapsed, sla_hours),
            }
        )
    return clocks


def sla_clocks(db: Database, as_of: str) -> list[dict[str, Any]]:
    """All live SLA clocks with their current ladder level (or None)."""
    moment = _naive(v.parse_moment(as_of, "as-of time"))
    clocks = _request_clocks(db, moment) + _instance_clocks(db, moment)
    clocks.sort(key=lambda clock: (-float(clock["hours_overdue"]), str(clock["ref_code"])))
    return clocks


def sla_breaches(db: Database, as_of: str) -> list[dict[str, Any]]:
    """Clocks at warn level or worse, most overdue first."""
    return [clock for clock in sla_clocks(db, as_of) if clock["level"] is not None]


def _escalated_to(clock: dict[str, Any], level: str) -> str:
    if level == "escalate":
        return "office"
    # Requests wait on a role; instances wait in a state. Only a real
    # staff role is a routing target, everything else goes to a
    # supervisor who can reassign it.
    waiting = str(clock["waiting_on"])
    return waiting if waiting in STAFF_ROLES else "supervisor"


@mutation
def run_escalations(db: Database, actor: str, as_of: str) -> dict[str, Any]:
    """Record escalation events for every rung reached; idempotent.

    A clock already past breach records warn and breach (and escalate)
    in one sweep, so the trail shows the ladder was climbed even if
    nobody ran the sweep while it was merely warning.
    """
    moment = _naive(v.parse_moment(as_of, "as-of time"))
    created: list[dict[str, Any]] = []
    existing = {
        (str(row["ref_kind"]), str(row["ref_code"]), str(row["level"]))
        for row in db.query("SELECT ref_kind, ref_code, level FROM sla_escalations")
    }
    for clock in sla_breaches(db, as_of):
        reached = LEVELS[: LEVELS.index(str(clock["level"])) + 1]
        for level in reached:
            key = (str(clock["ref_kind"]), str(clock["ref_code"]), level)
            if key in existing:
                continue
            escalated_to = _escalated_to(clock, level)
            cursor = db.execute(
                "INSERT INTO sla_escalations (ref_kind, ref_code, level, escalated_to, at)"
                " VALUES (?, ?, ?, ?, ?)",
                (key[0], key[1], level, escalated_to, moment.isoformat(timespec="seconds")),
            )
            db.audit(
                actor,
                "sla.escalate",
                "sla_escalation",
                int(cursor.lastrowid or 0),
                {"ref_kind": key[0], "ref_code": key[1], "level": level, "to": escalated_to},
            )
            created.append(
                {"ref_kind": key[0], "ref_code": key[1], "level": level, "to": escalated_to}
            )
    return {"as_of": moment.isoformat(timespec="seconds"), "created": created}


def list_escalations(
    db: Database,
    ref_kind: str | None = None,
    unacknowledged_only: bool = False,
    limit: int = 500,
) -> list[Row]:
    if ref_kind is not None:
        ref_kind = v.require_choice(ref_kind, REF_KINDS, "reference kind")
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT * FROM sla_escalations WHERE (? IS NULL OR ref_kind = ?)"
        " AND (? = 0 OR acknowledged_at IS NULL) ORDER BY at, id LIMIT ?",
        (ref_kind, ref_kind, 1 if unacknowledged_only else 0, limit),
    )


@mutation
def acknowledge_escalation(db: Database, actor: str, event_id: int, at: str | None = None) -> Row:
    v.require_int(event_id, "event id", 1)
    row = db.query_one("SELECT * FROM sla_escalations WHERE id = ?", (event_id,))
    if row is None:
        raise NotFoundError(f"no such escalation event: {event_id}")
    if row["acknowledged_at"] is not None:
        raise StateError(f"escalation {event_id} is already acknowledged")
    moment = v.parse_moment(at, "acknowledged at") if at else None
    moment_text = moment.isoformat(timespec="seconds") if moment else utc_now()
    db.execute(
        "UPDATE sla_escalations SET acknowledged_by = ?, acknowledged_at = ? WHERE id = ?",
        (actor, moment_text, event_id),
    )
    db.audit(actor, "sla.acknowledge", "sla_escalation", event_id, {"ref": row["ref_code"]})
    updated = db.query_one("SELECT * FROM sla_escalations WHERE id = ?", (event_id,))
    return updated if updated is not None else row
