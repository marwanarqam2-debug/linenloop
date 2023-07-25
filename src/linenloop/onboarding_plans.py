"""Onboarding plans: a template instantiated for one customer.

Instantiating copies tasks (title, role, flags) and turns due offsets
into dates from the plan start, naming an owner per role where the
caller supplies one. From then on the plan is independent of the
template. Completion is tracked per task; the go-live readiness gate
is a separate, stricter question than percent complete -- every gate
task must be *done* (skipping a gate task is recorded, but it does
not open the gate), and required tasks must be done or explicitly
skipped. A plan can only be marked completed through that gate.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.onboarding import OWNER_ROLES, get_template, template_for_kind
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.success_common import require_open_customer, resolve_scope

PLAN_STATUSES = ("active", "on_hold", "completed", "cancelled")
TASK_STATUSES = ("pending", "done", "skipped", "blocked")
_PLAN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("on_hold", "completed", "cancelled"),
    "on_hold": ("active", "cancelled"),
    "completed": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT p.*, t.code AS template_code, cu.code AS customer_code,"
    " cu.name AS customer_name, c.code AS contract_code"
    " FROM onboarding_plans p"
    " JOIN onboarding_templates t ON t.id = p.template_id"
    " JOIN customers cu ON cu.id = p.customer_id"
    " LEFT JOIN contracts c ON c.id = p.contract_id"
)


@mutation
def instantiate_plan(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    starts_on: str,
    template_code: str | None = None,
    contract_code: str | None = None,
    target_go_live_on: str | None = None,
    owners: dict[str, str] | None = None,
) -> Row:
    """Copy a template into a live plan for a customer (or contract)."""
    code = v.require_code(code, "plan code")
    ensure_new_code(db, "onboarding_plans", code, "onboarding plan")
    customer, contract = resolve_scope(db, customer_code, contract_code)
    require_open_customer(customer)
    if contract is not None and contract["status"] == "ended":
        raise StateError(f"contract {contract_code} has ended")
    if template_code:
        template = get_template(db, template_code)
    else:
        found = template_for_kind(db, str(customer["kind"]))
        if found is None:
            raise StateError(
                f"no active onboarding template for kind {customer['kind']};"
                " name one with --template"
            )
        template = found
    if template["status"] != "active":
        raise StateError(f"template {template['code']} is {template['status']}")
    if template["customer_kind"] and template["customer_kind"] != customer["kind"]:
        raise ConflictError(
            f"template {template['code']} is for {template['customer_kind']} customers,"
            f" not {customer['kind']}"
        )
    if not template["tasks"]:
        raise StateError(f"template {template['code']} has no tasks to instantiate")
    owners = owners or {}
    for role, owner in owners.items():
        v.require_choice(role, OWNER_ROLES, "owner role")
        v.require_text(owner, f"owner for {role}", 100)
    start = v.parse_date(starts_on, "start date")
    latest_offset = max(int(task["due_offset_days"]) for task in template["tasks"])
    go_live = (
        v.parse_date(target_go_live_on, "target go-live date")
        if target_go_live_on
        else start + timedelta(days=max(latest_offset, 0))
    )
    if go_live < start:
        raise ValidationError("target go-live date must not be before the start date")
    cursor = db.execute(
        "INSERT INTO onboarding_plans"
        " (code, template_id, customer_id, contract_id, starts_on, target_go_live_on,"
        "  actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            template["id"],
            customer["id"],
            contract["id"] if contract else None,
            start.isoformat(),
            go_live.isoformat(),
            actor,
            utc_now(),
        ),
    )
    plan_id = int(cursor.lastrowid or 0)
    db.executemany(
        "INSERT INTO onboarding_tasks"
        " (plan_id, seq, title, owner_role, owner, due_on, required, gate)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                plan_id,
                task["seq"],
                task["title"],
                task["owner_role"],
                owners.get(str(task["owner_role"]), ""),
                (start + timedelta(days=int(task["due_offset_days"]))).isoformat(),
                task["required"],
                task["gate"],
            )
            for task in template["tasks"]
        ],
    )
    db.audit(
        actor,
        "onboarding.plan_start",
        "onboarding_plan",
        plan_id,
        {"code": code, "customer": customer_code, "template": template["code"]},
    )
    return get_plan(db, code)


def get_plan(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE p.code = ?", code, "onboarding plan", "plan code")
    row["tasks"] = list_plan_tasks(db, code)
    row["progress"] = _progress(row["tasks"])
    return row


def list_plans(
    db: Database, customer_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, PLAN_STATUSES)
    return db.query(
        _SELECT + " WHERE (? IS NULL OR cu.code = ?) AND (? IS NULL OR p.status = ?)"
        " ORDER BY p.starts_on, p.code LIMIT ?",
        (customer_code, customer_code, status, status, limit),
    )


def list_plan_tasks(db: Database, plan_code: str) -> list[Row]:
    plan = fetch_by_code(
        db,
        "SELECT id FROM onboarding_plans WHERE code = ?",
        plan_code,
        "onboarding plan",
        "plan code",
    )
    return db.query(
        "SELECT seq, title, owner_role, owner, due_on, required, gate, status,"
        " completed_on, completed_by, note FROM onboarding_tasks"
        " WHERE plan_id = ? ORDER BY seq",
        (plan["id"],),
    )


def _progress(tasks: list[Row]) -> dict[str, Any]:
    required = [task for task in tasks if int(task["required"])]
    settled = [task for task in required if task["status"] in ("done", "skipped")]
    return {
        "tasks": len(tasks),
        "required_tasks": len(required),
        "done": sum(1 for task in tasks if task["status"] == "done"),
        "skipped": sum(1 for task in tasks if task["status"] == "skipped"),
        "blocked": sum(1 for task in tasks if task["status"] == "blocked"),
        "pending": sum(1 for task in tasks if task["status"] == "pending"),
        "percent_complete": round(100 * len(settled) / len(required), 1) if required else 100.0,
    }


@mutation
def set_task_status(
    db: Database,
    actor: str,
    plan_code: str,
    seq: int,
    status: str,
    note: str = "",
    on: str | None = None,
) -> Row:
    """Move one plan task; done/skipped stamp who and when."""
    status = v.require_choice(status, TASK_STATUSES, "task status")
    plan = get_plan(db, plan_code)
    if plan["status"] in ("completed", "cancelled"):
        raise StateError(f"plan {plan_code} is {plan['status']}; its tasks are frozen")
    if plan["status"] == "on_hold" and status == "done":
        raise StateError(f"plan {plan_code} is on hold; resume it before completing tasks")
    task = next((t for t in plan["tasks"] if int(t["seq"]) == seq), None)
    if task is None:
        raise NotFoundError(f"plan {plan_code} has no task at seq {seq}")
    if task["status"] == status:
        raise StateError(f"task {plan_code}#{seq} is already {status}")
    if status == "skipped" and int(task["gate"]):
        # Recorded, but readiness still refuses: skipping the site
        # survey must not quietly open the go-live gate.
        note = note or "gate task skipped"
    completed_on = None
    completed_by = ""
    if status in ("done", "skipped"):
        completed_on = (v.parse_date(on, "completed date") if on else date.today()).isoformat()
        completed_by = actor
    cleaned_note = v.optional_text(note, "note", 1000)
    db.execute(
        "UPDATE onboarding_tasks SET status = ?, completed_on = ?, completed_by = ?,"
        " note = CASE WHEN ? = '' THEN note ELSE ? END WHERE plan_id = ? AND seq = ?",
        (status, completed_on, completed_by, cleaned_note, cleaned_note, plan["id"], seq),
    )
    db.audit(
        actor,
        "onboarding.task_status",
        "onboarding_plan",
        int(plan["id"]),
        {"code": plan_code, "seq": seq, "from": task["status"], "to": status},
    )
    return get_plan(db, plan_code)


@mutation
def assign_task(db: Database, actor: str, plan_code: str, seq: int, owner: str) -> Row:
    plan = get_plan(db, plan_code)
    if plan["status"] in ("completed", "cancelled"):
        raise StateError(f"plan {plan_code} is {plan['status']}; its tasks are frozen")
    cursor = db.execute(
        "UPDATE onboarding_tasks SET owner = ? WHERE plan_id = ? AND seq = ?",
        (v.require_text(owner, "owner", 100), plan["id"], v.require_int(seq, "seq", 1, 100000)),
    )
    if cursor.rowcount == 0:
        raise NotFoundError(f"plan {plan_code} has no task at seq {seq}")
    db.audit(
        actor,
        "onboarding.task_assign",
        "onboarding_plan",
        int(plan["id"]),
        {"code": plan_code, "seq": seq, "owner": owner},
    )
    return get_plan(db, plan_code)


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


@mutation
def set_plan_status(db: Database, actor: str, code: str, status: str, on: str | None = None) -> Row:
    status = v.require_choice(status, PLAN_STATUSES, "status")
    plan = get_plan(db, code)
    check_transition(str(plan["status"]), status, _PLAN_TRANSITIONS, "plan", code)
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
