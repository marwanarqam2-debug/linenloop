"""Approval inbox and workload reports.

The inbox answers "what is waiting on me?" honestly: pending requests
the person may actually decide -- role matches (their own staff role,
or a delegator's role exercised through a live delegation), they have
not already decided, and in strict mode it is not their own request.
Ageing buckets, decision latency, approval rates and bottleneck
states are the management view of the same queue: where approvals
wait, how long they take, and who carries them.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timezone
from typing import Any

from linenloop import sod
from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.delegation import delegations_held
from linenloop.workflow_instances import actor_role

AGE_BUCKETS = ("0-1d", "1-3d", "3-7d", "7d+")


def _naive(moment: datetime) -> datetime:
    """UTC-naive form: utc_now() is aware, parse_moment is naive."""
    if moment.tzinfo is not None:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def _bucket(age_hours: float) -> str:
    if age_hours < 24:
        return "0-1d"
    if age_hours < 72:
        return "1-3d"
    if age_hours < 168:
        return "3-7d"
    return "7d+"


def _eligible(db: Database, person: str, request: Row, on: date, strict: bool) -> tuple[bool, str]:
    """Whether person may decide request, and on whose authority."""
    if strict and person == request["requested_by"]:
        return False, ""
    required_role = str(request["required_role"] or "")
    own_role = actor_role(db, person, {})
    if not required_role or own_role == required_role:
        return True, "self"
    # Through delegation: a delegator holding the role, whose live
    # delegation covers this kind and amount.
    for held in delegations_held(db, person, on.isoformat()):
        if held["scope"] not in ("all", request["kind"]):
            continue
        cap = int(held["max_amount_cents"])
        if cap and int(request["amount_cents"]) > cap:
            continue
        if actor_role(db, str(held["delegator"]), {}) == required_role:
            return True, f"delegation:{held['delegator']}"
    return False, ""


def inbox_for(db: Database, person: str, as_of: str) -> dict[str, Any]:
    """Pending requests ``person`` can decide, oldest first, with ageing."""
    person = v.require_text(person, "person", 80)
    moment = _naive(v.parse_moment(as_of, "as-of time"))
    strict = sod.strict_actor_mode(db)
    rows = db.query(
        "SELECT r.* FROM approval_requests r WHERE r.status = 'pending'"
        " AND NOT EXISTS (SELECT 1 FROM approval_decisions d"
        "  WHERE d.request_id = r.id AND d.approver = ?)"
        " ORDER BY r.requested_at, r.code",
        (person,),
    )
    items: list[dict[str, Any]] = []
    buckets = {bucket: 0 for bucket in AGE_BUCKETS}
    for row in rows:
        # Delegation without a role requirement also counts: a person
        # holding a delegation for the requester pool should see work
        # routed to their delegator even when anyone may decide it.
        eligible, via = _eligible(db, person, row, moment.date(), strict)
        if not eligible:
            continue
        requested = _naive(datetime.fromisoformat(str(row["requested_at"])))
        age_hours = round((moment - requested).total_seconds() / 3600, 2)
        bucket = _bucket(age_hours)
        buckets[bucket] += 1
        items.append(
            {
                "code": row["code"],
                "kind": row["kind"],
                "entity_code": row["entity_code"],
                "requested_by": row["requested_by"],
                "amount_cents": row["amount_cents"],
                "required_approvals": row["required_approvals"],
                "required_role": row["required_role"],
                "requested_at": row["requested_at"],
                "expires_on": row["expires_on"],
                "age_hours": age_hours,
                "age_bucket": bucket,
                "via": via,
            }
        )
    return {
        "person": person,
        "as_of": as_of,
        "pending": len(items),
        "ageing": buckets,
        "items": items,
    }


def ageing_report(db: Database, as_of: str) -> dict[str, Any]:
    """All pending requests by age bucket and kind."""
    moment = _naive(v.parse_moment(as_of, "as-of time"))
    rows = db.query("SELECT kind, requested_at FROM approval_requests WHERE status = 'pending'")
    buckets = {bucket: 0 for bucket in AGE_BUCKETS}
    by_kind: dict[str, dict[str, int]] = {}
    for row in rows:
        requested = _naive(datetime.fromisoformat(str(row["requested_at"])))
        bucket = _bucket((moment - requested).total_seconds() / 3600)
        buckets[bucket] += 1
        by_kind.setdefault(str(row["kind"]), {name: 0 for name in AGE_BUCKETS})[bucket] += 1
    return {"as_of": as_of, "pending": len(rows), "ageing": buckets, "by_kind": by_kind}


def workload_by_approver(db: Database) -> list[dict[str, Any]]:
    """Decisions carried per approver, with their approval share."""
    rows = db.query(
        "SELECT approver, decision, COUNT(*) AS n FROM approval_decisions"
        " GROUP BY approver, decision ORDER BY approver"
    )
    people: dict[str, dict[str, Any]] = {}
    for row in rows:
        entry = people.setdefault(
            str(row["approver"]),
            {"approver": row["approver"], "decisions": 0, "approvals": 0, "rejections": 0},
        )
        entry["decisions"] += int(row["n"])
        entry["approvals" if row["decision"] == "approve" else "rejections"] += int(row["n"])
    result = sorted(people.values(), key=lambda entry: (-entry["decisions"], entry["approver"]))
    for entry in result:
        entry["approval_rate_bps"] = (
            entry["approvals"] * 10000 // entry["decisions"] if entry["decisions"] else 0
        )
    return result


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return round(ordered[rank - 1], 2)


def decision_latency(db: Database, kind: str | None = None) -> dict[str, Any]:
    """Hours from requested to decided: median and p90 (nearest rank)."""
    if kind is not None:
        kind = v.require_choice(kind, ("purchase", "credit", "contract", "general"), "kind")
    rows = db.query(
        "SELECT kind, requested_at, decided_at FROM approval_requests"
        " WHERE status IN ('approved', 'rejected') AND decided_at IS NOT NULL"
        " AND (? IS NULL OR kind = ?)",
        (kind, kind),
    )
    hours = [
        (
            _naive(datetime.fromisoformat(str(row["decided_at"])))
            - _naive(datetime.fromisoformat(str(row["requested_at"])))
        ).total_seconds()
        / 3600
        for row in rows
    ]
    return {
        "kind": kind or "all",
        "decided": len(hours),
        "median_hours": _percentile(hours, 0.5),
        "p90_hours": _percentile(hours, 0.9),
        "mean_hours": round(sum(hours) / len(hours), 2) if hours else None,
        "max_hours": round(max(hours), 2) if hours else None,
    }


def approval_rates(db: Database) -> dict[str, Any]:
    """Approval share by kind and by requester, in basis points."""

    def grouped(column: str) -> list[dict[str, Any]]:
        # Column names are literals chosen here, never caller input.
        rows = db.query(
            f"SELECT {column} AS label, status, COUNT(*) AS n FROM approval_requests"  # noqa: S608
            f" GROUP BY {column}, status ORDER BY {column}"
        )
        groups: dict[str, dict[str, Any]] = {}
        for row in rows:
            entry = groups.setdefault(
                str(row["label"]),
                {
                    "label": row["label"],
                    "requests": 0,
                    "approved": 0,
                    "rejected": 0,
                    "pending": 0,
                    "withdrawn": 0,
                    "expired": 0,
                },
            )
            entry["requests"] += int(row["n"])
            entry[str(row["status"])] += int(row["n"])
        result = [groups[key] for key in sorted(groups)]
        for entry in result:
            decided = entry["approved"] + entry["rejected"]
            entry["approval_rate_bps"] = entry["approved"] * 10000 // decided if decided else None
        return result

    return {"by_kind": grouped("kind"), "by_requester": grouped("requested_by")}


def bottleneck_states(db: Database, as_of: str) -> list[dict[str, Any]]:
    """Active instances per state with average wait in that state.

    Wait is measured from the last event that moved the instance into
    its current state, so a state people enter and leave quickly does
    not look like a bottleneck just because instances are old.
    """
    moment = _naive(v.parse_moment(as_of, "as-of time"))
    rows = db.query(
        "SELECT i.current_state, d.code AS definition_code,"
        " (SELECT MAX(e.created_at) FROM workflow_events e WHERE e.instance_id = i.id)"
        "  AS entered_at"
        " FROM workflow_instances i JOIN workflow_definitions d ON d.id = i.definition_id"
        " WHERE i.status = 'active'"
    )
    groups: dict[tuple[str, str], list[float]] = {}
    for row in rows:
        entered = _naive(datetime.fromisoformat(str(row["entered_at"])))
        wait = (moment - entered).total_seconds() / 3600
        key = (str(row["definition_code"]), str(row["current_state"]))
        groups.setdefault(key, []).append(wait)
    result: list[dict[str, Any]] = [
        {
            "definition_code": key[0],
            "state": key[1],
            "instances": len(waits),
            "average_wait_hours": round(sum(waits) / len(waits), 2),
            "max_wait_hours": round(max(waits), 2),
        }
        for key, waits in groups.items()
    ]
    result.sort(key=lambda entry: (-float(entry["average_wait_hours"]), str(entry["state"])))
    return result
