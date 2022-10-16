"""CLI leaves for user/role/apikey/webhook/api groups.

Exit-code contract: 0 answered, 1 negative report, 2 unusable input
(the CLI fixture returns the status; ``ok`` asserts 0).
"""

from __future__ import annotations

import json
from pathlib import Path

from conftest import Cli


def seed_admin(cli: Cli) -> None:
    cli.ok("user", "add", "--code", "ada", "--name", "Ada", "--password", "Correct-Horse-9")
    cli.ok("role", "seed-defaults")
    cli.ok("role", "assign", "admin", "--user", "ada")


def test_user_lifecycle(cli: Cli) -> None:
    cli.ok(
        "user",
        "add",
        "--code",
        "ada",
        "--name",
        "Ada",
        "--email",
        "ada@example.com",
        "--password",
        "Correct-Horse-9",
    )
    cli.ok("user", "show", "ada")
    cli.ok("user", "list")
    cli.ok("user", "list", "--status", "active")
    assert cli("user", "add", "--code", "ada", "--name", "Again") == 2
    assert cli("user", "show", "ghost") == 2
    cli.ok(
        "user", "authenticate", "ada", "--password", "Correct-Horse-9", "--at", "2027-03-01T09:00"
    )
    assert (
        cli(
            "user", "authenticate", "ada", "--password", "Wrong-Horse-9", "--at", "2027-03-01T09:01"
        )
        == 1
    )
    cli.ok("user", "passwd", "ada", "--password", "New-Password-42")
    assert cli("user", "passwd", "ada", "--password", "weak") == 2
    cli.ok("user", "update", "ada", "--name", "Ada L.")
    cli.ok("user", "disable", "ada")
    assert (
        cli(
            "user",
            "authenticate",
            "ada",
            "--password",
            "New-Password-42",
            "--at",
            "2027-03-01T10:00",
        )
        == 1
    )
    cli.ok("user", "enable", "ada")
    assert cli("user", "unlock", "ada") == 2  # not locked


def test_role_flow(cli: Cli) -> None:
    seed_admin(cli)
    cli.ok("role", "list")
    cli.ok("role", "show", "admin")
    cli.ok("role", "permissions")
    cli.ok("role", "effective", "--user", "ada")
    cli.ok("role", "matrix")
    cli.ok("role", "add", "--code", "ops", "--name", "Operations")
    cli.ok("role", "grant", "ops", "--permission", "deliveries.write")
    assert cli("role", "grant", "ops", "--permission", "deliveries.write") == 2
    assert cli("role", "grant", "ops", "--permission", "nope.nope") == 2
    cli.ok("role", "assign", "ops", "--user", "ada")
    assert cli("role", "delete", "ops") == 2  # still has a user
    cli.ok("role", "unassign", "ops", "--user", "ada")
    cli.ok("role", "revoke", "ops", "--permission", "deliveries.write")
    cli.ok("role", "delete", "ops")
    # Sole admin cannot be unassigned through the CLI either.
    assert cli("role", "unassign", "admin", "--user", "ada") == 2


def test_apikey_flow(cli: Cli) -> None:
    seed_admin(cli)
    cli.ok(
        "apikey",
        "issue",
        "--code",
        "KEY-1",
        "--user",
        "ada",
        "--name",
        "Dashboard",
        "--scopes",
        "customers.read",
        "--expires-on",
        "2027-03-20",
    )
    cli.ok("apikey", "show", "KEY-1")
    cli.ok("apikey", "list", "--user", "ada")
    assert cli("apikey", "expiring", "--as-of", "2027-03-01", "--within-days", "30") == 1
    assert cli("apikey", "expiring", "--as-of", "2026-01-01", "--within-days", "30") == 0
    assert cli("apikey", "authenticate", "--plaintext", "llk_bogus-bogus-bogus") == 1
    cli.ok("apikey", "rotate", "KEY-1", "--new-code", "KEY-2")
    cli.ok("apikey", "revoke", "KEY-2")
    assert cli("apikey", "revoke", "KEY-2") == 2


def test_webhook_flow(cli: Cli) -> None:
    cli.ok(
        "webhook",
        "add",
        "--code",
        "HOOK-1",
        "--url",
        "https://hooks.example.com/x",
        "--events",
        "delivery.completed",
    )
    cli.ok("webhook", "show", "HOOK-1")
    cli.ok("webhook", "list")
    assert (
        cli(
            "webhook",
            "add",
            "--code",
            "HOOK-2",
            "--url",
            "http://hooks.example.com/x",
            "--events",
            "*",
        )
        == 2
    )
    cli.ok(
        "webhook",
        "enqueue",
        "--event",
        "delivery.completed",
        "--entity",
        "D-1",
        "--payload",
        '{"pieces": 100}',
        "--at",
        "2027-03-01T09:00",
    )
    assert (
        cli(
            "webhook",
            "enqueue",
            "--event",
            "delivery.completed",
            "--entity",
            "D-1",
            "--payload",
            "not json",
            "--at",
            "2027-03-01T09:00",
        )
        == 2
    )
    cli.ok("webhook", "deliveries")
    assert cli("webhook", "due", "--at", "2027-03-01T10:00") == 1
    assert cli("webhook", "due", "--at", "2027-03-01T08:00") == 0
    cli.ok("webhook", "report", "--period-start", "2020-01-01", "--period-end", "2030-01-01")
    cli.ok("webhook", "disable", "HOOK-1")
    cli.ok("webhook", "enable", "HOOK-1")


def test_api_group(cli: Cli, tmp_path: Path) -> None:
    seed_admin(cli)
    cli.ok("api", "routes")
    cli.ok("api", "openapi")
    out = tmp_path / "openapi.json"
    cli.ok("api", "openapi", "--out", str(out))
    document = json.loads(out.read_text(encoding="utf-8"))
    assert document["openapi"] == "3.1.0"
    assert "/customers" in document["paths"]
    cli.ok("api", "drift")
    cli.ok("api", "usage", "--period-start", "2027-03-01", "--period-end", "2027-03-31")
    cli.ok("api", "prune-usage", "--before", "2027-03-01")
    cli.ok("api", "summary", "--as-of", "2027-03-01")
    # ada has never logged in, so she is dormant: negative report.
    assert cli("api", "dormant", "--as-of", "2027-03-01") == 1
    cli.ok(
        "user", "authenticate", "ada", "--password", "Correct-Horse-9", "--at", "2027-02-28T09:00"
    )
    assert cli("api", "dormant", "--as-of", "2027-03-01") == 0
    assert (
        cli("api", "failed-logins", "--period-start", "2020-01-01", "--period-end", "2030-01-01")
        == 0
    )
    cli("user", "authenticate", "ada", "--password", "Wrong-Horse-9", "--at", "2027-03-01T09:00")
    assert (
        cli("api", "failed-logins", "--period-start", "2020-01-01", "--period-end", "2030-01-01")
        == 1
    )
