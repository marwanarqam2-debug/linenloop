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

from linenloop import __version__
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.platform_common import (
    canonical_json,
    check_keys,
    document_sha256,
    parse_json_object,
    parse_version,
    read_bounded_text,
    refuse_control_characters,
    version_satisfies,
)
from linenloop.plugin_transforms import validate_transform
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, list_coded
from linenloop.webhooks import EVENT_KINDS

PLATFORM_API_VERSION = "1.2.0"
PLUGIN_STATUSES = ("registered", "enabled", "disabled", "retired")
MAX_HOOKS = 20

# capability -> permission an operator must grant for it. Read
# capabilities are declarations other platform code can consult via
# plugin_can(); transform_records is the one that does work today.
CAPABILITY_PERMISSIONS: dict[str, str] = {
    "transform_records": "records:transform",
    "read_customers": "customers:read",
    "read_items": "items:read",
    "read_invoices": "invoices:read",
    "read_stock": "stock:read",
    "emit_notifications": "notifications:emit",
}
PERMISSIONS = tuple(sorted(set(CAPABILITY_PERMISSIONS.values())))
# Named so the refusal can say *why*, not merely "unknown".
DANGEROUS_DECLARATIONS = (
    "filesystem",
    "network",
    "subprocess",
    "eval",
    "exec",
    "shell",
    "database_write",
    "credentials",
    "*",
)
_MANIFEST_KEYS = (
    "code",
    "name",
    "version",
    "api_version",
    "publisher",
    "description",
    "requires",
    "capabilities",
    "permissions",
    "hooks",
)
_CODE_BEARING_KEYS = ("entrypoint", "entry_point", "command", "module", "url", "script")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "registered": ("enabled", "retired"),
    "enabled": ("disabled", "retired"),
    "disabled": ("enabled", "retired"),
    "retired": (),
}


def _text_field(document: dict[str, Any], key: str, max_length: int) -> str:
    value = document.get(key, "")
    if not isinstance(value, str):
        raise ValidationError(f"manifest {key} must be text: {value!r}")
    return refuse_control_characters(v.optional_text(value, key, max_length), key)


def _declared_list(document: dict[str, Any], key: str, known: Any) -> list[str]:
    value = document.get(key, [])
    if not isinstance(value, list) or len(value) > 32:
        raise ValidationError(f"manifest {key} must be a list of at most 32 names")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValidationError(f"manifest {key} entries must be text: {item!r}")
        name = item.strip().lower()
        if name in DANGEROUS_DECLARATIONS:
            raise ValidationError(
                f"manifest {key} declares {name!r}: plugins are data, and "
                "filesystem/network/code access is never granted"
            )
        if name not in known:
            raise ValidationError(f"manifest {key} names unknown {name!r}")
        if name in cleaned:
            raise ValidationError(f"manifest {key} names {name!r} twice")
        cleaned.append(name)
    return cleaned


def _validate_hooks(document: dict[str, Any]) -> list[dict[str, Any]]:
    hooks = document.get("hooks", [])
    if not isinstance(hooks, list) or len(hooks) > MAX_HOOKS:
        raise ValidationError(f"manifest hooks must be a list of at most {MAX_HOOKS}")
    cleaned: list[dict[str, Any]] = []
    names: set[str] = set()
    for hook in hooks:
        if not isinstance(hook, dict):
            raise ValidationError("each manifest hook must be a JSON object")
        check_keys(hook, ("name", "event", "transform", "params"), "manifest hook")
        name = v.require_code(str(hook.get("name", "")), "hook name")
        if name in names:
            raise ValidationError(f"manifest declares hook {name!r} twice")
        names.add(name)
        event = str(hook.get("event", "")).strip().lower()
        if event not in EVENT_KINDS:
            raise ValidationError(f"hook {name} names unknown event {event!r}")
        transform = str(hook.get("transform", "")).strip().lower()
        params = validate_transform(transform, hook.get("params", {}))
        cleaned.append({"name": name, "event": event, "transform": transform, "params": params})
    return cleaned


def validate_manifest(document: Any) -> dict[str, Any]:
    """Validate a manifest document; return its canonical form.

    The canonical form is what gets stored and hashed, so two
    manifests that differ only in key order or whitespace are the
    same plugin, and a stored hash can always be re-derived.
    """
    if not isinstance(document, dict):
        raise ValidationError("plugin manifest must be a JSON object")
    for key in _CODE_BEARING_KEYS:
        if key in document:
            raise ValidationError(
                f"manifest key {key!r} is refused: plugins declare data, "
                "they do not supply code, commands or URLs to fetch"
            )
    check_keys(document, _MANIFEST_KEYS, "plugin manifest")
    code = v.require_code(str(document.get("code", "")), "plugin code")
    name = _text_field(document, "name", 200)
    if not name:
        raise ValidationError("manifest name must not be blank")
    version = str(document.get("version", "")).strip()
    parse_version(version, "plugin version")
    api_version = str(document.get("api_version", "")).strip()
    parse_version(api_version, "plugin api_version")
    requires = _text_field(document, "requires", 100)
    capabilities = _declared_list(document, "capabilities", CAPABILITY_PERMISSIONS)
    permissions = _declared_list(document, "permissions", PERMISSIONS)
    for capability in capabilities:
        needed = CAPABILITY_PERMISSIONS[capability]
        if needed not in permissions:
            raise ValidationError(
                f"capability {capability} requires permission {needed}, "
                "which the manifest does not grant"
            )
    hooks = _validate_hooks(document)
    if hooks and "transform_records" not in capabilities:
        raise ValidationError("hooks require the transform_records capability")
    return {
        "code": code,
        "name": name,
        "version": version,
        "api_version": api_version,
        "publisher": _text_field(document, "publisher", 200),
        "description": _text_field(document, "description", 1000),
        "requires": requires,
        "capabilities": capabilities,
        "permissions": permissions,
        "hooks": hooks,
    }


def check_compatibility(manifest: dict[str, Any], current: str = __version__) -> None:
    """Refuse a manifest this build cannot honour.

    API compatibility is major-equal and minor-not-newer: a plugin
    written against API 1.2 runs on 1.2 and later 1.x, never on a
    future major whose catalogue may have changed meaning.
    """
    wanted = parse_version(str(manifest["api_version"]), "plugin api_version")
    offered = parse_version(PLATFORM_API_VERSION, "platform api version")
    if wanted[0] != offered[0] or wanted[1] > offered[1]:
        raise ValidationError(
            f"plugin needs platform API {manifest['api_version']}; "
            f"this build offers {PLATFORM_API_VERSION}"
        )
    requires = str(manifest.get("requires", ""))
    if requires and not version_satisfies(current, requires, "manifest requires"):
        raise ValidationError(f"plugin requires linenloop {requires}; this build is {current}")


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
    status = v.check_listing(limit, status, PLUGIN_STATUSES)
    return list_coded(db, "plugins", limit, ("status", status))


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
