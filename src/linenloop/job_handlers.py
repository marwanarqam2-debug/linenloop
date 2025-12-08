"""The closed catalogue of job handlers.

A job names a handler from this catalogue and bounded parameters;
it never names a function, module or command. Each handler is a
thin call into an existing domain operation and returns a small
JSON summary for the run history. Adding a handler is a code
change with tests -- the same review boundary as plugin
transformations, for the same reason: scheduled work runs
unattended, so what it can do must be enumerable by reading one
file.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.config_as_code import export_config
from linenloop.connector_runs import run_connector
from linenloop.db import Database
from linenloop.diagnostics import create_bundle
from linenloop.errors import ValidationError
from linenloop.health import health_report
from linenloop.outbox import outbox_summary
from linenloop.platform_common import check_keys, refuse_control_characters
from linenloop.plugin_hooks import apply_plugin_hook
from linenloop.plugin_transforms import validate_record
from linenloop.webhook_deliveries import retry_due

# handler kind -> (parameter keys, description)
HANDLERS: dict[str, tuple[tuple[str, ...], str]] = {
    "health_snapshot": ((), "record doctor status and check counts"),
    "diagnostics_bundle": (("recent_errors",), "create a redacted diagnostics bundle"),
    "config_export": (("tenant",), "snapshot configuration as code"),
    "connector_import": (
        ("connector", "path", "base"),
        "apply a connector over a file under a base directory",
    ),
    "plugin_hook": (("plugin", "hook", "record"), "apply a declared plugin hook"),
    "outbox_summary": ((), "summarise the notification outbox by status"),
    "webhook_due": (("at",), "count webhook deliveries due for retry"),
}


def _text_param(params: dict[str, Any], key: str, required: bool = True) -> str:
    value = params.get(key, "")
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValidationError(f"job param {key} must be non-blank text")
    if len(value) > 500:
        raise ValidationError(f"job param {key} must be at most 500 characters")
    return refuse_control_characters(value.strip(), f"job param {key}")


def validate_handler_params(kind: str, params: Any) -> dict[str, Any]:
    """Validate handler parameters at job definition time."""
    kind = v.require_choice(kind, tuple(HANDLERS), "handler kind")
    if not isinstance(params, dict):
        raise ValidationError("job params must be a JSON object")
    allowed, _ = HANDLERS[kind]
    check_keys(params, allowed, f"{kind} params")
    cleaned: dict[str, Any] = {}
    if kind == "diagnostics_bundle":
        recent = params.get("recent_errors", 20)
        if not isinstance(recent, int) or isinstance(recent, bool):
            raise ValidationError("recent_errors must be a whole number")
        cleaned["recent_errors"] = v.require_int(recent, "recent errors", 0, 100)
    elif kind == "config_export":
        tenant = _text_param(params, "tenant", required=False)
        cleaned["tenant"] = v.require_code(tenant, "tenant code") if tenant else ""
    elif kind == "connector_import":
        cleaned["connector"] = v.require_code(_text_param(params, "connector"), "connector code")
        cleaned["path"] = _text_param(params, "path")
        # The base is mandatory for unattended imports: a scheduled
        # job must never resolve a path against wherever the
        # scheduler happened to start.
        cleaned["base"] = _text_param(params, "base")
    elif kind == "plugin_hook":
        cleaned["plugin"] = v.require_code(_text_param(params, "plugin"), "plugin code")
        cleaned["hook"] = v.require_code(_text_param(params, "hook"), "hook name")
        cleaned["record"] = validate_record(params.get("record", {}))
    elif kind == "webhook_due":
        at = _text_param(params, "at", required=False)
        cleaned["at"] = v.parse_moment(at, "at").isoformat(timespec="seconds") if at else ""
    return cleaned


def handler_catalogue() -> list[dict[str, Any]]:
    return [
        {"handler": kind, "params": list(params), "description": description}
        for kind, (params, description) in sorted(HANDLERS.items())
    ]


def run_handler(
    db: Database, actor: str, kind: str, params: dict[str, Any], at: str
) -> dict[str, Any]:
    """Execute one catalogue handler; return its run summary.

    Failures propagate as typed errors (or the connector's
    ``PartialError``) for the jobs engine to record and retry;
    handlers do not swallow their own failures into a summary that
    looks like success.
    """
    cleaned = validate_handler_params(kind, params)
    if kind == "health_snapshot":
        report = health_report(db)
        checks = report["checks"]
        return {
            "status": report["status"],
            "schema_version": report["schema_version"],
            "checks_ok": sum(1 for check in checks if check["status"] == "ok"),
            "checks_warn": sum(1 for check in checks if check["status"] == "warn"),
            "checks_fail": sum(1 for check in checks if check["status"] == "fail"),
        }
    if kind == "diagnostics_bundle":
        bundle = create_bundle(db, actor, cleaned["recent_errors"])
        return {
            "bundle_code": bundle["code"],
            "health_status": bundle["health"]["status"],
            "redaction_count": bundle["redaction_count"],
        }
    if kind == "config_export":
        exported = export_config(db, actor, cleaned["tenant"] or None)
        return {
            "export_code": exported["code"],
            "config_entries": len(exported["config"]),
            "flags": len(exported["flags"]),
            "rate_cards": len(exported["rate_cards"]),
        }
    if kind == "connector_import":
        run = run_connector(
            db,
            actor,
            cleaned["connector"],
            cleaned["path"],
            mode="apply",
            base_dir=cleaned["base"],
        )
        return {
            "run_code": run["code"],
            "rows_ok": run["rows_ok"],
            "rows_failed": run["rows_failed"],
        }
    if kind == "plugin_hook":
        result = apply_plugin_hook(db, actor, cleaned["plugin"], cleaned["hook"], cleaned["record"])
        return {"hook_run_id": result["run_id"], "output": result["output"]}
    if kind == "outbox_summary":
        return {"by_status_channel": outbox_summary(db)}
    # webhook_due
    moment = cleaned["at"] or at
    return {"due_deliveries": len(retry_due(db, moment))}
