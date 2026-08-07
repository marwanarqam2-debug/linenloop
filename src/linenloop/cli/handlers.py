"""Handler adapters: domain calls shaped into CLI leaves.

Split from :mod:`linenloop.cli.common` (rendering and argument
parsing) at the seam between showing a result and producing one.
Every adapter returns ``(value, exit_status)`` under the contract
in :mod:`linenloop.errors`: 0 answered, 1 negative or partial,
2 unusable input. ``call_handler`` is the workhorse -- naming the
arguments as data replaces a hand-written forwarder per leaf --
and the status/code adapters cover the coded-entity verbs.
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from linenloop.cli.spec import Handler, add_leaf, leaf

if TYPE_CHECKING:
    SubParsers = argparse._SubParsersAction[Any]
from linenloop.db import Database, Row
from linenloop.money import parse_cents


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
