"""Onboarding plan lifecycle: readiness gate, status, overdue reports."""

from __future__ import annotations

from datetime import date
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.onboarding_plans import PLAN_STATUSES, PLAN_TRANSITIONS, get_plan
from linenloop.records import check_transition


def readiness(db: Database, plan_code: str, as_of: str | None = None) -> dict[str, Any]:
    """Go-live gate: gate tasks done, required tasks settled, none blocked."""
    plan = get_plan(db, plan_code)
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    blockers: list[dict[str, Any]] = []
    for task in plan["tasks"]:
        reason = ""
        if int(task["gate"]) and task["status"] != "done":
            reason = f"gate task is {task['status']}"
        elif int(task["required"]) and task["status"] in ("pending", "blocked"):
            reason = f"required task is {task['status']}"
        if reason:
            blockers.append(
                {
                    "seq": task["seq"],
                    "title": task["title"],
                    "owner_role": task["owner_role"],
                    "owner": task["owner"],
                    "due_on": task["due_on"],
                    "gate": bool(int(task["gate"])),
                    "reason": reason,
                    "days_overdue": max(0, (day - date.fromisoformat(str(task["due_on"]))).days),
                }
            )
    return {
        "plan_code": plan_code,
        "customer_code": plan["customer_code"],
        "contract_code": plan["contract_code"],
        "status": plan["status"],
        "target_go_live_on": plan["target_go_live_on"],
        "as_of": day.isoformat(),
        "ready": not blockers and plan["status"] in ("active", "completed"),
        "blockers": blockers,
        "progress": plan["progress"],
    }


def overdue_tasks(db: Database, as_of: str | None = None, limit: int = 500) -> list[Row]:
    """Open tasks past due on live plans, with an escalation level.

    Escalation is by age, not by who shouts loudest: 1-3 days stays
    with the owner, 4-7 goes to the owner's manager, beyond a week it
    is an executive conversation -- and a gate task escalates one
    level sooner because go-live is what slips.
    """
    v.require_int(limit, "limit", 1, 10000)
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    rows = db.query(
        "SELECT p.code AS plan_code, cu.code AS customer_code, c.code AS contract_code,"
        " t.seq, t.title, t.owner_role, t.owner, t.due_on, t.required, t.gate, t.status,"
        " p.target_go_live_on"
        " FROM onboarding_tasks t JOIN onboarding_plans p ON p.id = t.plan_id"
        " JOIN customers cu ON cu.id = p.customer_id"
        " LEFT JOIN contracts c ON c.id = p.contract_id"
        " WHERE p.status = 'active' AND t.status IN ('pending', 'blocked') AND t.due_on < ?"
        " ORDER BY t.due_on, p.code, t.seq LIMIT ?",
        (day.isoformat(), limit),
    )
    for row in rows:
        days = (day - date.fromisoformat(str(row["due_on"]))).days
        row["days_overdue"] = days
        level = 1 if days <= 3 else 2 if days <= 7 else 3
        if int(row["gate"]) and level < 3:
            level += 1
        row["escalation"] = ("owner", "manager", "executive")[level - 1]
    return rows


def plan_summary(db: Database, as_of: str | None = None) -> dict[str, Any]:
    """Fleet view: plans by status, overdue and blocked task counts."""
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    by_status = {
        str(row["status"]): int(row["n"])
        for row in db.query("SELECT status, COUNT(*) AS n FROM onboarding_plans GROUP BY status")
    }
    row = db.query_one(
        "SELECT"
        " SUM(CASE WHEN t.status IN ('pending', 'blocked') AND t.due_on < ?"
        "      THEN 1 ELSE 0 END) AS overdue_tasks,"
        " SUM(CASE WHEN t.status = 'blocked' THEN 1 ELSE 0 END) AS blocked_tasks,"
        " SUM(CASE WHEN t.gate = 1 AND t.status IN ('pending', 'blocked')"
        "      AND t.due_on < ? THEN 1 ELSE 0 END) AS overdue_gate_tasks"
        " FROM onboarding_tasks t JOIN onboarding_plans p ON p.id = t.plan_id"
        " WHERE p.status = 'active'",
        (day.isoformat(), day.isoformat()),
    )
    return {
        "as_of": day.isoformat(),
        "plans_by_status": by_status,
        "active_plans": by_status.get("active", 0),
        "overdue_tasks": int(row["overdue_tasks"] or 0) if row else 0,
        "blocked_tasks": int(row["blocked_tasks"] or 0) if row else 0,
        "overdue_gate_tasks": int(row["overdue_gate_tasks"] or 0) if row else 0,
    }


@mutation
def set_plan_status(db: Database, actor: str, code: str, status: str, on: str | None = None) -> Row:
    status = v.require_choice(status, PLAN_STATUSES, "status")
    plan = get_plan(db, code)
    check_transition(str(plan["status"]), status, PLAN_TRANSITIONS, "plan", code)
    completed_on = None
    if status == "completed":
        gate = readiness(db, code, on)
        if gate["blockers"]:
            first = gate["blockers"][0]
            raise StateError(
                f"plan {code} is not go-live ready: {len(gate['blockers'])} blocker(s),"
                f" first is seq {first['seq']} ({first['reason']})"
            )
        completed_on = (v.parse_date(on, "completed date") if on else date.today()).isoformat()
    db.execute(
        "UPDATE onboarding_plans SET status = ?, completed_on = ? WHERE id = ?",
        (status, completed_on, plan["id"]),
    )
    db.audit(
        actor,
        "onboarding.plan_status",
        "onboarding_plan",
        int(plan["id"]),
        {"code": code, "from": plan["status"], "to": status},
    )
    return get_plan(db, code)
