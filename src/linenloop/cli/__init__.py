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

from linenloop import __version__
from linenloop.cli import (
    access,
    accounts,
    analytics,
    api_admin,
    approvals,
    audit_mgmt,
    bcp,
    care_education,
    catalogue,
    catering,
    commercial,
    compliance,
    compliance_cal,
    customer_care,
    dataplat,
    energy,
    esg,
    events,
    facilities,
    finance,
    fleet,
    franchise,
    healthcare,
    hospitality,
    insurance,
    interchange,
    logistics,
    maritime,
    operations,
    people,
    pieces,
    planning,
    platform,
    production,
    production_labour,
    production_oee,
    purchasing,
    quality,
    resilience,
    risk,
    simulation,
    sourcing,
    stores,
    subcontract,
    success,
    supply_chain,
    sustainability,
    system,
    telemetry,
    tenancy,
    tenders,
    treasury,
    workflow,
    workforce,
    workshop,
    workwear,
)
from linenloop.cli.common import Handler, actor_from, render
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


_PARSER_CACHE: dict[tuple[str, str, str], argparse.ArgumentParser] = {}


def build_parser() -> argparse.ArgumentParser:
    """Build (or reuse) the full command parser.

    Registering ~800 leaves costs a few hundred milliseconds, which
    dominates repeated in-process invocations (tests, embedding).
    The parser is cached per environment-derived defaults; argparse
    parsing does not mutate the parser, so reuse is safe. Callers
    must not mutate the returned parser.
    """
    key = (
        os.environ.get("LINENLOOP_DB", "linenloop.db"),
        os.environ.get("LINENLOOP_LOG_LEVEL", "WARNING"),
        os.environ.get("LINENLOOP_LOG_FORMAT", "text"),
    )
    cached = _PARSER_CACHE.get(key)
    if cached is not None:
        return cached
    parser = _build_parser(key)
    _PARSER_CACHE[key] = parser
    return parser


def _build_parser(defaults: tuple[str, str, str]) -> argparse.ArgumentParser:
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

    system.register_top(groups)

    catalogue.register(groups)
    facilities.register(groups)
    workshop.register(groups)
    planning.register(groups)
    operations.register(groups)
    accounts.register(groups)
    people.register(groups)
    compliance.register(groups)
    purchasing.register(groups)
    commercial.register(groups)
    telemetry.register(groups)
    pieces.register(groups)
    customer_care.register(groups)
    finance.register(groups)
    sustainability.register(groups)
    access.register(groups)
    api_admin.register(groups)
    stores.register(groups)
    interchange.register(groups)
    workflow.register(groups)
    approvals.register(groups)
    simulation.register(groups)
    dataplat.register(groups)
    quality.register(groups)
    logistics.register(groups)
    fleet.register(groups)
    resilience.register(groups)
    subcontract.register(groups)
    tenancy.register(groups)
    sourcing.register(groups)
    production.register(groups)
    production_labour.register(groups)
    production_oee.register(groups)
    success.register(groups)
    risk.register(groups)
    bcp.register(groups)
    insurance.register(groups)
    audit_mgmt.register(groups)
    compliance_cal.register(groups)
    analytics.register(groups)
    energy.register(groups)
    workforce.register(groups)
    tenders.register(groups)
    platform.register(groups)
    healthcare.register(groups)
    hospitality.register(groups)
    workwear.register(groups)
    supply_chain.register(groups)
    treasury.register(groups)
    catering.register(groups)
    care_education.register(groups)
    franchise.register(groups)
    esg.register(groups)
    maritime.register(groups)
    events.register(groups)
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
