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
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, cast

from linenloop.db import Database, Row
from linenloop.errors import ValidationError
from linenloop.money import format_cents, parse_cents

Handler = Callable[[Database, argparse.Namespace], tuple[Any, int]]
Args = argparse.Namespace
Result = tuple[Any, int]
if TYPE_CHECKING:
    SubParsers = argparse._SubParsersAction[Any]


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


def add_group(groups: SubParsers, name: str, help_text: str) -> SubParsers:
    """Register a command group whose leaves are added by its module."""
    sub = groups.add_parser(name, help=help_text).add_subparsers(dest="command", required=True)
    return cast("SubParsers", sub)


def add_leaf(
    sub: SubParsers, name: str, help_text: str, handler: Handler
) -> argparse.ArgumentParser:
    child: argparse.ArgumentParser = sub.add_parser(name, help=help_text)
    child.set_defaults(handler=handler, leaf=name)
    return child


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


# One argument in a leaf spec: a bare name ("code", "--plant"), or a
# (name, options) pair, or ((names...), options) for dest/help overrides.
ArgSpec = str | tuple[str, dict[str, Any]] | tuple[tuple[str, ...], dict[str, Any]]


def leaf(
    sub: SubParsers, name: str, help_text: str, handler: Handler, *args: ArgSpec
) -> argparse.ArgumentParser:
    """Register a leaf and its arguments from a compact spec.

    Registration used to repeat ``p = add_leaf(...); p.add_argument(...)``
    blocks whose only content was the argument list; the spec keeps that
    list as data in one place per command.
    """
    child = add_leaf(sub, name, help_text, handler)
    for spec in args:
        if isinstance(spec, str):
            child.add_argument(spec)
        elif isinstance(spec[0], tuple):
            child.add_argument(*spec[0], **spec[1])
        else:
            child.add_argument(spec[0], **spec[1])
    return child


def required(name: str) -> ArgSpec:
    return (name, {"required": True})


def integer(name: str, default: int | None = None) -> ArgSpec:
    options: dict[str, Any] = {"type": int}
    if default is None:
        options["required"] = True
    else:
        options["default"] = default
    return (name, options)


def floating(name: str, required: bool = False) -> ArgSpec:
    """A float argument (coordinates); required only when asked."""
    options: dict[str, Any] = {"type": float}
    if required:
        options["required"] = True
    return (name, options)


def flag(name: str, help_text: str = "") -> ArgSpec:
    options: dict[str, Any] = {"action": "store_true"}
    if help_text:
        options["help"] = help_text
    return (name, options)


def defaulted(name: str, default: str) -> ArgSpec:
    return (name, {"default": default})


def spec(*parts: str) -> tuple[ArgSpec, ...]:
    """Parse a compact leaf argument spec into ``ArgSpec`` values.

    Leaf tables used to spell every argument as a ``req("--code")``
    call on its own line; a whole leaf's arguments now fit in one
    string, which is the catalogue shape the tables want. Words are
    space-separated: ``=code`` is a positional, ``code!`` a required
    ``--code``, ``code`` an optional one, ``qty:int!`` / ``qty:int``
    / ``qty:int=5`` an integer (required / optional / defaulted),
    ``rate:float!`` a required float, ``active:flag`` a boolean
    flag, ``status:default=open`` a defaulted string, ``@limit`` the
    standard limit and ``@period`` the standard period pair. An
    unknown word shape is a programming error, raised loudly at
    registration time rather than silently mis-registering a leaf.
    """
    args: list[ArgSpec] = []
    for word in " ".join(parts).split():
        if word == "@limit":
            args.append(LIMIT_ARG)
        elif word == "@period":
            args.extend(PERIOD_ARGS)
        elif word.startswith("="):
            args.append(word[1:])
        elif ":int" in word:
            name, _, rest = word.partition(":int")
            if rest == "!":
                args.append(integer(f"--{name}"))
            elif rest == "":
                args.append((f"--{name}", {"type": int}))
            elif rest.startswith("="):
                args.append(integer(f"--{name}", int(rest[1:])))
            else:
                raise ValueError(f"bad int spec word: {word!r}")
        elif ":float" in word:
            name, _, rest = word.partition(":float")
            if rest not in ("", "!"):
                raise ValueError(f"bad float spec word: {word!r}")
            args.append(floating(f"--{name}", required=rest == "!"))
        elif word.endswith(":flag"):
            args.append(flag(f"--{word[: -len(':flag')]}"))
        elif ":default=" in word:
            name, _, default = word.partition(":default=")
            args.append(defaulted(f"--{name}", default))
        elif word.endswith("!"):
            args.append(required(f"--{word[:-1]}"))
        elif ":" in word or word.startswith("-"):
            raise ValueError(f"bad spec word: {word!r}")
        else:
            args.append(f"--{word}")
    return tuple(args)


def show_leaf(
    group: SubParsers, noun: str, getter: Callable[[Database, str], Row]
) -> argparse.ArgumentParser:
    """Register ``show CODE`` for a coded entity."""
    return leaf(group, "show", f"show one {noun}", lambda db, a: (getter(db, a.code), 0), "code")


def period_leaf(
    group: SubParsers,
    name: str,
    help_text: str,
    fn: Callable[[Database, str, str], Any],
) -> argparse.ArgumentParser:
    """Register a period report leaf with the standard period flags."""
    return leaf(
        group,
        name,
        help_text,
        lambda db, a: (fn(db, a.period_start, a.period_end), 0),
        required("--period-start"),
        required("--period-end"),
    )


def code_leaf(
    group: SubParsers,
    verb: str,
    help_text: str,
    fn: Callable[[Database, str, str], Row],
) -> argparse.ArgumentParser:
    """Register ``verb CODE`` for an actor-and-code domain call."""
    return leaf(group, verb, help_text, code_handler(fn), "code")


def list_leaf(
    group: SubParsers, help_text: str, handler: Handler, *flags: str
) -> argparse.ArgumentParser:
    """Register ``list`` with filter flags and the standard limit."""
    return leaf(group, "list", help_text, handler, *flags, integer("--limit", 500))


def leaves(
    group: SubParsers,
    *specs: tuple[str, str, Handler, tuple[ArgSpec, ...]],
) -> None:
    """Register several leaves from a table of (verb, help, handler, args)."""
    for verb, help_text, handler, args in specs:
        leaf(group, verb, help_text, handler, *args)


def register_table(
    group: SubParsers, table: dict[str, tuple[str, Handler, tuple[ArgSpec, ...]]]
) -> None:
    """Register leaves from a verb -> (help, handler, args) table.

    The dict form keeps one command per line at the call site, which
    reads as the command catalogue it is; ``leaves`` remains for
    callers building specs dynamically.
    """
    for verb, (help_text, handler, args) in table.items():
        leaf(group, verb, help_text, handler, *args)


def negative(rows: Sequence[object]) -> tuple[Sequence[object], int]:
    """Exit 1 when a report has rows: the negative-answer convention."""
    return rows, 1 if rows else 0


LIMIT_ARG = integer("--limit", 500)
PERIOD_ARGS = (required("--period-start"), required("--period-end"))
