"""Compact leaf-spec DSL for CLI registration.

Split from :mod:`linenloop.cli.common` (rendering and handlers) at
the registration seam: a leaf's argument list is data here, so a
command group module states its leaves in one table instead of
repeating ``add_argument`` blocks. ``common`` re-exports these
names; group modules import from either.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, cast

from linenloop.db import Database, Row

Handler = Callable[[Database, argparse.Namespace], tuple[Any, int]]
if TYPE_CHECKING:
    SubParsers = argparse._SubParsersAction[Any]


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


LIMIT_ARG = integer("--limit", 500)
PERIOD_ARGS = (required("--period-start"), required("--period-end"))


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
