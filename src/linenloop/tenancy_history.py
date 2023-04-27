"""Shared change-history writer for tenancy configuration and flags.

Both history tables record the same event shape (action, old/new
value, actor, reason, moment) keyed differently: configuration by
(tenant, key), flags by (flag, tenant). One writer with a closed
table allowlist keeps the shape identical and the SQL parameterised;
identifiers come only from the allowlist, never from input.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, utc_now
from linenloop.errors import ValidationError

_KEY_COLUMNS: dict[str, tuple[str, str]] = {
    "tenant_config_history": ("tenant_id", "config_key"),
    "tenant_flag_history": ("flag_id", "tenant_id"),
}


def record_history(
    db: Database,
    table: str,
    first_key: int,
    second_key: int | str,
    actor: str,
    action: str,
    old: str | None,
    new: str | None,
    reason: str,
) -> None:
    columns = _KEY_COLUMNS.get(table)
    if columns is None:
        raise ValidationError(f"unknown history table: {table}")
    first, second = columns
    db.execute(
        f"INSERT INTO {table} ({first}, {second}, action, old_value, new_value,"  # noqa: S608
        " actor, reason, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            first_key,
            second_key,
            action,
            old,
            new,
            actor,
            v.optional_text(reason, "reason"),
            utc_now(),
        ),
    )
