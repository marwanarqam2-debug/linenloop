"""Structured logging for operators running Linenloop unattended.

The domain never prints. Diagnostics go through the ``linenloop`` logger
tree so a scheduler or container runtime can capture them separately from
command output on stdout. Two formats are supported: human-readable text
for a terminal, and one JSON object per line for log aggregation. The
level and format come from CLI flags or environment variables; the domain
modules only ever call :func:`get_logger`.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from typing import IO, Any

from linenloop.errors import ValidationError

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
LOG_FORMATS = ("text", "json")
ROOT_LOGGER = "linenloop"

# Extra fields a log call may attach; kept as a closed list so the JSON
# shape stays stable for downstream parsers instead of drifting per call.
_EVENT_FIELDS = ("event", "command", "actor", "exit_status", "duration_ms", "error_code")


class JsonFormatter(logging.Formatter):
    """Render each record as a single-line JSON object."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in _EVENT_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, sort_keys=True)


def configure_logging(
    level: str = "WARNING", log_format: str = "text", stream: IO[str] | None = None
) -> logging.Logger:
    """Configure the ``linenloop`` logger tree; safe to call repeatedly.

    Replacing (rather than stacking) handlers matters because the CLI entry
    point runs once per process in production but many times in one test
    process, and stacked handlers would duplicate every line.
    """
    cleaned_level = level.strip().upper()
    if cleaned_level not in LOG_LEVELS:
        raise ValidationError(f"log level must be one of {', '.join(LOG_LEVELS)}: {level!r}")
    cleaned_format = log_format.strip().lower()
    if cleaned_format not in LOG_FORMATS:
        raise ValidationError(f"log format must be one of {', '.join(LOG_FORMATS)}: {log_format!r}")
    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    if cleaned_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logger = logging.getLogger(ROOT_LOGGER)
    logger.handlers = [handler]
    logger.setLevel(cleaned_level)
    logger.propagate = False
    return logger


def get_logger(name: str) -> logging.Logger:
    """A child of the ``linenloop`` logger, e.g. ``get_logger("db")``."""
    if name == ROOT_LOGGER or name.startswith(ROOT_LOGGER + "."):
        return logging.getLogger(name)
    return logging.getLogger(f"{ROOT_LOGGER}.{name}")


def log_event(logger: logging.Logger, level: int, event: str, message: str, **fields: Any) -> None:
    """Log ``message`` with structured ``fields`` from the closed field list.

    Unknown field names are refused rather than silently dropped, so a
    typo at a call site cannot quietly lose the field an operator's log
    query depends on.
    """
    unknown = set(fields) - set(_EVENT_FIELDS)
    if unknown:
        raise ValidationError(f"unknown log field(s): {sorted(unknown)}")
    logger.log(level, message, extra={"event": event, **fields})
