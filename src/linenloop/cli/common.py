"""Shared CLI plumbing: rendering, argument helpers, parser registration.

Handler adapters live in :mod:`linenloop.cli.handlers` and are
re-exported here, the declared CLI plumbing boundary every group
module imports as ``common``.

Every command group module registers its leaves through :func:`add_group`
and :func:`add_leaf` and returns plain values; rendering lives here so text
and JSON output behave identically for every command. Handlers return
``(value, exit_status)`` following the contract in :mod:`linenloop.errors`.
"""

from __future__ import annotations

import argparse
import json
from typing import TYPE_CHECKING, Any

from linenloop.cli.spec import (
    LIMIT_ARG,
    PERIOD_ARGS,
    ArgSpec,
    Handler,
    add_group,
    add_leaf,
    defaulted,
    flag,
    floating,
    integer,
    leaf,
    leaves,
    list_leaf,
    negative,
    period_leaf,
    register_table,
    required,
    show_leaf,
    spec,
)

if TYPE_CHECKING:
    SubParsers = argparse._SubParsersAction[Any]
from linenloop.cli.handlers import (
    actor_from,
    arg_status_extra_handler,
    arg_status_handler,
    call_handler,
    code_handler,
    code_leaf,
    dated_status_handler,
    fixed_status_extra_handler,
    id_status_handler,
    register_code_verbs,
    register_status_verbs,
    scoped_status_handler,
    status_handler,
)
from linenloop.errors import ValidationError
from linenloop.money import format_cents

__all__ = [
    "LIMIT_ARG",
    "PERIOD_ARGS",
    "ArgSpec",
    "Args",
    "Handler",
    "Result",
    "SubParsers",
    "actor_from",
    "add_group",
    "add_leaf",
    "arg_status_extra_handler",
    "arg_status_handler",
    "call_handler",
    "code_handler",
    "code_leaf",
    "dated_status_handler",
    "defaulted",
    "fixed_status_extra_handler",
    "flag",
    "floating",
    "id_status_handler",
    "integer",
    "json_object",
    "leaf",
    "leaves",
    "list_leaf",
    "negative",
    "parse_quantities",
    "period_leaf",
    "register_code_verbs",
    "register_status_verbs",
    "register_table",
    "render",
    "render_row",
    "required",
    "scoped_status_handler",
    "show_leaf",
    "spec",
    "status_handler",
]

Args = argparse.Namespace
Result = tuple[Any, int]


def render(value: Any, as_json: bool) -> None:
    """Print a handler result as JSON or as ``key=value`` text rows."""
    if as_json:
        print(json.dumps(value, indent=2, sort_keys=True, default=str))
        return
    if isinstance(value, list):
        if not value:
            print("(none)")
            return
        for row in value:
            print(render_row(row) if isinstance(row, dict) else row)
        return
    if isinstance(value, dict):
        # Nested mappings (for example doctor counts) render as indented
        # sub-rows instead of a Python repr leaking into terminal output.
        for key, item in value.items():
            if isinstance(item, dict):
                print(f"{key}:")
                for sub_key, sub_value in item.items():
                    print(f"  {sub_key}={sub_value}")
            elif isinstance(item, list):
                print(f"{key}:")
                for entry in item:
                    print(f"  {render_row(entry) if isinstance(entry, dict) else entry}")
            else:
                print(render_row({key: item}))
        return
    print(value)


def render_row(row: dict[str, Any]) -> str:
    parts = []
    for key, value in row.items():
        if value is None:
            shown = "-"
        elif key.endswith("_cents") and isinstance(value, int):
            shown = format_cents(value)
        else:
            shown = str(value)
        parts.append(f"{key}={shown}")
    return "  ".join(parts)


def json_object(text: str, field: str) -> dict[str, Any]:
    """Parse a JSON-object argument (definitions, rule params).

    Nested data arrives as JSON text; parsing failures are validation
    errors here, and everything past parsing is validated again by the
    domain against its allowlists.
    """
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"{field} is not valid JSON: {exc.msg}") from None
    if not isinstance(parsed, dict):
        raise ValidationError(f"{field} must be a JSON object: {text!r}")
    return parsed


def parse_quantities(text: str | None, field: str) -> dict[str, int]:
    """Parse ``ITEM=qty,ITEM=qty`` actuals; duplicates are refused.

    Silently keeping the last of two quantities for one item would settle
    stock on a number the operator may not have meant, so it fails loudly.
    """
    result: dict[str, int] = {}
    if not text:
        return result
    for part in text.split(","):
        if "=" not in part:
            raise ValidationError(f"{field} entries look like ITEM=qty: {part!r}")
        code, _, quantity = part.partition("=")
        code = code.strip()
        if not code:
            raise ValidationError(f"{field} entries look like ITEM=qty: {part!r}")
        if code in result:
            raise ValidationError(f"{field} names item {code} twice")
        try:
            result[code] = int(quantity.strip())
        except ValueError:
            raise ValidationError(f"{field} quantity is not a number: {part!r}") from None
    return result
