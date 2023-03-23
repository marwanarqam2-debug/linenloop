"""Resilience CLI groups end to end."""

from __future__ import annotations

import shutil
from pathlib import Path

from conftest import Cli
from linenloop.db import Database
from linenloop.portability import write_export


def test_backup_group(cli: Cli, tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    cli.add_customer()
    backup_path = tmp_path / "cli-backup.db"
    # Take the backup through the existing system command if present,
    # else copy the CLI database file directly.
    status = cli("backup", "register", "--code", "BK-1", "--path", str(backup_path))
    assert status == 2  # file does not exist yet: refused loudly
    shutil.copyfile(cli.path, backup_path)
    cli.ok("backup", "register", "--code", "BK-1", "--path", str(backup_path))
    cli.ok("backup", "list")
    assert "BK-1" in capsys.readouterr().out
    assert cli("backup", "verify", "BK-1") == 0
    cli.ok("backup", "drill", "--code", "DR-1", "--backup", "BK-1", "--work-dir", str(tmp_path))
    assert cli("backup", "drills") == 0
    assert cli("backup", "retention", "--keep-daily", "7", "--keep-weekly", "4") == 0


def test_dbmaint_and_scale_groups(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    cli.add_customer()
    cli.ok("dbmaint", "analyse", "--code", "M-1")
    cli.ok("dbmaint", "vacuum", "--code", "M-2")
    assert cli("dbmaint", "integrity") == 0
    cli.ok("dbmaint", "integrity", "--code", "M-3")
    cli.ok("dbmaint", "sizes", "--limit", "5")
    assert "table=" in capsys.readouterr().out
    # Redundant indexes may or may not exist in the base schema; the
    # command answers either way with 0/1, never an error.
    assert cli("dbmaint", "indexes") in (0, 1)
    assert cli("dbmaint", "recommend") in (0, 1)
    cli.ok("scale", "snapshot", "--code", "S-1")
    cli.add_item()
    cli.ok("scale", "snapshot", "--code", "S-2")
    cli.ok("scale", "growth")
    assert "S-2" in capsys.readouterr().out
    cli.ok("scale", "summary")
    assert (
        cli(
            "scale",
            "explain",
            "--sql",
            "SELECT code FROM customers WHERE code = ?",
            "--params",
            '["HTL-01"]',
        )
        == 0
    )
    assert cli("scale", "explain", "--sql", "DELETE FROM customers") == 2
    # No backup/drill registered in this database: checks fail (exit 1).
    assert cli("scale", "checks") == 1


def test_bench_and_loadfix_groups(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    cli.ok("loadfix", "presets")
    assert "small" in capsys.readouterr().out
    cli.ok("loadfix", "generate", "--code", "LF-1", "--scale", "small", "--seed", "9")
    # Second generation without --force is refused.
    assert cli("loadfix", "generate", "--code", "LF-2", "--scale", "small") == 2
    cli.ok("bench", "list")
    assert "contract_list" in capsys.readouterr().out
    cli.ok("bench", "run", "--code", "B-1", "--name", "contract_list", "--iterations", "5")
    cli.ok("bench", "history", "--name", "contract_list")
    assert "B-1" in capsys.readouterr().out
    assert cli("bench", "compare", "--name", "contract_list") == 0
    cli.ok("bench", "budget", "--name", "contract_list", "--budget-ms-milli", "60000")


def test_pitr_group(cli: Cli, tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    cli.add_customer()
    export_path = tmp_path / "export.json"
    # Produce an export through the library against the CLI database
    # file: the interchange CLI spelling is another group's concern.
    database = Database(cli.path)
    try:
        database.migrate()
        write_export(database, export_path)
    finally:
        database.close()
    cli.ok("pitr", "manifest", "--file", str(export_path))
    out = capsys.readouterr().out
    assert "sha256=" in out
    target = tmp_path / "restored.db"
    cli.ok("pitr", "restore", "--file", str(export_path), "--target", str(target))
    assert target.exists()
    assert cli("pitr", "restore", "--file", str(export_path), "--target", str(target)) == 2
    cli.ok(
        "pitr",
        "restore",
        "--file",
        str(export_path),
        "--target",
        str(target),
        "--overwrite",
    )
    # Plan from the export moment to far future: entries after the
    # snapshot (the restore audits live in the restored file, not
    # here) -- exit is 0 or 1 depending on manual entries, never 2.
    assert cli("pitr", "plan", "--file", str(export_path), "--as-of", "2999-01-01") in (0, 1)
