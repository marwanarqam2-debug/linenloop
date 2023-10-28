"""Configuration as code: versioned export, diff and plan.

Tenant configuration, feature flags and rate cards as one JSON
document an operator can keep in version control, review as a diff,
and apply to another database. The workflow is deliberately
terraform-shaped: ``export`` snapshots what is, ``plan`` diffs a
document against what is and persists the change set, ``apply``
(in :mod:`linenloop.config_apply`) executes a plan only if the
database still matches the base the plan was made against.

Structural problems (unknown keys, wrong types, oversized lists)
refuse the document outright. Semantic problems -- a retired flag
asked back to life, lines changed on an active rate card, a tenant
that does not exist -- become *conflict* items in the plan, so one
plan shows every problem instead of failing on the first.
Identity fields (flag/card names) are immutable through config:
renaming is a new flag or card, as it is everywhere else.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.config_diff import diff_config
from linenloop.config_document import (
    CONFIG_FORMAT,
    CONFIG_VERSION,
    validate_config_document,
)
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.platform_common import (
    canonical_json,
    document_sha256,
    parse_json_object,
    read_bounded_text,
)
from linenloop.rate_cards import list_card_lines, list_cards
from linenloop.records import fetch_by_code, list_coded
from linenloop.tenancy import get_tenant
from linenloop.tenancy_flags import list_flags

PLAN_ACTIONS = ("create", "update", "delete", "noop", "conflict")


def build_config_document(db: Database, tenant_code: str | None = None) -> dict[str, Any]:
    """The current configuration as a document. Reads only.

    With a tenant named, config values and flag overrides are
    scoped to global-plus-that-tenant; without one, every scope is
    exported. Rate cards are not tenant-scoped and always travel.
    """
    tenant_id: int | None = None
    if tenant_code is not None:
        tenant_id = int(get_tenant(db, tenant_code)["id"])
    config_rows = db.query(
        "SELECT c.config_key, c.value_text, c.tenant_id, t.code AS tenant_code"
        " FROM tenant_config_values c LEFT JOIN tenants t ON t.id = c.tenant_id"
        " WHERE (? IS NULL OR c.tenant_id IN (0, ?))"
        " ORDER BY c.config_key, c.tenant_id",
        (tenant_id, tenant_id),
    )
    config = [
        {
            "key": row["config_key"],
            "scope": "global" if row["tenant_id"] == 0 else row["tenant_code"],
            "value": row["value_text"],
        }
        for row in config_rows
    ]
    override_rows = db.query(
        "SELECT f.code AS flag_code, t.code AS tenant_code, o.state"
        " FROM tenant_flag_overrides o"
        " JOIN feature_flags f ON f.id = o.flag_id"
        " JOIN tenants t ON t.id = o.tenant_id"
        " WHERE (? IS NULL OR o.tenant_id = ?) ORDER BY f.code, t.code",
        (tenant_id, tenant_id),
    )
    overrides: dict[str, dict[str, str]] = {}
    for row in override_rows:
        overrides.setdefault(str(row["flag_code"]), {})[str(row["tenant_code"])] = str(row["state"])
    flags = [
        {
            "code": flag["code"],
            "name": flag["name"],
            "description": flag["description"],
            "base_enabled": bool(flag["base_enabled"]),
            "rollout_percent": int(flag["rollout_percent"]),
            "status": flag["status"],
            "overrides": overrides.get(str(flag["code"]), {}),
        }
        for flag in list_flags(db, limit=10000)
    ]
    cards = []
    for card in list_cards(db, limit=10000):
        lines = [
            {
                "item": line["item_code"],
                "min_quantity": int(line["min_quantity"]),
                "rental_cents": int(line["rental_cents"]),
            }
            for line in list_card_lines(db, str(card["code"]))
        ]
        cards.append(
            {"code": card["code"], "name": card["name"], "status": card["status"], "lines": lines}
        )
    return {
        "format": CONFIG_FORMAT,
        "version": CONFIG_VERSION,
        "tenant": tenant_code,
        "prune": False,
        "config": config,
        "flags": flags,
        "rate_cards": cards,
    }


def _next_code(db: Database, table: str, prefix: str) -> str:
    row = db.query_one(f"SELECT COUNT(*) AS n FROM {table}")  # noqa: S608
    number = int(row["n"]) + 1 if row else 1
    sql = f"SELECT id FROM {table} WHERE code = ?"  # noqa: S608
    while db.query_one(sql, (f"{prefix}-{number:04d}",)):
        number += 1
    return f"{prefix}-{number:04d}"


@mutation
def export_config(db: Database, actor: str, tenant_code: str | None = None) -> dict[str, Any]:
    """Snapshot current configuration as a persisted export."""
    document = build_config_document(db, tenant_code)
    code = _next_code(db, "config_exports", "CFG")
    cursor = db.execute(
        "INSERT INTO config_exports (code, tenant_code, format_version, document,"
        " document_sha256, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            tenant_code or "",
            CONFIG_VERSION,
            canonical_json(document),
            document_sha256(document),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "config.export",
        "config_export",
        int(cursor.lastrowid or 0),
        {"code": code, "tenant": tenant_code or ""},
    )
    return {"code": code, **document}


@mutation
def plan_config(db: Database, actor: str, document: dict[str, Any]) -> dict[str, Any]:
    """Diff a document and persist the change set for later apply."""
    cleaned = validate_config_document(document)
    current = build_config_document(db, cleaned["tenant"])
    current["prune"] = cleaned["prune"]
    items = diff_config(db, cleaned, current)
    summary = {action: 0 for action in PLAN_ACTIONS}
    for item in items:
        summary[item["action"]] += 1
    code = _next_code(db, "config_change_sets", "PLAN")
    cursor = db.execute(
        "INSERT INTO config_change_sets (code, tenant_code, document,"
        " document_sha256, base_sha256, status, summary, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, 'planned', ?, ?, ?)",
        (
            code,
            cleaned["tenant"] or "",
            canonical_json(cleaned),
            document_sha256(cleaned),
            document_sha256(current),
            canonical_json(summary),
            actor,
            utc_now(),
        ),
    )
    change_set_id = int(cursor.lastrowid or 0)
    for item in items:
        db.execute(
            "INSERT INTO config_change_items (change_set_id, section, entity_key,"
            " action, before_value, after_value, reason) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                change_set_id,
                item["section"],
                item["entity_key"],
                item["action"],
                item["before_value"],
                item["after_value"],
                item["reason"],
            ),
        )
    db.audit(actor, "config.plan", "config_change_set", change_set_id, {"code": code, **summary})
    return get_change_set(db, code)


@mutation
def plan_config_file(
    db: Database, actor: str, path: str, base_dir: str | None = None
) -> dict[str, Any]:
    text = read_bounded_text(path, "config document", base_dir)
    return plan_config(db, actor, parse_json_object(text, "config document"))


def get_change_set(db: Database, code: str) -> dict[str, Any]:
    row = fetch_by_code(
        db,
        "SELECT * FROM config_change_sets WHERE code = ?",
        code,
        "config change set",
        "plan code",
    )
    items = db.query(
        "SELECT section, entity_key, action, before_value, after_value, reason"
        " FROM config_change_items WHERE change_set_id = ?"
        " ORDER BY section, entity_key",
        (row["id"],),
    )
    return {
        "code": row["code"],
        "tenant_code": row["tenant_code"],
        "status": row["status"],
        "document_sha256": row["document_sha256"],
        "base_sha256": row["base_sha256"],
        "summary": json.loads(str(row["summary"])),
        "items": items,
        "actor": row["actor"],
        "created_at": row["created_at"],
        "applied_at": row["applied_at"],
        "applied_by": row["applied_by"],
    }


def list_change_sets(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, ("planned", "applied", "conflicted", "rejected"))
    return list_coded(db, "config_change_sets", limit, ("status", status))
