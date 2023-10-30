"""Platform CLI group: leaves, exit-1 negatives, file confinement."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import Cli

MANIFEST = json.dumps(
    {
        "code": "tidy",
        "name": "Tidy",
        "version": "1.0.0",
        "api_version": "1.2.0",
        "capabilities": ["transform_records"],
        "permissions": ["records:transform"],
        "hooks": [
            {
                "name": "clean",
                "event": "customer.created",
                "transform": "trim_fields",
                "params": {"fields": ["name"]},
            }
        ],
    }
)

DEFINITION = json.dumps(
    {
        "code": "hotels",
        "name": "Hotels",
        "target_entity": "customers",
        "source_format": "csv",
        "mapping": {
            "code": "Ref",
            "name": "Name",
            "kind": {"default": "hotel"},
        },
    }
)


def test_plugin_cli(cli: Cli) -> None:
    cli.ok("platform", "plugin-register", "--manifest", MANIFEST)
    cli.ok("platform", "plugin-list")
    cli.ok("platform", "plugin-show", "tidy")
    assert (
        cli("platform", "plugin-hook", "tidy", "clean", "--record", '{"name": " x "}') == 2
    )  # not enabled yet
    cli.ok("platform", "plugin-enable", "tidy")
    cli.ok("platform", "plugin-hook", "tidy", "clean", "--record", '{"name": " x "}')
    cli.ok("platform", "plugin-hook-runs", "tidy")
    cli.ok("platform", "plugin-events", "tidy")
    cli.ok("platform", "plugin-catalogue")
    cli.ok("platform", "plugin-disable", "tidy", "--reason", "pause")
    cli.ok("platform", "plugin-retire", "tidy")
    assert cli("platform", "plugin-show", "NOPE") == 2
    dangerous = json.dumps(
        {
            "code": "evil",
            "name": "E",
            "version": "1.0.0",
            "api_version": "1.2.0",
            "capabilities": ["filesystem"],
            "permissions": [],
            "hooks": [],
        }
    )
    assert cli("platform", "plugin-register", "--manifest", dangerous) == 2
    assert cli("platform", "plugin-register") == 2


def test_plugin_file_cli(cli: Cli, tmp_path: Path) -> None:
    (tmp_path / "manifest.json").write_text(MANIFEST, encoding="utf-8")
    cli.ok("platform", "plugin-register", "--file", "manifest.json", "--base", str(tmp_path))
    assert (
        cli("platform", "plugin-register", "--file", "../manifest.json", "--base", str(tmp_path))
        == 2
    )


def test_connector_cli(cli: Cli, tmp_path: Path) -> None:
    cli.ok("platform", "connector-create", "--definition", DEFINITION)
    (tmp_path / "hotels.csv").write_text("Ref,Name\nHTL-02,Seaside\nHTL-03,\n", encoding="utf-8")
    base = ["--base", str(tmp_path)]
    # Dry run with one bad row: exit 1, nothing created.
    assert cli("platform", "connector-run", "hotels", "hotels.csv", *base) == 1
    cli.ok("platform", "connector-runs", "--connector", "hotels")
    assert cli("platform", "connector-errors", "hotels-0001") == 1
    # Apply partial: also exit 1, good row commits.
    assert cli("platform", "connector-run", "hotels", "hotels.csv", "--mode", "apply", *base) == 1
    cli.ok("customer", "show", "HTL-02")
    # Clean file now applies with exit 0.
    (tmp_path / "clean.csv").write_text("Ref,Name\nHTL-04,Cliff\n", encoding="utf-8")
    cli.ok("platform", "connector-run", "hotels", "clean.csv", "--mode", "apply", *base)
    cli.ok("platform", "connector-list")
    cli.ok("platform", "connector-show", "hotels")
    cli.ok("platform", "connector-disable", "hotels")
    cli.ok(
        "platform",
        "connector-remap",
        "hotels",
        "--mapping",
        '{"code": "Ref", "name": "Name", "kind": {"default": "spa"}}',
    )
    cli.ok("platform", "connector-enable", "hotels")
    assert cli("platform", "connector-run", "hotels", "../hotels.csv", *base) == 2


def test_job_cli(cli: Cli) -> None:
    cli.ok("platform", "job-handlers")
    cli.ok(
        "platform", "job-preview", "--schedule", "30 2 * * mon", "--after", "2027-01-04T08:00:00"
    )
    assert cli("platform", "job-preview", "--schedule", "99 * * * *") == 2
    cli.ok(
        "platform",
        "job-create",
        "--code",
        "nightly",
        "--name",
        "Nightly",
        "--handler-kind",
        "health_snapshot",
        "--schedule",
        "30 2 * * *",
        "--now",
        "2027-01-04T08:00:00",
    )
    cli.ok("platform", "job-list")
    cli.ok("platform", "job-show", "nightly")
    assert cli("platform", "job-due", "--at", "2027-01-05T03:00:00") == 1
    cli.ok("platform", "job-run-due", "--at", "2027-01-05T03:00:00")
    cli.ok("platform", "job-runs", "--job", "nightly", "--status", "succeeded")
    assert cli("platform", "job-dead") == 0
    cli.ok("platform", "job-enqueue", "nightly", "--key", "manual-1", "--at", "2027-01-05T04:00:00")
    # Same idempotency key: same run, still exit 0.
    cli.ok("platform", "job-enqueue", "nightly", "--key", "manual-1", "--at", "2027-01-05T04:00:00")
    runs = cli("platform", "job-runs", "--job", "nightly")
    assert runs == 0
    cli.ok("platform", "job-pause", "nightly", "--now", "2027-01-05T04:00:00")
    cli.ok("platform", "job-resume", "nightly", "--now", "2027-01-05T04:00:00")
    cli.ok("platform", "job-retire", "nightly")


def test_job_failure_exit_codes(cli: Cli) -> None:
    cli.ok(
        "platform",
        "job-create",
        "--code",
        "broken",
        "--name",
        "Broken",
        "--handler-kind",
        "plugin_hook",
        "--schedule",
        "@daily",
        "--params",
        '{"plugin": "ghost", "hook": "h", "record": {}}',
        "--max-attempts",
        "1",
        "--now",
        "2027-01-04T08:00:00",
    )
    assert cli("platform", "job-run-due", "--at", "2027-01-05T00:00:00") == 1
    assert cli("platform", "job-dead") == 1
    cli.ok("platform", "job-runs", "--status", "dead")
    # Requeue the dead run (its code is derived from job + moment).
    cli.ok("platform", "job-requeue", "broken-20270105-000000", "--at", "2027-01-05T01:00:00")


def test_config_cli(cli: Cli, tmp_path: Path) -> None:
    cli.ok("platform", "config-export", "--out", "config.json", "--base", str(tmp_path))
    cli.ok("platform", "config-plan", "--file", "config.json", "--base", str(tmp_path))
    cli.ok("platform", "config-plans", "--status", "planned")
    cli.ok("platform", "config-show", "PLAN-0001")
    cli.ok("platform", "config-apply", "PLAN-0001")
    assert cli("platform", "config-apply", "PLAN-0001") == 2
    conflict = json.dumps(
        {
            "format": "linenloop-config",
            "version": 1,
            "tenant": None,
            "prune": False,
            "config": [{"key": "no.such", "scope": "global", "value": "1"}],
            "flags": [],
            "rate_cards": [],
        }
    )
    assert cli("platform", "config-plan", "--document", conflict) == 1
    assert cli("platform", "config-plan") == 2


def test_diagnostics_cli(cli: Cli, tmp_path: Path) -> None:
    # A fresh database has no backup/drill, so health is not ok and
    # the bundle command reports that with exit 1 while still
    # producing the bundle.
    assert cli("platform", "diagnostics-bundle") == 1
    cli.ok("platform", "diagnostics-list")
    cli.ok("platform", "diagnostics-show", "DIAG-0001")
    assert (
        cli("platform", "diagnostics-bundle", "--out", "bundle.json", "--base", str(tmp_path)) == 1
    )
    assert (tmp_path / "bundle.json").exists()
    assert (
        cli("platform", "diagnostics-bundle", "--out", "../bundle.json", "--base", str(tmp_path))
        == 2
    )
    assert cli("platform", "diagnostics-show", "NOPE") == 2
