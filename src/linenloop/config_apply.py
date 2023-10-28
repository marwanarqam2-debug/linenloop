"""Applying a config plan, with optimistic conflict detection.

A plan is only valid against the base it was diffed from. Apply
re-exports the current configuration and compares its hash with
the plan's ``base_sha256``; any drift -- another apply, a manual
``tenant-config set``, a flag retired by hand -- marks the change
set ``conflicted`` and refuses, rather than applying a diff whose
"before" no longer exists. The remedy is a fresh plan, whose diff
shows what changed in the meantime.

Execution goes through the domain functions (config set/unset,
flag add/update/retire/override, rate card create/line/status) in
one transaction, so every history and audit row those functions
write is written here too, and a failure mid-apply rolls the whole
change set back: half-applied configuration is worse than none.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from linenloop.config_as_code import (
    build_config_document,
    export_config,
    get_change_set,
)
from linenloop.config_document import validate_config_document
from linenloop.db import Database, require_actor, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.platform_common import document_sha256, write_bounded_text
from linenloop.rate_cards import (
    create_card,
    remove_card_line,
    set_card_line,
    set_card_status,
)
from linenloop.records import fetch_by_code
from linenloop.tenancy_config import set_config_value, unset_config_value
from linenloop.tenancy_flags import (
    add_flag,
    clear_flag_override,
    retire_flag,
    set_flag_override,
    update_flag,
)


def _apply_config(
    db: Database, actor: str, document: dict[str, Any], actions: dict[str, str]
) -> None:
    for entry in document["config"]:
        key = f"{entry['scope']}/{entry['key']}"
        if actions.get(f"config/{key}") in ("create", "update"):
            tenant = None if entry["scope"] == "global" else entry["scope"]
            set_config_value(
                db, actor, entry["key"], entry["value"], tenant, reason="config-as-code apply"
            )
    for identity, action in actions.items():
        if action == "delete" and identity.startswith("config/"):
            scope, _, key = identity[len("config/") :].partition("/")
            tenant = None if scope == "global" else scope
            unset_config_value(db, actor, key, tenant, reason="config-as-code prune")


def _apply_flags(
    db: Database,
    actor: str,
    document: dict[str, Any],
    actions: dict[str, str],
    current: dict[str, Any],
) -> None:
    current_map = {flag["code"]: flag for flag in current["flags"]}
    for flag in document["flags"]:
        code = flag["code"]
        action = actions.get(f"flags/{code}")
        if action == "create":
            add_flag(
                db,
                actor,
                code,
                flag["name"],
                flag["description"],
                flag["base_enabled"],
                flag["rollout_percent"],
            )
            if flag["status"] == "retired":
                retire_flag(db, actor, code, reason="config-as-code apply")
        elif action == "update":
            before = current_map[code]
            if (before["base_enabled"], before["rollout_percent"]) != (
                flag["base_enabled"],
                flag["rollout_percent"],
            ):
                update_flag(
                    db,
                    actor,
                    code,
                    flag["base_enabled"],
                    flag["rollout_percent"],
                    reason="config-as-code apply",
                )
            if flag["status"] == "retired" and before["status"] != "retired":
                # Overrides are cleared below before this matters:
                # clear_flag_override does not refuse retired flags.
                retire_flag(db, actor, code, reason="config-as-code apply")
    # Overrides after flag creation, before prune-retires.
    for flag in document["flags"]:
        for tenant, state in flag["overrides"].items():
            key = f"flags/{flag['code']}/override/{tenant}"
            if actions.get(key) in ("create", "update"):
                set_flag_override(
                    db, actor, flag["code"], tenant, state, reason="config-as-code apply"
                )
    for identity, action in actions.items():
        if action != "delete" or not identity.startswith("flags/"):
            continue
        rest = identity[len("flags/") :]
        if "/override/" in rest:
            code, _, tenant = rest.partition("/override/")
            clear_flag_override(db, actor, code, tenant, reason="config-as-code prune")
    for identity, action in actions.items():
        if action == "delete" and identity.startswith("flags/"):
            rest = identity[len("flags/") :]
            if "/override/" not in rest:
                retire_flag(db, actor, rest, reason="config-as-code prune")


def _apply_cards(
    db: Database,
    actor: str,
    document: dict[str, Any],
    actions: dict[str, str],
    current: dict[str, Any],
) -> None:
    current_map = {card["code"]: card for card in current["rate_cards"]}
    for card in document["rate_cards"]:
        code = card["code"]
        action = actions.get(f"rate_cards/{code}")
        if action not in ("create", "update"):
            continue
        if action == "create":
            create_card(db, actor, code, card["name"])
            before_lines: list[dict[str, Any]] = []
            before_status = "draft"
        else:
            before_lines = current_map[code]["lines"]
            before_status = str(current_map[code]["status"])
        if before_status == "draft":
            desired = {
                (line["item"], line["min_quantity"]): line["rental_cents"] for line in card["lines"]
            }
            for line in before_lines:
                line_key = (line["item"], line["min_quantity"])
                if line_key not in desired:
                    remove_card_line(db, actor, code, line["item"], line["min_quantity"])
            for line in card["lines"]:
                set_card_line(
                    db, actor, code, line["item"], line["min_quantity"], line["rental_cents"]
                )
        if card["status"] != before_status:
            set_card_status(db, actor, code, card["status"])
    for identity, action in actions.items():
        if action == "delete" and identity.startswith("rate_cards/"):
            set_card_status(db, actor, identity[len("rate_cards/") :], "retired")


def apply_config(db: Database, actor: str, plan_code: str) -> dict[str, Any]:
    """Apply a planned change set; see module docstring.

    Not a plain ``@mutation``: marking a drifted plan conflicted
    must commit before the refusal is raised, or the history would
    show a plan still innocently ``planned``.
    """
    actor = require_actor(actor)
    row = fetch_by_code(
        db,
        "SELECT * FROM config_change_sets WHERE code = ?",
        plan_code,
        "config change set",
        "plan code",
    )
    if row["status"] != "planned":
        raise StateError(f"config plan {plan_code} is {row['status']}; it cannot apply")
    document = validate_config_document(json.loads(str(row["document"])))
    items = db.query(
        "SELECT section, entity_key, action FROM config_change_items WHERE change_set_id = ?",
        (row["id"],),
    )
    conflicts = [item for item in items if item["action"] == "conflict"]
    if conflicts:
        names = ", ".join(f"{item['section']}/{item['entity_key']}" for item in conflicts[:5])
        raise ConflictError(
            f"config plan {plan_code} has {len(conflicts)} conflict(s): {names};"
            " fix the document and plan again"
        )
    current = build_config_document(db, document["tenant"])
    current["prune"] = document["prune"]
    if document_sha256(current) != row["base_sha256"]:
        with db.write():
            db.execute(
                "UPDATE config_change_sets SET status = 'conflicted' WHERE id = ?",
                (row["id"],),
            )
            db.audit(
                actor, "config.conflicted", "config_change_set", int(row["id"]), {"code": plan_code}
            )
        raise ConflictError(
            f"configuration changed since plan {plan_code} was made; plan again to see the new diff"
        )
    actions = {f"{item['section']}/{item['entity_key']}": str(item["action"]) for item in items}
    with db.write():
        _apply_config(db, actor, document, actions)
        _apply_flags(db, actor, document, actions, current)
        _apply_cards(db, actor, document, actions, current)
        db.execute(
            "UPDATE config_change_sets SET status = 'applied', applied_at = ?,"
            " applied_by = ? WHERE id = ?",
            (utc_now(), actor, row["id"]),
        )
        db.audit(actor, "config.apply", "config_change_set", int(row["id"]), {"code": plan_code})
    return get_change_set(db, plan_code)


def write_config_export_file(
    db: Database,
    actor: str,
    path: str | Path,
    base_dir: str | Path | None = None,
    tenant_code: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Export configuration and write the document 0600."""
    exported = export_config(db, actor, tenant_code)
    code = exported.pop("code")
    text = json.dumps(exported, indent=2, sort_keys=True) + "\n"
    written = write_bounded_text(path, text, "config export", base_dir, force)
    return {"code": code, "path": str(written), "tenant": tenant_code or ""}
