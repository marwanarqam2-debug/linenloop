"""Onboarding checklists: templates with tasks, owners and due offsets.

A template is the reusable shape of a go-live -- "site survey by day
-14, par levels agreed by day -7, first delivery witnessed on day 0"
-- scoped optionally to one customer kind so a hospital checklist is
not handed to a restaurant. Tasks carry an owner *role* (the person
is named when a plan is instantiated, because templates outlive
staff), a due offset in days from the plan start, and two flags that
must not be conflated: ``required`` tasks count toward completion,
``gate`` tasks block go-live outright. A gate task is always
required; the reverse is not true.

Retiring a template stops new plans; plans already running keep the
task copies they were instantiated with, so editing a template never
rewrites a live customer's checklist.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.customers import CUSTOMER_KINDS
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    insert_coded,
    list_coded,
)

OWNER_ROLES = ("success", "operations", "plant", "billing", "customer", "driver")
TEMPLATE_STATUSES = ("active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {"active": ("retired",), "retired": ("active",)}


@mutation
def add_template(db: Database, actor: str, code: str, name: str, customer_kind: str = "") -> Row:
    code = v.require_code(code, "template code")
    ensure_new_code(db, "onboarding_templates", code, "onboarding template")
    kind = v.require_choice(customer_kind, CUSTOMER_KINDS, "customer kind") if customer_kind else ""
    insert_coded(
        db,
        actor,
        "onboarding_templates",
        "onboarding_template",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "customer_kind": kind,
            "actor": actor,
            "created_at": utc_now(),
        },
        {"code": code, "customer_kind": kind},
        action="onboarding.template_add",
    )
    return get_template(db, code)


def get_template(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT * FROM onboarding_templates WHERE code = ?",
        code,
        "onboarding template",
        "template code",
    )
    row["tasks"] = list_template_tasks(db, code)
    row["task_count"] = len(row["tasks"])
    row["gate_tasks"] = sum(1 for task in row["tasks"] if int(task["gate"]))
    return row


def list_templates(
    db: Database, status: str | None = None, customer_kind: str | None = None, limit: int = 500
) -> list[Row]:
    if customer_kind is not None:
        customer_kind = v.require_choice(customer_kind, CUSTOMER_KINDS, "customer kind")
    status = v.check_listing(limit, status, TEMPLATE_STATUSES)
    return list_coded(
        db, "onboarding_templates", limit, ("status", status), ("customer_kind", customer_kind)
    )


@mutation
def set_template_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, TEMPLATE_STATUSES, "status")
    template = get_template(db, code)
    check_transition(str(template["status"]), status, _TRANSITIONS, "template", code)
    if status == "active" and not template["tasks"]:
        raise StateError(f"template {code} has no tasks; add tasks before activating it")
    db.execute("UPDATE onboarding_templates SET status = ? WHERE id = ?", (status, template["id"]))
    db.audit(
        actor,
        "onboarding.template_status",
        "onboarding_template",
        int(template["id"]),
        {"code": code, "from": template["status"], "to": status},
    )
    return get_template(db, code)


@mutation
def add_template_task(
    db: Database,
    actor: str,
    template_code: str,
    seq: int,
    title: str,
    owner_role: str = "success",
    due_offset_days: int = 0,
    required: bool = True,
    gate: bool = False,
) -> Row:
    """Add one task at an explicit sequence number; duplicates refused.

    Sequence is caller-supplied, not append-only, so a task can be
    inserted between existing ones (seq 15 between 10 and 20) without
    renumbering a template other plans were copied from.
    """
    template = get_template(db, template_code)
    if template["status"] != "active":
        raise StateError(f"template {template_code} is {template['status']}")
    v.require_int(seq, "seq", 1, 100000)
    v.require_int(due_offset_days, "due offset days", -365, 730)
    owner_role = v.require_choice(owner_role, OWNER_ROLES, "owner role")
    if db.query_one(
        "SELECT id FROM onboarding_template_tasks WHERE template_id = ? AND seq = ?",
        (template["id"], seq),
    ):
        raise ConflictError(f"template {template_code} already has a task at seq {seq}")
    cursor = db.execute(
        "INSERT INTO onboarding_template_tasks"
        " (template_id, seq, title, owner_role, due_offset_days, required, gate)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            template["id"],
            seq,
            v.require_text(title, "title", 300),
            owner_role,
            due_offset_days,
            1 if (required or gate) else 0,
            1 if gate else 0,
        ),
    )
    db.audit(
        actor,
        "onboarding.template_task_add",
        "onboarding_template",
        int(template["id"]),
        {"code": template_code, "seq": seq, "gate": gate},
    )
    row = db.query_one("SELECT * FROM onboarding_template_tasks WHERE id = ?", (cursor.lastrowid,))
    if row is None:  # pragma: no cover - the row was just inserted
        raise NotFoundError(f"no such template task: {template_code}#{seq}")
    return {**row, "template_code": template_code}


def list_template_tasks(db: Database, template_code: str) -> list[Row]:
    template = fetch_by_code(
        db,
        "SELECT id FROM onboarding_templates WHERE code = ?",
        template_code,
        "onboarding template",
        "template code",
    )
    return db.query(
        "SELECT seq, title, owner_role, due_offset_days, required, gate"
        " FROM onboarding_template_tasks WHERE template_id = ? ORDER BY seq",
        (template["id"],),
    )


@mutation
def remove_template_task(db: Database, actor: str, template_code: str, seq: int) -> Row:
    template = get_template(db, template_code)
    if template["status"] != "active":
        raise StateError(f"template {template_code} is {template['status']}")
    cursor = db.execute(
        "DELETE FROM onboarding_template_tasks WHERE template_id = ? AND seq = ?",
        (template["id"], v.require_int(seq, "seq", 1, 100000)),
    )
    if cursor.rowcount == 0:
        raise NotFoundError(f"template {template_code} has no task at seq {seq}")
    db.audit(
        actor,
        "onboarding.template_task_remove",
        "onboarding_template",
        int(template["id"]),
        {"code": template_code, "seq": seq},
    )
    return get_template(db, template_code)


def template_for_kind(db: Database, customer_kind: str) -> Row | None:
    """The active template for a kind, else the unscoped default.

    A kind-specific template wins over the generic one; ambiguity
    (two active templates for one kind) is reported, not guessed at.
    """
    kind = v.require_choice(customer_kind, CUSTOMER_KINDS, "customer kind")
    rows = db.query(
        "SELECT code, customer_kind FROM onboarding_templates"
        " WHERE status = 'active' AND customer_kind IN (?, '') ORDER BY code",
        (kind,),
    )
    specific = [row for row in rows if row["customer_kind"] == kind]
    chosen = specific or rows
    if not chosen:
        return None
    if len(chosen) > 1:
        codes = ", ".join(str(row["code"]) for row in chosen)
        raise ConflictError(f"multiple active onboarding templates apply to {kind}: {codes}")
    return get_template(db, str(chosen[0]["code"]))
