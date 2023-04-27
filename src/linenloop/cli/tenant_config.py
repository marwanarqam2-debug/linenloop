"""Tenant-config command group: typed settings and feature flags."""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import tenancy_config, tenancy_config_reports, tenancy_flag_reports, tenancy_flags
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, flag = c.required, c.integer, c.flag
LIMIT = c.LIMIT_ARG
ROLLOUT = ("--rollout", {"type": int, "default": None})


def _keys(db: Database, a: Args) -> Result:
    return tenancy_config.list_config_keys(a.scope), 0


def _list(db: Database, a: Args) -> Result:
    return tenancy_config_reports.list_config_values(db, a.tenant, a.limit), 0


def _show(db: Database, a: Args) -> Result:
    return tenancy_config.effective_config(db, a.key, a.tenant), 0


def _effective(db: Database, a: Args) -> Result:
    return tenancy_config.effective_config_all(db, a.tenant), 0


def _set(db: Database, a: Args) -> Result:
    return (
        tenancy_config.set_config_value(
            db, c.actor_from(a), a.key, a.value, a.tenant, a.reason or ""
        ),
        0,
    )


def _unset(db: Database, a: Args) -> Result:
    return (
        tenancy_config.unset_config_value(db, c.actor_from(a), a.key, a.tenant, a.reason or ""),
        0,
    )


def _diff(db: Database, a: Args) -> Result:
    rows = tenancy_config_reports.config_diff(db, a.tenant)
    return rows, 1 if rows else 0


def _history(db: Database, a: Args) -> Result:
    return tenancy_config_reports.config_history(db, a.key, a.tenant, a.limit), 0


def _snapshot(db: Database, a: Args) -> Result:
    return {
        "tenant_code": a.tenant or "",
        "config": tenancy_config_reports.config_snapshot(db, a.tenant),
    }, 0


# --- feature flags --------------------------------------------------------


def _flag_add(db: Database, a: Args) -> Result:
    return (
        tenancy_flags.add_flag(
            db,
            c.actor_from(a),
            a.code,
            a.name,
            a.description or "",
            a.enabled,
            a.rollout,
        ),
        0,
    )


def _flags(db: Database, a: Args) -> Result:
    return tenancy_flags.list_flags(db, a.status, a.limit), 0


def _flag_show(db: Database, a: Args) -> Result:
    return tenancy_flags.get_flag(db, a.code), 0


def _flag_update(db: Database, a: Args) -> Result:
    if a.enabled and a.disabled:
        raise ValidationError("pass only one of --enabled and --disabled")
    base = True if a.enabled else False if a.disabled else None
    return (
        tenancy_flags.update_flag(db, c.actor_from(a), a.code, base, a.rollout, a.reason or ""),
        0,
    )


def _flag_retire(db: Database, a: Args) -> Result:
    return tenancy_flags.retire_flag(db, c.actor_from(a), a.code, a.reason or ""), 0


def _flag_override(db: Database, a: Args) -> Result:
    result = tenancy_flags.set_flag_override(
        db, c.actor_from(a), a.code, a.tenant, a.state, a.reason or ""
    )
    return result, 0


def _flag_clear(db: Database, a: Args) -> Result:
    return tenancy_flags.clear_flag_override(
        db, c.actor_from(a), a.code, a.tenant, a.reason or ""
    ), 0


def _flag_eval(db: Database, a: Args) -> Result:
    result = tenancy_flags.evaluate_flag(db, a.code, a.tenant, a.subject or "")
    return result, 0 if result["enabled"] else 1


def _flag_matrix(db: Database, a: Args) -> Result:
    rows = tenancy_flag_reports.flag_matrix(db, a.code)
    return rows, 0 if all(row["enabled"] for row in rows) else 1


def _flag_overrides(db: Database, a: Args) -> Result:
    return tenancy_flag_reports.list_flag_overrides(db, a.code, a.tenant, a.limit), 0


def _flag_history(db: Database, a: Args) -> Result:
    return tenancy_flag_reports.flag_history(db, a.code, a.tenant, a.limit), 0


def register(groups: SubParsers) -> None:
    g = c.add_group(groups, "tenant-config", "typed configuration and feature flags")
    c.register_table(
        g,
        {
            "keys": ("declared config keys and defaults", _keys, ("--scope",)),
            "list": ("stored config values", _list, ("--tenant", LIMIT)),
            "show": ("effective value of one key", _show, ("key", "--tenant")),
            "effective": ("every key resolved for a tenant", _effective, ("--tenant",)),
            "set": (
                "set a global or tenant value",
                _set,
                ("key", req("--value"), "--tenant", "--reason"),
            ),
            "unset": (
                "unset a value so resolution falls through",
                _unset,
                ("key", "--tenant", "--reason"),
            ),
            "diff": (
                "tenant values differing from global (exit 1 when any)",
                _diff,
                (req("--tenant"),),
            ),
            "history": (
                "config change history",
                _history,
                ("--key", "--tenant", LIMIT),
            ),
            "snapshot": (
                "effective configuration as JSON text",
                _snapshot,
                ("--tenant",),
            ),
            "flag-add": (
                "declare a feature flag",
                _flag_add,
                (
                    req("--code"),
                    req("--name"),
                    "--description",
                    flag("--enabled"),
                    int_arg("--rollout", 0),
                ),
            ),
            "flags": ("list feature flags", _flags, ("--status", LIMIT)),
            "flag-show": ("show one feature flag", _flag_show, ("code",)),
            "flag-update": (
                "change master switch and/or rollout",
                _flag_update,
                ("code", flag("--enabled"), flag("--disabled"), ROLLOUT, "--reason"),
            ),
            "flag-retire": (
                "retire a feature flag",
                _flag_retire,
                ("code", "--reason"),
            ),
            "flag-override": (
                "pin a flag on/off for one tenant",
                _flag_override,
                ("code", req("--tenant"), req("--state"), "--reason"),
            ),
            "flag-clear": (
                "clear a tenant flag pin",
                _flag_clear,
                ("code", req("--tenant"), "--reason"),
            ),
            "flag-eval": (
                "evaluate a flag (exit 1 when disabled)",
                _flag_eval,
                ("code", "--tenant", "--subject"),
            ),
            "flag-matrix": (
                "evaluate a flag for every tenant (exit 1 when any is off)",
                _flag_matrix,
                ("code",),
            ),
            "flag-overrides": (
                "list tenant flag pins",
                _flag_overrides,
                ("--code", "--tenant", LIMIT),
            ),
            "flag-history": (
                "flag change history",
                _flag_history,
                ("--code", "--tenant", LIMIT),
            ),
        },
    )
