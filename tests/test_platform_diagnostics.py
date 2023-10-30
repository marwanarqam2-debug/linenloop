"""Diagnostics bundle redaction, health checks, export exactness."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import ACTOR, make_customer
from linenloop import diagnostics, jobs, plugins
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.export_spec_platform import TABLES as PLATFORM_TABLES
from linenloop.health_platform import platform_health_checks
from linenloop.migrations_platform import PLATFORM_MIGRATIONS
from linenloop.tenancy_config import set_config_value
from linenloop.webhooks import create_subscription


def test_migration_and_export_spec_shape(db: Database) -> None:
    assert [version for version, _ in PLATFORM_MIGRATIONS] == [39]
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert set(PLATFORM_TABLES) <= tables
    for table, columns in PLATFORM_TABLES.items():
        actual = tuple(str(row["name"]) for row in db.query(f"PRAGMA table_info({table})"))
        assert actual == columns, table


def test_platform_health_clean(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = platform_health_checks(db, tables)
    assert len(checks) == 13
    assert all(check["status"] == "ok" for check in checks)
    assert platform_health_checks(db, set()) == []


def test_platform_health_dirty(db: Database) -> None:
    # States the domain refuses to create, inserted raw on purpose:
    # a dead-lettered run (warn) and broken connector counts (fail).
    job = jobs.create_job(
        db,
        ACTOR,
        "j1",
        "Job",
        "health_snapshot",
        "@daily",
        now="2027-01-04T08:00:00",
    )
    with db.write():
        db.execute(
            "INSERT INTO job_runs (code, job_id, scheduled_for, idempotency_key,"
            " status, attempt, available_at, actor, created_at)"
            " VALUES ('j1-dead', ?, '2027-01-04T00:00:00', 'k', 'dead', 3,"
            " '2027-01-04T00:00:00', 'sam', '2027-01-04T00:00:00')",
            (job["id"],),
        )
        db.execute(
            "INSERT INTO connectors (code, name, target_entity, source_format,"
            " mapping, created_by, created_at, updated_at)"
            " VALUES ('c1', 'C', 'customers', 'csv', '{}', 'sam', 'x', 'x')"
        )
        connector_id = db.query_one("SELECT id FROM connectors WHERE code = 'c1'")["id"]
        db.execute(
            "INSERT INTO connector_runs (code, connector_id, mode, source_sha256,"
            " status, rows_total, rows_ok, rows_failed, actor, started_at,"
            " finished_at)"
            " VALUES ('c1-0001', ?, 'apply', 'x', 'ok', 5, 1, 1, 'sam', 'x', 'x')",
            (connector_id,),
        )
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    by_name = {c["name"]: c["status"] for c in platform_health_checks(db, tables)}
    assert by_name["job_runs_dead_lettered"] == "warn"
    assert by_name["connector_runs_counts_add_up"] == "fail"


def test_bundle_sections_and_versions(db: Database) -> None:
    make_customer(db)
    bundle = diagnostics.create_bundle(db, ACTOR)
    assert bundle["code"] == "DIAG-0001"
    assert bundle["format"] == "linenloop-diagnostics"
    assert bundle["versions"]["schema"] >= 35
    assert bundle["counts"]["customers"] == 1
    assert bundle["counts"]["plugins"] == 0
    assert bundle["platform"]["jobs"] == {}
    assert "health" in bundle and "checks" in bundle["health"]
    stored = diagnostics.get_bundle(db, "DIAG-0001")
    assert stored["counts"]["customers"] == 1
    listing = diagnostics.list_bundles(db)
    assert listing[0]["code"] == "DIAG-0001"
    assert "document" not in listing[0]


def test_bundle_redacts_secrets_and_pii(db: Database) -> None:
    make_customer(db, email="jo@example.com", address="1 Secret Lane")
    create_subscription(
        db,
        ACTOR,
        "hook-1",
        "https://example.com/hook",
        "customer.created",
        secret="super-secret-value-123",  # noqa: S106
    )
    set_config_value(db, ACTOR, "documents.footer_text", "Call jo@example.com")
    with db.write():
        db.execute(
            "INSERT INTO error_events (fingerprint, command, actor, error_type,"
            " message, status, occurrences, first_seen_at, last_seen_at)"
            " VALUES ('fp1', 'customer add', 'sam', 'ValueError',"
            " 'failed for jo@example.com with Bearer abcdefgh12345678', 'open', 2,"
            " '2027-01-01T00:00:00', '2027-01-02T00:00:00')"
        )
    bundle = diagnostics.create_bundle(db, ACTOR)
    text = json.dumps(bundle)
    assert "super-secret-value-123" not in text
    assert "jo@example.com" not in text
    assert "1 Secret Lane" not in text
    assert "abcdefgh12345678" not in text
    assert bundle["redaction_count"] >= 2
    # Config keys/scopes are present; values are not.
    assert {"key": "documents.footer_text", "scope": "global"} in bundle["config"]["keys"]
    assert bundle["recent_errors"][0]["error_type"] == "ValueError"
    assert "actor" not in bundle["recent_errors"][0]


def test_bundle_recent_errors_bound(db: Database) -> None:
    with pytest.raises(ValidationError, match="recent errors"):
        diagnostics.create_bundle(db, ACTOR, recent_errors=101)
    bundle = diagnostics.create_bundle(db, ACTOR, recent_errors=0)
    assert bundle["recent_errors"] == []


def test_write_bundle_file_confined_and_0600(db: Database, tmp_path: Path) -> None:
    result = diagnostics.write_bundle_file(db, ACTOR, "bundle.json", tmp_path)
    assert result["code"] == "DIAG-0001"
    path = tmp_path / "bundle.json"
    assert path.stat().st_mode & 0o777 == 0o600
    assert json.loads(path.read_text(encoding="utf-8"))["code"] == "DIAG-0001"
    with pytest.raises(ValidationError, match="already exists"):
        diagnostics.write_bundle_file(db, ACTOR, "bundle.json", tmp_path)
    with pytest.raises(ValidationError, match="escapes its base"):
        diagnostics.write_bundle_file(db, ACTOR, "../bundle.json", tmp_path)


def test_bundle_platform_counts(db: Database) -> None:
    plugins.register_plugin(
        db,
        ACTOR,
        {
            "code": "p1",
            "name": "P",
            "version": "1.0.0",
            "api_version": "1.2.0",
            "capabilities": ["read_items"],
            "permissions": ["items:read"],
            "hooks": [],
        },
    )
    bundle = diagnostics.create_bundle(db, ACTOR)
    assert bundle["platform"]["plugins"] == {"registered": 1}
    assert bundle["counts"]["plugins"] == 1
