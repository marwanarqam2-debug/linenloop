"""Command-line interface: parse, call the domain, format. Nothing else.

Handlers are thin by design -- every rule lives in a domain module so the
same behaviour is testable without a terminal. Output is text by default
and JSON with ``--json``. Exit codes follow the contract in
:mod:`linenloop.errors`: 0 answered, 1 negative/partial, 2 unusable input.
"""

from __future__ import annotations

import argparse
import importlib
import json
import logging
import os
import sys
import time
from collections.abc import Sequence

from linenloop import __version__
from linenloop.cli.common import Handler, actor_from, render
from linenloop.cli.registry import GROUPS
from linenloop.db import Database
from linenloop.errors import LinenloopError
from linenloop.observability import (
    LOG_FORMATS,
    LOG_LEVELS,
    configure_logging,
    get_logger,
    log_event,
)

# --- handlers ---------------------------------------------------------------


_PARSER_CACHE: dict[tuple[str, str, str, str], argparse.ArgumentParser] = {}


def _defaults() -> tuple[str, str, str]:
    return (
        os.environ.get("LINENLOOP_DB", "linenloop.db"),
        os.environ.get("LINENLOOP_LOG_LEVEL", "WARNING"),
        os.environ.get("LINENLOOP_LOG_FORMAT", "text"),
    )


def build_parser() -> argparse.ArgumentParser:
    """Build (or reuse) the full command parser.

    Registering ~800 leaves costs a few hundred milliseconds, which
    dominates repeated in-process invocations (tests, embedding).
    The parser is cached per environment-derived defaults; argparse
    parsing does not mutate the parser, so reuse is safe. Callers
    must not mutate the returned parser.
    """
    return _cached_parser("")


def _cached_parser(group: str) -> argparse.ArgumentParser:
    key = (*_defaults(), group)
    cached = _PARSER_CACHE.get(key)
    if cached is not None:
        return cached
    parser = _build_parser(key[:3], group or None)
    _PARSER_CACHE[key] = parser
    return parser


_VALUE_OPTIONS = ("--db", "--actor", "--log-level", "--log-format")


def _peek_group(argv: Sequence[str]) -> str:
    """The requested command group, or "" to build the full parser.

    Only a plain known group word qualifies; help, version, unknown
    options and unknown groups take the full parser so their output
    and error messages are exactly the documented ones.
    """
    skip_next = False
    for word in argv:
        if skip_next:
            skip_next = False
        elif word in _VALUE_OPTIONS:
            skip_next = True
        elif word.startswith(tuple(f"{opt}=" for opt in _VALUE_OPTIONS)) or word == "--json":
            continue
        elif word.startswith("-"):
            return ""
        else:
            return word if word in GROUPS else ""
    return ""


def _build_parser(
    defaults: tuple[str, str, str], only_group: str | None = None
) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="linenloop",
        description="Operations CLI for industrial linen rental and commercial laundry",
    )
    parser.add_argument("--version", action="version", version=f"linenloop {__version__}")
    parser.add_argument(
        "--db",
        default=defaults[0],
        help="SQLite database path (default: %(default)s)",
    )
    parser.add_argument(
        "--actor", default="", help="who is making this change (recorded in the audit trail)"
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument(
        "--log-level",
        default=defaults[1],
        choices=LOG_LEVELS,
        help="diagnostic log level on stderr (default: %(default)s)",
    )
    parser.add_argument(
        "--log-format",
        default=defaults[2],
        choices=LOG_FORMATS,
        help="diagnostic log format: text or json (default: %(default)s)",
    )
    groups = parser.add_subparsers(dest="group", required=True)
    if only_group is None:
        seen: set[tuple[str, str]] = set()
        for module_name, register_name, _help in GROUPS.values():
            if (module_name, register_name) in seen:
                continue
            seen.add((module_name, register_name))
            module = importlib.import_module(f"linenloop.cli.{module_name}")
            getattr(module, register_name)(groups)
    else:
        owner = GROUPS[only_group][:2]
        registered = False
        for name, (module_name, register_name, help_text) in GROUPS.items():
            if (module_name, register_name) != owner:
                groups.add_parser(name, help=help_text)
            elif not registered:
                module = importlib.import_module(f"linenloop.cli.{module_name}")
                getattr(module, register_name)(groups)
                registered = True
    return parser


def _command_label(args: argparse.Namespace) -> str:
    group = str(args.group)
    leaf = str(args.leaf)
    return group if group == leaf else f"{group} {leaf}"


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = _cached_parser(_peek_group(argv))
    args = parser.parse_args(argv)
    handler: Handler = args.handler
    configure_logging(args.log_level, args.log_format)
    logger = get_logger("cli")
    label = _command_label(args)
    started = time.monotonic()
    db: Database | None = None
    try:
        db = Database(args.db)
        db.migrate()
        value, status = handler(db, args)
    except LinenloopError as exc:
        log_event(
            logger,
            logging.WARNING,
            "command.failed",
            f"{label} failed: {exc.message}",
            command=label,
            actor=actor_from(args),
            exit_status=exc.exit_status,
            duration_ms=round((time.monotonic() - started) * 1000, 3),
            error_code=exc.code,
        )
        if args.json:
            print(json.dumps({"error": exc.code, "message": exc.message}), file=sys.stderr)
        else:
            print(f"error[{exc.code}]: {exc.message}", file=sys.stderr)
        return exc.exit_status
    except Exception as exc:
        # Unexpected defects are recorded for error tracking, logged with
        # a traceback and re-raised: masking them as a tidy exit code
        # would hide bugs from operators.
        if db is not None:
            from linenloop.error_tracking import record_error

            try:
                record_error(db, label, actor_from(args), exc)
            except Exception:
                logger.exception("could not record error event for %s", label)
        logger.exception(
            "unexpected failure in %s", label, extra={"event": "command.crashed", "command": label}
        )
        raise
    finally:
        if db is not None:
            db.close()
    log_event(
        logger,
        logging.INFO,
        "command.completed",
        f"{label} completed",
        command=label,
        actor=actor_from(args),
        exit_status=status,
        duration_ms=round((time.monotonic() - started) * 1000, 3),
    )
    render(value, args.json)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
