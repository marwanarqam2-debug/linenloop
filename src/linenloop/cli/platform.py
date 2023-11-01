"""Platform command group: plugins and connectors.

Jobs, configuration and diagnostics leaves live in
:mod:`linenloop.cli.platform_ops`; both register into the single
``platform`` group. File inputs are confined to ``--base``
(default: the working directory) -- an import path that escapes
its base is refused, however it is spelled.

Exit-1 negatives: a connector dry run that found row failures.
Applied partial imports raise ``PartialError`` (also exit 1) from
the domain, naming the recorded run. Everything else that answers
exits 0; unusable input exits 2 via the domain.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from linenloop import connector_runs, connectors, plugin_hooks, plugins
from linenloop.cli import common as c
from linenloop.cli import platform_ops
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.platform_common import parse_json_object, read_bounded_text
from linenloop.plugin_transforms import transform_catalogue

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT = c.LIMIT_ARG
BASE = dft("--base", ".")


def _document_arg(a: Args, field: str) -> dict[str, Any] | None:
    """Inline JSON document, or None when --file carries it."""
    inline = getattr(a, field)
    if inline and a.file:
        raise ValidationError(f"pass --{field.replace('_', '-')} or --file, not both")
    if not inline and not a.file:
        raise ValidationError(f"pass --{field.replace('_', '-')} JSON or --file PATH")
    return c.json_object(inline, field) if inline else None


def _plugin_register(db: Database, a: Args) -> Result:
    manifest = _document_arg(a, "manifest")
    if manifest is None:
        return plugins.register_plugin_file(db, c.actor_from(a), a.file, a.base), 0
    return plugins.register_plugin(db, c.actor_from(a), manifest), 0


def _plugin_update(db: Database, a: Args) -> Result:
    manifest = _document_arg(a, "manifest")
    if manifest is None:
        text = read_bounded_text(a.file, "plugin manifest", a.base)
        manifest = parse_json_object(text, "plugin manifest")
    return plugins.update_plugin(db, c.actor_from(a), manifest), 0


def _plugin_status(status: str) -> c.Handler:
    def handle(db: Database, a: Args) -> Result:
        row = plugins.set_plugin_status(db, c.actor_from(a), a.code, status, a.reason or "")
        return row, 0

    return handle


def _plugin_catalogue(db: Database, a: Args) -> Result:
    return {
        "api_version": plugins.PLATFORM_API_VERSION,
        "capabilities": plugins.CAPABILITY_PERMISSIONS,
        "permissions": list(plugins.PERMISSIONS),
        "transforms": transform_catalogue(),
    }, 0


def _connector_create(db: Database, a: Args) -> Result:
    definition = _document_arg(a, "definition")
    if definition is None:
        return connectors.create_connector_file(db, c.actor_from(a), a.file, a.base), 0
    return connectors.create_connector(db, c.actor_from(a), definition), 0


def _connector_status(status: str) -> c.Handler:
    def handle(db: Database, a: Args) -> Result:
        return connectors.set_connector_status(db, c.actor_from(a), a.code, status), 0

    return handle


def _connector_run(db: Database, a: Args) -> Result:
    run = connector_runs.run_connector(
        db, c.actor_from(a), a.code, a.path, mode=a.mode, base_dir=a.base
    )
    return run, 1 if int(run["rows_failed"]) else 0


def _register_plugins(group: SubParsers) -> None:
    document_args = ("--manifest", "--file", BASE)
    c.register_table(
        group,
        {
            "plugin-register": (
                "register a plugin manifest (JSON or file)",
                _plugin_register,
                document_args,
            ),
            "plugin-update": (
                "replace a disabled plugin with a newer manifest",
                _plugin_update,
                document_args,
            ),
            "plugin-list": (
                "list plugins",
                lambda db, a: (plugins.list_plugins(db, a.status, a.limit), 0),
                ("--status", LIMIT),
            ),
            "plugin-show": (
                "show one plugin",
                lambda db, a: (plugins.get_plugin(db, a.code), 0),
                ("code",),
            ),
            "plugin-events": (
                "plugin lifecycle history",
                lambda db, a: (plugin_hooks.list_plugin_events(db, a.code, a.limit), 0),
                ("code", LIMIT),
            ),
            "plugin-hook": (
                "apply a declared hook to a JSON record",
                lambda db, a: (
                    plugin_hooks.apply_plugin_hook(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.hook,
                        c.json_object(a.record, "record"),
                    ),
                    0,
                ),
                ("code", "hook", req("--record")),
            ),
            "plugin-hook-runs": (
                "hook run history for a plugin",
                lambda db, a: (plugin_hooks.list_hook_runs(db, a.code, a.limit), 0),
                ("code", LIMIT),
            ),
            "plugin-catalogue": (
                "capabilities, permissions and hook transforms",
                _plugin_catalogue,
                (),
            ),
        },
    )
    for verb, status in (
        ("plugin-enable", "enabled"),
        ("plugin-disable", "disabled"),
        ("plugin-retire", "retired"),
    ):
        c.leaf(group, verb, f"mark a plugin {status}", _plugin_status(status), "code", "--reason")


def _register_connectors(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "connector-create": (
                "create a connector from a definition (JSON or file)",
                _connector_create,
                ("--definition", "--file", BASE),
            ),
            "connector-list": (
                "list connectors",
                lambda db, a: (connectors.list_connectors(db, a.status, a.limit), 0),
                ("--status", LIMIT),
            ),
            "connector-show": (
                "show one connector",
                lambda db, a: (connectors.get_connector(db, a.code), 0),
                ("code",),
            ),
            "connector-remap": (
                "replace a disabled connector's mapping",
                lambda db, a: (
                    connectors.update_connector_mapping(
                        db, c.actor_from(a), a.code, c.json_object(a.mapping, "mapping")
                    ),
                    0,
                ),
                ("code", req("--mapping")),
            ),
            "connector-run": (
                "dry-run or apply a connector over a source file",
                _connector_run,
                ("code", "path", dft("--mode", "dry_run"), BASE),
            ),
            "connector-runs": (
                "connector run history",
                lambda db, a: (
                    connector_runs.list_connector_runs(db, a.connector, a.status, a.limit),
                    0,
                ),
                ("--connector", "--status", LIMIT),
            ),
            "connector-errors": (
                "row errors for one connector run (exit 1 when any)",
                lambda db, a: c.negative(connector_runs.list_row_errors(db, a.code, a.limit)),
                ("code", LIMIT),
            ),
        },
    )
    for verb, status in (
        ("connector-enable", "active"),
        ("connector-disable", "disabled"),
        ("connector-retire", "retired"),
    ):
        c.leaf(group, verb, f"mark a connector {status}", _connector_status(status), "code")


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups, "platform", "plugins, connectors, jobs, config-as-code, diagnostics"
    )
    _register_plugins(group)
    _register_connectors(group)
    platform_ops.register_ops(group)
