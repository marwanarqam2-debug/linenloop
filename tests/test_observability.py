import io
import json
import logging
from pathlib import Path

import pytest

from linenloop.cli import main
from linenloop.errors import ValidationError
from linenloop.observability import JsonFormatter, configure_logging, get_logger, log_event


def test_json_formatter_emits_structured_fields() -> None:
    stream = io.StringIO()
    logger = configure_logging("INFO", "json", stream=stream)
    log_event(
        logger,
        logging.INFO,
        "command.completed",
        "customer list completed",
        command="customer list",
        actor="sam",
        exit_status=0,
        duration_ms=1.5,
    )
    payload = json.loads(stream.getvalue())
    assert payload["level"] == "INFO"
    assert payload["logger"] == "linenloop"
    assert payload["event"] == "command.completed"
    assert payload["command"] == "customer list"
    assert payload["actor"] == "sam"
    assert payload["exit_status"] == 0
    assert payload["timestamp"].endswith("+00:00")


def test_text_formatter_is_human_readable() -> None:
    stream = io.StringIO()
    logger = configure_logging("WARNING", "text", stream=stream)
    logger.warning("disk almost full")
    line = stream.getvalue()
    assert "WARNING" in line
    assert "disk almost full" in line
    assert not line.lstrip().startswith("{")


def test_configure_logging_rejects_unknown_level_and_format() -> None:
    with pytest.raises(ValidationError):
        configure_logging("chatty", "text")
    with pytest.raises(ValidationError):
        configure_logging("INFO", "yaml")


def test_configure_logging_replaces_handlers_instead_of_stacking() -> None:
    first, second = io.StringIO(), io.StringIO()
    configure_logging("INFO", "text", stream=first)
    logger = configure_logging("INFO", "text", stream=second)
    logger.info("once only")
    assert first.getvalue() == ""
    assert second.getvalue().count("once only") == 1


def test_log_event_refuses_unknown_fields() -> None:
    logger = configure_logging("INFO", "json", stream=io.StringIO())
    with pytest.raises(ValidationError):
        log_event(logger, logging.INFO, "x", "msg", customer_name="secret")


def test_get_logger_namespaces_children() -> None:
    assert get_logger("db").name == "linenloop.db"
    assert get_logger("linenloop.db").name == "linenloop.db"


def test_json_formatter_includes_exception() -> None:
    record = logging.LogRecord("linenloop", logging.ERROR, __file__, 1, "boom", (), None)
    try:
        raise RuntimeError("kaput")
    except RuntimeError:
        import sys

        record.exc_info = sys.exc_info()
    payload = json.loads(JsonFormatter().format(record))
    assert "kaput" in payload["exception"]


def test_cli_json_logging_goes_to_stderr_not_stdout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "plant.db"
    status = main(
        ["--db", str(db), "--actor", "sam", "--log-level", "INFO", "--log-format", "json", "init"]
    )
    captured = capsys.readouterr()
    assert status == 0
    assert "schema_version=1" in captured.out
    events = [json.loads(line) for line in captured.err.splitlines() if line.strip()]
    completed = [e for e in events if e.get("event") == "command.completed"]
    assert completed and completed[0]["command"] == "init"
    assert completed[0]["exit_status"] == 0


def test_cli_default_logging_is_quiet(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "plant.db"
    assert main(["--db", str(db), "--actor", "sam", "init"]) == 0
    assert capsys.readouterr().err == ""


def test_cli_failed_command_logs_warning_with_error_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "plant.db"
    status = main(
        ["--db", str(db), "--log-level", "INFO", "--log-format", "json", "customer", "show", "NOPE"]
    )
    captured = capsys.readouterr()
    assert status == 2
    events = []
    for line in captured.err.splitlines():
        if line.strip().startswith("{"):
            events.append(json.loads(line))
    failed = [e for e in events if e.get("event") == "command.failed"]
    assert failed and failed[0]["error_code"] == "not_found"
    assert failed[0]["command"] == "customer show"
