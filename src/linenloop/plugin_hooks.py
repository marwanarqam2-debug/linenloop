"""Applying plugin hooks and reading plugin history.

Split from :mod:`linenloop.plugins` at the seam between *declaring*
a plugin (manifest, lifecycle) and *using* one. A hook run is
recorded whether it succeeds or is refused, so the apply path
commits its history row before re-raising a refusal -- the same
discipline as partial CSV imports, and for the same reason: a
failure nobody recorded will be retried blind.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.platform_common import canonical_json, sha256_text
from linenloop.plugin_transforms import apply_transform, validate_record
from linenloop.plugins import CAPABILITY_PERMISSIONS, get_plugin


def plugin_can(db: Database, code: str, capability: str) -> bool:
    """True only for an enabled plugin declaring ``capability``."""
    if capability not in CAPABILITY_PERMISSIONS:
        raise ValidationError(f"unknown capability: {capability!r}")
    plugin = get_plugin(db, code)
    declared = json.loads(str(plugin["capabilities"]))
    return plugin["status"] == "enabled" and capability in declared


def list_plugin_events(db: Database, code: str, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    plugin = get_plugin(db, code)
    return db.query(
        "SELECT * FROM plugin_lifecycle_events WHERE plugin_id = ? ORDER BY id LIMIT ?",
        (plugin["id"], limit),
    )


def _record_run(
    db: Database,
    actor: str,
    plugin: Row,
    hook: dict[str, Any],
    input_sha: str,
    status: str,
    output: dict[str, Any],
    error: str,
) -> int:
    cursor = db.execute(
        "INSERT INTO plugin_hook_runs (plugin_id, hook_name, event_kind,"
        " transform, input_sha256, output, status, error, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            plugin["id"],
            hook["name"],
            hook["event"],
            hook["transform"],
            input_sha,
            canonical_json(output),
            status,
            error,
            actor,
            utc_now(),
        ),
    )
    action = "plugin.hook" if status == "ok" else "plugin.hook_refused"
    db.audit(
        actor, action, "plugin", int(plugin["id"]), {"code": plugin["code"], "hook": hook["name"]}
    )
    return int(cursor.lastrowid or 0)


def apply_plugin_hook(
    db: Database, actor: str, code: str, hook_name: str, record: dict[str, Any]
) -> dict[str, Any]:
    """Run one declared hook over a record; record the run either way.

    Only an enabled plugin's hooks run. A refused record (a rename
    that would overwrite, a non-integer clamp target) is recorded
    as a refused run and re-raised after commit: the history shows
    the attempt, the caller still gets the typed error. A record
    that is not even flat scalars is refused before any run row --
    there is no meaningful input hash for a shape we never accept.
    """
    actor = require_actor(actor)
    plugin = get_plugin(db, code)
    if plugin["status"] != "enabled":
        raise StateError(f"plugin {code} is {plugin['status']}; enable it first")
    hooks = {hook["name"]: hook for hook in json.loads(str(plugin["hooks"]))}
    hook = hooks.get(v.require_code(hook_name, "hook name"))
    if hook is None:
        raise ValidationError(f"plugin {code} declares no hook {hook_name!r}")
    cleaned_record = validate_record(record)
    input_sha = sha256_text(canonical_json(cleaned_record))
    refusal: ValidationError | None = None
    result: dict[str, Any] = {}
    with db.write():
        try:
            output = apply_transform(hook["transform"], hook["params"], cleaned_record)
        except ValidationError as exc:
            _record_run(db, actor, plugin, hook, input_sha, "refused", {}, exc.message)
            refusal = exc
        else:
            run_id = _record_run(db, actor, plugin, hook, input_sha, "ok", output, "")
            result = {
                "run_id": run_id,
                "plugin_code": code,
                "hook_name": hook_name,
                "event_kind": hook["event"],
                "transform": hook["transform"],
                "output": output,
            }
    if refusal is not None:
        raise refusal
    return result


def list_hook_runs(db: Database, code: str, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    plugin = get_plugin(db, code)
    return db.query(
        "SELECT * FROM plugin_hook_runs WHERE plugin_id = ? ORDER BY id DESC LIMIT ?",
        (plugin["id"], limit),
    )
