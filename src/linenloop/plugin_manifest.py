"""Plugin manifest validation: the sandbox boundary as declarations.

Split from :mod:`linenloop.plugins` (the registry) at the seam
between judging a manifest and storing one. A plugin is a
manifest, not a package: unknown or dangerous declarations are
refused by name, every capability requires its mapped permission
in the same manifest, hooks name transformations from the closed
catalogue, and compatibility is checked against the platform API
version. Nothing here touches the database.
"""

from __future__ import annotations

from typing import Any

from linenloop import __version__
from linenloop import validation as v
from linenloop.errors import ValidationError
from linenloop.platform_common import (
    check_keys,
    parse_version,
    refuse_control_characters,
    version_satisfies,
)
from linenloop.plugin_transforms import validate_transform
from linenloop.webhooks import EVENT_KINDS

PLATFORM_API_VERSION = "1.2.0"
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
