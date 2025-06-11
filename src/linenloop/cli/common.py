"""Shared CLI plumbing: rendering, argument helpers, parser registration.

Every command group module registers its leaves through :func:`add_group`
and :func:`add_leaf` and returns plain values; rendering lives here so text
and JSON output behave identically for every command. Handlers return
``(value, exit_status)`` following the contract in :mod:`linenloop.errors`.
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Callable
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
from linenloop.db import Database, Row
from linenloop.errors import ValidationError
from linenloop.money import format_cents, parse_cents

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


def actor_from(args: argparse.Namespace) -> str:
    """The audit actor: ``--actor`` wins over ``LINENLOOP_ACTOR``."""
    return str(args.actor or os.environ.get("LINENLOOP_ACTOR", ""))


def _code_adapter(
    call: Callable[[Database, str, str], Row],
) -> Handler:
    """Adapt a ``(db, actor, code)`` domain call to a leaf handler."""

    def handle(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
        return call(db, actor_from(args), str(args.code)), 0

    return handle


def status_handler(fn: Callable[[Database, str, str, str], Row], status: str) -> Handler:
    return _code_adapter(lambda db, actor, code: fn(db, actor, code, status))


def arg_status_handler(fn: Callable[[Database, str, str, str], Row]) -> Handler:
    """Adapt a ``(db, actor, code, status)`` call taking ``--status``."""

    def handle(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
        return fn(db, actor_from(args), str(args.code), str(args.status)), 0

    return handle


def arg_status_extra_handler(
    fn: Callable[[Database, str, str, str, Any], Row], extra_attr: str
) -> Handler:
    """Like :func:`arg_status_handler` plus one trailing argument."""

    def handle(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
        extra = getattr(args, extra_attr)
        return fn(db, actor_from(args), str(args.code), str(args.status), extra), 0

    return handle


def fixed_status_extra_handler(
    fn: Callable[[Database, str, str, str, Any], Row],
    status: str,
    extra_attr: str,
    *,
    empty_default: bool = False,
) -> Handler:
    """Adapt a status verb carrying one trailing argument (reason, note...)."""

    def handle(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
        extra = getattr(args, extra_attr)
        if empty_default:
            extra = extra or ""
        return fn(db, actor_from(args), str(args.code), status, extra), 0

    return handle


def dated_status_handler(fn: Callable[..., Row], status: str) -> Handler:
    """Adapt a ``(db, actor, code, status, on=, settlement_ref=)`` decision."""

    def handle(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
        return fn(
            db,
            actor_from(args),
            args.code,
            status,
            on=args.on,
            settlement_ref=args.settlement_ref or "",
        ), 0

    return handle


def id_status_handler(fn: Callable[[Database, str, int, str], Row], status: str) -> Handler:
    """Adapt a ``(db, actor, id, status)`` decision to a leaf handler."""

    def handle(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
        return fn(db, actor_from(args), int(args.id), status), 0

    return handle


def scoped_status_handler(
    fn: Callable[[Database, str, str, str, str], Row], status: str, scope_attr: str
) -> Handler:
    """Adapt a ``(db, actor, scope, code, status)`` call to a leaf."""

    def handle(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
        scope = str(getattr(args, scope_attr))
        return fn(db, actor_from(args), scope, str(args.code), status), 0

    return handle


def code_handler(fn: Callable[[Database, str, str], Row]) -> Handler:
    return _code_adapter(fn)


def call_handler(
    fn: Callable[..., Any],
    *attrs: str,
    actor: bool = False,
    money: tuple[str | tuple[str, str], ...] = (),
    kw: dict[str, str] | None = None,
    money_kw: dict[str, tuple[str, str]] | None = None,
    negative_key: str | tuple[str, ...] | None = None,
    negative_unless_key: str | tuple[str, ...] | None = None,
    negative_rows: bool = False,
) -> Handler:
    """Adapt a domain call to a leaf by naming the arguments it takes.

    Most leaves are a positional forward: ``db``, the audit actor for
    mutations, then one parsed argument per domain parameter, with
    money strings parsed exactly to cents on the way. Naming the
    attributes as data replaces a hand-written forwarder per leaf;
    leaves with real logic (branching, reshaping) stay hand-written.

    ``negative_key`` names a result-dict flag that makes the answer
    exit 1 (the negative-answer convention), or a tuple path into
    nested result dicts; ``negative_rows`` does the same for a
    non-empty result list.
    """

    labels = {
        item[0] if isinstance(item, tuple) else item: item[1]
        if isinstance(item, tuple)
        else item.replace("_", " ")
        for item in money
    }

    def handle(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
        values = [
            parse_cents(getattr(args, attr), labels[attr])
            if attr in labels
            else getattr(args, attr)
            for attr in attrs
        ]
        kwargs: dict[str, Any] = {param: getattr(args, attr) for param, attr in (kw or {}).items()}
        for param, (attr, label) in (money_kw or {}).items():
            kwargs[param] = parse_cents(getattr(args, attr), label)
        result = fn(db, actor_from(args), *values, **kwargs) if actor else fn(db, *values, **kwargs)

        def flag(key: str | tuple[str, ...] | None) -> object:
            node: object = result
            for part in (key,) if isinstance(key, str) else key or ():
                if not isinstance(node, dict):
                    return None
                node = node.get(part)
            return node

        if negative_key is not None and flag(negative_key):
            return result, 1
        if negative_unless_key is not None and not flag(negative_unless_key):
            return result, 1
        if negative_rows and isinstance(result, list) and result:
            return result, 1
        return result, 0

    return handle


def register_status_verbs(
    group: SubParsers,
    noun: str,
    verbs: tuple[tuple[str, str], ...],
    fn: Callable[[Database, str, str, str], Row],
) -> None:
    """Register ``verb CODE`` leaves that move a record to a status."""
    for verb, status in verbs:
        leaf = add_leaf(group, verb, f"mark a {noun} {status}", status_handler(fn, status))
        leaf.add_argument("code")


def register_code_verbs(
    group: SubParsers,
    noun: str,
    verbs: tuple[tuple[str, Callable[[Database, str, str], Row]], ...],
) -> None:
    """Register ``verb CODE`` leaves for actor-and-code domain calls."""
    for verb, fn in verbs:
        leaf = add_leaf(group, verb, f"{verb} a {noun}", code_handler(fn))
        leaf.add_argument("code")


def code_leaf(
    group: SubParsers,
    verb: str,
    help_text: str,
    fn: Callable[[Database, str, str], Row],
) -> argparse.ArgumentParser:
    """Register ``verb CODE`` for an actor-and-code domain call."""
    return leaf(group, verb, help_text, code_handler(fn), "code")
