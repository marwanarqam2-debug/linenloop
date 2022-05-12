from __future__ import annotations

from conftest import Cli, seed_contract_stock
from linenloop import error_tracking
from linenloop.db import Database
from linenloop.metrics import metrics_text
from linenloop.migrations import MIGRATIONS


def test_metrics_exposition(db: Database) -> None:
    seed_contract_stock(db)
    text = metrics_text(db)
    assert "# TYPE linenloop_stock_pieces gauge" in text
    assert 'linenloop_stock_pieces{location="plant"} 100' in text
    assert f"linenloop_schema_version {MIGRATIONS[-1][0]}" in text
    assert "linenloop_error_events_open 0" in text


def test_error_events_group_and_resolve(db: Database) -> None:
    first = error_tracking.record_error(db, "invoice issue", "sam", RuntimeError("boom"))
    second = error_tracking.record_error(db, "invoice issue", "pat", RuntimeError("boom"))
    assert first["id"] == second["id"]
    assert second["occurrences"] == 2
    assert len(error_tracking.list_error_events(db)) == 1
    resolved = error_tracking.resolve_error_event(db, "sam", int(first["id"]))
    assert resolved["status"] == "resolved"
    assert error_tracking.list_error_events(db) == []


def test_error_webhook_payload(db: Database) -> None:
    sent: dict[str, object] = {}

    class Response:
        status = 204

        def __enter__(self) -> Response:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def opener(request: object, timeout: int = 0) -> Response:
        sent["url"] = request.full_url  # type: ignore[attr-defined]
        sent["body"] = request.data  # type: ignore[attr-defined]
        return Response()

    error_tracking.record_error(
        db,
        "csv import",
        "sam",
        ValueError("bad row"),
        webhook_url="https://example.invalid/hook",
        opener=opener,
    )
    assert sent["url"] == "https://example.invalid/hook"
    assert b'"error_type": "ValueError"' in sent["body"]  # type: ignore[operator]


def test_metrics_and_errors_cli(cli: Cli) -> None:
    cli.ok("init")
    cli.ok("metrics")
    cli.ok("errors", "list")
