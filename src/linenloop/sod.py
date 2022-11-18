"""Segregation of duties: one person, one side of a transaction.

A SoD rule pairs two audit actions for an approval kind -- creating a
purchase order versus approving it, assessing credit versus applying
the limit, requesting an approval versus deciding it. ``check_sod``
asks whether this actor already performed the conflicting side for
this entity, scanning both the audit log and the approval decisions
table (a decision recorded before this layer existed still counts).

Enforcement is governed by the strict-actor mode setting, which
defaults to on: in strict mode a ``block`` rule raises, a ``warn``
rule is returned as a warning; with strict mode off everything is a
warning. The switch exists for small teams where one person genuinely
covers two desks -- turning it off is itself audited.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.workflows import ENTITY_KINDS

SOD_KINDS = (*ENTITY_KINDS, "all")
SEVERITIES = ("block", "warn")
RULE_STATUSES = ("active", "retired")
STRICT_KEY = "strict_actor_mode"

# Which table/audit entity a kind's code resolves through. The audit
# entity names match the entity strings the domain modules already use.
_ENTITY_TABLES = {
    "purchase": ("purchase_orders", "purchase_order"),
    "credit": ("credit_assessments", "credit_assessment"),
    "contract": ("contract_renewals", "contract_renewal"),
    "general": ("approval_requests", "approval_request"),
}


@mutation
def add_sod_rule(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    action_a: str,
    action_b: str,
    severity: str = "block",
) -> Row:
    code = v.require_code(code, "SoD rule code")
    kind = v.require_choice(kind, SOD_KINDS, "approval kind")
    action_a = v.require_text(action_a, "first action", 80)
    action_b = v.require_text(action_b, "second action", 80)
    if action_a == action_b:
        raise ValidationError("a SoD rule must pair two different actions")
    severity = v.require_choice(severity, SEVERITIES, "severity")
    ensure_new_code(db, "sod_rules", code, "SoD rule")
    duplicate = db.query_one(
        "SELECT code FROM sod_rules WHERE kind = ? AND status = 'active'"
        " AND ((action_a = ? AND action_b = ?) OR (action_a = ? AND action_b = ?))",
        (kind, action_a, action_b, action_b, action_a),
    )
    if duplicate:
        raise StateError(f"an active {kind} SoD rule already pairs these actions")
    cursor = db.execute(
        "INSERT INTO sod_rules (code, kind, action_a, action_b, severity, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, 'active', ?)",
        (code, kind, action_a, action_b, severity, utc_now()),
    )
    db.audit(
        actor,
        "sod.rule_add",
        "sod_rule",
        int(cursor.lastrowid or 0),
        {"code": code, "kind": kind, "actions": [action_a, action_b]},
    )
    return get_sod_rule(db, code)


def get_sod_rule(db: Database, code: str) -> Row:
    return fetch_by_code(db, "SELECT * FROM sod_rules WHERE code = ?", code, "SoD rule")


def list_sod_rules(
    db: Database, kind: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    if kind is not None:
        kind = v.require_choice(kind, SOD_KINDS, "approval kind")
    status = v.check_listing(limit, status, RULE_STATUSES)
    return db.query(
        "SELECT * FROM sod_rules WHERE (? IS NULL OR kind = ?)"
        " AND (? IS NULL OR status = ?) ORDER BY kind, code LIMIT ?",
        (kind, kind, status, status, limit),
    )


@mutation
def retire_sod_rule(db: Database, actor: str, code: str) -> Row:
    rule = get_sod_rule(db, code)
    if rule["status"] == "retired":
        raise StateError(f"SoD rule {code} is already retired")
    db.execute("UPDATE sod_rules SET status = 'retired' WHERE id = ?", (rule["id"],))
    db.audit(actor, "sod.rule_retire", "sod_rule", int(rule["id"]), {"code": code})
    return get_sod_rule(db, code)


def get_setting(db: Database, key: str, default: str = "") -> str:
    row = db.query_one("SELECT value FROM app_settings WHERE key = ?", (key,))
    return str(row["value"]) if row else default


@mutation
def set_setting(db: Database, actor: str, key: str, value: str) -> Row:
    key = v.require_code(key, "setting key")
    value = v.optional_text(value, "setting value", 200)
    db.execute(
        "INSERT INTO app_settings (key, value, updated_by, updated_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value,"
        " updated_by = excluded.updated_by, updated_at = excluded.updated_at",
        (key, value, actor, utc_now()),
    )
    db.audit(actor, "settings.set", "app_setting", None, {"key": key, "value": value})
    return {"key": key, "value": value, "updated_by": actor}


def strict_actor_mode(db: Database) -> bool:
    """Strict mode defaults on; only an explicit '0' turns it off."""
    return get_setting(db, STRICT_KEY, "1") != "0"


@mutation
def set_strict_actor_mode(db: Database, actor: str, enabled: bool) -> Row:
    result = set_setting(db, actor, STRICT_KEY, "1" if enabled else "0")
    return {**result, "strict_actor_mode": enabled}


def _entity_id(db: Database, kind: str, entity_code: str) -> int | None:
    table = _ENTITY_TABLES.get(kind, ("", ""))[0]
    if not table:
        return None
    # Table names come from the closed mapping above, never from input.
    row = db.query_one(f"SELECT id FROM {table} WHERE code = ?", (entity_code,))  # noqa: S608
    return int(row["id"]) if row else None


def _audit_hits(db: Database, actor: str, kind: str, entity_code: str, action: str) -> list[Row]:
    """Audit rows where actor performed action against this entity."""
    entity_id = _entity_id(db, kind, entity_code)
    audit_entity = _ENTITY_TABLES.get(kind, ("", ""))[1]
    rows = db.query(
        "SELECT id, action, entity, entity_id, detail, created_at FROM audit_log"
        " WHERE actor = ? AND action = ? ORDER BY id",
        (actor, action),
    )
    hits: list[Row] = []
    for row in rows:
        detail = json.loads(str(row["detail"] or "{}"))
        # Approval audit rows carry both the request code and the
        # entity code; either naming this entity counts as a hit.
        detail_codes = {str(detail.get("code") or ""), str(detail.get("entity") or "")}
        if (
            entity_id is not None
            and row["entity"] == audit_entity
            and row["entity_id"] is not None
            and int(row["entity_id"]) == entity_id
        ):
            hits.append(row)
            continue
        if entity_code in detail_codes:
            hits.append(row)
    return hits


def _decision_hits(db: Database, actor: str, kind: str, entity_code: str) -> list[Row]:
    """Approval decisions by actor on requests for this entity."""
    return db.query(
        "SELECT d.id, d.decision, d.decided_at, r.code AS request_code"
        " FROM approval_decisions d JOIN approval_requests r ON r.id = d.request_id"
        " WHERE d.approver = ? AND r.kind = ? AND r.entity_code = ? ORDER BY d.id",
        (actor, kind, entity_code),
    )


def check_sod(
    db: Database, actor: str, kind: str, entity_code: str, action: str
) -> list[dict[str, Any]]:
    """Conflicts if ``actor`` now performs ``action`` on this entity.

    One entry per active rule whose other side the actor already
    performed. Empty means clear.
    """
    kind = v.require_choice(kind, ENTITY_KINDS, "approval kind")
    entity_code = v.require_code(entity_code, "entity code")
    action = v.require_text(action, "action", 80)
    rules = db.query(
        "SELECT * FROM sod_rules WHERE status = 'active' AND kind IN (?, 'all')"
        " AND (action_a = ? OR action_b = ?) ORDER BY code",
        (kind, action, action),
    )
    conflicts: list[dict[str, Any]] = []
    for rule in rules:
        other = str(rule["action_b"] if rule["action_a"] == action else rule["action_a"])
        hits = _audit_hits(db, actor, kind, entity_code, other)
        sources = ["audit_log"] if hits else []
        if other == "approval.decide":
            decisions = _decision_hits(db, actor, kind, entity_code)
            if decisions:
                sources.append("approval_decisions")
                hits = hits or decisions
        if hits:
            conflicts.append(
                {
                    "rule_code": rule["code"],
                    "kind": kind,
                    "entity_code": entity_code,
                    "actor": actor,
                    "action": action,
                    "conflicting_action": other,
                    "severity": rule["severity"],
                    "sources": sources,
                    "evidence": len(hits),
                }
            )
    return conflicts


def require_sod_clear(
    db: Database, actor: str, kind: str, entity_code: str, action: str
) -> list[dict[str, Any]]:
    """Enforce SoD: raise in strict mode on block rules, else warn.

    Returns the warning list (possibly empty) when the act may proceed.
    """
    conflicts = check_sod(db, actor, kind, entity_code, action)
    if not conflicts:
        return []
    blocking = [c for c in conflicts if c["severity"] == "block"]
    if blocking and strict_actor_mode(db):
        first = blocking[0]
        raise StateError(
            f"segregation of duties: {actor} already performed"
            f" {first['conflicting_action']} for {entity_code};"
            f" {action} needs a different person (rule {first['rule_code']})"
        )
    return conflicts


def sod_violations(db: Database, period_start: str, period_end: str) -> list[dict[str, Any]]:
    """Rule pairs the same actor performed on one entity in a period.

    Scans audit rows in the period for rule actions, then looks for
    the counterpart by the same actor on the same entity (any date:
    the first side may predate the period, the breach is completing
    the pair inside it).
    """
    start, end = v.parse_period(period_start, period_end)
    rules = db.query("SELECT * FROM sod_rules WHERE status = 'active' ORDER BY code")
    violations: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for rule in rules:
        for action, other in (
            (str(rule["action_a"]), str(rule["action_b"])),
            (str(rule["action_b"]), str(rule["action_a"])),
        ):
            rows = db.query(
                "SELECT actor, entity, entity_id, detail, created_at FROM audit_log"
                " WHERE action = ? AND substr(created_at, 1, 10) BETWEEN ? AND ?"
                " ORDER BY id",
                (action, start.isoformat(), end.isoformat()),
            )
            for row in rows:
                detail = json.loads(str(row["detail"] or "{}"))
                entity_code = str(detail.get("code") or detail.get("entity") or "")
                if not entity_code and row["entity_id"] is not None:
                    entity_code = f"{row['entity']}#{row['entity_id']}"
                key = (str(rule["code"]), str(row["actor"]), entity_code)
                if key in seen:
                    continue
                counterpart = db.query_one(
                    "SELECT id FROM audit_log WHERE actor = ? AND action = ?"
                    " AND entity = ? AND entity_id IS ? LIMIT 1",
                    (row["actor"], other, row["entity"], row["entity_id"]),
                )
                if counterpart is None and entity_code:
                    # Fall back to the detail code when entity ids differ
                    # (approval.request vs approval.decide share a request
                    # row, but purchase create/approve share the order).
                    kinds = [str(rule["kind"])] if rule["kind"] != "all" else list(ENTITY_KINDS)
                    for kind in kinds:
                        if _audit_hits(db, str(row["actor"]), kind, entity_code, other):
                            counterpart = {"id": 0}
                            break
                if counterpart is not None:
                    seen.add(key)
                    violations.append(
                        {
                            "rule_code": rule["code"],
                            "kind": rule["kind"],
                            "actor": row["actor"],
                            "entity_code": entity_code,
                            "actions": sorted([action, other]),
                            "severity": rule["severity"],
                            "completed_on": str(row["created_at"])[:10],
                        }
                    )
    violations.sort(key=lambda item: (item["completed_on"], item["rule_code"], item["actor"]))
    return violations


# The pairs the business already enforces piecemeal, stated once here.
DEFAULT_SOD_RULES: tuple[dict[str, str], ...] = (
    {
        "code": "SOD-PUR-CREATE-APPROVE",
        "kind": "purchase",
        "action_a": "purchase_order.create",
        "action_b": "purchase_order.approve",
    },
    {
        "code": "SOD-CRD-ASSESS-APPLY",
        "kind": "credit",
        "action_a": "credit.assess",
        "action_b": "credit.apply_limit",
    },
    {
        "code": "SOD-CON-PROPOSE-DECIDE",
        "kind": "contract",
        "action_a": "contract.renewal_propose",
        "action_b": "contract.renewal_decide",
    },
    {
        "code": "SOD-REQ-DECIDE",
        "kind": "all",
        "action_a": "approval.request",
        "action_b": "approval.decide",
    },
)


@mutation
def seed_default_sod_rules(db: Database, actor: str) -> dict[str, Any]:
    created: list[str] = []
    skipped: list[str] = []
    for spec in DEFAULT_SOD_RULES:
        if db.query_one("SELECT code FROM sod_rules WHERE code = ?", (spec["code"],)):
            skipped.append(spec["code"])
            continue
        add_sod_rule(db, actor, spec["code"], spec["kind"], spec["action_a"], spec["action_b"])
        created.append(spec["code"])
    return {"created": created, "skipped": skipped}
