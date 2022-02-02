"""Command-line interface: parse, call the domain, format. Nothing else.

Handlers are thin by design -- every rule lives in a domain module so the
same behaviour is testable without a terminal. Output is text by default
and JSON with ``--json``. Exit codes follow the contract in
:mod:`linenloop.errors`: 0 answered, 1 negative/partial, 2 unusable input.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections.abc import Sequence
from typing import Any

from linenloop import __version__
from linenloop.cli import accounts, catalogue, operations, system
from linenloop.cli.common import Handler, actor_from, add_leaf, render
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


def _init(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    return {"database": str(db.path), "schema_version": db.migrate()}, 0


def _doctor(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    integrity = db.query_one("PRAGMA integrity_check")
    ok = integrity is not None and next(iter(integrity.values())) == "ok"
    counts = {}
    for table in ("customers", "items", "contracts", "deliveries", "invoices"):
        row = db.query_one(f"SELECT COUNT(*) AS n FROM {table}")  # noqa: S608
        counts[table] = int(row["n"]) if row else 0
    return {"integrity": "ok" if ok else "FAILED", "counts": counts}, 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="linenloop",
        description="Operations CLI for industrial linen rental and commercial laundry",
    )
    parser.add_argument("--version", action="version", version=f"linenloop {__version__}")
    parser.add_argument(
        "--db",
        default=os.environ.get("LINENLOOP_DB", "linenloop.db"),
        help="SQLite database path (default: %(default)s)",
    )
    parser.add_argument(
        "--actor", default="", help="who is making this change (recorded in the audit trail)"
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument(
        "--log-level",
        default=os.environ.get("LINENLOOP_LOG_LEVEL", "WARNING"),
        choices=LOG_LEVELS,
        help="diagnostic log level on stderr (default: %(default)s)",
    )
    parser.add_argument(
        "--log-format",
        default=os.environ.get("LINENLOOP_LOG_FORMAT", "text"),
        choices=LOG_FORMATS,
        help="diagnostic log format: text or json (default: %(default)s)",
    )
    groups = parser.add_subparsers(dest="group", required=True)

    add_leaf(groups, "init", "create or migrate the database", _init)
    add_leaf(groups, "doctor", "check database integrity and record counts", _doctor)

    catalogue.register(groups)
    operations.register(groups)
    accounts.register(groups)
    system.register_reports(groups)
    return parser


def _command_label(args: argparse.Namespace) -> str:
    group = str(args.group)
    leaf = str(args.leaf)
    return group if group == leaf else f"{group} {leaf}"


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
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
    except Exception:
        # Unexpected defects are logged with a traceback and re-raised:
        # masking them as a tidy exit code would hide bugs from operators.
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
