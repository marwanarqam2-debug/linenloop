"""Dunning automation depth: escalation policies and recorded runs.

The original dunning ladder is one fixed schedule for everybody.
Policies make the ladder a declared, inspectable object -- steps
with day thresholds, actions, waits and any fee the step carries --
and a run applies one policy to every overdue invoice, recording
what it did and what it skipped and why. Skips are data: an invoice
under an active promise is not chased, an invoice already at or
past the step is not re-chased, and both facts appear in the run.
Each created item also writes the legacy ``dunning_events`` row, so
the older history view and the fixed ladder stay consistent with
policy runs instead of double-chasing.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.finance2_common import require_cents
from linenloop.records import ensure_new_code, fetch_by_code, list_select

# Actions in escalation order; a later step may not de-escalate.
DUNNING_ACTIONS = ("reminder", "second_notice", "final_notice", "hold", "collections")
POLICY_STATUSES = ("active", "retired")
_SELECT = "SELECT * FROM dunning_policies"

Step = tuple[int, str, int, int]  # min days overdue, action, wait days, fee cents


def parse_steps(text: str) -> list[Step]:
    """Parse ``days:action:wait[:fee_cents],...`` step declarations."""
    steps: list[Step] = []
    for part in text.split(","):
        fields = part.strip().split(":")
        if len(fields) not in (3, 4):
            raise ValidationError(f"dunning steps look like DAYS:ACTION:WAIT[:FEE_CENTS]: {part!r}")
        try:
            days, wait = int(fields[0]), int(fields[2])
            fee = int(fields[3]) if len(fields) == 4 else 0
        except ValueError:
            raise ValidationError(f"dunning step numbers must be integers: {part!r}") from None
        steps.append((days, fields[1].strip(), wait, fee))
    return steps


def _validate_steps(steps: list[Step]) -> list[Step]:
    if not steps:
        raise ValidationError("a dunning policy needs at least one step")
    if len(steps) > 12:
        raise ValidationError("a dunning policy has at most twelve steps")
    previous_days = 0
    previous_rank = -1
    for days, action, wait, fee in steps:
        v.require_int(days, "step days overdue", 1, 3650)
        v.require_int(wait, "step wait days", 1, 365)
        require_cents(fee, "step fee", minimum=0)
        action = v.require_choice(action, DUNNING_ACTIONS, "step action")
        if days <= previous_days:
            raise ValidationError("step day thresholds must strictly increase")
        rank = DUNNING_ACTIONS.index(action)
        if rank < previous_rank:
            raise ValidationError("step actions must not de-escalate")
        previous_days, previous_rank = days, rank
    return [
        (days, v.require_choice(action, DUNNING_ACTIONS, "step action"), wait, fee)
        for days, action, wait, fee in steps
    ]


@mutation
def create_policy(db: Database, actor: str, code: str, name: str, steps: list[Step]) -> Row:
    code = v.require_code(code)
    checked = _validate_steps(steps)
    ensure_new_code(db, "dunning_policies", code, "dunning policy")
    cursor = db.execute(
        "INSERT INTO dunning_policies (code, name, created_by, created_at) VALUES (?, ?, ?, ?)",
        (code, v.require_text(name, "name"), actor, utc_now()),
    )
    policy_id = int(cursor.lastrowid or 0)
    for step_no, (days, action, wait, fee) in enumerate(checked, start=1):
        db.execute(
            "INSERT INTO dunning_policy_steps (policy_id, step_no, min_days_overdue,"
            " action, wait_days, fee_cents) VALUES (?, ?, ?, ?, ?, ?)",
            (policy_id, step_no, days, action, wait, fee),
        )
    db.audit(
        actor,
        "dunning_policy.create",
        "dunning_policy",
        policy_id,
        {"code": code, "steps": len(checked)},
    )
    return get_policy(db, code)


def get_policy(db: Database, code: str) -> Row:
    policy = fetch_by_code(db, _SELECT + " WHERE code = ?", code, "dunning policy")
    policy["steps"] = db.query(
        "SELECT step_no, min_days_overdue, action, wait_days, fee_cents"
        " FROM dunning_policy_steps WHERE policy_id = ? ORDER BY step_no",
        (policy["id"],),
    )
    return policy


def list_policies(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    checked = v.check_listing(limit, status, POLICY_STATUSES)
    rows = list_select(db, _SELECT, "code", limit, ("status", checked))
    return [get_policy(db, str(row["code"])) for row in rows]


@mutation
def retire_policy(db: Database, actor: str, code: str) -> Row:
    policy = get_policy(db, code)
    if policy["status"] != "active":
        raise StateError(f"dunning policy {code} is already {policy['status']}")
    db.execute("UPDATE dunning_policies SET status = 'retired' WHERE id = ?", (policy["id"],))
    db.audit(
        actor,
        "dunning_policy.retire",
        "dunning_policy",
        int(policy["id"]),
        {"code": code},
    )
    return get_policy(db, code)


def _step_for(steps: list[Row], days_overdue: int) -> Row | None:
    current: Row | None = None
    for step in steps:
        if days_overdue >= int(step["min_days_overdue"]):
            current = step
    return current
