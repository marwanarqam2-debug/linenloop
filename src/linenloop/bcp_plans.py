"""Business continuity plans and their dependencies.

One plan per plant/process pair that matters (wash hall, dispatch,
invoicing), each with a recovery time objective (how fast the process
must be back), a recovery point objective (how much data may be lost)
and a maximum tolerable downtime the RTO must sit inside. Dependencies
name what the plan leans on -- a utility, a supplier, another plan --
and plan-to-plan dependencies are checked for cycles, because two
plans each waiting on the other recover neither.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, optional_where
from linenloop.risk_common import optional_plant_id, optional_staff_id

BCP_STATUSES = ("draft", "active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("draft", "retired"),
    "retired": (),
}
DEPENDENCY_KINDS = ("utility", "supplier", "system", "staff", "plant", "plan", "other")
CRITICALITIES = ("critical", "important", "supporting")

_SELECT = (
    "SELECT b.*, p.code AS plant_code, s.code AS owner_code,"
    " (SELECT COUNT(*) FROM bcp_dependencies d WHERE d.plan_id = b.id) AS dependencies,"
    " (SELECT COUNT(*) FROM bcp_dependencies d WHERE d.plan_id = b.id"
    "   AND d.criticality = 'critical') AS critical_dependencies"
    " FROM bcp_plans b LEFT JOIN plants p ON p.id = b.plant_id"
    " LEFT JOIN staff s ON s.id = b.owner_staff_id"
)


def _check_objectives(rto: int, rpo: int, max_downtime: int) -> None:
    v.require_int(rto, "recovery time objective minutes", 1, 100000)
    v.require_int(rpo, "recovery point objective minutes", 0, 100000)
    v.require_int(max_downtime, "maximum tolerable downtime minutes", 0, 100000)
    if max_downtime and rto > max_downtime:
        raise ConflictError(
            f"recovery time objective {rto}m exceeds the maximum tolerable"
            f" downtime {max_downtime}m; the plan promises to recover too late"
        )


@mutation
def add_plan(
    db: Database,
    actor: str,
    code: str,
    title: str,
    process: str,
    rto_minutes: int,
    review_due_on: str,
    plant_code: str | None = None,
    owner_code: str | None = None,
    rpo_minutes: int = 0,
    max_tolerable_downtime_minutes: int = 0,
    version_label: str = "1",
    activation_criteria: str = "",
    recovery_strategy: str = "",
) -> Row:
    code = v.require_code(code, "plan code")
    _check_objectives(rto_minutes, rpo_minutes, max_tolerable_downtime_minutes)
    ensure_new_code(db, "bcp_plans", code, "continuity plan")
    cursor = db.execute(
        "INSERT INTO bcp_plans (code, title, process, plant_id, owner_staff_id,"
        " version_label, rto_minutes, rpo_minutes, max_tolerable_downtime_minutes,"
        " activation_criteria, recovery_strategy, review_due_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(title, "title"),
            v.require_text(process, "process", 120),
            optional_plant_id(db, plant_code),
            optional_staff_id(db, owner_code),
            v.require_text(version_label, "version label", 40),
            rto_minutes,
            rpo_minutes,
            max_tolerable_downtime_minutes,
            v.optional_text(activation_criteria, "activation criteria", 2000),
            v.optional_text(recovery_strategy, "recovery strategy", 2000),
            v.parse_date(review_due_on, "review due date").isoformat(),
            utc_now(),
        ),
    )
    db.audit(actor, "bcp.plan_add", "bcp_plan", int(cursor.lastrowid or 0), {"code": code})
    return get_plan(db, code)


def get_plan(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_SELECT} WHERE b.code = ?", code, "continuity plan", "plan code")


def list_plans(
    db: Database,
    status: str | None = None,
    plant_code: str | None = None,
    process: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, BCP_STATUSES)
    where, params = optional_where(
        ("b.status", status), ("p.code", plant_code), ("b.process", process)
    )
    return db.query(f"{_SELECT}{where} ORDER BY b.code LIMIT ?", (*params, limit))


@mutation
def set_plan_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, BCP_STATUSES, "status")
    plan = get_plan(db, code)
    check_transition(str(plan["status"]), status, _TRANSITIONS, "continuity plan", code)
    if status == "active" and not str(plan["recovery_strategy"]).strip():
        raise ConflictError(f"plan {code} has no recovery strategy; it cannot go active")
    db.execute("UPDATE bcp_plans SET status = ? WHERE id = ?", (status, plan["id"]))
    db.audit(actor, "bcp.plan_status", "bcp_plan", int(plan["id"]), {"code": code, "to": status})
    return get_plan(db, code)


@mutation
def review_plan(
    db: Database,
    actor: str,
    code: str,
    reviewed_on: str,
    next_review_on: str,
    version_label: str | None = None,
) -> Row:
    plan = get_plan(db, code)
    if plan["status"] == "retired":
        raise StateError(f"plan {code} is retired; it cannot be reviewed")
    reviewed = v.parse_date(reviewed_on, "reviewed date")
    next_due = v.parse_date(next_review_on, "next review date")
    if next_due <= reviewed:
        raise ConflictError("next review date must be after the review date")
    db.execute(
        "UPDATE bcp_plans SET last_reviewed_on = ?, review_due_on = ?,"
        " version_label = COALESCE(?, version_label) WHERE id = ?",
        (
            reviewed.isoformat(),
            next_due.isoformat(),
            v.require_text(version_label, "version label", 40) if version_label else None,
            plan["id"],
        ),
    )
    db.audit(actor, "bcp.plan_review", "bcp_plan", int(plan["id"]), {"code": code})
    return get_plan(db, code)


def _would_cycle(db: Database, plan_id: int, dependency_plan_id: int) -> bool:
    """True when ``dependency_plan_id`` already (transitively) leans on ``plan_id``."""
    seen: set[int] = set()
    frontier = [dependency_plan_id]
    while frontier:
        current = frontier.pop()
        if current == plan_id:
            return True
        if current in seen:
            continue
        seen.add(current)
        rows = db.query(
            "SELECT dependency_plan_id FROM bcp_dependencies"
            " WHERE plan_id = ? AND dependency_plan_id IS NOT NULL",
            (current,),
        )
        frontier.extend(int(row["dependency_plan_id"]) for row in rows)
    return False


@mutation
def add_dependency(
    db: Database,
    actor: str,
    code: str,
    plan_code: str,
    kind: str,
    name: str,
    dependency_plan_code: str | None = None,
    criticality: str = "important",
    workaround: str = "",
    recovery_minutes: int = 0,
) -> Row:
    code = v.require_code(code, "dependency code")
    plan = get_plan(db, plan_code)
    if plan["status"] == "retired":
        raise StateError(f"plan {plan_code} is retired; dependencies cannot be added")
    kind = v.require_choice(kind, DEPENDENCY_KINDS, "dependency kind")
    dependency_plan_id: int | None = None
    if dependency_plan_code:
        dependency = get_plan(db, dependency_plan_code)
        dependency_plan_id = int(dependency["id"])
        if dependency_plan_id == int(plan["id"]):
            raise ConflictError("a plan cannot depend on itself")
        if _would_cycle(db, int(plan["id"]), dependency_plan_id):
            raise ConflictError(
                f"plan {dependency_plan_code} already depends on {plan_code};"
                " the dependency would be circular"
            )
    elif kind == "plan":
        raise ConflictError("a plan dependency must name the plan it depends on")
    v.require_int(recovery_minutes, "recovery minutes", 0, 100000)
    ensure_new_code(db, "bcp_dependencies", code, "dependency")
    cursor = db.execute(
        "INSERT INTO bcp_dependencies (code, plan_id, kind, name, dependency_plan_id,"
        " criticality, workaround, recovery_minutes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            plan["id"],
            kind,
            v.require_text(name, "name"),
            dependency_plan_id,
            v.require_choice(criticality, CRITICALITIES, "criticality"),
            v.optional_text(workaround, "workaround", 1000),
            recovery_minutes,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "bcp.dependency_add",
        "bcp_dependency",
        int(cursor.lastrowid or 0),
        {"code": code, "plan": plan_code},
    )
    return get_dependency(db, code)


_DEP_SELECT = (
    "SELECT d.*, b.code AS plan_code, dp.code AS dependency_plan_code"
    " FROM bcp_dependencies d JOIN bcp_plans b ON b.id = d.plan_id"
    " LEFT JOIN bcp_plans dp ON dp.id = d.dependency_plan_id"
)


def get_dependency(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{_DEP_SELECT} WHERE d.code = ?", code, "dependency", "dependency code"
    )


def list_dependencies(
    db: Database,
    plan_code: str | None = None,
    criticality: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if criticality is not None:
        criticality = v.require_choice(criticality, CRITICALITIES, "criticality")
    where, params = optional_where(("b.code", plan_code), ("d.criticality", criticality))
    return db.query(f"{_DEP_SELECT}{where} ORDER BY d.plan_id, d.code LIMIT ?", (*params, limit))


def dependency_risks(db: Database) -> list[Row]:
    """Critical dependencies with no workaround, and single points of failure.

    A dependency name leaned on critically by several plans with no
    workaround anywhere is where one outage stops the whole business.
    """
    rows = db.query(
        "SELECT d.kind, d.name, COUNT(DISTINCT d.plan_id) AS plans,"
        " SUM(CASE WHEN d.workaround = '' THEN 1 ELSE 0 END) AS without_workaround,"
        " MAX(d.recovery_minutes) AS slowest_recovery_minutes"
        " FROM bcp_dependencies d JOIN bcp_plans b ON b.id = d.plan_id"
        " WHERE b.status = 'active' AND d.criticality = 'critical'"
        " GROUP BY d.kind, d.name"
        " HAVING without_workaround > 0 OR plans > 1"
        " ORDER BY plans DESC, d.name"
    )
    for row in rows:
        row["single_point_of_failure"] = (
            int(row["plans"]) > 1 and int(row["without_workaround"]) > 0
        )
    return rows
