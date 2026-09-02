"""Plugin registry: manifests, capabilities, lifecycle, hooks.

A plugin is a *manifest*, not a package: there is no entry point,
no import path and no code to run, ever. The manifest declares
capabilities it wants, permissions an operator grants, and hooks
that name transformations from the closed catalogue in
:mod:`linenloop.plugin_transforms`. Sandboxing is therefore
validation, enforced at registration and again at enable time:

* unknown or dangerous declarations (``filesystem``, ``network``,
  ``subprocess``, an ``entrypoint``/``command``/``url`` key) are
  refused by name, so the refusal itself documents the boundary;
* every capability requires its mapped permission to be granted in
  the same manifest -- a capability without its permission is a
  manifest that asks for more than it was given;
* compatibility is checked against the platform API version and,
  when declared, a Linenloop version requirement.

Lifecycle is registered -> enabled <-> disabled -> retired
(terminal). A new manifest version may replace a registered or
disabled plugin, and must carry a strictly greater version: what
an enabled plugin does never changes underneath its operator.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.platform_common import (
    canonical_json,
    document_sha256,
    parse_json_object,
    parse_version,
    read_bounded_text,
)
from linenloop.plugin_manifest import (
    check_compatibility,
    validate_manifest,
)
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_coded_by_status,
)

PLUGIN_STATUSES = ("registered", "enabled", "disabled", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "registered": ("enabled", "retired"),
    "enabled": ("disabled", "retired"),
    "disabled": ("enabled", "retired"),
    "retired": (),
}


def _store_manifest(
    db: Database, actor: str, manifest: dict[str, Any], existing: Row | None
) -> Row:
    now = utc_now()
    values = (
        manifest["name"],
        manifest["version"],
        manifest["api_version"],
        manifest["publisher"],
        manifest["description"],
        canonical_json(manifest),
        document_sha256(manifest),
        canonical_json(manifest["capabilities"]),
        canonical_json(manifest["permissions"]),
        canonical_json(manifest["hooks"]),
        now,
    )
    if existing is None:
        cursor = db.execute(
            "INSERT INTO plugins (code, name, version, api_version, publisher,"
            " description, manifest, manifest_sha256, capabilities, permissions,"
            " hooks, status, registered_by, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'registered', ?, ?, ?)",
            (manifest["code"], *values[:-1], actor, now, now),
        )
        plugin_id = int(cursor.lastrowid or 0)
        action, from_status = "register", ""
    else:
        plugin_id = int(existing["id"])
        db.execute(
            "UPDATE plugins SET name = ?, version = ?, api_version = ?,"
            " publisher = ?, description = ?, manifest = ?, manifest_sha256 = ?,"
            " capabilities = ?, permissions = ?, hooks = ?, updated_at = ?"
            " WHERE id = ?",
            (*values, plugin_id),
        )
        action, from_status = "update", str(existing["status"])
    db.execute(
        "INSERT INTO plugin_lifecycle_events (plugin_id, action, from_status,"
        " to_status, actor, reason, created_at) VALUES (?, ?, ?, ?, ?, '', ?)",
        (plugin_id, action, from_status, "registered" if not existing else from_status, actor, now),
    )
    db.audit(
        actor,
        f"plugin.{action}",
        "plugin",
        plugin_id,
        {"code": manifest["code"], "version": manifest["version"]},
    )
    return get_plugin(db, str(manifest["code"]))


@mutation
def register_plugin(db: Database, actor: str, manifest: dict[str, Any]) -> Row:
    cleaned = validate_manifest(manifest)
    check_compatibility(cleaned)
    ensure_new_code(db, "plugins", cleaned["code"], "plugin")
    return _store_manifest(db, actor, cleaned, None)


@mutation
def register_plugin_file(
    db: Database, actor: str, path: str | Path, base_dir: str | Path | None = None
) -> Row:
    text = read_bounded_text(path, "plugin manifest", base_dir)
    return register_plugin(db, actor, parse_json_object(text, "plugin manifest"))


@mutation
def update_plugin(db: Database, actor: str, manifest: dict[str, Any]) -> Row:
    """Replace a registered/disabled plugin with a newer version."""
    cleaned = validate_manifest(manifest)
    check_compatibility(cleaned)
    existing = get_plugin(db, cleaned["code"])
    if existing["status"] not in ("registered", "disabled"):
        raise StateError(
            f"plugin {cleaned['code']} is {existing['status']}; "
            "disable it before replacing its manifest"
        )
    if parse_version(cleaned["version"]) <= parse_version(str(existing["version"])):
        raise ValidationError(
            f"plugin version {cleaned['version']} does not exceed installed {existing['version']}"
        )
    return _store_manifest(db, actor, cleaned, existing)


def get_plugin(db: Database, code: str) -> Row:
    return fetch_by_code(db, "SELECT * FROM plugins WHERE code = ?", code, "plugin", "plugin code")


def list_plugins(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    return list_coded_by_status(db, "plugins", PLUGIN_STATUSES, status, limit)


@mutation
def set_plugin_status(db: Database, actor: str, code: str, status: str, reason: str = "") -> Row:
    """Enable, disable or retire, re-checking compatibility on enable.

    Compatibility is re-checked at enable time, not only at
    registration: a database restored onto an older build must not
    quietly enable a plugin that build cannot honour.
    """
    status = v.require_choice(status, PLUGIN_STATUSES, "plugin status")
    plugin = get_plugin(db, code)
    current = str(plugin["status"])
    check_transition(current, status, _TRANSITIONS, "plugin", code)
    if status == "enabled":
        check_compatibility(json.loads(str(plugin["manifest"])))
    now = utc_now()
    stamp = {"enabled": "enabled_at", "disabled": "disabled_at"}.get(status)
    if stamp:
        db.execute(
            f"UPDATE plugins SET status = ?, updated_at = ?, {stamp} = ?"  # noqa: S608
            " WHERE id = ?",
            (status, now, now, plugin["id"]),
        )
    else:
        db.execute(
            "UPDATE plugins SET status = ?, updated_at = ? WHERE id = ?",
            (status, now, plugin["id"]),
        )
    db.execute(
        "INSERT INTO plugin_lifecycle_events (plugin_id, action, from_status,"
        " to_status, actor, reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (plugin["id"], status, current, status, actor, v.optional_text(reason, "reason"), now),
    )
    db.audit(
        actor,
        "plugin.status",
        "plugin",
        int(plugin["id"]),
        {"code": code, "from": current, "to": status},
    )
    return get_plugin(db, code)
